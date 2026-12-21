"""蛇对蛇操作：高频逐帧闭环（白眼追踪蛇头 → 连续坐标判断相位 → 及时转向 → 结算识别）。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any

# 0.3.9 D1 代码戳：模块导入时的源文件 mtime（写进开局日志；日志里时间≠最新提交 = ZZZ-OD 没重启，跑的是内存旧码）
try:
    SOURCE_STAMP = time.strftime('%m-%d %H:%M', time.localtime(os.path.getmtime(__file__)))
except Exception:
    SOURCE_STAMP = '?'

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.snake_vision import SnakeRawFrame, SnakeVision, head_reject_reason
from .base import BaseArcadeGameOp, RoiOcr, find_word_pos, ocr_words_with_pos, rel_roi
from .score_parse import extract_score_from_words, has_any_keyword
from .snake_brain import (CELL_EMPTY, CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, DIR_NAMES, DIR_VEC,
                          OPPOSITE, SnakeAction, SnakeBrain, SnakeState, escape_dir, invincible_straight_turn,
                          lookahead_blocked, next_cell_blocked, pick_safety_head, safety_turn, wall_blocked,
                          wall_escape_dir, wall_lookahead_blocked, wall_safety_turn)
from .snake_tracker import PHASE_SEND_MAX, SnakeTracker, _axis_dir, cell_period_sample, select_cell_dt

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 结算画面关键词（避免使用「返回」：游戏内左下角常驻 ESC 返回提示，不是按钮）
END_WORDS: tuple[str, ...] = (
    '本局成绩', '本次成绩', '本次分数', '本局分数', '最佳成绩', '最好成绩',
    '再次挑战', '点击空白处', '任意键继续', '本局得分', '挑战结束', '游戏结束',
)
# 开局/过场若出现「点击空白处继续/任意键继续」提示，先处理掉再等待棋盘
CONTINUE_WORDS: tuple[str, ...] = ('点击空白处继续', '点击空白处', '任意键继续')
# 结算成绩行所在区域（1920×1080 基准，按实际截图分辨率缩放）
RESULT_SCORE_ROI: tuple[int, int, int, int] = (620, 505, 1340, 640)
# 结算/提示面板所在的中央带（相对坐标）：ROI 优先 OCR 用它，比整屏小 5~10 倍
RESULT_PANEL_ROI: tuple[float, float, float, float] = (0.18, 0.28, 0.82, 0.88)

LOST_CHECK_DELAY_S = 0.35      # 丢失画面持续这么久后才开始 OCR 排查结算
LOST_OCR_INTERVAL_S = 0.55     # 丢失期间 OCR 结算的间隔（ROI 优先）
FULL_OCR_INTERVAL_S = 2.2      # 整屏兜底 OCR 的最小间隔（ROI 没命中时才跑，很贵）
LOST_FAIL_SECONDS = 15.0       # 持续无法识别玩家蛇的最长容忍时间
LOAD_TIMEOUT_SECONDS = 45.0    # 等待棋盘与玩家蛇出现的最大时长
START_TIMEOUT_S = 8.0          # 按下启动方向后仍未观察到移动的最长时间

START_TAP_INTERVAL_S = 0.28    # 启动阶段重复点按当前朝向的间隔
TURN_INPUT_COOLDOWN_S = 0.055  # 两次方向输入的最小间隔（防止按键在队列里堆积）
CELL_WARN_AHEAD = 2            # 墙前预警距离：前方 2 格内出现不可进入格就按"紧急"发键（不看相位上限）
HOT_RESEND_S = 0.09            # 紧急/预警时，同一格内允许隔这么久补发一次（高速档按键可能没生效）
# 0.3.8 S4：同 (头, 方向) 最多补发这么多次（真机彩虹态 1.93s 狂发 20 条补发）；另有全局补发频率上限
HOT_RESEND_MAX = 3
HOT_RESEND_GLOBAL_S = 0.30     # 两次 hot 补发之间的全局最小间隔
VISION_SAFETY_DEDUP_S = 0.12   # 0.3.7 C7：视觉兜底同一 (头,逃命方向) 去重窗口（100~150ms，窗口外可补发）
BOOST_REON_COOLDOWN_S = 0.15   # 0.3.9 修复：加速 OFF 后至少隔这么久才允许再 ON（12-21 14:13 局 4.5s 内 J 键 ON/OFF 抖了 10+ 次）
START_OCR_DELAY_S = 0.8        # 开局等待：前这么久不跑 OCR（一定是加载/开场动画，不可能弹「点击空白处继续」）
CELL_SAMPLE_MAX = 5            # 0.3.7 C9：每档格周期样本窗口（最近 5 个取中位；收紧采样后窗口改短、收敛更快）
RING_SECONDS = 2.0             # 0.3.7 C10：死亡诊断环形缓冲覆盖的最近时长（秒）
RING_MAX_RECORDS = 400         # 环形缓冲硬上限（防长时间对局内存膨胀）
RING_BODY_LIMIT = 60           # 每条记录最多记多少节蛇身格


class SnakeDuelOp(BaseArcadeGameOp):
    """蛇对蛇一局：逐帧解析棋盘/橙色蛇身/白色眼睛 → 实时决策转向/加速 → 结算识别。"""

    def __init__(self, ctx: ZContext, config: Any) -> None:
        super().__init__(
            ctx=ctx,
            config=config,
            game_id=const.GAME_SNAKE_DUEL,
            op_name=f'{const.APP_NAME} 蛇对蛇',
            tick_interval=const.TICK_SNAKE,
            max_round_seconds=float(getattr(config, 'snake_max_round_seconds', 600)),
        )
        self.vision: SnakeVision = SnakeVision(
            cols_hint=int(getattr(config, 'snake_cols', 0) or 0),
            rows_hint=int(getattr(config, 'snake_rows', 0) or 0),
        )
        self.brain: SnakeBrain = SnakeBrain(str(getattr(config, 'snake_profile', 'balanced')))
        self._playing: bool = False
        self._prev_state: SnakeState | None = None

        # 启动/移动状态
        self._play_started_at: float = 0.0
        self._moving: bool = False
        self._start_cell: tuple[int, int] | None = None
        self._start_pos: tuple[float, float] | None = None
        self._last_input_at: float = -1e9
        self._last_input_cell: tuple[int, int] | None = None
        self._last_input_dir: int | None = None
        self._start_tap_count: int = 0
        self._boost_down: bool = False

        # 丢帧/结算状态
        self._lost_since: float = 0.0
        self._next_ocr_at: float = 0.0
        self._next_continue_at: float = 0.0
        self._debug_flags: set[str] = set()
        self._frame_count: int = 0
        self._state_frames: int = 0
        self._last_status_log_at: float = 0.0
        self._hud_missing_since: float = 0.0
        # OCR 节流：结算面板 ROI 优先（4 个热路径都走 RoiOcr 缓存），整屏只在兜底时限频跑
        self._ocr_panel: RoiOcr = RoiOcr('snake_panel', change_tol=1.5, ttl=2.5)
        self._ocr_full: RoiOcr = RoiOcr('snake_full', change_tol=1.2, ttl=1.0)
        self._last_full_ocr_at: float = -1e9
        # 紧急转向计数（日志/诊断）
        self._urgent_turns: int = 0
        self._cmd_lock_cell: tuple[int, int] | None = None     # 本格已发过转向键（同格只发一次）
        self._cmd_lock_at: float = -1e9                        # 本格最近一次发键时刻（紧急补发用）
        # 0.3.9 S16：本格已发过的转向方向 —— 同一格内不再改主意发另一个方向
        # （12-21 17:20 局 36.16s 在 (10,13) 先 RIGHT 后 0.12s LEFT，两条命令互相打架）
        self._cmd_lock_dir: int | None = None
        # 0.3.8 S4：hot 补发计数（同 (头,方向) 最多 HOT_RESEND_MAX 次，另有全局间隔）
        self._hot_resend_key: tuple[int, int, int] | None = None
        self._hot_resend_count: int = 0
        self._last_hot_resend_at: float = -1e9
        self._stale_frames: int = 0
        self._inv_uncertain_frames: int = 0
        self._vision_safety_key: tuple[int, int, int] | None = None  # 视觉兜底最近 (头,逃命方向) 键
        self._vision_safety_at: float = -1e9
        self._vision_safety_turns: int = 0                       # 视觉兜底发键次数（诊断）
        # 同步诊断（门控接受率 / 跨帧补发计数保留字段便于日志格式兼容）
        self._cross_turns: int = 0
        self._sync_ok_frames: int = 0
        self._sync_frames: int = 0
        self._last_frame_synced: bool = False   # 上一帧结束时 tracker.synced（C9：格周期样本要求前后帧都 synced）
        # 0.3.7 C10：死亡前最近 2 秒的逐帧环形缓冲（只在死亡/丢失时落盘一次，不每帧写盘）
        self._ring: list[dict[str, Any]] = []
        self._ring_dumped: bool = False
        self._last_cmd: dict[str, Any] | None = None   # 最近一次发出的方向键（写进环形缓冲）
        # 0.3.9 S18 诊断：最近一次 brain.decide 选中的目标格（写进状态行 + 环形缓冲，死因复盘看它在追什么）
        self._last_action_target: tuple[int, int] | None = None
        # 加速切换与格周期样本（常速 / 加速两档分开估计，各自取中位数）
        self._boost_switches: int = 0
        self._boost_switched_at: float = -1e9
        self._cell_samples_slow: list[float] = []
        self._cell_samples_fast: list[float] = []
        self._cell_dt_slow: float = 0.0
        self._cell_dt_fast: float = 0.0
        self._sample_boost_state: bool = False   # 上一个蛇头观测时的加速档位（判定「这一格全程同档」）
        self._head_rejects: int = 0     # 视觉蛇头落在 FOOD/POWER/SOLID 标签格被拒的次数
        # 0.3.9 S10：拒头分原因计数 + 最近被拒头（ring 用）+ 头龄超时（寻回模式）帧数
        self._head_reject_food: int = 0
        self._head_reject_power: int = 0
        self._head_reject_solid: int = 0
        self._last_rejected_head: tuple[int, int] | None = None
        self._last_rejected_reason: str | None = None
        self._last_rejected_at: float = -1e9
        self._stall_frames: int = 0
        # 真实帧间隔统计（区别于 tick_interval 这个最小节拍）
        self._last_frame_at: float = 0.0
        self._frame_dt_ema: float = 0.0
        self._grab_ms_ema: float = 0.0
        self._analyze_ms_ema: float = 0.0
        self._decide_ms_ema: float = 0.0
        self._cell_dt_ema: float = 0.0
        self._last_head_cell: tuple[int, int] | None = None
        self._last_head_at: float = 0.0
        self._invincible_on: bool = False
        # 运动模型：按格周期推进 + 视觉校正，避免逐帧信任视觉导致误转/自撞
        self.tracker: SnakeTracker = SnakeTracker()

    # ------------------------------------------------------------ 主循环
    @operation_node(name='游玩中', is_start_node=True, mute=True, screenshot_before_round=False)
    def play_loop(self) -> OperationRoundResult:
        if self.round_started_at <= 0:
            self.start_clock()
        self.ensure_driver()

        t_grab = time.monotonic()
        screen = self.grab()
        grab_ms = (time.monotonic() - t_grab) * 1000.0
        self._grab_ms_ema = grab_ms if self._grab_ms_ema <= 0 else (self._grab_ms_ema * 0.85 + grab_ms * 0.15)
        if screen is None:
            if self.elapsed() > 3.0 and self.frame_reader.fail_count > 20:
                return self.finish(False, 'no_frame')
            return self.tick_wait()

        now = time.monotonic()
        if self._last_frame_at > 0:
            dt = now - self._last_frame_at
            if 0 < dt < 1.5:
                self._frame_dt_ema = dt if self._frame_dt_ema <= 0 else (self._frame_dt_ema * 0.85 + dt * 0.15)
        self._last_frame_at = now
        self._frame_count += 1
        if not self._playing:
            return self._wait_board(screen, now)
        return self._play_step(screen, now)

    # ------------------------------------------------------------ 等待开局
    def _wait_board(self, screen: Any, now: float) -> OperationRoundResult:
        raw = self._analyze(screen, None)
        state = self.vision.build_state(raw, None) if raw.ok else None
        # 开局必须由白色眼睛确认蛇头与朝向（不能猜「上」，否则可能反向撞死）
        if state is None or raw.head_dir is None:
            if self.elapsed() > LOAD_TIMEOUT_SECONDS:
                log.warning('蛇对蛇：等待棋盘与玩家蛇出现超时（%.1fs，棋盘=%s，蛇身格=%d）',
                            self.elapsed(), raw.board is not None, raw.player_cell_count)
                return self.finish(False, 'load_timeout')
            if now >= self._next_continue_at:
                self._next_continue_at = now + 1.0
                # 开局 0.8s 内一定是加载/开场动画（真机开局 219ms 的 OCR 卡顿就是这一下：
                # 首次进入 _wait_board 时 _next_continue_at 还是 0，第 1 帧就把 OCR 跑了）；
                # 计分板还在（游戏正在跑）时也不可能弹「点击空白处继续」→ 直接跳过
                if self.elapsed() >= START_OCR_DELAY_S and not SnakeVision.hud_playing(screen):
                    # ROI 优先：开局提示只会在中间面板，整屏 OCR 没必要
                    words = self._ocr_panel.words(self.ctx, screen, rel_roi(screen, RESULT_PANEL_ROI), now=now)
                    hit = find_word_pos(words, CONTINUE_WORDS)
                    if hit is not None:
                        self._handle_continue(hit)
            return self.tick_wait()

        # 首次识别到棋盘 + 玩家蛇头：进入游玩阶段并立即点按当前朝向启动移动
        self._playing = True
        self.vision.reset_play_state()
        self.brain.reset()
        self._prev_state = state
        self._moving = False
        self._start_cell = state.player_body[0]
        self._start_pos = state.head_pos
        self._play_started_at = now
        self._last_input_at = -1e9
        self._last_input_cell = None
        self._last_input_dir = None
        self._start_tap_count = 0
        self._lost_since = 0.0
        self.tracker.reset()
        self._last_status_log_at = now
        # 相位/同步/加速诊断计数清零（每局独立统计）
        self._cmd_lock_cell = None
        self._cmd_lock_at = -1e9
        self._cmd_lock_dir = None
        self._hot_resend_key = None
        self._hot_resend_count = 0
        self._last_hot_resend_at = -1e9
        self._stale_frames = 0
        self._inv_uncertain_frames = 0
        self._vision_safety_key = None
        self._vision_safety_at = -1e9
        self._vision_safety_turns = 0
        self._urgent_turns = 0
        self._cross_turns = 0
        self._sync_ok_frames = 0
        self._sync_frames = 0
        self._last_frame_synced = False
        self._ring = []
        self._ring_dumped = False
        self._last_cmd = None
        self._last_action_target = None
        self._boost_switches = 0
        self._boost_switched_at = -1e9
        self._cell_samples_slow = []
        self._cell_samples_fast = []
        self._cell_dt_slow = 0.0
        self._cell_dt_fast = 0.0
        self._cell_dt_ema = 0.0
        self._sample_boost_state = False
        self._last_head_cell = None
        self._last_head_at = 0.0
        self._head_rejects = 0
        self._head_reject_food = 0
        self._head_reject_power = 0
        self._head_reject_solid = 0
        self._last_rejected_head = None
        self._last_rejected_reason = None
        self._last_rejected_at = -1e9
        self._stall_frames = 0
        self._save_debug_once(screen, 'snake_board', force=False)
        log.info('蛇对蛇：识别到棋盘 %dx%d，玩家蛇长度=%d 蛇头=%s 朝向=%s 眼睛=%s；代码戳=%s',
                 state.cols, state.rows, len(state.player_body), _fmt_cell(state.player_body[0]),
                 DIR_NAMES[state.direction], raw.eyes_detected, SOURCE_STAMP)
        self._control(state, now, raw)
        return self.tick_wait()

    # ------------------------------------------------------------ 游玩中（逐帧闭环）
    def _play_step(self, screen: Any, now: float) -> OperationRoundResult:
        # 顶部计分板消失持续 0.3s 即视为对局已结束（即使青色结算面板被误检成棋盘也能兜住）
        # 每 3 帧查一次即可：这一步要扫 HUD 区域，10fps 下没必要每帧都做
        if self._frame_count % 3 == 1:
            if SnakeVision.hud_playing(screen):
                self._hud_missing_since = 0.0
            elif self._hud_missing_since <= 0:
                self._hud_missing_since = now

        # 长时间丢失时不再用旧的上一帧状态参与蛇头配对打分，直接靠眼睛重新捕获
        ref_state = self._prev_state if self._lost_since <= 0 else None
        # 0.3.8 S1：门控上一帧失步（synced=False）或 stale → 本帧视觉兜底只接受「移动候选」（排除同格假头）
        # 0.3.9 S9：头龄超时（寻回模式）同样只接受移动候选
        move_only = bool(ref_state is not None and (not self.tracker.synced or self.tracker.stale
                                                     or self.tracker.stalled(now)))
        raw = self._analyze(screen, ref_state, move_only=move_only)
        state = self.vision.build_state(raw, ref_state, now=now) if raw.ok else None
        hud_gone = self._hud_missing_since > 0 and (now - self._hud_missing_since) >= 0.30
        if state is None or hud_gone:
            return self._on_state_lost(screen, now, raw, '计分板消失' if hud_gone and state is not None else None)

        if self._lost_since > 0:
            log.info('蛇对蛇：画面恢复（丢失 %.2fs，第 %d 帧重新捕获蛇头 %s）',
                     now - self._lost_since, self._state_frames, _fmt_cell(state.player_body[0]))
            self._lost_since = 0.0
            self._next_ocr_at = 0.0
            # 丢失期间蛇还在走：门控状态已经过期，直接以恢复后的视觉观测重新起算
            self.tracker.reset()
            self.tracker.set_bounds(state.rows, state.cols)
            self._last_frame_synced = False
            self._cmd_lock_cell = None
            self._cmd_lock_at = -1e9
            self._cmd_lock_dir = None
        self._state_frames += 1
        self._prev_state = state

        head = state.player_body[0]
        pending_sample: tuple[int, float, bool, bool] | None = None
        if self._last_head_cell is None:
            self._last_head_cell = head
            self._last_head_at = now
            self._sample_boost_state = self._boost_down
        elif head != self._last_head_cell:
            dt = now - self._last_head_at
            dist = abs(head[0] - self._last_head_cell[0]) + abs(head[1] - self._last_head_cell[1])
            # 格周期按「速度档」分开估计（12-19 真机实测：常速 170~215ms/格、按住 J 加速 86~100ms/格）。
            # 0.3.3 把两档样本混进同一个中位数窗口 → 14.3s 加速关掉后估计还停在 125ms（真值 ~200ms）
            # → 模型比真蛇快 1.5 倍、同步率塌到 10%、转向错位撞墙（就是「还是直接撞墙了」）。
            # 0.3.7 C9：只收「相邻 1 格」且「这一格全程同一档位」的样本；且要求**前后帧门控都 synced**
            # （本帧 synced 要等下面 _control 里 tracker.update 之后才知道 → 先挂起、_control 后再落账）。
            same_regime = (self._sample_boost_state == self._boost_down
                           and self._boost_switched_at < self._last_head_at)
            pending_sample = (dist, dt, same_regime, bool(self._boost_down))
            self._last_head_cell = head
            self._last_head_at = now
            self._sample_boost_state = self._boost_down

        if not self._moving:
            moved_cell = head != self._start_cell
            moved_pos = self._pos_distance(state.head_pos, self._start_pos) >= 0.35
            if moved_cell or moved_pos:
                self._moving = True
                dt_ms = self._frame_dt_ema * 1000.0
                fps = (1000.0 / dt_ms) if dt_ms > 0 else 0.0
                log.info('蛇对蛇：已检测到移动（%.2fs），蛇头=%s 朝向=%s，进入逐帧转向'
                         '（实测平均帧间隔 %.0fms / %.1f fps，最小节拍 %.0fms）',
                         now - self._play_started_at, _fmt_cell(head), DIR_NAMES[state.direction],
                         dt_ms, fps, self.tick_interval * 1000.0)

        self._control(state, now, raw)

        # 0.3.7 C9：格周期样本落账（要求前后帧门控都 synced；_control 里 tracker.update 已刷新本帧 synced）
        if pending_sample is not None:
            p_dist, p_dt, p_same, p_fast = pending_sample
            per_cell = cell_period_sample(
                p_dist, p_dt, p_same,
                synced=bool(self._last_frame_synced and self.tracker.synced), fast=p_fast)
            if per_cell is not None:
                if p_fast:
                    self._cell_samples_fast.append(per_cell)
                    del self._cell_samples_fast[:-CELL_SAMPLE_MAX]
                    self._cell_dt_fast = sorted(self._cell_samples_fast)[len(self._cell_samples_fast) // 2]
                else:
                    self._cell_samples_slow.append(per_cell)
                    del self._cell_samples_slow[:-CELL_SAMPLE_MAX]
                    self._cell_dt_slow = sorted(self._cell_samples_slow)[len(self._cell_samples_slow) // 2]
        self._last_frame_synced = bool(self.tracker.synced)
        # 0.3.7 C10：写环形缓冲（纯内存 append，不写盘）
        self._record_ring(state, now, raw)

        if not self._moving and (now - self._play_started_at) >= START_TIMEOUT_S:
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end
            log.warning('蛇对蛇：按键 %.1fs 后蛇仍未移动（朝向=%s，每次按住 50ms），结束本局；请检查游戏窗口焦点与 WASD 键位配置',
                        START_TIMEOUT_S, DIR_NAMES[state.direction])
            return self.finish(False, 'not_moving')

        if now - self._last_status_log_at >= 5.0:
            self._last_status_log_at = now
            dt_ms = self._frame_dt_ema * 1000.0
            sync_pct = (100.0 * self._sync_ok_frames / self._sync_frames) if self._sync_frames > 0 else 0.0
            log.info('蛇对蛇：%.1fs 蛇头=%s 朝向=%s 长度=%d 帧率=%.1ffps（取帧 %.0fms / 视觉 %.0fms / 决策 %.1fms）'
                     ' 格周期=%.0fms(缓%.0f/快%.0f) 视觉=%s 紧急=%d 跨帧=%d 加速开合=%d 同步=%.0f%% 冻结=%d 不确定=%d'
                     ' 拒头=%d(食%d/力%d/固%d) 门控拒=%d 冻结拒=%d 兜底=%d 重同步=%d(拒头%d) 头龄=%.2fs 寻回=%d'
                     ' 目标=%s %s',
                     now - self._play_started_at, _fmt_cell(head), DIR_NAMES[state.direction],
                     len(state.player_body), (1000.0 / dt_ms) if dt_ms > 0 else 0.0,
                     self._grab_ms_ema, self._analyze_ms_ema, self._decide_ms_ema,
                     (self._cell_dt_ema * 1000.0) if self._cell_dt_ema > 0 else 0.0,
                     self._cell_dt_slow * 1000.0, self._cell_dt_fast * 1000.0,
                     '门控拒绝' if not self.tracker.synced else '门控一致',
                     self._urgent_turns, self._cross_turns, self._boost_switches, sync_pct,
                     self._stale_frames, self._inv_uncertain_frames,
                     self._head_rejects, self._head_reject_food, self._head_reject_power, self._head_reject_solid,
                     self.tracker.rejects, self.tracker.stale_rejects,
                     self._vision_safety_turns, self.tracker.resyncs, self.tracker.rejected_resyncs,
                     self.tracker.head_age(now), self._stall_frames,
                     _fmt_cell(self._last_action_target) if self._last_action_target is not None else '无',
                     self._ocr_panel.stat())

        if self.timed_out():
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end
            return self.finish(True, 'timeout', score=0)
        return self.tick_wait()

    # ------------------------------------------------------------ 逐帧控制
    def _analyze(self, screen: Any, ref_state: SnakeState | None,
                 move_only: bool = False) -> SnakeRawFrame:
        t0 = time.monotonic()
        raw = self.vision.analyze(screen, ref_state, move_only=move_only)
        ms = (time.monotonic() - t0) * 1000.0
        self._analyze_ms_ema = ms if self._analyze_ms_ema <= 0 else (self._analyze_ms_ema * 0.85 + ms * 0.15)
        return raw

    def _control(self, state: SnakeState, now: float, raw: SnakeRawFrame | None = None) -> None:
        """每一帧都调用：视觉为唯一权威（过观测门控后才采信），相邻格即决策，转向键立刻发（同格只发一次）。

        0.3.6 重写（针对 12-19 21:11 局「撞墙反应慢」）：
          1) 门控同步时：正常决策 + 硬护栏；
          2) **墙前 2 格预警**（lookahead_blocked，hot = 紧急 或 预警）：只要前方 1~2 格内是
             墙/障碍/自己身体，就按 hot 处理——绕过 phase 上限、允许同格 HOT_RESEND_S 补发；
             0.3.5 只看 1 格且非紧急受 phase 上限压制，贴墙那格相位已过 0.6 → 按键被压到撞墙；
          3) **失步兜底**（tracker.trustworthy=False）：不做常规决策，但本帧视觉蛇头仍参与
             `_vision_safety`：候选朝向（门控朝向 / 视觉朝向 / 蛇身位移朝向）任一「下一格不可进入」
             → 立即发逃命转向。0.3.5 失步帧直接 return，整整 4.8 秒看到墙也不动；
          4) 非 hot 转向仍遵守「phase > PHASE_SEND_MAX 不发」与「同格只发一次」。
        """
        head_r, head_c = state.player_body[0]
        cur_dir = int(state.direction)

        if not self._moving:
            if now - self._last_input_at >= START_TAP_INTERVAL_S:
                first = self._last_input_at < 0
                self._start_tap_count += 1
                self._send_direction(cur_dir, head_r, head_c, now)
                if first:
                    log.info('蛇对蛇：按 %s 启动移动（蛇头 %s，朝向=%s，按住 50ms）',
                             DIR_NAMES[cur_dir].upper(), _fmt_cell((head_r, head_c)), DIR_NAMES[cur_dir])
                elif self._start_tap_count % 4 == 1:
                    log.info('蛇对蛇：等待蛇移动，已重发 %s %d 次（%.1fs）',
                             DIR_NAMES[cur_dir].upper(), self._start_tap_count - 1, now - self._play_started_at)
            return

        # 格周期按当前加速档取对应档位的估计（只用来算 phase 护栏；两档独立、绝不混用）
        cell_dt = select_cell_dt(self._cell_dt_slow, self._cell_dt_fast, self._boost_down)
        self._cell_dt_ema = cell_dt

        # 假蛇头过滤：视觉蛇头落在「食物/道具」标签格 = 误识别；落在纯「SOLID」标签格 = 多半把敌蛇头
        # 当成了玩家蛇头（白眼配对允许 SOLID 格）。必须看 raw.labels：build_state 会把蛇头格在 grid
        # 里强写成 CELL_PLAYER，查 grid 什么都查不到。
        # 0.3.9 修复（S12）：① vision_head 只取 raw.head_cell（白眼确认过的原始视觉头）；raw.head_cell=None
        # 时 build_state 会用「离上帧头最近的橙色端点」猜个头（12-21 14:13 局猜出 (4,5)）——那只能给决策
        # 兜底，绝不能当视觉观测喂 tracker / _vision_safety（那局兜底就是拿 (4,5) 发了 UP 乱键）；
        # ② SOLID 格四邻还有 PLAYER 橙身（真头正从自己身上滑进过渡帧）→ 不拒，与 vision allow_solid 同口径。
        vision_head: tuple[int, int] | None = None
        raw_head = getattr(raw, 'head_cell', None) if raw is not None else None
        if raw_head is not None and 0 <= int(raw_head[0]) < state.rows and 0 <= int(raw_head[1]) < state.cols:
            vision_head = (int(raw_head[0]), int(raw_head[1]))
        rejected_head: tuple[int, int] | None = None
        if vision_head is not None:
            vr, vc = vision_head
            labels = getattr(raw, 'labels', None) if raw is not None else None
            reason: str | None = None
            if labels and 0 <= vr < len(labels) and 0 <= vc < len(labels[vr]):
                # 0.3.9 S15：把上次门控蛇头一起传进去 —— SOLID 格白眼离上次头太远（>2 格）一律按假头拒
                reason = head_reject_reason(labels, vr, vc, bool(state.invincible),
                                            prev_head=self.tracker.head)
            elif 0 <= vr < state.rows and 0 <= vc < state.cols:
                vcell = state.grid[vr][vc]
                if vcell == CELL_FOOD:
                    reason = 'food'
                elif vcell == CELL_POWER:
                    reason = 'power'
                elif vcell == CELL_SOLID and not state.invincible:
                    reason = 'solid'
            if reason is not None:
                # 0.3.9 S8：被拒头不直接丢弃 —— 交给门控走同一 pending 机制（连续 2 帧互相连续 → 硬同步）
                rejected_head = vision_head
                if reason == 'food':
                    self._head_reject_food += 1
                elif reason == 'power':
                    self._head_reject_power += 1
                else:
                    self._head_reject_solid += 1
                self._head_rejects += 1
                self._last_rejected_head = vision_head
                self._last_rejected_reason = reason
                self._last_rejected_at = now
                vision_head = None

        self.tracker.set_bounds(state.rows, state.cols)
        self.tracker.update(vision_head, cur_dir, state.player_body, now, cell_dt,
                            in_play=bool(self._moving), rejected_head=rejected_head)
        self._sync_frames += 1
        if self.tracker.synced:
            self._sync_ok_frames += 1
        if self.tracker.stale:
            self._stale_frames += 1
        if bool(getattr(state, 'inv_uncertain', False)):
            self._inv_uncertain_frames += 1
        if self.tracker.stale or bool(getattr(state, 'inv_uncertain', False)):
            # 0.3.8 S4：stale（同格冻结超时）/ inv_uncertain（彩虹态时限不确定）→ 不发转向、保持当前方向，
            # 也不发反向急转（真机 22:09 局就是在这两种状态下连发 20 条补发把蛇带进死路）
            self._apply_boost(False)
            return
        # 0.3.9 S9：头龄超时（门控卡在同一格/停在旧头超 max(0.6s, 3×cell_dt)）→ 强制进寻回模式
        stalled = self.tracker.stalled(now)
        if stalled:
            self._stall_frames += 1
        if not self.tracker.trustworthy or stalled:
            # 失步帧（含 S7 拒头帧 / S9 寻回头龄超时）：不做常规转向决策，但视觉保命兜底照挂 ——
            # 0.3.9 S7 起 _vision_safety 不再因 vision_head=None 早退（依次取原始眼对头 / tracker.head）
            self._vision_safety(state, vision_head, now, raw=raw)
            return
        state = self._tracked_state(state)
        head_r, head_c = state.player_body[0]
        cur_dir = int(state.direction)
        phase = self.tracker.phase(now)

        if bool(state.invincible) != self._invincible_on:
            self._invincible_on = bool(state.invincible)
            log.info('蛇对蛇：%s彩色无敌蛇身识别（蛇头=%s 长度=%d）',
                     '进入' if self._invincible_on else '退出', _fmt_cell((head_r, head_c)),
                     len(state.player_body))

        t_dec = time.monotonic()
        # 0.3.8 S5：彩虹态 + body_reliable=False（trace 断链、不再用 _dead_reckon 拼散点）→ 只按越界/墙硬检查，
        # 不拿不可信的 grid SOLID 做紧急判定；body_reliable=True 时维持原 invincible_straight_turn。
        wall_only = bool(state.invincible and not state.body_reliable)
        if wall_only:
            action: SnakeAction = SnakeAction(turn_to=None, boost=False, reason='invincible_wall_only')
        elif state.invincible:
            # 0.3.7 C8：彩虹无敌态不跑完整策略（身体/颜色不可信，旧版全盘 trace 把整盘当蛇身、转向乱飞撞自己）：
            # 只做「直行」；直行下一格 越界 / SOLID / 己身（tracked body 已并入 grid 这里再显式并入）才转向。
            extra_blocked = set(self.tracker.body or ()) | set(state.player_body)
            turn = invincible_straight_turn(state, cur_dir, extra_blocked)
            action = SnakeAction(turn_to=turn, boost=False, reason='invincible_straight')
        else:
            action = self.brain.decide(state)
        dec_ms = (time.monotonic() - t_dec) * 1000.0
        self._decide_ms_ema = dec_ms if self._decide_ms_ema <= 0 else (self._decide_ms_ema * 0.85 + dec_ms * 0.15)
        self._last_action_target = getattr(action, 'target', None)
        desired = int(action.turn_to) if action.turn_to is not None else cur_dir

        # 硬护栏：下一格是墙/障碍/敌蛇/自己身体 → 必须换道（brain 已排除不可入格；这里再兜底一次）
        if wall_only:
            # 0.3.8 S5：身体不可信 → 只判越界/墙
            urgent = wall_blocked(state, cur_dir)
            warn = (not urgent) and wall_lookahead_blocked(state, cur_dir, CELL_WARN_AHEAD)
        else:
            urgent = next_cell_blocked(state, cur_dir)
            # 0.3.6 墙前 2 格预警：还没贴墙就把转向发出去，给按键生效留 1~2 格缓冲
            warn = (not urgent) and lookahead_blocked(state, cur_dir, CELL_WARN_AHEAD)
        hot = urgent or warn
        if hot and (desired == cur_dir or desired == OPPOSITE[cur_dir]
                    or (not wall_only and next_cell_blocked(state, desired))):
            # 0.3.7 C7-2：彩虹无敌态禁用基于身体/格内容的转向，只按越界/墙逃命
            esc = wall_escape_dir(state, cur_dir) if state.invincible else self._escape_dir(state, cur_dir)
            if esc is not None:
                desired = esc

        # 要转向的这一帧立刻松开加速键（加速档 90ms/格 里转向键极难落在正确格边界）
        was_boost = self._boost_down
        self._apply_boost(bool(action.boost) and desired == cur_dir and not hot)
        if self._boost_down != was_boost:
            self.tracker.set_speed(
                select_cell_dt(self._cell_dt_slow, self._cell_dt_fast, self._boost_down), time.monotonic())

        if desired == cur_dir:
            return
        if desired == OPPOSITE[cur_dir]:
            return  # 视觉异常时的保护：绝不反向

        # 非 hot 转向：已到格末就不发（发晚了会落到下一格才生效 → 可能把蛇转进障碍）
        if not hot and phase > PHASE_SEND_MAX:
            return
        same_cell = self._cmd_lock_cell == (head_r, head_c)
        if same_cell:
            # 0.3.9 S16：同一格内已发过转向键 → 不再改主意发另一个方向（要换也等蛇头走到下一格）。
            # 旧版只按 (头,方向) 计补发次数：desired 一变就重置计数、立刻发出去 → 同格 RIGHT→LEFT 互相打架。
            if self._cmd_lock_dir is not None and int(desired) != int(self._cmd_lock_dir):
                return
            # 同格已发过：普通转向等蛇头离开这一格；hot 时允许隔 HOT_RESEND_S 补发，
            # 但 0.3.8 S4 加了上限：同 (头,方向) ≤ HOT_RESEND_MAX 次 + 全局 ≥ HOT_RESEND_GLOBAL_S 间隔
            if not hot or (now - self._cmd_lock_at) < HOT_RESEND_S:
                return
            rkey = (head_r, head_c, desired)
            if self._hot_resend_key != rkey:
                self._hot_resend_key = rkey
                self._hot_resend_count = 0
            if self._hot_resend_count >= HOT_RESEND_MAX:
                return
            if (now - self._last_hot_resend_at) < HOT_RESEND_GLOBAL_S:
                return
        if now - self._last_input_at < TURN_INPUT_COOLDOWN_S:
            return

        if hot:
            self._urgent_turns += 1
            if same_cell:
                self._hot_resend_count += 1
                self._last_hot_resend_at = now
        else:
            # 换头/新格首发的普通转向：补发计数清零
            self._hot_resend_key = None
            self._hot_resend_count = 0
        self._send_direction(desired, head_r, head_c, now)
        self._cmd_lock_cell = (head_r, head_c)
        self._cmd_lock_at = now
        self._cmd_lock_dir = int(desired)
        if urgent:
            tag = '，紧急转向' + ('（补发）' if same_cell else '')
        elif warn:
            tag = '，墙前预警转向' + ('（补发）' if same_cell else '')
        else:
            tag = ''
        log.info('蛇对蛇：%.2fs 蛇头(%d,%d) %s→%s（长度 %d，相位 %+.2f，%s%s）',
                 now - self._play_started_at, head_r, head_c,
                 DIR_NAMES[cur_dir].upper(), DIR_NAMES[desired].upper(),
                 len(state.player_body), phase * 2.0 - 1.0, '加速中' if self._boost_down else '常速',
                 tag)

    def _vision_safety(self, state: SnakeState, vision_head: tuple[int, int] | None, now: float,
                       raw: SnakeRawFrame | None = None) -> None:
        """门控失步时的视觉保命兜底（0.3.7 C7 重写）：前方不可进入 → 立即发逃命转向。

        0.3.9 S7：**去掉 `vision_head is None` 早退**（真机 12-21 09:09 局：门控最后 2.5s 拒头 45 次，
        vision_head 全是 None → 兜底整段哑火 → 一条键都没发就撞了）。候选头依次取：
        `vision_head` → 被拒前原始眼对头（`raw.head_cell`）→ `tracker.head`；
        候选朝向 = 门控朝向（tracker.dir）/ 视觉朝向（state.direction）/ 蛇身位移朝向（body[0]-body[1]）。
        - 触发条件（C7-1）必须含**身体**：越界 / 墙 / SOLID / 下一格 ∈ `tracked body ∪ vision body`
          （0.3.6 只看 grid，撞自己时身体格在 grid 里是 EMPTY → 不出手）；
        - 彩虹无敌态（C7-2）：**不能无条件 return，也不能拿失真的身体转向** → 只保留越界/墙硬检查
          （wall_safety_turn），禁用基于身体/视觉格内容的转向；
        - 去重（C7-3）：同一 (头, 逃命方向) 去重窗口 VISION_SAFETY_DEDUP_S（120ms），窗口外允许补发
          （该转向被后续命令覆盖后还能再发，不会卡死）。
        """
        # 0.3.9 修复3（12-21 14:44 局「空地里疯狂换方向」）：兜底判定只认「本帧眼睛确认到的蛇头」；
        # 盲帧（raw.head_cell=None）不拿失步时滞后的门控头/猜的橙色端点乱转 —— 头已前移 1~3 格，
        # 滞后格子「前方」其实是自己的身子 → 几乎每帧误报 → 一路假急转（该局 2s 内 13 条命令 6 条兜底）。
        # 盲帧仅在门控头龄真的超时（stalled）才退回本帧视觉状态头兜底。判定口径见 pick_safety_head。
        body_head = state.player_body[0] if state.player_body else None
        head, head_src = pick_safety_head(vision_head, body_head, self.tracker.head,
                                          bool(self.tracker.stalled(now)))
        if head is None:
            return
        hr, hc = head
        if not (0 <= hr < state.rows and 0 <= hc < state.cols):
            return
        # 候选头与 vision state 的蛇头不一致时，构造一个以候选头为蛇头的浅拷贝参与判定
        sstate = state
        if not state.player_body or state.player_body[0] != head:
            rest = [c for c in state.player_body if c != head]
            sstate = replace(state, player_body=[head] + rest)
        cands: list[int] = []

        def _add(d: int | None) -> None:
            if d is not None and 0 <= int(d) < 4 and int(d) not in cands:
                cands.append(int(d))

        _add(int(state.direction))          # 本帧视觉朝向（眼睛给的）最可信，放第一个
        body = sstate.player_body
        if len(body) >= 2:
            dr = body[0][0] - body[1][0]
            dc = body[0][1] - body[1][1]
            if dr or dc:
                _add(_axis_dir(dr, dc))
        _add(self.tracker.dir)              # 门控朝向放最后：失步时可能滞后于真实朝向
        if not cands:
            return
        if state.invincible:
            res = wall_safety_turn(sstate, cands, head)
        else:
            # 0.3.9 修复3：不再并入 tracker.body —— 走到这一支说明门控本来就失步，tracker.body 是旧蛇身，
            # 早已腾空的格子会被当成「前方不可进入」→ 假急转（14:44 局 10.69s 在 (15,19) 被旧身格
            # (15,18) 坑成 LEFT 不可进入，发了假 UP 钻进死胡同送命）。本帧视觉蛇身已在 sstate.grid 标 PLAYER。
            res = safety_turn(sstate, cands)
        if res is None:
            return
        blocked_dir, esc = res
        key = (hr, hc, int(esc))
        if self._vision_safety_key == key and (now - self._vision_safety_at) < VISION_SAFETY_DEDUP_S:
            return
        if now - self._last_input_at < TURN_INPUT_COOLDOWN_S:
            return
        self._vision_safety_key = key
        self._vision_safety_at = now
        self._urgent_turns += 1
        self._vision_safety_turns += 1
        self._send_direction(esc, hr, hc, now)
        self._cmd_lock_cell = (hr, hc)
        self._cmd_lock_at = time.monotonic()
        self._cmd_lock_dir = int(esc)
        log.info('蛇对蛇：%.2fs 蛇头(%d,%d) %s→%s（长度 %d，视觉兜底[源头=%s]：门控失步但前方%s%s不可进入）',
                 now - self._play_started_at, hr, hc,
                 DIR_NAMES[blocked_dir].upper(), DIR_NAMES[esc].upper(),
                 len(sstate.player_body), head_src,
                 '越界/墙' if state.invincible else '', DIR_NAMES[blocked_dir].upper())

    @staticmethod
    def _escape_dir(state: SnakeState, cur_dir: int) -> int | None:
        """紧急兜底：当前朝向下一格不可进入时，挑一个能走的转向（优先不反向的）。"""
        return escape_dir(state, cur_dir)

    def _tracked_state(self, state: SnakeState) -> SnakeState:
        """用门控后的蛇头/朝向/蛇身重建状态（视觉蛇身格与门控一致时基本等价）。"""
        head = self.tracker.head
        if head is None:
            return state
        body = self.tracker.body or [head]
        rows, cols = state.rows, state.cols
        body = [(r, c) for (r, c) in body if 0 <= r < rows and 0 <= c < cols] or [head]
        grid = [row[:] for row in state.grid]
        body_set = set(body)
        for r in range(rows):
            for c in range(cols):
                if grid[r][c] == CELL_PLAYER and (r, c) not in body_set:
                    grid[r][c] = CELL_EMPTY
        for (r, c) in body:
            if 0 <= r < rows and 0 <= c < cols:
                grid[r][c] = CELL_PLAYER
        return SnakeState(
            rows=rows,
            cols=cols,
            grid=grid,
            player_body=body,
            direction=int(self.tracker.dir),
            invincible=bool(state.invincible),
            length=max(1, len(body)),
            frame_id=state.frame_id,
            head_pos=state.head_pos,
            enemy_heads=list(state.enemy_heads),
            cell_dt=float(self._cell_dt_ema or 0.0),
            frame_dt=float(self._frame_dt_ema or 0.0),
            body_reliable=bool(state.body_reliable),
            inv_uncertain=bool(state.inv_uncertain),
        )

    def _send_direction(self, direction: int, head_r: int, head_c: int, now: float) -> None:
        # 异步按住 50ms：后台线程发送，不阻塞取帧/视觉/决策循环（旧版同步 sleep 50ms 会直接拖慢下一帧）
        direction_name = DIR_NAMES[direction]
        key = self.key_map().get(direction_name) or direction_name
        self.driver.tap_async(key)
        self._last_input_at = time.monotonic()
        self._last_input_cell = (head_r, head_c)
        self._last_input_dir = int(direction)
        self._last_cmd = {'dir': direction_name, 'cell': [head_r, head_c],
                          't': round(self._last_input_at - self._play_started_at, 3)}

    def _apply_boost(self, boost: bool) -> None:
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        try:
            if boost and not self._boost_down:
                # 0.3.9 修复：刚松开加速 ≤BOOST_REON_COOLDOWN_S 内不再立刻按住（抑制直行/障碍边界上的 ON/OFF 抖动）
                if time.monotonic() - self._boost_switched_at < BOOST_REON_COOLDOWN_S:
                    return
                self.driver.key_down(attack_key)
                self._boost_down = True
                self._boost_switches += 1
                self._boost_switched_at = time.monotonic()
                if self._moving:
                    log.info('蛇对蛇：加速 ON（直行净空）')
            elif not boost and self._boost_down:
                self.driver.key_up(attack_key)
                self._boost_down = False
                self._boost_switches += 1
                self._boost_switched_at = time.monotonic()
                if self._moving:
                    log.info('蛇对蛇：加速 OFF（减速待转/靠近障碍或无敌阶段）')
        except Exception:
            log.error('蛇对蛇：切换加速键失败', exc_info=True)

    # ------------------------------------------------------------ 丢帧/结算
    def _on_state_lost(self, screen: Any, now: float, raw: SnakeRawFrame,
                       forced_reason: str | None = None) -> OperationRoundResult:
        if self._lost_since <= 0:
            self._lost_since = now
            self._last_frame_synced = False   # C9：丢失帧后「上一帧 synced」不再成立
            self._release_boost()
            if forced_reason is not None:
                reason = forced_reason
            elif raw.board is None:
                reason = '未检测到棋盘'
            elif raw.player_cell_count < 2:
                reason = f'玩家蛇身格数不足({raw.player_cell_count})'
            else:
                reason = '未确认蛇头朝向（白色眼睛/蛇身端点均未匹配）'
            dt_ms = self._frame_dt_ema * 1000.0
            log.info('蛇对蛇：画面中暂时丢失玩家蛇（%s，实测帧间隔 %.0fms），等待恢复或结算', reason, dt_ms)
            self._save_debug_once(screen, 'snake_lost', force=True)
            # 0.3.7 C10：首次丢失 = 疑似死亡 → 把最近 2 秒逐帧环形缓冲落盘一次（之后不重复写）
            self._dump_ring(now)
        # 0.3.5：丢失期间不再用「运动模型」盲开车——那正是两局撞墙的导火索（模型蛇头跑偏后
        # 在 (24,15) 朝下又急转，实际蛇早已贴墙/已结算）。视觉丢了就只等恢复或结算：不改方向、不按加速。
        lost_for = now - self._lost_since

        # 丢失持续一小段时间后才做结算 OCR（可能是特效/闪烁/过场）
        if lost_for >= LOST_CHECK_DELAY_S and now >= self._next_ocr_at:
            self._next_ocr_at = now + LOST_OCR_INTERVAL_S
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end

        if lost_for >= LOST_FAIL_SECONDS:
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end
            log.warning('蛇对蛇：超过 %.0fs 无法识别玩家蛇，结束本局', LOST_FAIL_SECONDS)
            return self.finish(False, 'player_lost')

        if self.timed_out():
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end
            return self.finish(True, 'timeout', score=0)
        return self.tick_wait()

    def _release_boost(self) -> None:
        if self._boost_down:
            try:
                attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
                self.driver.key_up(attack_key)
            except Exception:
                log.error('蛇对蛇：松开加速键失败', exc_info=True)
            self._boost_down = False
            self._boost_switched_at = time.monotonic()
            self.tracker.set_speed(
                select_cell_dt(self._cell_dt_slow, self._cell_dt_fast, False), self._boost_switched_at)

    def _check_end_screen(self, screen: Any, now: float | None = None) -> OperationRoundResult | None:
        """OCR 检测真正的结算画面；命中才结束本局并解析成绩。

        ROI 优先：先 OCR 中央面板带（结算面板文字都在这里，面积只有整屏约 1/4，还带指纹缓存）；
        没命中才按 FULL_OCR_INTERVAL_S 节流跑一次整屏兜底，避免丢帧期间每 0.55s 跑一次 1080p 整屏 OCR。
        """
        now = time.monotonic() if now is None else float(now)
        words = self._ocr_panel.words(self.ctx, screen, rel_roi(screen, RESULT_PANEL_ROI), now=now)
        if not has_any_keyword([t for t, _, _ in words], END_WORDS):
            if now - self._last_full_ocr_at < FULL_OCR_INTERVAL_S:
                return None
            self._last_full_ocr_at = now
            words = self._ocr_full.words(self.ctx, screen, None, now=now)
            if not has_any_keyword([t for t, _, _ in words], END_WORDS):
                return None
        score = extract_score_from_words(words)
        roi_words: list[tuple[str, float, float]] = []
        if score <= 0:
            # 结算成绩行单独再 OCR 一次（整屏 OCR 偶尔漏读艺术字/数字）
            roi = self._scaled_roi(screen, RESULT_SCORE_ROI)
            roi_words = ocr_words_with_pos(self.ctx, screen, roi=roi)
            score2 = extract_score_from_words(roi_words)
            if score2 > 0:
                score = score2
        log.info('蛇对蛇：结算 OCR 词 %s；成绩区词 %s（%s / %s）',
                 _fmt_words(words), _fmt_words(roi_words), self._ocr_panel.stat(), self._ocr_full.stat())
        self._save_debug_once(screen, 'snake_end', force=False)
        self._dump_ring(now)
        log.info('蛇对蛇：识别到结算画面，本局得分=%d', score)
        return self.finish(True, 'ended', score=score)

    # ------------------------------------------------------------ 0.3.7 C10 诊断环形缓冲
    def _record_ring(self, state: SnakeState, now: float, raw: SnakeRawFrame | None = None) -> None:
        """把本帧的关键信息记进内存环形缓冲（最近 RING_SECONDS 秒，纯内存不写盘）。

        每帧：视觉蛇头/朝向/蛇身 + 门控状态 + 最近一次发出的命令。死亡/丢失时由 `_dump_ring` 落盘一次。
        0.3.9 S10：另带「最近被拒头位置 + 原因」「原始眼对头（raw.head_cell）」「橙色格列表」「头龄」。
        """
        try:
            body = [[int(r), int(c)] for (r, c) in state.player_body[:RING_BODY_LIMIT]]
            orange: list[list[int]] = []
            raw_head: list[int] | None = None
            food_cells: list[list[int]] = []
            power_cells: list[list[int]] = []
            spike_cells: list[list[int]] = []
            if raw is not None:
                if raw.head_cell is not None:
                    raw_head = [int(raw.head_cell[0]), int(raw.head_cell[1])]
                labels = raw.labels or []
                for rr in range(len(labels)):
                    row = labels[rr]
                    for cc in range(len(row)):
                        if row[cc] == 'PLAYER':
                            orange.append([int(rr), int(cc)])
                            if len(orange) >= RING_BODY_LIMIT:
                                break
                        elif row[cc] == 'FOOD':
                            food_cells.append([int(rr), int(cc)])
                        elif row[cc] == 'POWER':
                            power_cells.append([int(rr), int(cc)])
                    if len(orange) >= RING_BODY_LIMIT:
                        break
                # 0.3.9 S19：刺球格与食物/道具格都进环缓冲，方便实机逐帧核对位置
                spike_cells = [[int(r), int(c)] for (r, c) in (raw.spike_cells or [])]
            age = self.tracker.head_age(now)
            rec = {
                't': round(now - self._play_started_at, 3),
                'head': [int(state.player_body[0][0]), int(state.player_body[0][1])],
                'dir': int(state.direction),
                'len': len(state.player_body),
                'inv': bool(state.invincible),
                'brel': bool(state.body_reliable),
                'invunc': bool(state.inv_uncertain),
                'body': body,
                'raw_head': raw_head,
                'orange': orange,
                # 0.3.9 S19/S20：本帧 FOOD/POWER 格（连通域质心归格后）与刺球格（2×2）——逐帧核对位置/偏移用
                'food': food_cells,
                'power': power_cells,
                'spike': spike_cells,
                'rej_head': list(self._last_rejected_head) if self._last_rejected_head is not None else None,
                'rej_why': self._last_rejected_reason,
                'age': round(age, 3),
                'trk': {
                    'head': list(self.tracker.head) if self.tracker.head is not None else None,
                    'dir': int(self.tracker.dir),
                    'synced': bool(self.tracker.synced),
                    'trust': bool(self.tracker.trustworthy),
                    'stale': bool(self.tracker.stale),
                    'rejects': int(self.tracker.rejects),
                    'resyncs': int(self.tracker.resyncs),
                    'stale_rejects': int(self.tracker.stale_rejects),
                    'rej_resyncs': int(self.tracker.rejected_resyncs),
                    'age': round(age, 3),
                    'stalled': bool(self.tracker.stalled(now)),
                },
                'boost': bool(self._boost_down),
                'cmd': self._last_cmd,
                'target': list(self._last_action_target) if self._last_action_target is not None else None,
            }
            self._ring.append(rec)
            cutoff = now - self._play_started_at - RING_SECONDS
            drop = 0
            for i, old in enumerate(self._ring):
                if old['t'] >= cutoff:
                    break
                drop = i + 1
            if drop > 0:
                del self._ring[:drop]
            if len(self._ring) > RING_MAX_RECORDS:
                del self._ring[:len(self._ring) - RING_MAX_RECORDS]
        except Exception:
            # 诊断缓冲绝不能影响主循环
            pass

    def _dump_ring(self, now: float) -> None:
        """死亡/丢失时把环形缓冲落盘一次（`debug/snake_ring_*.json`）；同一局最多写一次。"""
        if self._ring_dumped or not self._ring:
            return
        self._ring_dumped = True
        try:
            data_dir = self.ctx.get_plugin_data_dir(const.APP_ID) / const.DEBUG_DIR_NAME
            data_dir.mkdir(parents=True, exist_ok=True)
            file_path = data_dir / f'snake_ring_{int(time.time() * 1000)}.json'
            payload = {
                'saved_at': round(now - self._play_started_at, 3),
                'frames': len(self._ring),
                'seconds': RING_SECONDS,
                'records': self._ring,
            }
            file_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            log.info('蛇对蛇：诊断环形缓冲已落盘 %s（%d 帧 / 最近 %.1fs）', str(file_path), len(self._ring), RING_SECONDS)
        except Exception:
            log.error('蛇对蛇：诊断环形缓冲落盘失败', exc_info=True)

    # ------------------------------------------------------------ 辅助
    def _handle_continue(self, hit: tuple[str, float, float]) -> None:
        text, cx, cy = hit
        if '任意键' in text:
            log.info('蛇对蛇：按空格处理「%s」', text)
            try:
                self.driver.tap('space')
            except Exception:
                log.error('蛇对蛇：按空格失败', exc_info=True)
        else:
            log.info('蛇对蛇：点击「%s」(%d, %d)', text, int(cx), int(cy))
            self.ctx.controller.click(Point(int(cx), int(cy)))
        time.sleep(0.5)

    def _save_debug_once(self, screen: Any, name: str, force: bool = False) -> None:
        if name in self._debug_flags:
            return
        if not force and not bool(getattr(self.config, 'debug_save_frames', False)):
            return
        self._debug_flags.add(name)
        save_debug_frame(self.ctx, screen, name)

    @staticmethod
    def _scaled_roi(screen: Any, roi: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        try:
            h, w = screen.shape[:2]
        except Exception:
            return roi
        sx = float(w) / 1920.0
        sy = float(h) / 1080.0
        x1, y1, x2, y2 = roi
        return (int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy))

    @staticmethod
    def _pos_distance(a: tuple[float, float] | None, b: tuple[float, float] | None) -> float:
        if a is None or b is None:
            return 0.0
        return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _fmt_cell(cell: tuple[int, int]) -> str:
    return f'({cell[0]},{cell[1]})'


def _fmt_words(words: list[tuple[str, float, float]], limit: int = 40) -> str:
    if not words:
        return '[]'
    texts = [str(t) for t, _, _ in words[:limit]]
    more = '' if len(words) <= limit else f'...(+{len(words) - limit})'
    return '[' + ' | '.join(texts) + ']' + more
