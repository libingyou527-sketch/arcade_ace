"""蛇对蛇运动模型跟踪器单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest

from arcade_ace.games.snake_tracker import SnakeTracker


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
        # 视觉蛇头跳到 4 格外（食物/敌蛇误识别）：模型不被带偏
        t = SnakeTracker()
        t.update((10, 5), 0, _body((10, 5), 4), now=0.0, cell_dt=0.10)
        t.update((10, 1), 0, _body((10, 1), 4), now=0.02, cell_dt=0.10)
        self.assertEqual(t.head, (10, 5))
        self.assertFalse(t.synced)
        # 连续多帧仍然对不上才硬同步
        for i in range(6):
            t.update((10, 1), 0, _body((10, 1), 4), now=0.03 + i * 0.02, cell_dt=0.10)
        self.assertEqual(t.head, (10, 1))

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
        # 模型顶在盘边（下一格出界）而视觉持续给出另一个不在轨迹里的新蛇头 → 才硬同步
        t = SnakeTracker()
        t.set_bounds(25, 29)
        t.update((0, 5), 0, _body((0, 5), 4), now=0.0, cell_dt=0.10)
        for i in range(4):
            t.update((0, 4), 3, _body((0, 4), 4, 3), now=0.11 + i * 0.02, cell_dt=0.10)
        self.assertEqual(t.head, (0, 4))
        self.assertEqual(t.dir, 3)


if __name__ == '__main__':
    unittest.main()