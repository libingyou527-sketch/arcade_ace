"""25马赫策略算法单元测试（纯标准库 unittest）。

0.3.8 M3/M6：按新策略重写——保命（贴脸闪避 / 同行锥行可达性 DP）> 换道窗口检查（目标邻道无锥才换）> 道具价值；
无敌只吃时钟；减速牌 slow_sign 只记录不参与决策（旧「战术吃减速」测试删除）。
"""

from __future__ import annotations

import unittest

from arcade_ace.games.mach25_brain import (Hazard, Mach25Brain, Mach25State, TrackItem, _Event,
                                            anchor_lost_expired, anchor_recovery_required,
                                            brake_reverse_extend_allowed, brake_side_cone_threat,
                                            m91_reverse_extend_allowed, m92_impact_confirm_reason,
                                            estimate_cone_ttc_from_track, fit_cone_shape, fit_lane_velocity, fit_lane_velocity_adaptive,
                                            fit_rung_approach, fuse_cone_observation, fuse_rung_ttc, hazard_effective_y,
                                            hazard_lane_rung_distance, hazard_ttc, lane_rung_clearance,
                                            lateral_control_steer, ocr_defer_for_steer, predicted_sweep_blocked,
                                            rung_adjacent_safe_lanes, rung_approach_unreliable, rung_ttc_conflict,
                                            rung_best_item_target, rung_distance,
                                            rung_lane_threatened, rung_ordinal, simulate_plan_trajectory, steer_arrived,
                                            steer_arrived_predictive, steer_edge_blocked, steer_motion_against,
                                            steer_progress_ready,
                                            steer_release_reason, steer_should_extend, steer_step_target,
                                            steer_wall_overshoot, tap_hold_bounds)


class TestMach25Brain(unittest.TestCase):

    def test_safety_dodge_tie_prefers_center_over_edge(self) -> None:
        # 0.3.9 M29：21:43 局车在 -0.89 道、左右邻道窗口威胁并列 0（0 道近锥 y=0.56 未进换道窗口），
        # 旧排序取较小车道号 → 往左 -2 道（边锥隐藏）撞死；现在并列/接近时优先靠中间的 0 道（向右）
        hz = [Hazard(lane=2.1, y=0.65), Hazard(lane=-1.0, y=0.60),
              Hazard(lane=0.0, y=0.56), Hazard(lane=0.9, y=0.46)]
        self.assertEqual(Mach25Brain.safety_dodge_steer(-0.89, hz, -2, 2), 1)   # +1 = 向右回 0 道

    def test_safety_dodge_near_tie_prefers_center(self) -> None:
        hz = [Hazard(lane=0.39, y=0.74), Hazard(lane=0.81, y=0.78), Hazard(lane=1.71, y=0.73)]
        # 本道 0.81 道已有 y=0.78 贴脸锥；左邻 0 道威胁 0.74、右邻 2 道威胁 0.73：差 0.01 小于边沿罚分 0.04
        # → 优先 0 道（向左），而不是被旧「威胁小 0.01」带去 2 道边线
        self.assertEqual(Mach25Brain.safety_dodge_steer(0.81, hz, -2, 2), -1)

    def test_safety_dodge_far_threat_only_ignored(self) -> None:
        hz = [Hazard(lane=-1.0, y=0.50)]
        self.assertEqual(Mach25Brain.safety_dodge_steer(-0.89, hz, -2, 2), 0)

    def test_lane_bounds(self) -> None:
        self.assertEqual(Mach25Brain.lane_bounds(5), (-2, 2))
        self.assertEqual(Mach25Brain.lane_bounds(4), (-2, 1))
        self.assertEqual(Mach25Brain.lane_bounds(1), (0, 0))

    def test_dodges_hazard_ahead(self) -> None:
        state = Mach25State(lane=0.0, hazards=[Hazard(lane=0.0, y=0.8)], lane_count=5)
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertNotEqual(action.steer, 0)
        self.assertEqual(action.reason, 'dodge')

    def test_dodge_picks_side_without_window_cone(self) -> None:
        # 本车道贴脸锥；左侧邻道窗口内也有锥（y=0.85），右侧干净 → 只能往右
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.80), Hazard(lane=-1.0, y=0.85)],
            lane_count=5,
        )
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.reason, 'dodge')
        self.assertEqual(action.target_lane, 1)

    def test_dodge_both_sides_blocked_picks_smaller_threat(self) -> None:
        # 两侧都有锥时选「威胁最小」的一侧：左 0.62 < 右 0.88 → 往左（旧版会无脑先试左边/右边）
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.80), Hazard(lane=-1.0, y=0.62), Hazard(lane=1.0, y=0.88)],
            lane_count=5,
        )
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, -1)
        self.assertEqual(action.reason, 'dodge')

    def test_keeps_lane_without_hazards(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], lane_count=5)
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'keep')

    def test_first_crash_never_steers(self) -> None:
        state = Mach25State(lane=0.0, hazards=[Hazard(lane=0.0, y=0.9)], lane_count=5)
        action = Mach25Brain('first_crash').decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'first_crash_no_steer')

    def test_pacifist_ignores_items(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], items=[TrackItem(kind='clock', lane=1.0, y=0.6)], lane_count=5)
        action = Mach25Brain('pacifist', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 0)

    def test_high_score_collects_clock(self) -> None:
        state = Mach25State(lane=0.0, hazards=[], items=[TrackItem(kind='clock', lane=1.0, y=0.6)], lane_count=5)
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.target_lane, 1)

    def test_slow_sign_ignored(self) -> None:
        # M2：减速牌只记录，不进决策（不为了躲它变道、也不为了吃它变道）
        state = Mach25State(lane=0.0, hazards=[], items=[TrackItem(kind='slow_sign', lane=1.0, y=0.6)], lane_count=5)
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'keep')

    def test_invincible_only_hunts_clock(self) -> None:
        # 无敌期间加速/减速无效，只有时钟仍加时：不应为了加速变道
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.8)],
            items=[TrackItem(kind='boost', lane=1.0, y=0.7)],
            invincible=True,
            lane_count=5,
        )
        action = Mach25Brain('invincible_hunt', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 0)

        state2 = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.8)],
            items=[TrackItem(kind='clock', lane=1.0, y=0.7)],
            invincible=True,
            lane_count=5,
        )
        action2 = Mach25Brain('high_score', m3_enabled=True).decide(state2)
        self.assertEqual(action2.steer, 1)

    def test_plans_around_wide_cone_wall_early(self) -> None:
        # 前方 0.50 处一堵横跨 -2..1 的锥墙，仅 lane 2 留出口：必须提前向右变道
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=x, y=0.50) for x in (-2.0, -1.0, 0.0, 1.0)],
            lane_count=5,
        )
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.target_lane, 2)

    def test_switch_window_blocks_bad_neighbor_step(self) -> None:
        # 0.3.9 M21：y 越大越靠近车（CAR_Y=0.86）：lane1 y=0.62 的锥先经过，y=0.45 的 -2..0 锥墙在后。
        # 旧版事件按 y 升序 → 把远墙当最近事件，断言往左打进 -1（墙里）；修正后绝不能向左，最多直行/向右。
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=-2.0, y=0.45), Hazard(lane=-1.0, y=0.45),
                     Hazard(lane=0.0, y=0.45), Hazard(lane=1.0, y=0.62)],
            lane_count=5,
        )
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertNotEqual(action.steer, -1)
        self.assertIn(action.steer, (0, 1))

    def test_nearest_event_blocks_far_item_detour(self) -> None:
        # 0.3.9 M21 回归（20:30 局 20.45s ring 状态）：远处时钟在 +1.66，近处 y=0.765 有锥；
        # 旧版 path[0] 取到最远事件 → target=+2 一路往右；修正后最近事件优先，最多走到相邻 0 道，不再一口跨 2 道。
        state = Mach25State(
            lane=-1.15,
            hazards=[Hazard(lane=1.5, y=0.765)],
            items=[TrackItem(kind='clock', lane=1.66, y=0.591)],
            lane_count=5,
        )
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertNotEqual(action.target_lane, 2)
        self.assertEqual(action.steer, 1)
        self.assertEqual(action.target_lane, 0)

    def test_row_reachability_dp(self) -> None:
        # 同行锥合成行 → 5 道可达性 DP：只回答「能不能过」
        b = Mach25Brain('high_score', m3_enabled=True)
        wall = _Event(y=0.60, hazards=[Hazard(lane=x, y=0.60) for x in (-2.0, -1.0, 0.0, 1.0)])
        self.assertTrue(b.can_survive([wall], 0, -2, 2))
        self.assertTrue(b.can_survive([wall], 2, -2, 2))
        self.assertFalse(b.can_survive([wall], -2, -2, 2))
        self.assertTrue(b.can_survive([], 0, -2, 2))
        # 第二行全堵死（5 道全锥）→ 谁都过不去
        full = _Event(y=0.72, hazards=[Hazard(lane=float(x), y=0.72) for x in (-2, -1, 0, 1, 2)])
        self.assertFalse(b.can_survive([wall, full], 0, -2, 2))

    def test_window_threat(self) -> None:
        haz = [Hazard(lane=1.0, y=0.62), Hazard(lane=1.0, y=0.40)]
        self.assertAlmostEqual(Mach25Brain.window_threat(1.0, haz), 0.62)
        self.assertEqual(Mach25Brain.window_threat(-1.0, haz), 0.0)
        self.assertEqual(Mach25Brain.window_threat(1.0, [Hazard(lane=1.0, y=0.40)]), 0.0)

    def test_boundary_not_exceeded(self) -> None:
        state = Mach25State(lane=2.0, hazards=[Hazard(lane=2.0, y=0.8)], lane_count=5)
        action = Mach25Brain('high_score', m3_enabled=True).decide(state)
        self.assertEqual(action.steer, -1)
        state2 = Mach25State(lane=2.0, hazards=[], lane_count=5)
        self.assertEqual(Mach25Brain('high_score', m3_enabled=True).decide(state2).steer, 0)

    # ---------------------------------------------------------- 0.3.9 M3：默认关闭（配置可开；离线评估已废弃，去留由实机验证决定）
    def test_m3_disabled_by_default_keeps_lane(self) -> None:
        # 默认 Mach25Brain 不启用 M3：本车道贴脸锥 + 邻道有时钟，也只保速不换道
        state = Mach25State(
            lane=0.0,
            hazards=[Hazard(lane=0.0, y=0.9)],
            items=[TrackItem(kind='clock', lane=1.0, y=0.6)],
            lane_count=5,
        )
        brain = Mach25Brain('high_score')
        self.assertFalse(brain.m3_enabled)
        action = brain.decide(state)
        self.assertEqual(action.steer, 0)
        self.assertEqual(action.reason, 'm3_disabled_keep')


