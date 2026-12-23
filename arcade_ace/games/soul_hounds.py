"""噬魂犬3 操作：棋盘稳定门控 + HUD 低频 OCR + HoundsBrain 决策。"""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.hounds_vision import HoundsRawFrame, HoundsVision, parse_hounds_hud
from .base import BaseArcadeGameOp, RoiOcr, parse_score_text, rel_roi
from .hounds_brain import (Facing, HOUNDS_MOVE_ESCAPE_RETRY_TAP_S, HOUNDS_MOVE_ESCAPE_TAP_S,
                           HOUNDS_MOVE_ESCAPE_THROTTLE_S, HoundCell, HoundsAction, HoundsBrain,
                           HoundsState, board_looks_invalid, grid_hard_ratio)

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 结算关键词（与蛇对蛇对齐：本次成绩/最好成绩/再次挑战 这些同店结算面板用词旧版全漏了）
# 0.3.9 H7：补「点击空格键继续 / 本轮得分 / 最高得分 / 本轮成绩」（真机结算面板原话）
END_WORDS: tuple[str, ...] = (
    '点击空白处', '点击空格键继续', '本局成绩', '本次成绩', '本次分数', '本局分数', '最佳成绩', '最好成绩',
    '本轮得分', '最高得分', '本轮成绩',
    '再来一次', '再次挑战', '任意键继续', '本局得分', '挑战结束', '游戏结束', 'GAME OVER',
    # 0.3.18 H23：噬魂犬结束后自动回到街机商店页（底部按钮“开始游戏”），旧词表没有 → 20:23/20:27
    # 两局结束后一直把标题美术当 54H 棋盘 + 假狗，直到人工结束。
    '开始游戏',
)
# HUD 右侧栏归一化 ROI（能量/生命/深度/分数所在的右侧信息栏，避开最右按键区）
_HUD_ROI = (0.69, 0.05, 0.88, 0.96)
_HUD_INTERVAL_S = 3.0
_END_CHECK_INTERVAL_S = 1.6    # 终局 OCR 间隔：死亡画面棋盘仍在时靠它出局换下一款
_END_SUSPECT_INTERVAL_S = 0.8  # 盘面已不像棋盘（疑似结算）时的加密 OCR 间隔
_END_PANEL_ROI = (0.16, 0.24, 0.84, 0.90)   # 结算面板所在中央带（相对坐标），ROI 优先 OCR
_END_BUTTON_ROI = (0.68, 0.84, 1.0, 1.0)   # 0.3.18 H23：街机商店页右下角“开始游戏”/继续按钮带
_END_FULL_INTERVAL_S = 4.8     # 整屏兜底 OCR 的最小间隔（ROI 没命中时才跑）
# 盘面失效判定：真机结算/遮罩画面整块 ROI 不再匹配紫色底色 → 几乎全被判成 HARD。
# 实战（21:09~21:12 全程 956 条状态）硬格占比 0~2%（偶发 21%），死亡后立刻 70~95% → 55% 阈值很安全。
# 0.3.11 H16：旧阈值 0.55 把「左右两列固定 HARD 墙 + 顶部少量 HARD」的正常盘（实测 65~68%）误判成
# 结算/遮罩，Depth166 活局（狗还在、命×2、能量63）直接被判 ended 提前退出。只有几乎全盘 HARD 且
# 本帧完全找不到狗才进入疑似结算；正常深盘即使满地 HARD 也绝不自动结束，必须靠 HUD 命=0 或结算 OCR。
_BOARD_INVALID_HARD_RATIO = 0.92
_BOARD_INVALID_ANY_DOG_HARD_RATIO = 0.80   # H23：标题/商店页 85.7%（带假狗）也进入疑似结算
_BOARD_INVALID_SECONDS = 1.2   # 持续这么久的「全 H 盘」才进入疑似结算
_BOARD_INVALID_END_S = 4.5     # 疑似结算持续这么久（OCR 也没命中）也直接判结束
# 操作节奏：方向/攻击 async 排队（每次按住 40ms），连续挖块/五连击间隔 110ms（约 7~9 次/秒），
# 下落时每 120ms 补点一次「下」加速下落并触发下落攻击。
# M31：横移单独用 90ms 按住（40ms 在 60fps 实战里多次只触发转向/丢输入，且操作层曾「自动反向」
# 把狗送进落块列）；横移失败不再反向补键，交给策略拉黑该方向并换路。
# 0.3.11 H15：向下挖必须 Down 与 J 同时按住（旧版 FIFO 先 Down 40ms 松开再 J，
# 实测 dog 在 (4,3) 连续 dig_down 8s 没打碎正下方 R 块，最后能量耗尽；横向 turn+J 恰好能生效）。
HOUNDS_DIG_HOLD_S = 0.075
HOUNDS_TAP_TIME_S = 0.04
HOUNDS_MOVE_TAP_S = 0.09
HOUNDS_DIG_RETRY_S = 0.11
HOUNDS_DROP_TAP_S = 0.12
HOUNDS_MOVE_THROTTLE_S = 0.22
HOUNDS_OTHER_THROTTLE_S = 0.35
HOUNDS_MIN_CMD_GAP_S = 0.11    # 任意两次出招最小间隔：覆盖 90ms 横移按住后再留 20ms 空档
# 0.3.8 H1：非紧急动作（dig / drop / switch_col / flash 类）必须等「网格 + 狗位连续 2 帧完全一致」才出招；
# 闪避/打断类（dodge_drop / hit_spartan / break_spartan / spike_escape* / breakout* / laser）保留即时，不能被压。
HOUNDS_STRICT_HOLD_MAX_S = 0.35  # 0.3.10 H14：逃生阀 0.9→0.35s，动画久不停时不再把狗按死等待
_HOUNDS_URGENT_REASONS = ('dodge_drop', 'overhead_break_up', 'hit_spartan', 'break_spartan', 'spike_escape', 'spike_escape_dig',
                          'spike_escape_up', 'spike_escape_jump', 'breakout_drop', 'breakout_dig',
                          'breakout_side', 'breakout_up', 'breakout_jump', 'laser',
                          'white_escape', 'white_escape_jump', 'falling_block_escape', 'falling_white_escape',
                          # 0.3.21 H30/H33/H34：未知格最后逃生 / 低能量向下挖 / 振荡强制产出，不受 H1 稳定门控压制
                          'dodge_drop_unknown', 'energy_dig', 'anti_oscillation_dig', 'anti_oscillation_drop',
                          # 0.3.22 H36：封路口袋唯一出口横移/挖出，属紧急逃生，用长按并跳过稳定门控
                          'pocket_escape')
