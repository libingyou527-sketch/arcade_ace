"""蛇对蛇策略算法（纯 Python，无任何第三方/主程序依赖，可独立单测）。

输入为视觉层给出的 SnakeState（网格 + 玩家蛇身 + 方向），输出 SnakeAction（转向指令 + 是否按住加速）。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import IntEnum


class Cell(IntEnum):
    """棋盘单元格类别。"""

    EMPTY = 0
    PLAYER = 1
    SOLID = 2   # 其他蛇 / 刺球 / 砖块 / 石头 等一切不可进入的占据
    FOOD = 3    # 魔豆 / 钻石（得分 & 增长）
    POWER = 4   # 加速方块 / 无敌 / 炸弹 / 减速等道具


class Dir(IntEnum):
    """方向（行、列增量）。"""

    UP = 0
    RIGHT = 1
    DOWN = 2
    LEFT = 3


DIR_VEC: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
OPPOSITE: tuple[int, ...] = (Dir.DOWN, Dir.LEFT, Dir.UP, Dir.RIGHT)  # type: ignore[assignment]
DIR_NAMES: tuple[str, ...] = ('up', 'right', 'down', 'left')

# 便捷整数常量（供视觉层与测试直接使用）
CELL_EMPTY: int = int(Cell.EMPTY)
CELL_PLAYER: int = int(Cell.PLAYER)
CELL_SOLID: int = int(Cell.SOLID)
CELL_FOOD: int = int(Cell.FOOD)
CELL_POWER: int = int(Cell.POWER)

PROFILES: tuple[str, ...] = (
    'balanced',
    'high_score',
    'boost_marathon',
    'short_life',
    'crash_wall',
    'crash_enemy',
)


@dataclass
class SnakeState:
    """一帧蛇对蛇棋盘的抽象状态。"""

    rows: int
    cols: int
    grid: list[list[int]]
    player_body: list[tuple[int, int]] = field(default_factory=list)  # 蛇头在前
    direction: int = int(Dir.RIGHT)
    invincible: bool = False
    length: int = 0
    frame_id: int = 0
    # 连续蛇头坐标（x=列, y=行，格子中心为整数）；视觉层由白色眼睛还原，供操作层判断转向时机
    head_pos: tuple[float, float] | None = None

    def __post_init__(self) -> None:
        if self.length <= 0:
            self.length = max(1, len(self.player_body))


@dataclass
class SnakeAction:
    """策略输出：turn_to 为 None 表示保持当前方向；boost 表示是否按住加速键。"""

    turn_to: int | None = None
    boost: bool = False
    target: tuple[int, int] | None = None
    reason: str = ''


def _in_bounds(rows: int, cols: int, r: int, c: int) -> bool:
    return 0 <= r < rows and 0 <= c < cols


def _passable(cell: int) -> bool:
    return cell in (int(Cell.EMPTY), int(Cell.FOOD), int(Cell.POWER))


class SnakeBrain:
    """基于「可达空间 + 道具寻路 + 危险邻接 + 贴边环游」的贪吃蛇策略。"""

    def __init__(self, profile: str = 'balanced') -> None:
        self.profile: str = profile if profile in PROFILES else 'balanced'

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: SnakeState) -> SnakeAction:
        """根据当前棋盘状态给出下一步动作。"""
        if not state.player_body:
            return SnakeAction(reason='no_head')
        if self.profile in ('short_life', 'crash_wall'):
            return self._decide_wall_crash(state, avoid_food=(self.profile == 'short_life'))
        if self.profile == 'crash_enemy':
            return self._decide_enemy_crash(state)

        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        tail = state.player_body[-1]
        length = max(1, state.length)
        cur_dir = int(state.direction)

        free_total = self._count_free(grid, rows, cols)
        target, target_weight = self._pick_target(state, free_total)
        dist_map_to_target = self._bfs_dist_map(grid, rows, cols, target) if target is not None else None

        best_dir: int | None = None
        best_score: float = -1e18
        best_space: int = 0

        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue  # 不可反向
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                continue
            cell = int(grid[nr][nc])

            # 合法性：障碍 / 自己身体（蛇尾即将腾出的格可进入）
            if cell == int(Cell.SOLID):
                if not state.invincible:
                    continue
            elif cell == int(Cell.PLAYER):
                is_tail = (nr, nc) == tail and length > 2
                if not is_tail:
                    continue

            # 1) 可达空间（洪泛）；无敌撞障碍时以当前蛇头位置估算空间（障碍格本身不可洪泛）
            if state.invincible and cell == int(Cell.SOLID):
                space = self._flood_fill(grid, rows, cols, head[0], head[1])
            else:
                space = self._flood_fill(grid, rows, cols, nr, nc)

            score = 0.0
            # 2) 空间惩罚：比身体还小几乎必死；不够 2 倍身长有风险
            if space < length:
                score -= 100.0 + (length - space) * 5.0
            elif space < 2 * length:
                score -= 12.0 * (2 * length - space) / max(1, length)

            # 3) 追道具
            if target is not None and dist_map_to_target is not None:
                d_target = self._bfs_distance(grid, rows, cols, (nr, nc), target)
                if d_target is not None:
                    base_d = self._bfs_distance(grid, rows, cols, head, target)
                    if base_d is not None and base_d > 0:
                        # 离目标越近加分越高（靠近到 1 格内拿满分）
                        if d_target < base_d:
                            score += target_weight * (1.0 - d_target / (base_d + 1.0))
                        else:
                            score -= 0.3  # 背离目标

            # 4) 危险邻接（非无敌时避开障碍 3x3 邻域）
            if not state.invincible:
                adj_solid = 0
                for ddr in (-1, 0, 1):
                    for ddc in (-1, 0, 1):
                        if ddr == 0 and ddc == 0:
                            continue
                        ar, ac = nr + ddr, nc + ddc
                        if _in_bounds(rows, cols, ar, ac) and int(grid[ar][ac]) == int(Cell.SOLID):
                            adj_solid += 1
                score -= 0.9 * adj_solid
            else:
                # 无敌：撞障碍即击杀，主动靠近
                if cell == int(Cell.SOLID):
                    score += 4.0

            # 5) 惯性 + 贴边环游
            if d == cur_dir:
                score += 0.4
            if nr in (0, rows - 1) or nc in (0, cols - 1):
                score += 0.3

            if score > best_score:
                best_score = score
                best_dir = d
                best_space = space

        if best_dir is None:
            return SnakeAction(reason='no_legal_move', boost=False)

        # 加速策略
        boost = False
        if self.profile == 'boost_marathon':
            # 安全余量足够时持续按住加速（身体会变短，环游更安全）
            boost = best_space >= max(length + 4, 8)
        return SnakeAction(
            turn_to=None if best_dir == cur_dir else best_dir,
            boost=boost,
            target=target,
            reason='ok',
        )

    # ------------------------------------------------------------ 目标选择
    def _pick_target(self, state: SnakeState, free_total: int) -> tuple[tuple[int, int] | None, float]:
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        length = max(1, state.length)

        items: list[tuple[tuple[int, int], float]] = []
        for r in range(rows):
            for c in range(cols):
                cell = int(grid[r][c])
                if cell == int(Cell.FOOD):
                    items.append(((r, c), 1.0))
                elif cell == int(Cell.POWER):
                    items.append(((r, c), 1.6))
        if not items:
            return None, 0.0

        head_space = self._flood_fill(grid, rows, cols, head[0], head[1])
        max_dist = int(free_total * 0.45)
        if self.profile == 'high_score':
            # 高分保守流：只有空间非常宽裕时才离开环游去追道具
            if head_space < 4 * length:
                return None, 0.0
            max_dist = max(2, int(free_total * 0.35))

        best: tuple[tuple[int, int] | None, float] = (None, 0.0)
        best_value = 0.0
        for pos, weight in items:
            d = self._bfs_distance(grid, rows, cols, head, pos)
            if d is None or d > max_dist:
                continue
            value = weight * 10.0 / (1.0 + d)
            if value > best_value:
                best_value = value
                best = (pos, min(6.0, weight * 4.0))
        return best

    # ------------------------------------------------------------ 特殊 profile
    def _decide_wall_crash(self, state: SnakeState, avoid_food: bool) -> SnakeAction:
        """朝最近的边界直线前进（不回头），用于「短小精悍 / 禁止通行」。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        cur_dir = int(state.direction)
        best_dir: int | None = None
        best_val = 1e18
        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                # 直接撞边界：最优（一步结束）
                return SnakeAction(turn_to=None if d == cur_dir else d, reason='wall_edge')
            if int(grid[nr][nc]) == int(Cell.PLAYER) and (nr, nc) != state.player_body[-1]:
                continue
            if int(grid[nr][nc]) == int(Cell.SOLID):
                continue
            val = float(self._steps_to_wall(state, (nr, nc), d))
            if avoid_food and int(grid[nr][nc]) in (int(Cell.FOOD), int(Cell.POWER)):
                val += 5.0
            if val < best_val:
                best_val = val
                best_dir = d
        if best_dir is None:
            return SnakeAction(reason='no_legal_move')
        return SnakeAction(turn_to=None if best_dir == cur_dir else best_dir, reason='wall_crash')

    def _steps_to_wall(self, state: SnakeState, pos: tuple[int, int], d: int) -> int:
        """沿方向 d 距最近边界（走出棋盘）的步数。"""
        r, c = pos
        if d == Dir.UP:
            return r + 1
        if d == Dir.DOWN:
            return state.rows - r
        if d == Dir.LEFT:
            return c + 1
        return state.cols - c

    def _decide_enemy_crash(self, state: SnakeState) -> SnakeAction:
        """朝最近的 SOLID 目标前进（不回头、不避障），用于「冤家路窄」。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        cur_dir = int(state.direction)
        best_dir: int | None = None
        best_d = 10 ** 9
        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                continue
            cell = int(grid[nr][nc])
            if cell == int(Cell.SOLID):
                return SnakeAction(turn_to=None if d == cur_dir else d, reason='enemy_adjacent')
            if cell == int(Cell.PLAYER) and (nr, nc) != state.player_body[-1]:
                continue
            dist = self._bfs_distance(grid, rows, cols, (nr, nc), None, target_cell=int(Cell.SOLID))
            if dist is not None and dist < best_d:
                best_d = dist
                best_dir = d
        if best_dir is None:
            return SnakeAction(reason='no_enemy')
        return SnakeAction(turn_to=None if best_dir == cur_dir else best_dir, reason='enemy_hunt')

    # ------------------------------------------------------------ 图搜索工具
    @staticmethod
    def _count_free(grid: list[list[int]], rows: int, cols: int) -> int:
        cnt = 0
        for r in range(rows):
            row = grid[r]
            for c in range(cols):
                if _passable(int(row[c])):
                    cnt += 1
        return max(1, cnt)

    def _flood_fill(self, grid: list[list[int]], rows: int, cols: int, sr: int, sc: int) -> int:
        """从 (sr, sc) 出发可达的「可通行格」数量（起点本身可通行才算）。"""
        if not _in_bounds(rows, cols, sr, sc):
            return 0
        start_cell = int(grid[sr][sc])
        if start_cell == int(Cell.SOLID):
            return 0
        visited = [[False] * cols for _ in range(rows)]
        dq: deque[tuple[int, int]] = deque()
        visited[sr][sc] = True
        dq.append((sr, sc))
        cnt = 0
        while dq:
            r, c = dq.popleft()
            cnt += 1
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or visited[nr][nc]:
                    continue
                cell = int(grid[nr][nc])
                if cell == int(Cell.SOLID):
                    continue
                if cell == int(Cell.PLAYER) and not (nr == sr and nc == sc):
                    # 己身（包括起点之外的蛇身）视为障碍
                    continue
                visited[nr][nc] = True
                dq.append((nr, nc))
        return cnt

    def _bfs_distance(
        self,
        grid: list[list[int]],
        rows: int,
        cols: int,
        start: tuple[int, int],
        goal: tuple[int, int] | None,
        target_cell: int | None = None,
    ) -> int | None:
        """BFS 最短路长度（可走 EMPTY/FOOD/POWER，其余视为障碍）。"""
        if goal is not None and start == goal:
            return 0
        sr, sc = start
        if not _in_bounds(rows, cols, sr, sc):
            return None
        visited = [[False] * cols for _ in range(rows)]
        dq: deque[tuple[int, int, int]] = deque()
        visited[sr][sc] = True
        dq.append((sr, sc, 0))
        while dq:
            r, c, d = dq.popleft()
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or visited[nr][nc]:
                    continue
                cell = int(grid[nr][nc])
                if goal is not None and (nr, nc) == goal:
                    return d + 1
                if target_cell is not None and cell == target_cell:
                    return d + 1
                if cell == int(Cell.SOLID) or cell == int(Cell.PLAYER):
                    # 允许穿过（蛇身会移动），不推广
                    continue
                visited[nr][nc] = True
                dq.append((nr, nc, d + 1))
        return None

    def _bfs_dist_map(
        self,
        grid: list[list[int]],
        rows: int,
        cols: int,
        goal: tuple[int, int],
    ) -> list[list[int]]:
        """从目标出发的反向 BFS 距离图（不可达为 -1）。"""
        dist = [[-1] * cols for _ in range(rows)]
        gr, gc = goal
        if not _in_bounds(rows, cols, gr, gc):
            return dist
        dist[gr][gc] = 0
        dq: deque[tuple[int, int]] = deque([(gr, gc)])
        while dq:
            r, c = dq.popleft()
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or dist[nr][nc] != -1:
                    continue
                cell = int(grid[nr][nc])
                if cell == int(Cell.SOLID):
                    continue
                dist[nr][nc] = dist[r][c] + 1
                dq.append((nr, nc))
        return dist