class TestMach25SteerArrived(unittest.TestCase):
    """0.3.9 M7 单向到位判定：沿转向方向 ≥ 目标 − tol 即到位（过冲也松手）。"""

    def test_right_not_yet(self) -> None:
        self.assertFalse(steer_arrived(0.60, 1.0, +1, 0.35))   # 目标−tol=0.65，还差 0.05
        self.assertFalse(steer_arrived(0.0, 1.0, +1, 0.35))    # 起点未动

    def test_right_reached_and_overshoot(self) -> None:
        self.assertTrue(steer_arrived(0.65, 1.0, +1, 0.35))    # 恰好到目标−tol
        self.assertTrue(steer_arrived(0.96, 1.0, +1, 0.35))    # M10 实测 200ms 常见落点
        self.assertTrue(steer_arrived(1.45, 1.0, +1, 0.35))    # 过冲 >tol：旧的 |差|≤0.35 会误判未到位

    def test_left_reached_and_overshoot(self) -> None:
        self.assertFalse(steer_arrived(-0.50, -1.0, -1, 0.35))  # 目标+tol=-0.65，还差 0.15
        self.assertTrue(steer_arrived(-0.65, -1.0, -1, 0.35))   # 恰好到目标+tol
        self.assertTrue(steer_arrived(-1.50, -1.0, -1, 0.35))   # 过冲也到位
        self.assertFalse(steer_arrived(0.10, -1.0, -1, 0.35))   # 反向未动

    def test_zero_direction_falls_back_to_abs(self) -> None:
        self.assertTrue(steer_arrived(0.80, 1.0, 0, 0.35))
        self.assertFalse(steer_arrived(0.50, 1.0, 0, 0.35))


class TestSteerReleaseReason(unittest.TestCase):
    """0.3.9 M19 定稿口径：闭环到位优先，hold_s=0.20 最小按住、max_s=0.30 上限兜底。"""

    def test_not_yet_keeps_holding(self) -> None:
        self.assertIsNone(steer_release_reason(0.10, 0.20, 0.30, False))
        self.assertIsNone(steer_release_reason(0.19, 0.20, 0.30, True))   # 没到最小按住，到位也不松

    def test_after_hold_s_keeps_holding_until_arrived(self) -> None:
        # 19:26 局 250km/h 实测：按满 0.20s 只横移 0.3–0.6 道，未到位必须继续按（旧版按满即松 → 停在道间）
        self.assertIsNone(steer_release_reason(0.20, 0.20, 0.30, False))
        self.assertIsNone(steer_release_reason(0.25, 0.20, 0.30, False))

    def test_release_marked_arrived_when_reached(self) -> None:
        self.assertEqual(steer_release_reason(0.20, 0.20, 0.30, True), '到位')
        self.assertEqual(steer_release_reason(0.29, 0.20, 0.30, True), '到位')

    def test_max_only_as_fallback(self) -> None:
        self.assertEqual(steer_release_reason(0.30, 0.20, 0.30, False), '超时')   # 防过冲兜底上限
        self.assertEqual(steer_release_reason(0.35, 0.20, 0.30, False), '超时')


class TestSteerEdgeBlocked(unittest.TestCase):
    """0.3.9 M18 贴边保护重写：只有车已进入最外侧车道外半区才禁止继续往外打（margin=0.45）。"""

    def test_right_from_center_allowed(self) -> None:
        self.assertFalse(steer_edge_blocked(0.0, +1, -2, 2, 0.45))

    def test_right_in_outer_half_blocked(self) -> None:
        self.assertFalse(steer_edge_blocked(1.54, +1, -2, 2, 0.45))   # 1.54 < 2−0.45=1.55 还没进外半区
        self.assertTrue(steer_edge_blocked(1.55, +1, -2, 2, 0.45))    # 恰好进入外半区
        self.assertTrue(steer_edge_blocked(2.0, +1, -2, 2, 0.45))     # 已顶到外沿还往外打

    def test_left_in_outer_half_blocked(self) -> None:
        # 19:26 局 48.914s：实测 -1.20 旧公式判贴边锁死唯一逃生左打；新版 −1.20 还没到左外半区，必须放行
        self.assertFalse(steer_edge_blocked(-1.2, -1, -2, 2, 0.45))
        self.assertFalse(steer_edge_blocked(-1.54, -1, -2, 2, 0.45))
        self.assertTrue(steer_edge_blocked(-1.55, -1, -2, 2, 0.45))
        self.assertTrue(steer_edge_blocked(-2.0, -1, -2, 2, 0.45))

    def test_inward_steer_never_blocked(self) -> None:
        self.assertFalse(steer_edge_blocked(2.0, -1, -2, 2, 0.45))   # 顶右墙 → 往左（内）永远放行
        self.assertFalse(steer_edge_blocked(-2.0, +1, -2, 2, 0.45))

    def test_zero_steer_not_blocked(self) -> None:
        self.assertFalse(steer_edge_blocked(2.0, 0, -2, 2, 0.45))


class TestOcrDeferForSteer(unittest.TestCase):
    """0.3.9 M14：打方向窗口（按住中 / 刚松手 defer_s 内）推迟 HUD/结算 OCR。"""

    def test_deferred_while_steering(self) -> None:
        self.assertTrue(ocr_defer_for_steer(True, 5.0, 0.12))    # 按住中：哪怕距上次松手很久也推迟
        self.assertTrue(ocr_defer_for_steer(True, 0.0, 0.12))

    def test_deferred_right_after_release(self) -> None:
        self.assertTrue(ocr_defer_for_steer(False, 0.0, 0.12))
        self.assertTrue(ocr_defer_for_steer(False, 0.11, 0.12))

    def test_allowed_after_window(self) -> None:
        self.assertFalse(ocr_defer_for_steer(False, 0.12, 0.12))
        self.assertFalse(ocr_defer_for_steer(False, 0.50, 0.12))
        self.assertFalse(ocr_defer_for_steer(False, 1e9, 0.12))   # 从没按过（since_release 初始 -1e9 的语义）


class TestMach25M31CorridorSafety(unittest.TestCase):
    """0.3.9 M31：22:48 局复盘 —— 选道必须看「横移走廊」，不能只看目标整数车道中心。"""

    def test_repro_2262_swerves_right_not_left_through_cone(self) -> None:
        # ring：车 -0.62、近锥 (-1.06, y=.74)。旧版 base=-1 → 判 -2 道窗口清空，往左打正好穿锥撞死
        hz = [Hazard(lane=-1.06, y=0.74), Hazard(lane=1.91, y=0.55), Hazard(lane=-0.33, y=0.49)]
        self.assertEqual(Mach25Brain.safety_dodge_steer(-0.62, hz, -2, 2), 1)

    def test_same_lane_cone_slightly_left_goes_right(self) -> None:
        # 车 -1.0、锥 -1.06（略偏左同车道）：向右离开，而不是继续往左压
        hz = [Hazard(lane=-1.06, y=0.76)]
        self.assertEqual(Mach25Brain.safety_dodge_steer(-1.0, hz, -2, 2), 1)

    def test_dodge_picks_side_with_lower_corridor_threat(self) -> None:
        # 左右两侧都会进锥道，但右侧 y=.60 比左邻道 y=.79 远得多 → 选右
        hz = [Hazard(lane=0.0, y=0.80), Hazard(lane=-1.0, y=0.79), Hazard(lane=1.0, y=0.60)]
        self.assertEqual(Mach25Brain.safety_dodge_steer(0.0, hz, -2, 2), 1)

    def test_corridor_threat_detects_midpath_cone(self) -> None:
        # 车 -0.62 → 候选 0：途中 -0.3 的锥（y=.62）必须算进走廊威胁；候选 -2 会穿过 -1.06
        hz = [Hazard(lane=-0.30, y=0.62), Hazard(lane=-1.06, y=0.74)]
        self.assertAlmostEqual(Mach25Brain.corridor_threat(-0.62, 0, hz), 0.62)
        self.assertAlmostEqual(Mach25Brain.corridor_threat(-0.62, -2, hz), 0.74)

    def test_switch_path_safe_blocks_cone_lane_and_corridor(self) -> None:
        # 22:48 局：车 +0.30，脑为道具想切 -1 道，但 -1 道 y=.54 已有锥 → 主动换道被拦
        hz = [Hazard(lane=-1.0, y=0.54)]
        self.assertFalse(Mach25Brain.switch_path_safe(0.30, -1.0, hz))
        self.assertTrue(Mach25Brain.switch_path_safe(0.30, 1.0, hz))
        # 当前车道已有 y≥0.45 的锥 → 不允许主动换道（只能由保命闪避处理）
        self.assertFalse(Mach25Brain.switch_path_safe(0.30, 1.0, [Hazard(lane=0.30, y=0.50)]))
        # 走廊中间穿锥
        self.assertFalse(Mach25Brain.switch_path_safe(-0.62, -2.0, [Hazard(lane=-1.06, y=0.50)]))


class TestMach25S35PredictiveRelease(unittest.TestCase):

    def test_high_velocity_releases_early(self) -> None:
        # 右转目标 1.0，当前 0.55 但横向速度 +3 道/s → 预测停点 0.55+3*0.16=1.03 已到位 → 提前松手
        self.assertTrue(steer_arrived_predictive(0.55, 3.0, 1.0, 1, 0.25, 0.16))
        self.assertFalse(steer_arrived(0.55, 1.0, 1, 0.25))

    def test_opposite_velocity_does_not_release_early(self) -> None:
        # 右转但车还在往左滑（v=-3）：预测停点更靠左，不能提前松；等真实 lane 到位或反向惯性被刹住
        self.assertFalse(steer_arrived_predictive(0.70, -3.0, 1.0, 1, 0.25, 0.16))
        # 左转同理：正速度（往右滑）不帮倒忙
        self.assertFalse(steer_arrived_predictive(-0.70, 3.0, -1.0, -1, 0.25, 0.16))
        self.assertTrue(steer_arrived_predictive(-1.0, 0.0, -1.0, -1, 0.25, 0.16))


class TestMach25M34StepTarget(unittest.TestCase):

    def test_over_edge_recover_does_not_skip_nearest_lane(self) -> None:
        # true lane 2.4 越界向内 steer=-1，动作 target=2：不能按 round(2.4)-1=1 跨过 2 道
        self.assertEqual(steer_step_target(2.4, -1, 2.0, -2.0, 2.0), 2.0)
        self.assertEqual(steer_step_target(-2.4, 1, -2.0, -2.0, 2.0), -2.0)
        # 普通相邻换道：lane 0.49 target=1 → 1；远目标 safety target=2 仍只做相邻 1 道
        self.assertEqual(steer_step_target(0.49, 1, 1.0, -2.0, 2.0), 1.0)
        self.assertEqual(steer_step_target(0.0, 1, 2.0, -2.0, 2.0), 1.0)



