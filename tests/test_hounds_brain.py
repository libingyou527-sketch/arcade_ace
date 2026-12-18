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

    def test_layer_unlocks_once_then_blacklists_after_two_attempts(self) -> None:
        grid = make_grid(8, 7)
        grid[4] = [int(HoundCell.LAYER)] * 7
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        brain = HoundsBrain('depth')
        act1 = brain.decide(state)
        self.assertEqual(act1.kind, 'dig_down')
        self.assertEqual(act1.reason, 'unlock_layer')
        brain.note_dig_executed(4, 2, int(HoundCell.LAYER))
        act2 = brain.decide(state)
        self.assertEqual(act2.reason, 'unlock_layer')
        brain.note_dig_executed(4, 2, int(HoundCell.LAYER))
        act3 = brain.decide(state)
        # 2 次未消失：不再攻击该层，换去下方可挖的列
        self.assertNotEqual(act3.kind, 'dig_down')
        self.assertIn(act3.kind, ('dig_left', 'dig_right'))
        self.assertIn((4, 2), brain._blocked_layers)

    def test_hard_below_all_blocked_never_attacks_hard(self) -> None:
        grid = make_grid(5, 5)
        grid[3] = [int(HoundCell.HARD)] * 5
        grid[2][1] = int(HoundCell.BLOCK_RED)
        grid[2][3] = int(HoundCell.BLOCK_RED)
        grid[1][2] = int(HoundCell.BLOCK_BLUE)
        state = HoundsState(rows=5, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        brain = HoundsBrain('depth')
        for _ in range(3):
            action = brain.decide(state)
            self.assertNotEqual(action.kind, 'dig_down')
            self.assertIn(action.kind, ('dig_left', 'dig_right', 'dig_up', 'move_left', 'move_right', 'jump', 'wait'))

    def test_spartan_counter_ignores_layer_digs(self) -> None:
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(2, 2, int(HoundCell.LAYER))
        self.assertEqual(brain._spartan_hits, 1)
        self.assertEqual(brain._layer_hits, 1)


if __name__ == '__main__':
    unittest.main()