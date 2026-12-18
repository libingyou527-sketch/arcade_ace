"""分数解析（蛇对蛇结算界面等）纯逻辑单测。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arcade_ace.games.score_parse import (  # noqa: E402
    extract_score_from_words,
    has_any_keyword,
    parse_score_text,
)


class TestScoreParse(unittest.TestCase):

    def test_parse_score_text(self) -> None:
        self.assertEqual(parse_score_text('SCORE: 0000000000005203'), 5203)
        self.assertEqual(parse_score_text('本次成绩: 52,218,600'), 52218600)
        self.assertIsNone(parse_score_text('本局成绩'))
        self.assertIsNone(parse_score_text(''))

    def test_extract_same_token_label_and_number(self) -> None:
        words = [
            ('本局成绩', 780, 522),
            ('x249', 1180, 520),
            ('本次成绩: 52218600', 1000, 590),
            ('最佳成绩', 790, 670),
            ('最好成绩: 52218600', 1010, 740),
            ('任意键继续', 960, 880),
        ]
        self.assertEqual(extract_score_from_words(words), 52218600)
        # 先命中「本次成绩」标签同词的 52218600，而不是 x249
        self.assertEqual(extract_score_from_words(words[:2] + [('成绩: 12345', 900, 590)]), 12345)

    def test_extract_separate_label_and_number_same_row(self) -> None:
        words = [
            ('本局成绩', 700, 520),
            ('x249', 1100, 520),
            ('本次成绩', 700, 575),
            ('00005203', 1050, 578),
            ('最好成绩', 700, 660),
            ('6600', 1050, 662),
        ]
        self.assertEqual(extract_score_from_words(words), 5203)

    def test_extract_live_result_benci_fenshu(self) -> None:
        # 真机 1920×1080 结算：标题「本局成绩」+ 成绩行「本次分数：xxx」+ 右下「再次挑战」
        words = [
            ('本局成绩', 770, 497),
            ('本次分数：', 800, 574),
            ('1326800', 1010, 574),
            ('最佳成绩', 770, 650),
            ('最好成绩：1326800', 950, 705),
            ('点击空白处继续', 960, 932),
            ('再次挑战', 1720, 1014),
        ]
        self.assertEqual(extract_score_from_words(words), 1326800)
        # 单行 ROI OCR 结果（含千位分隔符）
        roi_words = [('本次分数: 1,326,800', 900, 575)]
        self.assertEqual(extract_score_from_words(roi_words), 1326800)

    def test_extract_fallback_skips_kill_count(self) -> None:
        words = [
            ('x249', 1180, 520),
            ('5203', 1000, 590),
        ]
        self.assertEqual(extract_score_from_words(words), 5203)

    def test_extract_empty(self) -> None:
        self.assertEqual(extract_score_from_words([]), 0)
        self.assertEqual(extract_score_from_words([('无数字', 1, 2)]), 0)

    def test_has_any_keyword(self) -> None:
        self.assertTrue(has_any_keyword(['本局成绩', '任意键继续'], ('本局成绩', '最佳成绩')))
        self.assertFalse(has_any_keyword(['返回', 'ESC'], ('本局成绩', '任意键继续')))


if __name__ == '__main__':
    unittest.main()