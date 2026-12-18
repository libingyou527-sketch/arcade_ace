"""蛇对蛇操作：等待棋盘 → 实时视觉解析 + SnakeBrain 决策 + 边沿按键 → 结算识别。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.snake_vision import SnakeVision
from .base import BaseArcadeGameOp, find_word_pos, ocr_words_with_pos
from .score_parse import extract_score_from_words, has_any_keyword
from .snake_brain import DIR_NAMES, SnakeAction, SnakeBrain, SnakeState

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 结算/继续提示关键词（避免使用「返回」：游戏内左下角常驻 ESC 返回提示，不是按钮）
END_WORDS: tuple[str, ...] = (
    '点击空白处', '任意键继续', '本局成绩', '本次成绩', '最佳成绩', '最好成绩',
    '再来一次', '本局得分', '挑战结束', '游戏结束', '成绩',
)
# 开局/过场若出现「点击空白处继续」类提示，先点掉再等待棋盘
CONTINUE_WORDS: tuple[str, ...] = ('点击空白处继续', '点击空白处', '任意键继续')
# 玩家蛇/棋盘消失后：持续这么久才开始 OCR 判定是否结算
LOST_CHECK_DELAY_S = 0.5
LOST_OCR_INTERVAL_S = 0.7
# 画面持续无法识别玩家蛇的最大容忍时长，超过则按失败结束本局（不当作正常结算）
LOST_FAIL_SECONDS = 12.0
# 等待棋盘与玩家蛇出现的最大时长
LOAD_TIMEOUT_SECONDS = 45.0


class SnakeDuelOp(BaseArcadeGameOp):
    """蛇对蛇一局：等待棋盘 → 逐帧解析橙色玩家蛇 → 决策转向/加速 → 结算识别。"""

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
        self._last_decided_head: tuple[int, int] | None = None
        self._lost_since: float = 0.0
        self._next_ocr_at: float = 0.0
        self._debug_flags: set[str] = set()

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

        now = time.time()
        if not self._playing:
            return self._wait_board(screen, now)
        return self._play_step(screen, now)

    # ------------------------------------------------------------ 等待开局
    def _wait_board(self, screen: Any, now: float) -> OperationRoundResult:
        raw = self.vision.analyze(screen)
        state = self.vision.build_state(raw, None) if raw.ok else None
        if state is None:
            if self.elapsed() > LOAD_TIMEOUT_SECONDS:
                log.warning('蛇对蛇：等待棋盘与玩家蛇出现超时（%.1fs）', self.elapsed())
                return self.finish(False, 'load_timeout')
            if now >= self._next_ocr_at:
                self._next_ocr_at = now + 1.0
                words = ocr_words_with_pos(self.ctx, screen)
                hit = find_word_pos(words, CONTINUE_WORDS)
                if hit is not None:
                    log.info('蛇对蛇：点击「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
                    self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
                    time.sleep(0.6)
            return self.tick_wait()

        # 首次识别到棋盘 + 玩家蛇：进入游玩阶段并立即发出第一个方向键（启动蛇的移动）
        self._playing = True
        self._prev_state = state
        self._last_decided_head = state.player_body[0]
        self._lost_since = 0.0
        self._save_debug_once(screen, 'snake_board')
        log.info('蛇对蛇：识别到棋盘 %dx%d，玩家蛇长度=%d 方向=%s',
                 state.cols, state.rows, len(state.player_body), DIR_NAMES[state.direction])
        action = self.brain.decide(state)
        self._apply_action(action, initial_dir=state.direction)
        return self.tick_wait()

    # ------------------------------------------------------------ 游玩中
    def _play_step(self, screen: Any, now: float) -> OperationRoundResult:
        raw = self.vision.analyze(screen)
        state = self.vision.build_state(raw, self._prev_state) if raw.ok else None
        if state is None:
            return self._on_state_lost(screen, now)

        self._lost_since = 0.0
        self._prev_state = state
        head = state.player_body[0]
        if head != self._last_decided_head:
            self._last_decided_head = head
            action = self.brain.decide(state)
            self._apply_action(action)

        if self.timed_out():
            end = self._check_end_screen(screen)
            if end is not None:
                return end
            return self.finish(True, 'timeout', score=0)
        return self.tick_wait()

    def _on_state_lost(self, screen: Any, now: float) -> OperationRoundResult:
        if self._lost_since <= 0:
            self._lost_since = now
            log.info('蛇对蛇：画面中暂时丢失玩家蛇，等待恢复或结算')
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

    # ------------------------------------------------------------ 辅助
    def _apply_action(self, action: SnakeAction, initial_dir: int | None = None) -> None:
        direction = action.turn_to
        if direction is None and initial_dir is not None:
            direction = initial_dir
        if direction is not None and 0 <= direction < len(DIR_NAMES):
            self.tap_dir(DIR_NAMES[direction])
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        try:
            if action.boost:
                self.driver.key_down(attack_key)
            else:
                self.driver.key_up(attack_key)
        except Exception:
            log.error('蛇对蛇：切换加速键失败', exc_info=True)

    def _check_end_screen(self, screen: Any) -> OperationRoundResult | None:
        """OCR 检测真正的结算画面；命中才结束本局并解析成绩。"""
        words = ocr_words_with_pos(self.ctx, screen)
        if not words:
            return None
        texts = [t for t, _, _ in words]
        if not has_any_keyword(texts, END_WORDS):
            return None
        score = extract_score_from_words(words)
        self._save_debug_once(screen, 'snake_end')
        log.info('蛇对蛇：识别到结算画面，本局得分=%d', score)
        return self.finish(True, 'ended', score=score)

    def _save_debug_once(self, screen: Any, name: str) -> None:
        if name in self._debug_flags:
            return
        if not bool(getattr(self.config, 'debug_save_frames', False)):
            return
        self._debug_flags.add(name)
        save_debug_frame(self.ctx, screen, name)