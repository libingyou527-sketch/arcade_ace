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

    def test_invincible_ignores_hazards_and_hunts_boost(self) -> None:
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.8)],
            items=[TrackItem(kind='boost', lane=1.0, y=0.7)],
            invincible=True,
            lane_count=5,
        )
        action = Mach25Brain('invincible_hunt').decide(state)
        self.assertEqual(action.steer, 1)

    def test_boundary_not_exceeded(self) -> None:
        state = Mach25State(lane=2.0, hazards=[Hazard(lane=2.0, y=0.8)], lane_count=5)
        action = Mach25Brain('high_score').decide(state)
        self.assertEqual(action.steer, -1)
        state2 = Mach25State(lane=2.0, hazards=[], lane_count=5)
        self.assertEqual(Mach25Brain('high_score').decide(state2).steer, 0)


if __name__ == '__main__':
    unittest.main()