"""蛇对蛇运动模型跟踪器单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.snake_tracker import SnakeTracker, cell_period_sample, select_cell_dt


def _body(head: tuple[int, int], n: int, d: int = 0) -> list[tuple[int, int]]:
    dr, dc = ((-1, 0), (0, 1), (1, 0), (0, -1))[d]
    return [(head[0] + dr * i, head[1] + dc * i) for i in range(n)]


class TestSnakeTracker(unittest.TestCase):

    def test_advances_by_time(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 5), now=100.0, cell_dt=0.10)
        self.assertEqual(t.head, (10, 5))
        t.update((10, 5), 0, _body((10, 5), 5), now=100.05, cell_dt=0.10)
        self.assertEqual(t.head, (10, 5))          # 还没到一个格周期
        t.update((10, 5), 0, _body((10, 5), 5), now=100.11, cell_dt=0.10)
        self.assertEqual(t.head, (9, 5))           # 前进一格
        self.assertEqual(len(t.body), 5)

    def test_turn_applies_at_next_cell_boundary(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertTrue(t.can_turn(0.05))
        t.commit_turn(1)                            # 立刻右转
        self.assertEqual(t.dir, 0)                  # 还没有生效
        self.assertFalse(t.can_turn(0.06))          # 本格不重复发
        t.update((10, 5), 0, _body((10, 5), 4), now=0.11, cell_dt=0.10)
        self.assertEqual(t.dir, 1)                  # 格边界生效
        self.assertEqual(t.head, (10, 6))

    def test_vision_one_cell_ahead_snaps(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.update((9, 5), 0, _body((9, 5), 4), now=0.03, cell_dt=0.10)
        self.assertEqual(t.head, (9, 5))
        self.assertTrue(t.synced)

    def test_wild_vision_is_ignored(self) -> None:
        # 视觉蛇头跳到 4 格外（食物/敌蛇误识别）：模型不被带偏；
        # 软同步按「时间 + 同格确认」：视觉连续 RESYNC_CONFIRM_S(0.22s) 秒都报同一个矛盾格才硬同步
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.update((10, 1), 0, _body((10, 1), 4), now=0.02, cell_dt=0.10)
        self.assertEqual(t.head, (10, 5))
        self.assertFalse(t.synced)
        # 0.2s 内即使连续报同一格也不跟（模型按时间推进）
        for i in range(6):
            t.update((10, 1), 0, _body((10, 1), 4), now=0.05 + i * 0.02, cell_dt=0.10)
        self.assertNotEqual(t.head, (10, 1))
        # 熬过 RESYNC_CONFIRM_S 才硬同步（同一格连续报 ≥0.22s）
        synced_at = None
        for i in range(14):
            tm = 0.20 + i * 0.02
            t.update((10, 1), 0, _body((10, 1), 4), now=tm, cell_dt=0.10)
            if synced_at is None and t.head == (10, 1):
                synced_at = tm
        self.assertIsNotNone(synced_at)
        self.assertGreaterEqual(synced_at, 0.24)

    def test_single_frame_jump_resets_confirm(self) -> None:
        # 单帧跳格（食物/敌蛇眼被当蛇头）不能累计矛盾计时：每跳一次都要重新计时
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        for k in range(10):
            t.update((10, 1), 0, _body((10, 1), 4), now=0.03 + k * 0.05, cell_dt=0.10)
            t.update((10, 5), 0, _body((10, 5), 4), now=0.05 + k * 0.05, cell_dt=0.10)
        self.assertNotEqual(t.head, (10, 1))

    def test_none_observation_still_advances_by_time(self) -> None:
        # 视觉被拒（head=None：假头落在食物格/障碍格）时模型仍要按时间推进；
        # 旧版 update 开头 `if head is None: return` 会让模型在假头持续的那一秒里整个冻结
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.update(None, 0, None, now=0.11, cell_dt=0.10)
        self.assertEqual(t.head, (9, 5))
        self.assertFalse(t.trustworthy)
        self.assertTrue(t.lagging)

    def test_lag_resync_keeps_pending(self) -> None:
        # 模型连续超前视觉 >=2 格 0.18s → 以视觉为准回滚，但已发未生效的 pending 转向不能丢
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.20)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.20, cell_dt=0.20)   # 模型前进 1 格：(9,5)
        self.assertEqual(t.head, (9, 5))
        t.update((10, 5), 0, _body((10, 5), 4), now=0.40, cell_dt=0.20)   # 再进 1 格：(8,5)，视觉落后 2 格
        self.assertEqual(t.head, (8, 5))
        self.assertFalse(t.trustworthy)
        t.commit_turn(1)                                                   # 发 RIGHT（pending，未到格边界）
        for i, tm in enumerate((0.50, 0.55, 0.59)):
            t.update((10, 5), 0, _body((10, 5), 4), now=tm, cell_dt=0.20)
        self.assertEqual(t.head, (10, 5))                                  # 回滚到视觉蛇头
        self.assertEqual(t.pending, 1)                                     # pending 没被吞
        self.assertEqual(t.dir, 0)                                         # 朝向还是旧的，转向上格边界才生效

    def test_can_turn_custom_window(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertTrue(t.can_turn(0.03, 0.22, 0.50))    # 自适应窗口下沿更低
        self.assertFalse(t.can_turn(0.06, 0.22, 0.50))   # 0.6 > 上沿 0.50

    def test_never_walks_through_top_wall(self) -> None:
        # 真机事故：模型蛇头跑到 (-1,c) 还在继续 UP，决策带着负索引绕到末行 → 「撞最上面的墙」
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((1, 5), 0, _body((1, 5), 4), now=0.0, cell_dt=0.10)
        t.update((0, 5), 0, _body((0, 5), 4), now=0.11, cell_dt=0.10)
        self.assertEqual(t.head, (0, 5))
        t.update((0, 5), 0, _body((0, 5), 4), now=0.30, cell_dt=0.10)
        self.assertEqual(t.head, (0, 5))       # 顶到边界就不再推进
        self.assertGreaterEqual(t.head[0], 0)
        self.assertFalse(t.synced)             # 并标记偏离，等视觉纠正

    def test_resync_body_length_is_capped(self) -> None:
        # 视觉把敌蛇/整盘彩块吞进身体（真机长度 5→35）：硬同步时只许比上一帧多 1 格
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        fat = [(10, 5)] + [(10 + i % 5, 6 + i // 5) for i in range(19)]
        for i in range(7):
            t.update((10, 20), 0, fat, now=0.11 + i * 0.02, cell_dt=0.10)
        self.assertLessEqual(len(t.body), 5)

    def test_phase_window_limits_spam(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        self.assertFalse(t.can_turn(0.0))    # 刚进格：太早
        self.assertTrue(t.can_turn(0.06))    # 窗口内
        self.assertFalse(t.can_turn(0.099))  # 太晚（可能算到下一格）

    def test_pause_does_not_teleport(self) -> None:
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.update((10, 5), 0, _body((10, 5), 4), now=1.0, cell_dt=0.10)
        # 卡顿 1s 最多推进 3 格，并且时钟被拉回当前
        self.assertLessEqual(abs(t.head[0] - 10), 3)
        self.assertLess(t.phase(1.0), 0.5)

    def test_vision_lag_never_rolls_back(self) -> None:
        # 真机 14.81s：视觉还停在上一格（(23,0) LEFT），旧版 _resync 把模型倒回去并清掉 pending，
        # 下一帧就对着旧朝向发了反向键 → 15s 撞墙。现在视觉滞后（蛇头在身后轨迹里）绝不回滚。
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((23, 0), 3, _body((23, 0), 4, 3), now=0.0, cell_dt=0.10)
        t.commit_turn(2)                                  # 发 DOWN
        t.update((23, 0), 3, _body((23, 0), 4, 3), now=0.11, cell_dt=0.10)
        self.assertEqual(t.head, (24, 0))                 # 格边界生效：向下走一格
        self.assertEqual(t.dir, 2)
        for i in range(8):                                # 视觉连续 8 帧还报旧格 (23,0) LEFT
            t.update((23, 0), 3, _body((23, 0), 4, 3), now=0.13 + i * 0.02, cell_dt=0.10)
        self.assertEqual(t.head, (24, 0))                 # 不倒回
        self.assertEqual(t.dir, 2)

    def test_pending_turn_survives_late_vision_step(self) -> None:
        # 视觉显示蛇还沿「旧方向」多走了一格 = 这次转向在游戏里还没生效（发键偏晚）：
        # 按旧方向补这一格，pending 保留到下一次格边界，不能把转向吞掉
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.commit_turn(1)                                  # 想右转
        t.update((9, 5), 0, _body((9, 5), 4), now=0.06, cell_dt=0.10)
        self.assertEqual(t.head, (9, 5))
        self.assertEqual(t.dir, 0)                        # 还朝上
        self.assertEqual(t.pending, 1)                    # 转向没被吞
        t.update((9, 5), 0, _body((9, 5), 4), now=0.17, cell_dt=0.10)
        self.assertEqual(t.dir, 1)                        # 下一次格边界生效
        self.assertEqual(t.head, (9, 6))

    def test_wall_blocked_resyncs_to_fresh_vision_head(self) -> None:
        # 模型顶在盘边（下一格出界）而视觉持续给出另一个不在轨迹里的新蛇头 → 熬过确认时间才硬同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((0, 5), 0, _body((0, 5), 4), now=0.0, cell_dt=0.10)
        for i in range(4):
            t.update((0, 4), 3, _body((0, 4), 4, 3), now=0.11 + i * 0.02, cell_dt=0.10)
        self.assertEqual(t.head, (0, 5))   # 4 帧（0.06s）还不够：单帧跳格不能带偏模型
        for i in range(10):
            t.update((0, 4), 3, _body((0, 4), 4, 3), now=0.19 + i * 0.02, cell_dt=0.10)
        self.assertEqual(t.head, (0, 4))
        self.assertEqual(t.dir, 3)

    # ------------------------------------------------ 0.3.4 常速/加速两档格周期
    def test_cell_period_sample_filters_jumps_and_regime_switch(self) -> None:
        self.assertEqual(cell_period_sample(1, 0.19, True), 0.19)
        self.assertIsNone(cell_period_sample(2, 0.38, True))     # 跳格不算（旧版按 dist 折算会混进噪声）
        self.assertIsNone(cell_period_sample(1, 0.19, False))    # 跨档位（期间切过加速）不算
        self.assertIsNone(cell_period_sample(1, 0.01, True))     # 太短 = 假头跳格
        self.assertIsNone(cell_period_sample(1, 0.90, True))     # 太长 = 停住/加载
        self.assertIsNone(cell_period_sample(1, -0.1, True))

    def test_select_cell_dt_never_mixes_regimes(self) -> None:
        # 0.3.3 撞墙根因：两档样本混在一个中位数窗口 → 加速关掉后还停在 125ms（真值 ~190ms）
        # 现在：加速关 → 只认常速档（没样本用默认 190ms），绝不拿加速档 90ms 顶替
        self.assertEqual(select_cell_dt(0.0, 0.09, False), 0.19)
        self.assertEqual(select_cell_dt(0.21, 0.09, False), 0.21)
        self.assertEqual(select_cell_dt(0.21, 0.0, True), 0.09)
        self.assertEqual(select_cell_dt(0.21, 0.092, True), 0.092)
        self.assertEqual(select_cell_dt(0.0, 0.0, True), 0.09)
        # 加速档估计意外地不比常速快 → 强制拉开差距
        self.assertLess(select_cell_dt(0.10, 0.10, True), 0.09)

    def test_cell_dt_switch_keeps_phase_fraction(self) -> None:
        # 加速(0.09) 走到相位 0.5 时切回常速(0.19)：相位应保持 0.5（按格内进度换算时钟），
        # 旧版 t0 不动 → 相位瞬间变成 0.24 或 1.0+ → 模型提前/延后推进一格 → 转向错位
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.09)
        self.assertAlmostEqual(t.phase(0.045), 0.5, places=2)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.045, cell_dt=0.19)
        self.assertAlmostEqual(t.phase(0.045), 0.5, places=2)
        self.assertEqual(t.head, (10, 5))
        # 换档后剩余时间 = (1-0.5)*0.19 = 0.095s：0.13s 时还没到边界、0.15s 时才前进一格
        t.update((10, 5), 0, _body((10, 5), 4), now=0.13, cell_dt=0.19)
        self.assertEqual(t.head, (10, 5))
        t.update((10, 5), 0, _body((10, 5), 4), now=0.15, cell_dt=0.19)
        self.assertEqual(t.head, (9, 5))

    def test_set_speed_at_switch_moment_keeps_phase(self) -> None:
        # 加速开着（0.09）走到相位 0.5 时松键：set_speed 必须在切换那一刻换算，
        # 不能等下一帧（+55ms）用旧档算相位（0.1/0.09 → 顶满 1.0 → 提前推进一格 → 提前转向撞墙）
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.09)
        t.set_speed(0.19, 0.045)
        self.assertAlmostEqual(t.phase(0.045), 0.5, places=2)
        t.update((10, 5), 0, _body((10, 5), 4), now=0.10, cell_dt=0.19)
        self.assertEqual(t.head, (10, 5))       # 还剩 0.04s，不提前推进
        t.update((10, 5), 0, _body((10, 5), 4), now=0.145, cell_dt=0.19)
        self.assertEqual(t.head, (9, 5))


if __name__ == '__main__':
    unittest.main()