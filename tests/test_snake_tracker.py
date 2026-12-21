"""蛇对蛇视觉观测门控单元测试（纯标准库 unittest）。

0.3.5 重写：门控只做连续性校验（视觉是唯一权威），不再按时间推进行走位置。
"""

from __future__ import annotations

import unittest

from arcade_ace.games.snake_tracker import (PHASE_SEND_MAX, SnakeTracker, cell_period_sample,
                                            select_cell_dt)


def _body(head: tuple[int, int], n: int, d: int = 0) -> list[tuple[int, int]]:
    dr, dc = ((-1, 0), (0, 1), (1, 0), (0, -1))[d]
    return [(head[0] + dr * i, head[1] + dc * i) for i in range(n)]


class TestSnakeTracker(unittest.TestCase):

    def test_first_observation_accepted(self) -> None:
        t = SnakeTracker()
        t.set_bounds(25, 29)
        self.assertTrue(t.update((10, 5), 0, _body((10, 5), 5), now=100.0, cell_dt=0.10))
        self.assertTrue(t.ready)
        self.assertTrue(t.synced)
        self.assertTrue(t.trustworthy)
        self.assertEqual(t.head, (10, 5))
        self.assertEqual(t.dir, 0)
        self.assertEqual(t.steps, 0)

    def test_same_cell_stays_synced_and_phase_grows(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 5), now=100.0, cell_dt=0.10)
        self.assertTrue(t.update((10, 5), 0, _body((10, 5), 5), now=100.05, cell_dt=0.10))
        self.assertAlmostEqual(t.phase(100.05), 0.5, places=3)
        self.assertEqual(t.head, (10, 5))
        # 0.3.6 运动优先：同格帧的视觉朝向误报（UP 读成 RIGHT）不再改写门控朝向
        self.assertTrue(t.update((10, 5), 1, _body((10, 5), 5), now=100.06, cell_dt=0.10))
        self.assertEqual(t.dir, 0)
        self.assertTrue(t.trustworthy)

    def test_adjacent_step_accepted(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertTrue(t.update((9, 5), 0, _body((9, 5), 4), now=0.11, cell_dt=0.10))
        self.assertEqual(t.head, (9, 5))
        self.assertEqual(t.steps, 1)
        self.assertAlmostEqual(t.phase(0.11), 0.0, places=3)
        # 相邻格也可以来自转向（朝向随视觉更新）
        self.assertTrue(t.update((9, 6), 1, _body((9, 6), 4, 1), now=0.20, cell_dt=0.10))
        self.assertEqual(t.dir, 1)
        self.assertEqual(t.steps, 2)

    def test_two_cells_along_dir_accepted(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertTrue(t.update((8, 5), 0, _body((8, 5), 4), now=0.20, cell_dt=0.10))
        self.assertEqual(t.head, (8, 5))
        self.assertEqual(t.steps, 1)

    def test_wild_jump_is_rejected(self) -> None:
        # 食物/敌蛇白眼被误认成蛇头 → 跳 4 格：拒绝，蛇头不变、synced=False
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertFalse(t.update((10, 1), 0, _body((10, 1), 4), now=0.02, cell_dt=0.10))
        self.assertEqual(t.head, (10, 5))
        self.assertFalse(t.synced)
        self.assertFalse(t.trustworthy)
        self.assertGreaterEqual(t.rejects, 1)

    def test_single_frame_jump_resets_confirm(self) -> None:
        # 单帧跳格不能累计矛盾计时：跳一次立刻回来 → 永远不硬同步
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        for k in range(10):
            t.update((10, 1), 0, _body((10, 1), 4), now=0.03 + k * 0.05, cell_dt=0.10)
            t.update((10, 5), 0, _body((10, 5), 4), now=0.05 + k * 0.05, cell_dt=0.10)
        self.assertEqual(t.head, (10, 5))
        self.assertEqual(t.resyncs, 0)

    def test_persistent_jump_resyncs_after_confirm(self) -> None:
        # 0.3.6：连续 2 帧互相连续的矛盾观测 → 立即硬同步（≈1 帧间隔，不再等 0.22s 同一目标）
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        synced_at = None
        for i in range(20):
            tm = 0.02 + i * 0.02
            t.update((10, 1), 3, _body((10, 1), 4, 3), now=tm, cell_dt=0.10)
            if synced_at is None and t.head == (10, 1):
                synced_at = tm
        self.assertIsNotNone(synced_at)
        self.assertLessEqual(synced_at, 0.06)          # 第 2 帧就同步
        self.assertEqual(t.dir, 3)
        self.assertEqual(t.resyncs, 1)

    def test_slow_frames_same_target_still_resync_by_time(self) -> None:
        # 兼容旧规则：帧间隔很大（> RESYNC_GAP_S）时「连续」计数不成立，但同一矛盾目标持续 0.22s 仍硬同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertFalse(t.update((10, 1), 3, _body((10, 1), 4, 3), now=0.5, cell_dt=0.10))
        self.assertEqual(t.head, (10, 5))
        self.assertTrue(t.update((10, 1), 3, _body((10, 1), 4, 3), now=0.8, cell_dt=0.10))
        self.assertEqual(t.head, (10, 1))
        self.assertEqual(t.resyncs, 1)

    def test_alternating_incoherent_mismatch_never_resyncs(self) -> None:
        # 假头闪烁（两个互相不连续的假目标交替出现，中间夹着真观测）→ 每帧都拒，绝不误同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        for k in range(8):
            base = 0.03 + k * 0.12
            self.assertFalse(t.update((10, 1), 0, _body((10, 1), 4), now=base, cell_dt=0.10))
            self.assertFalse(t.update((3, 20), 0, _body((3, 20), 4), now=base + 0.04, cell_dt=0.10))
            self.assertTrue(t.update((10, 5), 0, _body((10, 5), 4), now=base + 0.08, cell_dt=0.10))
        self.assertEqual(t.head, (10, 5))
        self.assertEqual(t.resyncs, 0)

    # ------------------------------------------------ 0.3.6 加速档跨 2~3 格 / 朝向以位移为准
    def test_three_cell_forward_step_accepted(self) -> None:
        # 加速档 94ms/格、帧间隔 ~110ms → 一帧跨 2~3 格；旧门控只认到 +2 格，跨 3 格直接失步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.09)
        self.assertTrue(t.update((7, 5), 0, _body((7, 5), 4), now=0.30, cell_dt=0.09))
        self.assertEqual(t.head, (7, 5))
        self.assertEqual(t.dir, 0)
        self.assertEqual(t.steps, 1)
        self.assertEqual(t.rejects, 0)

    def test_four_cell_jump_still_rejected(self) -> None:
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.09)
        self.assertFalse(t.update((6, 5), 0, _body((6, 5), 4), now=0.02, cell_dt=0.09))
        self.assertEqual(t.head, (10, 5))

    def test_forward_step_dir_follows_motion_not_vision(self) -> None:
        # 视觉朝向把 UP 误报成 DOWN，蛇实际往上走：照样接受，朝向取位移方向 UP
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertTrue(t.update((9, 5), 2, _body((9, 5), 4), now=0.10, cell_dt=0.10))
        self.assertEqual(t.dir, 0)
        self.assertEqual(t.head, (9, 5))
        self.assertTrue(t.trustworthy)

    def test_turn_frame_accepted_via_vision_direction(self) -> None:
        # 转弯帧：门控朝向 LEFT，视觉报 UP，蛇头往上一格 → 接受并改朝向 UP
        t = SnakeTracker()
        t.update((23, 24), 3, _body((23, 24), 6, 3), now=0.0, cell_dt=0.19)
        self.assertTrue(t.update((22, 24), 0, _body((22, 24), 6, 0), now=0.19, cell_dt=0.19))
        self.assertEqual(t.dir, 0)
        self.assertEqual(t.steps, 1)

    def test_lost_sync_recovers_in_two_frames(self) -> None:
        # 模拟失步后的恢复：门控停在 (20,20) UP，视觉朝向也报成 UP，但蛇头已经右移 4 格 → 第 1 帧拒；
        # 第 2 帧继续右移 1 格（跨 5 格，仍不算沿 UP 前进）→ 与上一被拒目标连续 → 第 2 帧硬同步，
        # 且朝向取「被拒目标→本帧」的位移方向 RIGHT（不采信误报的视觉朝向）
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((20, 20), 0, _body((20, 20), 6, 0), now=0.0, cell_dt=0.09)
        self.assertFalse(t.update((20, 24), 0, _body((20, 24), 6, 1), now=0.09, cell_dt=0.09))
        self.assertFalse(t.trustworthy)
        self.assertTrue(t.update((20, 25), 1, _body((20, 25), 6, 1), now=0.18, cell_dt=0.09))
        self.assertEqual(t.head, (20, 25))
        self.assertTrue(t.trustworthy)
        self.assertEqual(t.resyncs, 1)
        self.assertEqual(t.dir, 1)

    def test_none_observation_keeps_head_but_not_trustworthy(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertFalse(t.update(None, 0, None, now=0.11, cell_dt=0.10))
        self.assertEqual(t.head, (10, 5))      # 不做「按时间推进」——视觉丢了就等下一帧
        self.assertFalse(t.trustworthy)
        self.assertFalse(t.synced)

    def test_out_of_bounds_head_rejected(self) -> None:
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((1, 5), 0, _body((1, 5), 4), now=0.0, cell_dt=0.10)
        self.assertFalse(t.update((-1, 5), 0, _body((-1, 5), 4), now=0.10, cell_dt=0.10))
        self.assertEqual(t.head, (1, 5))

    def test_phase_and_speed_switch_keeps_fraction(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.09)
        self.assertAlmostEqual(t.phase(0.045), 0.5, places=2)
        t.set_speed(0.19, 0.045)
        self.assertAlmostEqual(t.phase(0.045), 0.5, places=2)
        self.assertAlmostEqual(t.phase(0.14), 1.0, places=2)   # 封顶 1.0，不再推进位置
        self.assertEqual(t.head, (10, 5))

    def test_phase_send_max_sane(self) -> None:
        self.assertTrue(0.3 <= PHASE_SEND_MAX <= 0.8)

    def test_reset_clears_state(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.reset()
        self.assertFalse(t.ready)
        self.assertIsNone(t.head)
        self.assertFalse(t.trustworthy)
        # reset 后第一帧任意格都直接接受（丢失恢复后重新起算）
        self.assertTrue(t.update((2, 2), 2, _body((2, 2), 4, 2), now=1.0, cell_dt=0.10))

    # ------------------------------------------------ 0.3.4 常速/加速两档格周期
    def test_cell_period_sample_filters_jumps_and_regime_switch(self) -> None:
        self.assertEqual(cell_period_sample(1, 0.19, True), 0.19)
        self.assertIsNone(cell_period_sample(2, 0.38, True))     # 跳格不算
        self.assertIsNone(cell_period_sample(1, 0.19, False))    # 跨档位（期间切过加速）不算
        self.assertIsNone(cell_period_sample(1, 0.01, True))     # 太短 = 假头跳格
        self.assertIsNone(cell_period_sample(1, 0.90, True))     # 太长 = 停住/加载
        self.assertIsNone(cell_period_sample(1, -0.1, True))

    def test_cell_period_sample_requires_synced_and_tiered_floor(self) -> None:
        # 0.3.7 C9：前后帧门控未同步一律不收；常速档下限 110ms、加速档下限 65ms（47ms 假样本拒收）
        self.assertIsNone(cell_period_sample(1, 0.19, True, synced=False))
        self.assertIsNone(cell_period_sample(1, 0.10, True, synced=True, fast=False))   # 常速 100ms < 110ms
        self.assertEqual(cell_period_sample(1, 0.11, True, synced=True, fast=False), 0.11)
        self.assertIsNone(cell_period_sample(1, 0.05, True, synced=True, fast=True))    # 加速 50ms < 65ms
        self.assertEqual(cell_period_sample(1, 0.065, True, synced=True, fast=True), 0.065)
        self.assertEqual(cell_period_sample(1, 0.094, True, synced=True, fast=True), 0.094)
        # 加速档样本不能靠「快档下限」把常速样本放进来：常速档 90ms 仍拒
        self.assertIsNone(cell_period_sample(1, 0.09, True, synced=True, fast=False))

    def test_select_cell_dt_never_mixes_regimes(self) -> None:
        self.assertEqual(select_cell_dt(0.0, 0.09, False), 0.19)
        self.assertEqual(select_cell_dt(0.21, 0.09, False), 0.21)
        self.assertEqual(select_cell_dt(0.21, 0.0, True), 0.09)
        self.assertEqual(select_cell_dt(0.21, 0.0, False), 0.21)
        # 0.3.7 C9：实测快档限幅 [0.55×slow, 0.95×slow]；默认值（无样本）不参与限幅
        self.assertEqual(select_cell_dt(0.21, 0.15, True), 0.15)
        self.assertAlmostEqual(select_cell_dt(0.21, 0.30, True), 0.21 * 0.95, places=6)   # 过快/比慢档还慢 → 压到 0.95×slow
        self.assertAlmostEqual(select_cell_dt(0.21, 0.05, True), 0.21 * 0.55, places=6)   # 太快 → 抬到 0.55×slow
        self.assertEqual(select_cell_dt(0.0, 0.0, True), 0.09)
        # 加速档估计意外地不比常速快 → 强制拉开差距（仍严格小于常速）
        self.assertLess(select_cell_dt(0.10, 0.10, True), 0.10)

    # ------------------------------------------------ 0.3.8 S1 同格冻结（假头自锁）检测
    def test_same_cell_freeze_becomes_stale_after_threshold(self) -> None:
        # 0.3.8 S1：彩虹态白眼锁死同格 (13,9) → 同格同向超 max(0.35s, 2.2×cell_dt) 判 stale 拒收
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((13, 9), 0, _body((13, 9), 7), now=100.0, cell_dt=0.19)
        # 0.42s 内仍一致（同格不算冻结）
        self.assertTrue(t.update((13, 9), 0, _body((13, 9), 7), now=100.30, cell_dt=0.19))
        self.assertFalse(t.stale)
        self.assertTrue(t.synced)
        # 超过 2.2×0.19=0.418s 仍同格同向 → 拒收 + stale
        self.assertFalse(t.update((13, 9), 0, _body((13, 9), 7), now=100.45, cell_dt=0.19))
        self.assertTrue(t.stale)
        self.assertFalse(t.synced)
        self.assertFalse(t.trustworthy)
        self.assertEqual(t.stale_rejects, 1)
        # 持续同格：每帧都 stale 拒收
        for k in range(3):
            self.assertFalse(t.update((13, 9), 0, _body((13, 9), 7), now=100.5 + 0.05 * k, cell_dt=0.19))
            self.assertTrue(t.stale)
        self.assertEqual(t.stale_rejects, 4)

    def test_same_cell_freeze_only_counted_in_play(self) -> None:
        # 0.3.8 S1：暂停/倒计时/结算帧（in_play=False）不累计 stale 计时
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((13, 9), 0, _body((13, 9), 7), now=100.0, cell_dt=0.19)
        self.assertTrue(t.update((13, 9), 0, _body((13, 9), 7), now=101.0, cell_dt=0.19, in_play=False))
        self.assertFalse(t.stale)
        self.assertTrue(t.synced)
        self.assertEqual(t.stale_rejects, 0)
        # 比赛进行中（in_play=True）才开始按阈值判 stale
        self.assertTrue(t.update((13, 9), 0, _body((13, 9), 7), now=101.1, cell_dt=0.19))
        self.assertFalse(t.update((13, 9), 0, _body((13, 9), 7), now=101.6, cell_dt=0.19))
        self.assertTrue(t.stale)

    def test_same_cell_direction_change_gets_one_frame_grace(self) -> None:
        # 0.3.8 S1：同格但方向变了 → 1 帧转向宽限（重置同格计时），不计冻结
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((13, 9), 0, _body((13, 9), 7), now=100.0, cell_dt=0.19)
        self.assertTrue(t.update((13, 9), 0, _body((13, 9), 7), now=100.40, cell_dt=0.19))
        # 同格但朝向 0→1：宽限一帧（计时从这一帧重算）
        self.assertTrue(t.update((13, 9), 1, _body((13, 9), 7), now=100.45, cell_dt=0.19))
        self.assertFalse(t.stale)
        self.assertEqual(t.stale_dir_grace, 1)
        # 宽限后同格同向再超过阈值才 stale
        self.assertFalse(t.update((13, 9), 1, _body((13, 9), 7), now=100.95, cell_dt=0.19))
        self.assertTrue(t.stale)

    def test_stale_recovers_when_head_moves(self) -> None:
        # 冻结拒收后蛇头真的移动 1 格（沿朝向）→ 恢复正常 synced 且 stale 清零
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((13, 9), 1, _body((13, 9), 7, 1), now=100.0, cell_dt=0.19)
        self.assertFalse(t.update((13, 9), 1, _body((13, 9), 7, 1), now=100.6, cell_dt=0.19))
        self.assertTrue(t.stale)
        self.assertTrue(t.update((13, 10), 1, _body((13, 10), 7, 1), now=100.7, cell_dt=0.19))
        self.assertFalse(t.stale)
        self.assertTrue(t.synced)
        # 新格计时重新开始：刚进格不会立刻 stale
        self.assertTrue(t.update((13, 10), 1, _body((13, 10), 7, 1), now=100.8, cell_dt=0.19))
        self.assertFalse(t.stale)

    # ---------------------------------------------------------- 0.3.9 S8 / S9
    def test_rejected_head_needs_two_coherent_frames_to_resync(self) -> None:
        # S8：被 FOOD/POWER/SOLID 过滤掉的头走同一 pending 机制：连续 2 帧互相连续 → 硬同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((6, 3), 0, _body((6, 3), 8), now=42.0, cell_dt=0.19)
        # 第 1 帧被拒头（SOLID 格）→ 只累计 pending，不同步
        self.assertFalse(t.update(None, None, [(6, 4)], now=43.40, cell_dt=0.19, rejected_head=(6, 4)))
        self.assertFalse(t.synced)
        self.assertEqual(t.rejected_resyncs, 0)
        # 第 2 帧与原被拒头相邻（互相连续）→ 硬同步
        self.assertTrue(t.update(None, None, [(6, 5)], now=43.45, cell_dt=0.19, rejected_head=(6, 5)))
        self.assertTrue(t.synced)
        self.assertEqual(t.head, (6, 5))
        self.assertEqual(t.rejected_resyncs, 1)
        self.assertEqual(t.resyncs, 1)
        self.assertEqual(t.dir, 1)          # 朝向按「上帧被拒头→本帧」位移 = RIGHT
        self.assertEqual(len(t.body), 8)    # 被拒头视觉蛇身只有 [头] → 用旧蛇身接上，别塌成 1
        self.assertEqual(t.body[0], (6, 5))

    def test_alternating_rejected_heads_never_resync(self) -> None:
        # 真机 12-21 09:09 局：两处非橙色格眼对 (13,18)/(13,9) 逐帧交替闪现，相距 9 格 → 永远不连续
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((6, 3), 0, _body((6, 3), 8), now=42.0, cell_dt=0.19)
        for k in range(20):
            tm = 43.40 + 0.05 * k
            rh = (13, 18) if k % 2 == 0 else (13, 9)
            self.assertFalse(t.update(None, None, [rh], now=tm, cell_dt=0.19, rejected_head=rh))
        self.assertEqual(t.head, (6, 3))
        self.assertEqual(t.rejected_resyncs, 0)
        self.assertFalse(t.synced)
        self.assertGreaterEqual(t.rejects, 20)

    def test_static_rejected_head_never_resyncs(self) -> None:
        # S8 保守：被拒头原地重复（距离 0）不算「互相连续」——吃掉静态假头（食物高光）不硬同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((6, 3), 0, _body((6, 3), 8), now=42.0, cell_dt=0.19)
        for k in range(10):
            self.assertFalse(t.update(None, None, [(13, 18)], now=43.4 + 0.05 * k, cell_dt=0.19,
                                      rejected_head=(13, 18)))
        self.assertEqual(t.head, (6, 3))
        self.assertEqual(t.rejected_resyncs, 0)

    def test_rejected_head_equal_to_tracked_cell_ignored(self) -> None:
        # 被拒头正好落在门控当前格 → 清零 pending（防 FOOD 格假头自锁）
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((6, 3), 0, _body((6, 3), 8), now=42.0, cell_dt=0.19)
        self.assertFalse(t.update(None, None, [(6, 3)], now=43.4, cell_dt=0.19, rejected_head=(6, 4)))
        self.assertFalse(t.update(None, None, [(6, 3)], now=43.45, cell_dt=0.19, rejected_head=(6, 3)))
        self.assertFalse(t.synced)
        self.assertEqual(t.rejected_resyncs, 0)

    def test_head_age_and_stalled(self) -> None:
        # S9：last_step_at 只在「蛇头换格被接受」时刷新；同格接受不刷新 → 超阈值判 stalled
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((6, 3), 0, _body((6, 3), 8), now=100.0, cell_dt=0.19)
        self.assertEqual(t.last_step_at, 100.0)
        self.assertFalse(t.stalled(100.5))
        # 同格接受：synced 仍 True，但头龄继续涨
        self.assertTrue(t.update((6, 3), 0, _body((6, 3), 8), now=100.30, cell_dt=0.19))
        self.assertEqual(t.last_step_at, 100.0)
        self.assertAlmostEqual(t.head_age(100.30), 0.30, places=3)
        # 阈值 = max(0.6, 3×0.19=0.57) = 0.6s
        self.assertFalse(t.stalled(100.59))
        self.assertTrue(t.stalled(100.61))
        # 换格被接受 → 头龄清零
        self.assertTrue(t.update((5, 3), 0, _body((5, 3), 8), now=100.70, cell_dt=0.19))
        self.assertEqual(t.last_step_at, 100.70)
        self.assertFalse(t.stalled(100.80))
        self.assertAlmostEqual(t.head_age(100.80), 0.10, places=3)


if __name__ == '__main__':
    unittest.main()