_HOUNDS_DEFER_KINDS = ('dig_down', 'dig_left', 'dig_right', 'dig_up')  # H14：drop 立即发（下落加速/下落攻击安全且提速）
# 0.3.8 H2：生命减少时把最近 1.5s 诊断环形缓冲落盘（限条数/大小，每局最多 3 次；不是每帧写盘）
HOUNDS_RING_SECONDS = 1.5
HOUNDS_RING_MAX_RECORDS = 120
HOUNDS_RING_MAX_DUMPS = 3
HOUNDS_RING_MAX_BYTES = 400_000
# 0.3.8 H3：只做诊断——depth≥100 统计 H 数 / L 数；L=0 且 H 满格时采样一次复调 HOUNDS_LAYER_STONE_HSV（不改阈值）
HOUNDS_LAYER_DIAG_DEPTH = 100
_HOUNDS_LAYER_DIAG_INTERVAL_S = 5.0   # 0.3.20 H29：HUD/终局/百层诊断全部改后台线程，主循环不再同步 OCR


class SoulHoundsOp(BaseArcadeGameOp):
    """噬魂犬3 一局。"""

    def __init__(self, ctx: ZContext, config: Any) -> None:
        super().__init__(
            ctx=ctx,
            config=config,
            game_id=const.GAME_SOUL_HOUNDS,
            op_name=f'{const.APP_NAME} 噬魂犬3',
            tick_interval=const.TICK_HOUNDS,
            max_round_seconds=float(getattr(config, 'hounds_max_round_seconds', 900)),
        )
        self.vision: HoundsVision = HoundsVision()
        self.brain: HoundsBrain = HoundsBrain(
            profile=str(getattr(config, 'hounds_profile', 'safe')),
            energy_warn_seconds=float(getattr(config, 'hounds_energy_warn_seconds', 18)),
            avoid_laser=bool(getattr(config, 'hounds_avoid_laser', True)),
        )
        self._prev_sig: tuple[int, ...] | None = None
        self._stable_count: int = 0
        self._prev_dog: tuple[int, int] | None = None
        self._prev_dog_cell: tuple[int, int] | None = None
        self._dog_cell_since: float = 0.0
        self._facing: int = int(Facing.NONE)
        self._energy: float | None = None
        self._energy_at: float = 0.0   # H11：上次 OCR 能量读数的时间（两次 OCR 间按 1 秒/秒外推，避免 3s 读数滞后）
        self._lives: int | None = None
        self._depth: int = 0
        self._score: int = 0
        self._last_hud_at: float = -1e9
        self._last_end_check_at: float = 0.0
        self._end_hits: int = 0
        self._last_action_key: str = ''
        self._last_action_at: float = 0.0
        self._last_cmd_at: float = 0.0
        self._last_action_grid: list[list[int]] | None = None
        self._last_dig_sig: tuple[str, int, int] | None = None   # (挖掘方向, 狗行, 狗列) 快速连发判据
        self._last_dig_at: float = 0.0
        self._stuck_count: int = 0
        # B6：横移生效判据——连续 2 帧狗列 != 发起横移时的列才算生效（防单帧狗位抖动/掉落动画误判）
        self._move_from_col: int | None = None
        self._col_change_streak: int = 0
        self._move_busy_until: float = 0.0   # H31：横移键按住期间不重复入队，避免 0.15s 长按叠加成长按连走
        self._board_lost_since: float = 0.0
        self._debug_saved: bool = False
        # 诊断：狗丢失/动作切换/等待原因日志（旧版全程静默，无法区分未识别还是未发键）
        self._no_dog_since: float = 0.0
        self._no_dog_diag_saved: bool = False
        self._last_logged_action: str = ''
        self._last_logged_reason: str = ''
        self._last_logged_hold: bool = False
        self._last_wait_reason: str = ''
        self._next_state_log_at: float = 0.0
        # OCR 节流：HUD / 结算面板 ROI 优先 + 画面指纹缓存；整屏只做低频兜底
        self._ocr_hud: RoiOcr = RoiOcr('hounds_hud', change_tol=1.5, ttl=1.0)
        self._ocr_panel: RoiOcr = RoiOcr('hounds_panel', change_tol=1.5, ttl=2.0)
        self._ocr_endbtn: RoiOcr = RoiOcr('hounds_endbtn', change_tol=1.5, ttl=2.0)
        self._ocr_full: RoiOcr = RoiOcr('hounds_full', change_tol=1.2, ttl=1.0)
        self._last_full_end_ocr_at: float = -1e9
        # 盘面失效（疑似结算）计时
        self._invalid_since: float = 0.0
        # 0.3.8 H1：严格稳定判据（网格 + 狗位连续 2 帧完全一致）/ 被压计时
        self._prev_strict_sig: tuple[int, ...] | None = None
        self._prev_frame_dog: tuple[int, int] | None = None
        self._strict_count: int = 0
        self._strict_hold_since: float = 0.0
        # 0.3.8 H2：诊断环形缓冲（生命减少时落盘）
        self._ring: list[dict[str, Any]] = []
        self._ring_dumps: int = 0
        # 0.3.8 H3：百层诊断
        self._layer_diag_at: float = -1e9
        self._layer_diag_done: bool = False
        # 0.3.20 H29：后台 OCR/诊断线程（HUD、终局、百层诊断移出主循环，避免 100~300ms 阻塞）
        self._ocr_cond: threading.Condition = threading.Condition()
        self._ocr_jobs: list[tuple[str, Any, float, int, int, dict[str, Any]]] = []
        self._ocr_busy: set[str] = set()
        self._ocr_results: list[tuple[str, float, Any]] = []
        self._ocr_stop: bool = False
        self._ocr_thread: threading.Thread | None = None
        # 主循环耗时诊断（落 ring 供 H29 验证）
        self._last_grab_ms: float = 0.0
        self._last_vision_ms: float = 0.0
        self._last_dec_ms: float = 0.0
        self._last_loop_ms: float = 0.0

    # ------------------------------------------------------------ 主循环
    @operation_node(name='游玩中', is_start_node=True, mute=True, screenshot_before_round=False)
    def play_loop(self) -> OperationRoundResult:
        if self.round_started_at <= 0:
            self.start_clock()
        self.ensure_driver()
        t_loop0 = time.monotonic()

        t_grab0 = time.monotonic()
        screen = self.grab()
        self._last_grab_ms = (time.monotonic() - t_grab0) * 1000.0
        if screen is None:
            if self.elapsed() > 3.0 and self.frame_reader.fail_count > 20:
                return self.finish(False, 'no_frame', score=self._score)
            return self.tick_wait()

        if not self._debug_saved and bool(getattr(self.config, 'debug_save_frames', False)):
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'hounds_start')

        now = time.time()
        # H29：先消费后台 OCR/诊断结果（不阻塞），再决定是否提交新任务
        drained = self._drain_ocr_results(now, screen)
        if drained is not None:
            return drained
        if now - self._last_hud_at >= _HUD_INTERVAL_S:
            self._last_hud_at = now
            self._submit_ocr('hud', screen, now)

        t_vis0 = time.monotonic()
        raw = self.vision.analyze(screen)
        self._last_vision_ms = (time.monotonic() - t_vis0) * 1000.0
        if not raw.ok or raw.board is None:
            return self._on_visual_lost(screen, now)

        self._board_lost_since = 0.0
        grid = raw.grid

        # 盘面失效 = 结算/遮罩画面：整块 ROI 的紫色底色不见了，网格几乎全是 HARD 且找不到狗。
        # H16：正常深盘两侧本来就是整列 HARD（实测活局 65~68%），必须 ≥92% 且本帧无狗才算失效。
        hard_ratio = grid_hard_ratio(grid)
        if board_looks_invalid(hard_ratio, raw.dog_pos is not None,
                               _BOARD_INVALID_HARD_RATIO, _BOARD_INVALID_ANY_DOG_HARD_RATIO):
            if self._invalid_since <= 0:
                self._invalid_since = now
        else:
            self._invalid_since = 0.0
        suspect = self._invalid_since > 0 and (now - self._invalid_since) >= _BOARD_INVALID_SECONDS

        # 结算判定不能只依赖「棋盘消失」：真机上死亡瞬间棋盘是静止画面，视觉仍认为棋盘在，
        # 于是永远不进 _on_visual_lost，看起来就是「打死不出局、循环打同一款」。
        end_interval = _END_SUSPECT_INTERVAL_S if suspect else _END_CHECK_INTERVAL_S
        if now - self._last_end_check_at >= end_interval:
            self._last_end_check_at = now
            self._submit_ocr('end', screen, now, meta={'thorough': bool(suspect)})

        if suspect:
            # 盘面持续不像棋盘：OCR 命中就上面结束了；OCR 一直读不到文字（艺术字结算屏）也不能无限打
            if now - self._invalid_since >= _BOARD_INVALID_END_S:
                log.info('噬魂犬3：盘面持续 %.1fs 失效（硬格占比 %.0f%%），判定本局已结束；%s',
                         now - self._invalid_since, hard_ratio * 100.0, self._ocr_panel.stat())
                save_debug_frame(self.ctx, screen, 'hounds_end')
                return self.finish(True, 'ended', score=self._score)
            return self.tick_wait()   # 疑似结算画面：不再发动作去干扰画面

        # 稳定判定只看「结构格」，且把狗自身格归一化：狗转头/走路动画的单格抖动
        # 曾让整盘永远 stable=False，狗只能站桩等，被天花板掉块连续砸中。
        sig = tuple(int(v) if int(v) != int(HoundCell.DOG) else 0 for row in grid for v in row)
        if self._prev_sig is not None:
            diff = sum(1 for a, b in zip(sig, self._prev_sig) if a != b)
            self._stable_count = self._stable_count + 1 if diff <= 1 else 0
        else:
            self._stable_count = 0
        self._prev_sig = sig
        stable = self._stable_count >= 1

        dog = raw.dog_pos
        # 0.3.8 H1：严格稳定 = 网格（含狗格）与狗位都和上一帧完全一致（连续 2 帧）——非紧急动作（挖/下落/换列/闪）
        # 只在严格稳定时出招；闪避/打断类不看它。注意 `_update_facing` 会改写 `_prev_dog`，这里用独立的 `_prev_frame_dog`。
        strict_sig = tuple(int(v) for row in grid for v in row)
        if self._prev_strict_sig is not None and strict_sig == self._prev_strict_sig \
                and dog is not None and dog == self._prev_frame_dog:
            self._strict_count += 1
        else:
            self._strict_count = 0
        self._prev_strict_sig = strict_sig
        self._prev_frame_dog = dog
        strict = self._strict_count >= 1
        self._update_facing(dog)
        if dog is not None:
            if self._prev_dog_cell != dog:
                self._prev_dog_cell = dog
                self._dog_cell_since = now
        idle_seconds = (now - self._dog_cell_since) if self._dog_cell_since > 0 else 0.0

        if self._depth >= HOUNDS_LAYER_DIAG_DEPTH and now - self._layer_diag_at >= _HOUNDS_LAYER_DIAG_INTERVAL_S:
            self._layer_diag_at = now
            self._submit_ocr('diag', screen, now, meta={
                'grid': [row[:] for row in grid],
                'depth': int(self._depth),
                'layer_diag_done': bool(self._layer_diag_done),
            })

        energy_est = self._effective_energy(now)
        state = HoundsState(
            rows=raw.board.rows,
            cols=raw.board.cols,
            grid=grid,
            dog_pos=dog,
            dog_facing=self._facing,
            stable=stable,
            energy=energy_est,
            lives=self._lives,
            depth=self._depth,
            laser_cols=raw.laser_cols,
            frame_id=raw.frame_id,
            ts=float(now),
            idle_seconds=idle_seconds,
            shake_obs=raw.shake_x,
        )
        t_dec0 = time.monotonic()
        action = self.brain.decide(state)
        self._last_dec_ms = (time.monotonic() - t_dec0) * 1000.0
        hold = self._should_hold(action, now, strict)
        self._last_loop_ms = (time.monotonic() - t_loop0) * 1000.0
        self._record_ring(now, raw, state, action, strict, hold, idle_seconds)
        self._log_state_if_needed(screen, raw, dog, stable, action, now, hold)
        if action.kind != 'wait' and not hold:
            self._maybe_execute(action, state, grid, now)

        if self.timed_out():
            return self.finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    # ------------------------------------------------------------ 诊断日志
    def _log_state_if_needed(self, screen: Any, raw: HoundsRawFrame,
                             dog: tuple[int, int] | None, stable: bool,
                             action: HoundsAction, now: float, hold: bool = False) -> None:
        if dog is None:
            if self._no_dog_since <= 0:
                self._no_dog_since = now
            if not self._no_dog_diag_saved and now - self._no_dog_since >= 1.5:
                self._no_dog_diag_saved = True
                log.warning('噬魂犬3：%.1fs 未识别到狗（棋盘 %dx%d，稳定=%s），保存诊断帧并打印网格',
                            now - self._no_dog_since, raw.board.rows if raw.board else 0,
                            raw.board.cols if raw.board else 0, stable)
                log.info('噬魂犬3：当前网格=%s', _grid_brief(raw.grid))
                save_debug_frame(self.ctx, screen, 'hounds_no_dog')
        else:
            self._no_dog_since = 0.0
            self._no_dog_diag_saved = False

        if action.kind != 'wait':
            if action.kind != self._last_logged_action or action.reason != self._last_logged_reason \
                    or hold != self._last_logged_hold:
                log.info('噬魂犬3：动作 %s（%s）狗=%s 稳定=%s 深度=%s%s',
                         action.kind, action.reason, dog, stable, self._depth,
                         ' [H1 非紧急：等 2 帧严格稳定，先压住]' if hold else '')
            self._last_logged_action = action.kind
            self._last_logged_reason = action.reason
            self._last_logged_hold = bool(hold)
            self._last_wait_reason = ''
            return

        if action.reason != self._last_wait_reason:
            log.info('噬魂犬3：等待（%s）狗=%s 稳定=%s', action.reason, dog, stable)
            self._last_wait_reason = action.reason
        if now >= self._next_state_log_at:
            self._next_state_log_at = now + 3.0
            log.info('噬魂犬3：状态 狗=%s 稳定=%s 深度=%s 能量=%s 动作=%s(%s) 网格=%s',
                     dog, stable, self._depth, self._effective_energy(now), action.kind, action.reason,
                     _grid_brief(raw.grid))

    def _effective_energy(self, now: float) -> float | None:
        """0.3.9 H11：HUD OCR 每 3s 采一次，两次之间按 1 秒/秒外推（下限 0），让低能量判断不再滞后 2~3 秒。"""
        if self._energy is None:
            return None
        if self._energy_at <= 0:
            return self._energy
        elapsed = max(0.0, now - self._energy_at)
        return max(0.0, float(self._energy) - elapsed)

    # ------------------------------------------------------------ H1：非紧急动作的稳定门控
    @staticmethod
    def _is_deferrable(action: HoundsAction) -> bool:
        """0.3.8 H1：dig / drop / switch_col / flash 类属于「非紧急」；闪避/打断类永远即时。"""
        if action.reason in _HOUNDS_URGENT_REASONS or action.reason.startswith('spike_escape'):
            return False
        if action.kind in _HOUNDS_DEFER_KINDS:
            return True
        return action.reason.startswith('switch_col_') or action.reason.startswith('flash_')

    def _should_hold(self, action: HoundsAction, now: float, strict: bool) -> bool:
        """0.3.8 H1：非紧急动作在「网格 + 狗位连续 2 帧一致」之前先压住；同一段不稳最多压 HOUNDS_STRICT_HOLD_MAX_S。

        逃生阀语义：压满 0.9s 后这一段不稳期间不再压（照常出招），直到盘面重新严格稳定（strict）才重新武装。
        """
        if action.kind == 'wait':
            return False
        if strict or not self._is_deferrable(action):
            if strict:
                self._strict_hold_since = 0.0
            return False
        if self._strict_hold_since <= 0:
            self._strict_hold_since = now
        return (now - self._strict_hold_since) < HOUNDS_STRICT_HOLD_MAX_S

    # ------------------------------------------------------------ H2：诊断环形缓冲
    def _record_ring(self, now: float, raw: HoundsRawFrame, state: HoundsState,
                     action: HoundsAction, strict: bool, hold: bool, idle_seconds: float) -> None:
        """每帧记一条轻量诊断（不写盘）；窗口 HOUNDS_RING_SECONDS、条数 HOUNDS_RING_MAX_RECORDS。"""
        try:
            base = self.round_started_at if self.round_started_at > 0 else now
            rec = {
                't': round(now - base, 3),
                'ts': round(float(state.ts), 3),
                'depth': int(self._depth),
                'lives': self._lives,
                'energy': self._energy,
                'dog': list(state.dog_pos) if state.dog_pos is not None else None,
                'face': int(state.dog_facing),
                'stable': bool(state.stable),
                'strict': bool(strict),
                'idle': round(idle_seconds, 2),
                'grid': _grid_brief(raw.grid),
                'act': action.kind,
                'why': action.reason,
                'hold': bool(hold),
                'last': self._last_action_key,
                'gap': round(now - self._last_cmd_at, 3),
                # H27/H29：抖动观测/预警列 + 主循环耗时（标定阈值与验证 20fps+）
                'shake': [[int(r), int(c), round(float(x), 3)] for (r, c), x in sorted(raw.shake_x.items())],
                'shaking': list(self.brain.last_shaking_cols),
                'grab_ms': round(self._last_grab_ms, 1),
                'vision_ms': round(self._last_vision_ms, 1),
                'dec_ms': round(self._last_dec_ms, 2),
                'loop_ms': round(self._last_loop_ms, 1),
                # 0.3.22 H36/H38：封路口袋出口评估 + 斯巴达 need/确认状态
                'pocket': dict(getattr(self.brain, '_pocket_diag', {}) or {}),
                'spartan': {
                    'pos': (list(self.brain._spartan_pos)
                            if getattr(self.brain, '_spartan_pos', None) is not None else None),
                    'hits': int(getattr(self.brain, '_spartan_hits', 0)),
                    'need': int(getattr(self.brain, '_spartan_need', 0)),
                },
            }
            self._ring.append(rec)
            cutoff = now - base - HOUNDS_RING_SECONDS
            drop = 0
            for i, old in enumerate(self._ring):
                if old['t'] >= cutoff:
                    break
                drop = i + 1
            if drop > 0:
                del self._ring[:drop]
            if len(self._ring) > HOUNDS_RING_MAX_RECORDS:
                del self._ring[:len(self._ring) - HOUNDS_RING_MAX_RECORDS]
        except Exception:
            pass   # 诊断绝不能影响主循环

    def _dump_ring(self, now: float, tag: str) -> None:
        """生命减少时把最近 1.5s 诊断落盘一次（`debug/hounds_ring_*.json`）；每局限 HOUNDS_RING_MAX_DUMPS 次。"""
        if not self._ring or self._ring_dumps >= HOUNDS_RING_MAX_DUMPS:
            return
        self._ring_dumps += 1
        try:
            data_dir = self.ctx.get_plugin_data_dir(const.APP_ID) / const.DEBUG_DIR_NAME
            data_dir.mkdir(parents=True, exist_ok=True)
            file_path = data_dir / f'hounds_ring_{int(time.time() * 1000)}_{tag}.json'
            payload: dict[str, Any] = {
                'saved_at': round(now, 3),
                'frames': len(self._ring),
                'seconds': HOUNDS_RING_SECONDS,
                'records': self._ring,
            }
            text = json.dumps(payload, ensure_ascii=False)
            if len(text.encode('utf-8')) > HOUNDS_RING_MAX_BYTES:
                # 超过单文件上限：只留最近一半
                payload['records'] = self._ring[-max(1, len(self._ring) // 2):]
                payload['trimmed'] = True
                text = json.dumps(payload, ensure_ascii=False)
            file_path.write_text(text, encoding='utf-8')
            log.info('噬魂犬3：诊断环形缓冲已落盘 %s（%d 帧 / 最近 %.1fs，第 %d/%d 次）',
                     str(file_path), len(payload['records']), HOUNDS_RING_SECONDS,
                     self._ring_dumps, HOUNDS_RING_MAX_DUMPS)
        except Exception:
            log.error('噬魂犬3：诊断环形缓冲落盘失败', exc_info=True)

    # ------------------------------------------------------------ H3：百层石块只读诊断
    def _diag_layer(self, screen: Any, grid: list[list[int]], now: float) -> None:
        """depth≥100：每 5s 打一次 H 数 / L 数；L=0 且 H 满格时采样一次复调灰蓝石板阈值（绝不自动改阈值）。"""
        if now - self._layer_diag_at < _HOUNDS_LAYER_DIAG_INTERVAL_S:
            return
        self._layer_diag_at = now
        try:
            cells = [int(v) for row in grid for v in row]
            total = len(cells)
            n_hard = sum(1 for v in cells if v == int(HoundCell.HARD))
            n_layer = sum(1 for v in cells if v == int(HoundCell.LAYER))
            log.info('噬魂犬3：百层诊断 深度=%d H=%d/%d L=%d', self._depth, n_hard, total, n_layer)
            if n_layer == 0 and total > 0 and n_hard >= int(total * 0.5) and not self._layer_diag_done:
                self._layer_diag_done = True
                stats = self.vision.sample_layer_stone(screen, grid)
                log.info('噬魂犬3：百层诊断采样（L=0 且 H 占 %.0f%%）：%s',
                         n_hard * 100.0 / total, stats)
                save_debug_frame(self.ctx, screen, 'hounds_layer_diag')
        except Exception:
            log.error('噬魂犬3：百层诊断异常', exc_info=True)

    # ------------------------------------------------------------ HUD
    def _apply_hud_words(self, words: list[tuple[str, float, float]], now: float) -> None:
        if not words:
            return
        hud = parse_hounds_hud(words)
        if hud.energy is not None:
            self._energy = float(hud.energy)
            self._energy_at = float(now)
        if hud.lives is not None:
            new_lives = hud.lives
            if self._lives is not None and new_lives < self._lives:
                log.info('噬魂犬3：生命减少 %d -> %d', self._lives, new_lives)
                # 0.3.8 H2：生命减少时落盘最近 1.5s 诊断（单文件限大小、每局最多 3 次）
                self._dump_ring(now, f'lives{self._lives}to{new_lives}')
            self._lives = new_lives
        if hud.depth is not None:
            self._depth = max(self._depth, hud.depth)
        if hud.score is not None:
            self._score = max(self._score, hud.score)

    def _update_hud(self, screen: Any, now: float | None = None) -> None:
        """同步版 HUD OCR（单测/兜底用；对局主循环走后台 `_submit_ocr('hud', ...)`）。"""
        h, w = screen.shape[:2]
        roi = (int(w * _HUD_ROI[0]), int(h * _HUD_ROI[1]), int(w * _HUD_ROI[2]), int(h * _HUD_ROI[3]))
        # 走 RoiOcr：同一帧（右侧栏没变）直接复用上次结果，不再每 3s 白跑一次检测+识别
        words = self._ocr_hud.words(self.ctx, screen, roi, now=now)
        self._apply_hud_words(words, now if now is not None else time.time())

    # ------------------------------------------------------------ H29：后台 OCR/诊断线程
    def _submit_ocr(self, kind: str, screen: Any, now: float, meta: dict[str, Any] | None = None) -> bool:
        try:
            h, w = screen.shape[:2]
            with self._ocr_cond:
                if self._ocr_stop or self._ocr_thread is None or not self._ocr_thread.is_alive():
                    self._ocr_stop = False
                    self._ocr_thread = threading.Thread(
                        target=self._ocr_worker_loop, name='hounds-ocr', daemon=True)
                    self._ocr_thread.start()
                if kind in self._ocr_busy:
                    return False
                self._ocr_busy.add(kind)
                self._ocr_jobs.append((kind, screen.copy(), float(now), int(w), int(h), meta or {}))
                self._ocr_cond.notify_all()
            return True
        except Exception:
            log.error('噬魂犬3：提交后台 OCR 失败', exc_info=True)
            return False

    def _ocr_worker_loop(self) -> None:
        while True:
            with self._ocr_cond:
                while not self._ocr_jobs and not self._ocr_stop:
                    self._ocr_cond.wait(0.2)
                if not self._ocr_jobs and self._ocr_stop:
                    return
                kind, snap, ts, w, h, meta = self._ocr_jobs.pop(0)
            payload: Any = None
            try:
                if kind == 'hud':
                    roi = (int(w * _HUD_ROI[0]), int(h * _HUD_ROI[1]),
                           int(w * _HUD_ROI[2]), int(h * _HUD_ROI[3]))
                    payload = self._ocr_hud.words(self.ctx, snap, roi, now=ts)
                elif kind == 'end':
                    words = self._ocr_panel.words(self.ctx, snap, rel_roi(snap, _END_PANEL_ROI), now=ts)
                    hits = self._end_hits_in(words)
                    if not hits:
                        btn_words = self._ocr_endbtn.words(self.ctx, snap, rel_roi(snap, _END_BUTTON_ROI), now=ts)
                        btn_hits = self._end_hits_in(btn_words)
                        if btn_hits:
                            words, hits = btn_words, btn_hits
                    if not hits and meta.get('thorough') and ts - self._last_full_end_ocr_at >= _END_FULL_INTERVAL_S:
                        self._last_full_end_ocr_at = ts
                        words = self._ocr_full.words(self.ctx, snap, None, now=ts)
                        hits = self._end_hits_in(words)
                    payload = (list(hits), list(words))
                elif kind == 'diag':
                    grid = meta.get('grid') or []
                    cells = [int(v) for row in grid for v in row]
                    total = len(cells)
                    n_hard = sum(1 for v in cells if v == int(HoundCell.HARD))
                    n_layer = sum(1 for v in cells if v == int(HoundCell.LAYER))
                    sample = None
                    if (n_layer == 0 and total > 0 and n_hard >= int(total * 0.5)
                            and not meta.get('layer_diag_done')):
                        # 独立 HoundsVision 实例，避免与主线程视觉状态竞争
                        sample = HoundsVision().sample_layer_stone(snap, grid)
                    payload = {'depth': int(meta.get('depth', 0)), 'n_hard': n_hard,
                               'total': total, 'n_layer': n_layer, 'sample': sample}
            except Exception:
                log.error('噬魂犬3：后台 OCR 任务失败（%s）', kind, exc_info=True)
            with self._ocr_cond:
                self._ocr_busy.discard(kind)
                if payload is not None:
                    self._ocr_results.append((kind, ts, payload))
                self._ocr_cond.notify_all()

    def _stop_ocr_worker(self) -> None:
        with self._ocr_cond:
            self._ocr_stop = True
            self._ocr_jobs.clear()
            self._ocr_busy.clear()
            self._ocr_results.clear()
            self._ocr_cond.notify_all()
            thread = self._ocr_thread
            self._ocr_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.8)

    def _drain_ocr_results(self, now: float, screen: Any) -> OperationRoundResult | None:
        with self._ocr_cond:
            results = self._ocr_results[:]
            self._ocr_results.clear()
        for kind, ts, payload in results:
            if kind == 'hud':
                self._apply_hud_words(payload, ts)
                if self._lives is not None and self._lives <= 0:
                    log.info('噬魂犬3：HUD 生命=%d（×0），判定本局结束（no_lives）；%s',
                             self._lives, self._ocr_hud.stat())
                    save_debug_frame(self.ctx, screen, 'hounds_end')
                    return self.finish(True, 'no_lives', score=self._score)
            elif kind == 'end':
                hits, words = payload
                if hits:
                    self._end_hits += 1
                else:
                    self._end_hits = 0
                if self._end_hits >= 2:
                    score = self._score
                    for text, _, _ in words:
                        val = parse_score_text(text)
                        if val is not None:
                            score = max(score, val)
                    save_debug_frame(self.ctx, screen, 'hounds_end')
                    log.info('噬魂犬3：识别到结算画面（%s），本局结束；%s',
                             '／'.join(hits)[:60], self._ocr_panel.stat())
                    return self.finish(True, 'ended', score=score)
            elif kind == 'diag':
                try:
                    log.info('噬魂犬3：百层诊断 深度=%d H=%d/%d L=%d',
                             payload['depth'], payload['n_hard'], payload['total'], payload['n_layer'])
                    sample = payload.get('sample')
                    if sample is not None:
                        self._layer_diag_done = True
                        log.info('噬魂犬3：百层诊断采样（L=0 且 H 占 %.0f%%）：%s',
                                 (payload['n_hard'] * 100.0 / payload['total']) if payload['total'] else 0.0,
                                 sample)
                        save_debug_frame(self.ctx, screen, 'hounds_layer_diag')
                except Exception:
                    log.error('噬魂犬3：百层诊断结果处理异常', exc_info=True)
        return None

    def finish(self, success: bool, stop_reason: str, score: int = 0, status: str | None = None) -> Any:
        """0.3.20 H29：收口后台 OCR 线程，再走基类结束流程。"""
        self._stop_ocr_worker()
        return super().finish(success, stop_reason, score=score, status=status)

    # ------------------------------------------------------------ 朝向
    def _update_facing(self, dog: tuple[int, int] | None) -> None:
        if dog is None:
            return
        if self._prev_dog is not None:
            dr = dog[0] - self._prev_dog[0]
            dc = dog[1] - self._prev_dog[1]
            if dr == 1 and dc == 0:
                self._facing = int(Facing.DOWN)
            elif dr == -1 and dc == 0:
                self._facing = int(Facing.UP)
            elif dr == 0 and dc == 1:
                self._facing = int(Facing.RIGHT)
            elif dr == 0 and dc == -1:
                self._facing = int(Facing.LEFT)
        self._prev_dog = dog

    # ------------------------------------------------------------ 动作执行
    def _tap_dir_async(self, direction: str, press_time: float = HOUNDS_TAP_TIME_S,
                       priority: int = 1) -> None:
        key = self.key_map().get(direction)
        if key:
            try:
                self.driver.tap_async(key, press_time, priority=priority)
            except TypeError:
                self.driver.tap_async(key, press_time)

    @staticmethod
    def _is_escape_move(action: HoundsAction) -> bool:
        return action.reason.startswith('dodge') or action.reason.startswith('falling') \
            or action.reason in _HOUNDS_URGENT_REASONS

    def _maybe_execute(self, action: HoundsAction, state: HoundsState,
                       grid: list[list[int]], now: float) -> None:
        same_grid = self._last_action_grid is not None and grid == self._last_action_grid
        same_action = action.kind == self._last_action_key
        kind = action.kind
        if now - self._last_cmd_at < HOUNDS_MIN_CMD_GAP_S:
            return

        dog = state.dog_pos
        # B6：「横移是否生效」不看整盘 grid（盘面每帧掉落/动画都在变 → 旧判据几乎总是 False），
        # 改看**狗列**：连续 2 帧狗列 != 发起横移时的列才算生效（单帧 dog 识别抖动不算）。
        move_effective = False
        if self._move_from_col is not None and dog is not None:
            if int(dog[1]) != self._move_from_col:
                self._col_change_streak += 1
            else:
                self._col_change_streak = 0
            if self._col_change_streak >= 2:
                move_effective = True
                self._move_from_col = None
                self._col_change_streak = 0
                self._stuck_count = 0

        if kind in ('dig_down', 'dig_left', 'dig_right', 'dig_up'):
            # 连续挖/五连击：同目标同动作按 110ms 快速连发，不再被 0.35s 节流拖慢。
            # 0.3.4：判据从「整盘完全一致」改成「同一条狗位置 + 同一挖掘方向」——斯巴达块每挨一下
            # 裂纹/变暗都会让盘面变化（视觉噪声也一直在变），旧判据 same_grid=False 就掉到 0.35s
            # 节流，5 连击被拖成 ~1.8s，连击窗口一过清零 → 真机「斯巴达块打两下不打了」。
            dog_pos = state.dog_pos
            dig_sig = (kind, int(dog_pos[0]), int(dog_pos[1])) if dog_pos is not None else None
            if self._last_dig_sig == dig_sig and now - self._last_dig_at < HOUNDS_DIG_RETRY_S:
                return
            self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            self._last_dig_sig = dig_sig
            self._last_dig_at = now
            self._stuck_count = 0
            return

        if kind == 'drop':
            # 自然下落：周期点按「下」加速下落（高度足够时触发下落攻击消下方 3 格）
            if same_grid and same_action and now - self._last_action_at < HOUNDS_DROP_TAP_S:
                return
            self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            self._stuck_count = 0
            return

        if kind in ('move_left', 'move_right'):
            # H31：上一次横移键还在按住/刚落下的保护间隔内不再叠加，防止长按连走两格
            if now < self._move_busy_until:
                return
            # B6：横移节流/卡住判据都改看「狗列是否真的变了」（连续 2 帧确认），grid 变化只进日志
            move_throttle = (HOUNDS_MOVE_ESCAPE_THROTTLE_S if self._is_escape_move(action)
                             else HOUNDS_MOVE_THROTTLE_S)
            if same_action and self._move_from_col is not None and not move_effective \
                    and now - self._last_action_at < move_throttle:
                return
            move_blocked = (same_action and self._move_from_col is not None and not move_effective
                            and dog is not None and int(dog[1]) == self._move_from_col)
            if move_blocked:
                self._stuck_count += 1
                if self._stuck_count >= 3:
                    # M31：不再自动反向（旧逻辑把 (4,5) 的狗直接送进右侧悬块列砸死）。
                    # brain.note_action 会在同格同方向第 3 次时拉黑该方向 0.8s，下一帧由寻路换别的动作。
                    log.warning('噬魂犬3：%s 连续 %d 次未改变狗列（grid变化=%s），交给策略换路（不再自动反向）',
                                kind, self._stuck_count, not same_grid)
                    self.brain.note_action(action)
                    self._stuck_count = 0
                    return
            else:
                self._stuck_count = 0
            self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            if dog is not None:
                self._move_from_col = int(dog[1])
                self._col_change_streak = 0
            return

        interval = HOUNDS_OTHER_THROTTLE_S
        if same_grid and same_action and now - self._last_action_at < interval:
            return
        if same_grid and same_action:
            self._stuck_count += 1
            if self._stuck_count >= 4:
                self._stuck_count = 0
                self._execute_action(action, state)
                self._mark_executed(action, grid, now)
                return
        else:
            self._stuck_count = 0

        self._execute_action(action, state)
        self._mark_executed(action, grid, now)

    def _mark_executed(self, action: HoundsAction, grid: list[list[int]], now: float) -> None:
        self._last_action_key = action.kind
        self._last_action_at = now
        self._last_cmd_at = now
        self._last_action_grid = [row[:] for row in grid]

    def _execute_action(self, action: HoundsAction, state: HoundsState) -> None:
        kind = action.kind
        if state.dog_pos is None:
            return
        self.brain.note_action(action)
        r, c = state.dog_pos
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        jump_key = str(getattr(self.config, 'key_jump', 'k') or 'k')

        if kind == 'move_left':
            if self._is_escape_move(action):
                dur = HOUNDS_MOVE_ESCAPE_RETRY_TAP_S if self._stuck_count >= 1 else HOUNDS_MOVE_ESCAPE_TAP_S
                self._tap_dir_async('left', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
            else:
                self._tap_dir_async('left', HOUNDS_MOVE_TAP_S)
                self._move_busy_until = time.monotonic() + HOUNDS_MOVE_TAP_S + 0.03
        elif kind == 'move_right':
            if self._is_escape_move(action):
                dur = HOUNDS_MOVE_ESCAPE_RETRY_TAP_S if self._stuck_count >= 1 else HOUNDS_MOVE_ESCAPE_TAP_S
                self._tap_dir_async('right', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
            else:
                self._tap_dir_async('right', HOUNDS_MOVE_TAP_S)
                self._move_busy_until = time.monotonic() + HOUNDS_MOVE_TAP_S + 0.03
        elif kind in ('dig_down', 'dig_left', 'dig_right', 'dig_up'):
            direction, target = {
                'dig_down': ('down', (r + 1, c)),
                'dig_left': ('left', (r, c - 1)),
                'dig_right': ('right', (r, c + 1)),
                'dig_up': ('up', (r - 1, c)),
            }[kind]
            # 0.3.11 H15：组合键（方向键按住 + 攻击键 J）异步发送，避免 Down 先松开导致 J 作用到旧朝向
            dir_key = self.key_map().get(direction)
            combo = getattr(self.driver, 'tap_combo_async', None)
            if callable(combo) and dir_key:
                combo(dir_key, attack_key, HOUNDS_DIG_HOLD_S)
            else:
                self._tap_dir_async(direction, HOUNDS_TAP_TIME_S)
                self.driver.tap_async(attack_key, HOUNDS_TAP_TIME_S)
            tr, tc = target
            cell_type = int(HoundCell.HARD)
            if 0 <= tr < state.rows and 0 <= tc < state.cols:
                cell_type = int(state.grid[tr][tc])
            self.brain.note_dig_executed(tr, tc, cell_type)
        elif kind == 'jump':
            self.driver.tap_async(jump_key, HOUNDS_TAP_TIME_S)
        elif kind == 'crouch':
            # 激光下蹲：按住方向键下蹲片刻（异步，不阻塞）
            self._tap_dir_async('down', 0.12)
        elif kind == 'drop':
            # 下落加速/踏入空格
            self._tap_dir_async('down', 0.03)
        # wait：不按键

    # ------------------------------------------------------------ 终局
    @staticmethod
    def _end_hits_in(words: list[tuple[str, float, float]]) -> list[str]:
        hits = [t for t, _, _ in words if any(kw in t for kw in END_WORDS)]
        if hits:
            return hits
        # 0.3.18 H23：OCR 常把“开始游戏”拆成“开始”“游戏”两个词 → 拼成一行再匹配
        ordered = sorted(words, key=lambda z: (round(float(z[2]) / 60.0), float(z[1])))
        joined = ''.join(str(t).strip() for t, _, _ in ordered)
        return [kw for kw in END_WORDS if kw in joined]

    def _check_end_once(self, screen: Any, now: float, thorough: bool = False) -> OperationRoundResult | None:
        """终局 OCR：ROI 优先（中央面板，带画面指纹缓存），thorough 时限频整屏兜底。

        旧版每 1.6s 整屏 OCR 一次（每次数百毫秒，把 0.02s 的决策节拍直接卡出 1.3s 断档），
        而且关键词表缺「本次成绩/最好成绩/再次挑战」等同店结算面板用词。
        """
        try:
            words = self._ocr_panel.words(self.ctx, screen, rel_roi(screen, _END_PANEL_ROI), now=now)
            hits = self._end_hits_in(words)
            if not hits:
                # 0.3.18 H23：商店标题页没有中央结算面板，按钮在右下角“开始游戏”
                btn_words = self._ocr_endbtn.words(self.ctx, screen, rel_roi(screen, _END_BUTTON_ROI), now=now)
                btn_hits = self._end_hits_in(btn_words)
                if btn_hits:
                    words, hits = btn_words, btn_hits
            if not hits and thorough and now - self._last_full_end_ocr_at >= _END_FULL_INTERVAL_S:
                self._last_full_end_ocr_at = now
                words = self._ocr_full.words(self.ctx, screen, None, now=now)
                hits = self._end_hits_in(words)
        except Exception:
            return None
        if not hits:
            self._end_hits = 0
            return None
        # 需要连续两次命中：结算面板弹出前偶尔会有单帧误识别，别把活局判死
        self._end_hits += 1
        if self._end_hits < 2:
            return None
        score = self._score
        for text, _, _ in words:
            val = parse_score_text(text)
            if val is not None:
                score = max(score, val)
        save_debug_frame(self.ctx, screen, 'hounds_end')
        log.info('噬魂犬3：识别到结算画面（%s），本局结束；%s', '／'.join(hits)[:60], self._ocr_panel.stat())
        return self.finish(True, 'ended', score=score)

    def _on_visual_lost(self, screen: Any, now: float) -> OperationRoundResult:
        if self._board_lost_since <= 0:
            self._board_lost_since = now
            return self.tick_wait()
        if now - self._board_lost_since >= 2.0:
            score = self._score
            try:
                words = self._ocr_panel.words(self.ctx, screen, rel_roi(screen, _END_PANEL_ROI), now=now)
                if not self._end_hits_in(words) and now - self._last_full_end_ocr_at >= _END_FULL_INTERVAL_S:
                    self._last_full_end_ocr_at = now
                    words = self._ocr_full.words(self.ctx, screen, None, now=now)
                if self._end_hits_in(words):
                    for text, _, _ in words:
                        val = parse_score_text(text)
                        if val is not None:
                            score = max(score, val)
                    save_debug_frame(self.ctx, screen, 'hounds_end')
                    return self.finish(True, 'ended', score=score)
            except Exception:
                pass
            if now - self._board_lost_since >= 6.0:
                return self.finish(True, 'board_lost', score=score)
        return self.tick_wait()


_HOUNDS_CHAR = {
    0: '.', 1: 'R', 2: 'B', 3: 'P', 4: 'W', 5: 'S', 6: 'H', 7: 'O', 8: 'D', 9: '?', 10: 'L', 11: '!',
    12: 'C', 13: 'I',
}


def _grid_brief(grid: list[list[int]]) -> str:
    try:
        return '|'.join(''.join(_HOUNDS_CHAR.get(int(v), '?') for v in row) for row in grid)
    except Exception:
        return '[]'