class TestMach25M38Beta(unittest.TestCase):

    def test_tap_hold_bounds_longer_at_higher_speed_and_distance(self) -> None:
        # 0.3.11 M39：实跑数据 350~470KM/H 按 0.14s 几乎不动 → 高速必须按得更久，不再除以速度比
        mn1, mx1 = tap_hold_bounds(1.0, 1.0)
        mn2, mx2 = tap_hold_bounds(1.0, 1.45)
        mn3, mx3 = tap_hold_bounds(2.0, 1.0)
        self.assertGreaterEqual(mn1, 0.10)
        self.assertLessEqual(mx1, 0.70)
        self.assertGreater(mn2, mn1)
        self.assertGreater(mx2, mx1)
        self.assertGreater(mn3, mn1)
        self.assertLessEqual(mx3, 0.70)
        self.assertTrue(mn1 < mx1 and mn3 < mx3)
        self.assertGreaterEqual(tap_hold_bounds(1.0, 1.45)[0], 0.25)

    def test_plan_lane_twin_cones_center_free(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=-0.01, hazards=[Hazard(-2.52, 0.49), Hazard(1.11, 0.48)],
                         items=[TrackItem('boost', -0.25, 0.50)], lane_count=5)
        act = b.plan_lane(st)
        # 0.3.21 M61：当前整数道安全时显式 keep，不再返回 None 回落 decide（会为道具左右摆）
        self.assertIsNotNone(act)
        self.assertEqual((act.steer, act.reason), (0, 'lane_plan_keep'))

    def test_plan_lane_moves_early_one_lane_away(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, hazards=[Hazard(0.0, 0.40)], lane_count=5)
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertEqual(act.reason, 'lane_plan')
        self.assertEqual(act.steer, -1)
        self.assertEqual(act.target_lane, -1)

    def test_plan_lane_between_lanes_moves_away_from_cone_lane(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.59, hazards=[Hazard(0.99, 0.46)], lane_count=5)
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertEqual(act.steer, -1)
        self.assertEqual(act.target_lane, 0)

    def test_plan_lane_skips_invincible_and_no_hazard(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        self.assertIsNone(b.plan_lane(Mach25State(lane=0.0, hazards=[Hazard(0.0, 0.50)], invincible=True)))
        act = b.plan_lane(Mach25State(lane=0.0, hazards=[]))
        self.assertEqual((act.steer, act.reason), (0, 'lane_plan_keep'))
        self.assertEqual(act.target_lane, 0.0)

    def test_wall_overshoot_guard_blocks_outer_overshoot_only(self) -> None:
        # 12-22 15:00 局复现：lane 1.44、横向速度 5.2、右打、τ=0.28 → 预测停点 2.90 > 2.18 → 立即松手
        self.assertTrue(steer_wall_overshoot(1.44, 5.2, 1, -2, 2, 0.28, 0.18))
        # 刚起步 lane 0.52 速度 0 → 预测停点 0.52，安全，不拦
        self.assertFalse(steer_wall_overshoot(0.52, 0.0, 1, -2, 2, 0.28, 0.18))
        # 车道 2.0 静止（最外车道中心）不算越过外沿
        self.assertFalse(steer_wall_overshoot(2.00, 0.0, 1, -2, 2, 0.28, 0.18))
        # 已滑到 2.12 仍在右打 → 位置已越过 hi+margin/2（2.09）→ 立即松
        self.assertTrue(steer_wall_overshoot(2.12, 0.0, 1, -2, 2, 0.28, 0.18))
        # 向外左打对称生效：lane -1.44、v=-5.2 → 停点 -2.90 < -2.18
        self.assertTrue(steer_wall_overshoot(-1.44, -5.2, -1, -2, 2, 0.28, 0.18))
        # 从外沿向内回盘永远放行（lane 2.27 左打）
        self.assertFalse(steer_wall_overshoot(2.27, 0.0, -1, -2, 2, 0.28, 0.18))
        # 无方向不触发
        self.assertFalse(steer_wall_overshoot(2.3, 3.0, 0, -2, 2, 0.28, 0.18))


class TestMach25M41RealRoadBounds(unittest.TestCase):

    def test_gap_center_between_two_offcenter_cones_not_wall(self) -> None:
        # 12-22 15:31 局复现：车 -0.12，锥 -0.53(y=.493) 与 +1.67(y=.446)；
        # 旧整数道规划只剩墙外 -2 → 被左墙卡在 -1.41 与锥擦撞。新规划应向右去空隙中点 ≈ +0.57。
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=-0.12, hazards=[Hazard(-0.53, 0.493), Hazard(1.67, 0.446)], lane_count=5)
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertEqual(act.reason, 'lane_plan')
        self.assertEqual(act.steer, 1)
        assert act.target_lane is not None
        self.assertGreater(act.target_lane, 0.2)
        self.assertLess(act.target_lane, 0.95)


class TestMach25M42M44CenterBoundsAndStall(unittest.TestCase):

    def test_plan_lane_never_targets_beyond_right_wall_after_m45(self) -> None:
        # 0.3.15 M45：12-22 16:44 局 lane 1.46 处右打负位移、1.54 被墙弹回；
        # 旧 M42 允许目标到 2.30 → 车持续右打压墙到 anchor 丢失。新上限 1.28，不能再去右墙外。
        from arcade_ace.games.mach25_brain import ROAD_CENTER_MAX, ROAD_CENTER_MIN
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=1.28, hazards=[Hazard(0.54, 0.82), Hazard(0.30, 0.46)], lane_count=5)
        act = b.plan_lane(st, y_rate=0.35)
        if act is not None and act.target_lane is not None:
            self.assertLessEqual(act.target_lane, ROAD_CENTER_MAX)
            self.assertGreaterEqual(act.target_lane, ROAD_CENTER_MIN)
        # 5 车道修正：右侧外道 +2 是真实可走车道（锥 0.54 离 +2 有 1.46 道，安全），
        # 旧 M45 把 1.46 当墙导致外侧车道不可达；这里只要求不越界、不主动撞锥。
        # 原本要向右躲的 1.22 锥场景：内侧 0 道安全，目标不得越过中心安全上限
        st2 = Mach25State(lane=1.20, hazards=[Hazard(1.22, 0.688)], lane_count=5)
        act2 = b.plan_lane(st2, y_rate=0.35)
        if act2 is not None and act2.target_lane is not None:
            self.assertLessEqual(act2.target_lane, ROAD_CENTER_MAX)
            self.assertGreaterEqual(act2.target_lane, ROAD_CENTER_MIN)

    def test_steer_step_target_allows_float_target_within_center_bounds(self) -> None:
        from arcade_ace.games.mach25_brain import ROAD_CENTER_MAX, ROAD_CENTER_MIN
        # 0.3.20 M56：按 5 车道截面重标（墙约 ±2.6，中心安全带 ±2.05），仍禁止越界目标
        self.assertAlmostEqual(ROAD_CENTER_MIN, -2.05)
        self.assertAlmostEqual(ROAD_CENTER_MAX, 2.05)
        self.assertAlmostEqual(steer_step_target(1.10, 1, 1.90, ROAD_CENTER_MIN, ROAD_CENTER_MAX), 1.90)
        self.assertAlmostEqual(steer_step_target(2.0, 1, 5.0, ROAD_CENTER_MIN, ROAD_CENTER_MAX), 2.05)
        self.assertAlmostEqual(steer_step_target(0.50, 1, 0.83, ROAD_CENTER_MIN, ROAD_CENTER_MAX), 0.83)

    def test_stall_extends_hold_when_no_progress(self) -> None:
        # 0.3.14 M43：按满 0.30s 仍几乎没沿右方向位移 → 延长按住；有位移/到上限则不延
        from arcade_ace.games.mach25_brain import steer_should_extend
        self.assertTrue(steer_should_extend(True, False, 0.30, 0.30, 1.00, 1.28, 1, 0.97, False))
        self.assertFalse(steer_should_extend(True, False, 0.30, 0.30, 1.15, 1.28, 1, 1.00, False))
        self.assertFalse(steer_should_extend(True, False, 0.62, 0.30, 1.00, 1.28, 1, 0.97, False))


class TestMach25M46M49(unittest.TestCase):
    """0.3.17：反向滑行不延长 + 预测停点带符号 + M49 shadow 轨迹建议。"""

    def test_moving_against_detects_negative_progress_and_velocity(self) -> None:
        # 17:07 局 40.569s：左打 start1.23→1.42（moved=-0.19）且横向速度仍 +6.6
        self.assertTrue(steer_motion_against(1.42, 6.6, 1.23, -1))
        self.assertTrue(steer_motion_against(1.23, 6.6, 1.23, -1))
        # 真·按键没生效：位移≈0 且速度≈0
        self.assertFalse(steer_motion_against(1.23, 0.0, 1.23, -1))
        # 顺着转向方向正常移动不误判
        self.assertFalse(steer_motion_against(1.00, -2.0, 1.23, -1))

    def test_reverse_slide_never_extends_hold(self) -> None:
        # 旧 M43 对负位移 -0.19 < 0.05 仍延长 0.32s；M46 禁止
        self.assertFalse(steer_should_extend(True, False, 0.30, 0.30, 1.42, 1.00, -1, 1.23, False,
                                             lane_vel=6.6))
        # 位移 0 但反向速度大也不延长
        self.assertFalse(steer_should_extend(True, False, 0.30, 0.30, 1.23, 1.00, -1, 1.23, False,
                                             lane_vel=4.0))
        # 真无响应（位移0且速度0）仍保留原 M43 延长行为
        self.assertTrue(steer_should_extend(True, False, 0.30, 0.30, 1.00, 1.28, 1, 0.97, False,
                                            lane_vel=0.0))

    def test_predictive_stop_uses_signed_velocity(self) -> None:
        # 左打但车还在向右滑 +6.6：预测停点 3.27 远未到位，不能提前松
        self.assertFalse(steer_arrived_predictive(1.42, 6.6, 1.0, -1, 0.22, 0.28))
        # 已越过目标（右转 lane1.30 > target1.0 且往回滑）：按单向过冲口径算到位，不继续按右
        self.assertTrue(steer_arrived_predictive(1.30, -3.0, 1.0, 1, 0.22, 0.28))
        # 接近目标且反向滑：不能提前松（旧 max(0,vel) 会只看当前 lane）
        self.assertFalse(steer_arrived_predictive(1.25, 4.0, 1.0, -1, 0.22, 0.28))

    def test_m49_shadow_keep_and_collision_prediction(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 当前道前方近锥 + 向左滑：keep 轨迹会撞，至少不应推荐 keep
        st = Mach25State(lane=0.44, lane_vel=-1.29, lane_count=5,
                         hazards=[Hazard(-0.01, 0.58), Hazard(0.97, 0.52), Hazard(0.73, 0.44)])
        act = b.trajectory_recommend(st, y_rate=1.17)
        self.assertIsNotNone(act)
        self.assertTrue(act.reason.startswith('m49_'))
        self.assertFalse(act.reason == 'm49_shadow_keep')
        # 前方无锥：keep 安全
        st_ok = Mach25State(lane=0.0, lane_vel=0.0, lane_count=5, hazards=[Hazard(2.0, 0.40)])
        act_ok = b.trajectory_recommend(st_ok, y_rate=0.35)
        self.assertIsNotNone(act_ok)
        self.assertEqual(act_ok.reason, 'm49_shadow_keep')

    def test_m49_shadow_respects_m45_bounds(self) -> None:
        from arcade_ace.games.mach25_brain import ROAD_CENTER_MAX, ROAD_CENTER_MIN
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=1.20, lane_vel=1.0, lane_count=5, hazards=[Hazard(1.20, 0.70)])
        act = b.trajectory_recommend(st, y_rate=1.0)
        self.assertIsNotNone(act)
        self.assertIsNotNone(act.target_lane)
        self.assertGreaterEqual(act.target_lane, ROAD_CENTER_MIN)
        self.assertLessEqual(act.target_lane, ROAD_CENTER_MAX)

    def test_anchor_lost_release_after_threshold(self) -> None:
        # 0.3.17 M48：连续丢锚 0.12s 才松手；单帧抖动不松手，恢复锚点立刻解除
        self.assertFalse(anchor_lost_expired(True, 10.0, 10.5, 0.12))
        self.assertFalse(anchor_lost_expired(False, None, 10.5, 0.12))
        self.assertFalse(anchor_lost_expired(False, 10.0, 10.10, 0.12))
        self.assertTrue(anchor_lost_expired(False, 10.0, 10.13, 0.12))


