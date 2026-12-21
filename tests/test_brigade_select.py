"""怪奇旅伴选人纯逻辑单测（0.3.9 B1–B4：WASD 走位计划 / 两段式 J / shop 判定收紧 / 离开按钮过滤）。"""

from __future__ import annotations

import unittest

from arcade_ace.data import palette
from arcade_ace.games.brigade_select import (
    SelectPlan,
    cell_from_name_pos,
    classify_select_words,
    find_leave_pos,
    moves_from_origin,
    plan_select,
)

W, H = 1920, 1080


def _cell_center(row: int, col: int, rows: int = 3, cols: int = 7) -> tuple[float, float]:
    x1, y1, x2, y2 = palette.BRIGADE_SELECT_ROI
    fx = (col + 0.5) / cols
    fy = (row + 0.5) / rows
    return (x1 + fx * (x2 - x1)) * W, (y1 + fy * (y2 - y1)) * H


class TestCellFromNamePos(unittest.TestCase):

    def test_roundtrip_all_cells(self) -> None:
        for r in range(palette.BRIGADE_SELECT_ROWS):
            for c in range(palette.BRIGADE_SELECT_COLS):
                cx, cy = _cell_center(r, c)
                self.assertEqual(cell_from_name_pos(cx, cy, W, H), (r, c))

    def test_out_of_roi_clamped(self) -> None:
        self.assertEqual(cell_from_name_pos(-500, -500, W, H), (0, 0))
        self.assertEqual(cell_from_name_pos(W + 999, H + 999, W, H),
                         (palette.BRIGADE_SELECT_ROWS - 1, palette.BRIGADE_SELECT_COLS - 1))

    def test_bad_screen_size(self) -> None:
        self.assertEqual(cell_from_name_pos(100, 100, 0, 0), (0, 0))


class TestMovesFromOrigin(unittest.TestCase):

    def test_first_cell_no_moves(self) -> None:
        self.assertEqual(moves_from_origin(0, 0), ())

    def test_right_then_down(self) -> None:
        self.assertEqual(moves_from_origin(1, 2), ('right', 'right', 'down'))
        self.assertEqual(moves_from_origin(0, 3), ('right', 'right', 'right'))
        self.assertEqual(moves_from_origin(2, 0), ('down', 'down'))

    def test_negative_clamped(self) -> None:
        self.assertEqual(moves_from_origin(-1, -5), ())


class TestPlanSelect(unittest.TestCase):

    def test_char_found_builds_plan(self) -> None:
        cx, cy = _cell_center(1, 4)
        words = [('选择探梦者', 960.0, 150.0), ('阿工', cx, cy), ('确认', 1700.0, 980.0)]
        plan = plan_select('阿工', words, W, H)
        self.assertIsInstance(plan, SelectPlan)
        self.assertTrue(plan.found)
        self.assertEqual((plan.row, plan.col), (1, 4))
        self.assertEqual(plan.moves, ('right', 'right', 'right', 'right', 'down'))
        self.assertIn('阿工', plan.label)

    def test_char_not_found_defaults_to_first_cell(self) -> None:
        words = [('选择探梦者', 960.0, 150.0), ('确认', 1700.0, 980.0)]
        plan = plan_select('不存在的角色', words, W, H)
        self.assertFalse(plan.found)
        self.assertEqual(plan.moves, ())
        self.assertEqual((plan.row, plan.col), (0, 0))
        self.assertIn('第一格', plan.label)

    def test_empty_char_defaults_to_first_cell(self) -> None:
        plan = plan_select('', [], W, H)
        self.assertFalse(plan.found)
        self.assertEqual(plan.moves, ())

    def test_first_cell_char_found_still_no_moves(self) -> None:
        cx, cy = _cell_center(0, 0)
        plan = plan_select('阿工', [('阿工', cx, cy)], W, H)
        self.assertTrue(plan.found)
        self.assertEqual(plan.moves, ())


class TestClassifySelectWords(unittest.TestCase):

    def test_j_continue_prompt_is_not_shop(self) -> None:
        # 0.3.9 B3：「按[J]键继续」不能把画面判成 shop
        words = [('按[J]键继续', 960.0, 900.0), ('本轮得分', 700.0, 500.0), ('3966', 1000.0, 500.0)]
        self.assertIsNone(classify_select_words(words))

    def test_shop_requires_buy_or_coin(self) -> None:
        self.assertEqual(classify_select_words([('刷新', 300.0, 800.0)]), None)
        self.assertEqual(classify_select_words([('购买', 600.0, 700.0)]), 'shop')
        self.assertEqual(classify_select_words([('买入', 600.0, 700.0)]), 'shop')
        self.assertEqual(classify_select_words([('金币', 200.0, 80.0), ('12', 260.0, 80.0)]), 'shop')

    def test_coin_in_battle_with_wave_is_not_shop(self) -> None:
        words = [('金币 12', 200.0, 80.0), ('第 3 波', 960.0, 60.0)]
        self.assertEqual(classify_select_words(words), 'battle')

    def test_select_and_result(self) -> None:
        self.assertEqual(classify_select_words([('选择探梦者', 960.0, 150.0)]), 'select')
        self.assertEqual(classify_select_words([('使用角色', 1700.0, 1000.0)]), 'select')
        self.assertEqual(classify_select_words([('挑战失败', 960.0, 500.0)]), 'result')


class TestFindLeavePos(unittest.TestCase):

    def test_j_continue_prompt_not_leave_button(self) -> None:
        words = [('按[J]键继续', 960.0, 900.0)]
        self.assertIsNone(find_leave_pos(words))

    def test_leave_button_found(self) -> None:
        words = [('按[J]键继续', 960.0, 900.0), ('下一波', 1500.0, 950.0)]
        hit = find_leave_pos(words)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], '下一波')
        self.assertEqual((hit[1], hit[2]), (1500.0, 950.0))

    def test_plain_continue_allowed(self) -> None:
        hit = find_leave_pos([('继续', 1500.0, 950.0)])
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], '继续')


if __name__ == '__main__':
    unittest.main()