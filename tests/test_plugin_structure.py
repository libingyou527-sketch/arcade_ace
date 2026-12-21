"""插件结构 / 规范 / 纯算法层依赖纯净性校验（纯标准库 unittest）。"""

from __future__ import annotations

import ast
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'arcade_ace'
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FORBIDDEN_FOR_BRAIN = {'cv2', 'numpy', 'one_dragon', 'zzz_od', 'PySide6', 'qfluentwidgets', 'one_dragon_qt'}
ALLOWED_RISK = {'filesystem', 'network', 'account', 'automation', 'ocr', 'yolo', 'clipboard', 'process'}
DEP_FILES = {'requirements.txt', 'pyproject.toml', 'setup.py'}


class TestPluginStructure(unittest.TestCase):

    def test_plugin_json_fields(self) -> None:
        data = json.loads((PKG / 'plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(data['id'], 'arcade_ace')
        self.assertEqual(data['name'], '电玩店街机大师')
        self.assertIsInstance(data['version'], str)
        self.assertLessEqual(len(data['version']), 32)
        self.assertIsInstance(data['versionCode'], int)
        self.assertGreater(data['versionCode'], 0)
        self.assertTrue(data['summary'])
        self.assertTrue(data['author']['name'])
        self.assertTrue(data['author']['url'].startswith(('http://', 'https://')))
        self.assertTrue(data['homepage'].startswith(('http://', 'https://')))
        self.assertIsInstance(data['risk'], list)
        for r in data['risk']:
            self.assertIn(r, ALLOWED_RISK)
        compat = data['compatibility']
        self.assertIn('minAppVersion', compat)
        self.assertIsInstance(compat['minCoreApiVersion'], int)
        self.assertIn('python', compat)
        # 新插件不写废弃字段
        for deprecated in ('defaultGroup', 'needNotify', 'apps'):
            self.assertNotIn(deprecated, data)

    def test_repo_layout(self) -> None:
        self.assertFalse((ROOT / 'plugin.json').exists(), '根目录不应放 plugin.json')
        plugin_dirs = [
            d for d in ROOT.iterdir()
            if d.is_dir() and (d / 'factory.py').exists() and (d / 'const.py').exists()
        ]
        self.assertEqual([d.name for d in plugin_dirs], ['arcade_ace'])
        for f in ROOT.rglob('*'):
            if f.is_file() and f.name in DEP_FILES:
                self.fail(f'插件包内不应存在依赖声明文件: {f}')

    def test_required_files_exist(self) -> None:
        required = [
            PKG / '__init__.py', PKG / 'const.py', PKG / 'factory.py', PKG / 'app.py',
            PKG / 'app_setting.py', PKG / 'setting_interface.py', PKG / 'config.py',
            PKG / 'run_record.py', PKG / 'screens.py', PKG / 'plugin.json',
            PKG / 'screen_info' / 'arcade_ace.yml',
            PKG / 'core' / 'input_driver.py', PKG / 'core' / 'frame_reader.py', PKG / 'core' / 'timing.py',
            PKG / 'vision' / 'color_utils.py', PKG / 'vision' / 'grid_board.py',
            PKG / 'vision' / 'snake_vision.py', PKG / 'vision' / 'hounds_vision.py',
            PKG / 'vision' / 'mach25_vision.py', PKG / 'vision' / 'brigade_vision.py',
            PKG / 'games' / 'base.py', PKG / 'games' / 'snake_duel.py', PKG / 'games' / 'soul_hounds.py',
            PKG / 'games' / 'mach25.py', PKG / 'games' / 'bizarre_brigade.py',
            PKG / 'lobby' / 'enter_arcade_game.py', PKG / 'lobby' / 'leave_round.py',
            ROOT / 'README.md', ROOT / 'LICENSE', ROOT / '.gitignore',
            ROOT / '.github' / 'workflows' / 'validate.yml', ROOT / '.github' / 'workflows' / 'release.yml',
        ]
        for path in required:
            self.assertTrue(path.is_file(), f'缺少必要文件: {path}')

    def test_const_identity(self) -> None:
        from arcade_ace import const
        self.assertRegex(const.APP_ID, r'^[a-z][a-z0-9_]*$')
        self.assertEqual(const.APP_ID, PKG.name)
        plugin_json = json.loads((PKG / 'plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(const.APP_ID, plugin_json['id'])
        self.assertEqual(const.APP_NAME, plugin_json['name'])
        self.assertEqual(const.PLUGIN_VERSION, plugin_json['version'])
        self.assertFalse(const.DEFAULT_GROUP and const.INTERNAL_APP)
        self.assertEqual(len(const.ALL_GAME_IDS), 4)

    def test_screen_yml_prefix(self) -> None:
        text = (PKG / 'screen_info' / 'arcade_ace.yml').read_text(encoding='utf-8')
        self.assertIn('screen_id: arcade_ace_lobby', text)
        self.assertIn('screen_name: 街机大师-电玩店', text)
        areas = re.findall(r'area_name:\s*(.+)', text)
        self.assertTrue(areas)
        self.assertEqual(len(areas), len(set(a.strip() for a in areas)), '区域名不应重复')

    def test_all_python_syntax(self) -> None:
        py_files = [p for p in ROOT.rglob('*.py') if '__pycache__' not in p.parts]
        self.assertTrue(py_files)
        for p in py_files:
            try:
                ast.parse(p.read_text(encoding='utf-8'), filename=str(p))
            except SyntaxError as e:
                self.fail(f'语法错误 {p}: {e}')

    def test_brain_modules_are_pure(self) -> None:
        brain_files = [PKG / 'games' / 'snake_brain.py', PKG / 'games' / 'hounds_brain.py',
                       PKG / 'games' / 'mach25_brain.py', PKG / 'games' / 'brigade_brain.py',
                       PKG / 'games' / 'brigade_select.py',
                       PKG / 'data' / 'games.py', PKG / 'data' / 'shop_priority.py',
                       PKG / 'data' / 'achievements.py', PKG / 'const.py']
        for path in brain_files:
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split('.')[0]
                        self.assertNotIn(root, FORBIDDEN_FOR_BRAIN, f'{path.name} 不应导入 {alias.name}')
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        continue
                    root = (node.module or '').split('.')[0]
                    self.assertNotIn(root, FORBIDDEN_FOR_BRAIN, f'{path.name} 不应导入 {node.module}')

    def test_single_factory_class(self) -> None:
        tree = ast.parse((PKG / 'factory.py').read_text(encoding='utf-8'))
        classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        self.assertTrue(any('Factory' in c.name for c in classes))

    def test_data_tables(self) -> None:
        from arcade_ace.data import achievements as ach
        from arcade_ace.data import games as game_data
        from arcade_ace.const import ALL_GAME_IDS
        self.assertEqual(ach.achievement_stats('snake_duel')['total'], 31)
        self.assertEqual(ach.achievement_stats('soul_hounds')['total'], 31)
        self.assertEqual(ach.achievement_stats('mach25')['total'], 30)
        self.assertGreaterEqual(ach.achievement_stats('bizarre_brigade')['total'], 10)
        total = ach.achievement_stats()
        self.assertEqual(total['auto'] + total['semi'] + total['manual'], total['total'])
        self.assertEqual(game_data.ordered_game_ids(), list(ALL_GAME_IDS))
        self.assertTrue(game_data.match_game_text('蛇对蛇', 'snake_duel'))
        self.assertTrue(game_data.match_game_text('25 马赫', 'mach25'))
        self.assertEqual(game_data.identify_game('噬魂犬3'), 'soul_hounds')
        self.assertEqual(game_data.identify_game('完全不存在的游戏'), None)


if __name__ == '__main__':
    unittest.main()