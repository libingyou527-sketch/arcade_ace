"""极简版 vs 现役版 对照脚本（0.3.9 S13 / H10；对照实验专用、非运行依赖）。

用法：
    python tools/compare_simple.py

输出：
  1) 蛇对蛇：若干合成盘面下 `SnakeBrain('high_score').decide` 与 `snake_simple.simple_decide` 的分歧；
  2) 噬魂犬3：重放 `D:\\tools\\ZZZ-OD\\plugin_data\\arcade_ace\\debug\\hounds_ring_*.json`（若存在），
     统计现役 `HoundsBrain` 与 `hounds_simple.SimpleHounds` 的动作一致率与主要分歧样本。
"""

from __future__ import annotations

import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from arcade_ace.games.hounds_brain import HoundCell, HoundsBrain, HoundsState
from arcade_ace.games.hounds_simple import SimpleHounds
from arcade_ace.games.snake_brain import (CELL_EMPTY, CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, DIR_NAMES,
                                          SnakeBrain, SnakeState)
from arcade_ace.games.snake_simple import simple_decide

SNAKE_ROWS, SNAKE_COLS = 25, 29
HOUNDS_CHAR = {
    '.': HoundCell.EMPTY, 'R': HoundCell.BLOCK_RED, 'B': HoundCell.BLOCK_BLUE, 'P': HoundCell.BLOCK_PURPLE,
    'W': HoundCell.BLOCK_WHITE, 'S': HoundCell.SPARTAN, 'H': HoundCell.HARD, 'O': HoundCell.POMEGRANATE,
    'D': HoundCell.DOG, 'L': HoundCell.LAYER, '!': HoundCell.SPIKE,
}


def _snake_state(body, direction, extra=None, enemy_heads=None):
    grid = [[int(CELL_EMPTY)] * SNAKE_COLS for _ in range(SNAKE_ROWS)]
    for r, c in body:
        grid[r][c] = int(CELL_PLAYER)
    for (r, c), v in (extra or {}).items():
        grid[r][c] = int(v)
    return SnakeState(rows=SNAKE_ROWS, cols=SNAKE_COLS, grid=grid, player_body=list(body), direction=direction,
                      enemy_heads=list(enemy_heads or ()))


def compare_snake() -> None:
    body = [(12, 14), (13, 14), (14, 14), (15, 14), (16, 14), (17, 14)]
    cases = {
        '空盘直行': _snake_state(body, 0),
        '对角金豆(右上)': _snake_state(body, 0, {(4, 22): CELL_FOOD}),
        '正前金豆': _snake_state(body, 0, {(5, 14): CELL_FOOD}),
        '右侧金豆': _snake_state(body, 0, {(12, 25): CELL_FOOD}),
        '前方2格SOLID': _snake_state(body, 0, {(10, 14): CELL_SOLID}),
        '贴顶墙': _snake_state([(1, 10), (2, 10), (3, 10), (4, 10)], 0),
        '敌头正前': _snake_state(body, 0, enemy_heads=[(9, 14, 2)]),          # 敌头朝下，正压前方
        '右前方敌头': _snake_state(body, 0, enemy_heads=[(11, 16, 3)]),       # 敌头朝左
        '左右被堵': _snake_state(body, 0, {(12, 13): CELL_SOLID, (12, 15): CELL_SOLID}),
        '紧贴自己身体': _snake_state([(12, 14), (12, 15), (13, 15), (13, 14), (13, 13)], 0, {(11, 14): CELL_FOOD}),
        '大步加速(前方6格空)': _snake_state(body, 0),
    }
    print('=== 蛇对蛇：SnakeBrain(high_score) vs simple_decide ===')
    for name, st in cases.items():
        brain = SnakeBrain('high_score')
        a1 = brain.decide(st)
        a2 = simple_decide(st)
        d1 = DIR_NAMES[a1.turn_to] if a1.turn_to is not None else '直行'
        d2 = DIR_NAMES[a2.turn_to] if a2.turn_to is not None else '直行'
        same = (a1.turn_to == a2.turn_to) and (a1.boost == a2.boost)
        print(f'{name:<14} 现役: {d1:<5} boost={str(a1.boost):<5} | 极简: {d2:<5} boost={str(a2.boost):<5} '
              f'| 一致={same}')


def _grid_from_str(s: str) -> list[list[int]]:
    rows = []
    for line in s.split('|'):
        rows.append([int(HOUNDS_CHAR.get(ch, HoundCell.EMPTY)) for ch in line])
    return rows


def compare_hounds() -> None:
    files = sorted(glob.glob(r'D:\tools\ZZZ-OD\plugin_data\arcade_ace\debug\hounds_ring_*.json'))
    if not files:
        print('=== 噬魂犬3：未找到 ring 文件，跳过 ===')
        return
    print('=== 噬魂犬3：HoundsBrain(depth) vs SimpleHounds（重放 ring；只比稳定帧，不稳定帧极简版=wait） ===')
    tot = agree = unstable_frames = 0
    diffs: dict[tuple[str, str], int] = {}
    for fp in files:
        try:
            recs = json.load(open(fp, encoding='utf-8')).get('records', [])
        except Exception as exc:  # noqa: BLE001
            print('skip', os.path.basename(fp), exc)
            continue
        brain = HoundsBrain('depth')
        simp = SimpleHounds('depth')
        f_tot = f_agree = 0
        for rec in recs:
            grid = _grid_from_str(rec.get('grid', ''))
            rows, cols = len(grid), len(grid[0]) if grid else 0
            if not rows:
                continue
            dog = None
            for r in range(rows):
                for c in range(cols):
                    if grid[r][c] == int(HoundCell.DOG):
                        dog = (r, c)
            if rec.get('dog'):
                dr, dc = rec['dog']
                if 0 <= dr < rows and 0 <= dc < cols and grid[dr][dc] == int(HoundCell.DOG):
                    dog = (int(dr), int(dc))
            if dog is None:
                continue
            stable = bool(rec.get('stable', True))
            st = HoundsState(rows=rows, cols=cols, grid=grid, dog_pos=dog, dog_facing=int(rec.get('face', 0)),
                             stable=stable, energy=rec.get('energy'), depth=int(rec.get('depth', 0)))
            a1 = brain.decide(st)
            a2 = simp.decide(st)
            if not stable:
                unstable_frames += 1
                continue    # 极简版不稳定帧固定 wait；现役版会续行（_decide_unstable），不可直接比
            f_tot += 1
            if a1.kind == a2.kind:
                f_agree += 1
            else:
                key = (a1.kind, a2.kind)
                diffs[key] = diffs.get(key, 0) + 1
        tot += f_tot
        agree += f_agree
        print(f'{os.path.basename(fp)}: 稳定帧 {f_agree}/{f_tot} 一致')
    if tot:
        print(f'稳定帧合计：{agree}/{tot} = {agree / tot:.1%} 一致（另有 {unstable_frames} 个不稳定帧未计）')
        for (k1, k2), n in sorted(diffs.items(), key=lambda kv: -kv[1])[:8]:
            print(f'  分歧 {k1} vs {k2}: {n}')


if __name__ == '__main__':
    compare_snake()
    compare_hounds()