"""结束对局 / 结算后返回电玩店主菜单的 Operation。

电玩店有两层「主菜单」都视为已回到可重新进入的状态：
1. 顶层卡片页：出现「单人模式 / 联机模式」；
2. 模式/游戏选择页：模式列表区域出现「街机模式」。

策略（按优先级反复尝试）：
1. 结算/过场：优先点击「点击空白处继续」「返回」「退出」「离开」「确定」「确认」「跳过」「完成」；
2. 若画面没有可识别按钮：点按 ESC 尝试唤出暂停/退出菜单后再 OCR；
3. 超过重试上限则失败返回，由上层应用强退返回大世界。
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.operation.zzz_operation import ZOperation

from .. import const
from ..games.base import find_word_pos, ocr_words_with_pos
from ..screens import ensure_screens

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

_LEAVE_KEYWORDS: tuple[str, ...] = (
    '点击空白处继续', '返回', '退出', '离开', '确定', '确认', '跳过', '完成',
)


class LeaveRoundOperation(ZOperation):
    """从任意小游戏画面退回电玩店主菜单。"""

    def __init__(self, ctx: ZContext) -> None:
        super().__init__(
            ctx=ctx,
            node_max_retry_times=max(12, const.LOBBY_MAX_RETRY),
            op_name='离开对局返回电玩店主菜单',
            need_check_game_win=False,
        )
        ensure_screens(ctx.screen_loader)

    @operation_node(name='退出对局', is_start_node=True)
    def leave_loop(self) -> OperationRoundResult:
        screen = self.screenshot()
        if screen is None:
            return self.round_retry('截图失败', wait=0.6)

        words = ocr_words_with_pos(self.ctx, screen)
        if self._in_arcade_lobby(screen, words):
            return self.round_success('已在电玩店主菜单')

        hit = find_word_pos(words, _LEAVE_KEYWORDS)
        if hit is not None:
            log.info('离开对局：点击「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
            self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
            time.sleep(1.0)
            return self.round_retry(f'已点击: {hit[0]}', wait=0.3)

        # 无按钮可点：尝试 ESC 唤出菜单
        try:
            self.ctx.controller.btn_tap('esc')
        except Exception:
            log.error('离开对局：发送 ESC 失败', exc_info=True)
        time.sleep(0.8)
        return self.round_retry('未识别到退出按钮，已尝试 ESC', wait=0.2)

    def _in_arcade_lobby(self, screen: Any, words: list[tuple[str, float, float]]) -> bool:
        # 1) 顶层卡片页：单人模式 / 联机模式
        if any(('单人模式' in t or '联机模式' in t) for t, _, _ in words):
            return True
        # 2) 模式列表区域出现「街机模式」（用裁剪 ROI 单独 OCR，避免整屏小字漏识）
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_MODE_LIST)
        if area is None:
            return False
        roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
        roi_words = ocr_words_with_pos(self.ctx, screen, roi)
        return find_word_pos(roi_words, ('街机模式', '街机')) is not None