"""噬魂犬3策略算法单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.hounds_brain import HoundCell, HoundsBrain, HoundsState, grid_hard_ratio


def make_grid(rows: int, cols: int, default: int = int(HoundCell.EMPTY)) -> list[list[int]]:
    return [[default] * cols for _ in range(rows)]


class TestHoundsBrain(unittest.TestCase):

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

    def test_spartan_keeps_hitting_after_visual_reclass(self) -> None:
        # 真机：斯巴达受击后会被重新分类成硬块，旧逻辑「格子不再是 SPARTAN 就清零」导致打两下就放弃
        grid = make_grid(6, 5)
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
        grid = make_grid(6, 5)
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

    def test_dodges_out_of_open_ceiling_when_idle(self) -> None:
        # 本列上方全空 = 天花板掉块直达；停滞超时后应横向挪到「上方有盖」的列
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.HARD)      # 下方挖不动，只能横移
        grid[1][1] = int(HoundCell.EMPTY)     # 左列可走
        grid[0][1] = int(HoundCell.HARD)      # 左列上方有硬块当盾
        grid[1][3] = int(HoundCell.EMPTY)     # 右侧也空，但上方无盖
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True, idle_seconds=1.6)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'move_left')
        self.assertEqual(action.reason, 'dodge_drop')

    def test_exhausted_spartan_treated_as_hard_and_walks_away(self) -> None:
        # 5 下没打穿 → 当硬块处理，不能继续输出挖掘键，也不能原地 wait
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        brain = HoundsBrain('depth')
        brain._exhausted.add((2, 2))
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True)
        action = brain.decide(state)
        self.assertIn(action.kind, ('move_left', 'move_right', 'dig_left', 'dig_right', 'dig_up', 'jump'))

    def test_dodge_does_not_interrupt_spartan_combo(self) -> None:
        # 斯巴达连击进行中，即使本列上方全空且停滞超时，也要先打满 5 下
        grid = make_grid(6, 5)
        grid[2][2] = int(HoundCell.SPARTAN)
        grid[0][1] = int(HoundCell.HARD)   # 左侧有盖，dodge 会想挪过去
        grid[1][1] = int(HoundCell.EMPTY)
        brain = HoundsBrain('depth')
        for _ in range(2):
            brain.note_dig_executed(2, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=6, cols=5, grid=grid, dog_pos=(1, 2), stable=True, idle_seconds=2.0)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'hit_spartan')

    def test_dodges_when_block_suspended_overhead(self) -> None:
        # 头顶隔着一个空格就是灵魂块 = 它正悬着往下掉；这时往下挖会被一路砸中，必须横移
        grid = make_grid(8, 5)
        grid[0][2] = int(HoundCell.BLOCK_BLUE)   # 悬空块
        grid[3][2] = int(HoundCell.BLOCK_RED)    # 下方可挖（旧逻辑会直接往下钻）
        grid[2][1] = int(HoundCell.EMPTY)        # 左右都能走
        grid[2][3] = int(HoundCell.EMPTY)
        state = HoundsState(rows=8, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.reason, 'dodge_drop')
        self.assertIn(action.kind, ('move_left', 'move_right'))

    def test_layer_only_unlocks_near_hundred_depth(self) -> None:
        # 非百层整：同花纹块是不可破坏的无敌块，绝不出挖掘键
        grid = make_grid(8, 7)
        grid[4] = [int(HoundCell.LAYER)] * 7
        grid[3][1] = int(HoundCell.BLOCK_RED)
        grid[3][3] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True, depth=57)
        action = HoundsBrain('depth').decide(state)
        self.assertNotEqual(action.kind, 'dig_down')
        # 百层整附近才允许攻击一次解锁
        state100 = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True, depth=100)
        act100 = HoundsBrain('depth').decide(state100)
        self.assertEqual(act100.kind, 'dig_down')
        self.assertEqual(act100.reason, 'unlock_layer')

    def test_invincible_block_blacklisted_after_six_digs(self) -> None:
        # 视觉把无敌块看成普通块：连挖 6 次不消失 → 拉黑，不再攻击
        # （6 而不是 4：斯巴达要 5 下才碎、深度的硬块也要多下，4 下就拉黑会把正常通路判死）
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
        # 头顶砸下来的块：下方是硬块、人已停滞 ≥0.9s → 向上吸碎它，而不是干等挨砸
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.BLOCK_RED)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True,
                           idle_seconds=1.0)
        action = HoundsBrain('depth').decide(state)
        self.assertEqual(action.kind, 'dig_up')
        self.assertEqual(action.reason, 'clear_above')

    def test_stuck_breaks_out_instead_of_waiting_forever(self) -> None:
        # 同一格连续 22 帧没位移 → 清空「打不动」黑名单并强制向下挖，不能在原地打转
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        brain = HoundsBrain('depth')
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True)
        action = None
        for _ in range(23):
            action = brain.decide(state)
        self.assertIsNotNone(action)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'breakout_dig')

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
        # 正下方是孤立蓝块，且有头顶悬空块（惩罚下挖；贴着狗=被压住不会掉，避免触发掉块闪避）
        grid[1][2] = int(HoundCell.BLOCK_RED)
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

    def test_spartan_is_a_valid_path_down(self) -> None:
        # 整排无敌格只有中间一个缺口，缺口是斯巴达块：这条唯一通路必须认，不能判「没路」去换列
        grid = make_grid(7, 5)
        grid[3] = [int(HoundCell.HARD)] * 5
        grid[3][2] = int(HoundCell.SPARTAN)
        state = HoundsState(rows=7, cols=5, grid=grid, dog_pos=(2, 2), stable=True)
        self.assertTrue(HoundsBrain('depth')._can_descend(grid, 7, 5, 2, 2, 0))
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
        # 真机「打两下不打了」：不稳定帧分支完全不处理斯巴达 → 每帧 wait，游戏里 5 连击被空拍清零。
        grid = make_grid(6, 5)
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
        # 原地连续挖掘（斯巴达 5 连击）不是「卡死」：旧版 22 帧就 breakout 把第 3~5 下拦腰截断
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
        # 「头上有物块 → 只会 jump 死循环」的出口：下方硬块、两侧无路时抬头把斯巴达吸掉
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
    def test_spartan_combo_survives_single_walkable_misread(self) -> None:
        # 受击后龟裂变暗的斯巴达块被误读成空格 1 帧：连击记账不能清零（连续 2 帧判空才信）
        grid = make_grid(6, 5)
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
        # 能量告急时旧逻辑会中途拐去石榴 → 连击清零；现在先打满 5 下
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
        # 头顶悬着软块要砸下来：旧逻辑会先横移躲（连击断）；打了一半的连击优先打完
        grid = make_grid(8, 7)
        grid[0][2] = int(HoundCell.BLOCK_RED)    # 悬空
        grid[4][2] = int(HoundCell.SPARTAN)
        brain = HoundsBrain('depth')
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        brain.note_dig_executed(4, 2, int(HoundCell.SPARTAN))
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(3, 2), stable=True)
        action = brain.decide(state)
        self.assertEqual(action.kind, 'dig_down')
        self.assertEqual(action.reason, 'hit_spartan')

    def test_spartan_combo_beats_unstable_drop_misread(self) -> None:
        # 不稳定帧 + 视觉把裂纹块读成空格：旧逻辑落到 unstable_drop → 连击清零；现在照样继续打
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

    # ---------------------------------------------------------- 0.3.4：无敌块（非窗口 LAYER）绝不攻击
    def test_unstable_never_attacks_invincible_layer(self) -> None:
        # 非百层整窗口：下方/上方的同花纹块是不可破坏的无敌块，不稳定帧也不许 dig
        grid = make_grid(8, 7)
        grid[3][2] = int(HoundCell.LAYER)        # 下方
        grid[1][2] = int(HoundCell.LAYER)        # 上方
        state57 = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=57)
        act = HoundsBrain('depth').decide(state57)
        self.assertNotIn(act.kind, ('dig_down', 'dig_up'))
        # 百层整窗口内才是真距离层：允许解锁
        state100 = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=100)
        self.assertEqual(HoundsBrain('depth').decide(state100).kind, 'dig_down')

    def test_unstable_dig_up_only_for_real_layer(self) -> None:
        # 下方堵死 → 下落动画期间只能向上吸：无敌块不吸，窗口内距离层才吸
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.LAYER)
        state57 = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=57)
        self.assertNotEqual(HoundsBrain('depth').decide(state57).kind, 'dig_up')
        state100 = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=False, depth=100)
        act100 = HoundsBrain('depth').decide(state100)
        self.assertEqual(act100.kind, 'dig_up')
        self.assertEqual(act100.reason, 'unstable_dig_up')

    def test_clear_above_skips_invincible_layer(self) -> None:
        # 头顶是同花纹无敌块（非窗口）：别抬头白打
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][2] = int(HoundCell.EMPTY)
        grid[1][2] = int(HoundCell.LAYER)
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 2), stable=True,
                            idle_seconds=1.0, depth=57)
        act = HoundsBrain('depth').decide(state)
        self.assertNotEqual(act.kind, 'dig_up')

    # ---------------------------------------------------------- 0.3.4：斯巴达寻路权重 = 普通块
    def test_side_spartan_weight_equals_soft_block(self) -> None:
        grid = make_grid(8, 7, default=int(HoundCell.HARD))
        grid[2][3] = int(HoundCell.EMPTY)
        grid[3][3] = int(HoundCell.HARD)         # 下方挖不动 → 走换列/侧挖分支
        grid[2][2] = int(HoundCell.SPARTAN)      # 左：斯巴达
        grid[2][4] = int(HoundCell.BLOCK_BLUE)   # 右：普通块（孤立 1 格）
        brain = HoundsBrain('depth')
        state = HoundsState(rows=8, cols=7, grid=grid, dog_pos=(2, 3), stable=True)
        ranked = brain._rank_candidate_actions(state, allow_down=False)
        scores = {act.kind: sc for sc, act in ranked}
        self.assertAlmostEqual(scores['dig_left'], scores['dig_right'], places=3)
        # 换列分支里也只有这两个选项且分数相同 → 不再「有斯巴达不挖去绕路」
        action = brain.decide(state)
        self.assertIn(action.kind, ('dig_left', 'dig_right'))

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


if __name__ == '__main__':
    unittest.main()