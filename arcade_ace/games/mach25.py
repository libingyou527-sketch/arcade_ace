"""25马赫 操作：透视觉障碍解析 + 车道状态机 + 限频 HUD/结算 OCR。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..core.timing import Cooldown, clamp
from ..data import palette
from ..vision.mach25_vision import Mach25Vision
from .base import BaseArcadeGameOp, ocr_words_with_pos, parse_score_text
from .mach25_brain import Mach25Action, Mach25Brain, Mach25State

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

END_WORDS: tuple[str, ...] = ('再来一次', '重新开始', '本局得分', '挑战结束', '最高分', '游戏结束', '本局成绩', '再来一局')
_HUD_SCORE_ROI = (0.66, 0.01, 1.00, 0.16)
_HUD_TIME_ROI = (0.01, 0.01, 0.34, 0.22)
_HUD_INTERVAL_S = float(palette.MACH25_HUD_OCR_INTERVAL_S)
_END_OCR_INTERVAL_S = 1.0
_STATIC_DIFF_THRESHOLD = 1.6
_STATIC_HOLD_SECONDS = 1.1


class Mach25Op(BaseArcadeGameOp):
    """25马赫一局。"""

    def __init__(self, ctx: ZContext, config: Any) -> None:
        super().__init__(
            ctx=ctx,
            config=config,
            game_id=const.GAME_MACH25,
            op_name=f'{const.APP_NAME} 25马赫',
            tick_interval=const.TICK_MACH25,
            max_round_seconds=float(getattr(config, 'mach25_max_round_seconds', 240)),
        )
        self.lane_count: int = max(2, int(getattr(config, 'mach25_lane_count', 5) or 5))
        self.vision: Mach25Vision = Mach25Vision(self.lane_count)
        self.brain: Mach25Brain = Mach25Brain(str(getattr(config, 'mach25_profile', 'high_score')))
        lo, hi = Mach25Brain.lane_bounds(self.lane_count)
        self._lo: int = lo
        self._hi: int = hi
        self._lane: float = 0.0 if lo <= 0 <= hi else float(lo)
        self._steer_cooldown: Cooldown = Cooldown(palette.MACH25_STEER_COOLDOWN_S)

        self._last_hud_at: float = -1e9
        self._time_left: float | None = None
        self._score: int = 0
        # 从道具驶过车头（y 接近底部且同车道）粗略估计车速与时钟计数，供多步策略运营使用
        self._speed_est: float = 1.0
        self._speed_until: float = 0.0
        self._clocks_collected: int = 0
        self._last_pickup_at: dict[str, float] = {}

        self._prev_gray: np.ndarray | None = None
        self._static_since: float = 0.0
        self._last_end_ocr_at: float = -1e9
        self._debug_saved: bool = False
        self._finished: bool = False
        # 诊断：旧版全程零日志，无法区分「没识别到锥」和「识别到但没发键」，真机表现为小车不动
        self._frames_total: int = 0
        self._last_diag_at: float = 0.0
        self._last_steer_reason: str = ''
        self._nohazard_since: float = 0.0
        self._nohazard_saved: bool = False

    # ------------------------------------------------------------ 主循环
    @operation_node(name='游玩中', is_start_node=True, mute=True, screenshot_before_round=False)
    def play_loop(self) -> OperationRoundResult:
        if self.round_started_at <= 0:
            self.start_clock()
        self.ensure_driver()

        screen = self.grab()
        if screen is None:
            if self.elapsed() > 3.0 and self.frame_reader.fail_count > 20:
                return self.finish(False, 'no_frame', score=self._score)
            return self.tick_wait()

        if not self._debug_saved and bool(getattr(self.config, 'debug_save_frames', False)):
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'mach25_start')

        now = time.time()

        # 说明：25马赫的选车切换/未解锁车辆过滤已在进入流程（EnterArcadeGameOperation）
        # 的准备页处理；对局内绝不能再按方向键（否则会操控赛车乱变道）。
        raw = self.vision.analyze(screen)
        self._frames_total += 1
        if not raw.ok:
            if self._frames_total in (1, 30) or self._frames_total % 300 == 0:
                log.warning('25马赫：视觉解析失败（第 %d 帧，画面 %dx%d）', self._frames_total,
                            screen.shape[1], screen.shape[0])
        self._observe_pickups(raw, now)

        state = Mach25State(
            lane=self._lane,
            hazards=raw.hazards,
            items=raw.items,
            invincible=False,
            time_left=self._time_left,
            score=self._score,
            lane_count=self.lane_count,
            frame_id=raw.frame_id,
            speed=self._speed_est,
            clocks_collected=self._clocks_collected,
        )
        action = self.brain.decide(state)
        safety = self._safety_steer(raw)
        if safety != 0:
            # 保命优先：动态规划有时会为了后续收益留在原车道，但锥已经贴脸时先躲再说
            action = Mach25Action(safety, 'safety_dodge', None)
        self._apply_steer(action.steer)
        self._diagnose(screen, raw, action, now)

        # 限频 HUD OCR
        if now - self._last_hud_at >= _HUD_INTERVAL_S:
            self._last_hud_at = now
            self._update_hud(screen)
            if self._time_left is not None and self._time_left <= 0:
                return self.finish(True, 'time_up', score=self._score)

        # 静止画面检测（撞锥/结算后画面基本不再滚动）
        if self._check_static(screen, now) and now - self._last_end_ocr_at >= _END_OCR_INTERVAL_S:
            self._last_end_ocr_at = now
            words = ocr_words_with_pos(self.ctx, screen)
            texts = [t for t, _, _ in words]
            if any(kw in t for kw in END_WORDS for t in texts):
                score = max(self._score, self._extract_score(words))
                return self.finish(True, 'ended', score=score)

        if self.timed_out():
            return self.finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    def _observe_pickups(self, raw: Any, now: float) -> None:
        """道具驶过车头（y≥0.86 且同车道）时估计拾取效果，仅用于策略调权。"""
        try:
            for it in raw.items:
                if float(it.y) < 0.86 or abs(float(it.lane) - self._lane) > 0.65:
                    continue
                last = self._last_pickup_at.get(it.kind, -1e9)
                if now - last < 0.8:
                    continue
                self._last_pickup_at[it.kind] = now
                if it.kind == 'boost':
                    self._speed_est = 1.25
                    self._speed_until = now + 5.0
                elif it.kind == 'slow':
                    self._speed_est = 0.85
                    self._speed_until = now + 3.5
                elif it.kind == 'clock':
                    self._clocks_collected = (self._clocks_collected + 1) % 3
        except Exception:
            pass
        if now > self._speed_until:
            self._speed_est = 1.0

    # ------------------------------------------------------------ 保命闪避
    def _safety_steer(self, raw: Any) -> int:
        """最近锥已经贴到本车道时无条件闪到相邻安全车道（不依赖动态规划是否愿意动）。"""
        near = [h for h in raw.hazards
                if abs(float(h.lane) - self._lane) < 0.6 and float(h.y) >= 0.55]
        if not near:
            return 0
        for cand in (self._lane - 1, self._lane + 1):
            if cand < self._lo or cand > self._hi:
                continue
            blocked = any(abs(float(h.lane) - cand) < 0.6 and float(h.y) >= 0.55
                          for h in raw.hazards)
            if not blocked:
                return -1 if cand < self._lane else 1
        return 0

    # ------------------------------------------------------------ 诊断
    def _diagnose(self, screen: Any, raw: Any, action: Any, now: float) -> None:
        """可观测性：首帧存图 + 每 2s 一条状态 + 动作变化即时打日志 + 长时间无锥告警。"""
        if not self._debug_saved:
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'mach25_start')

        if action.steer != 0 and action.reason != self._last_steer_reason:
            log.info('25马赫：转向 %+d（%s）车道 %d→%d，尖锥 %d 个',
                     action.steer, action.reason, round(self._lane),
                     round(self._lane) + action.steer, len(raw.hazards))
        self._last_steer_reason = action.reason if action.steer != 0 else ''

        if not raw.hazards:
            if self._nohazard_since <= 0:
                self._nohazard_since = now
            elif not self._nohazard_saved and now - self._nohazard_since >= 4.0:
                self._nohazard_saved = True
                log.warning('25马赫：连续 %.1fs 未识别到任何尖锥（车道=%d，道具=%d），保存诊断帧；'
                            '若持续如此说明颜色阈值与本机画面不匹配',
                            now - self._nohazard_since, round(self._lane), len(raw.items))
                save_debug_frame(self.ctx, screen, 'mach25_nohazard')
        else:
            self._nohazard_since = 0.0

        if now - self._last_diag_at >= 2.0:
            self._last_diag_at = now
            near = max(raw.hazards, key=lambda h: h.y) if raw.hazards else None
            if near is not None:
                log.info('25马赫：状态 车道=%d 尖锥=%d 道具=%d 最近锥=(车道%.1f y=%.2f) 动作=%s%s 车速×%.2f',
                         round(self._lane), len(raw.hazards), len(raw.items),
                         near.lane, near.y, action.reason, f'{action.steer:+d}' if action.steer else '',
                         self._speed_est)
            else:
                log.info('25马赫：状态 车道=%d 无尖锥 道具=%d 动作=%s 车速×%.2f',
                         round(self._lane), len(raw.items), action.reason, self._speed_est)

    # ------------------------------------------------------------ 转向
    def _apply_steer(self, steer: int) -> None:
        if steer == 0:
            return
        if not self._steer_cooldown.ready():
            return
        new_lane = clamp(self._lane + steer, float(self._lo), float(self._hi))
        if abs(new_lane - self._lane) < 1e-6:
            return
        self.tap_dir('left' if steer < 0 else 'right')
        self._lane = new_lane
        self._steer_cooldown.trigger()

    # ------------------------------------------------------------ HUD
    def _update_hud(self, screen: Any) -> None:
        h, w = screen.shape[:2]
        # 分数（右上）
        score_roi = (int(w * _HUD_SCORE_ROI[0]), int(h * _HUD_SCORE_ROI[1]),
                     int(w * _HUD_SCORE_ROI[2]), int(h * _HUD_SCORE_ROI[3]))
        score_words = ocr_words_with_pos(self.ctx, screen, score_roi)
        best_score = self._score
        for text, _, _ in score_words:
            val = parse_score_text(text)
            if val is not None and val > best_score:
                best_score = val
        self._score = best_score

        # 剩余时间（左上）：取 0~120 之间的数字
        time_roi = (int(w * _HUD_TIME_ROI[0]), int(h * _HUD_TIME_ROI[1]),
                    int(w * _HUD_TIME_ROI[2]), int(h * _HUD_TIME_ROI[3]))
        time_words = ocr_words_with_pos(self.ctx, screen, time_roi)
        for text, _, _ in time_words:
            val = parse_score_text(text)
            if val is not None and 0 <= val <= 180:
                self._time_left = float(val)
                break

    # ------------------------------------------------------------ 静止检测
    def _check_static(self, screen: Any, now: float) -> bool:
        try:
            small = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
            small = cv2.resize(small, (48, 27), interpolation=cv2.INTER_AREA)
        except Exception:
            return False
        if self._prev_gray is not None:
            diff = float(np.mean(np.abs(small.astype(np.float32) - self._prev_gray.astype(np.float32))))
            if diff < _STATIC_DIFF_THRESHOLD:
                if self._static_since <= 0:
                    self._static_since = now
            else:
                self._static_since = 0.0
        self._prev_gray = small
        return self._static_since > 0 and (now - self._static_since) >= _STATIC_HOLD_SECONDS

    @staticmethod
    def _extract_score(words: list[tuple[str, float, float]]) -> int:
        best = 0
        for text, _, _ in words:
            val = parse_score_text(text)
            if val is not None and val > best and val <= 99_999_999:
                best = val
        return best