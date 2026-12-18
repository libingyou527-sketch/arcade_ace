"""日志格式串静态检查（纯标准库 unittest）。

教训（0.3.2 真机）：蛇对蛇转向日志的格式串写了 4 个 `%s` 却只传了 3 个参数，
`log.info` 抛 `TypeError: not enough arguments for format string` —— 每次转向都让
`_control` 整个抛错、本回合被判定「执行出错」重试，蛇在重试等待里无人操控撞死。
这里把 arcade_ace 包内所有 log 调用的「占位符个数 == 参数个数」固化成单测。
"""

from __future__ import annotations

import ast
import pathlib
import re
import unittest

_PKG_DIR = pathlib.Path(__file__).resolve().parent.parent / 'arcade_ace'
_PLACEHOLDER = re.compile(r'%(?!%)[-+ #0]*\d*(?:\.\d+)?[sdifrxXeEgGc]')
_LOG_METHODS = ('info', 'warning', 'error', 'debug', 'critical', 'exception')


def _iter_log_calls(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr in _LOG_METHODS):
            continue
        if not node.args:
            continue
        first = node.args[0]
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            continue
        if any(isinstance(a, ast.Starred) for a in node.args):
            continue
        yield node, first.value


class TestLogFormat(unittest.TestCase):

    def test_log_placeholder_count_matches_args(self) -> None:
        files = sorted(_PKG_DIR.rglob('*.py'))
        self.assertTrue(files, 'arcade_ace 包下没有找到 .py 文件')
        bad: list[str] = []
        for f in files:
            tree = ast.parse(f.read_text(encoding='utf-8'))
            for node, fmt in _iter_log_calls(tree):
                if '%(' in fmt:          # mapping 格式化（%(key)s）不走位置参数计数
                    continue
                n_ph = len(_PLACEHOLDER.findall(fmt))
                n_args = len(node.args) - 1
                if n_ph != n_args:
                    bad.append(f'{f.name}:{node.lineno} 占位符 {n_ph} 个，参数 {n_args} 个: {fmt[:60]!r}')
        self.assertEqual(bad, [], '日志格式串与参数个数不匹配：\n' + '\n'.join(bad))

    def test_guard_catches_known_bad_line(self) -> None:
        # 自测检查器本身：4 个 %s 只给 3 个参数必须被判出来
        src = "import logging\nlog = logging.getLogger('x')\nlog.info('a %s b %s c %s d %s', 1, 2, 3)\n"
        calls = list(_iter_log_calls(ast.parse(src)))
        self.assertEqual(len(calls), 1)
        _node, fmt = calls[0]
        self.assertEqual(len(_PLACEHOLDER.findall(fmt)), 4)
        self.assertEqual(len(calls[0][0].args) - 1, 3)


if __name__ == '__main__':
    unittest.main()