class TestMach25M50ConeDistance(unittest.TestCase):
    """0.3.18 M50：锥像素高度 + 可见道路长度（car_y-y）融合距离/TTC。"""

    def test_size_and_growth_fuse_ttc(self) -> None:
        # 0.3.19 M54：双参数默认 Y0=0.3605（旧 YH=0.295 已废弃）；显式 k=0.36 → y_size=0.3605+0.12/0.36=0.6938
        y_est, ttc, y_size = fuse_cone_observation(0.62, 0.12, 0.56, 0.10, 0.05, 0.35, 0.36)
        self.assertAlmostEqual(y_size, 0.6938, delta=0.01)
        self.assertGreater(y_est, 0.62)
        self.assertGreater(ttc, 0.25)
        self.assertLess(ttc, 0.62)

    def test_without_size_falls_back_to_road_length_rate(self) -> None:
        y_est, ttc, y_size = fuse_cone_observation(0.62, 0.01, None, None, 0.0, 0.35, 0.36)
        self.assertEqual(y_size, 0.0)
        self.assertEqual(y_est, 0.62)
        self.assertAlmostEqual(ttc, (0.84 - 0.62) / 0.35, places=3)

    def test_hazard_ttc_prefers_fused_value(self) -> None:
        h = Hazard(lane=0.0, y=0.55, h=0.1, y_est=0.60, ttc=0.20)
        self.assertEqual(hazard_effective_y(h), 0.60)
        self.assertAlmostEqual(hazard_ttc(h, 0.35), 0.20)

    def test_trajectory_collides_uses_ttc(self) -> None:
        xs = [0.0] * 13            # 0.6s 保持中央车道
        slow = [Hazard(lane=0.0, y=0.55)]        # 旧口径 t_hit=0.83s > 0.6 → 不撞
        self.assertFalse(Mach25Brain.trajectory_collides(xs, slow, y_rate=0.35))
        near = [Hazard(lane=0.0, y=0.55, ttc=0.20)]  # 尺寸融合后 0.20s 内撞
        self.assertTrue(Mach25Brain.trajectory_collides(xs, near, y_rate=0.35))


class TestMach25M51M54ControlAndConeModel(unittest.TestCase):
    """0.3.19 M51–M54：横向速度拟合、闭环控制/刹车、时序选道、双参数锥模型与 1/h TTC。"""

    def test_m51_lane_velocity_ls_smooths_single_frame_noise(self) -> None:
        # 匀速位移 x=2t，中间一帧噪声 +0.18：最小二乘仍应接近 2 道/秒
        pts = [(0.00, 0.00), (0.05, 0.10), (0.10, 0.38), (0.15, 0.30), (0.20, 0.40)]
        v = fit_lane_velocity(pts, 0.0, blend=1.0)
        self.assertGreater(v, 1.4)
        self.assertLess(v, 2.6)
        self.assertAlmostEqual(fit_lane_velocity([(0.0, 0.0), (0.05, 0.1)], 0.0), 1.0)

    def test_m52_lateral_controller_brakes_active_overshoot(self) -> None:
        # 目标 1.0，但车 0.65 且横速 +6.9：预测停点远超目标 → 反打左刹车（-1），不能继续右按
        self.assertEqual(lateral_control_steer(0.65, 6.9, 1.0, -1.4, 1.28), -1)
        # 目标在右侧且速度小 → 右按；已在目标死区内且速度小 → 松手
        self.assertEqual(lateral_control_steer(0.10, 0.0, 1.0, -1.4, 1.28), 1)
        self.assertEqual(lateral_control_steer(0.95, 0.0, 1.0, -1.4, 1.28), 0)
        # 贴右墙向内/向外保护：在右上限仍往右 → 0
        self.assertEqual(lateral_control_steer(1.27, 0.0, 1.40, -1.4, 1.28), 0)

    def test_m52_predictive_release_includes_response_latency(self) -> None:
        # lane .05, v=1.2, 目标1.0, tol.22, τ.34：旧纯τ停点 .458 < .78 不松；
        # 加上 0.08s 按键响应 + 24 道/s² 加速度后预测停点越过目标 → 应提前松手
        self.assertFalse(steer_arrived_predictive(0.05, 1.2, 1.0, 1, 0.22, 0.34))
        self.assertTrue(steer_arrived_predictive(0.05, 1.2, 1.0, 1, 0.22, 0.34,
                                                 latency=0.08, accel=24.0))

    def test_m53_repro_783_does_not_pick_left_cone_lane(self) -> None:
        # 21:09 ring t=7.83：车 .63、v=-6.12，左锥 -1.05、中锥 0.0、右锥 .92/+2.10；旧静态并集选 -1.0。
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.63, lane_vel=-6.12, lane_count=5,
                         hazards=[Hazard(2.10, 0.705), Hazard(-1.05, 0.632),
                                  Hazard(0.0, 0.584), Hazard(0.92, 0.467)])
        act = b.plan_lane(st, y_rate=0.85)
        if act is not None and act.target_lane is not None:
            self.assertGreater(abs(act.target_lane - (-1.0)), 0.15)

    def test_m53_temporal_never_prefers_double_counted_stay(self) -> None:
        # 两个远锥与当前道无关：当前道安全 → 返回 None（不再把多个远锥累加制造假威胁）
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, lane_count=5,
                         hazards=[Hazard(-2.4, 0.45), Hazard(2.2, 0.42)])
        act = b.plan_lane(st, y_rate=0.35)
        self.assertEqual((act.steer, act.reason), (0, 'lane_plan_keep'))

    def test_m54_dual_parameter_cone_model_and_track_ttc(self) -> None:
        # 合成透视逼近样本：Z=1.00/.85/.70/.55，C=.2307，dt=.05 → 碰撞零点 TTC≈.333s
        k, y0 = 0.3288, 0.3605
        c = 0.2307
        hist = []
        for i, z in enumerate((1.00, 0.85, 0.70, 0.55)):
            y = y0 + c / z
            hist.append((10.0 + i * 0.05, y, k * (y - y0)))
        ttc = estimate_cone_ttc_from_track(hist, k, y0)
        self.assertAlmostEqual(ttc, 0.183, delta=0.04)
        # 双参数直线拟合恢复 K/Y0
        samples = [(y0 + c / z, k * c / z) for z in (1.0, 0.85, 0.75, 0.68, 0.62, 0.56, 0.50, 0.46, 0.43, 0.40, 0.47, 0.52, 0.58, 0.64, 0.71, 0.80)]
        kf, y0f = fit_cone_shape(samples, 0.0, 0.0)
        self.assertAlmostEqual(kf, k, delta=0.01)
        self.assertAlmostEqual(y0f, y0, delta=0.01)


