"""蛇对蛇视觉：0.3.9 S11「纯 SOLID 格眼对归敌蛇列表」单元测试（需要 cv2/numpy，测试环境已具备）。"""

from __future__ import annotations

import unittest

from arcade_ace.vision.grid_board import GridBoard
from arcade_ace.vision.snake_vision import SnakeVision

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


if __name__ == '__main__':
    unittest.main()