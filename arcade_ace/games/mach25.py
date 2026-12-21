"""25马赫 操作：车锚视觉 + 紫屏/无敌判决 + 车道状态机 + 限频 HUD/结算 OCR。

0.3.8 M2/M3/M5 重写：
- 视觉 `analyze(screen, lane=self._lane)` 用「车尾蓝焰锚点」换算车道，车道坐标 = 绝对车道号；
- 无敌判决 = 紫屏（中心主色紫）+ 速度 OCR≈598 双条件，速度 OCR 失败时不判无敌；
- 结算：中心面板 ROI 每 0.8s OCR，连续 2 次命中 END_WORDS 才结束；`time_left ≤ 0` 也走结束；240s 兜底保留。

0.3.9 M7/M8/M9/M11：
- M7/M12 转向：`hold_dir` 按下（key_down）→ 按满 `MACH25_STEER_HOLD_S=0.20s` 即松手（2026-12-21 17:06 实机：闭环
  「到位」在按住期间读不到〔车松手后还惯性滑 ~0.5 道〕，等到位会吃满 MAX=0.30s→实际 0.33s→连换 2 条撞左墙；
  标定 200ms 4/4「换 1 条」→ 按够 0.20s 松手靠惯性滑到位，`MACH25_STEER_HOLD_MAX_S=0.24` 只做异常兜底）；
  松手后 `MACH25_STEER_COOLDOWN_S=0.45s` 内不再发（等惯性滑停再下一次，0.10→0.45）；`self._lane` 只由实测 car_x
  换算（锚点 fallback 时保持上次实测值）；`steer_arrived` 仅作松手原因（'到位'/'按时'）标注。
- M8：`vision.analyze(screen, lane=self._lane)` 只传实测车道；按住后车锚没动 → 告警「按键未生效」。
- M9：结算得分只取「本轮得分」（`extract_round_score_from_words`），不再取 max / 最高得分。
- M3 换道决策默认关闭（`mach25_enable_m3=False`）：配置打开即启用换道（2026-12-21 起 M1 离线指标只作视觉层诊断参考、不再是门禁；M3 去留由实机验证决定）；默认关时只做门禁 + 结算。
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
from ..core.timing import clamp
from ..data import palette
from ..vision.mach25_vision import Mach25Vision, car_anchor_px_bounds, lane_from_car_x
from .base import BaseArcadeGameOp, ocr_words_with_pos, parse_score_text
from .mach25_brain import Mach25Action, Mach25Brain, Mach25State, steer_arrived, steer_release_reason
from .score_parse import extract_round_score_from_words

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
        # 0.3.9 M3 换道决策：默认关闭，配置 mach25_enable_m3=True 即启用换道（M1 离线指标仅诊断参考、不是门禁；去留由实机验证决定）；默认关时只做门禁 + 结算（M4/M5）
        raw_m3_flag = getattr(config, 'mach25_enable_m3', False)
        self._m3_enabled: bool = bool(raw_m3_flag) if isinstance(raw_m3_flag, (bool, int)) else False
        self.brain: Mach25Brain = Mach25Brain(str(getattr(config, 'mach25_profile', 'high_score')),
                                              m3_enabled=self._m3_enabled)
        lo, hi = Mach25Brain.lane_bounds(self.lane_count)
        self._lo: int = lo
        self._hi: int = hi
        # 0.3.9 M7：self._lane = 由实测车锚 car_x 换算的车道号（不再按指令写死）
        self._lane: float = 0.0 if lo <= 0 <= hi else float(lo)
        # 0.3.9 M7 闭环转向状态：按下(hold_dir) → 每帧读 car_x → 到位/超时 → 松开；松手 0.1s 内不再发
        self._steering: str | None = None          # 当前按住的方向（'left' / 'right'）
        self._steer_started_mono: float = 0.0
        self._steer_released_mono: float = -1e9
        self._steer_start_lane: float = 0.0
        self._steer_target_lane: float = 0.0
        self._steer_dir: int = 0                   # 当前转向符号：+1 右 / -1 左（M7 单向到位判定用）
        self._steer_start_car_x: float = 0.0
        self._steer_warned: bool = False
        self._anchor_fallback_frames: int = 0
        self._res_checked: bool = False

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
        if not self._res_checked:
            self._res_checked = True
            self._check_resolution(screen)
        if not raw.ok:
            if self._frames_total in (1, 30) or self._frames_total % 300 == 0:
                log.warning('25马赫：视觉解析失败（第 %d 帧，画面 %dx%d）', self._frames_total,
                            screen.shape[1], screen.shape[0])
        # 0.3.9 M7/M8：self._lane 只由本帧实测 car_x 换算；锚点 fallback → 保持上次实测值
        self._update_lane_from_anchor(raw)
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
        # 0.3.9 M3：换道决策关闭（配置 mach25_enable_m3=false）→ 保命闪避同样不发键（只保速）
        safety = self._safety_steer(raw, invincible) if self._m3_enabled else 0
        if safety != 0:
            # 保命优先：动态规划有时会为了后续收益留在原车道，但锥已经贴脸时先躲再说
            action = Mach25Action(safety, 'safety_dodge', None)
        self._poll_steer(raw)                 # 先看正在按住的方向是否到位/超时 → 松手
        self._apply_steer(action.steer, raw)  # 再决定要不要按下新方向（0.1s 冷却 + 闭环保持）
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
        # 0.3.9 M9：只取「本轮得分」（旧版取 max，把「最高得分 32160」当成本局得分）；取不到再回落 HUD 实时分
        picked = self._extract_score(words)
        score = picked if picked > 0 else self._score
        save_debug_frame(self.ctx, screen, 'mach25_end')
        log.info('25马赫：识别到结算画面（%s），本局结束；本轮得分 %d（HUD 实时分 %d）',
                 '／'.join(hits)[:60], score, self._score)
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
            log.info('25马赫：确认进入比赛（剩余时间 %s，速度 %s KM/H），车道重置为 %d；M3 换道决策=%s',
                     self._time_left, self._speed_kmh, round(self._lane),
                     '开' if self._m3_enabled else '关（配置关闭：本局只做门禁+结算）')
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
                log.info('25马赫：未读到 HUD，但画面滚动且识别到 %d 个尖锥 → 判定已进入比赛（M3=%s）',
                         len(probe.hazards), '开' if self._m3_enabled else '关')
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
            log.info('25马赫：转向 %+d（%s）实测车道 %.2f→目标 %.1f，尖锥 %d 个',
                     action.steer, action.reason, self._lane, self._lane + action.steer, len(raw.hazards))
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
            log.info('25马赫：状态 车道=%.2f(实测) 尖锥=%d 道具=%d%s 动作=%s%s 车速×%.2f KM/H=%s 车锚=%.3f%s%s M3=%s',
                     self._lane, len(raw.hazards), len(raw.items), extra,
                     action.reason, f'{action.steer:+d}' if action.steer else '',
                     self._speed_est, self._speed_kmh, raw.car_x,
                     f' 减速牌={slow_signs}' if slow_signs else '',
                     ' 无敌' if invincible else '',
                     '开' if self._m3_enabled else '关')

    # ------------------------------------------------------------ 转向（0.3.9 M7 闭环：按下 → 每帧读 car_x → 到位/超时 → 松手）
    def _check_resolution(self, screen: Any) -> None:
        """0.3.9 M11：车锚阈值基准 1920×1080（_REF_AREA）；非 1080p 时按面积缩放并记一条日志供核对。"""
        h, w = screen.shape[:2]
        lo, hi = car_anchor_px_bounds(w, h)
        if (w, h) == (1920, 1080):
            log.info('25马赫：画面 1920×1080（标定基准分辨率），车锚像素阈值 %d..%d', lo, hi)
            return
        log.info('25马赫：非 1080p 画面 %dx%d → 车锚像素阈值按面积 %dx%d 基准缩放 ×%.3f（%d..%d）',
                 w, h, 1920, 1080, (w * h) / (1920.0 * 1080.0), lo, hi)
        if abs((w / float(h)) - (16.0 / 9.0)) > 0.03:
            log.warning('25马赫：画面宽高比 %dx%d 非 16:9，按 1920×1080 标定的车道透视（K/YH）可能不适用',
                        w, h)

    def _update_lane_from_anchor(self, raw: Any) -> None:
        """0.3.9 M7/M8：self._lane 只由实测车锚 car_x 换算（lane = (car_x − 0.5)/pitch(y_car)）。

        锚点 fallback（本帧蓝焰没测到 / 紫屏 / 跳变待确认）→ 保持上次实测值，绝不按指令写死车道。
        """
        if not bool(getattr(raw, 'anchor_ok', False)):
            self._anchor_fallback_frames += 1
            return
        self._anchor_fallback_frames = 0
        measured = clamp(lane_from_car_x(float(raw.car_x)), float(self._lo), float(self._hi))
        self._lane = measured

    def _poll_steer(self, raw: Any) -> None:
        """0.3.9 M7/M12：按住方向键期间每帧读实测车道 —— 按满 `MACH25_STEER_HOLD_S`（0.20s）即松手。

        实机教训（12-21 17:06 局，M3 第一次真发键）：车锚读数在按住期间远滞后于车身（松手时只读到 -0.50 道，
        松手后惯性继续滑到 -1.97≈-2.1 道贴左墙），「单向到位（目标−0.35 道）」在按住期间等不到 → 吃满
        `HOLD_MAX_S=0.30`（实际 0.33s）→ 连换 2 条撞墙。故改为：按够定稿 0.20s 就松手（200ms 4/4「换 1 条」，
        松手后惯性刚好滑到位）；`到位` 只作为松手原因标注（`steer_release_reason`）；`HOLD_MAX_S=0.24` 仅异常兜底。
        """
        if self._steering is None:
            return
        hold_s = float(palette.MACH25_STEER_HOLD_S)
        max_s = float(palette.MACH25_STEER_HOLD_MAX_S)
        held = time.monotonic() - self._steer_started_mono
        # M8：按住已到 hold_s 但车锚 x 几乎没动 → 告警「按键未生效」（每轮只报一次）
        if (not self._steer_warned) and held >= hold_s and abs(self._lane - self._steer_start_lane) < 0.05:
            self._steer_warned = True
            log.warning('25马赫：告警 按键未生效（按住 %s 已 %.2fs，车锚 x %.3f→%.3f 未动，实测车道仍 %.2f）',
                        self._steering, held, self._steer_start_car_x, float(raw.car_x), self._lane)
        anchor_ok = bool(getattr(raw, 'anchor_ok', False))
        arrived = anchor_ok and steer_arrived(self._lane, self._steer_target_lane, self._steer_dir,
                                              float(palette.MACH25_STEER_ARRIVE_TOL))
        why = steer_release_reason(held, hold_s, max_s, arrived)
        if why is not None:
            self._release_steer(why, raw)

    def _release_steer(self, why: str, raw: Any) -> None:
        direction = self._steering
        if direction is None:
            return
        try:
            self.release_dir(direction)
        except Exception:
            log.error('25马赫：松开方向键失败', exc_info=True)
        self._steering = None
        self._steer_dir = 0
        self._steer_released_mono = time.monotonic()
        held = self._steer_released_mono - self._steer_started_mono
        moved = self._lane - self._steer_start_lane
        log.info('25马赫：松开 %s（%s，按住 %.2fs，实测车道 %.2f→%.2f，车锚 x %.3f→%.3f）',
                 direction, why, held, self._steer_start_lane, self._lane,
                 self._steer_start_car_x, float(raw.car_x))
        if not self._steer_warned and abs(moved) < 0.05:
            log.warning('25马赫：告警 按键未生效（按住 %s %.2fs 后实测车道仍 %.2f，车锚 x %.3f→%.3f 未动）',
                        direction, held, self._lane, self._steer_start_car_x, float(raw.car_x))

    def _apply_steer(self, steer: int, raw: Any) -> None:
        """0.3.9 M7：发起一次闭环保持 —— hold_dir 按下，不在这里按指令改 self._lane。"""
        if steer == 0 or self._steering is not None:
            return
        if not self._race_ready:
            return  # 门禁没过：绝不发方向键（会变成在选车界面切车）
        if not self._m3_enabled:
            return  # M3 关闭：不发方向键（brain 已返回 keep，这里再兜一道）
        mono = time.monotonic()
        if mono - self._steer_released_mono < float(palette.MACH25_STEER_COOLDOWN_S):
            return  # 松手后 0.1s 内不再发
        if abs(self._lane) > self._hi + 1e-6:
            log.warning('25马赫：实测车道越界（%.2f），按边界钳制', self._lane)
            self._lane = clamp(self._lane, float(self._lo), float(self._hi))
        target = clamp(self._lane + steer, float(self._lo), float(self._hi))
        if abs(target - self._lane) < 1e-6:
            return
        direction = 'left' if steer < 0 else 'right'
        if not self.hold_dir(direction):
            return
        self._steering = direction
        self._steer_started_mono = mono
        self._steer_start_lane = self._lane
        self._steer_target_lane = target
        self._steer_dir = 1 if steer > 0 else -1
        self._steer_start_car_x = float(raw.car_x)
        self._steer_warned = False
        log.info('25马赫：按下 %s（目标车道 %.2f，实测车道 %.2f，车锚 x=%.3f）',
                 direction, target, self._lane, float(raw.car_x))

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
        """0.3.9 M9：取「本轮得分 / 本轮成绩 / 本次成绩 / 本局得分」，不取 max、不取最高得分。"""
        return extract_round_score_from_words(words)