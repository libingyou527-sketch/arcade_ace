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


if __name__ == '__main__':
    unittest.main()