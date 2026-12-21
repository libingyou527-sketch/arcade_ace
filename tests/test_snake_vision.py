"""蛇对蛇视觉：0.3.9 S11「纯 SOLID 格眼对归敌蛇列表」单元测试（需要 cv2/numpy，测试环境已具备）。"""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from arcade_ace.data import palette
from arcade_ace.games.snake_brain import SnakeState
from arcade_ace.vision.color_utils import in_hsv_range
from arcade_ace.vision.grid_board import GridBoard
from arcade_ace.vision.snake_vision import SnakeVision, glow_background_mask, head_reject_reason

ROWS, COLS = 25, 29
CELL = 32.0


def _board() -> GridBoard:
    return GridBoard(0, 0, int(COLS * CELL), int(ROWS * CELL), rows=ROWS, cols=COLS)


def _empty_labels() -> list[list[str]]:
    return [['EMPTY'] * COLS for _ in range(ROWS)]


def _eyes_at(row: int, col: int, half_gap: float = 5.0) -> list[tuple[float, float, int]]:
    cx = (col + 0.5) * CELL
    cy = (row + 0.5) * CELL
    return [(cx - half_gap, cy, 40), (cx + half_gap, cy, 40)]


class TestSnakeVisionEnemyEyes(unittest.TestCase):

    def test_pure_solid_eye_pair_goes_to_enemy_list(self) -> None:
        # 敌蛇头：SOLID 格 + 颈在上一格（朝下）+ 一对水平白眼；不与橙色蛇身相邻
        labels = _empty_labels()
        labels[9][10] = 'SOLID'
        labels[10][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10), allow_solid=False)
        self.assertIsNone(obs)
        self.assertEqual(v._enemy_eye_heads, [(10, 10, 2)])

    def test_solid_head_adjacent_to_orange_body_is_still_player_candidate(self) -> None:
        # 头格标成 SOLID，但脖子是橙色 PLAYER（与橙色身体相邻）→ 仍算玩家头候选
        labels = _empty_labels()
        labels[10][10] = 'SOLID'
        labels[11][10] = 'PLAYER'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 10))
        self.assertEqual(obs.direction, 0)
        self.assertEqual(v._enemy_eye_heads, [])

    def test_rainbow_frame_allows_solid_head(self) -> None:
        # 彩虹/无敌态（allow_solid=True）下纯 SOLID 头仍可被采信（蛇身已不是橙色）
        labels = _empty_labels()
        labels[9][10] = 'SOLID'
        labels[10][10] = 'SOLID'
        labels[11][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10), allow_solid=True)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 10))
        self.assertEqual(v._enemy_eye_heads, [])

    def test_orange_player_head_unchanged(self) -> None:
        # 普通橙色蛇头（PLAYER + 唯一脖子 PLAYER）照常识别
        labels = _empty_labels()
        labels[10][6] = 'PLAYER'
        labels[11][6] = 'PLAYER'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 6), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 6))
        self.assertEqual(obs.direction, 0)

    def test_enemy_list_dedup(self) -> None:
        v = SnakeVision()
        v._record_enemy_eye_head(13, 18, None)
        v._record_enemy_eye_head(13, 18, 2)
        v._record_enemy_eye_head(13, 9, 0)
        self.assertEqual(v._enemy_eye_heads, [(13, 18, 2), (13, 9, 0)])


