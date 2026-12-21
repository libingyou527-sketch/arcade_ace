"""怪奇旅伴操作：阶段识别（选人/战斗/商店/结算）+ 走位风筝 + 商店 Planner。

0.3.9 B1–B4（选人改键盘两段式确认）：
- B1 `_handle_select` 不再鼠标点角色名/按钮：WASD 短按（`driver.tap`，按住 50ms）移动光标 + J 确认；
- B2 两段式确认：第一次 J = 使用角色（`_char_selected=True`，日志「按 J 使用探梦者『xxx』」）；
  第二次 J = 开始战斗；每步间隔 ≥ `BRIGADE_SELECT_STEP_INTERVAL_S`（0.55s）且每 tick 重新 OCR 阶段；
- B3 `_classify` 的 shop 判定收紧：必须看到「购买/买入」（或「金币」且无「波」）；「按[J]键继续」不算 shop，
  商店离开按钮也用 `find_leave_pos` 显式排除「按[J]键继续」这类提示词；
- B4 指定 `config.brigade_character` 时：OCR 角色名坐标 → 选人网格 (row,col) → 从第一格 WASD 走过去再 J；
  找不到则默认第一格直接 J，不卡死。
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..data import palette
from ..vision.brigade_vision import BrigadeVision
from .base import BaseArcadeGameOp, find_word_pos, ocr_words_with_pos, parse_score_text
from .brigade_brain import BrigadeBattleState, BrigadeBrain, ShopItem, ShopPlanner, ShopState
from .brigade_select import classify_select_words, find_leave_pos, plan_select

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

_BATTLE_PHASE_CHECK_INTERVAL_S = 2.5
_MENU_OCR_INTERVAL_S = 0.45
_CLICK_COOLDOWN_S = 0.7
_IDLE_END_HINT_S = 4.0


class BizarreBrigadeOp(BaseArcadeGameOp):
    """怪奇旅伴一局。"""

    def __init__(self, ctx: ZContext, config: Any) -> None:
        super().__init__(
            ctx=ctx,
            config=config,
            game_id=const.GAME_BIZARRE_BRIGADE,
            op_name=f'{const.APP_NAME} 怪奇旅伴',
            tick_interval=const.TICK_BRIGADE_BATTLE,
            max_round_seconds=float(getattr(config, 'brigade_max_round_seconds', 1800)),
        )
        self.vision: BrigadeVision = BrigadeVision()
        self.brain: BrigadeBrain = BrigadeBrain(orbit_sign=1)
        self.planner: ShopPlanner = ShopPlanner(
            profile=str(getattr(config, 'brigade_profile', 'balanced')),
            auto_shop=bool(getattr(config, 'brigade_auto_shop', True)),
            max_refresh=int(getattr(config, 'brigade_max_refresh', 2)),
        )
        self._phase: str = 'unknown'          # unknown / select / battle / shop / result
        self._wave: int = 0
        self._score: int = 0
        self._char_selected: bool = False
        self._refresh_count: int = 0
        self._bought_sig: set[tuple[str, int]] = set()
        self._owned_names: list[str] = []
        self._last_phase_check: float = -1e9
        self._last_click_at: float = -1e9
        self._idle_since: float = 0.0
        self._debug_saved: bool = False
        # 0.3.9 B1/B2/B4：选人阶段状态（本轮选人 session 的状态，离开非战斗阶段时由 _enter_phase 清零）
        self._select_planned: bool = False
        self._select_plan: list[str] = []
        self._select_label: str = ''
        self._select_name: str = ''
        self._start_pressed_at: float = -1e9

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
            save_debug_frame(self.ctx, screen, 'brigade_start')

        now = time.time()
        result: OperationRoundResult | None
        if self._phase == 'battle':
            result = self._battle_tick(screen, now)
        else:
            result = self._menu_tick(screen, now)
        if result is not None:
            return result

        if self.timed_out():
            self.driver.release_all()
            return self.finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    # ------------------------------------------------------------ 战斗阶段
    def _battle_tick(self, screen: Any, now: float) -> OperationRoundResult | None:
        raw = self.vision.analyze(screen)
        if raw.ok:
            state = BrigadeBattleState(
                threats=raw.threats,
                pickups=raw.pickups,
                wave=self._wave,
                frame_id=raw.frame_id,
            )
            move = self.brain.decide(state)
            self._apply_move(move)
            if raw.threats or raw.pickups:
                self._idle_since = 0.0
            elif self._idle_since <= 0:
                self._idle_since = now
        else:
            self._idle_since = now if self._idle_since <= 0 else self._idle_since

        # 低频阶段检测：识别商店 / 结算 / 选人
        need_check = (now - self._last_phase_check >= _BATTLE_PHASE_CHECK_INTERVAL_S) or (
            self._idle_since > 0 and now - self._idle_since >= _IDLE_END_HINT_S
            and now - self._last_phase_check >= 1.0
        )
        if need_check:
            self._last_phase_check = now
            words = ocr_words_with_pos(self.ctx, screen)
            detected = self._classify(words)
            if detected in ('shop', 'result', 'select'):
                self._enter_phase(detected, words)
            elif detected == 'battle':
                hit = find_word_pos(words, ('波',))
                if hit is not None:
                    self._wave = max(self._wave, 0)
        return None

    def _apply_move(self, move: Any) -> None:
        keys: list[str] = []
        km = self.key_map()
        if move.dx < 0:
            keys.append(km['left'])
        elif move.dx > 0:
            keys.append(km['right'])
        if move.dy < 0:
            keys.append(km['up'])
        elif move.dy > 0:
            keys.append(km['down'])
        self.driver.hold_keys(keys)

    # ------------------------------------------------------------ 菜单/选人/商店
    def _menu_tick(self, screen: Any, now: float) -> OperationRoundResult | None:
        if now - self._last_phase_check < _MENU_OCR_INTERVAL_S:
            return None
        self._last_phase_check = now
        words = ocr_words_with_pos(self.ctx, screen)
        detected = self._classify(words)
        if detected and detected != self._phase:
            self._enter_phase(detected, words)

        phase = self._phase
        if phase == 'select':
            self._handle_select(words, screen, now)
            return None
        if phase == 'shop':
            self._handle_shop(words, screen, now)
            return None
        if phase == 'result':
            return self._finish_from_words(words)
        if phase == 'battle':
            # 刚切换到战斗阶段：下一 tick 进入战斗分支
            return None
        return None

    def _enter_phase(self, phase: str, words: list[tuple[str, float, float]]) -> None:
        prev = self._phase
        self._phase = phase
        log.info('怪奇旅伴：阶段 %s -> %s', prev, phase)
        if phase != 'battle':
            self.driver.release_all()
            self._bought_sig.clear()
            # 0.3.9 B2：选人 session 重新开始（两段式确认从第 1 段重来）
            self._char_selected = False
            self._select_planned = False
            self._select_plan = []
            self._select_label = ''
            self._select_name = ''
            self._start_pressed_at = -1e9
        if phase == 'shop':
            self._refresh_count = 0
            self._last_click_at = -1e9
        if phase == 'battle':
            self._idle_since = 0.0
            # 波次数字粗解析
            for text, _, _ in words:
                if '波' in text:
                    val = parse_score_text(text)
                    if val is not None:
                        self._wave = max(self._wave, val)
                    break

    def _confirm_key(self) -> str:
        return str(getattr(self.config, 'key_confirm', '') or '').strip() or palette.BRIGADE_CONFIRM_KEY

    def _handle_select(self, words: list[tuple[str, float, float]], screen: Any, now: float) -> None:
        """0.3.9 B1/B2/B4：WASD 短按移动光标 + J 两段式确认（每步间隔 ≥0.55s，words 每次都是新 OCR）。"""
        step_s = float(palette.BRIGADE_SELECT_STEP_INTERVAL_S)
        if now - self._last_click_at < step_s:
            return
        km = self.key_map()
        confirm_key = self._confirm_key()

        if not self._char_selected:
            # ---- 第 1 段：先把光标走到目标角色格（或默认第一格），再按 J「使用角色」
            if not self._select_planned:
                h, w = (screen.shape[:2] if screen is not None and getattr(screen, 'ndim', 2) >= 2
                        else (1080, 1920))
                char = str(getattr(self.config, 'brigade_character', '') or '').strip()
                plan = plan_select(char, words, int(w), int(h))
                self._select_plan = list(plan.moves)
                self._select_label = plan.label
                self._select_name = char if (char and plan.found) else '第一格默认'
                self._select_planned = True
                log.info('怪奇旅伴：选人规划 %s（总步数=%d）', plan.label, len(plan.moves))
            if self._select_plan:
                direction = self._select_plan.pop(0)
                key = km.get(direction)
                if key:
                    self.driver.tap(key)      # 短按（50ms），不是长按
                self._last_click_at = now
                log.info('怪奇旅伴：选人 WASD 短按 %s（剩余 %d 步）', direction.upper(), len(self._select_plan))
                return
            self._char_selected = True
            self._last_click_at = now
            self.driver.tap(confirm_key)
            log.info('怪奇旅伴：按 J 使用探梦者『%s』（键=%s %s）', self._select_name, confirm_key, self._select_label)
            return

        # ---- 第 2 段：再按一次 J 开始战斗（按过之后等 BRIGADE_SELECT_START_RETRY_S 再允许补按）
        if now - self._start_pressed_at < float(palette.BRIGADE_SELECT_START_RETRY_S):
            return
        self._start_pressed_at = now
        self._last_click_at = now
        self.driver.tap(confirm_key)
        log.info('怪奇旅伴：按 J 开始战斗（第 2 段确认）')

    def _handle_shop(self, words: list[tuple[str, float, float]], screen: Any, now: float) -> None:
        if now - self._last_click_at < _CLICK_COOLDOWN_S:
            return
        h, w = screen.shape[:2]
        coins = self._parse_coins(words, w, h)
        # 0.3.9 B3：「按[J]键继续」这类含「键/[/]/按」的提示词显式排除，不能当商店离开按钮
        leave_pos = find_leave_pos(words)

        if coins is None:
            # 读不到金币：只按「离开」按钮推进，避免误买
            if leave_pos is not None:
                self._click(leave_pos[1], leave_pos[2])
                self._last_click_at = now
                log.info('怪奇旅伴：未读到金币数字，直接点击「%s」进入下一波', leave_pos[0])
            return

        # 解析商品：以「购买/买入」按钮为锚点，同行左侧最近数字为价格、再左侧非数字文本为名称
        buy_buttons = [wd for wd in words if ('购买' in wd[0] or '买入' in wd[0])]
        buy_buttons.sort(key=lambda z: (round(z[2] / 40.0), z[1]))
        items: list[ShopItem] = []
        pos_by_index: dict[int, tuple[float, float]] = {}
        for bw in buy_buttons:
            text, bx, by = bw
            price: int | None = None
            name = ''
            # 同行左侧所有词按 x 降序：先遇到数字 → 价格；其后最近的非数字文本 → 名称
            left_words = [
                (ox, ot) for ot, ox, oy in words
                if ot != text and abs(oy - by) <= max(36.0, h * 0.045) and ox < bx
            ]
            left_words.sort(key=lambda z: -z[0])
            for ox, ot in left_words:
                val = parse_score_text(ot)
                if price is None and val is not None and 0 < val <= 9999:
                    price = val
                    continue
                if price is not None and parse_score_text(ot) is None and ot.strip():
                    name = ot.strip()
                    break
            if price is None:
                continue
            idx = len(items)
            items.append(ShopItem(name=name or f'item{idx}', price=price, index=idx))
            pos_by_index[idx] = (bx, by)

        # 过滤掉已尝试购买但未消失的商品，避免死循环
        candidate_items = [it for it in items if (it.name, it.price) not in self._bought_sig]

        refresh_pos = find_word_pos(words, ('刷新',))
        refresh_cost = self._parse_refresh_cost(words, refresh_pos)
        altar = any('祭坛' in t for t, _, _ in words)
        state = ShopState(
            coins=coins,
            items=candidate_items,
            refresh_cost=refresh_cost,
            refresh_count=self._refresh_count,
            altar=altar,
            owned_names=list(self._owned_names),
            wave=self._wave,
        )
        plan = self.planner.plan(state)
        log.info('怪奇旅伴商店：coins=%d items=%s plan=%s reason=%s',
                 coins, [(it.name, it.price) for it in candidate_items], plan.buy_indices, plan.reasons)

        if plan.buy_indices:
            idx = plan.buy_indices[0]
            pos = pos_by_index.get(idx)
            item_by_index = {it.index: it for it in candidate_items}
            target_item = item_by_index.get(idx)
            if pos is not None and target_item is not None:
                self._click(pos[0], pos[1])
                self._bought_sig.add((target_item.name, target_item.price))
                if target_item.name and target_item.name not in self._owned_names:
                    self._owned_names.append(target_item.name)
                self._last_click_at = now
                return
        if plan.refresh and refresh_pos is not None:
            self._click(refresh_pos[1], refresh_pos[2])
            self._refresh_count += 1
            self._bought_sig.clear()
            self._last_click_at = now
            return
        if leave_pos is not None:
            self._click(leave_pos[1], leave_pos[2])
            self._last_click_at = now
            self._phase = 'unknown'
            self._wave += 1
            log.info('怪奇旅伴：商店结束，点击「%s」进入下一波（预计波次=%d）', leave_pos[0], self._wave)

    @staticmethod
    def _parse_coins(words: list[tuple[str, float, float]], w: int, h: int) -> int | None:
        for text, _, _ in words:
            if '金币' in text:
                val = parse_score_text(text)
                if val is not None:
                    return val
        # 右上/上方数字兜底
        for text, cx, cy in words:
            if cx >= 0.70 * w and cy <= 0.24 * h:
                val = parse_score_text(text)
                if val is not None and 0 <= val <= 999_999:
                    return val
        return None

    @staticmethod
    def _parse_refresh_cost(words: list[tuple[str, float, float]],
                            refresh_pos: tuple[str, float, float] | None) -> int:
        if refresh_pos is not None:
            text, rx, ry = refresh_pos
            val = parse_score_text(text)
            if val is not None and val > 0:
                return val
            # 同行右侧最近数字
            best: tuple[float, int] | None = None
            for ot, ox, oy in words:
                if ox <= rx or abs(oy - ry) > 40:
                    continue
                val = parse_score_text(ot)
                if val is not None and 0 < val <= 9999:
                    d = ox - rx
                    if best is None or d < best[0]:
                        best = (d, val)
            if best is not None:
                return best[1]
        return 2

    def _finish_from_words(self, words: list[tuple[str, float, float]]) -> OperationRoundResult:
        best = self._score
        for text, _, _ in words:
            val = parse_score_text(text)
            if val is not None and val > best and val <= 99_999_999:
                best = val
        self._score = best
        self.driver.release_all()
        return self.finish(True, 'ended', score=self._score)

    # ------------------------------------------------------------ 工具
    def _click(self, x: float, y: float) -> None:
        try:
            self.ctx.controller.click(Point(int(x), int(y)))
        except Exception:
            log.error('怪奇旅伴：点击 (%s, %s) 失败', x, y, exc_info=True)

    @staticmethod
    def _classify(words: list[tuple[str, float, float]]) -> str | None:
        """0.3.9 B3：阶段归类收紧（委托 brigade_select.classify_select_words）。"""
        return classify_select_words(words)