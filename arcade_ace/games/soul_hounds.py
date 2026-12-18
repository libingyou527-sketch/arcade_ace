"""噬魂犬3 操作：棋盘稳定门控 + HUD 低频 OCR + HoundsBrain 决策。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..vision.hounds_vision import HoundsRawFrame, HoundsVision, parse_hounds_hud
from .base import BaseArcadeGameOp, ocr_words_with_pos, parse_score_text
from .hounds_brain import Facing, HoundsAction, HoundsBrain, HoundsState

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

END_WORDS: tuple[str, ...] = ('点击空白处', '本局成绩', '最佳成绩', '再来一次', '任意键继续', '本局得分', '挑战结束', '成绩')
# HUD 右侧栏归一化 ROI（能量/生命/深度/分数所在的右侧信息栏，避开最右按键区）
_HUD_ROI = (0.69, 0.05, 0.88, 0.96)
_HUD_INTERVAL_S = 3.0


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
            profile=str(getattr(config, 'hounds_profile', 'depth')),
            energy_warn_seconds=float(getattr(config, 'hounds_energy_warn_seconds', 18)),
            avoid_laser=bool(getattr(config, 'hounds_avoid_laser', True)),
        )
        self._prev_grid: list[list[int]] | None = None
        self._stable_count: int = 0
        self._prev_dog: tuple[int, int] | None = None
        self._facing: int = int(Facing.NONE)
        self._energy: float | None = None
        self._lives: int | None = None
        self._depth: int = 0
        self._score: int = 0
        self._last_hud_at: float = -1e9
        self._last_action_key: str = ''
        self._last_action_at: float = 0.0
        self._last_action_grid: list[list[int]] | None = None
        self._stuck_count: int = 0
        self._board_lost_since: float = 0.0
        self._debug_saved: bool = False
        # 诊断：狗丢失/动作切换/等待原因日志（旧版全程静默，无法区分未识别还是未发键）
        self._no_dog_since: float = 0.0
        self._no_dog_diag_saved: bool = False
        self._last_logged_action: str = ''
        self._last_logged_reason: str = ''
        self._last_wait_reason: str = ''
        self._next_state_log_at: float = 0.0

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
            save_debug_frame(self.ctx, screen, 'hounds_start')

        now = time.time()
        if now - self._last_hud_at >= _HUD_INTERVAL_S:
            self._last_hud_at = now
            self._update_hud(screen)
            if self._lives is not None and self._lives <= 0:
                return self.finish(True, 'no_lives', score=self._score)

        raw = self.vision.analyze(screen)
        if not raw.ok or raw.board is None:
            return self._on_visual_lost(screen, now)

        self._board_lost_since = 0.0
        grid = raw.grid
        if self._prev_grid is not None and grid == self._prev_grid:
            self._stable_count += 1
        else:
            self._stable_count = 0
        self._prev_grid = grid
        stable = self._stable_count >= 1

        dog = raw.dog_pos
        self._update_facing(dog)

        state = HoundsState(
            rows=raw.board.rows,
            cols=raw.board.cols,
            grid=grid,
            dog_pos=dog,
            dog_facing=self._facing,
            stable=stable,
            energy=self._energy,
            lives=self._lives,
            depth=self._depth,
            laser_cols=raw.laser_cols,
            frame_id=raw.frame_id,
        )
        action = self.brain.decide(state)
        self._log_state_if_needed(screen, raw, dog, stable, action, now)
        if action.kind != 'wait':
            self._maybe_execute(action, state, grid, now)

        if self.timed_out():
            return self.finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    # ------------------------------------------------------------ 诊断日志
    def _log_state_if_needed(self, screen: Any, raw: HoundsRawFrame,
                             dog: tuple[int, int] | None, stable: bool,
                             action: HoundsAction, now: float) -> None:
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
            if action.kind != self._last_logged_action or action.reason != self._last_logged_reason:
                log.info('噬魂犬3：动作 %s（%s）狗=%s 稳定=%s 深度=%s',
                         action.kind, action.reason, dog, stable, self._depth)
            self._last_logged_action = action.kind
            self._last_logged_reason = action.reason
            self._last_wait_reason = ''
            return

        if action.reason != self._last_wait_reason:
            log.info('噬魂犬3：等待（%s）狗=%s 稳定=%s', action.reason, dog, stable)
            self._last_wait_reason = action.reason
        if now >= self._next_state_log_at:
            self._next_state_log_at = now + 3.0
            log.info('噬魂犬3：状态 狗=%s 稳定=%s 深度=%s 能量=%s 动作=%s(%s) 网格=%s',
                     dog, stable, self._depth, self._energy, action.kind, action.reason,
                     _grid_brief(raw.grid))

    # ------------------------------------------------------------ HUD
    def _update_hud(self, screen: Any) -> None:
        h, w = screen.shape[:2]
        roi = (int(w * _HUD_ROI[0]), int(h * _HUD_ROI[1]), int(w * _HUD_ROI[2]), int(h * _HUD_ROI[3]))
        words = ocr_words_with_pos(self.ctx, screen, roi)
        if not words:
            return
        hud = parse_hounds_hud(words)
        if hud.energy is not None:
            self._energy = hud.energy
        if hud.lives is not None:
            new_lives = hud.lives
            if self._lives is not None and new_lives < self._lives:
                log.info('噬魂犬3：生命减少 %d -> %d', self._lives, new_lives)
            self._lives = new_lives
        if hud.depth is not None:
            self._depth = max(self._depth, hud.depth)
        if hud.score is not None:
            self._score = max(self._score, hud.score)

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
    def _maybe_execute(self, action: HoundsAction, state: HoundsState,
                       grid: list[list[int]], now: float) -> None:
        same_grid = self._last_action_grid is not None and grid == self._last_action_grid
        same_action = action.kind == self._last_action_key
        if same_grid and same_action and now - self._last_action_at < 0.35:
            return  # 同盘面同动作节流

        if same_grid and same_action:
            self._stuck_count += 1
            if self._stuck_count >= 6:
                # 连续 6 次同动作无效：尝试跳跃/换向脱困
                self._stuck_count = 0
                log.warning('噬魂犬3：动作 %s 连续未生效，尝试跳跃脱困', action.kind)
                self.driver.tap(str(getattr(self.config, 'key_jump', 'k') or 'k'))
                self._last_action_at = now
                return
        elif not same_action:
            self._stuck_count = 0

        self._execute_action(action, state)
        self._last_action_key = action.kind
        self._last_action_at = now
        self._last_action_grid = grid

    def _execute_action(self, action: HoundsAction, state: HoundsState) -> None:
        kind = action.kind
        if state.dog_pos is None:
            return
        r, c = state.dog_pos
        attack_key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        jump_key = str(getattr(self.config, 'key_jump', 'k') or 'k')

        if kind == 'move_left':
            self.tap_dir('left')
        elif kind == 'move_right':
            self.tap_dir('right')
        elif kind in ('dig_down', 'dig_left', 'dig_right', 'dig_up'):
            direction, target = {
                'dig_down': ('down', (r + 1, c)),
                'dig_left': ('left', (r, c - 1)),
                'dig_right': ('right', (r, c + 1)),
                'dig_up': ('up', (r - 1, c)),
            }[kind]
            self.tap_dir(direction)
            time.sleep(0.02)
            self.driver.tap(attack_key)
            self.brain.note_dig_executed(target[0], target[1])
        elif kind == 'jump':
            self.driver.tap(jump_key)
        elif kind == 'crouch':
            # S 下蹲：点一下保持短时下蹲即可
            self.tap_dir('down')
        # drop / wait：不按键（自然下落）

    # ------------------------------------------------------------ 终局
    def _on_visual_lost(self, screen: Any, now: float) -> OperationRoundResult:
        if self._board_lost_since <= 0:
            self._board_lost_since = now
            return self.tick_wait()
        if now - self._board_lost_since >= 2.0:
            score = self._score
            try:
                words = ocr_words_with_pos(self.ctx, screen)
                texts = [t for t, _, _ in words]
                if any(kw in t for kw in END_WORDS for t in texts):
                    for text, _, _ in words:
                        val = parse_score_text(text)
                        if val is not None:
                            score = max(score, val)
                    return self.finish(True, 'ended', score=score)
            except Exception:
                pass
            if now - self._board_lost_since >= 6.0:
                return self.finish(True, 'board_lost', score=score)
        return self.tick_wait()


_HOUNDS_CHAR = {
    0: '.', 1: 'R', 2: 'B', 3: 'P', 4: 'W', 5: 'S', 6: 'H', 7: 'O', 8: 'D', 9: '?',
}


def _grid_brief(grid: list[list[int]]) -> str:
    try:
        return '|'.join(''.join(_HOUNDS_CHAR.get(int(v), '?') for v in row) for row in grid)
    except Exception:
        return '[]'