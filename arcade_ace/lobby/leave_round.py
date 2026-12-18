"""结束对局 / 结算后返回电玩店主菜单的 Operation。

电玩店以下界面都视为已回到可重新进入的菜单状态：
1. 顶层卡片页：出现「单人模式 / 联机模式」；
2. 模式列表页：模式列表区域出现「街机模式」；
3. 游戏选择页：游戏名称区域能识别出四款小游戏之一（退出小游戏后通常回到这里）。

注意：蛇对蛇画面左下角常驻「ESC 返回」键盘提示（坐标约 259,1010），不可点击；
因此本操作不再把「返回」当作可点击按钮，而是优先按提示继续，其次点明确的按钮，
都没有时发送 ESC 唤出退出菜单。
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
from ..core.input_driver import DEFAULT_ESC_PRESS_TIME, press_key_sustained
from ..data import games as game_data
from ..games.base import find_word_pos, ocr_words_with_pos
from ..screens import ensure_screens

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 点击任意位置继续的提示
_CLICK_PROMPT_KEYWORDS: tuple[str, ...] = ('点击空白处继续', '点击空白处')
# 按任意键继续 / 单机结算画面（本局成绩面板等）→ 发送空格继续
_KEY_PROMPT_KEYWORDS: tuple[str, ...] = (
    '任意键继续', '本局成绩', '本次成绩', '最佳成绩', '最好成绩',
    '再来一次', '本局得分', '挑战结束', '游戏结束',
)
# 明确的按钮文字
_ACTION_KEYWORDS: tuple[str, ...] = ('确认', '确定', '退出', '离开', '跳过', '完成', '继续游戏')
_LEAVE_MAX_RETRY = 16


class LeaveRoundOperation(ZOperation):
    """从任意小游戏画面退回电玩店主菜单。"""

    def __init__(self, ctx: ZContext) -> None:
        super().__init__(
            ctx=ctx,
            node_max_retry_times=_LEAVE_MAX_RETRY,
            op_name='离开对局返回电玩店主菜单',
            need_check_game_win=False,
        )
        ensure_screens(ctx.screen_loader)

    @operation_node(name='退出对局', is_start_node=True, node_max_retry_times=_LEAVE_MAX_RETRY)
    def leave_loop(self) -> OperationRoundResult:
        screen = self.screenshot()
        if screen is None:
            return self.round_retry('截图失败', wait=0.6)

        words = ocr_words_with_pos(self.ctx, screen)
        if self._in_arcade_lobby(screen, words):
            return self.round_success('已在电玩店主菜单')

        # 1) 结算/过场提示：点击继续
        hit = find_word_pos(words, _CLICK_PROMPT_KEYWORDS)
        if hit is not None:
            log.info('离开对局：点击「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
            self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
            time.sleep(1.0)
            return self.round_retry(f'已点击: {hit[0]}', wait=0.3)

        # 2) 「任意键继续」/ 结算成绩面板：按空格继续
        hit = find_word_pos(words, _KEY_PROMPT_KEYWORDS)
        if hit is not None:
            log.info('离开对局：检测到「%s」，按空格继续', hit[0])
            self._tap_key('space')
            time.sleep(1.0)
            return self.round_retry(f'已按空格: {hit[0]}', wait=0.3)

        # 3) 对话框中明确的按钮
        hit = find_word_pos(words, _ACTION_KEYWORDS)
        if hit is not None:
            log.info('离开对局：点击「%s」(%d, %d)', hit[0], int(hit[1]), int(hit[2]))
            self.ctx.controller.click(Point(int(hit[1]), int(hit[2])))
            time.sleep(1.0)
            return self.round_retry(f'已点击: {hit[0]}', wait=0.3)

        # 4) 无按钮可点：发送 ESC 唤出暂停/退出菜单（同时对应画面左下角 ESC 返回提示）
        self._tap_key('esc')
        time.sleep(0.8)
        return self.round_retry('未识别到退出按钮，已按 ESC', wait=0.2)

    def _tap_key(self, key: str, press_time: float = DEFAULT_ESC_PRESS_TIME) -> None:
        """带按住时长发送按键：零间隔 tap 会被游戏帧轮询漏掉（此前 ESC 连按无效即此因）。"""
        try:
            press_key_sustained(self.ctx.controller, key, press_time)
        except Exception:
            log.error('离开对局：发送按键 %r 失败', key, exc_info=True)

    def _in_arcade_lobby(self, screen: Any, words: list[tuple[str, float, float]]) -> bool:
        # 1) 顶层卡片页：单人模式 / 联机模式
        if any(('单人模式' in t or '联机模式' in t) for t, _, _ in words):
            return True
        # 2) 模式列表区域出现「街机模式」（裁剪 ROI 单独 OCR，避免整屏小字漏识）
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_MODE_LIST)
        if area is not None:
            roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
            roi_words = ocr_words_with_pos(self.ctx, screen, roi)
            if find_word_pos(roi_words, ('街机模式', '街机')) is not None:
                return True
        # 3) 游戏选择页：游戏名称区域能识别出四款小游戏之一
        name_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_GAME_NAME)
        if name_area is not None:
            name_roi = (name_area.rect.x1, name_area.rect.y1, name_area.rect.x2, name_area.rect.y2)
            name_words = ocr_words_with_pos(self.ctx, screen, name_roi)
            shown = ' '.join(t for t, _, _ in name_words).strip()
            if shown and game_data.identify_game(shown) is not None:
                return True
        return False