"""25 马赫 M1 验收脚本门禁口径单测（方案 A：带锥帧≥30 出参考数字；带锥数≥200 才判定达标）。"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools' / 'eval_mach25_m1.py'


def _load_eval_module():
    spec = importlib.util.spec_from_file_location('eval_mach25_m1', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault('eval_mach25_m1', mod)
    spec.loader.exec_module(mod)
    return mod


class TestEvalMach25M1Gate(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_eval_module()

    def test_constants(self) -> None:
        m = self.mod
        self.assertEqual(m.MIN_HOLDOUT_CONE_FRAMES, 30)
        self.assertEqual(m.PASS_MIN_HOLDOUT_CONES, 200)
        self.assertEqual(m.PASS_TOL30_POINT, 0.90)
        self.assertEqual(m.PASS_TOL30_WILSON_LO, 0.85)
        self.assertEqual((m.EXIT_OK, m.EXIT_BAD_INPUT, m.EXIT_TOO_FEW_FRAMES, m.EXIT_TOO_FEW_CONES),
                         (0, 2, 3, 4))

    def test_judge_exit(self) -> None:
        j = self.mod.judge_exit
        self.assertEqual(j(29, 999), 3)    # 带锥帧 <30 → 不出参考数字
        self.assertEqual(j(13, 32), 3)
        self.assertEqual(j(30, 199), 4)    # 可出参考数字但 <200 锥 → 不做达标判定
        self.assertEqual(j(30, 69), 4)
        self.assertEqual(j(30, 200), 0)    # ≥200 锥 → 可判定
        self.assertEqual(j(40, 250), 0)

    def test_choose_split_tail(self) -> None:
        rows = [dict(i=i, purple=False, abs=[0.0] if i in (2, 5, 9) else []) for i in range(10)]
        self.assertEqual(self.mod.choose_split(rows, 'tail', 0, 2), 5)
        self.assertEqual(self.mod.choose_split(rows, 'tail', 0, 3), 2)
        self.assertIsNone(self.mod.choose_split(rows, 'tail', 0, 4))

    def test_wilson_ci_basic(self) -> None:
        lo, hi = self.mod.wilson_ci(90, 100)
        self.assertLess(lo, 0.90)
        self.assertGreater(hi, 0.90)
        self.assertTrue(0.0 <= lo < hi <= 1.0)


if __name__ == '__main__':
    unittest.main()