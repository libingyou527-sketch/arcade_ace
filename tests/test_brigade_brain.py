"""怪奇旅伴策略算法（走位 + 商店 Planner）单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.brigade_brain import (
    BrigadeBattleState,
    BrigadeBrain,
    Pickup,
    ShopItem,
    ShopPlanner,
    ShopState,
    Threat,
)
from arcade_ace.data.shop_priority import score_item_name


class TestBrigadeBattle(unittest.TestCase):

    def test_flees_threat_and_approaches_pickup(self) -> None:
        state = BrigadeBattleState(
            threats=[Threat(dx=-0.25, dy=0.0, weight=2.0)],
            pickups=[Pickup(dx=0.30, dy=0.0, weight=1.0)],
        )
        move = BrigadeBrain().decide(state)
        self.assertEqual(move.dx, 1)
        self.assertEqual(move.dy, 0)

    def test_pickup_attraction(self) -> None:
        state = BrigadeBattleState(pickups=[Pickup(dx=0.30, dy=0.0, weight=1.0)])
        move = BrigadeBrain().decide(state)
        self.assertEqual(move.dx, 1)

    def test_idle_when_nothing(self) -> None:
        move = BrigadeBrain().decide(BrigadeBattleState())
        self.assertEqual((move.dx, move.dy), (0, 0))
        self.assertEqual(move.reason, 'idle')

    def test_stable_direction_between_frames(self) -> None:
        brain = BrigadeBrain()
        state = BrigadeBattleState(threats=[Threat(dx=-0.2, dy=0.05)], pickups=[Pickup(dx=0.25, dy=0.0)])
        first = brain.decide(state)
        second = brain.decide(state)
        self.assertEqual((first.dx, first.dy), (second.dx, second.dy))

    def test_velocity_prediction_and_risky_pickup_gating(self) -> None:
        # 右侧敌人快速向左逼近：预判后应向左撤离
        brain = BrigadeBrain()
        state = BrigadeBattleState(threats=[Threat(dx=0.26, dy=0.0, weight=2.0, vdx=-1.2, vdy=0.0)])
        move = brain.decide(state)
        self.assertEqual(move.dx, -1)
        # 掉落物正落在高危敌人脚下：不要贪，至少不能朝敌人方向冲
        brain2 = BrigadeBrain()
        state2 = BrigadeBattleState(
            threats=[Threat(dx=0.22, dy=0.0, weight=2.0)],
            pickups=[Pickup(dx=0.22, dy=0.0, weight=1.0)],
        )
        move2 = brain2.decide(state2)
        self.assertLessEqual(move2.dx, 0)


class TestShopPlanner(unittest.TestCase):

    def test_buys_affordable_high_priority_item(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(coins=10, items=[ShopItem('小白菜', 4, index=0)], refresh_cost=2, refresh_count=0)
        plan = planner.plan(state)
        self.assertEqual(plan.buy_indices, [0])
        self.assertFalse(plan.refresh)
        self.assertTrue(plan.leave)

    def test_skips_unaffordable_and_leaves(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(coins=2, items=[ShopItem('小白菜', 4, index=0)], refresh_cost=2, refresh_count=0)
        plan = planner.plan(state)
        self.assertEqual(plan.buy_indices, [])
        self.assertFalse(plan.refresh)
        self.assertTrue(plan.leave)

    def test_refresh_only_when_nothing_bought(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(coins=20, items=[ShopItem('普通石头', 1, index=0)], refresh_cost=2, refresh_count=0)
        plan = planner.plan(state)
        self.assertTrue(plan.refresh)
        self.assertFalse(plan.leave)

    def test_max_refresh_cap(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(coins=20, items=[], refresh_cost=2, refresh_count=2)
        plan = planner.plan(state)
        self.assertFalse(plan.refresh)
        self.assertTrue(plan.leave)

    def test_refresh_cost_ratio_guard(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(coins=3, items=[], refresh_cost=3, refresh_count=0)
        plan = planner.plan(state)
        self.assertFalse(plan.refresh)
        self.assertTrue(plan.leave)

    def test_auto_shop_off_just_leaves(self) -> None:
        planner = ShopPlanner('balanced', False, 2)
        state = ShopState(coins=100, items=[ShopItem('小白菜', 1, index=0)])
        plan = planner.plan(state)
        self.assertEqual(plan.buy_indices, [])
        self.assertTrue(plan.leave)

    def test_priority_order(self) -> None:
        planner = ShopPlanner('cabbage', True, 2)
        state = ShopState(coins=10, items=[ShopItem('小白菜', 5, index=0), ShopItem('橙悦', 3, index=1)])
        plan = planner.plan(state)
        self.assertEqual(plan.buy_indices, [0, 1])

    def test_keyword_scoring(self) -> None:
        weight, key = score_item_name('balanced', '虹彩光碟')
        self.assertEqual(weight, 9.0)
        self.assertEqual(key, '虹彩光碟')
        self.assertEqual(score_item_name('balanced', '完全不认识的物品')[0], 0.0)

    def test_feather_engine_allows_refresh_after_buying(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        state = ShopState(
            coins=20,
            items=[ShopItem('虹彩光碟', 4, index=0)],
            refresh_cost=2, refresh_count=0, wave=1,
            owned_names=['羽毛笔'],
        )
        plan = planner.plan(state)
        self.assertEqual(plan.buy_indices, [0])
        self.assertTrue(plan.refresh)
        no_feather = ShopState(
            coins=20, items=[ShopItem('虹彩光碟', 4, index=0)],
            refresh_cost=2, refresh_count=0, wave=1,
        )
        self.assertFalse(planner.plan(no_feather).refresh)

    def test_wave_timing_prefers_late_game_item(self) -> None:
        planner = ShopPlanner('balanced', True, 2)
        items = [ShopItem('虹彩光碟', 10, index=0), ShopItem('希望', 10, index=1)]
        early = planner.plan(ShopState(coins=10, items=items, wave=1))
        late = planner.plan(ShopState(coins=10, items=items, wave=6))
        self.assertEqual(early.buy_indices, [0])
        self.assertEqual(late.buy_indices, [1])


if __name__ == '__main__':
    unittest.main()