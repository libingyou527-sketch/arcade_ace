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
from .base import BaseArcadeGameOp, RoiOcr, parse_score_text, rel_roi
from .hounds_brain import Facing, HoundCell, HoundsAction, HoundsBrain, HoundsState, grid_hard_ratio

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 结算关键词（与蛇对蛇对齐：本次成绩/最好成绩/再次挑战 这些同店结算面板用词旧版全漏了）
END_WORDS: tuple[str, ...] = (
    '点击空白处', '本局成绩', '本次成绩', '本次分数', '本局分数', '最佳成绩', '最好成绩',
    '再来一次', '再次挑战', '任意键继续', '本局得分', '挑战结束', '游戏结束', 'GAME OVER',
)
# HUD 右侧栏归一化 ROI（能量/生命/深度/分数所在的右侧信息栏，避开最右按键区）
_HUD_ROI = (0.69, 0.05, 0.88, 0.96)
_HUD_INTERVAL_S = 3.0
_END_CHECK_INTERVAL_S = 1.6    # 终局 OCR 间隔：死亡画面棋盘仍在时靠它出局换下一款
_END_SUSPECT_INTERVAL_S = 0.8  # 盘面已不像棋盘（疑似结算）时的加密 OCR 间隔
_END_PANEL_ROI = (0.16, 0.24, 0.84, 0.90)   # 结算面板所在中央带（相对坐标），ROI 优先 OCR
_END_FULL_INTERVAL_S = 4.8     # 整屏兜底 OCR 的最小间隔（ROI 没命中时才跑）
# 盘面失效判定：真机结算/遮罩画面整块 ROI 不再匹配紫色底色 → 几乎全被判成 HARD。
# 实战（21:09~21:12 全程 956 条状态）硬格占比 0~2%（偶发 21%），死亡后立刻 70~95% → 55% 阈值很安全。
_BOARD_INVALID_HARD_RATIO = 0.55
_BOARD_INVALID_SECONDS = 1.2   # 持续这么久的「全 H 盘」才进入疑似结算
_BOARD_INVALID_END_S = 4.5     # 疑似结算持续这么久（OCR 也没命中）也直接判结束
# 操作节奏：方向/攻击 async 排队（每次按住 40ms），连续挖块/五连击间隔 110ms（约 7~9 次/秒），
# 下落时每 120ms 补点一次「下」加速下落并触发下落攻击；横移失败才重试/反向，不再乱跳。
HOUNDS_TAP_TIME_S = 0.04
HOUNDS_DIG_RETRY_S = 0.11
HOUNDS_DROP_TAP_S = 0.12
HOUNDS_MOVE_THROTTLE_S = 0.18
HOUNDS_OTHER_THROTTLE_S = 0.35
HOUNDS_MIN_CMD_GAP_S = 0.085   # 任意两次出招最小间隔：两键(80ms)不会在后台 FIFO 队列里堆积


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
        self._prev_sig: tuple[int, ...] | None = None
        self._stable_count: int = 0
        self._prev_dog: tuple[int, int] | None = None
        self._prev_dog_cell: tuple[int, int] | None = None
        self._dog_cell_since: float = 0.0
        self._facing: int = int(Facing.NONE)
        self._energy: float | None = None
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
        self._board_lost_since: float = 0.0
        self._debug_saved: bool = False
        # 诊断：狗丢失/动作切换/等待原因日志（旧版全程静默，无法区分未识别还是未发键）
        self._no_dog_since: float = 0.0
        self._no_dog_diag_saved: bool = False
        self._last_logged_action: str = ''
        self._last_logged_reason: str = ''
        self._last_wait_reason: str = ''
        self._next_state_log_at: float = 0.0
        # OCR 节流：HUD / 结算面板 ROI 优先 + 画面指纹缓存；整屏只做低频兜底
        self._ocr_hud: RoiOcr = RoiOcr('hounds_hud', change_tol=1.5, ttl=1.0)
        self._ocr_panel: RoiOcr = RoiOcr('hounds_panel', change_tol=1.5, ttl=2.0)
        self._ocr_full: RoiOcr = RoiOcr('hounds_full', change_tol=1.2, ttl=1.0)
        self._last_full_end_ocr_at: float = -1e9
        # 盘面失效（疑似结算）计时
        self._invalid_since: float = 0.0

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
            self._update_hud(screen, now)
            if self._lives is not None and self._lives <= 0:
                return self.finish(True, 'no_lives', score=self._score)

        raw = self.vision.analyze(screen)
        if not raw.ok or raw.board is None:
            return self._on_visual_lost(screen, now)

        self._board_lost_since = 0.0
        grid = raw.grid

        # 盘面失效 = 结算/遮罩画面：整块 ROI 的紫色底色不见了，网格几乎全是 HARD。
        # 真机死亡后就是这种「全 H 静止画面」，棋盘/狗都还能被硬凑出来，所以必须单独兜底。
        hard_ratio = grid_hard_ratio(grid)
        if hard_ratio >= _BOARD_INVALID_HARD_RATIO:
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
            end = self._check_end_once(screen, now, thorough=suspect)
            if end is not None:
                return end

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
        self._update_facing(dog)
        if dog is not None:
            if self._prev_dog_cell != dog:
                self._prev_dog_cell = dog
                self._dog_cell_since = now
        idle_seconds = (now - self._dog_cell_since) if self._dog_cell_since > 0 else 0.0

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
            idle_seconds=idle_seconds,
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
    def _update_hud(self, screen: Any, now: float | None = None) -> None:
        h, w = screen.shape[:2]
        roi = (int(w * _HUD_ROI[0]), int(h * _HUD_ROI[1]), int(w * _HUD_ROI[2]), int(h * _HUD_ROI[3]))
        # 走 RoiOcr：同一帧（右侧栏没变）直接复用上次结果，不再每 3s 白跑一次检测+识别
        words = self._ocr_hud.words(self.ctx, screen, roi, now=now)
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
    def _tap_dir_async(self, direction: str, press_time: float = HOUNDS_TAP_TIME_S) -> None:
        key = self.key_map().get(direction)
        if key:
            self.driver.tap_async(key, press_time)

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
            # B6：横移节流/卡住判据都改看「狗列是否真的变了」（连续 2 帧确认），grid 变化只进日志
            if same_action and self._move_from_col is not None and not move_effective \
                    and now - self._last_action_at < HOUNDS_MOVE_THROTTLE_S:
                return
            move_blocked = (same_action and self._move_from_col is not None and not move_effective
                            and dog is not None and int(dog[1]) == self._move_from_col)
            if move_blocked:
                self._stuck_count += 1
                if self._stuck_count >= 3:
                    opp = 'right' if kind == 'move_left' else 'left'
                    log.warning('噬魂犬3：%s 连续 %d 次未改变狗列（grid变化=%s），反向尝试 %s',
                                kind, self._stuck_count, not same_grid, opp)
                    self._tap_dir_async(opp)
                    self._stuck_count = 0
                    self._mark_executed(action, grid, now)
                    self._move_from_col = int(dog[1]) if dog is not None else None
                    self._col_change_streak = 0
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
            self._tap_dir_async('left')
        elif kind == 'move_right':
            self._tap_dir_async('right')
        elif kind in ('dig_down', 'dig_left', 'dig_right', 'dig_up'):
            direction, target = {
                'dig_down': ('down', (r + 1, c)),
                'dig_left': ('left', (r, c - 1)),
                'dig_right': ('right', (r, c + 1)),
                'dig_up': ('up', (r - 1, c)),
            }[kind]
            # 异步 FIFO 顺序发送：先按住方向转朝向/锁定目标，再按攻击键（绝不阻塞取帧）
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
        return [t for t, _, _ in words if any(kw in t for kw in END_WORDS)]

    def _check_end_once(self, screen: Any, now: float, thorough: bool = False) -> OperationRoundResult | None:
        """终局 OCR：ROI 优先（中央面板，带画面指纹缓存），thorough 时限频整屏兜底。

        旧版每 1.6s 整屏 OCR 一次（每次数百毫秒，把 0.02s 的决策节拍直接卡出 1.3s 断档），
        而且关键词表缺「本次成绩/最好成绩/再次挑战」等同店结算面板用词。
        """
        try:
            words = self._ocr_panel.words(self.ctx, screen, rel_roi(screen, _END_PANEL_ROI), now=now)
            hits = self._end_hits_in(words)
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
}


def _grid_brief(grid: list[list[int]]) -> str:
    try:
        return '|'.join(''.join(_HOUNDS_CHAR.get(int(v), '?') for v in row) for row in grid)
    except Exception:
        return '[]'