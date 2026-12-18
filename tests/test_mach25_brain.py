"""25马赫策略算法单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.mach25_brain import Hazard, Mach25Brain, Mach25State, TrackItem


class TestMach25Brain(unittest.TestCase):

    def test_lane_bounds(self) -> None:
        self.assertEqual(Mach25Brain.lane_bounds(5), (-2, 2))
        self.assertEqual(Mach25Brain.lane_bounds(4), (-2, 1))
        self.assertEqual(Mach25Brain.lane_bounds(1), (0, 0))

    def test_dodges_hazard_ahead(self) -> None:
        state = Mach25State(lane=0.0, hazards=[Hazard(lane=0.0, y=0.8)], lane_count=5)
        action = Mach25Brain('high_score').decide(state)
        self.assertNotEqual(action.steer, 0)
        self.assertEqual(action.reason, 'dodge')

    def test_keeps_lane_without_hazards(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], lane_count=5)
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'keep')

    def test_first_crash_never_steers(self) -> None:
        state = Mach25State(lane=0.0, hazards=[Hazard(lane=0.0, y=0.9)], lane_count=5)
        action = Mach25Brain('first_crash').decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'first_crash_no_steer')

    def test_pacifist_ignores_items(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], items=[TrackItem(kind='clock', lane=1.0, y=0.6)], lane_count=5)
        action = Mach25Brain('pacifist').decide(state)
        self.assertEqual(action.steer, 0)

    def test_high_score_collects_clock(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], items=[TrackItem(kind='clock', lane=1.0, y=0.6)], lane_count=5)
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.target_lane, 1)

    def test_invincible_ignores_hazards_and_hunts_clock_not_boost(self) -> None:
        # 无敌期间加速/减速无效，只有时钟仍加时：不应为了加速变道
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.8)],
            items=[TrackItem(kind='boost', lane=1.0, y=0.7)],
            invincible=True,
            lane_count=5,
        )
        action = Mach25Brain('invincible_hunt').decide(state)
        self.assertEqual(action.steer, 0)

        state2 = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.8)],
            items=[TrackItem(kind='clock', lane=1.0, y=0.7)],
            invincible=True,
            lane_count=5,
        )
        action2 = Mach25Brain('high_score').decide(state2)
        self.assertEqual(action2.steer, 1)

    def test_plans_around_wide_cone_wall_early(self) -> None:
        # 前方 0.50 处一堵横跨 -2..1 的锥墙，仅 lane 2 留出口：必须提前向右变道
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=x, y=0.50) for x in (-2.0, -1.0, 0.0, 1.0)],
            lane_count=5,
        )
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.target_lane, 2)

    def test_immediate_danger_dodges_to_open_adjacent_lane(self) -> None:
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=-2.0, y=0.85), Hazard(lane=-1.0, y=0.85),
                     Hazard(lane=0.0, y=0.85)],
            lane_count=5,
        )
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.reason, 'dodge')

    def test_tactical_slow_when_dense_and_fast(self) -> None:
        dense = [Hazard(lane=-2.0, y=y) for y in (0.45, 0.52, 0.60, 0.68, 0.75)]
        fast = Mach25State(
            lane=0.0, hazards=dense,
            items=[TrackItem(kind='slow', lane=1.0, y=0.40)],
            lane_count=5, speed=1.2,
        )
        normal = Mach25State(
            lane=0.0, hazards=dense,
            items=[TrackItem(kind='slow', lane=1.0, y=0.40)],
            lane_count=5, speed=1.0,
        )
        self.assertEqual(Mach25Brain('high_score').decide(fast).steer, 1)
        self.assertEqual(Mach25Brain('high_score').decide(normal).steer, 0)

    def test_boundary_not_exceeded(self) -> None:
        state = Mach25State(lane=2.0, hazards=[Hazard(lane=2.0, y=0.8)], lane_count=5)
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, -1)
        state2 = Mach25State(lane=2.0, hazards=[], lane_count=5)
        self.assertEqual(Mach25Brain('high_score').decide(state2).steer, 0)


if __name__ == '__main__':
    unittest.main()