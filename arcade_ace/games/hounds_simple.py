"""噬魂犬3「极简寻路」对照版（0.3.9 H10；独立模块，默认不接入运行，仅供对比）。

把棋盘压成三类格 + 一张带权图（与现有 `HoundsBrain._dig_cost` **同口径**，但删掉 0.3.5~0.3.9 叠的
全部特判层：不稳定帧续行 / 挖了就撤 / 头顶多级威胁 / 空间打分 / 百层石块计数 / 卡死破局 / 石榴 BFS / profile）：

    可走格   EMPTY / POMEGRANATE / OTHER           走/落 1 步
    易碎品   软块 RED/BLUE/PURPLE/WHITE / LAYER    挖 1 下（代价 1）
    易碎墙   SPARTAN                               连打 5 下（已打 hit 次 → 5 - hit）
    墙       HARD / SPIKE                          不可通行

Dijkstra 从狗位出发，目标 = min(代价 − DEPTH_REWARD × 行号) 的可达格，返回路径第一步。
没有更深可达的行时：选代价最小的相邻可挖格（软块/易碎墙）开路；都不行 → jump。
只保留 3 条来自真机日志的经验规则：
  R1 正上方紧贴块（grid[r-1][c] 是块）→ 先横移到「上方无块」的安全列（可走或代价 1 侧挖）；
  R2 正在连击的斯巴达块（已打 1~4 下）→ 打满 5 下再走；
  R3 激光列 → crouch；不稳定帧 → wait。
"""

from __future__ import annotations

import heapq

from .hounds_brain import (HoundCell, HoundsAction, HoundsState, SPARTAN_HITS_TO_BREAK, is_block, is_layer,
                          is_soft, is_walkable)

DEPTH_REWARD = 8.0   # 每下一行抵 8 步代价（只要下得去，挖软块/打斯巴达都值得）


