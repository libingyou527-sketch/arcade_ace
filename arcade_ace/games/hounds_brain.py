"""噬魂犬3 策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

核心思路（面向高分与高容错的规则 + 搜索混合策略）：
- 只在棋盘稳定（无方块下落动画）时决策；
- 激光扫射列内立即下蹲，激光结束再继续下探；
- 默认向下挖，但用「候选动作打分」在挖下 / 横移 / 侧挖之间做选择：
  * 同色连通块越大，挖掉触发的连锁消除收益越高（优先大块聚集区）；
  * 下方 3 格若无法继续下探则提前横移换列；头部上方有悬空方块时惩罚下挖；
  * 尽量靠近中央列，给左右两侧保留回旋余量；
  * 附近有艳色石榴或道具时（或在能量告急 / pomegranate profile 时）用 BFS 绕路/挖掘去吃；
- 头顶有悬空方块且下方不可挖 → 紧急撤离（横移 / 侧挖 / 向上吸取）；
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
    """噬魂犬3 规则 + 路径规划策略。"""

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

        # 激光规避：狗在激光列内 → 下蹲（安全且不破坏地形）
        if self.avoid_laser and state.laser_cols and c in set(state.laser_cols):
            return HoundsAction('crouch', 'laser')

        below_type = self._cell_type(grid, rows, cols, r + 1, c)
        # 悬空：自然下落（不按键）
        if r + 1 < rows and is_walkable(below_type):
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

        # 紧急撤离：头顶有悬空块，且下方挖不动 / 到底 / 斯巴达尚未打碎
        if hanging and (below_blocked or (below_spartan and self._spartan_hit_count(r + 1, c) < SPARTAN_HITS_TO_BREAK - 1)):
            evac = self._evacuate(state)
            if evac is not None:
                return evac

        # 顺路吃近处石榴：不开生命危险时拿额外分数/容错
        if below_soft and not hanging and self.profile in ('depth', 'safe'):
            near_pom = self._plan_to_pomegranate(state, max_depth=5 if self.profile == 'depth' else 4)
            if near_pom is not None:
                return HoundsAction(near_pom.kind, 'pomegranate_opportunist')

        if below_soft:
            # 候选动作打分：挖下 vs 横移/侧挖（考虑同色连锁块、中央列、悬空风险、后续可下探）
            ranked = self._rank_candidate_actions(state, allow_down=True)
            if ranked:
                best_score, best_action = ranked[0]
                # 即使挖下略优，若已无下探空间且侧面有明确更好列，也先换列
                if not self._can_descend(grid, rows, cols, r, c) and not hanging:
                    side = self._move_to_better_column(state)
                    if side is not None and self._side_clear_score(state, side) > 0.8:
                        return side
                if best_action.kind == 'dig_down' and best_score >= 2.0:
                    return HoundsAction('dig_down', 'dig_soft')
                if best_action.kind != 'dig_down':
                    return best_action
            # 兜底：继续向下挖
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

        # 下方 HARD / 底部：优先顺路石榴，其次换到更优列
        if self.profile in ('depth', 'safe', 'pomegranate'):
            near_pom = self._plan_to_pomegranate(state, max_depth=6 if self.profile != 'pomegranate' else 10)
            if near_pom is not None:
                return HoundsAction(near_pom.kind, 'pomegranate_detour')
        side = self._move_to_better_column(state)
        if side is not None:
            return side
        # 无路可走：尝试跳或向上吸
        if r - 1 >= 0 and is_soft(int(grid[r - 1][c])):
            return HoundsAction('dig_up', 'eat_upward')
        return HoundsAction('jump', 'stuck_jump')

    # ------------------------------------------------------------ 候选动作评估
    def _rank_candidate_actions(self, state: HoundsState,
                                allow_down: bool = True) -> list[tuple[float, HoundsAction]]:
        """对当前位置的挖下 / 横移 / 侧挖打分并从高到低排序。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        center = (cols - 1) / 2.0
        center_bias = lambda col: 1.0 - (abs(col - center) / max(1.0, cols / 2.0))

        ranked: list[tuple[float, HoundsAction]] = []
        if allow_down:
            below = self._cell_type(grid, rows, cols, r + 1, c)
            if is_soft(int(below)):
                hang_pen = 3.2 if self._has_hanging_block(grid, r, c) else 0.0
                cont = 0.9 if self._can_descend(grid, rows, cols, r, c) else -1.4
                cluster = self._cluster_size(grid, rows, cols, r + 1, c)
                score = 4.0 + 0.55 * min(8, cluster) + 0.8 * center_bias(c) + cont - hang_pen
                ranked.append((score, HoundsAction('dig_down', 'dig_soft')))

        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if not (is_walkable(cell) or is_soft(cell)):
                continue
            below = self._cell_type(grid, rows, cols, r + 1, nc)
            hanging = self._has_hanging_block(grid, r, nc)
            base = 3.0 if is_walkable(cell) else 2.4
            if is_walkable(cell):
                if is_soft(int(below)):
                    base += 1.1
                elif is_walkable(int(below)):
                    base += 0.4
                elif int(below) == int(HoundCell.HARD):
                    base -= 0.6
            else:
                cluster = self._cluster_size(grid, rows, cols, r, nc)
                base += 0.35 * min(6, cluster)
                if is_block(int(below)):
                    base -= 0.4
            if hanging:
                base -= 3.4
            base += 0.8 * center_bias(nc)
            # 同列下方有石榴：提高换列倾向
            for rr in range(r + 1, min(rows, r + 4)):
                if int(grid[rr][nc]) == int(HoundCell.POMEGRANATE):
                    base += 1.0
                    break
            if is_walkable(cell):
                act = HoundsAction(move_name, f'switch_col_{nc}')
            else:
                act = HoundsAction(dig_name, f'dig_col_{nc}')
            ranked.append((base, act))
        ranked.sort(key=lambda z: z[0], reverse=True)
        return ranked

    def _side_clear_score(self, state: HoundsState, action: HoundsAction) -> float:
        """粗略评估某个横移/侧挖动作是否真的比原地好（用于避免无意义换列）。"""
        for score, act in self._rank_candidate_actions(state, allow_down=False):
            if act.kind == action.kind and act.kind != 'dig_down':
                return score - 3.0
        return 0.0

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

    @staticmethod
    def _cluster_size(grid: list[list[int]], rows: int, cols: int, sr: int, sc: int) -> int:
        """(sr, sc) 处软块的 4 邻接同色连通块大小（用于连锁消除收益估算）。"""
        color = int(grid[sr][sc])
        if not is_soft(color):
            return 0
        visited = {(sr, sc)}
        dq: deque[tuple[int, int]] = deque([(sr, sc)])
        cnt = 0
        while dq:
            r, c = dq.popleft()
            cnt += 1
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if 0 <= nr < rows and 0 <= nc < cols and (nr, nc) not in visited:
                    if int(grid[nr][nc]) == color:
                        visited.add((nr, nc))
                        dq.append((nr, nc))
        return cnt

    # ------------------------------------------------------------ 横移 / 撤离
    def _move_to_better_column(self, state: HoundsState) -> HoundsAction | None:
        """向左右相邻列移动/挖掘一步：综合下方可挖、悬空、同色连通块、中央列偏好。"""
        ranked = self._rank_candidate_actions(state, allow_down=False)
        if not ranked:
            return None
        return ranked[0][1]

    def _evacuate(self, state: HoundsState) -> HoundsAction | None:
        """头顶悬块且无法继续向下：优先向左右空格撤离，其次挖侧向软块，最后向上吸。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        options: list[tuple[float, HoundsAction]] = []
        center = (cols - 1) / 2.0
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
                sc += 0.4 * (1.0 - abs(nc - center) / max(1.0, cols / 2.0))
                options.append((sc, HoundsAction(name, 'evac_move')))
            elif is_soft(cell):
                sc = 2.5 if not hanging else 0.5
                sc += 0.25 * min(6, self._cluster_size(grid, rows, cols, r, nc))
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