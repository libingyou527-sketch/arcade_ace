"""进入电玩店并开始指定小游戏的 Operation。

流程（复用主程序稳定的 Transport / WaitNormalWorld）：
1. 传送到「电玩店」→ 等待大世界 → 前进 1.5s → 交互；
2. 在「模式列表」区域 OCR 找到「街机模式」并点击；
3. 在「游戏名称」区域 OCR 匹配目标游戏，不匹配则点「下一个游戏」循环切换；
4. 点「选择」→ 点「开始游戏」。
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.operation.transport import Transport
from zzz_od.operation.wait_normal_world import WaitNormalWorld
from zzz_od.operation.zzz_operation import ZOperation

from .. import const
from ..data import games as game_data
from ..games.base import find_word_pos, ocr_words_with_pos
from ..screens import ensure_screens

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class EnterArcadeGameOperation(ZOperation):
    """进入电玩店并开始一局指定小游戏。"""

    def __init__(self, ctx: ZContext, target_game_id: str, need_transport: bool = True) -> None:
        meta = game_data.game_meta(target_game_id)
        super().__init__(
            ctx=ctx,
            node_max_retry_times=const.LOBBY_MAX_RETRY,
            op_name=f'进入电玩店-{meta.name}',
            need_check_game_win=False,
        )
        self.target_game_id: str = target_game_id
        self.target_name: str = meta.name
        self.need_transport: bool = bool(need_transport)
        self._switch_tries: int = 0
        ensure_screens(ctx.screen_loader)

    # ------------------------------------------------------------ 节点
    @operation_node(name='前往电玩店', is_start_node=True)
    def goto_arcade(self) -> OperationRoundResult:
        if not self.need_transport:
            return self.round_success('已在电玩店')
        op = Transport(self.ctx, '六分街', '电玩店')
        res = op.execute()
        if not res.success:
            return self.round_retry('传送到电玩店失败', wait=1.0)
        wait_op = WaitNormalWorld(self.ctx)
        wait_op.execute()
        self.ctx.controller.move_w(press=True, press_time=const.ARCADE_WALK_SECONDS, release=True)
        time.sleep(1.0)
        self.ctx.controller.interact(press=True, press_time=0.2, release=True)
        time.sleep(1.5)
        return self.round_success('已到达电玩店')

    @node_from(from_name='前往电玩店')
    @operation_node(name='选择街机模式', node_max_retry_times=const.LOBBY_MAX_RETRY)
    def choose_arcade_mode(self) -> OperationRoundResult:
        screen = self.screenshot()
        words = ocr_words_with_pos(self.ctx, screen)
        if not words:
            return self.round_retry('电玩店界面 OCR 无结果', wait=1.0)

        # 1) 第二层：模式列表区域内的「街机模式」
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_MODE_LIST)
        if area is not None:
            roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
            roi_words = ocr_words_with_pos(self.ctx, screen, roi)
            hit = find_word_pos(roi_words, ('街机模式', '街机'))
            if hit is not None:
                log.info('点击模式列表中的「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
                self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
                time.sleep(2.0)
                return self.round_success('已选择街机模式')

        # 2) 兜底：整屏任意位置出现「街机模式」也可点击
        hit = find_word_pos(words, ('街机模式',))
        if hit is not None:
            log.info('点击「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
            self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
            time.sleep(2.0)
            return self.round_success('已选择街机模式')

        # 3) 新版界面第一层：单人模式 / 联机模式 卡片页 → 先点「单人模式」
        hit = find_word_pos(words, ('单人模式', '单人'))
        if hit is not None:
            log.info('点击「%s」(%d, %d)，进入模式列表', hit[0], int(hit[1]), int(hit[2]))
            self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
            time.sleep(1.8)
            return self.round_retry(f'已点击: {hit[0]}', wait=0.4)

        # 4) 已处于游戏选择界面（游戏名称区域可识别到已选游戏）→ 无需再选模式
        name_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_GAME_NAME)
        if name_area is not None:
            name_roi = (name_area.rect.x1, name_area.rect.y1, name_area.rect.x2, name_area.rect.y2)
            name_words = ocr_words_with_pos(self.ctx, screen, name_roi)
            shown = ' '.join(t for t, _, _ in name_words).strip()
            if shown and game_data.identify_game(shown) is not None:
                return self.round_success(f'已在游戏选择界面: {shown}')

        return self.round_retry('未找到单人模式/街机模式入口', wait=1.0)

    @node_from(from_name='选择街机模式')
    @operation_node(name='选择目标游戏', node_max_retry_times=const.LOBBY_MAX_RETRY)
    def choose_game(self) -> OperationRoundResult:
        screen = self.screenshot()
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_GAME_NAME)
        if area is None:
            return self.round_retry('未找到游戏名称区域定义', wait=1.0)
        roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
        words = ocr_words_with_pos(self.ctx, screen, roi)
        shown = ' '.join(t for t, _, _ in words)
        if shown and game_data.match_game_text(shown, self.target_game_id):
            return self.round_success(f'已选中目标游戏: {shown}')

        next_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_NEXT_GAME)
        if next_area is None:
            return self.round_retry('未找到下一个游戏区域定义', wait=1.0)
        self._switch_tries += 1
        if self._switch_tries > const.LOBBY_MAX_RETRY:
            return self.round_fail(f'切换游戏次数过多，当前显示: {shown}')
        self.ctx.controller.click(Point(int(next_area.center.x), int(next_area.center.y)))
        return self.round_retry(f'当前显示[{shown}]，切换到下一个游戏', wait=0.9)

    @node_from(from_name='选择目标游戏')
    @operation_node(name='点击选择', node_max_retry_times=const.LOBBY_MAX_RETRY)
    def confirm_select(self) -> OperationRoundResult:
        screen = self.screenshot()
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_SELECT)
        if area is None:
            return self.round_retry('未找到选择按钮区域定义', wait=1.0)
        roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
        words = ocr_words_with_pos(self.ctx, screen, roi)
        hit = find_word_pos(words, ('选择',))
        if hit is None:
            return self.round_retry('未识别到选择按钮', wait=0.8)
        self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
        time.sleep(1.2)
        return self.round_success('已点击选择')

    @node_from(from_name='点击选择')
    @operation_node(name='点击开始游戏', node_max_retry_times=const.LOBBY_MAX_RETRY)
    def start_game(self) -> OperationRoundResult:
        screen = self.screenshot()
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_START_GAME)
        if area is None:
            return self.round_retry('未找到开始游戏区域定义', wait=1.0)
        roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
        words = ocr_words_with_pos(self.ctx, screen, roi)
        hit = find_word_pos(words, ('开始游戏', '开始'))
        if hit is None:
            return self.round_retry('未识别到开始游戏按钮', wait=0.8)
        self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
        time.sleep(1.5)
        return self.round_success('已点击开始游戏')