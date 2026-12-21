"""极简对照版策略单元测试（snake_simple / hounds_simple，纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.hounds_brain import HoundCell, HoundsState
from arcade_ace.games.hounds_simple import SimpleHounds
from arcade_ace.games.snake_brain import (CELL_EMPTY, CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, Dir,
                                          SnakeState)
from arcade_ace.games.snake_simple import simple_decide


def _snake(body, direction, extra=None, enemy_heads=None, rows=25, cols=29):
    grid = [[int(CELL_EMPTY)] * cols for _ in range(rows)]
    for r, c in body:
        grid[r][c] = int(CELL_PLAYER)
    for (r, c), v in (extra or {}).items():
        grid[r][c] = int(v)
    return SnakeState(rows=rows, cols=cols, grid=grid, player_body=list(body), direction=int(direction),
                      enemy_heads=list(enemy_heads or ()))


class TestSnakeSimple(unittest.TestCase):
    def setUp(self) -> None:
        self.body = [(12, 14), (13, 14), (14, 14), (15, 14), (16, 14), (17, 14)]

    def test_open_board_goes_straight_and_boosts(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP))
        self.assertIsNone(a.turn_to)
        self.assertTrue(a.boost)
        self.assertEqual(a.reason, 'simple')

    def test_food_right_turns_right(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP, {(12, 25): CELL_FOOD}))
        self.assertEqual(a.turn_to, int(Dir.RIGHT))

    def test_food_ahead_goes_straight(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP, {(5, 14): CELL_FOOD}))
        self.assertIsNone(a.turn_to)

    def test_blocked_ahead_turns(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP, {(11, 14): CELL_SOLID}))
        self.assertIn(a.turn_to, (int(Dir.LEFT), int(Dir.RIGHT)))

    def test_wall_two_steps_ahead_turns_now(self) -> None:
        body = [(1, 10), (2, 10), (3, 10), (4, 10)]
        a = simple_decide(_snake(body, Dir.UP, rows=25, cols=29))
        self.assertIsNotNone(a.turn_to)

    def test_enemy_head_ahead_is_avoided(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP, enemy_heads=[(10, 14, int(Dir.DOWN))]))
        self.assertNotEqual(a.turn_to, None)
        self.assertNotEqual(a.turn_to, int(Dir.UP))

    def test_no_safe_direction(self) -> None:
        a = simple_decide(_snake(self.body, Dir.UP, {(11, 14): CELL_SOLID, (12, 13): CELL_SOLID, (12, 15): CELL_SOLID}))
        self.assertIsNone(a.turn_to)
        self.assertEqual(a.reason, 'simple_no_safe_dir')

    def test_power_bonus(self) -> None:
        # 正前方是 POWER：直行；右侧是 FOOD 也不换（POWER 分更高）
        a = simple_decide(_snake(self.body, Dir.UP, {(11, 14): CELL_POWER}))
        self.assertIsNone(a.turn_to)


class TestHoundsSimple(unittest.TestCase):
    @staticmethod
    def _grid(text: str):
        m = {'.': HoundCell.EMPTY, 'R': HoundCell.BLOCK_RED, 'S': HoundCell.SPARTAN, 'H': HoundCell.HARD,
             'D': HoundCell.DOG, 'O': HoundCell.POMEGRANATE, 'L': HoundCell.LAYER, '!': HoundCell.SPIKE}
        return [[int(m[ch]) for ch in line] for line in text.split('|')]

    def _state(self, text: str, stable: bool = True) -> HoundsState:
        grid = self._grid(text)
        dog = None
        for r, row in enumerate(grid):
            for c, v in enumerate(row):
                if v == int(HoundCell.DOG):
                    dog = (r, c)
        return HoundsState(rows=len(grid), cols=len(grid[0]), grid=grid, dog_pos=dog, stable=stable)

    def test_empty_below_drops(self) -> None:
        st = self._state('...|.D.|...')
        self.assertEqual(SimpleHounds().decide(st).kind, 'drop')

    def test_soft_below_digs_down(self) -> None:
        st = self._state('...|.D.|.R.')
        self.assertEqual(SimpleHounds().decide(st).kind, 'dig_down')

    def test_spartan_below_digs_five_times(self) -> None:
        # 左右都是硬墙，只能打下面的斯巴达（易碎墙，5 下）；连打 4 下仍继续，第 5 下后清账
        st = self._state('HHH|HDH|HSH')
        b = SimpleHounds()
        for _ in range(4):
            act = b.decide(st)
            self.assertEqual(act.kind, 'dig_down')
            b.note_dig_executed(2, 1, int(HoundCell.SPARTAN))
        self.assertEqual(b._spartan_hits, 4)
        self.assertEqual(b.decide(st).kind, 'dig_down')
        b.note_dig_executed(2, 1, int(HoundCell.SPARTAN))
        self.assertEqual(b._spartan_hits, 0)   # 打满 5 下清账

    def test_spartan_breakable_wall_prefers_cheaper_detour(self) -> None:
        # 下面是斯巴达（易碎墙，代价 5），两侧是空列可绕：优先绕路而不是硬打
        st = self._state('...|.D.|.S.')
        self.assertIn(SimpleHounds().decide(st).kind, ('move_left', 'move_right'))

    def test_hard_wall_blocks_and_spartan_breakable(self) -> None:
        # 下方硬块（墙）不可挖，左右是斯巴达：不能选 dig_down，应挖侧面斯巴达/或绕路
        st = self._state('...|SDH|...')
        act = SimpleHounds().decide(st)
        self.assertNotEqual(act.kind, 'dig_down')

    def test_overhead_block_dodges_to_free_column(self) -> None:
        st = self._state('.S.|.D.|...')
        self.assertEqual(SimpleHounds().decide(st).kind, 'move_left')

    def test_laser_crouches(self) -> None:
        st = self._state('.S.|.D.|...')
        st.laser_cols = (1,)
        self.assertEqual(SimpleHounds().decide(st).kind, 'crouch')

    def test_unstable_waits(self) -> None:
        st = self._state('...|.D.|...', stable=False)
        self.assertEqual(SimpleHounds().decide(st).kind, 'wait')


if __name__ == '__main__':
    unittest.main()