class TestMach25M55M59FiveLaneAndProgressGate(unittest.TestCase):
    """0.3.20 M55–M59：5 车道几何、全碰撞退化、无进展禁松手、自适应速度。"""

    def test_m56_outer_lanes_are_reachable_candidates(self) -> None:
        from arcade_ace.games.mach25_brain import ROAD_CENTER_MAX, ROAD_CENTER_MIN
        b = Mach25Brain('high_score', m3_enabled=True)
        # 中间三条虚拟道全被近锥覆盖，±2 外侧真车道仍安全（旧 M45 边界会直接 keep）
        st = Mach25State(lane=0.0, lane_count=5,
                         hazards=[Hazard(-0.95, 0.65), Hazard(0.0, 0.65), Hazard(0.95, 0.65)])
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertIn(act.steer, (-1, 1))
        self.assertIsNotNone(act.target_lane)
        self.assertAlmostEqual(abs(float(act.target_lane)), 2.0, delta=0.06)
        self.assertGreaterEqual(float(act.target_lane), ROAD_CENTER_MIN)
        self.assertLessEqual(float(act.target_lane), ROAD_CENTER_MAX)

    def test_m56_plus_minus_2_1_is_real_cone_and_beyond_2_8_is_filtered(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 只有 ±3.0 墙外鬼影 → 完全忽略
        st_far = Mach25State(lane=0.0, lane_count=5, hazards=[Hazard(-3.0, 0.7), Hazard(3.0, 0.7)])
        act_far = b.plan_lane(st_far, y_rate=0.35)
        self.assertIsNotNone(act_far)
        self.assertEqual((act_far.steer, act_far.reason), (0, 'lane_plan_keep'))
        # +2.1 是真外侧锥：车在 +1.5 应向左避，不可当鬼影过滤后继续右靠
        st_real = Mach25State(lane=1.5, lane_count=5, hazards=[Hazard(2.1, 0.72)])
        act = b.plan_lane(st_real, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertEqual(act.steer, -1)

    def test_m59_all_collision_falls_back_to_action_not_keep(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 复现 21:52 局 7.9s：四个锥分别占 -1.07 / 0 / 0.94 / 2.11 道，车 0.65 道
        st = Mach25State(lane=0.65, lane_vel=0.2, lane_count=5,
                         hazards=[Hazard(2.11, 0.73, h=0.10, ttc=0.13),
                                  Hazard(-1.07, 0.65, h=0.08, ttc=0.24),
                                  Hazard(-0.01, 0.60, h=0.08, ttc=0.31),
                                  Hazard(0.94, 0.47, h=0.05, ttc=0.47)])
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertNotEqual(act.reason, 'lane_plan_keep')
        self.assertIn(act.steer, (-1, 1))
        self.assertIsNotNone(act.target_lane)
        self.assertLessEqual(abs(float(act.target_lane)), 2.05 + 1e-6)

    def test_m58_progress_gate_blocks_early_release_until_real_movement(self) -> None:
        # 7.42 局左打目标 0.41：车 0.71→0.72 反向 +0.01，不得判到位
        self.assertFalse(steer_progress_ready(0.72, 0.71, 0.41, -1, 0.22))
        self.assertFalse(steer_progress_ready(0.69, 0.71, 0.41, -1, 0.22))
        self.assertTrue(steer_progress_ready(0.66, 0.71, 0.41, -1, 0.22))
        # 已在目标单侧容差内（过冲/微调）直接放行
        self.assertTrue(steer_progress_ready(0.45, 0.71, 0.41, -1, 0.22))
        # 方向为 0 / 正向正常
        self.assertTrue(steer_progress_ready(0.5, 0.5, 0.5, 0, 0.22))
        self.assertTrue(steer_progress_ready(0.80, 0.71, 1.0, 1, 0.22))

    def test_m57_adaptive_velocity_catches_latest_reversal_jump(self) -> None:
        # 旧 LS 被 0.36s 静止段拖成负/低速；最新两帧 0.25→0.30s 跳 +0.4 道（8 道/s）应被注入
        pts = [(0.00, 0.00), (0.05, 0.00), (0.10, 0.00), (0.15, 0.00),
               (0.20, 0.05), (0.25, 0.50), (0.30, 0.90)]
        v_used, v_fast, v_slow = fit_lane_velocity_adaptive(pts, 0.0, 0.55)
        self.assertGreater(v_fast, 7.5)
        self.assertGreater(v_used, 3.0)
        self.assertLess(abs(v_slow), abs(v_used))
        # 空样本保持上一帧速度
        self.assertEqual(fit_lane_velocity_adaptive([], 1.2), (1.2, 1.2, 1.2))


class TestMach25M66ToM70RungRuler(unittest.TestCase):
    """0.3.22 M66–M70：横格序数尺/横格TTC融合/远近选道/近锥延长保护。"""

    def test_m66_rung_ordinal_and_distance_count_grid_cells(self) -> None:
        peaks = [0.50, 0.52, 0.55, 0.60, 0.70]
        self.assertAlmostEqual(rung_ordinal(peaks, 0.60), 3.0, places=6)
        self.assertAlmostEqual(rung_ordinal(peaks, 0.80), 5.0, places=6)
        self.assertAlmostEqual(rung_distance(peaks, 0.60, 0.80), 2.0, places=6)
        # 越靠近车（y 越大）横格距离越小且严格单调
        d = [rung_distance(peaks, y, 0.80) for y in (0.55, 0.60, 0.70, 0.78)]
        self.assertEqual(d, sorted(d, reverse=True))
        self.assertEqual(rung_distance([], 0.60, 0.80), 0.0)

    def test_m67_fit_rung_approach_rejects_nonmonotonic_and_estimates_ttc(self) -> None:
        hist = [(0.00, 5.0), (0.10, 4.3), (0.20, 3.5), (0.30, 2.7), (0.40, 1.9)]
        ttc, rate = fit_rung_approach(hist)
        self.assertGreater(ttc, 0.15)
        self.assertLess(ttc, 0.45)
        self.assertGreater(rate, 5.0)
        # 回升/不单调 → 不输出 TTC
        self.assertEqual(fit_rung_approach([(0, 3.0), (0.1, 3.4), (0.2, 2.9), (0.3, 2.5)]), (0.0, 0.0))
        # 样本不足/时间跨度不足 → 不输出
        self.assertEqual(fit_rung_approach([(0, 3.0), (0.1, 2.0), (0.2, 1.0)]), (0.0, 0.0))

    def test_m67_fuse_rung_ttc_policy(self) -> None:
        # 接近时按 0.65/0.35 融合
        v = fuse_rung_ttc(0.50, 0.45, rung_dist=3.0)
        self.assertAlmostEqual(v, 0.65 * 0.45 + 0.35 * 0.50, places=6)
        # 不一致：更早且近（≤4.5格）→ 允许拉早保命
        self.assertAlmostEqual(fuse_rung_ttc(0.80, 0.30, rung_dist=2.0), 0.30, places=6)
        # 不一致：横格想往后拖 → 保留旧模型，不硬切
        self.assertAlmostEqual(fuse_rung_ttc(0.30, 0.80, rung_dist=2.0), 0.30, places=6)
        # 不一致：远距离（>4.5格）→ 只记录不覆盖
        self.assertAlmostEqual(fuse_rung_ttc(0.80, 0.30, rung_dist=6.0), 0.80, places=6)
        # 置信度不足/无旧值
        self.assertAlmostEqual(fuse_rung_ttc(0.80, 0.30, 2.0, True, 0.2), 0.80, places=6)
        self.assertAlmostEqual(fuse_rung_ttc(0.0, 0.35, 2.0), 0.35, places=6)

    def test_m68_rung_ttc_on_far_cone_triggers_lane_plan_dodge(self) -> None:
        # y 只有 0.60（旧纵速口径看似还早），但横格 TTC=0.25 → 必须立即选邻道
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, lane_vel=0.0, lane_count=5,
                         hazards=[Hazard(0.0, 0.60, h=0.05, ttc=0.25, rung_dist=1.8, rung_ttc=0.25)])
        self.assertAlmostEqual(hazard_ttc(st.hazards[0], 0.35), 0.25, places=6)
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertNotEqual(act.steer, 0)
        self.assertTrue(act.reason.startswith('lane_plan'))

    def test_m70_near_cone_dodge_progress_extends_until_real_clearance(self) -> None:
        # 已按满 max_s，但只挪了 0.15 道：默认 0.05→不延长；M70 近锥要求 0.30→延长
        base = dict(anchor_ok=True, arrived=False, held=0.30, max_s=0.24, lane=0.15, target=1.0,
                    steer_dir=1, start_lane=0.0, extended=False)
        self.assertFalse(steer_should_extend(**base, progress=0.05))
        self.assertTrue(steer_should_extend(**base, progress=0.30))
        # 反向滑行仍按 M46 绝不延长
        self.assertFalse(steer_should_extend(anchor_ok=True, arrived=False, held=0.30, max_s=0.24,
                                             lane=-0.05, target=1.0, steer_dir=1, start_lane=0.0,
                                             extended=False, progress=0.30))
        # 已挪够 0.30 道则不延长
        self.assertFalse(steer_should_extend(anchor_ok=True, arrived=False, held=0.30, max_s=0.24,
                                             lane=0.31, target=1.0, steer_dir=1, start_lane=0.0,
                                             extended=False, progress=0.30))


class TestMach25M71M75(unittest.TestCase):
    """0.3.23 M71–M75：目标承诺安全窗、扫掠可达性、制动延长、横格离群稳健、失锚恢复。"""

    def test_m71_old_target_only_kept_when_clear_for_horizon(self) -> None:
        near = Hazard(-1.0, 0.72, ttc=0.80)
        far = Hazard(-1.0, 0.55, ttc=1.40)
        self.assertFalse(Mach25Brain.target_lane_clear_horizon(-1.0, [near], 0.35, horizon=1.0))
        self.assertTrue(Mach25Brain.target_lane_clear_horizon(-1.0, [far], 0.35, horizon=1.0))
        self.assertTrue(Mach25Brain.target_lane_clear_horizon(0.0, [near], 0.35, horizon=1.0))

    def test_m71_plan_does_not_keep_prev_target_with_cone_within_horizon(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=-1.0, lane_vel=0.0, lane_count=5, target_lane=-1.0,
                         hazards=[Hazard(-1.0, 0.72, ttc=0.80)])
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        self.assertNotEqual(act.steer, 0)
        self.assertNotEqual(act.target_lane, -1.0)

    def test_m72_sweep_rejects_lane_that_is_hit_within_ttc_jitter_window(self) -> None:
        # 车高速右移，锥在 t_hit=0.25s 单点看似擦边，但 +0.08s 扫掠窗内轨迹进入锥走廊
        b = Mach25Brain('high_score', m3_enabled=True)
        lane0, vel0 = 0.0, 6.0
        xs = simulate_plan_trajectory(lane0, vel0, 2.0, 1.4, 0.05)
        def x_at(t: float) -> float:
            f = max(0.0, min(1.4, t)) / 0.05
            i = max(0, min(len(xs) - 2, int(f)))
            return xs[i] * (1 - (f - i)) + xs[i + 1] * (f - i)
        x_hit = x_at(0.25)
        # 让 t_hit 单点余量略大于 0（不被撞），但 t+0.08 时轨迹横移进入锥走廊（锥在右前方）
        hazard_lane = x_hit + 0.95 + 0.05
        self.assertGreaterEqual(abs(x_at(0.25) - hazard_lane) - 0.95, 0.0)
        self.assertLess(abs(x_at(0.33) - hazard_lane) - 0.95, 0.0)
        hz = Hazard(hazard_lane, 0.70, ttc=0.25)
        st = Mach25State(lane=lane0, lane_vel=vel0, lane_count=5, target_lane=2.0, hazards=[hz])
        act = b.plan_lane(st, y_rate=0.35)
        self.assertIsNotNone(act)
        # 安全候选存在（左/中），扫掠判撞的右目标不应是唯一选择
        self.assertNotEqual(act.target_lane, 2.0)

    def test_m73_brake_reverse_slide_extends_until_speed_killed(self) -> None:
        # brake 且反向速度 8.5 道/s：延长
        self.assertTrue(brake_reverse_extend_allowed(
            -0.05, -8.5, 0.47, 1, 0.30, 0.24, is_brake=True, near_guard=False))
        # 到达延长上限（0.24+0.26=0.50s）不再延长
        self.assertFalse(brake_reverse_extend_allowed(
            -0.05, -8.5, 0.47, 1, 0.51, 0.24, is_brake=True, near_guard=False))
        # 非 brake/近锥保护普通转向仍按 M46 不延长
        self.assertFalse(brake_reverse_extend_allowed(
            -0.05, -8.5, 0.47, 1, 0.30, 0.24, is_brake=False, near_guard=False))

    def test_m74_fit_rung_approach_tolerates_single_spike_outlier(self) -> None:
        hist = [(0.00, 10.66), (0.10, 13.57), (0.20, 6.95), (0.30, 5.26), (0.40, 5.51)]
        ttc, rate = fit_rung_approach(hist)
        self.assertGreater(ttc, 0.10)
        self.assertLess(ttc, 0.60)
        self.assertGreater(rate, 5.0)

    def test_m75_short_anchor_loss_requires_two_frames_long_requires_three(self) -> None:
        self.assertEqual(anchor_recovery_required(None, 100.0, 0.12, 3, 2), 0)
        self.assertEqual(anchor_recovery_required(99.95, 100.0, 0.12, 3, 2), 2)
        self.assertEqual(anchor_recovery_required(99.84, 100.0, 0.12, 3, 2), 3)


class TestMach25M76M80(unittest.TestCase):
    """0.3.24 M76–M80：横格优先避让 + 目标锁 + 失锚保命。"""

    def test_m76_continuous_lane_catches_cone_rounded_lane_would_miss(self) -> None:
        # 15:25 局实录：车 lane=-1.21，锥 lane=-2.01 (差 0.80 < 0.95)，横格距离 4
        hz = [Hazard(lane=-2.01, y=0.70, rung_dist=4.0)]
        self.assertTrue(rung_lane_threatened(-1.21, hz))
        self.assertFalse(rung_lane_threatened(0.2, hz))

    def test_m76_invalid_rung_falls_back_to_y_and_ttc(self) -> None:
        h_near = Hazard(lane=0.0, y=0.70, rung_dist=0.0)
        h_far = Hazard(lane=0.0, y=0.35, rung_dist=0.0)
        self.assertTrue(rung_lane_threatened(0.0, [h_near], rung_ok=False))
        self.assertFalse(rung_lane_threatened(0.0, [h_far], rung_ok=False))
        # TTC 兜底：y 未到 0.68 但 ttc≤0.45 也视为近锥
        h_ttc = Hazard(lane=0.0, y=0.55, ttc=0.30, rung_dist=0.0)
        self.assertLessEqual(lane_rung_clearance(0.0, [h_ttc], rung_ok=False), 5.0)
        # 横格低置信同样回退
        self.assertTrue(hazard_lane_rung_distance(Hazard(0.0, 0.5, rung_dist=1.0),
                                                   rung_ok=True, rung_conf=0.20) == 4.0
                        or hazard_lane_rung_distance(Hazard(0.0, 0.5, rung_dist=1.0),
                                                     rung_ok=True, rung_conf=0.20) is None)

    def test_m76_ignores_passed_cone_when_falling_back(self) -> None:
        # y > car_y+0.08 已越过车头，横格无效兜底也不该把身后锥当威胁
        passed = Hazard(lane=0.0, y=0.98, rung_dist=0.0)
        self.assertFalse(rung_lane_threatened(0.0, [passed], rung_ok=False))

    def test_m77_dodge_prefers_center_over_edge_and_never_enters_cone_lane(self) -> None:
        # 车 -1.21，左邻 -2 道 4 横格有锥、右邻 0 道安全 → 必须向右
        hz = [Hazard(-2.0, 0.72, rung_dist=4.0)]
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=-1.21, hazards=hz, lane_count=5, rung_ok=True, rung_conf=0.9)
        act = b.rung_priority_action(st, now=10.0)
        self.assertEqual((act.steer, act.reason, act.target_lane), (1, 'rung_dodge', 0.0))
        # 两侧都安全时选最近、不贴边（车 -1.21 当前道被 -1.5 的锥威胁：-2 道 vs 0 道，
        # 距离+贴边罚分后偏好 0 道中心）
        act2 = Mach25Brain('high_score', m3_enabled=True).rung_priority_action(
            Mach25State(lane=-1.21, hazards=[Hazard(-1.5, 0.72, rung_dist=4.0)],
                        lane_count=5), now=10.0)
        self.assertEqual((act2.reason, act2.target_lane), ('rung_dodge', 0.0))

    def test_m77_both_adjacent_blocked_brakes_in_current_lane_no_hard_steer(self) -> None:
        hz = [Hazard(0.0, 0.74, rung_dist=4.0),       # 当前道近锥
              Hazard(-2.0, 0.72, rung_dist=4.0),      # 左邻锥
              Hazard(2.0, 0.72, rung_dist=4.0)]       # 右邻锥（车 -? 用 -1 道时右邻 0 被当前锥覆盖）
        # 车 0 道：左邻 -1、右邻 +1 均放锥
        hz2 = [Hazard(0.0, 0.74, rung_dist=4.0),
               Hazard(-1.0, 0.72, rung_dist=4.0),
               Hazard(1.0, 0.72, rung_dist=4.0)]
        act = Mach25Brain('high_score', m3_enabled=True).rung_priority_action(
            Mach25State(lane=0.0, hazards=hz2, lane_count=5), now=10.0)
        self.assertNotEqual(act.reason, 'rung_dodge')
        self.assertTrue(act.reason.startswith('rung_no_safe'))

    def test_m77_items_only_eaten_when_lane_and_target_safe(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 当前道安全，邻道道具车道 8 横格处有锥（>7? 8>7 安全）→ 可吃；改为 6 横格 → 不吃
        safe_hz = [Hazard(1.0, 0.70, rung_dist=8.0)]
        item = TrackItem(kind='clock', lane=1.0, y=0.55, rung_dist=6.0)
        act = b.rung_priority_action(Mach25State(lane=0.0, hazards=safe_hz, items=[item],
                                                 lane_count=5), now=20.0)
        self.assertEqual((act.reason, act.target_lane), ('rung_item', 1.0))
        blocked_hz = [Hazard(1.0, 0.72, rung_dist=6.0)]
        b2 = Mach25Brain('high_score', m3_enabled=True)
        act2 = b2.rung_priority_action(Mach25State(lane=0.0, hazards=blocked_hz, items=[item],
                                                   lane_count=5), now=20.0)
        self.assertNotEqual(act2.reason, 'rung_item')
        # 当前道本身 6 横格有锥（未到 5 触发线）→ 优先提前避让，不吃道具
        cur_hz = [Hazard(0.0, 0.72, rung_dist=6.0)]
        b3 = Mach25Brain('high_score', m3_enabled=True)
        act3 = b3.rung_priority_action(Mach25State(lane=0.0, hazards=cur_hz, items=[item],
                                                   lane_count=5), now=20.0)
        self.assertEqual(act3.reason, 'rung_preempt')
        self.assertNotEqual(act3.target_lane, 1.0)

    def test_m78_target_lock_prevents_low_advantage_flip_but_allows_danger_flip(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 第 1 帧：0 道当前锥 4 格；左 -1 道 4 格有锥（封死）；右 +1 道 10 格安全 → 选 +1
        st1 = Mach25State(lane=0.0, hazards=[Hazard(0.0, 0.74, rung_dist=4.0),
                                             Hazard(-1.0, 0.72, rung_dist=4.0),
                                             Hazard(1.0, 0.6, rung_dist=10.0)], lane_count=5)
        act1 = b.rung_priority_action(st1, now=1.0)
        self.assertEqual(act1.target_lane, 1.0)
        self.assertEqual(act1.reason, 'rung_dodge')
        # 第 2 帧：左 -1 道也变安全（10 格），与右 +1 道余量相同；评分会偏好 -1，
        # 但旧目标 +1 仍安全（10>3.5）且新余量优势 0<2.5 → 锁存不翻，继续 +1
        st2 = Mach25State(lane=0.0, hazards=[Hazard(0.0, 0.74, rung_dist=4.0),
                                             Hazard(-1.0, 0.6, rung_dist=10.0),
                                             Hazard(1.0, 0.6, rung_dist=10.0)], lane_count=5)
        act2 = b.rung_priority_action(st2, now=1.1)
        self.assertEqual(act2.target_lane, 1.0)
        self.assertTrue(act2.reason.endswith('_lock'))
        # 第 3 帧：旧目标 +1 道进入 3.5 横格危险区 → 允许翻到 -1 道
        st3 = Mach25State(lane=0.0, hazards=[Hazard(0.0, 0.74, rung_dist=4.0),
                                             Hazard(-1.0, 0.6, rung_dist=10.0),
                                             Hazard(1.0, 0.75, rung_dist=3.0)], lane_count=5)
        act3 = b.rung_priority_action(st3, now=1.2)
        self.assertEqual(act3.target_lane, -1.0)
        self.assertFalse(act3.reason.endswith('_lock'))


class TestMach25M81ToM85(unittest.TestCase):
    """0.3.25 M81–M85：远锥 clamp 不回落兜底、地平线噪声门槛、最不坏邻道、惯性评分、失锚收紧。"""

    def test_m81_far_rung_clamped_and_never_falls_back_to_y_ttc(self) -> None:
        # 15:52 局：y=0.534/ttc=0.30 的 13.42 格远锥，旧版清 0 后被兜底误判 4 格近锥
        h_far = Hazard(0.0, 0.534, h=0.03, ttc=0.30, y_est=0.534,
                       rung_dist=12.0, rung_valid=True, rung_far=True)
        self.assertEqual(hazard_lane_rung_distance(h_far, rung_ok=True, rung_conf=0.8), 12.0)
        self.assertFalse(rung_lane_threatened(0.0, [h_far], rung_ok=True, rung_conf=0.8))
        # 已由横格尺评估但 dist=0（车已越过）→ None，不回落 y/TTC 兜底
        h_passed = Hazard(0.0, 0.534, ttc=0.30, y_est=0.534, rung_dist=0.0, rung_valid=True)
        self.assertIsNone(hazard_lane_rung_distance(h_passed, rung_ok=True, rung_conf=0.8))

    def test_m81_far_adjacent_lane_is_safe_not_blocked(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.8, hazards=[
            Hazard(0.0, 0.74, h=0.12, rung_dist=4.0, rung_valid=True),
            Hazard(-1.0, 0.72, h=0.10, rung_dist=4.0, rung_valid=True),
            Hazard(1.0, 0.50, h=0.03, ttc=0.30, rung_dist=12.0, rung_valid=True, rung_far=True),
        ])
        act = b.rung_priority_action(st, now=1.0)
        self.assertEqual((act.reason, act.target_lane), ('rung_dodge', 1.0))

    def test_m82_horizon_noise_no_longer_reverses_ttc_to_near(self) -> None:
        # 横格尺无效才走兜底：地平线小噪点（y低、h小）即使 TTC<=0.45 也按未知远
        h_noise = Hazard(1.0, 0.50, h=0.03, ttc=0.30, y_est=0.50)
        self.assertIsNone(hazard_lane_rung_distance(h_noise, rung_ok=False, rung_conf=0.0))
        h_mid_ok = Hazard(1.0, 0.55, h=0.08, ttc=0.30, y_est=0.55)
        self.assertEqual(hazard_lane_rung_distance(h_mid_ok, rung_ok=False, rung_conf=0.0), 4.0)
        h_mid_small = Hazard(1.0, 0.55, h=0.04, ttc=0.30, y_est=0.55)
        self.assertIsNone(hazard_lane_rung_distance(h_mid_small, rung_ok=False, rung_conf=0.0))
        h_near_small = Hazard(1.0, 0.62, h=0.02, ttc=0.30, y_est=0.62)
        self.assertIsNone(hazard_lane_rung_distance(h_near_small, rung_ok=False, rung_conf=0.0))
        h_near_ok = Hazard(1.0, 0.62, h=0.04, ttc=0.30, y_est=0.62)
        self.assertEqual(hazard_lane_rung_distance(h_near_ok, rung_ok=False, rung_conf=0.0), 4.0)
        # 旧调用方 h=0（未提供尺寸）：默认仍按 y≥0.68 判近锥，保持历史兼容
        h_legacy = Hazard(1.0, 0.72, h=0.0, ttc=2.0)
        self.assertEqual(hazard_lane_rung_distance(h_legacy, rung_ok=False, rung_conf=0.0), 4.0)

    def test_m83_least_bad_adjacent_lane_and_tie_keeps_current(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        # 当前 0 道 4 格；左 -1 3 格；右 +1 5.5 格（都不安全）→ 选余量最大的 +1
        st = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=4.0), Hazard(-1.0, 0.72, rung_dist=3.0),
            Hazard(1.0, 0.70, rung_dist=5.5)])
        act = b.rung_priority_action(st, now=1.0)
        self.assertEqual((act.target_lane, act.reason), (1.0, 'rung_no_safe_least_bad'))
        # 左右都不比当前好 → 保持当前道
        b2 = Mach25Brain('high_score', m3_enabled=True)
        st2 = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=4.0), Hazard(-1.0, 0.72, rung_dist=4.0),
            Hazard(1.0, 0.72, rung_dist=4.0)])
        act2 = b2.rung_priority_action(st2, now=1.0)
        self.assertEqual((act2.target_lane, act2.reason), (0.0, 'rung_no_safe_keep'))
        self.assertEqual(act2.steer, 0)

    def test_m84_inertia_predicts_candidate_and_blocks_reverse_flip(self) -> None:
        # 惯性预测：车在 0 道且向右 3 道/秒，左右都安全时优先顺惯性右侧 +1（静止时并列取 -1）
        hz = [Hazard(0.0, 0.74, rung_dist=3.0)]
        st_v = Mach25State(lane=0.0, lane_count=5, lane_vel=3.0, rung_ok=True, rung_conf=0.9, hazards=hz)
        act_v = Mach25Brain('high_score', m3_enabled=True).rung_priority_action(st_v, now=1.0)
        self.assertEqual((act_v.reason, act_v.target_lane), ('rung_dodge', 1.0))
        st0 = Mach25State(lane=0.0, lane_count=5, lane_vel=0.0, rung_ok=True, rung_conf=0.9, hazards=hz)
        act0 = Mach25Brain('high_score', m3_enabled=True).rung_priority_action(st0, now=1.0)
        self.assertEqual((act0.reason, act0.target_lane), ('rung_dodge', -1.0))
        # 反向翻转锁：旧目标 +1 余量 8 格仍安全（>3.5），即使 -1 余量多 4 格也不允许反向翻转
        b = Mach25Brain('high_score', m3_enabled=True)
        st1 = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=3.0), Hazard(-1.0, 0.72, rung_dist=4.0),
            Hazard(1.0, 0.65, rung_dist=8.0)])
        first = b.rung_priority_action(st1, now=1.0)
        self.assertEqual((first.reason, first.target_lane), ('rung_dodge', 1.0))
        st2 = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=3.0), Hazard(-1.0, 0.60, rung_dist=12.0),
            Hazard(1.0, 0.65, rung_dist=8.0)])
        second = b.rung_priority_action(st2, now=1.1)
        self.assertEqual(second.target_lane, 1.0)
        self.assertTrue(second.reason.endswith('_lock'))

    def test_m85_short_blind_dodge_requires_120ms_and_real_rung_only(self) -> None:
        from arcade_ace.games.mach25_brain import (Mach25State, filter_real_rung_hazards,
                                                   short_blind_dodge_action, short_blind_dodge_window_ok)
        # 120~350ms 才允许；M75 重捕获待确认期（streak>0）禁止
        self.assertFalse(short_blind_dodge_window_ok(50.0, 0))
        self.assertTrue(short_blind_dodge_window_ok(150.0, 0))
        self.assertFalse(short_blind_dodge_window_ok(150.0, 1))
        self.assertFalse(short_blind_dodge_window_ok(400.0, 0))
        # 只保留真正由横格尺量过的锥；y/TTC 兜底近锥（rung_valid=False、无 rung_dist）剔除
        h_fb = Hazard(0.0, 0.74, h=0.1, ttc=0.3, y_est=0.74)
        h_real = Hazard(0.0, 0.74, rung_dist=4.0, rung_valid=True)
        self.assertEqual(filter_real_rung_hazards([h_fb]), [])
        self.assertEqual(filter_real_rung_hazards([h_fb, h_real]), [h_real])
        brain = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, lane_count=5, lane_vel=0.0)
        # 只有兜底假近锥 → 不避让
        self.assertIsNone(short_blind_dodge_action(brain, st, [h_fb], True, 0.9, now=1.0))
        # 横格尺无效/低置信 → 不避让
        self.assertIsNone(short_blind_dodge_action(brain, st, [h_real], False, 0.9, now=1.0))
        self.assertIsNone(short_blind_dodge_action(brain, st, [h_real], True, 0.30, now=1.0))
        # 真实横格 4 格近锥 → 按最后有效车道避让（0 道遇锥，两侧安全，静止并列取 -1）
        act = short_blind_dodge_action(brain, st, [h_real], True, 0.9, now=1.0)
        self.assertIsNotNone(act)
        self.assertEqual(act.steer, -1)
        self.assertTrue(act.reason.startswith('rung_dodge'))