class TestHeadRejectReason(unittest.TestCase):
    """0.3.9 修复 S12：假蛇头过滤（真头滑入过渡帧被标 SOLID 但接着橙身 → 不再误拒）。"""

    @staticmethod
    def _labels(center: str, neighbor: str = 'EMPTY') -> list[list[str]]:
        labels = _empty_labels()
        labels[5][6] = center
        labels[4][6] = neighbor
        return labels

    def test_food_and_power_rejected(self) -> None:
        self.assertEqual(head_reject_reason(self._labels('FOOD'), 5, 6, False), 'food')
        self.assertEqual(head_reject_reason(self._labels('POWER'), 5, 6, False), 'power')

    def test_isolated_solid_rejected(self) -> None:
        labels = _empty_labels()
        labels[5][6] = 'SOLID'
        self.assertEqual(head_reject_reason(labels, 5, 6, False), 'solid')

    def test_solid_adjacent_to_player_body_not_rejected(self) -> None:
        # 12-21 14:13 局现场：蛇头 (5,6) 被标 SOLID，但四邻 (4,6) 是 PLAYER 橙身 → 真头过渡帧
        self.assertIsNone(head_reject_reason(self._labels('SOLID', neighbor='PLAYER'), 5, 6, False))

    def test_invincible_solid_not_rejected(self) -> None:
        self.assertIsNone(head_reject_reason(self._labels('SOLID'), 5, 6, True))

    def test_player_empty_or_invalid(self) -> None:
        self.assertIsNone(head_reject_reason(self._labels('PLAYER'), 5, 6, False))
        self.assertIsNone(head_reject_reason(self._labels('EMPTY'), 5, 6, False))
        self.assertIsNone(head_reject_reason(None, 5, 6, False))
        self.assertIsNone(head_reject_reason(self._labels('SOLID'), 99, 99, False))

    def test_solid_far_from_prev_head_rejected(self) -> None:
        # 0.3.9 S15：17:20 局 37.05s 的 (11,13)：SOLID 且脖子是橙身（S11 不拒），但离上次蛇头 5 格 → 金豆高光
        labels = self._labels('SOLID', neighbor='PLAYER')
        self.assertIsNone(head_reject_reason(labels, 5, 6, False, prev_head=(4, 6)))     # 距 1：真头过渡帧
        self.assertIsNone(head_reject_reason(labels, 5, 6, False, prev_head=(4, 5)))     # 距 2：跳 1 帧
        self.assertEqual(head_reject_reason(labels, 5, 6, False, prev_head=(2, 2)), 'solid')   # 距 7 → 拒
        self.assertIsNone(head_reject_reason(labels, 5, 6, True, prev_head=(2, 2)))      # 无敌态不拒


def _prev_state(head: tuple[int, int], direction: int) -> SnakeState:
    grid = [[0] * COLS for _ in range(ROWS)]
    grid[head[0]][head[1]] = 1
    return SnakeState(rows=ROWS, cols=COLS, grid=grid, player_body=[head], direction=direction, length=5)


class TestSolidHeadDistanceGuard(unittest.TestCase):
    """0.3.9 S15：非彩虹态 SOLID 格白眼离上次蛇头 > SNAKE_SOLID_HEAD_MAX_STEP 格 → 金豆/障碍高光，不当蛇头。"""

    @staticmethod
    def _labels_at_tail() -> list[list[str]]:
        # 复刻 17:20 局 37.05s：候选 (11,13) 标 SOLID，脖子 (10,13) 是橙 PLAYER（绕过了 S11）
        labels = _empty_labels()
        labels[11][13] = 'SOLID'
        labels[10][13] = 'PLAYER'
        return labels

    def test_far_solid_eye_pair_rejected(self) -> None:
        prev = _prev_state((8, 15), 0)   # 上次蛇头 (8,15) → 距 (11,13) 5 格
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), self._labels_at_tail(), prev,
                                     eyes=_eyes_at(11, 13), allow_solid=False)
        self.assertIsNone(obs)
        self.assertEqual(v._enemy_eye_heads, [])

    def test_far_solid_single_eye_rejected(self) -> None:
        prev = _prev_state((8, 15), 0)
        cx = (13 + 0.5) * CELL
        cy = (11 + 0.5) * CELL
        v = SnakeVision()
        obs = v._detect_head_by_single_eye(None, _board(), self._labels_at_tail(), prev,
                                           eyes=[(cx, cy, 40)], allow_solid=False)
        self.assertIsNone(obs)

    def test_near_solid_head_still_allowed(self) -> None:
        # 真头过渡帧：离上次蛇头 1 格 → 双眼/单眼都照常采信
        prev = _prev_state((10, 13), 2)
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), self._labels_at_tail(), prev,
                                     eyes=_eyes_at(11, 13), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (11, 13))
        obs1 = v._detect_head_by_single_eye(None, _board(), self._labels_at_tail(), prev,
                                            eyes=[((13 + 0.5) * CELL, (11 + 0.5) * CELL, 40)],
                                            allow_solid=False)
        self.assertIsNotNone(obs1)
        self.assertEqual((obs1.row, obs1.col), (11, 13))


