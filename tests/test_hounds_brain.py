"""噬魂犬3策略算法单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.hounds_brain import HoundCell, HoundsBrain, HoundsState


def make_grid(rows: int, cols: int, default: int = int(HoundCell.EMPTY)) -> list[list[int]]:
    return [[default] * cols for _ in range(rows)]


class TestHoundsBrain(unittest.TestCase):

    def test_unstable_or_missing_dog_waits(self) -> None:
        grid = make_grid(6, 5)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=False)
        self.assertEqual(brain.decide(state).kind, 'wait')
        state2 = HoundsState(rows=6, cols=5, grid=grid, dog_pos=None, stable=True)
        self.assertEqual(brain.decide(state2).kind, 'wait')

    def test_digs_down_soft_block(self) -> None:
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.BLOCK_RED)
        grid[3][2] = int(HoundCell.BLOCK_BLUE)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_down')

    def test_hard_below_moves_sideways(self) -> None:
        grid = make_grid(6, 5)
        grid[3][2] = int(HoundCell.HARD)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_BLUE)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertIn(action.kind, ('move_left', 'move_right'))

    def test_hanging_block_and_blocked_below_evacuates(self) -> None:
        grid = make_grid(6, 5)
        grid[0][2] = int(HoundCell.BLOCK_RED)   # 头顶悬空方块
        grid[3][2] = int(HoundCell.HARD)        # 下方挖不动
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertIn(action.kind, ('move_left', 'move_right'))
        self.assertEqual(action.reason, 'evac_move')

    def test_spartan_needs_five_hits(self) -> None:
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        brain = HoundsBrain('depth')
        self.assertEqual(brain.decide(state).kind, 'dig_down')
        for _ in range(4):
            brain.note_dig_executed(2, 2)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'break_spartan')

    def test_pomegranate_profile_walks_to_pomegranate(self) -> None:
        grid = make_grid(6, 5)
        grid[3][1] = int(HoundCell.BLOCK_RED)          # 支撑：避免判定为悬空下落
        grid[2][3] = int(HoundCell.POMEGRANATE)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 1), stable=True)
        action = HoundsBrain('pomegranate').decide(state)
        self.assertEqual(action.kind, 'move_right')

    def test_low_energy_prioritizes_pomegranate(self) -> None:
        grid = make_grid(6, 5)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[2][3] = int(HoundCell.POMEGRANATE)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 1), stable=True, energy=5.0)
        action = HoundsBrain('depth', energy_warn_seconds=18).decide(state)
        self.assertEqual(action.kind, 'move_right')

    def test_cluster_bonus_prefers_big_same_color_combo(self) -> None:
        grid = make_grid(6, 5)
        # 正下方是孤立蓝块，且有头顶悬空块（惩罚下挖）
        grid[0][2] = int(HoundCell.BLOCK_RED)
        grid[3][2] = int(HoundCell.BLOCK_BLUE)
        # 左侧是 4 连红块：侧挖可触发连锁消除（且左侧上方没有悬空块）
        grid[2][1] = int(HoundCell.BLOCK_RED)
        grid[2][0] = int(HoundCell.BLOCK_RED)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][0] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_left')

    def test_depth_profile_opportunistically_collects_near_pomegranate(self) -> None:
        grid = make_grid(6, 5)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[2][3] = int(HoundCell.POMEGRANATE)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 1), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_right')
        self.assertIn(action.reason, ('pomegranate', 'pomegranate_opportunist'))

    def test_crouches_in_any_laser_column(self) -> None:
        grid = make_grid(6, 5)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True,
                            laser_cols=(2, 4))
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'crouch')
        self.assertEqual(action.reason, 'laser')


if __name__ == '__main__':
    unittest.main()