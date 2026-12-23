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
                           HoundsState, board_looks_invalid, executor_ignores_wait, grid_hard_ratio,
                           is_walkable, sent_no_move_dig_excluded, sent_no_move_escalation_action)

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
HOUNDS_DIG_HOLD_LONG_S = 0.14   # 0.3.28 H60：同一非斯巴达目标 3 次无进展后的加长挖掘探针
HOUNDS_TAP_TIME_S = 0.04
HOUNDS_MOVE_TAP_S = 0.09
HOUNDS_DIG_RETRY_S = 0.11
HOUNDS_DROP_TAP_S = 0.12
HOUNDS_MOVE_THROTTLE_S = 0.22
HOUNDS_OTHER_THROTTLE_S = 0.35
HOUNDS_MIN_CMD_GAP_S = 0.11    # 任意两次出招最小间隔：覆盖 90ms 横移按住后再留 20ms 空档
# 0.3.27 H57：头顶 gap=0 紧迫威胁下第一次横移没让狗动 → 允许一次约 0.30s 长按重试（不计入 H53 拉黑）
HOUNDS_H57_ESCAPE_LONG_TAP_S = 0.30
# 0.3.31 H69：H67 只统计横移/横挖；阈值放宽到 0.70s / ≥2 次，升级后冷却 0.90s（覆盖 jump_commit）
H67_MIN_ELAPSED_S = 0.70
H67_ESCALATE_COOLDOWN_S = 0.90
H67_TRACKED_KINDS = ('move_left', 'move_right', 'dig_left', 'dig_right')
# 0.3.8 H1：非紧急动作（dig / drop / switch_col / flash 类）必须等「网格 + 狗位连续 2 帧完全一致」才出招；
# 闪避/打断类（dodge_drop / hit_spartan / break_spartan / spike_escape* / breakout* / laser）保留即时，不能被压。
HOUNDS_STRICT_HOLD_MAX_S = 0.35  # 0.3.10 H14：逃生阀 0.9→0.35s，动画久不停时不再把狗按死等待
_HOUNDS_URGENT_REASONS = ('dodge_drop', 'overhead_break_up', 'hit_spartan', 'break_spartan', 'spike_escape', 'spike_escape_dig',
                          'spike_escape_up', 'spike_escape_jump', 'breakout_drop', 'breakout_dig',
                          'breakout_side', 'breakout_up', 'breakout_jump', 'laser',
                          'white_escape', 'white_escape_jump', 'falling_block_escape', 'falling_white_escape',
                          # 0.3.21 H30/H33/H34：未知格最后逃生 / 低能量向下挖 / 振荡强制产出，不受 H1 稳定门控压制
                          'dodge_drop_unknown', 'dodge_drop_secondary', 'energy_dig', 'anti_oscillation_dig', 'anti_oscillation_drop',
                          # 0.3.22 H36：封路口袋唯一出口横移/挖出，属紧急逃生，用长按并跳过稳定门控
                          'pocket_escape',
                          # 0.3.23 H41/H43：踩入双蓝火刺砖邻格后的立即逃逸（含挖/落/跳），不受稳定门控压制
                          'trap_escape', 'trap_escape_dig', 'trap_escape_drop',
                          'trap_escape_up', 'trap_escape_jump',
                          # 0.3.25 H48：跳上 1 格高方块脱困（HARD 围堵/最低格无路可走）
                          'climb_jump_left', 'climb_jump_right', 'pit_jump_left', 'pit_jump_right')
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
        # 0.3.27 H57：gap=0 紧迫横移逃生的长按重试上下文与执行层 telemetry
        self._h57_ctx: tuple[tuple[int, int], str, int] | None = None
        self._h57_retry_used: bool = False
        # 0.3.29 H62：H57 长按延迟/限频、掉命恢复窗口（无响应帧不记账）
        self._h57_first_at: float = 0.0
        self._h57_first_hold_s: float = 0.0
        self._h57_last_long_at: float = -1e9
        self._h57_last_long_kind: str = ''
        self._exec_last_lives: int | None = None
        self._exec_recovery_until: float = 0.0
        self._exec_diag: dict[str, Any] = {}
        # 0.3.30 H67 / 0.3.31 H69：跨动作的「已发键无进展」跟踪（进度=狗位置+深度+挖掘目标是否已可走）
        self._no_move_prog: tuple[int, int, int, Any] | None = None
        self._no_move_pos: tuple[int, int] | None = None
        self._no_move_since: float = 0.0
        self._no_move_sends: int = 0
        self._no_move_escalated_until: float = 0.0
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
        # 0.3.26 H53：动作不变也打心跳；同格同动作长卡告警并限频落盘 ring
        self._next_heartbeat_at: float = 0.0
        self._stuck_log_key: tuple[str, str, Any, int] | None = None
        self._stuck_log_since: float = 0.0
        self._stuck_warned_key: tuple[str, str, Any, int] | None = None
        self._last_warn_ring_at: float = -1e9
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
        # 0.3.23 H44：第三命掉光/结算前保证最后一次 ring 落盘（不受 MAX_DUMPS 限额吞掉）
        self._final_dump_done: bool = False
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
                self._dump_ring(now, 'end_final', force=True)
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
            spike_traps=list(getattr(raw, 'spike_traps', ()) or ()),
            dog_sheltered=bool(getattr(raw, 'dog_sheltered', False)),
        )
        t_dec0 = time.monotonic()
        action = self.brain.decide(state)
        self._last_dec_ms = (time.monotonic() - t_dec0) * 1000.0
        hold = self._should_hold(action, now, strict)
        self._last_loop_ms = (time.monotonic() - t_loop0) * 1000.0
        # H57：保留执行前的 last/gap 语义，同时把本帧执行层诊断写进同一条 ring 记录
        prev_last_action = self._last_action_key
        prev_cmd_gap = now - self._last_cmd_at
        if action.kind == 'wait':
            self._exec_diag = {'status': 'wait'}
        elif hold:
            self._exec_diag = {'status': 'hold'}
            if action.kind != 'wait':
                # 0.3.29 H62：H1 压住的 H60 长探针/H58 探针不记账（不置 long_sent/不拉黑）
                self.brain.note_action_suppressed(action)
        else:
            self._exec_diag = {'status': 'pending'}
        if action.kind != 'wait' and not hold:
            self._maybe_execute(action, state, grid, now)
        self._record_ring(now, raw, state, action, strict, hold, idle_seconds,
                          prev_last_action=prev_last_action, prev_cmd_gap=prev_cmd_gap)
        self._log_state_if_needed(screen, raw, dog, stable, action, now, hold)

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
            stuck_key = (action.kind, action.reason, dog, int(self._depth))
            if stuck_key != self._stuck_log_key:
                self._stuck_log_key = stuck_key
                self._stuck_log_since = now
                self._stuck_warned_key = None
            if action.kind != self._last_logged_action or action.reason != self._last_logged_reason \
                    or hold != self._last_logged_hold:
                log.info('噬魂犬3：动作 %s（%s）狗=%s 稳定=%s 深度=%s%s',
                         action.kind, action.reason, dog, stable, self._depth,
                         ' [H1 非紧急：等 2 帧严格稳定，先压住]' if hold else '')
            # H53：动作/原因不变也每 2s 打心跳，避免 drop/原地连打十几秒完全静默无法复盘
            if now >= self._next_heartbeat_at:
                self._next_heartbeat_at = now + 2.0
                log.info('噬魂犬3：心跳 动作 %s（%s）狗=%s 稳定=%s 深度=%s 能量=%s 网格=%s',
                         action.kind, action.reason, dog, stable, self._depth,
                         self._effective_energy(now), _grid_brief(raw.grid))
            stuck_for = now - self._stuck_log_since
            if stuck_for >= 1.2 and self._stuck_warned_key != stuck_key:
                self._stuck_warned_key = stuck_key
                log.warning('噬魂犬3：长卡 %.1fs 未推进 动作=%s（%s）狗=%s 深度=%s 网格=%s',
                            stuck_for, action.kind, action.reason, dog, self._depth, _grid_brief(raw.grid))
                if now - self._last_warn_ring_at >= 4.0:
                    self._last_warn_ring_at = now
                    self._dump_ring(now, 'stuck')
            self._last_logged_action = action.kind
            self._last_logged_reason = action.reason
            self._last_logged_hold = bool(hold)
            self._last_wait_reason = ''
            return

        self._stuck_log_key = None
        self._stuck_warned_key = None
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
        if action.reason in _HOUNDS_URGENT_REASONS or action.reason.startswith(('spike_escape', 'trap_escape')):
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
                     action: HoundsAction, strict: bool, hold: bool, idle_seconds: float,
                     prev_last_action: str | None = None,
                     prev_cmd_gap: float | None = None) -> None:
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
                'last': self._last_action_key if prev_last_action is None else prev_last_action,
                'gap': round(now - self._last_cmd_at if prev_cmd_gap is None else prev_cmd_gap, 3),
                # 0.3.27 H57：本帧执行层结果（sent / skip_busy / skip_throttle / skip_cmd_gap / hold / wait 等）
                'exec': dict(self._exec_diag or {}),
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
                    'fails': int(getattr(self.brain, '_spartan_fail_cycles', 0)),
                },
                # 0.3.25 H49：透明保护格（金羊毛护盾化方块）状态
                'shelter': bool(getattr(state, 'dog_sheltered', False)),
                # 0.3.23 H40–H44：刺砖机关/危险格/自触发保持状态（死亡复盘定位）
                'traps': self.brain._trap_diag(),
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

    def _dump_ring(self, now: float, tag: str, force: bool = False) -> None:
        """生命减少时落盘最近 1.5s 诊断；H44 `force=True` 为终局兜底（保证最后一次落盘，不被 3 次限额吞掉）。"""
        if not self._ring:
            return
        if force:
            if self._final_dump_done:
                return
            self._final_dump_done = True
        elif self._ring_dumps >= HOUNDS_RING_MAX_DUMPS:
            return
        else:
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
            log.info('噬魂犬3：诊断环形缓冲已落盘 %s（%d 帧 / 最近 %.1fs，%s，常规 %d/%d 次）',
                     str(file_path), len(payload['records']), HOUNDS_RING_SECONDS,
                     '终局兜底' if force else f'标签={tag}', self._ring_dumps, HOUNDS_RING_MAX_DUMPS)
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
                # 0.3.8 H2 / 0.3.23 H44：生命减少时落盘；第三命归零若常规配额已满则强制终局落盘，绝不漏掉死亡帧
                before_dumps = self._ring_dumps
                self._dump_ring(now, f'lives{self._lives}to{new_lives}')
                if new_lives == 0:
                    if self._ring_dumps == before_dumps:
                        self._dump_ring(now, 'lives0_final', force=True)
                    else:
                        self._final_dump_done = True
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
        """0.3.20 H29：收口后台 OCR 线程，再走基类结束流程；H53：任何结束路径都保证落盘终局 ring。"""
        self._dump_ring(time.time(), 'ended_final', force=True)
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
            or action.reason.startswith('trap_escape') or action.reason in _HOUNDS_URGENT_REASONS

    def _set_exec_diag(self, status: str, **kwargs: Any) -> None:
        d: dict[str, Any] = {'status': str(status)}
        d.update(kwargs)
        self._exec_diag = d

    def _h67_reset(self) -> None:
        self._no_move_prog = None
        self._no_move_pos = None
        self._no_move_since = 0.0
        self._no_move_sends = 0
        self._no_move_escalated_until = 0.0

    def _h67_progress_key(self, state: HoundsState, kind: str) -> tuple[int, int, int, Any] | None:
        """0.3.31 H69：进度签名=(狗位置, 深度, 挖掘目标是否已变可走)。

        深度/狗位变化、挖掘目标从实体变可走任一成立即视为有进展并清零重计时；
        只记录目标「是否可走」而不记具体块型，避免 OCR 在 R/W/B 间闪烁反复清零。
        """
        dog = getattr(state, 'dog_pos', None)
        if dog is None:
            return None
        r, c = int(dog[0]), int(dog[1])
        depth = int(getattr(state, 'depth', 0) or 0)
        target_open: Any = None
        if kind in ('dig_left', 'dig_right'):
            tc = c - 1 if kind == 'dig_left' else c + 1
            if tc < 0 or tc >= int(state.cols) or not (0 <= r < int(state.rows)):
                return None
            try:
                cell = int(state.grid[r][tc])
            except Exception:
                return None
            target_open = bool(is_walkable(cell))
        return (r, c, depth, target_open)

    def _record_sent_no_move(self, state: HoundsState, action: HoundsAction, now: float) -> None:
        """0.3.31 H69：只统计横移/横挖的「确实发了键但无进展」连续发送。

        dig_down 交给 H53 落点看门狗、drop 交给 H60 挖掘探针、jump/其他动作完全不计入；
        进度签名变化（狗移动/深度前进/横挖目标已变可走）即清零重新计时。
        """
        dog = getattr(state, 'dog_pos', None)
        if dog is None or not bool(getattr(state, 'stable', True)):
            return
        kind = action.kind
        if kind not in H67_TRACKED_KINDS:
            return
        if kind.startswith('dig'):
            r0, c0 = int(dog[0]), int(dog[1])
            tc = c0 - 1 if kind == 'dig_left' else c0 + 1
            cell = int(HoundCell.HARD)
            try:
                if 0 <= r0 < state.rows and 0 <= tc < state.cols:
                    cell = int(state.grid[r0][tc])
            except Exception:
                pass
            if sent_no_move_dig_excluded(kind, cell):
                return   # 斯巴达 5 连击 / 百层石块故意原地连打，不算卡死
        prog = self._h67_progress_key(state, kind)
        if prog is None:
            return
        if self._no_move_prog != prog:
            self._no_move_prog = prog
            self._no_move_pos = (prog[0], prog[1])
            self._no_move_since = now
            self._no_move_sends = 1
        else:
            self._no_move_pos = (prog[0], prog[1])
            self._no_move_sends += 1

    def _h67_maybe_escalate(self, action: HoundsAction, state: HoundsState,
                            grid: list[list[int]], now: float) -> HoundsAction:
        """0.3.31 H69–H70：横移/横挖 0.70s 内已发 ≥2 次键仍无进展 → 升级到安全侧跳离。

        - 进度=(狗位置, 深度, 挖掘目标可走)；任一前进即清零重新计时；
        - 只处理 move_left/move_right/dig_left/dig_right 与 wait(stuck_wait)；dig_down/drop/
          overhead_cornered 不抢（分别由 H53/H60 与策略层处理）；
        - 升级前查左右落点安全（H70），原方向不安全才换另一侧，两侧都不安全不跳；
        - 保留 H57 gap=0 紧迫横移优先长按重试；升级后 0.90s 冷却，正常前进自动清零。
        """
        dog = getattr(state, 'dog_pos', None)
        if dog is None or not bool(getattr(state, 'stable', True)):
            return action
        if now < float(self._exec_recovery_until):
            return action
        pos = (int(dog[0]), int(dog[1]))
        depth = int(getattr(state, 'depth', 0) or 0)
        kind = action.kind
        if kind == 'wait':
            if action.reason != 'stuck_wait' or self._no_move_prog is None:
                return action
            prev = self._no_move_prog
            if (int(prev[0]), int(prev[1]), int(prev[2])) != (pos[0], pos[1], depth):
                self._h67_reset()
                return action
        elif kind in H67_TRACKED_KINDS:
            prog = self._h67_progress_key(state, kind)
            if prog is None:
                return action
            if self._no_move_prog != prog:
                self._no_move_prog = prog
                self._no_move_pos = pos
                self._no_move_since = now
                self._no_move_sends = 0
                self._no_move_escalated_until = 0.0
                return action
        else:
            return action
        if self._no_move_sends < 2:
            return action
        elapsed = now - self._no_move_since
        if elapsed < H67_MIN_ELAPSED_S or now < self._no_move_escalated_until:
            return action
        # 保留 H57：gap=0 紧迫横移先给一次长按重试机会
        if (kind in ('move_left', 'move_right') and self.brain.is_gap0_escape_move(action)
                and self._h57_ctx is not None and not self._h57_retry_used):
            return action
        r, c = pos
        cols = int(state.cols)
        left_safe = bool(self.brain.h67_jump_side_safe(state, r, c, -1))
        right_safe = bool(self.brain.h67_jump_side_safe(state, r, c, 1))
        esc = sent_no_move_escalation_action(kind, r, c, cols,
                                             left_safe=left_safe, right_safe=right_safe)
        if esc is None:
            return action
        self._no_move_escalated_until = now + H67_ESCALATE_COOLDOWN_S
        self._no_move_sends = 0
        self._no_move_since = now
        log.warning('噬魂犬3：H67 连续发键无进展（狗=%s，%.2fs，深度=%d，安全=L%s/R%s），升级 %s（原 %s/%s）',
                    pos, elapsed, depth, left_safe, right_safe, esc.kind, kind, action.reason)
        return esc

    def _maybe_execute(self, action: HoundsAction, state: HoundsState,
                       grid: list[list[int]], now: float) -> None:
        same_grid = self._last_action_grid is not None and grid == self._last_action_grid
        same_action = action.kind == self._last_action_key
        kind = action.kind
        # 0.3.30 H67：已发键无位移升级优先于 wait(stuck_wait)：先尝试跳离/换侧，不让等待锁死救急动作
        h67_esc = False
        esc_action = self._h67_maybe_escalate(action, state, grid, now)
        if esc_action is not action:
            action = esc_action
            kind = action.kind
            same_action = kind == self._last_action_key
            h67_esc = True
        # 0.3.25 H46：wait 是「本帧不出招」而不是一条指令——绝不能刷新 _last_cmd_at/_last_action_key，
        # 否则斯巴达 5 连击中夹一帧 wait(spartan_confirm_hold) 就会把下一拍 dig 饿死在最小出招间隔外。
        if executor_ignores_wait(kind):
            self._set_exec_diag('wait')
            return
        # 0.3.29 H62：掉命瞬间清 H57/H58/H60 执行层临时状态并等 0.25s 再发非紧急动作
        cur_lives = getattr(state, 'lives', None)
        if cur_lives is not None:
            if self._exec_last_lives is not None and int(cur_lives) != int(self._exec_last_lives):
                self._exec_recovery_until = now + 0.25
                self._h57_ctx = None
                self._h57_retry_used = False
                self._h57_last_long_at = -1e9
                self._move_from_col = None
                self._col_change_streak = 0
                self._stuck_count = 0
                self._last_dig_sig = None
                self._h67_reset()
                log.warning('噬魂犬3：H62 掉命恢复窗口（lives %s→%s），清 H57/H58/H60 临时状态 0.25s',
                            self._exec_last_lives, cur_lives)
            self._exec_last_lives = int(cur_lives)
        if now < float(self._exec_recovery_until) and not self._is_escape_move(action):
            self._set_exec_diag('skip_life_recovery', kind=kind)
            self.brain.note_action_suppressed(action)
            return
        if getattr(state, 'dog_pos', None) is None:
            # 0.3.29 H62：无狗帧不按键、不记账（旧版 mark_executed 把空动作记成已发 → H57/H58/H60 污染）
            self._set_exec_diag('skip_no_dog', kind=kind)
            self.brain.note_action_suppressed(action)
            return
        gap = now - self._last_cmd_at
        if gap < HOUNDS_MIN_CMD_GAP_S:
            self._set_exec_diag('skip_cmd_gap', gap_ms=round(gap * 1000.0))
            self.brain.note_action_suppressed(action)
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
            if action.reason != 'dig_long_probe' and self._last_dig_sig == dig_sig and now - self._last_dig_at < HOUNDS_DIG_RETRY_S:
                self._set_exec_diag('skip_dig_retry', kind=kind)
                self.brain.note_action_suppressed(action)
                return
            dur = self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            self._last_dig_sig = dig_sig
            self._last_dig_at = now
            self._stuck_count = 0
            self._record_sent_no_move(state, action, now)
            self._set_exec_diag('sent', kind=kind, dur_ms=round(dur * 1000.0),
                                long_probe=(action.reason == 'dig_long_probe'),
                                sent_no_move=h67_esc, dog_pos=list(state.dog_pos) if state.dog_pos else None)
            return

        if kind == 'drop':
            # 自然下落：周期点按「下」加速下落（高度足够时触发下落攻击消下方 3 格）
            if same_grid and same_action and now - self._last_action_at < HOUNDS_DROP_TAP_S:
                self._set_exec_diag('skip_throttle', kind=kind)
                return
            dur = self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            self._stuck_count = 0
            self._set_exec_diag('sent', kind=kind, dur_ms=round(dur * 1000.0))
            return

        if kind in ('move_left', 'move_right'):
            dog_pos = tuple(dog) if dog is not None else None
            dog_col = int(dog[1]) if dog is not None else None
            from_col = self._move_from_col
            # 0.3.27 H57：狗换格/换列/换动作后，上一处紧迫逃生的长按重试上下文作废
            if self._h57_ctx is not None:
                cpos, ckind, ccol = self._h57_ctx
                if dog_pos is None or dog_pos != cpos or dog_col != ccol or kind != ckind:
                    self._h57_ctx = None
                    self._h57_retry_used = False
                    self._h57_first_at = 0.0
                    self._h57_first_hold_s = 0.0
            # H31：上一次横移键还在按住/刚落下的保护间隔内不再叠加，防止长按连走两格
            if now < self._move_busy_until:
                self._set_exec_diag('skip_busy', kind=kind,
                                    busy_ms=round(max(0.0, self._move_busy_until - now) * 1000.0),
                                    from_col=from_col, dog_col=dog_col)
                self.brain.note_action_suppressed(action)
                return
            # B6：横移节流/卡住判据都改看「狗列是否真的变了」（连续 2 帧确认），grid 变化只进日志
            escape_move = self._is_escape_move(action)
            move_throttle = (HOUNDS_MOVE_ESCAPE_THROTTLE_S if escape_move
                             else HOUNDS_MOVE_THROTTLE_S)
            if same_action and self._move_from_col is not None and not move_effective \
                    and now - self._last_action_at < move_throttle:
                self._set_exec_diag('skip_throttle', kind=kind,
                                    throttle_ms=round(move_throttle * 1000.0),
                                    from_col=from_col, dog_col=dog_col)
                self.brain.note_action_suppressed(action)
                return
            # 0.3.29 H62：不稳定帧/无狗帧不认定横移失败（旧版动画抖动 0.15s 就补长按 → 振荡）
            move_blocked = (same_action and self._move_from_col is not None and not move_effective
                            and dog is not None and int(dog[1]) == self._move_from_col
                            and bool(getattr(state, 'stable', True)))
            h57_qual = bool(self.brain.is_gap0_escape_move(action))
            # 0.3.27 H57：头顶 gap=0 紧迫逃生横移第一次未改变狗列 → 一次 0.30s 长按重试；
            # 该次不计入 H53 的 3 次拉黑/phantom（不调用 brain.note_action、不递增 _stuck_count）。
            # 0.3.29 H62：长按必须等「首次按住时长 + 0.12s」仍无位移才触发；同方向 0.8s 最多一次；
            # 狗到达目标列（上下文已清）即取消。
            h57_ready = bool(
                now - float(self._h57_first_at) >= float(self._h57_first_hold_s) + 0.12
                and not (self._h57_last_long_kind == kind
                         and now - float(self._h57_last_long_at) < 0.8))
            if (move_blocked and h57_qual and self._h57_ctx is not None
                    and not self._h57_retry_used and dog is not None and h57_ready):
                self._h57_retry_used = True
                self._h57_last_long_at = now
                self._h57_last_long_kind = kind
                dur = self._execute_action(
                    action, state, move_dur=HOUNDS_H57_ESCAPE_LONG_TAP_S, note_brain=False)
                self._mark_executed(action, grid, now)
                self._move_from_col = int(dog[1])
                self._col_change_streak = 0
                log.warning('噬魂犬3：H57 头顶紧贴威胁横移未生效，长按重试 %s %.2fs（狗=%s，列=%s）',
                            kind, HOUNDS_H57_ESCAPE_LONG_TAP_S, dog, dog_col)
                self._set_exec_diag('sent', kind=kind, long_retry=True,
                                    dur_ms=round(dur * 1000.0), from_col=from_col,
                                    dog_col=dog_col, h57=True)
                return
            if move_blocked:
                self._stuck_count += 1
                # 0.3.28 H58：横移失败 2 次（或 H57 长按后仍失败）→ 目标格拉黑 2.0s，并视格类型发一次挖掘探针
                if self._stuck_count == 2 or (self._h57_retry_used and self._stuck_count == 1):
                    self.brain.note_move_failure(action)
                if self._stuck_count >= 3:
                    # M31：不再自动反向（旧逻辑把 (4,5) 的狗直接送进右侧悬块列砸死）。
                    # brain.note_action 会在同格同方向第 3 次时拉黑该方向 0.8s，下一帧由寻路换别的动作。
                    log.warning('噬魂犬3：%s 连续 %d 次未改变狗列（grid变化=%s），交给策略换路（不再自动反向）',
                                kind, self._stuck_count, not same_grid)
                    self.brain.note_action(action)
                    self._set_exec_diag('stuck_block', kind=kind, stuck=self._stuck_count,
                                        from_col=from_col, dog_col=dog_col)
                    self._stuck_count = 0
                    return
            else:
                self._stuck_count = 0
            dur = self._execute_action(action, state)
            self._mark_executed(action, grid, now)
            self._record_sent_no_move(state, action, now)
            if dog is not None:
                self._move_from_col = int(dog[1])
                self._col_change_streak = 0
                if h57_qual:
                    cur_ctx = (tuple(dog), kind, int(dog[1]))
                    if self._h57_ctx != cur_ctx:
                        self._h57_ctx = cur_ctx
                        self._h57_retry_used = False
                        self._h57_first_at = now
                        self._h57_first_hold_s = float(dur)
            self._set_exec_diag('sent', kind=kind, long_retry=False,
                                dur_ms=round(dur * 1000.0), from_col=from_col,
                                dog_col=dog_col, escape=escape_move, h57=h57_qual,
                                sent_no_move=h67_esc,
                                dog_pos=list(dog) if dog is not None else None)
            return

        interval = HOUNDS_OTHER_THROTTLE_S
        if same_grid and same_action and now - self._last_action_at < interval:
            self._set_exec_diag('skip_throttle', kind=kind)
            return
        if same_grid and same_action:
            self._stuck_count += 1
            if self._stuck_count >= 4:
                self._stuck_count = 0
                dur = self._execute_action(action, state)
                self._mark_executed(action, grid, now)
                self._set_exec_diag('sent', kind=kind, dur_ms=round(dur * 1000.0), escalated=True)
                return
        else:
            self._stuck_count = 0

        dur = self._execute_action(action, state)
        self._mark_executed(action, grid, now)
        self._record_sent_no_move(state, action, now)
        self._set_exec_diag('sent', kind=kind, dur_ms=round(dur * 1000.0),
                            sent_no_move=h67_esc,
                            dog_pos=list(state.dog_pos) if state.dog_pos else None)

    def _mark_executed(self, action: HoundsAction, grid: list[list[int]], now: float) -> None:
        self._last_action_key = action.kind
        self._last_action_at = now
        self._last_cmd_at = now
        self._last_action_grid = [row[:] for row in grid]

    def _execute_action(self, action: HoundsAction, state: HoundsState,
                        move_dur: float | None = None,
                        note_brain: bool = True) -> float:
        kind = action.kind
        if state.dog_pos is None:
            return 0.0
        if note_brain:
            self.brain.note_action(action)
        r, c = state.dog_pos
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        jump_key = str(getattr(self.config, 'key_jump', 'k') or 'k')

        if kind == 'move_left':
            if move_dur is not None:
                dur = float(move_dur)
                self._tap_dir_async('left', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
                return dur
            if self._is_escape_move(action):
                # 0.3.30 H65：护盾内安全横向逃生直接使用 180ms 长按
                dur = (HOUNDS_MOVE_ESCAPE_RETRY_TAP_S
                       if (self._stuck_count >= 1 or action.reason == 'dodge_drop_shelter')
                       else HOUNDS_MOVE_ESCAPE_TAP_S)
                self._tap_dir_async('left', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
                return dur
            self._tap_dir_async('left', HOUNDS_MOVE_TAP_S)
            self._move_busy_until = time.monotonic() + HOUNDS_MOVE_TAP_S + 0.03
            return HOUNDS_MOVE_TAP_S
        elif kind == 'move_right':
            if move_dur is not None:
                dur = float(move_dur)
                self._tap_dir_async('right', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
                return dur
            if self._is_escape_move(action):
                # 0.3.30 H65：护盾内安全横向逃生直接使用 180ms 长按
                dur = (HOUNDS_MOVE_ESCAPE_RETRY_TAP_S
                       if (self._stuck_count >= 1 or action.reason == 'dodge_drop_shelter')
                       else HOUNDS_MOVE_ESCAPE_TAP_S)
                self._tap_dir_async('right', dur, priority=0)
                self._move_busy_until = time.monotonic() + dur + 0.03
                return dur
            self._tap_dir_async('right', HOUNDS_MOVE_TAP_S)
            self._move_busy_until = time.monotonic() + HOUNDS_MOVE_TAP_S + 0.03
            return HOUNDS_MOVE_TAP_S
        elif kind in ('dig_down', 'dig_left', 'dig_right', 'dig_up'):
            direction, target = {
                'dig_down': ('down', (r + 1, c)),
                'dig_left': ('left', (r, c - 1)),
                'dig_right': ('right', (r, c + 1)),
                'dig_up': ('up', (r - 1, c)),
            }[kind]
            # 0.3.11 H15：组合键（方向键按住 + 攻击键 J）异步发送，避免 Down 先松开导致 J 作用到旧朝向
            # 0.3.28 H60：同一非斯巴达目标 3 次无进展后，操作层用一次加长 hold 探针确认是否真不可挖
            long_probe = bool(action.reason == 'dig_long_probe')
            hold_s = HOUNDS_DIG_HOLD_LONG_S if long_probe else HOUNDS_DIG_HOLD_S
            dir_key = self.key_map().get(direction)
            combo = getattr(self.driver, 'tap_combo_async', None)
            if callable(combo) and dir_key:
                combo(dir_key, attack_key, hold_s)
            else:
                self._tap_dir_async(direction, HOUNDS_TAP_TIME_S)
                self.driver.tap_async(attack_key, HOUNDS_TAP_TIME_S)
            tr, tc = target
            cell_type = int(HoundCell.HARD)
            if 0 <= tr < state.rows and 0 <= tc < state.cols:
                cell_type = int(state.grid[tr][tc])
            self.brain.note_dig_executed(tr, tc, cell_type, long_probe=long_probe)
            return hold_s
        elif kind in ('jump_left', 'jump_right'):
            # 0.3.25 H48：方向 + 跳跃组合键，跳上相邻 1 格高的实体块（含不可挖的 HARD 块）
            direction = 'left' if kind == 'jump_left' else 'right'
            dir_key = self.key_map().get(direction)
            combo = getattr(self.driver, 'tap_combo_async', None)
            if callable(combo) and dir_key:
                combo(dir_key, jump_key, HOUNDS_DIG_HOLD_S)
            else:
                self._tap_dir_async(direction, HOUNDS_TAP_TIME_S)
                self.driver.tap_async(jump_key, HOUNDS_TAP_TIME_S)
            return HOUNDS_DIG_HOLD_S
        elif kind == 'jump':
            self.driver.tap_async(jump_key, HOUNDS_TAP_TIME_S)
            return HOUNDS_TAP_TIME_S
        elif kind == 'crouch':
            # 激光下蹲：按住方向键下蹲片刻（异步，不阻塞）
            self._tap_dir_async('down', 0.12)
            return 0.12
        elif kind == 'drop':
            # 下落加速/踏入空格
            self._tap_dir_async('down', 0.03)
            return 0.03
        # wait：不按键
        return 0.0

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
        self._dump_ring(now, 'ended_final', force=True)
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
                    self._dump_ring(now, 'ended_final', force=True)
                    return self.finish(True, 'ended', score=score)
            except Exception:
                pass
            if now - self._board_lost_since >= 6.0:
                return self.finish(True, 'board_lost', score=score)
        return self.tick_wait()


_HOUNDS_CHAR = {
    0: '.', 1: 'R', 2: 'B', 3: 'P', 4: 'W', 5: 'S', 6: 'H', 7: 'O', 8: 'D', 9: '?', 10: 'L', 11: '!',
    12: 'C', 13: 'I', 14: 'X',
}


def _grid_brief(grid: list[list[int]]) -> str:
    try:
        return '|'.join(''.join(_HOUNDS_CHAR.get(int(v), '?') for v in row) for row in grid)
    except Exception:
        return '[]'