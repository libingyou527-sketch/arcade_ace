"""25马赫 操作：车锚视觉 + 紫屏/无敌判决 + 车道状态机 + 限频 HUD/结算 OCR。

0.3.8 M2/M3/M5 重写：
- 视觉 `analyze(screen, lane=self._lane)` 用「车尾蓝焰锚点」换算车道，车道坐标 = 绝对车道号；
- 无敌判决 = 紫屏（中心主色紫）+ 速度 OCR≈598 双条件，速度 OCR 失败时不判无敌；
- 结算：中心面板 ROI 每 0.8s OCR，连续 2 次命中 END_WORDS 才结束；`time_left ≤ 0` 也走结束；240s 兜底保留。
"""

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

END_WORDS: tuple[str, ...] = tuple(palette.MACH25_END_WORDS)
_HUD_SPEED_ROI = palette.MACH25_HUD_SPEED_ROI
_HUD_TIME_ROI = palette.MACH25_HUD_TIME_ROI
_HUD_SCORE_ROI = palette.MACH25_HUD_SCORE_ROI
_END_PANEL_ROI = palette.MACH25_END_PANEL_ROI
_HUD_INTERVAL_S = float(palette.MACH25_HUD_OCR_INTERVAL_S)
_END_OCR_INTERVAL_S = float(palette.MACH25_END_OCR_INTERVAL_S)
_END_HITS_REQUIRED = int(palette.MACH25_END_HITS_REQUIRED)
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
        if self.lane_count > 5:
            # 游戏里是 5 车道。填大了会让「屏幕 x → 车道」换算整体偏移，躲锥时会跳到错误车道
            log.warning('25马赫：配置车道数=%d 超出游戏实际（5），按 5 处理；如需自定义请改回 5', self.lane_count)
            self.lane_count = 5
        self.vision: Mach25Vision = Mach25Vision(self.lane_count)
        self.brain: Mach25Brain = Mach25Brain(str(getattr(config, 'mach25_profile', 'high_score')))
        lo, hi = Mach25Brain.lane_bounds(self.lane_count)
        self._lo: int = lo
        self._hi: int = hi
        self._lane: float = 0.0 if lo <= 0 <= hi else float(lo)
        self._steer_cooldown: Cooldown = Cooldown(palette.MACH25_STEER_COOLDOWN_S)

        self._last_hud_at: float = -1e9
        self._time_left: float | None = None
        self._speed_kmh: int | None = None
        self._speed_kmh_at: float = -1e9      # 上一次成功读到速度的时刻（读数过期即视为 OCR 失败 → 不判无敌）
        self._score: int = 0
        # 从道具驶过车头（y 接近底部且同车道）粗略估计车速与时钟计数，供多步策略运营使用
        self._speed_est: float = 1.0
        self._speed_until: float = 0.0
        self._clocks_collected: int = 0
        self._last_pickup_at: dict[str, float] = {}
        self._invincible: bool = False

        self._prev_gray: np.ndarray | None = None
        self._static_since: float = 0.0
        self._last_end_ocr_at: float = -1e9
        self._end_hits: int = 0
        self._debug_saved: bool = False
        self._finished: bool = False
        # 诊断：旧版全程零日志，无法区分「没识别到锥」和「识别到但没发键」，真机表现为小车不动
        self._frames_total: int = 0
        self._last_diag_at: float = 0.0
        self._last_steer_reason: str = ''
        self._nohazard_since: float = 0.0
        self._nohazard_saved: bool = False
        # 开局门禁：只有确认「比赛已开始」（倒计时/KM/H HUD 出现）之后才允许发方向键。
        # 真机事故：还停在选车界面时就开始空转，左右键把车一辆辆换过去，日志里看到一堆假锥。
        self._race_ready: bool = False
        self._last_gate_ocr_at: float = -1e9
        self._last_confirm_at: float = -1e9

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
        if not self._race_ready:
            gate = self._gate(screen, now)
            if gate == 'abort':
                return self.finish(False, 'not_started', score=self._score)
            if gate == 'wait':
                return self.tick_wait()

        # 限频 HUD OCR（放在决策之前：无敌判决要用到上一拍读到的速度）
        if now - self._last_hud_at >= _HUD_INTERVAL_S:
            self._last_hud_at = now
            self._update_hud(screen)
            if self._time_left is not None and self._time_left <= 0:
                return self.finish(True, 'time_up', score=self._score)

        raw = self.vision.analyze(screen, lane=self._lane)
        self._frames_total += 1
        if not raw.ok:
            if self._frames_total in (1, 30) or self._frames_total % 300 == 0:
                log.warning('25马赫：视觉解析失败（第 %d 帧，画面 %dx%d）', self._frames_total,
                            screen.shape[1], screen.shape[0])
        self._observe_pickups(raw, now)

        # M2：无敌 = 紫屏（中心主色紫）+ 速度 OCR≈598 双条件；速度没读到（None）/ 读数已过期一律不判无敌
        speed_fresh = (self._speed_kmh is not None
                       and (now - self._speed_kmh_at) <= _HUD_INTERVAL_S * 2.6)
        invincible = bool(raw.purple_screen and speed_fresh
                          and abs(int(self._speed_kmh) - int(palette.MACH25_INV_SPEED_KMH))
                          <= int(palette.MACH25_INV_SPEED_TOL))
        if invincible != self._invincible:
            self._invincible = invincible
            if invincible:
                self._clocks_collected = 0
            log.info('25马赫：%s无敌（紫屏=%s 速度=%s KM/H，车锚=%.3f）',
                     '进入' if invincible else '退出', raw.purple_screen, self._speed_kmh, raw.car_x)

        state = Mach25State(
            lane=self._lane,
            hazards=raw.hazards,
            items=raw.items,
            invincible=invincible,
            time_left=self._time_left,
            score=self._score,
            lane_count=self.lane_count,
            frame_id=raw.frame_id,
            speed=self._speed_est,
            clocks_collected=self._clocks_collected,
        )
        action = self.brain.decide(state)
        safety = self._safety_steer(raw, invincible)
        if safety != 0:
            # 保命优先：动态规划有时会为了后续收益留在原车道，但锥已经贴脸时先躲再说
            action = Mach25Action(safety, 'safety_dodge', None)
        self._apply_steer(action.steer)
        self._diagnose(screen, raw, action, now, invincible)

        # M5：结算面板 —— 中心 ROI 每 0.8s OCR，连续 2 次命中 END_WORDS 才判结束
        if now - self._last_end_ocr_at >= _END_OCR_INTERVAL_S:
            self._last_end_ocr_at = now
            end = self._check_end_panel(screen)
            if end is not None:
                return end

        if self.timed_out():
            return self.finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    # ------------------------------------------------------------ 结算面板
    def _check_end_panel(self, screen: Any) -> OperationRoundResult | None:
        h, w = screen.shape[:2]
        try:
            words = ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _END_PANEL_ROI))
        except Exception:
            return None
        hits = [t for t, _, _ in words if any(kw in t for kw in END_WORDS)]
        if not hits:
            self._end_hits = 0
            return None
        self._end_hits += 1
        if self._end_hits < _END_HITS_REQUIRED:
            return None
        score = max(self._score, self._extract_score(words))
        save_debug_frame(self.ctx, screen, 'mach25_end')
        log.info('25马赫：识别到结算画面（%s），本局结束；得分 %d', '／'.join(hits)[:60], score)
        return self.finish(True, 'ended', score=score)

    @staticmethod
    def _roi(w: int, h: int, rel: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        return int(w * rel[0]), int(h * rel[1]), int(w * rel[2]), int(h * rel[3])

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
                elif it.kind in ('slow', 'slow_sign'):
                    self._speed_est = 0.85
                    self._speed_until = now + 3.5
                elif it.kind == 'clock':
                    self._clocks_collected = (self._clocks_collected + 1) % 3
        except Exception:
            pass
        if now > self._speed_until:
            self._speed_est = 1.0

    # ------------------------------------------------------------ 开局门禁
    def _gate(self, screen: Any, now: float) -> str:
        """确认「真的在比赛里」；没确认前不发任何方向键，只在静止画面按确认键。

        返回 'ready'（已进入比赛）/ 'wait'（继续等）/ 'abort'（超时，结束本局）。
        判定依据：顶部中央出现「SS'CC」倒计时，或左上出现「KM/H <速度>」（选车界面这两块都没有数字）。
        """
        if now - self._last_gate_ocr_at >= 0.6:
            self._last_gate_ocr_at = now
            self._update_hud(screen)
        if self._time_left is not None or self._speed_kmh is not None:
            self._race_ready = True
            self._lane = 0.0 if self._lo <= 0 <= self._hi else float(self._lo)
            self._static_since = 0.0
            log.info('25马赫：确认进入比赛（剩余时间 %s，速度 %s KM/H），车道重置为 %d',
                     self._time_left, self._speed_kmh, round(self._lane))
            if bool(getattr(self.config, 'debug_save_frames', False)):
                save_debug_frame(self.ctx, screen, 'mach25_race')
            return 'ready'

        # 兜底：倒计时 OCR 没读到，但画面已经在滚动且能识别到尖锥 —— 这就是比赛画面。
        # （选车页是纯静止的，绝不会滚动；否则一旦本机 HUD 字体对不上就会白白 abort）
        if self.elapsed() >= 2.5 and not self._check_static(screen, now):
            probe = self.vision.analyze(screen, lane=self._lane)
            if probe.ok and len(probe.hazards) >= 1:
                self._race_ready = True
                self._lane = 0.0 if self._lo <= 0 <= self._hi else float(self._lo)
                self._static_since = 0.0
                log.info('25马赫：未读到 HUD，但画面滚动且识别到 %d 个尖锥 → 判定已进入比赛',
                         len(probe.hazards))
                if bool(getattr(self.config, 'debug_save_frames', False)):
                    save_debug_frame(self.ctx, screen, 'mach25_race')
                return 'ready'

        if self.elapsed() >= float(palette.MACH25_GATE_TIMEOUT_S):
            log.warning('25马赫：%.0fs 内没有确认到比赛画面（无倒计时/无 KM/H），退出本局。'
                        '常见原因：还停在选车界面、确认键不是 J，或分辨率变化导致 HUD 区域对不上',
                        self.elapsed())
            return 'abort'

        # 选车/准备画面是静止的：按确认键（J）推进。若已在比赛，画面一直在滚动，不会走到这里。
        if self._check_static(screen, now) and now - self._last_confirm_at >= 1.2:
            self._last_confirm_at = now
            key = str(getattr(self.config, 'key_attack', 'j') or 'j')
            try:
                self.driver.tap(key)
                log.info('25马赫：画面静止（疑似选车/准备页），按确认键 %s 推进', key)
            except Exception:
                log.error('25马赫：按确认键失败', exc_info=True)
        return 'wait'

    # ------------------------------------------------------------ 保命闪避
    def _safety_steer(self, raw: Any, invincible: bool = False) -> int:
        """最近锥已经贴到本车道时无条件闪到相邻车道（M3：查目标邻道换道窗口；两侧都有威胁选威胁最小）。"""
        if invincible:
            return 0
        near = [h for h in raw.hazards
                if abs(float(h.lane) - self._lane) < 0.6 and float(h.y) >= 0.55]
        if not near:
            return 0
        cur_t = max(float(h.y) for h in near)
        cands: list[tuple[float, int]] = []
        for cand in (self._lane - 1, self._lane + 1):
            if cand < self._lo or cand > self._hi:
                continue
            cands.append((Mach25Brain.window_threat(cand, list(raw.hazards)), cand))
        if not cands:
            return 0
        cands.sort()
        wt, lane = cands[0]
        if wt <= 0.0 or wt < cur_t:
            return -1 if lane < self._lane else 1
        return 0

    # ------------------------------------------------------------ 诊断
    def _diagnose(self, screen: Any, raw: Any, action: Any, now: float, invincible: bool) -> None:
        """可观测性：首帧存图 + 每 2s 一条状态 + 动作变化即时打日志 + 长时间无锥告警。"""
        if not self._debug_saved:
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'mach25_start')

        if action.steer != 0 and action.reason != self._last_steer_reason:
            log.info('25马赫：转向 %+d（%s）车道 %d→%d，尖锥 %d 个',
                     action.steer, action.reason, round(self._lane),
                     round(self._lane) + action.steer, len(raw.hazards))
        self._last_steer_reason = action.reason if action.steer != 0 else ''

        if not raw.hazards and not raw.purple_screen:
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
            extra = ''
            if near is not None:
                extra = f' 最近锥=(车道{near.lane:.1f} y={near.y:.2f})'
            slow_signs = sum(1 for it in raw.items if getattr(it, 'kind', '') == 'slow_sign')
            log.info('25马赫：状态 车道=%d 尖锥=%d 道具=%d%s 动作=%s%s 车速×%.2f KM/H=%s 车锚=%.3f%s%s',
                     round(self._lane), len(raw.hazards), len(raw.items), extra,
                     action.reason, f'{action.steer:+d}' if action.steer else '',
                     self._speed_est, self._speed_kmh, raw.car_x,
                     f' 减速牌={slow_signs}' if slow_signs else '',
                     ' 无敌' if invincible else '')

    # ------------------------------------------------------------ 转向
    def _apply_steer(self, steer: int) -> None:
        if steer == 0:
            return
        if not self._race_ready:
            return  # 门禁没过：绝不发方向键（会变成在选车界面切车）
        if abs(self._lane) > self._hi + 1e-6:
            log.warning('25马赫：车道推算越界（%.1f），重置为中央', self._lane)
            self._lane = 0.0 if self._lo <= 0 <= self._hi else float(self._lo)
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
        score_words = ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_SCORE_ROI))
        best_score = self._score
        for text, _, _ in score_words:
            val = parse_score_text(text)
            if val is not None and val > best_score:
                best_score = val
        self._score = best_score

        # 速度（左上 KM/H <速度>）：M2 无敌双条件之一
        for text, _, _ in ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_SPEED_ROI)):
            digits = ''.join(ch for ch in text if ch.isdigit())
            if 2 <= len(digits) <= 3:
                val = int(digits)
                if 100 <= val <= 700:
                    self._speed_kmh = val
                    self._speed_kmh_at = time.time()
                    break

        # 剩余时间（顶部中央「SS'CC」倒计时）
        for text, _, _ in ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_TIME_ROI)):
            val = self._parse_race_time(text)
            if val is not None:
                self._time_left = val
                break

    @staticmethod
    def _parse_race_time(text: str) -> float | None:
        """顶部中央「SS'CC」倒计时 → 秒（如 52'25 → 52.25；吃了时钟会加时，所以不设上限阈值）。"""
        digits = ''.join(ch for ch in text if ch.isdigit())
        if len(digits) == 4:
            sec = int(digits[:2])
            cs = int(digits[2:])
            if 0 <= sec <= 99 and 0 <= cs <= 99:
                return sec + cs / 100.0
        if len(digits) in (2, 3):
            v = int(digits)
            if 0 <= v <= 99:
                return float(v)
        return None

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