class TestMach25M86ToM88(unittest.TestCase):
    """0.3.26 M86–M88：横格越近越远交叉校验、目标道未来占用、兜底门槛细分。"""

    def test_m86_rung_ttc_conflict_far_rung_to_near_four(self) -> None:
        # 本轮撞前实证：左锥 lane=-1.16、y=0.577、h=0.052、ttc=0.40、横格 8.68（valid）
        hz = Hazard(lane=-1.16, y=0.577, h=0.052, ttc=0.40, rung_dist=8.68, rung_valid=True)
        self.assertTrue(rung_ttc_conflict(hz))
        self.assertAlmostEqual(hazard_lane_rung_distance(hz, 0.35, 0.86, True, 0.9), 4.0)

    def test_m81_true_far_cone_not_killed(self) -> None:
        # M81 不回归：真正远锥（y<0.55、小尺寸）横格 far 仍按 12，不被交叉校验误杀
        hz = Hazard(lane=0.0, y=0.534, h=0.03, ttc=0.30, rung_dist=12.0,
                    rung_valid=True, rung_far=True)
        self.assertFalse(rung_ttc_conflict(hz))
        self.assertAlmostEqual(hazard_lane_rung_distance(hz, 0.35, 0.86, True, 0.9), 12.0)

    def test_m86_rung_non_monotonic_flagged(self) -> None:
        self.assertTrue(rung_approach_unreliable(10.02, 11.87, 0.601, 0.620))
        self.assertFalse(rung_approach_unreliable(11.87, 12.0, 0.620, 0.656))
        self.assertFalse(rung_approach_unreliable(8.68, 10.02, 0.580, 0.601))
        self.assertFalse(rung_approach_unreliable(8.68, 6.0, 0.55, 0.60))

    def test_m87_sweep_prediction_blocks_sliding_into_cone(self) -> None:
        hz = Hazard(lane=-1.16, y=0.577, h=0.052, ttc=0.40, rung_dist=8.68, rung_valid=True)
        self.assertTrue(predicted_sweep_blocked(-0.1, -2.62, -1.0, [hz], 0.35, 0.86, True, 0.9))
        self.assertFalse(predicted_sweep_blocked(-0.1, 2.62, 1.0, [hz], 0.35, 0.86, True, 0.9))
        self.assertFalse(predicted_sweep_blocked(-0.1, 0.0, -1.0, [hz], 0.35, 0.86, True, 0.9))
        safe = rung_adjacent_safe_lanes(-0.1, 5, [hz], 0.35, 0.86, True, 0.9,
                                        lane_vel=-2.62)
        self.assertNotIn(-1, safe)

    def test_m88_fallback_gate_accepts_real_near_cone(self) -> None:
        # 横格尺无效时：0.56~0.60 的真实锥样本 h≈0.052 应判近锥 4 格；0.50~0.56 h=0.04 仍挡噪
        real = Hazard(lane=0.0, y=0.577, h=0.052, ttc=0.40)
        self.assertAlmostEqual(hazard_lane_rung_distance(real, 0.35, 0.86, False, 0.0), 4.0)
        noisy = Hazard(lane=0.0, y=0.55, h=0.04, ttc=0.30)
        self.assertIsNone(hazard_lane_rung_distance(noisy, 0.35, 0.86, False, 0.0))


