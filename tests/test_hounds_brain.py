"""噬魂犬3策略算法单元测试（纯标准库 unittest）。

0.3.5 重写后：策略 = 固定优先级决策管线 + BFS 全图路径规划（最深可达行）+ 头顶掉落优先躲避。
"""

from __future__ import annotations

import unittest

from arcade_ace.games.hounds_brain import HoundCell, HoundsBrain, HoundsState, grid_hard_ratio


def make_grid(rows: int, cols: int, default: int = int(HoundCell.EMPTY)) -> list[list[int]]:
    return [[default] * cols for _ in range(rows)]


def spartan_shaft(rows: int = 6, cols: int = 5) -> list[list[int]]:
    """一条只有中间一列能走的竖井：两侧全是硬块，狗只能往下打。"""
    grid = make_grid(rows, cols, default=int(HoundCell.HARD))
    for r in range(rows):
        grid[r][cols // 2] = int(HoundCell.EMPTY)
    return grid


class TestHoundsBrain(unittest.TestCase):

    # ---------------------------------------------------------- 基础推进
    def test_unstable_keeps_digging_instead_of_waiting(self) -> None:
        # 不稳定（方块下落动画）时绝不原地干等：站着不动会被天花板掉块连续砸中
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.BLOCK_RED)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=False)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'unstable_dig')
        # 下方完全堵死才允许等待
        grid2 = make_grid(6, 5)
        grid2[2][2] = int(HoundCell.HARD)
        state2 = HoundsState(rows=6, cols=5, grid=grid2, dog_pos=(1, 2), stable=False)
        self.assertEqual(HoundsBrain('depth').decide(state2).kind, 'wait')
        # 无狗才等
        state3 = HoundsState(rows=6, cols=5, grid=grid, dog_pos=None, stable=False)
        self.assertEqual(HoundsBrain('depth').decide(state3).kind, 'wait')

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
        # 头顶悬块（空隙≥1）会触发掉块闪避，同样是横移，语义一致
        self.assertIn(action.reason, ('evac_move', 'dodge_drop'))

    def test_layer_stone_always_diggable_ignoring_depth(self) -> None:
        # 0.3.7 A3：视觉已把「百层石块（灰蓝钻石，LAYER）」与「深蓝螺旋无敌块（HARD）」分开，
        # depth 不再做门控（depth OCR 3 秒一次且滞后 ±5）—— 任意 depth 下 LAYER 都直接挖
        grid = make_grid(8, 7)
        grid[4] = [int(HoundCell.LAYER)] * 7
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        for depth in (57, 100, 111):
            state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True, depth=depth)
            act = HoundsBrain('depth').decide(state)
            self.assertEqual(act.kind, 'dig_down')
            self.assertEqual(act.reason, 'unlock_layer')
        # 无敌块（视觉归 HARD）：任何深度都不挖
        grid2 = make_grid(8, 7)
        grid2[4] = [int(HoundCell.HARD)] * 7
        grid2[3][1] = int(HoundCell.BLOCK_RED)
        grid2[3][3] = int(HoundCell.BLOCK_RED)
        for depth in (100, 200):
            state = HoundsState(rows=8, cols=7, grid=grid2, dog_pos=(3, 2), stable=True, depth=depth)
            self.assertNotEqual(HoundsBrain('depth').decide(state).kind, 'dig_down')

    def test_invincible_block_blacklisted_after_six_digs(self) -> None:
        # 视觉把无敌块看成普通块：连挖 6 次不消失 → 拉黑，不再攻击
        grid = make_grid(8, 5)
        grid[3][2] = int(HoundCell.BLOCK_RED)
        grid[2][1] = int(HoundCell.BLOCK_BLUE)
        grid[2][3] = int(HoundCell.BLOCK_BLUE)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        for _ in range(6):
            brain.note_dig_executed(3, 2, int(HoundCell.BLOCK_RED))
            brain.decide(state)
        self.assertIn((3, 2), brain._invincible)
        action = brain.decide(state)
        self.assertNotEqual(action.kind, 'dig_down')

    def test_clear_above_when_below_is_hard_and_idle(self) -> None:
        # 头顶砸下来的块：下方是硬块 → 向上吸碎它，而不是干等挨砸
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True,
                            idle_seconds=1.0)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_up')
        self.assertEqual(action.reason, 'clear_above')

    def test_stuck_breaks_out_instead_of_waiting_forever(self) -> None:
        # 同一格连续 22 帧没位移 → 破局：全硬块被围时只剩「跳」可用（不再盲目 dig 硬块/无敌块）
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True)
        action = None
        for _ in range(23):
            action = brain.decide(state)
        self.assertIsNotNone(action)
        self.assertEqual(action.kind, 'jump')
        self.assertEqual(action.reason, 'breakout_jump')

    def test_stuck_breakout_does_not_clear_dig_blacklists(self) -> None:
        # 0.3.7 A3：22 帧卡住破局**不清**「打不动」黑名单
        # （真机 21:27 死循环：打 2 次拉黑 → 22 帧卡住清空 → 再打同一块）
        grid = spartan_shaft(8, 5)
        grid[3][2] = int(HoundCell.BLOCK_RED)
        brain = HoundsBrain('depth')
        brain._invincible.add((3, 2))
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = None
        for _ in range(23):
            action = brain.decide(state)
        self.assertIn((3, 2), brain._invincible)   # 黑名单仍在
        self.assertNotEqual(action.kind, 'dig_down')   # 不再去打这块
        self.assertEqual(action.reason, 'breakout_jump')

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

    def test_spartan_is_a_valid_path_down(self) -> None:
        # 整排硬块只有中间一个缺口，缺口是斯巴达块：这条唯一通路必须认
        grid = make_grid(7, 5)
        grid[3] = [int(HoundCell.HARD)] * 5
        grid[3][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=7, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertIn(action.reason, ('hit_spartan', 'break_spartan'))

    def test_never_drops_into_spike(self) -> None:
        # 下方是地刺：绝不下落（踩上去掉血），只能横移/等待
        grid = make_grid(6, 5)
        grid[3][2] = int(HoundCell.SPIKE)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertNotEqual(action.kind, 'drop')
        self.assertNotEqual(action.kind, 'dig_down')

    def test_energy_critical_digs_when_no_pomegranate_nearby(self) -> None:
        grid = make_grid(6, 5)
        grid[3][2] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True, energy=3.0)
        action = HoundsBrain('depth', energy_warn_seconds=18).decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'energy_dig')

    def test_unstable_frames_continue_spartan_combo(self) -> None:
        # 真机「打两下不打了」：不稳定帧分支也必须继续连击，不能 wait
        grid = spartan_shaft(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        self.assertEqual(brain.decide(state).reason, 'hit_spartan')
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        # 之后棋盘抖动（不稳定帧，且视觉把块改判成 HARD）：仍要 dig_down 继续连击，绝不 wait
        grid[2][2] = int(HoundCell.HARD)
        unstable = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=False)
        action = brain.decide(unstable)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'unstable_spartan')
        # 不稳定帧里下方首次识别成斯巴达块也要直接开打
        grid2 = make_grid(6, 5)
        grid2[2][2] = int(HoundCell.SPARTAN)
        state2 = HoundsState(rows=6, cols=5, grid=grid2, dog_pos=(1, 2), stable=False)
        self.assertEqual(HoundsBrain('depth').decide(state2).reason, 'unstable_spartan')

    def test_stuck_counter_ignores_active_digging(self) -> None:
        # 原地连续挖掘（斯巴达 5 连击）不是「卡死」：22 帧 breakout 会把第 3~5 下拦腰截断
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[3][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True)
        last = None
        for _ in range(40):
            last = brain.decide(state)
            self.assertEqual(last.kind, 'dig_down')
            self.assertNotIn(last.reason, ('breakout_dig', 'breakout_side', 'breakout_jump'))
            brain.note_action(last)
        self.assertEqual(last.reason, 'hit_spartan')

    def test_clear_above_does_not_interrupt_spartan_combo(self) -> None:
        # 头顶砸着软块、下方是打了一半的斯巴达：先打完 5 连击，绝不分心抬头
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.BLOCK_RED)
        grid[3][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True, idle_seconds=1.5)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'hit_spartan')

    def test_spartan_combo_survives_one_cell_side_step(self) -> None:
        # 连击途中侧移一格躲落石再回来：打了一半的次数不能清零
        grid = make_grid(8, 7)
        grid[3][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 1), stable=True)
        brain.decide(state)
        self.assertEqual(brain._spartan_hits, 2)

    def test_exhausted_spartan_can_still_dig_side_spartan(self) -> None:
        # 下方斯巴达打满 5 下仍是块（拉黑当硬块）→ 侧边斯巴达也是路，不能原地 jump 等死
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[3][2] = int(HoundCell.EMPTY)
        grid[4][2] = int(HoundCell.SPARTAN)
        grid[3][1] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain._exhausted.add((4, 2))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_left')
        self.assertIn(action.reason, ('dig_spartan_1', 'combat_spartan', 'dig_col_1'))

    def test_spartan_above_gets_dug_up_when_below_hard(self) -> None:
        # 下方硬块、两侧无路时抬头把斯巴达吸掉（不能只会 jump 死循环）
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[3][2] = int(HoundCell.EMPTY)
        grid[2][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_up')
        self.assertEqual(action.reason, 'eat_upward')

    def test_grid_hard_ratio(self) -> None:
        grid = make_grid(4, 5, default=int(HoundCell.HARD))
        self.assertAlmostEqual(grid_hard_ratio(grid), 1.0)
        grid[1][1] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.BLOCK_RED)
        self.assertAlmostEqual(grid_hard_ratio(grid), 18.0 / 20.0)
        self.assertAlmostEqual(grid_hard_ratio([]), 0.0)

    # ---------------------------------------------------------- 0.3.4：斯巴达 5 连击不被打断
    def test_spartan_needs_five_hits(self) -> None:
        grid = spartan_shaft(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        brain = HoundsBrain('depth')
        self.assertEqual(brain.decide(state).kind, 'dig_down')
        for _ in range(4):
            brain.note_dig_executed(2, 2)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'break_spartan')

    def test_spartan_keeps_hitting_after_visual_reclass(self) -> None:
        # 真机：斯巴达受击后会被重新分类成硬块，旧逻辑「格子不再是 SPARTAN 就清零」导致打两下就放弃
        grid = spartan_shaft(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        self.assertEqual(brain.decide(state).reason, 'hit_spartan')
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        # 视觉改判成硬块：仍然要继续打，不能清零/绕路
        grid[2][2] = int(HoundCell.HARD)
        brain.note_dig_executed(2, 2, int(HoundCell.HARD))
        self.assertEqual(brain._spartan_hits, 3)
        self.assertEqual(brain.decide(state).reason, 'hit_spartan')
        brain.note_dig_executed(2, 2, int(HoundCell.HARD))
        self.assertEqual(brain.decide(state).reason, 'break_spartan')

    def test_spartan_exhausted_after_five_hits_on_fake_block(self) -> None:
        # 打满 5 下仍不消失 → 拉黑（其实是硬块），不再无限连击
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        for _ in range(5):
            brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        grid[2][2] = int(HoundCell.HARD)
        action = brain.decide(state)
        # 第 1 帧只计数：视觉有延迟，别把刚打穿的斯巴达块立刻拉黑成死路
        self.assertNotIn((2, 2), brain._exhausted)
        action = brain.decide(state)
        self.assertIn((2, 2), brain._exhausted)
        self.assertNotEqual(action.reason, 'hit_spartan')

    def test_broken_spartan_not_blacklisted_on_visual_lag(self) -> None:
        # 打完第 5 下：块实际已碎，但视觉延迟 1 帧仍显示斯巴达 → 不能拉黑/绕开，应往下走(或再补一下)
        grid = spartan_shaft(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        for _ in range(5):
            brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        action = brain.decide(state)          # 迟到 1 帧的旧画面：仍是 SPARTAN
        self.assertNotIn((2, 2), brain._exhausted)
        self.assertEqual(action.kind, 'dig_down')
        grid[2][2] = int(HoundCell.EMPTY)     # 下一帧刷新：块没了
        action2 = brain.decide(state)
        self.assertEqual(action2.kind, 'drop')

    def test_spartan_combo_survives_single_walkable_misread(self) -> None:
        # 受击后龟裂变暗的斯巴达块被误读成空格 1 帧：连击记账不能清零（连续 2 帧判空才信）
        grid = spartan_shaft(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        self.assertEqual(brain.decide(state).reason, 'hit_spartan')
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        grid[2][2] = int(HoundCell.EMPTY)        # 1 帧误判
        act = brain.decide(state)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'hit_spartan')
        self.assertEqual(brain._spartan_hits, 2)
        brain.decide(state)                      # 连续第 2 帧判空 → 才认定真碎了
        self.assertEqual(brain._spartan_hits, 0)
        self.assertIsNone(brain._spartan_pos)

    def test_spartan_combo_beats_pomegranate_detour(self) -> None:
        # 能量告急时也不能中途拐去石榴 → 连击清零；先打满 5 下
        grid = make_grid(8, 7)
        grid[3][2] = int(HoundCell.SPARTAN)
        grid[3][4] = int(HoundCell.POMEGRANATE)
        brain = HoundsBrain('depth', energy_warn_seconds=18)
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True, energy=3.0)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'hit_spartan')

    def test_spartan_combo_beats_falling_block_threat(self) -> None:
        # 头顶悬着软块（空隙 2 格，还没马上砸到）：连击优先打完
        grid = make_grid(8, 7)
        grid[0][2] = int(HoundCell.BLOCK_RED)    # 悬空（gap=2）
        grid[4][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'hit_spartan')

    def test_spartan_combo_beats_unstable_drop_misread(self) -> None:
        # 不稳定帧 + 视觉把裂纹块读成空格：仍要继续打
        grid = make_grid(6, 5)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        grid[2][2] = int(HoundCell.EMPTY)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=False)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'unstable_spartan')
        self.assertEqual(brain._spartan_hits, 2)

    def test_spartan_side_hit_uses_side_direction(self) -> None:
        # 连击目标在左侧一格：dog (3,1) 打 (3,2) → 必须是 dig_right
        grid = make_grid(8, 7)
        grid[3][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(3, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 1), stable=True)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_right')
        self.assertEqual(action.reason, 'hit_spartan')

    # ---------------------------------------------------------- 0.3.7：无敌块(HARD) 绝不攻击 / 百层石块(LAYER) 可挖
    def test_unstable_never_attacks_hard_invincible(self) -> None:
        # 深蓝螺旋无敌块在视觉层就是 HARD：不稳定帧也不许 dig；百层石块(LAYER) 才是可解锁的
        grid = make_grid(8, 7)
        grid[3][2] = int(HoundCell.HARD)         # 下方
        grid[1][2] = int(HoundCell.HARD)         # 上方
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=100)
        act = HoundsBrain('depth').decide(state)
        self.assertNotIn(act.kind, ('dig_down', 'dig_up'))
        grid2 = make_grid(8, 7)
        grid2[3][2] = int(HoundCell.LAYER)
        grid2[1][2] = int(HoundCell.LAYER)
        state2 = HoundsState(rows=8, cols=7, grid=grid2, dog_pos=(2, 2), stable=False, depth=100)
        self.assertEqual(HoundsBrain('depth').decide(state2).kind, 'dig_down')

    def test_unstable_dig_up_only_for_layer_stone(self) -> None:
        # 下方堵死 → 下落动画期间只能向上吸：无敌块(HARD)不吸，百层石块(LAYER)才吸
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.HARD)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=100)
        self.assertNotEqual(HoundsBrain('depth').decide(state).kind, 'dig_up')
        grid[1][2] = int(HoundCell.LAYER)
        act = HoundsBrain('depth').decide(state)
        self.assertEqual(act.kind, 'dig_up')
        self.assertEqual(act.reason, 'unstable_dig_up')

    def test_clear_above_skips_hard_invincible(self) -> None:
        # 头顶是无敌块（HARD）：别抬头白打
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.HARD)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True,
                            idle_seconds=1.0, depth=100)
        act = HoundsBrain('depth').decide(state)
        self.assertNotEqual(act.kind, 'dig_up')

    def test_pomegranate_bfs_treats_spartan_as_passable(self) -> None:
        # 被一排硬块堵住、只有中间一块斯巴达能破：BFS 必须把斯巴达当可挖通路
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[3][2] = int(HoundCell.SPARTAN)
        grid[4][2] = int(HoundCell.EMPTY)
        grid[5][2] = int(HoundCell.POMEGRANATE)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True)
        step = HoundsBrain('pomegranate')._plan_to_pomegranate(state, max_depth=8)
        self.assertIsNotNone(step)
        self.assertEqual(step.kind, 'dig_down')

    # ---------------------------------------------------------- 0.3.5：BFS 路径规划
    def test_bfs_returns_first_step_of_long_path(self) -> None:
        # 唯一通路：先左移一格，再一路下落（多步路径只返回第一步）
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[1][1] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.EMPTY)   # 狗
        grid[2][1] = int(HoundCell.EMPTY)
        grid[3][1] = int(HoundCell.EMPTY)
        grid[4][1] = int(HoundCell.EMPTY)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')

    def test_bfs_prefers_cheaper_soft_path_over_spartan(self) -> None:
        # 正下方是斯巴达（要 5 下），左边是软块（1 下）且能下到同样深 → 走软的
        grid = make_grid(7, 5, default=int(HoundCell.HARD))
        grid[1][2] = int(HoundCell.EMPTY)             # 狗
        grid[2][2] = int(HoundCell.SPARTAN)
        grid[1][1] = int(HoundCell.EMPTY)
        grid[2][1] = int(HoundCell.BLOCK_RED)
        grid[3][1] = int(HoundCell.EMPTY)
        grid[4][1] = int(HoundCell.EMPTY)
        grid[5][1] = int(HoundCell.EMPTY)
        grid[3][2] = int(HoundCell.EMPTY)
        grid[4][2] = int(HoundCell.EMPTY)
        grid[5][2] = int(HoundCell.EMPTY)
        state = HoundsState(rows=7, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')   # 先走到 (1,1)，下一步才是 dig_down 打红块

    def test_bfs_plan_goes_left_through_cracked_spartan_to_pomegranate(self) -> None:
        # 真机深度 116 截图盘面：脚下整排是深蓝螺旋无敌块（视觉 HARD，不可挖），唯一能下去的口在左边：
        # (4,3) 空格 → (4,2) 龟裂斯巴达 → (4,1) 斯巴达 → (4,0) 紫块 → (5,0) 石榴
        P, R, W, S, O, H, E = (int(HoundCell.BLOCK_PURPLE), int(HoundCell.BLOCK_RED),
                               int(HoundCell.BLOCK_WHITE), int(HoundCell.SPARTAN),
                               int(HoundCell.POMEGRANATE), int(HoundCell.HARD),
                               int(HoundCell.EMPTY))
        grid = [
            [P, E, E, E, E, E, E],
            [P, E, E, E, E, E, E],
            [R, R, E, E, E, E, E],
            [P, W, E, E, E, E, E],
            [P, S, S, E, E, E, E],
            [O, H, H, H, H, H, H],
            [H, W, W, W, P, W, P],
            [H, W, P, P, R, P, R],
            [H, W, S, P, P, W, P],
        ]
        state = HoundsState(rows=9, cols=7, grid=grid, dog_pos=(4, 4), stable=True, depth=116)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')   # 先走到 (4,3)，下一步才是打龟裂斯巴达

        # 狗在 (4,3) 时：正对龟裂斯巴达 → 直接开打（dig_left），而不是去挖脚下的 L
        state2 = HoundsState(rows=9, cols=7, grid=grid, dog_pos=(4, 3), stable=True, depth=116)
        action2 = HoundsBrain('depth').decide(state2)
        self.assertEqual(action2.kind, 'dig_left')
        self.assertEqual(action2.reason, 'dig_spartan_2')

    def test_invincible_row_never_dug_even_when_row_below_has_soft(self) -> None:
        # 脚下是无敌块（视觉 HARD），即便它下面全是软块：绝不 down 打它
        grid = make_grid(8, 7)
        grid[4] = [int(HoundCell.HARD)] * 7
        grid[5] = [int(HoundCell.BLOCK_RED)] * 7
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 3), stable=True, depth=116)
        action = HoundsBrain('depth').decide(state)
        self.assertNotEqual(action.kind, 'dig_down')

    def test_same_row_dig_progress_when_no_descent(self) -> None:
        # 没有任何更深的落点，但同行有可挖的块 → 挖它（破块=进度），不能原地干等
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[2][3] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_right')
        self.assertEqual(action.reason, 'dig_col_3')

    def test_cluster_block_is_cheaper_than_isolated_block(self) -> None:
        # 左右两条路同深度同代价，一边是 4 连红块（连锁收益高）→ 选它
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)             # 狗
        grid[2][1] = int(HoundCell.BLOCK_RED)
        grid[2][0] = int(HoundCell.BLOCK_RED)
        grid[1][0] = int(HoundCell.BLOCK_RED)
        grid[1][1] = int(HoundCell.BLOCK_RED)
        grid[2][3] = int(HoundCell.BLOCK_RED)         # 孤立红块
        for c in (1, 3):
            grid[3][c] = int(HoundCell.EMPTY)
            grid[4][c] = int(HoundCell.EMPTY)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_left')

    # ---------------------------------------------------------- 0.3.5：头顶掉落优先躲避，躲不了再闪
    def test_overhead_dodge_beats_digging_down(self) -> None:
        # 头顶 gap=1 悬着软块、下方也是软块：必须先横移躲开，不能照旧往下挖
        grid = make_grid(8, 5)
        grid[0][2] = int(HoundCell.BLOCK_RED)    # 头顶 1 格空隙（马上砸）
        grid[3][2] = int(HoundCell.BLOCK_RED)    # 下方可挖
        grid[2][1] = int(HoundCell.EMPTY)
        grid[2][3] = int(HoundCell.EMPTY)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')
        self.assertEqual(action.reason, 'dodge_drop')

    def test_overhead_dodge_digs_side_when_gap_is_two(self) -> None:
        # gap=2（还有时间挖一次）：左右都是软块 → 侧挖躲开
        grid = make_grid(8, 5)
        grid[0][2] = int(HoundCell.BLOCK_BLUE)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(3, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertIn(action.kind, ('dig_left', 'dig_right'))
        self.assertEqual(action.reason, 'dodge_drop')

    def test_overhead_does_not_dodge_into_threatened_column(self) -> None:
        # 左侧列上方同样悬着块（也不安全）→ 只能躲到右侧
        grid = make_grid(8, 5)
        grid[0][2] = int(HoundCell.BLOCK_BLUE)   # 本列威胁（gap=1）
        grid[0][1] = int(HoundCell.BLOCK_RED)    # 左列也有威胁（gap=1）
        grid[2][1] = int(HoundCell.EMPTY)
        grid[2][3] = int(HoundCell.EMPTY)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_right')
        self.assertEqual(action.reason, 'dodge_drop')

    def test_overhead_flash_down_when_no_side_escape(self) -> None:
        # 左右都是硬块躲不了 → 「闪」：下方可走就向下闪一格
        grid = make_grid(8, 5, default=int(HoundCell.HARD))
        grid[0][2] = int(HoundCell.BLOCK_RED)    # 头顶 gap=1
        grid[1][2] = int(HoundCell.EMPTY)
        grid[2][2] = int(HoundCell.EMPTY)        # 狗
        grid[3][2] = int(HoundCell.EMPTY)        # 下方空
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'drop')
        self.assertEqual(action.reason, 'flash_down')

    def test_overhead_flash_jump_when_fully_cornered(self) -> None:
        # 左右硬块 + 下方硬块 → 闪也闪不走，最后只剩跳
        grid = make_grid(8, 5, default=int(HoundCell.HARD))
        grid[0][2] = int(HoundCell.BLOCK_RED)
        grid[1][2] = int(HoundCell.EMPTY)
        grid[2][2] = int(HoundCell.EMPTY)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'jump')
        self.assertEqual(action.reason, 'flash_jump')

    def test_overhead_urgent_beats_spartan_combo(self) -> None:
        # gap=1 马上砸到：连斯巴达 5 连击也得先让路（躲开比掉血强，连击可以回头重打）
        grid = make_grid(8, 7)
        grid[1][2] = int(HoundCell.BLOCK_RED)    # gap=1
        grid[4][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        action = brain.decide(state)
        self.assertIn(action.kind, ('move_left', 'move_right'))
        self.assertEqual(action.reason, 'dodge_drop')

    def test_unstable_frame_also_dodges_overhead_block(self) -> None:
        # 不稳定帧里头顶正掉块 → 也要先躲，而不是继续 dig_down
        grid = make_grid(8, 5)
        grid[2][2] = int(HoundCell.EMPTY)
        grid[0][2] = int(HoundCell.BLOCK_RED)    # 头顶 gap=1
        grid[3][2] = int(HoundCell.BLOCK_RED)    # 下方可挖
        grid[2][1] = int(HoundCell.EMPTY)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=False)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')
        self.assertEqual(action.reason, 'dodge_drop')

    # ---------------------------------------------------------- 0.3.7 B4 同行可挖打分
    def test_same_row_dig_prefers_bigger_space_behind(self) -> None:
        # 没有更深落点（四周 HARD 封死）：左右各一块软块，右边挖开后是个能走 3 格的空腔（挖后可达性高）
        # → 打分 40 + min(20, 4×3) + 20/1 = 72 > 左边 40 + 4 + 20 = 64 → dig_right
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)                 # 狗
        grid[2][1] = int(HoundCell.BLOCK_RED)             # 左边：后面只有 1 格空
        grid[2][0] = int(HoundCell.EMPTY)
        grid[2][3] = int(HoundCell.BLOCK_RED)             # 右边：后面 3 格空腔
        grid[2][4] = int(HoundCell.EMPTY)
        grid[1][4] = int(HoundCell.EMPTY)
        grid[0][4] = int(HoundCell.EMPTY)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_right')
        self.assertEqual(action.reason, 'dig_col_3')

    def test_same_row_dig_prefers_cheaper_block_when_space_equal(self) -> None:
        # 挖后可达性相同（两侧都是 0 空腔）→ 软块（1 下，+20）优先于斯巴达（5 下，+4）
        grid = make_grid(6, 7, default=int(HoundCell.HARD))
        grid[2][3] = int(HoundCell.EMPTY)                 # 狗
        grid[2][2] = int(HoundCell.SPARTAN)               # 左：斯巴达（孤立死块）
        grid[2][4] = int(HoundCell.BLOCK_RED)             # 右：软块（孤立死块）
        state = HoundsState(rows=6, cols=7, grid=grid, dog_pos=(2, 3), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_right')
        self.assertEqual(action.reason, 'dig_col_4')

    # ---------------------------------------------------------- 0.3.7 B5 fallback 重排
    def test_fallback_clears_diggable_overhead_first(self) -> None:
        # 四周全是 HARD、走不动：唯一可挖的是头顶软块 → dig_up / clear_above
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_up')
        self.assertEqual(action.reason, 'clear_above')

    def test_fallback_walks_to_nearest_same_row_diggable(self) -> None:
        # 头顶 HARD，同行左边隔 1 空格有软块、右边 HARD 封死 → 先走一步靠近软块（不跑 BFS）
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[2][1] = int(HoundCell.EMPTY)
        grid[2][0] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertIn(action.kind, ('move_left', 'dig_left'))

    def test_fallback_skips_direction_blocked_by_hard_block(self) -> None:
        # 左边紧贴 HARD（死路，后面就算有软块也不去）；右边隔 1 空格有软块 → 向右走
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[2][1] = int(HoundCell.HARD)
        grid[2][0] = int(HoundCell.BLOCK_RED)
        grid[2][3] = int(HoundCell.EMPTY)
        grid[2][4] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertIn(action.kind, ('move_right', 'dig_right'))
        self.assertTrue(action.kind.endswith('right'))

    def test_fallback_jump_is_rate_limited(self) -> None:
        # 全盘 HARD 无路可走：第一次跳，note_action 记账后 STUCK_JUMP_MIN_INTERVAL_S 内只 wait 不刷跳
        grid = make_grid(6, 5, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        first = brain.decide(state)
        self.assertEqual(first.kind, 'jump')
        self.assertEqual(first.reason, 'stuck_jump')
        brain.note_action(first)
        second = brain.decide(state)
        self.assertEqual(second.kind, 'wait')
        self.assertEqual(second.reason, 'stuck_wait')


if __name__ == '__main__':
    unittest.main()