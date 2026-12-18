"""蛇对蛇操作：实时视觉解析 + SnakeBrain 决策 + 边沿按键。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.snake_vision import SnakeRawFrame, SnakeVision
from .base import BaseArcadeGameOp, ocr_words_with_pos, parse_score_text
from .snake_brain import DIR_NAMES, SnakeAction, SnakeBrain, SnakeState

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 终局画面关键词（避免使用「返回」，游戏内左上/左下常驻返回按钮）
END_WORDS: tuple[str, ...] = ('点击空白处', '本局成绩', '最佳成绩', '再来一次', '任意键继续', '本局得分', '挑战结束', '成绩')


class SnakeDuelOp(BaseArcadeGameOp):
    """蛇对蛇一局：标定玩家颜色 → 逐帧决策 → 终局识别。"""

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
        self._raw_a: SnakeRawFrame | None = None
        self._player_bucket: int | None = None
        self._prev_state: SnakeState | None = None
        self._last_decided_head: tuple[int, int] | None = None
        self._board_lost_since: float = 0.0
        self._player_lost_since: float = 0.0
        self._result_checked: bool = False
        self._debug_saved: bool = False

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

        if not self._debug_saved and bool(getattr(self.config, 'debug_save_frames', False)):
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'snake_start')

        # 1) 标定阶段：抓取间隔帧，找出正在移动的玩家颜色桶
        if self._player_bucket is None:
            raw = self.vision.analyze(screen)
            if raw.ok:
                if self._raw_a is None:
                    self._raw_a = raw
                elif raw.frame_id - self._raw_a.frame_id >= 2:
                    bucket = self.vision.calibrate_player(self._raw_a, raw)
                    if bucket is not None:
                        self._player_bucket = bucket
                        log.info('蛇对蛇：玩家颜色标定成功 bucket=%s', bucket)
                    self._raw_a = raw
            if self._player_bucket is None:
                if self.elapsed() > 12.0:
                    return self.finish(False, 'calibrate_timeout')
                return self.tick_wait()

        # 2) 游玩阶段
        raw = self.vision.analyze(screen)
        if not raw.ok:
            return self._on_visual_lost(screen)

        state = self.vision.build_state(raw, self._player_bucket, self._prev_state)
        if state is None:
            if self._player_lost_since <= 0:
                self._player_lost_since = time.time()
            elif time.time() - self._player_lost_since >= 0.8:
                return self._check_result(screen, default_reason='player_lost')
            if self.timed_out():
                return self._check_result(screen, default_reason='timeout')
            return self.tick_wait()
        self._player_lost_since = 0.0

        self._prev_state = state
        head = state.player_body[0]
        if head != self._last_decided_head:
            self._last_decided_head = head
            action = self.brain.decide(state)
            self._apply_action(action)

        if self.timed_out():
            return self._check_result(screen, default_reason='timeout')
        return self.tick_wait()

    # ------------------------------------------------------------ 辅助
    def _on_visual_lost(self, screen: Any) -> OperationRoundResult:
        now = time.time()
        if self._board_lost_since <= 0:
            self._board_lost_since = now
            return self.tick_wait()
        lost_for = now - self._board_lost_since
        if lost_for >= 1.2:
            result = self._check_result(screen, default_reason='board_lost')
            if lost_for >= 6.0:
                return result
        return self.tick_wait()

    def _apply_action(self, action: SnakeAction) -> None:
        if action.turn_to is not None and 0 <= action.turn_to < len(DIR_NAMES):
            self.tap_dir(DIR_NAMES[action.turn_to])
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        try:
            if action.boost:
                self.driver.key_down(attack_key)
            else:
                self.driver.key_up(attack_key)
        except Exception:
            log.error('蛇对蛇：切换加速键失败', exc_info=True)

    def _check_result(self, screen: Any, default_reason: str) -> OperationRoundResult:
        """疑似终局：只做一次 OCR 判定并解析分数。"""
        if self._result_checked:
            return self.finish(True, default_reason, score=0)
        self._result_checked = True
        words = ocr_words_with_pos(self.ctx, screen)
        texts = [t for t, _, _ in words]
        if any(kw in t for kw in END_WORDS for t in texts):
            score = self._extract_score(words)
            return self.finish(True, 'ended', score=score)
        if default_reason in ('timeout', 'board_lost', 'player_lost'):
            score = self._extract_score(words)
            return self.finish(True, default_reason, score=score)
        return self.finish(True, 'ended', score=0)

    @staticmethod
    def _extract_score(words: list[tuple[str, float, float]]) -> int:
        best = 0
        for text, _, _ in words:
            val = parse_score_text(text)
            if val is not None and val > best and val <= 99_999_999:
                # 倾向取相对较大的数字（成绩数字远大于波次等小数字）
                best = val
        return best