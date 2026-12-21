"""蛇对蛇视觉：0.3.9 S11「纯 SOLID 格眼对归敌蛇列表」单元测试（需要 cv2/numpy，测试环境已具备）。"""

from __future__ import annotations

import unittest

from arcade_ace.vision.grid_board import GridBoard
from arcade_ace.vision.snake_vision import SnakeVision, head_reject_reason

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


if __name__ == '__main__':
    unittest.main()