class TestSnakeGlowRange(unittest.TestCase):
    """0.3.9 S15：金豆光晕（低饱和高亮）不算「占据」——否则每颗金豆正下方多出一个假 SOLID 墙。"""

    @staticmethod
    def _hit(h: int, s: int, v: int) -> bool:
        lo, hi = palette.SNAKE_GLOW_HSV
        return all(lo[i] <= x <= hi[i] for i, x in enumerate((h, s, v)))

    def test_food_halo_pixels_match(self) -> None:
        # 17:20 死亡帧金豆下方格 (2,23) 实测光晕 p25~p75：H 34~90, S 30~53, V 177~189
        self.assertTrue(self._hit(60, 39, 182))
        self.assertTrue(self._hit(34, 30, 178))
        self.assertTrue(self._hit(94, 74, 203))

    def test_saturated_objects_not_glow(self) -> None:
        self.assertFalse(self._hit(25, 200, 250))    # 金豆本体（饱和黄）
        self.assertFalse(self._hit(140, 200, 180))   # 紫色敌蛇/障碍
        self.assertFalse(self._hit(10, 220, 250))    # 橙色玩家蛇身
        self.assertFalse(self._hit(95, 130, 200))    # 青蓝棋盘底色


class TestSnakeGlowAnchor(unittest.TestCase):
    """0.3.9 S17：光晕只认食物/道具锚点附近（≤1.5 格）的低饱和高亮，远处淡色/高光不再算背景。"""

    CELL = 32

    def _scene(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        cell = self.CELL
        hsv = np.zeros((cell * 3, cell * 3, 3), dtype=np.uint8)
        hsv[:, :] = (90, 200, 200)                       # 青蓝棋盘底
        hsv[8:24, 8:24] = (25, 220, 240)                 # (0,0) 金豆本体：饱和黄
        hsv[40:56, 8:24] = (60, 40, 180)                 # (1,0) 紧邻金豆正下方：光晕
        hsv[72:88, 72:88] = (60, 40, 180)                # (2,2) 远离金豆的淡色高光（例如障碍高光/闪白）
        food = in_hsv_range(hsv, palette.SNAKE_FOOD_HSV[0])
        power = in_hsv_range(hsv, palette.SNAKE_POWER_HSV[0])
        return hsv, food, power

    def test_halo_next_to_food_kept(self) -> None:
        hsv, food, power = self._scene()
        glow = glow_background_mask(hsv, food, power, float(self.CELL), float(self.CELL))
        self.assertGreater(int(np.count_nonzero(glow[40:56, 8:24])), 0)

    def test_far_pale_highlight_not_glow(self) -> None:
        hsv, food, power = self._scene()
        raw = cv2.inRange(hsv, palette.SNAKE_GLOW_HSV[0], palette.SNAKE_GLOW_HSV[1])
        self.assertGreater(int(np.count_nonzero(raw[72:88, 72:88])), 0)   # 旧口径（S15）会把它当背景
        glow = glow_background_mask(hsv, food, power, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow[72:88, 72:88])), 0)    # S17：远离锚点不算光晕

    def test_no_food_power_anchor_means_no_glow(self) -> None:
        hsv, _, _ = self._scene()
        zeros = np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = glow_background_mask(hsv, zeros, zeros, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow)), 0)

    def test_power_block_also_anchors_glow(self) -> None:
        hsv, _, power = self._scene()
        zeros = np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = glow_background_mask(hsv, zeros, power, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow)), 0)   # 该合成图里没有 POWER 像素
        hsv[8:24, 40:56] = (65, 200, 220)                  # (0,1) 绿色加速块
        power2 = in_hsv_range(hsv, palette.SNAKE_POWER_HSV[0])
        glow2 = glow_background_mask(hsv, zeros, power2, float(self.CELL), float(self.CELL))
        self.assertGreater(int(np.count_nonzero(glow2[40:56, 8:24])), 0)   # (1,0) 距 POWER 斜对角 1 格 → 算光晕


if __name__ == '__main__':
    unittest.main()