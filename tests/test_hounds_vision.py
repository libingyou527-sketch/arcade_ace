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

    def test_silver_coin_is_coin(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        frame = self._frame_with_cell((4, 2), (120, 5, 150))
        raw = HoundsVision().analyze(frame)
        self.assertEqual(raw.grid[4][2], int(HoundCell.COIN))

    def test_gold_coin_is_coin(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        frame = self._frame_with_cell((4, 4), (21, 118, 207))
        raw = HoundsVision().analyze(frame)
        self.assertEqual(raw.grid[4][4], int(HoundCell.COIN))


class TestHoundsH40TrapVision(unittest.TestCase):
    """0.3.23 H40：双蓝火刺砖机关必须独立识别，不能误吃普通蓝/白/紫块。"""

    @staticmethod
    def _frame_paint(paint_fn) -> 'np.ndarray':
        import cv2
        import numpy as np
        from arcade_ace.vision.hounds_vision import HoundsVision
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        v = HoundsVision()
        geom = v._geom_for(1920, 1080)
        board = geom.board
        hsv = np.zeros((board.y2 - board.y1, board.x2 - board.x1, 3), dtype=np.uint8)
        hsv[:] = (132, 248, 111)   # 暗紫格子底
        for idx in range(geom.board.rows * geom.board.cols):
            x1, y1, x2, y2 = geom.boxes[idx]
            hsv[y1:y2, x1:x2] = (132, 248, 111)
        paint_fn(hsv, geom)
        rgb[board.y1:board.y2, board.x1:board.x2] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        return rgb

    @staticmethod
    def _paint_blue(hsv, geom, cell=(4, 3)) -> None:
        idx = cell[0] * geom.board.cols + cell[1]
        x1, y1, x2, y2 = geom.boxes[idx]
        hsv[y1:y2, x1:x2] = (102, 190, 210)

    @staticmethod
    def _paint_purple(hsv, geom, cell=(4, 3)) -> None:
        idx = cell[0] * geom.board.cols + cell[1]
        x1, y1, x2, y2 = geom.boxes[idx]
        hsv[y1:y2, x1:x2] = (142, 190, 220)

    @staticmethod
    def _paint_trap(hsv, geom, cell=(4, 3)) -> None:
        import cv2
        import numpy as np
        idx = cell[0] * geom.board.cols + cell[1]
        x1, y1, x2, y2 = geom.boxes[idx]
        w, h = x2 - x1, y2 - y1
        # 深藏青暗体（H148 避开 HARD_PATTERN 114~136 与 BG 高饱和阈值）
        hsv[y1:y2, x1:x2] = (148, 110, 85)
        # 左右对称两个亮青火核
        for fx in (0.32, 0.68):
            cx, cy = int(x1 + w * fx), int(y1 + h * 0.50)
            rad = max(3, int(min(w, h) * 0.16))
            cv2.circle(hsv, (cx, cy), rad, (95, 200, 230), -1)

    def test_trap_block_is_detected_as_spike_trap(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        raw = HoundsVision().analyze(self._frame_paint(self._paint_trap))
        self.assertEqual(raw.grid[4][3], int(HoundCell.SPIKE_TRAP))
        self.assertIn((4, 3, 0, 0), raw.spike_traps)

    def test_plain_blue_block_still_blue_not_trap(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        raw = HoundsVision().analyze(self._frame_paint(self._paint_blue))
        self.assertEqual(raw.grid[4][3], int(HoundCell.BLOCK_BLUE))
        self.assertEqual(raw.spike_traps, [])

    def test_plain_purple_block_still_purple_not_trap(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        raw = HoundsVision().analyze(self._frame_paint(self._paint_purple))
        self.assertEqual(raw.grid[4][3], int(HoundCell.BLOCK_PURPLE))
        self.assertEqual(raw.spike_traps, [])


class TestHoundsH49ShelterVision(unittest.TestCase):
    """0.3.25 H49：透明保护格四边描边 + 内部透空；普通白块仍判白块；狗在格内标 dog_sheltered。"""

    @staticmethod
    def _frame_paint_border(paint_center: str = '') -> 'np.ndarray':
        import cv2
        import numpy as np
        from arcade_ace.vision.hounds_vision import HoundsVision
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        v = HoundsVision()
        geom = v._geom_for(1920, 1080)
        board = geom.board
        hsv = np.zeros((board.y2 - board.y1, board.x2 - board.x1, 3), dtype=np.uint8)
        hsv[:] = (132, 248, 111)
        idx = 4 * geom.board.cols + 2
        x1, y1, x2, y2 = geom.boxes[idx]
        w, h = x2 - x1, y2 - y1
        t = max(3, int(min(w, h) * 0.14))
        # 四边亮白描边（透明保护格）
        hsv[y1:y1 + t, x1:x2] = (0, 0, 245)
        hsv[y2 - t:y2, x1:x2] = (0, 0, 245)
        hsv[y1:y2, x1:x1 + t] = (0, 0, 245)
        hsv[y1:y2, x2 - t:x2] = (0, 0, 245)
        if paint_center == 'dog':
            cx, cy = (x1 + x2) // 2 + 2, (y1 + y2) // 2 + 2
            cv2.ellipse(hsv, (cx, cy), (max(3, int(w * 0.22)), max(3, int(h * 0.26))),
                        0, 0, 360, (0, 0, 245), -1)
            cv2.circle(hsv, (cx - int(w * 0.16), cy - int(h * 0.18)), max(2, int(min(w, h) * 0.09)),
                       (2, 230, 240), -1)
        rgb[board.y1:board.y2, board.x1:board.x2] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        return rgb

    def test_empty_shelter_cell_is_shelter(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        raw = HoundsVision().analyze(self._frame_paint_border())
        self.assertEqual(raw.grid[4][2], int(HoundCell.SHELTER))
        self.assertIn((4, 2), raw.shelter_cells)

    def test_solid_white_block_not_shelter(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        import cv2
        import numpy as np
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        v = HoundsVision()
        geom = v._geom_for(1920, 1080)
        board = geom.board
        hsv = np.zeros((board.y2 - board.y1, board.x2 - board.x1, 3), dtype=np.uint8)
        hsv[:] = (132, 248, 111)
        x1, y1, x2, y2 = geom.boxes[4 * geom.board.cols + 2]
        hsv[y1:y2, x1:x2] = (0, 0, 245)
        rgb[board.y1:board.y2, board.x1:board.x2] = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
        raw = HoundsVision().analyze(rgb)
        self.assertEqual(raw.grid[4][2], int(HoundCell.BLOCK_WHITE))

    def test_dog_inside_shelter_marks_dog_sheltered(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        from arcade_ace.vision.hounds_vision import HoundsVision
        raw = HoundsVision().analyze(self._frame_paint_border('dog'))
        self.assertEqual(raw.grid[4][2], int(HoundCell.DOG))
        self.assertEqual(raw.dog_pos, (4, 2))
        self.assertTrue(raw.dog_sheltered)


if __name__ == '__main__':
    unittest.main()