class SimpleHounds:
    """无历史负担的极简版：只记「当前连击的斯巴达块打了几下」。"""

    def __init__(self, profile: str = 'depth') -> None:
        self.profile = profile
        self._spartan_pos: tuple[int, int] | None = None
        self._spartan_hits = 0

    # ------------------------------------------------------------ 代价图
    def _cost(self, state: HoundsState, pos: tuple[int, int], cell: int) -> float:
        cell = int(cell)
        if is_walkable(cell) or is_soft(cell) or is_layer(cell):
            return 1.0
        if cell == int(HoundCell.SPARTAN):
            if self._spartan_pos == pos and 0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK:
                return float(SPARTAN_HITS_TO_BREAK - self._spartan_hits)
            return float(SPARTAN_HITS_TO_BREAK)
        return 0.0   # HARD / SPIKE / 未知 = 墙

    def _edges(self, state: HoundsState, r: int, c: int) -> list[tuple[int, int, str, float]]:
        rows, cols, grid = state.rows, state.cols, state.grid
        out: list[tuple[int, int, str, float]] = []
        for step, mv, dig in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if 0 <= nc < cols:
                cell = int(grid[r][nc])
                cost = self._cost(state, (r, nc), cell)
                if cost > 0:
                    out.append((r, nc, mv if is_walkable(cell) else dig, cost))
        if r + 1 < rows:
            cell = int(grid[r + 1][c])
            cost = self._cost(state, (r + 1, c), cell)
            if cost > 0:
                out.append((r + 1, c, 'drop' if is_walkable(cell) else 'dig_down', cost))
        return out

    def _plan(self, state: HoundsState) -> dict[tuple[int, int], tuple[float, str]]:
        """Dijkstra：{(r,c): (最小代价, 从狗位到这里的第一步动作)}。格数 ≤ 63，heapq 足够。"""
        start = state.dog_pos
        if start is None:
            return {}
        best: dict[tuple[int, int], tuple[float, str]] = {start: (0.0, '')}
        pq: list[tuple[float, tuple[int, int]]] = [(0.0, start)]
        while pq:
            cost, cur = heapq.heappop(pq)
            if cost > best[cur][0] + 1e-9:
                continue
            first = best[cur][1]
            for nr, nc, act, w in self._edges(state, cur[0], cur[1]):
                tot = cost + w
                old = best.get((nr, nc))
                if old is None or tot < old[0] - 1e-9:
                    best[(nr, nc)] = (tot, first or act)
                    heapq.heappush(pq, (tot, (nr, nc)))
        return best

    # ------------------------------------------------------------ 决策
    def decide(self, state: HoundsState) -> HoundsAction:
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return HoundsAction('wait', 'unstable' if not state.stable else 'no_dog')
        r, c = state.dog_pos
        if not (0 <= r < rows and 0 <= c < cols):
            return HoundsAction('wait', 'dog_out_of_grid')
        if state.laser_cols and c in set(state.laser_cols):
            return HoundsAction('crouch', 'laser')
        if not state.stable:
            return HoundsAction('wait', 'unstable')

        # R2：斯巴达连击一口气打满 5 下
        if self._spartan_pos is not None and 0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK:
            act = self._dig_action_to(r, c, self._spartan_pos)
            if act is not None:
                return HoundsAction(act, 'combo_spartan')
            self._reset_spartan()

        # R1：正上方紧贴块 → 先横移到「上方无块」的安全列
        if r - 1 >= 0 and is_block(int(grid[r - 1][c])):
            for step in (-1, 1):
                nc = c + step
                if not (0 <= nc < cols) or is_block(int(grid[r - 1][nc])):
                    continue
                cell = int(grid[r][nc])
                if is_walkable(cell):
                    return HoundsAction('move_left' if step < 0 else 'move_right', 'dodge_overhead')
                if is_soft(cell) or is_layer(cell):
                    return HoundsAction('dig_left' if step < 0 else 'dig_right', 'dodge_overhead_dig')

        # 主寻路：min(代价 − DEPTH_REWARD×行号) 的可达格
        best = self._plan(state)
        pick: tuple[str, float] | None = None
        for (rr, _cc), (cost, first) in best.items():
            if not first:
                continue
            val = cost - DEPTH_REWARD * rr
            if pick is None or val < pick[1] - 1e-9:
                pick = (first, val)
        if pick is not None and pick[0]:
            return HoundsAction(pick[0], 'path')

        # 没有更深可达行：挖相邻代价最小的块开路（向下优先，其次两侧）
        opts: list[tuple[float, str]] = []
        for nr, nc, act, w in self._edges(state, r, c):
            if act.startswith('dig'):
                opts.append((w + (0.0 if nr > r else 0.4), act))
        if opts:
            opts.sort()
            return HoundsAction(opts[0][1], 'dig_open')
        return HoundsAction('jump', 'stuck_jump')

    # ------------------------------------------------------------ 记账
    @staticmethod
    def _dig_action_to(r: int, c: int, target: tuple[int, int]) -> str | None:
        tr, tc = target
        if tr == r + 1 and tc == c:
            return 'dig_down'
        if tr == r and tc == c - 1:
            return 'dig_left'
        if tr == r and tc == c + 1:
            return 'dig_right'
        return None

    def _reset_spartan(self) -> None:
        self._spartan_pos = None
        self._spartan_hits = 0

    def note_action(self, action: HoundsAction) -> None:
        return None

    def note_dig_executed(self, r: int, c: int, cell_type: int | None = None) -> None:
        if cell_type is not None and int(cell_type) == int(HoundCell.SPARTAN):
            if self._spartan_pos == (r, c):
                self._spartan_hits += 1
            else:
                self._spartan_pos = (r, c)
                self._spartan_hits = 1
            if self._spartan_hits >= SPARTAN_HITS_TO_BREAK:
                self._reset_spartan()
        elif self._spartan_pos is not None and (r, c) != self._spartan_pos:
            self._reset_spartan()