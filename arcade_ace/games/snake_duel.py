"""蛇对蛇操作：高频逐帧闭环（白眼追踪蛇头 → 连续坐标判断相位 → 及时转向 → 结算识别）。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.snake_vision import SnakeRawFrame, SnakeVision
from .base import BaseArcadeGameOp, RoiOcr, find_word_pos, ocr_words_with_pos, rel_roi
from .score_parse import extract_score_from_words, has_any_keyword
from .snake_brain import (CELL_EMPTY, CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, DIR_NAMES, DIR_VEC,
                          OPPOSITE, SnakeAction, SnakeBrain, SnakeState, next_cell_blocked)
from .snake_tracker import SnakeTracker, cell_period_sample, select_cell_dt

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
LOST_MODEL_DRIVE_S = 6.0       # 丢失视觉期间仍用运动模型继续避障的时长
LOAD_TIMEOUT_SECONDS = 45.0    # 等待棋盘与玩家蛇出现的最大时长
START_TIMEOUT_S = 8.0          # 按下启动方向后仍未观察到移动的最长时间

START_TAP_INTERVAL_S = 0.28    # 启动阶段重复点按当前朝向的间隔
TURN_INPUT_COOLDOWN_S = 0.055  # 两次方向输入的最小间隔（防止按键在队列里堆积）
URGENT_TURN_COOLDOWN_S = 0.10  # 紧急转向（下一格是墙/身子）的重复发键间隔：大于 50ms 按住时长，不堆积队列
URGENT_PHASE_MIN = 0.10        # 紧急转向允许的最早相位：刚过格边界 10%，避免把上一格的转向覆盖掉
# 相位窗口自适应（0.3.2 真机复盘：加速后每格 86ms、一帧 57ms → 帧相位步进 0.66 格 >
# 固定窗口 0.30~0.82 的宽度 0.52 → 有格子整格没有合法帧 → 漏转；且 0.82 上沿留给发键的时间太短）
TURN_PHASE_MIN_FLOOR = 0.22    # 窗口下沿：防「刚到格边界就发」把上一格的转向覆盖掉
TURN_PHASE_MAX_CEIL = 0.88     # 窗口上沿硬上限
INPUT_LEAD_S = 0.035           # 发键到生效的预留时间（≈一个游戏帧 16ms + 输入延迟）→ 上沿 = 1 - INPUT_LEAD_S/cell_dt
                               # （标定：慢速 190ms/格时 = 0.82，与旧常量 PHASE_TURN_MAX 一致；真机 19ms 余量时已撞墙）
START_OCR_DELAY_S = 0.8        # 开局等待：前这么久不跑 OCR（一定是加载/开场动画，不可能弹「点击空白处继续」）
CELL_SAMPLE_MAX = 7            # 每档格周期样本窗口（常速/加速各自独立取中位数，绝不混采）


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
        self._last_urgent_log_at: float = -1e9
        self._urgent_mem: tuple[int, int, int] | None = None   # (row, col, dir)：同格同向只急一次
        # 相位/同步诊断
        self._last_phase: float | None = None
        self._cross_turns: int = 0
        self._sync_ok_frames: int = 0
        self._sync_frames: int = 0
        # 加速切换与格周期样本（常速 / 加速两档分开估计，各自取中位数）
        self._boost_switches: int = 0
        self._boost_switched_at: float = -1e9
        self._cell_samples_slow: list[float] = []
        self._cell_samples_fast: list[float] = []
        self._cell_dt_slow: float = 0.0
        self._cell_dt_fast: float = 0.0
        self._sample_boost_state: bool = False   # 上一个蛇头观测时的加速档位（判定「这一格全程同档」）
        self._head_rejects: int = 0     # 视觉蛇头落在 FOOD/POWER/SOLID 标签格被拒的次数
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
        self._last_phase = None
        self._urgent_mem = None
        self._urgent_turns = 0
        self._cross_turns = 0
        self._sync_ok_frames = 0
        self._sync_frames = 0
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
        self._save_debug_once(screen, 'snake_board', force=False)
        log.info('蛇对蛇：识别到棋盘 %dx%d，玩家蛇长度=%d 蛇头=%s 朝向=%s 眼睛=%s',
                 state.cols, state.rows, len(state.player_body), _fmt_cell(state.player_body[0]),
                 DIR_NAMES[state.direction], raw.eyes_detected)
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
        raw = self._analyze(screen, ref_state)
        state = self.vision.build_state(raw, ref_state) if raw.ok else None
        hud_gone = self._hud_missing_since > 0 and (now - self._hud_missing_since) >= 0.30
        if state is None or hud_gone:
            return self._on_state_lost(screen, now, raw, '计分板消失' if hud_gone and state is not None else None)

        if self._lost_since > 0:
            log.info('蛇对蛇：画面恢复（丢失 %.2fs，第 %d 帧重新捕获蛇头 %s）',
                     now - self._lost_since, self._state_frames, _fmt_cell(state.player_body[0]))
            self._lost_since = 0.0
            self._next_ocr_at = 0.0
        self._state_frames += 1
        self._prev_state = state

        head = state.player_body[0]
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
            # 只收「相邻 1 格」且「这一格全程同一档位（期间没切过加速）」的样本，两档各自取中位数。
            same_regime = (self._sample_boost_state == self._boost_down
                           and self._boost_switched_at < self._last_head_at)
            per_cell = cell_period_sample(dist, dt, same_regime)
            if per_cell is not None:
                if self._boost_down:
                    self._cell_samples_fast.append(per_cell)
                    del self._cell_samples_fast[:-CELL_SAMPLE_MAX]
                    self._cell_dt_fast = sorted(self._cell_samples_fast)[len(self._cell_samples_fast) // 2]
                else:
                    self._cell_samples_slow.append(per_cell)
                    del self._cell_samples_slow[:-CELL_SAMPLE_MAX]
                    self._cell_dt_slow = sorted(self._cell_samples_slow)[len(self._cell_samples_slow) // 2]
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
                     ' 格周期=%.0fms(缓%.0f/快%.0f) 视觉=%s 紧急=%d 跨帧=%d 加速开合=%d 同步=%.0f%% 拒头=%d %s',
                     now - self._play_started_at, _fmt_cell(head), DIR_NAMES[state.direction],
                     len(state.player_body), (1000.0 / dt_ms) if dt_ms > 0 else 0.0,
                     self._grab_ms_ema, self._analyze_ms_ema, self._decide_ms_ema,
                     (self._cell_dt_ema * 1000.0) if self._cell_dt_ema > 0 else 0.0,
                     self._cell_dt_slow * 1000.0, self._cell_dt_fast * 1000.0,
                     '偏离模型' if not self.tracker.synced else '与模型一致',
                     self._urgent_turns, self._cross_turns, self._boost_switches, sync_pct,
                     self._head_rejects, self._ocr_panel.stat())

        if self.timed_out():
            end = self._check_end_screen(screen, now)
            if end is not None:
                return end
            return self.finish(True, 'timeout', score=0)
        return self.tick_wait()

    # ------------------------------------------------------------ 逐帧控制
    def _analyze(self, screen: Any, ref_state: SnakeState | None) -> SnakeRawFrame:
        t0 = time.monotonic()
        raw = self.vision.analyze(screen, ref_state)
        ms = (time.monotonic() - t0) * 1000.0
        self._analyze_ms_ema = ms if self._analyze_ms_ema <= 0 else (self._analyze_ms_ema * 0.85 + ms * 0.15)
        return raw

    def _control(self, state: SnakeState, now: float, raw: SnakeRawFrame | None = None) -> None:
        """每一帧都调用：未启动时反复点当前朝向；已移动后由运动模型给出蛇头/相位再决策。"""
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

        # 运动模型：视觉只做校正，蛇头/朝向/蛇身以模型为准（每格 1~2 帧时视觉会跳到食物/敌蛇上）
        # 格周期按当前加速档取对应档位的估计（常速/加速两档各自独立，绝不混用）
        cell_dt = select_cell_dt(self._cell_dt_slow, self._cell_dt_fast, self._boost_down)
        self._cell_dt_ema = cell_dt
        vision_head: tuple[int, int] | None = state.player_body[0]
        # 视觉蛇头落在「食物/道具」标签格 = 误识别（自己的头不会在食物格里）；落在「SOLID」标签格 =
        # 多半是把敌蛇头当成了玩家蛇头（白眼配对允许 SOLID 格，敌蛇同样是白眼+紫色身体）——非无敌态
        # 真蛇头不会在 SOLID 格。两种情况都喂 None：模型按时间继续推进，不被假头带偏（撞敌人的来源）。
        # 必须看 raw.labels：build_state 会把蛇头格在 grid 里强写成 CELL_PLAYER，查 grid 什么都查不到。
        if vision_head is not None:
            vr, vc = vision_head
            lab: str | None = None
            labels = getattr(raw, 'labels', None) if raw is not None else None
            if labels and 0 <= vr < len(labels) and 0 <= vc < len(labels[vr]):
                lab = labels[vr][vc]
            elif 0 <= vr < state.rows and 0 <= vc < state.cols:
                vcell = state.grid[vr][vc]
                if vcell in (CELL_FOOD, CELL_POWER):
                    lab = 'FOOD'
                elif vcell == CELL_SOLID:
                    lab = 'SOLID'
            if lab in ('FOOD', 'POWER') or (lab == 'SOLID' and not state.invincible):
                vision_head = None
                self._head_rejects += 1
        self.tracker.set_bounds(state.rows, state.cols)
        self.tracker.update(vision_head, cur_dir, state.player_body, now, cell_dt)
        self._sync_frames += 1
        if self.tracker.synced:
            self._sync_ok_frames += 1
        state = self._model_state(state)
        head_r, head_c = state.player_body[0]
        cur_dir = int(state.direction)
        # 每帧记录相位（包括「不需要转向」的帧）：跨帧补发要比较上一帧相位
        phase = self.tracker.phase(now)
        prev_phase = self._last_phase
        self._last_phase = phase

        if bool(state.invincible) != self._invincible_on:
            self._invincible_on = bool(state.invincible)
            log.info('蛇对蛇：%s彩色无敌蛇身识别（蛇头=%s 长度=%d）',
                     '进入' if self._invincible_on else '退出', _fmt_cell((head_r, head_c)),
                     len(state.player_body))

        t_dec = time.monotonic()
        action: SnakeAction = self.brain.decide(state)
        dec_ms = (time.monotonic() - t_dec) * 1000.0
        self._decide_ms_ema = dec_ms if self._decide_ms_ema <= 0 else (self._decide_ms_ema * 0.85 + dec_ms * 0.15)
        desired = int(action.turn_to) if action.turn_to is not None else cur_dir
        # 要转向的这一帧立刻松开加速键：加速档（≈90ms/格）里转向窗口只有一帧宽，先松键降回常速档
        # （≈190ms/格，tracker 按格内进度换算时钟不跳相位），后续帧的转向键才有时间在格边界落地
        was_boost = self._boost_down
        self._apply_boost(bool(action.boost) and desired == cur_dir)
        if self._boost_down != was_boost:
            # 加速开/关的瞬间换算模型时钟（不能等下一帧用旧档时间算相位 → 相位顶满、提前推进一格）
            self.tracker.set_speed(
                select_cell_dt(self._cell_dt_slow, self._cell_dt_fast, self._boost_down), time.monotonic())

        if desired == cur_dir:
            return
        if desired == OPPOSITE[cur_dir]:
            return  # 视觉异常时的保护：绝不反向

        # 相位窗口按「帧间隔 / 格周期」自适应：帧相位步进 step 若大于窗口宽度就会整格漏窗
        # （加速 86ms/格、57ms/帧 → step=0.66 > 旧窗口 0.52），窗口必须随帧率/格速伸缩。
        frame_dt = self._frame_dt_ema if self._frame_dt_ema > 0 else INPUT_LEAD_S
        step = min(0.95, frame_dt / max(0.04, cell_dt))
        turn_min = min(0.38, max(TURN_PHASE_MIN_FLOOR, 0.5 * step))
        turn_max = min(TURN_PHASE_MAX_CEIL, max(turn_min + 0.08, 1.0 - INPUT_LEAD_S / max(0.04, cell_dt)))

        # 紧急转向：沿当前朝向的下一格就是墙/障碍/自己身子 → 不等相位窗口，也不受「一格一转向」限制
        urgent = next_cell_blocked(state, cur_dir)
        cross = False
        if urgent:
            # 只有「模型与视觉没有在打架」时紧急转向才可信：模型超前/矛盾时"下一格是墙"多半是错位的
            # 假警报，提前发键反而会把蛇早一格转走（日志里相位 -0.19 / +0.07 的紧急转向都是这样）
            if not self.tracker.trustworthy:
                return
            if self._urgent_mem == (head_r, head_c, desired):
                return                      # 同一格同一方向只急一次（旧版在同一格连发 1 秒）
            if now - self._last_input_at < URGENT_TURN_COOLDOWN_S:
                return
            # 相位太低（刚到格边界）也不发：此刻上一格的转向可能还没被游戏消费，抢发会把上一个键覆盖掉
            if phase < URGENT_PHASE_MIN:
                return
            self._urgent_turns += 1
            self._urgent_mem = (head_r, head_c, desired)
        else:
            in_window = self.tracker.can_turn(now, turn_min, turn_max)
            # 跨帧补发：上一帧还在窗口下沿之前、这一帧已经越过上沿 = 本格没有任何合法帧 → 最后机会，立刻发
            cross = (not in_window and self.tracker.pending is None and prev_phase is not None
                     and prev_phase < turn_min and phase > turn_max)
            if not in_window and not cross:
                return
            if cross:
                self._cross_turns += 1
            if now - self._last_input_at < TURN_INPUT_COOLDOWN_S:
                return

        self._send_direction(desired, head_r, head_c, now)
        self.tracker.commit_turn(desired)
        if urgent and now - self._last_urgent_log_at < 0.4:
            return   # 紧急连发时压低日志：每 0.4s 只打一条
        if urgent:
            self._last_urgent_log_at = now
        log.info('蛇对蛇：%.2fs 蛇头(%d,%d) %s→%s（长度 %d，相位 %+.2f，%s%s%s）',
                 now - self._play_started_at, head_r, head_c,
                 DIR_NAMES[cur_dir].upper(), DIR_NAMES[desired].upper(),
                 len(state.player_body), phase * 2.0 - 1.0, '加速中' if self._boost_down else '常速',
                 '，紧急转向' if urgent else ('，跨帧补发' if cross else ''),
                 '' if self.tracker.synced else '，视觉偏离-按模型')

    def _model_state(self, state: SnakeState) -> SnakeState:
        """用运动模型的蛇头/朝向/蛇身重建状态；模型未就绪时原样返回。"""
        if not self.tracker.ready or self.tracker.head is None:
            return state
        head = self.tracker.head
        body = self.tracker.body or [head]
        rows, cols = state.rows, state.cols
        # 盘外格一律丢掉：模型蛇头一旦跑到 (-1,c)，决策会带着负索引绕到末行，看起来就是「撞最上面的墙」
        body = [(r, c) for (r, c) in body if 0 <= r < rows and 0 <= c < cols] or [head]
        if not (0 <= head[0] < rows and 0 <= head[1] < cols):
            # 模型蛇头出界（撞墙瞬间/视觉错乱）：这一帧不采信模型，交回视觉状态
            return state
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
        )

    def _send_direction(self, direction: int, head_r: int, head_c: int, now: float) -> None:
        # 异步按住 50ms：后台线程发送，不阻塞取帧/视觉/决策循环（旧版同步 sleep 50ms 会直接拖慢下一帧）
        direction_name = DIR_NAMES[direction]
        key = self.key_map().get(direction_name) or direction_name
        self.driver.tap_async(key)
        self._last_input_at = time.monotonic()
        self._last_input_cell = (head_r, head_c)
        self._last_input_dir = int(direction)

    def _apply_boost(self, boost: bool) -> None:
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        try:
            if boost and not self._boost_down:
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
        lost_for = now - self._lost_since

        # 丢失期间不能「放着不管」：蛇一定还在按格前进，直着走两秒必然撞墙/撞自己。
        # 运动模型不依赖视觉，这时用它继续避障；视觉回来后再按视觉校正。
        if (self._moving and self._prev_state is not None and self.tracker.ready
                and lost_for <= LOST_MODEL_DRIVE_S):
            model_state = self._model_state(self._prev_state)
            if model_state is not self._prev_state:
                if now - getattr(self, '_lost_drive_at', 0.0) >= 1.0:
                    self._lost_drive_at = now
                    log.info('蛇对蛇：丢失视觉 %.1fs，按运动模型蛇头=%s 朝向=%s 继续避障',
                             lost_for, _fmt_cell(model_state.player_body[0]),
                             DIR_NAMES[int(model_state.direction)])
                self._control(model_state, now)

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
        log.info('蛇对蛇：识别到结算画面，本局得分=%d', score)
        return self.finish(True, 'ended', score=score)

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