class TestMach25M89ToM92(unittest.TestCase):
    """0.3.27 M89–M92：小尺寸同车道近锥、禁朝锥侧刹车+密集提交、近锥反打延长、撞击诊断收紧。"""

    def test_m89_same_lane_small_near_cone_conflict_and_guards(self) -> None:
        h = Hazard(lane=1.04, y=0.493, h=0.031, ttc=0.59,
                   rung_dist=12.0, rung_valid=True, rung_far=True)
        self.assertTrue(rung_ttc_conflict(h, 0.35, 0.86, car_lane=1.04))
        self.assertAlmostEqual(
            hazard_lane_rung_distance(h, 0.35, 0.86, True, 0.9, car_lane=1.04), 4.0)
        # 非同一车道（横向差 >0.95）不触发 M89，仍按远锥 12
        self.assertFalse(rung_ttc_conflict(h, 0.35, 0.86, car_lane=2.5))
        # M81 历史远锥 ttc≈0.30 位于下限保护内，不误杀
        h_m81 = Hazard(lane=0.0, y=0.534, h=0.03, ttc=0.30,
                       rung_dist=12.0, rung_valid=True, rung_far=True)
        self.assertFalse(rung_ttc_conflict(h_m81, 0.35, 0.86, car_lane=0.0))

    def test_m90_brake_side_cone_threat_side_and_same_lane(self) -> None:
        left_cone = Hazard(lane=0.35, y=0.559, h=0.049, ttc=0.48)
        self.assertTrue(brake_side_cone_threat(0.74, -1, [left_cone], 0.35, 0.86))
        self.assertFalse(brake_side_cone_threat(0.74, 1, [left_cone], 0.35, 0.86))
        # 同车道锥左右刹车都算
        same = Hazard(lane=0.74, y=0.56, h=0.05, ttc=0.5)
        self.assertTrue(brake_side_cone_threat(0.74, -1, [same], 0.35, 0.86))
        self.assertTrue(brake_side_cone_threat(0.74, 1, [same], 0.35, 0.86))
        # 已越过车头的锥不算
        passed = Hazard(lane=0.74, y=0.97, h=0.12, ttc=0.2)
        self.assertFalse(brake_side_cone_threat(0.74, -1, [passed], 0.35, 0.86))

    def test_m90_dense_commit_holds_side_and_releases_on_emergency(self) -> None:
        b = Mach25Brain('high_score', m3_enabled=True)
        st = Mach25State(lane=0.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=4.0),
            Hazard(-1.0, 0.72, rung_dist=5.5),
            Hazard(1.0, 0.70, rung_dist=3.0),
        ])
        # 已向右密集提交 0.35s；目标锁过期后，新候选翻到左 -1 → M90 应守住原侧 +1
        b._rung_target = 1.0
        b._rung_target_until = 100.05
        b._rung_dense_side = 1
        b._rung_dense_until = 100.40
        act = b.rung_priority_action(st, now=100.1)
        self.assertEqual(act.target_lane, 1.0)
        self.assertTrue(act.reason.endswith('_dense_commit'))
        # 新侧被 M87 扫掠判死且该侧有 TTC<0.30 秒锥 → 允许提前翻边
        st_em = Mach25State(lane=0.0, lane_vel=-2.0, lane_count=5, rung_ok=True, rung_conf=0.9, hazards=[
            Hazard(0.0, 0.74, rung_dist=4.0),
            Hazard(-1.0, 0.72, rung_dist=5.5, ttc=0.25),
            Hazard(1.0, 0.70, rung_dist=3.0),
        ])
        self.assertTrue(b._dense_flip_emergency(
            0.0, -2.0, -1.0, st_em.hazards, 0.35, 0.86, True, 0.9))

    def test_m91_reverse_extend_only_for_near_guard_brake_below_progress(self) -> None:
        # 实局：右按 0.39s，车道 .81→.75（位移 -0.06 < 0.30），反向残留速度 -0.42 < 0.8 → 延长
        self.assertTrue(m91_reverse_extend_allowed(
            0.75, -0.42, 0.81, 1, 0.39, 0.27, is_near_guard=True, is_brake=False))
        self.assertTrue(m91_reverse_extend_allowed(
            0.75, -0.42, 0.81, 1, 0.39, 0.27, is_near_guard=False, is_brake=True))
        # 普通转向不延长（M46 不回退）
        self.assertFalse(m91_reverse_extend_allowed(
            0.75, -0.42, 0.81, 1, 0.39, 0.27, is_near_guard=False, is_brake=False))
        # 已达到 0.30 道位移或超过 max_s+0.26 上限 → 不再延长
        self.assertFalse(m91_reverse_extend_allowed(
            1.12, -0.42, 0.81, 1, 0.39, 0.27, is_near_guard=True))
        self.assertFalse(m91_reverse_extend_allowed(
            0.75, -0.42, 0.81, 1, 0.54, 0.27, is_near_guard=True))
        # 已向按方向推进 0.14 道且速度也朝按方向 → 不是反向滑行，不再延长
        self.assertFalse(m91_reverse_extend_allowed(
            0.95, 0.60, 0.81, 1, 0.39, 0.27, is_near_guard=True))

    def test_m92_impact_confirm_requires_followup_evidence_within_window(self) -> None:
        p = {'since': 10.0, 'until': 10.35, 'car_x': 0.50, 'speed': 300,
             'prev_lane': 0.76, 'new_lane': 1.04}
        # 仅单帧跳变、后续车锚正常且 x/速度无异常 → 不确认
        self.assertEqual(m92_impact_confirm_reason(p, True, 0.53, 298, 10.05), '')
        # 车锚丢失 → 确认
        self.assertEqual(m92_impact_confirm_reason(p, False, 0.50, 300, 10.10), '车锚丢失')
        # 车锚 x 冻结 → 确认
        self.assertEqual(m92_impact_confirm_reason(p, True, 0.501, 300, 10.12), '车锚x冻结')
        # 速度骤降 ≥40km/h → 确认
        self.assertIn('速度骤降', m92_impact_confirm_reason(p, True, 0.55, 250, 10.15))
        # 超出 0.35s 窗口 → 不确认
        self.assertEqual(m92_impact_confirm_reason(p, False, 0.50, 200, 10.40), '')


