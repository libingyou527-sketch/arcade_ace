"""噬魂犬3 策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

核心思路：
- 只在棋盘稳定（无方块下落动画）时决策；
- 默认向下挖，挖前预判下面 3 格是否能继续推进，否则提前横移；
- 头顶有悬空方块且下方不可挖 → 撤离（横移 / 向上吸取）；
- 能量偏低（或 pomegranate profile）时 BFS 寻最近艳色石榴；
- 斯巴达块连续吸取 5 次清除；硬块与边界作为墙处理。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import IntEnum


class HoundCell(IntEnum):
    EMPTY = 0
    BLOCK_RED = 1
    BLOCK_BLUE = 2
    BLOCK_PURPLE = 3
    BLOCK_WHITE = 4
    SPARTAN = 5     # 需连续吸取 5 次
    HARD = 6        # 不可破坏
    POMEGRANATE = 7 # 艳色石榴
    DOG = 8
    OTHER = 9       # 其他道具/未知


class Facing(IntEnum):
    NONE = 0
    LEFT = 1
    RIGHT = 2
    DOWN = 3
    UP = 4


SOFT_BLOCKS = (HoundCell.BLOCK_RED, HoundCell.BLOCK_BLUE, HoundCell.BLOCK_PURPLE, HoundCell.BLOCK_WHITE)
ALL_BLOCKS = SOFT_BLOCKS + (HoundCell.SPARTAN, HoundCell.HARD)

PROFILES: tuple[str, ...] = ('depth', 'pomegranate', 'safe')
SPARTAN_HITS_TO_BREAK = 5


def is_soft(cell: int) -> bool:
    return cell in SOFT_BLOCKS


def is_block(cell: int) -> bool:
    return cell in ALL_BLOCKS


def is_walkable(cell: int) -> bool:
    return cell in (HoundCell.EMPTY, HoundCell.POMEGRANATE, HoundCell.OTHER)


@dataclass
class HoundsState:
    """一帧噬魂犬棋盘的抽象状态。"""

    rows: int
    cols: int
    grid: list[list[int]]
    dog_pos: tuple[int, int] | None = None
    dog_facing: int = int(Facing.NONE)
    stable: bool = False
    energy: float | None = None
    lives: int | None = None
    depth: int = 0
    laser_cols: tuple[int, ...] = field(default_factory=tuple)
    frame_id: int = 0


@dataclass
class HoundsAction:
    """策略输出：动作种类 + 原因说明。"""

    kind: str = 'wait'   # wait / move_left / move_right / drop / dig_down / dig_left / dig_right / dig_up / jump / crouch
    reason: str = ''


class HoundsBrain:
    """噬魂犬3 规则式策略。"""

    def __init__(self, profile: str = 'depth', energy_warn_seconds: float = 18.0, avoid_laser: bool = True) -> None:
        self.profile: str = profile if profile in PROFILES else 'depth'
        self.energy_warn_seconds: float = float(energy_warn_seconds)
        self.avoid_laser: bool = bool(avoid_laser)
        # 斯巴达块连续吸取记账：位置 -> 已吸取次数
        self._spartan_pos: tuple[int, int] | None = None
        self._spartan_hits: int = 0

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: HoundsState) -> HoundsAction:
        if not state.stable:
            return HoundsAction('wait', 'unstable')
        if state.dog_pos is None:
            return HoundsAction('wait', 'no_dog')

        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos
        if not (0 <= r < rows and 0 <= c < cols):
            return HoundsAction('wait', 'dog_out_of_grid')

        # 激光规避：整列被夹在激光里时下蹲
        if self.avoid_laser and state.laser_cols:
            laser = set(state.laser_cols)
            if c in laser and (c - 1 in laser or c + 1 in laser or len(laser) == 1):
                return HoundsAction('crouch', 'laser')

        below_type = self._cell_type(grid, rows, cols, r + 1, c)
        # 悬空：自然下落（不按键）
        if r + 1 < rows and is_walkable(below_type):
            return HoundsAction('drop', 'falling')
        if below_type == HoundCell.OTHER:
            return HoundsAction('drop', 'falling')

        # 能量告急 / 刷石榴 profile：先找石榴
        want_pomegranate = (self.profile == 'pomegranate') or (
            state.energy is not None and state.energy <= self.energy_warn_seconds
        )
        if want_pomegranate:
            step = self._plan_to_pomegranate(state, max_depth=12 if self.profile == 'pomegranate' else 8)
            if step is not None:
                return step

        below_soft = is_soft(int(below_type))
        below_spartan = int(below_type) == int(HoundCell.SPARTAN)
        below_blocked = (int(below_type) == int(HoundCell.HARD)) or (r + 1 >= rows)

        hanging = self._has_hanging_block(grid, r, c)

        # 紧急撤离：头顶有悬空块，且下方挖不动 / 到底
        if hanging and (below_blocked or (below_spartan and self._spartan_hit_count(r + 1, c) < SPARTAN_HITS_TO_BREAK - 1)):
            evac = self._evacuate(state)
            if evac is not None:
                return evac

        if below_soft:
            # 挖之前预判下面 3 格：无法继续下探时先横移换列
            if not self._can_descend(grid, rows, cols, r, c) and not hanging:
                side = self._move_to_better_column(state)
                if side is not None:
                    return side
            return HoundsAction('dig_down', 'dig_soft')

        if below_spartan:
            hits = self._spartan_hit_count(r + 1, c)
            if hits + 1 >= SPARTAN_HITS_TO_BREAK:
                self._reset_spartan()
                return HoundsAction('dig_down', 'break_spartan')
            return HoundsAction('dig_down', 'hit_spartan')

        # 下方 EMPTY（理论上已在前面 drop 分支处理），或 HARD / 底部
        side = self._move_to_better_column(state)
        if side is not None:
            return side
        # 无路可走：尝试跳或向上吸
        if r - 1 >= 0 and is_soft(int(grid[r - 1][c])):
            return HoundsAction('dig_up', 'eat_upward')
        return HoundsAction('jump', 'stuck_jump')

    # ------------------------------------------------------------ 记账
    def _spartan_hit_count(self, r: int, c: int) -> int:
        if self._spartan_pos == (r, c):
            return self._spartan_hits
        self._spartan_pos = (r, c)
        self._spartan_hits = 0
        return 0

    def _reset_spartan(self) -> None:
        self._spartan_pos = None
        self._spartan_hits = 0

    def note_dig_executed(self, r: int, c: int) -> None:
        """操作层在「确实发出了一次 dig」后调用，用于累计斯巴达块连续吸取次数。"""
        if self._spartan_pos == (r, c):
            self._spartan_hits += 1
        else:
            self._spartan_pos = (r, c)
            self._spartan_hits = 1

    # ------------------------------------------------------------ 基础判定
    @staticmethod
    def _cell_type(grid: list[list[int]], rows: int, cols: int, r: int, c: int) -> int:
        if r < 0 or r >= rows or c < 0 or c >= cols:
            return int(HoundCell.HARD)
        return int(grid[r][c])

    @staticmethod
    def _has_hanging_block(grid: list[list[int]], r: int, c: int) -> bool:
        """同列上方（0..r-1）是否存在方块（被挖空支撑后会砸下来）。"""
        for rr in range(0, r):
            if is_block(int(grid[rr][c])):
                return True
        return False

    @staticmethod
    def _can_descend(grid: list[list[int]], rows: int, cols: int, r: int, c: int) -> bool:
        """下方 3 格内至少 2 格是软块或空/石榴 → 视为还能继续下探。"""
        good = 0
        for rr in range(r + 1, min(rows, r + 4)):
            cell = int(grid[rr][c])
            if is_soft(cell) or is_walkable(cell):
                good += 1
        return good >= min(2, max(1, min(rows - 1 - r, 3)))

    # ------------------------------------------------------------ 横移 / 撤离
    def _move_to_better_column(self, state: HoundsState) -> HoundsAction | None:
        """向左右相邻列移动/挖掘一步：优先「下方可挖且该列无头顶悬块」的一侧。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        best: tuple[float, HoundsAction] | None = None
        for step in (-1, 1):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            below = self._cell_type(grid, rows, cols, r + 1, nc)
            hanging = self._has_hanging_block(grid, r, nc)
            if is_walkable(cell):
                score = (3.0 if is_soft(below) else 2.0) + (0.5 if is_walkable(below) else 0.0)
                if hanging:
                    score -= 2.5
                act = HoundsAction('move_left' if step < 0 else 'move_right', f'switch_col_{nc}')
            elif is_soft(cell):
                score = 2.2 if not hanging else 0.3
                if is_block(below):
                    score -= 0.5
                act = HoundsAction('dig_left' if step < 0 else 'dig_right', f'dig_col_{nc}')
            else:
                continue
            if best is None or score > best[0]:
                best = (score, act)
        if best is None:
            return None
        return best[1]

    def _evacuate(self, state: HoundsState) -> HoundsAction | None:
        """头顶悬块且无法继续向下：优先向左右空格撤离，其次挖侧向软块，最后向上吸。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        options: list[tuple[float, HoundsAction]] = []
        for step, name in ((-1, 'move_left'), (1, 'move_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            below = self._cell_type(grid, rows, cols, r + 1, nc)
            hanging = self._has_hanging_block(grid, r, nc)
            if is_walkable(cell):
                sc = 3.0 if is_soft(below) else 2.0
                if is_walkable(below):
                    sc += 0.5
                if hanging:
                    sc -= 3.0
                options.append((sc, HoundsAction(name, 'evac_move')))
            elif is_soft(cell):
                sc = 2.5 if not hanging else 0.5
                options.append((sc, HoundsAction('dig_left' if step < 0 else 'dig_right', 'evac_dig')))
        if r - 1 >= 0 and is_soft(int(grid[r - 1][c])):
            options.append((1.5, HoundsAction('dig_up', 'evac_eat_up')))
        if not options:
            return None
        options.sort(key=lambda x: x[0], reverse=True)
        return options[0][1]

    # ------------------------------------------------------------ 石榴寻路
    def _plan_to_pomegranate(self, state: HoundsState, max_depth: int = 8) -> HoundsAction | None:
        """在「可走/可挖」图上 BFS 到最近的艳色石榴，返回第一步动作。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        sr, sc = state.dog_pos  # type: ignore[misc]
        # BFS 记录 (r, c) -> (prev, action_kind)
        prev: dict[tuple[int, int], tuple[tuple[int, int] | None, str]] = {(sr, sc): (None, '')}
        dq: deque[tuple[int, int, int]] = deque([(sr, sc, 0)])
        goal: tuple[int, int] | None = None
        while dq:
            r, c, d = dq.popleft()
            if d >= max_depth:
                continue
            # 邻居：左右走 / 下落 / 向下挖 / 侧向挖
            candidates: list[tuple[int, int, str, int]] = []
            if c - 1 >= 0:
                cell = int(grid[r][c - 1])
                if is_walkable(cell):
                    candidates.append((r, c - 1, 'move_left', 1))
                elif is_soft(cell):
                    candidates.append((r, c - 1, 'dig_left', 2))
            if c + 1 < cols:
                cell = int(grid[r][c + 1])
                if is_walkable(cell):
                    candidates.append((r, c + 1, 'move_right', 1))
                elif is_soft(cell):
                    candidates.append((r, c + 1, 'dig_right', 2))
            if r + 1 < rows:
                cell = int(grid[r + 1][c])
                if is_walkable(cell):
                    candidates.append((r + 1, c, 'drop', 1))
                elif is_soft(cell) or int(cell) == int(HoundCell.SPARTAN):
                    candidates.append((r + 1, c, 'dig_down', 2))
            for nr, nc, act, cost in candidates:
                if (nr, nc) in prev:
                    continue
                prev[(nr, nc)] = ((r, c), act)
                if int(grid[nr][nc]) == int(HoundCell.POMEGRANATE):
                    goal = (nr, nc)
                    break
                dq.append((nr, nc, d + cost))
            if goal is not None:
                break
        if goal is None:
            return None
        # 回溯第一步
        cur = goal
        first_act = ''
        while True:
            p, act = prev[cur]
            if p is None:
                break
            first_act = act
            cur = p
            if cur == (sr, sc):
                break
        if not first_act:
            return None
        reason = 'pomegranate'
        if first_act in ('drop', 'dig_down', 'move_left', 'move_right', 'dig_left', 'dig_right'):
            return HoundsAction(first_act, reason)
        return None