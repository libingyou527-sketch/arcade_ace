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
from .base import BaseArcadeGameOp, find_word_pos, ocr_words_with_pos
from .score_parse import extract_score_from_words, has_any_keyword
from .snake_brain import DIR_NAMES, DIR_VEC, OPPOSITE, SnakeAction, SnakeBrain, SnakeState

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

LOST_CHECK_DELAY_S = 0.35      # 丢失画面持续这么久后才开始 OCR 排查结算
LOST_OCR_INTERVAL_S = 0.55     # 丢失期间 OCR 结算的间隔
LOST_FAIL_SECONDS = 15.0       # 持续无法识别玩家蛇的最长容忍时间
LOAD_TIMEOUT_SECONDS = 45.0    # 等待棋盘与玩家蛇出现的最大时长
START_TIMEOUT_S = 8.0          # 按下启动方向后仍未观察到移动的最长时间

START_TAP_INTERVAL_S = 0.28    # 启动阶段重复点按当前朝向的间隔
TURN_INPUT_COOLDOWN_S = 0.055  # 两次方向输入的最小间隔（等画面反映上次输入）
SAME_CELL_TURN_COOLDOWN_S = 0.16  # 同一格内重复发送转向的最小间隔
TURN_PHASE_MIN = -0.42         # 蛇头刚进入本格即尽快转向：输入有约半格延迟，必须提前发
TURN_PHASE_MAX = 0.12          # 超过格中心就不再发键（否则会被算到下一格才生效 → 吃球过冲/撞身）
TURN_PHASE_MAX_BOOST = 0.02    # 加速态格间时间约减半：必须更早转向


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
        # 真实帧间隔统计（区别于 tick_interval 这个最小节拍）
        self._last_frame_at: float = 0.0
        self._frame_dt_ema: float = 0.0
        self._analyze_ms_ema: float = 0.0
        self._cell_dt_ema: float = 0.0
        self._last_head_cell: tuple[int, int] | None = None
        self._last_head_at: float = 0.0
        self._last_state_at: float = 0.0
        self._invincible_on: bool = False
        # 转向提交记账：同一格只允许一次转向；上一转向未被画面确认前禁止发反方向
        self._turn_cell: tuple[int, int] | None = None
        self._pending_dir: int | None = None
        self._reject_count: int = 0
        self._reject_streak: int = 0

    # ------------------------------------------------------------ 主循环
    @operation_node(name='游玩中', is_start_node=True, mute=True, screenshot_before_round=False)
    def play_loop(self) -> OperationRoundResult:
        if self.round_started_at <= 0:
            self.start_clock()
        self.ensure_driver()

        screen = self.grab()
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
                words = ocr_words_with_pos(self.ctx, screen)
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
        self._turn_cell = None
        self._pending_dir = None
        self._reject_count = 0
        self._reject_streak = 0
        self._last_state_at = 0.0
        self._last_status_log_at = now
        self._save_debug_once(screen, 'snake_board', force=False)
        log.info('蛇对蛇：识别到棋盘 %dx%d，玩家蛇长度=%d 蛇头=%s 朝向=%s 眼睛=%s',
                 state.cols, state.rows, len(state.player_body), _fmt_cell(state.player_body[0]),
                 DIR_NAMES[state.direction], raw.eyes_detected)
        self._control(state, now)
        return self.tick_wait()

    # ------------------------------------------------------------ 游玩中（逐帧闭环）
    def _play_step(self, screen: Any, now: float) -> OperationRoundResult:
        # 顶部计分板消失持续 0.3s 即视为对局已结束（即使青色结算面板被误检成棋盘也能兜住）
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
        if not self._state_plausible(state, now):
            return self.tick_wait()

        if self._lost_since > 0:
            log.info('蛇对蛇：画面恢复（丢失 %.2fs，第 %d 帧重新捕获蛇头 %s）',
                     now - self._lost_since, self._state_frames, _fmt_cell(state.player_body[0]))
            self._lost_since = 0.0
            self._next_ocr_at = 0.0
        self._state_frames += 1
        self._prev_state = state
        self._last_state_at = now

        head = state.player_body[0]
        if self._last_head_cell is None:
            self._last_head_cell = head
            self._last_head_at = now
        elif head != self._last_head_cell:
            cell_dt = now - self._last_head_at
            if 0.02 < cell_dt < 1.5:
                self._cell_dt_ema = cell_dt if self._cell_dt_ema <= 0 else (self._cell_dt_ema * 0.7 + cell_dt * 0.3)
            self._last_head_cell = head
            self._last_head_at = now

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

        self._control(state, now)

        if not self._moving and (now - self._play_started_at) >= START_TIMEOUT_S:
            end = self._check_end_screen(screen)
            if end is not None:
                return end
            log.warning('蛇对蛇：按键 %.1fs 后蛇仍未移动（朝向=%s，每次按住 50ms），结束本局；请检查游戏窗口焦点与 WASD 键位配置',
                        START_TIMEOUT_S, DIR_NAMES[state.direction])
            return self.finish(False, 'not_moving')

        if now - self._last_status_log_at >= 2.0:
            self._last_status_log_at = now
            log.debug('蛇对蛇：%.1fs 蛇头=%s 朝向=%s 长度=%d 移动=%s 帧=%d/%d 视觉=%.1fms',
                      now - self._play_started_at, _fmt_cell(head), DIR_NAMES[state.direction],
                      len(state.player_body), self._moving, self._state_frames, self._frame_count,
                      self._analyze_ms_ema)

        if self.timed_out():
            end = self._check_end_screen(screen)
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

    def _control(self, state: SnakeState, now: float) -> None:
        """每一帧都调用：未启动时反复点当前朝向；已移动后按蛇头相位决策转向。"""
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

        if bool(state.invincible) != self._invincible_on:
            self._invincible_on = bool(state.invincible)
            log.info('蛇对蛇：%s彩色无敌蛇身识别（蛇头=%s 长度=%d）',
                     '进入' if self._invincible_on else '退出', _fmt_cell((head_r, head_c)),
                     len(state.player_body))

        # 视觉已确认上一转向生效：解除待生效锁
        if self._pending_dir is not None and cur_dir == self._pending_dir:
            self._pending_dir = None
        elif self._pending_dir is not None and self._turn_cell is not None and (head_r, head_c) != self._turn_cell:
            # 已经换格：上一格的转向要么生效（cur_dir 已变）要么被覆盖，锁必须释放，否则会永久卡死
            self._pending_dir = None
        if self._turn_cell is not None and (head_r, head_c) != self._turn_cell:
            # 换格：新格重新获得一次转向配额（否则绕一圈回到同一坐标时会被误判成「本格已转过」）
            self._turn_cell = None

        action: SnakeAction = self.brain.decide(state)
        desired = int(action.turn_to) if action.turn_to is not None else cur_dir
        self._apply_boost(bool(action.boost))

        if desired == cur_dir:
            return   # 本格保持直行：不清 pending，等画面确认或换格再解锁
        if desired == OPPOSITE[cur_dir]:
            return  # 视觉异常时的保护：绝不反向
        # 一局中每个蛇头格只允许发一次转向：同一格连发两个方向会被游戏连转两次（180° 回头撞自己）
        if self._turn_cell == (head_r, head_c):
            return
        # 上一转向还没在画面上生效前，禁止再发它的反方向（会被判定成回头）
        if self._pending_dir is not None and desired == OPPOSITE[self._pending_dir]:
            log.debug('蛇对蛇：忽略未生效转向的反向指令 %s（待生效=%s）',
                      DIR_NAMES[desired], DIR_NAMES[self._pending_dir])
            return

        if now - self._last_input_at < TURN_INPUT_COOLDOWN_S:
            return

        # 蛇头在格内的前进相位（+0.5 表示即将离开本格，-0.5 表示刚进入本格）
        head_pos = state.head_pos or (float(head_c), float(head_r))
        cur_dr, cur_dc = DIR_VEC[cur_dir]
        phase = (head_pos[0] - head_c) * cur_dc + (head_pos[1] - head_r) * cur_dr
        phase_max = TURN_PHASE_MAX
        if self._boost_down and 0 < self._cell_dt_ema < 0.22:
            phase_max = TURN_PHASE_MAX_BOOST
        if phase < TURN_PHASE_MIN or phase > phase_max:
            return

        self._send_direction(desired, head_r, head_c, now)
        self._turn_cell = (head_r, head_c)
        self._pending_dir = desired
        log.info('蛇对蛇：%.2fs 蛇头(%d,%d) %s→%s（长度 %d，相位 %+.2f，%s）',
                 now - self._play_started_at, head_r, head_c,
                 DIR_NAMES[cur_dir].upper(), DIR_NAMES[desired].upper(),
                 len(state.player_body), phase, '加速中' if self._boost_down else '常速')

    def _state_plausible(self, state: SnakeState, now: float) -> bool:
        """拒绝物理不可能的蛇头跳变：坏帧（特效/浮字/无敌彩虹误判）不参与决策，沿用上一状态。"""
        head = state.player_body[0]
        prev = self._prev_state
        if prev is None or not prev.player_body:
            return True
        ph = prev.player_body[0]
        dt = max(1e-3, now - self._last_state_at) if self._last_state_at > 0 else 0.06
        cell_dt = self._cell_dt_ema if self._cell_dt_ema > 0 else 0.10
        allowed = max(2, int(dt / max(0.045, cell_dt)) + 1)
        jump = abs(head[0] - ph[0]) + abs(head[1] - ph[1])
        if jump <= allowed:
            self._reject_streak = 0
            return True
        self._reject_streak += 1
        if self._reject_streak > 6:
            # 连续多帧都对不上：说明是整体错位而不是坏帧，直接接受并重置参考，避免永久卡死
            log.info('蛇对蛇：连续 %d 帧异常，放弃坏帧过滤并接受当前蛇头 %s（长度 %d）',
                     self._reject_streak, _fmt_cell(head), len(state.player_body))
            self._reject_streak = 0
            self._reject_count = 0
            return True
        self._reject_count += 1
        if self._reject_count <= 3 or self._reject_count % 20 == 0:
            log.info('蛇对蛇：丢弃异常帧（蛇头 %s→%s 跳 %d 格 > 允许 %d，累计 %d 帧），沿用上一状态',
                     _fmt_cell(ph), _fmt_cell(head), jump, allowed, self._reject_count)
        return False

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
                if self._moving:
                    log.info('蛇对蛇：加速 ON（直行净空）')
            elif not boost and self._boost_down:
                self.driver.key_up(attack_key)
                self._boost_down = False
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

        # 丢失持续一小段时间后才做结算 OCR（可能是特效/闪烁/过场）
        if lost_for >= LOST_CHECK_DELAY_S and now >= self._next_ocr_at:
            self._next_ocr_at = now + LOST_OCR_INTERVAL_S
            end = self._check_end_screen(screen)
            if end is not None:
                return end

        if lost_for >= LOST_FAIL_SECONDS:
            end = self._check_end_screen(screen)
            if end is not None:
                return end
            log.warning('蛇对蛇：超过 %.0fs 无法识别玩家蛇，结束本局', LOST_FAIL_SECONDS)
            return self.finish(False, 'player_lost')

        if self.timed_out():
            end = self._check_end_screen(screen)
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

    def _check_end_screen(self, screen: Any) -> OperationRoundResult | None:
        """OCR 检测真正的结算画面；命中才结束本局并解析成绩。"""
        words = ocr_words_with_pos(self.ctx, screen)
        if not words:
            return None
        texts = [t for t, _, _ in words]
        if not has_any_keyword(texts, END_WORDS):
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
        log.info('蛇对蛇：结算 OCR 词 %s；成绩区词 %s',
                 _fmt_words(words), _fmt_words(roi_words))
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