class TestMach25M93ToM97(unittest.TestCase):
    """0.3.28 M93–M97：加速段预测/动态边界/最小清锥/压边优先/近锥紧急/压边诊断。"""

    def test_m93_accel_phase_and_tau(self) -> None:
        from arcade_ace.games.mach25_brain import m93_acceleration_phase, m93_control_coast_tau, m93_accel_hold_cap
        self.assertTrue(m93_acceleration_phase(398, [398]))
        self.assertTrue(m93_acceleration_phase(360, [300, 360]))
        self.assertTrue(m93_acceleration_phase(300, [240, 300]))       # 1s 内抬升 ≥40
        self.assertFalse(m93_acceleration_phase(300, [295, 300]))
        self.assertFalse(m93_acceleration_phase(249, [249]))
        self.assertAlmostEqual(m93_control_coast_tau(True, False), 0.12)
        self.assertAlmostEqual(m93_control_coast_tau(False, True), 0.04)
        self.assertAlmostEqual(m93_control_coast_tau(2, 2), 0.12)
        self.assertAlmostEqual(m93_control_coast_tau(False, False), 0.34)
        h, m = m93_accel_hold_cap(0.40, 0.70, True)
        self.assertAlmostEqual(h, 0.22)
        self.assertAlmostEqual(m, 0.22)
        h2, m2 = m93_accel_hold_cap(0.10, 0.70, False)
        self.assertAlmostEqual(h2, 0.10)
        self.assertAlmostEqual(m2, 0.70)

    def test_m94_dynamic_bounds_and_compact_target(self) -> None:
        from arcade_ace.games.mach25_brain import (m94_dynamic_safe_bounds, m94_compact_dodge_target,
                                                    m94_update_edge_bound)
        self.assertEqual(m94_dynamic_safe_bounds(-2.05, 2.05, None, None), (-2.05, 2.05))
        lo, hi = m94_dynamic_safe_bounds(-2.05, 2.05, None, 1.56)
        self.assertAlmostEqual(hi, 1.41)
        self.assertAlmostEqual(lo, -2.05)
        lo2, hi2 = m94_dynamic_safe_bounds(-2.05, 2.05, -1.40, 1.56)
        self.assertAlmostEqual(lo2, -1.25)
        self.assertAlmostEqual(hi2, 1.41)
        lo3, hi3 = m94_update_edge_bound(1, 1.56, -2.05, 2.05, None, None)
        self.assertAlmostEqual(hi3, 1.56)
        lo4, hi4 = m94_update_edge_bound(-1, -1.40, -2.05, 2.05, None, None)
        self.assertAlmostEqual(lo4, -1.40)
        # 12-22 18:02 局：车 0.91、最右锥 +0.60、原目标 2.0 → 收紧到 1.35，而不是冲到右边缘
        tgt = m94_compact_dodge_target(0.91, 2.0, [Hazard(0.6, 0.48), Hazard(-0.1, 0.51)], -2.05, 2.05)
        self.assertAlmostEqual(tgt, 1.35)
        # 动态边界 1.41 夹紧
        tgt2 = m94_compact_dodge_target(0.91, 2.0, [Hazard(1.2, 0.48)], -2.05, 1.41)
        self.assertAlmostEqual(tgt2, 1.41)
        # 无锥保持原目标（仅夹边界）
        self.assertAlmostEqual(m94_compact_dodge_target(0.91, 1.0, [], -2.05, 2.05), 1.0)

    def test_m96_near_cone_escape_and_min_progress(self) -> None:
        from arcade_ace.games.mach25_brain import m96_near_cone_escape_target
        # 18:02 局 28.375：车 -0.94，锥 -0.70 y=.73 → 左让到 -1.45，至少 0.55 道
        got = m96_near_cone_escape_target(-0.94, [Hazard(-0.7, 0.73)], -2.05, 2.05)
        self.assertIsNotNone(got)
        d, tgt, y = got
        self.assertEqual(d, -1)
        self.assertAlmostEqual(tgt, -1.45)
        self.assertAlmostEqual(y, 0.73)
        # 0.3.29 M99：左边界被压死且车在锥左侧 → 不反穿锥中线，返回 None（交给旧 M76/M83 规划）
        self.assertIsNone(m96_near_cone_escape_target(-0.94, [Hazard(-0.7, 0.73)], -1.0, 2.05))
        # 车几乎压在锥中线（差 <0.15）才按左右边界余量选侧：右侧余地大 → 右
        got2b = m96_near_cone_escape_target(-0.75, [Hazard(-0.7, 0.73)], -1.0, 2.05)
        self.assertIsNotNone(got2b)
        self.assertEqual(got2b[0], 1)
        # 车已在锥右侧（1.58 vs 锥 1.32）→ 只允许往右清锥，绝不被选成左
        got_r = m96_near_cone_escape_target(1.58, [Hazard(1.32, 0.79)], -2.05, 2.20)
        self.assertIsNotNone(got_r)
        self.assertEqual(got_r[0], 1)
        self.assertAlmostEqual(got_r[1], 2.07)
        # 右侧被动态边界压死清不开 → None（不再用 x+clear 兜底硬凑）
        self.assertIsNone(m96_near_cone_escape_target(1.58, [Hazard(1.32, 0.79)], -2.05, 1.41))
        self.assertIsNone(m96_near_cone_escape_target(1.58, [Hazard(1.32, 0.79)], -2.05, 2.05))
        # 锥还远（y<0.65）不触发
        self.assertIsNone(m96_near_cone_escape_target(-0.94, [Hazard(-0.7, 0.50)], -2.05, 2.05))
        # M96 最小真实位移 0.55：只让出 0.11 道不能按到位松手
        self.assertFalse(steer_progress_ready(-1.05, -0.94, -2.0, -1, 0.12, min_progress=0.55))
        self.assertTrue(steer_progress_ready(-1.50, -0.94, -2.0, -1, 0.12, min_progress=0.55))

    def test_m97_impact_kind_distinguishes_edge_freeze(self) -> None:
        from arcade_ace.games.mach25_brain import m97_impact_kind
        self.assertEqual(m97_impact_kind('车锚x冻结', 1.56, -2.05, 1.41), 'anchor_freeze_edge')
        self.assertEqual(m97_impact_kind('车锚x冻结', 1.64, -2.05, 2.05), 'anchor_freeze_edge')
        self.assertEqual(m97_impact_kind('车锚x冻结', -1.30, -1.25, 2.05), 'anchor_freeze_edge')
        self.assertEqual(m97_impact_kind('车锚x冻结', 0.10, -2.05, 2.05), 'impact_cone')
        self.assertEqual(m97_impact_kind('车锚丢失', 1.56, -2.05, 1.41), 'impact_cone')
        self.assertEqual(m97_impact_kind('速度骤降40', 1.56, -2.05, 1.41), 'impact_cone')
        self.assertEqual(m97_impact_kind('', 1.56, -2.05, 1.41), '')

    def test_m99_progress_ready_requires_real_min_move_at_tolerance(self) -> None:
        # 起始不在容差内，仅靠容差提前放行不算数：0.22s/+0.22 道 < min_progress 0.55 必须继续按住
        self.assertFalse(steer_progress_ready(-0.72, -0.94, -1.0, -1, 0.22, min_progress=0.55))
        self.assertTrue(steer_progress_ready(-1.45, -0.94, -1.0, -1, 0.22, min_progress=0.55))
        # 起始已在容差内（近距离微调）仍允许提前放行
        self.assertTrue(steer_progress_ready(-0.95, -0.94, -1.0, -1, 0.22, min_progress=0.55))
        # 默认 min_progress 的旧行为保持
        self.assertTrue(steer_progress_ready(-0.80, -0.94, -1.0, -1, 0.22))

    def test_m100_brake_side_cone_threat_wide_covers_adjacent_lane(self) -> None:
        # 左刹车时相邻右侧锥道：窄口径不算，wide（rung dodge 专用）必须算作朝锥侧反打
        hz = [Hazard(0.9, 0.70, ttc=0.50)]
        self.assertFalse(brake_side_cone_threat(0.0, -1, hz))
        self.assertTrue(brake_side_cone_threat(0.0, -1, hz, wide=True))
        # wide 也不会把已越过车头/太远的锥算进来
        self.assertFalse(brake_side_cone_threat(0.0, -1, [Hazard(0.9, 0.95, ttc=0.50)], wide=True))
        self.assertFalse(brake_side_cone_threat(0.0, -1, [Hazard(1.35, 0.70, ttc=0.50)], wide=True))


class TestMach25M101ToM104(unittest.TestCase):
    """0.3.30 M101–M104：禁刹重定向 / 轨迹禁刹 / 提交迟滞 / 加速段提前触发。"""

    def test_m101_redirect_never_zero_and_respects_edge(self) -> None:
        from arcade_ace.games.mach25_brain import m101_redirect_side
        # 目标在右且有空间 → 立即右转
        self.assertEqual(m101_redirect_side(0.0, 0.75, -2.0, 2.0, -1), 1)
        # 目标在右但右侧已到动态边界 → 换左侧净空
        self.assertEqual(m101_redirect_side(1.40, 1.75, -2.0, 1.41, 1), -1)
        # 目标在左但左侧已压边界 → 右
        self.assertEqual(m101_redirect_side(-1.24, -1.6, -1.25, 2.0, -1), 1)
        # 目标几乎等于当前车道用提交方向兜底
        self.assertEqual(m101_redirect_side(0.0, 0.0, -2.0, 2.0, -1), -1)

    def test_m102_trajectory_cone_threat_narrow_replacement(self) -> None:
        from arcade_ace.games.mach25_brain import brake_trajectory_cone_threat
        # 21:45 实局：车速右移 +2.87、想按左刹车，同车道锥 lane 0 ttc .30 → 刹车会让车留在锥线 → 禁刹
        self.assertTrue(brake_trajectory_cone_threat(
            0.0, 2.87, -1, [Hazard(0.0, 0.68, ttc=0.30)]))
        # 已快擦过车头（ttc .09）或横向 1.1 道的锥不参与禁刹（旧 M100 wide 会误禁）
        self.assertFalse(brake_trajectory_cone_threat(
            0.0, 2.87, -1, [Hazard(-1.1, 0.78, ttc=0.09)]))
        self.assertFalse(brake_trajectory_cone_threat(
            0.0, 0.5, -1, [Hazard(0.9, 0.70, ttc=0.50)]))   # ttc>0.45 / 横距>1.0
        # 朝锥侧打（右打 + 右锥 0.9、ttc .30）→ 预测落点压锥 → 禁刹
        self.assertTrue(brake_trajectory_cone_threat(
            0.0, 2.4, 1, [Hazard(0.9, 0.70, ttc=0.30)]))
        # 横向速度已指向锥反方向 → 预测不会压锥 → 允许刹车
        self.assertFalse(brake_trajectory_cone_threat(
            0.0, -1.5, 1, [Hazard(0.8, 0.70, ttc=0.30)]))

    def test_m103_commit_target_clear_and_m104_early_trigger(self) -> None:
        from arcade_ace.games.mach25_brain import m103_commit_target_clear, m104_early_trigger_hazards
        self.assertTrue(m103_commit_target_clear(1.35, [Hazard(0.2, 0.70, ttc=0.30)]))
        self.assertFalse(m103_commit_target_clear(1.35, [Hazard(1.0, 0.70, ttc=0.30)]))
        self.assertTrue(m103_commit_target_clear(1.35, [Hazard(1.0, 0.30, ttc=0.30)]))  # 远锥不算
        # M104：y .55、车右移 2.0、ttc .20 → 预测 +0.40 与锥 .70 重叠 ≤.45 → 提前纳入
        hz = [Hazard(0.70, 0.55, ttc=0.20)]
        self.assertEqual(len(m104_early_trigger_hazards(0.0, 2.0, hz)), 1)
        # 车左移远离锥 → 不纳入
        self.assertEqual(len(m104_early_trigger_hazards(0.0, -2.0, hz)), 0)
        # 横速正朝锥侧且间距<0.65（即使预测重叠不足）→ 纳入
        hz2 = [Hazard(0.55, 0.53, ttc=0.02)]
        self.assertEqual(len(m104_early_trigger_hazards(0.0, 0.5, hz2)), 1)
        # y<0.52 不提前（250 普通段也不走此过滤）
        self.assertEqual(len(m104_early_trigger_hazards(0.0, 2.0, [Hazard(0.3, 0.50, ttc=0.20)])), 0)

if __name__ == '__main__':
    unittest.main()
