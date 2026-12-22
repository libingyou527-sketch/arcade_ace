"""噬魂犬视觉 HUD 解析单测（0.3.9 H7：生命允许 ×0）。"""

from __future__ import annotations

import unittest

from arcade_ace.vision.hounds_vision import HoundsHud, parse_hounds_hud


class TestParseHoundsHudLivesZero(unittest.TestCase):

    def test_lives_x0_accepted(self) -> None:
        # 第三次掉命 HUD 显示 ×0 → 必须解析出 lives=0（否则 no_lives 分支永远不可达）
        hud = parse_hounds_hud([('×0', 1600.0, 300.0)])
        self.assertEqual(hud.lives, 0)

    def test_lives_x3_still_parsed(self) -> None:
        hud = parse_hounds_hud([('×3', 1600.0, 300.0)])
        self.assertEqual(hud.lives, 3)

    def test_lives_lowercase_x0(self) -> None:
        hud = parse_hounds_hud([('x0', 1600.0, 300.0)])
        self.assertEqual(hud.lives, 0)

    def test_plain_zero_not_taken_as_lives(self) -> None:
        # 裸数字 0（无「命 / × / x」符号，如能量 0）不能兜底成命数
        hud = parse_hounds_hud([('0', 1600.0, 300.0)])
        self.assertIsNone(hud.lives)

    def test_energy_zero_token_not_lives(self) -> None:
        hud = parse_hounds_hud([('能量 0', 1600.0, 200.0)])
        self.assertEqual(hud.energy, 0.0)
        self.assertIsNone(hud.lives)

    def test_full_hud_with_zero_lives(self) -> None:
        hud = parse_hounds_hud([
            ('×0', 1600.0, 300.0),
            ('能量 044/076', 1600.0, 200.0),
            ('Depth 00156', 1600.0, 400.0),
            ('Score 12345', 1600.0, 500.0),
        ])
        self.assertEqual(hud.lives, 0)
        self.assertEqual(hud.energy, 44.0)
        self.assertEqual(hud.depth, 156)
        self.assertEqual(hud.score, 12345)
        self.assertIsInstance(hud, HoundsHud)

    def test_lives_x_o_letter_reads_zero(self) -> None:
        # 0.3.18 H23：OCR 把 ×0 读成 ×O 时也能判 0 命
        self.assertEqual(parse_hounds_hud([('×O', 1600.0, 300.0)]).lives, 0)

    def test_lives_split_x_and_zero_pair(self) -> None:
        # OCR 拆成两个词「×」「0」：按同行最近数字配对
        hud = parse_hounds_hud([('×', 1580.0, 300.0), ('0', 1640.0, 304.0)])
        self.assertEqual(hud.lives, 0)


class TestHoundsH23ItemVision(unittest.TestCase):
    """0.3.18 H23：紫格底上的灰/金问号币必须判 OTHER（旧版灰币→EMPTY、金币→SPIKE，策略层看不到）。"""

    @staticmethod
    def _frame_with_cell(cell: tuple[int, int], center_hsv: tuple[int, int, int]) -> 'np.ndarray':
        import cv2
        import numpy as np
        from arcade_ace.data import palette
        from arcade_ace.vision.hounds_vision import HoundsVision
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        v = HoundsVision()
        geom = v._geom_for(1920, 1080)
        board = geom.board
        crop = np.zeros((board.y2 - board.y1, board.x2 - board.x1, 3), dtype=np.uint8)
        crop[:] = (47, 112, 224)  # placeholder; set below via HSV->RGB
        hsv = np.zeros_like(crop)
        hsv[:] = (132, 248, 111)  # 暗紫格子底（不在 PURPLE/HARD_PATTERN/BG 任何阈值里）
        crop = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        idx = cell[0] * geom.board.cols + cell[1]
        x1, y1, x2, y2 = geom.boxes[idx]
        cc = np.zeros((y2 - y1, x2 - x1, 3), dtype=np.uint8)
        cc[:] = (132, 248, 111)
        yy, xx = np.ogrid[:y2 - y1, :x2 - x1]
        cy, cx = (y2 - y1) / 2.0, (x2 - x1) / 2.0
        r = 0.27 * min(y2 - y1, x2 - x1)
        mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= r * r
        cc[mask] = center_hsv
        crop[y1:y2, x1:x2] = cv2.cvtColor(cc, cv2.COLOR_HSV2RGB)
        rgb[board.y1:board.y2, board.x1:board.x2] = crop
        return rgb

    def test_silver_coin_is_other(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        frame = self._frame_with_cell((4, 2), (120, 5, 150))
        raw = HoundsVision().analyze(frame)
        self.assertEqual(raw.grid[4][2], int(HoundCell.OTHER))

    def test_gold_coin_is_other(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        frame = self._frame_with_cell((4, 4), (21, 118, 207))
        raw = HoundsVision().analyze(frame)
        self.assertEqual(raw.grid[4][4], int(HoundCell.OTHER))


if __name__ == '__main__':
    unittest.main()