"""电玩店页面识别与 25 马赫车辆锁定判定单元测试（纯标准库）。"""

from __future__ import annotations

import unittest

from arcade_ace.lobby.page_detect import (
    PAGE_ARCADE_ENTRANCE,
    PAGE_GAME_DETAIL,
    PAGE_GAME_SELECT,
    PAGE_MODE_LIST,
    PAGE_UNKNOWN,
    classify_arcade_page,
    is_locked_vehicle_texts,
    is_page_change,
)


class TestPageDetect(unittest.TestCase):

    def test_entrance_cards_page(self) -> None:
        info = classify_arcade_page(['单人模式', '联机模式', '空闲'])
        self.assertEqual(info.page, PAGE_ARCADE_ENTRANCE)

    def test_mode_list_page(self) -> None:
        info = classify_arcade_page(['模式列表', '街机模式', '活动模式'], mode_list_text='街机模式')
        self.assertEqual(info.page, PAGE_MODE_LIST)

    def test_game_select_page_with_select_button(self) -> None:
        info = classify_arcade_page(
            ['蛇对蛇', '选择', '下一个游戏'],
            game_name_text='蛇对蛇',
            bottom_button_text='选择',
        )
        self.assertEqual(info.page, PAGE_GAME_SELECT)
        self.assertEqual(info.game_id, 'snake_duel')
        self.assertTrue(info.has_select_button)

    def test_game_detail_page_with_start_button(self) -> None:
        info = classify_arcade_page(
            ['蛇对蛇', '开始游戏'],
            game_name_text='蛇对蛇',
            bottom_button_text='开始游戏',
        )
        self.assertEqual(info.page, PAGE_GAME_DETAIL)
        self.assertEqual(info.game_id, 'snake_duel')
        self.assertTrue(info.has_start_button)

    def test_after_leaving_round_detail_page_is_not_select_page(self) -> None:
        # 回归：退出对局后停在准备页（仍 OCR 到「蛇对蛇」），旧逻辑误判为轮播页狂点下一个游戏
        info = classify_arcade_page(
            ['25马赫', '开始游戏', '返回'],
            game_name_text='25马赫',
            bottom_button_text='开始游戏',
        )
        self.assertEqual(info.page, PAGE_GAME_DETAIL)
        self.assertEqual(info.game_id, 'mach25')
        self.assertFalse(info.has_select_button)

    def test_mach25_locked_vehicle_text(self) -> None:
        texts = ['25马赫', '速滑鸭', '分数达到6000且未得到过任何道具后解锁', '开始游戏']
        self.assertTrue(is_locked_vehicle_texts(texts))
        self.assertFalse(is_locked_vehicle_texts(['25马赫', '漩涡出租车', '开始游戏']))
        self.assertFalse(is_locked_vehicle_texts(['25马赫', '微缩飞碟', '已解锁', '开始游戏']))
        info = classify_arcade_page(
            texts, game_name_text='25马赫', bottom_button_text='开始游戏',
            target_game_id='mach25',
        )
        self.assertEqual(info.page, PAGE_GAME_DETAIL)
        self.assertTrue(info.vehicle_screen)
        self.assertTrue(info.locked_vehicle)

    def test_unknown_page(self) -> None:
        info = classify_arcade_page(['大世界', '地图', '任务'])
        self.assertEqual(info.page, PAGE_UNKNOWN)

    def test_is_page_change(self) -> None:
        """0.3.9 修复：点击后轮询页面变化——同页不算变，换页/换游戏/进加载(未知)算变。"""
        sel_snake = classify_arcade_page(['蛇对蛇', '选择'], game_name_text='蛇对蛇', bottom_button_text='选择')
        sel_hounds = classify_arcade_page(['噬魂犬3', '选择'], game_name_text='噬魂犬3', bottom_button_text='选择')
        detail = classify_arcade_page(['蛇对蛇', '开始游戏'], game_name_text='蛇对蛇', bottom_button_text='开始游戏')
        unknown = classify_arcade_page(['大世界', '地图'])
        self.assertFalse(is_page_change(sel_snake, sel_snake))
        self.assertTrue(is_page_change(sel_snake, sel_hounds))
        self.assertTrue(is_page_change(sel_snake, detail))
        self.assertTrue(is_page_change(detail, unknown))


if __name__ == '__main__':
    unittest.main()