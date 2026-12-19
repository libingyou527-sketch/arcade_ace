"""噬魂犬3 策略算法（0.3.5 重写：BFS 路径规划 + 头顶掉落优先躲避 + 裂纹斯巴达 5 连击）。

决策管线（decide，固定优先级）：
  1. 激光列 → 下蹲；踩到地刺 → 立刻离开；
  2. 记账清理（斯巴达连击 / 距离层 / 无敌块黑名单）；
  3. 卡死检测：同一格停滞 STUCK_FRAMES 帧 → 清空黑名单并强制破局；
  4. 不稳定帧（方块下落动画）：斯巴达连击 > 头顶威胁躲避 > 继续向下挖/落 > 续行 > 抬头吸；
  5. 稳定帧：
     ★ 头顶掉落响应：先「躲」（横移到没有悬空威胁的列，走/挖都算）；
        躲不了（左右都堵死）再「闪」（向下闪一格 → 跳）
     → 斯巴达连击续击（空隙 ≥2 格时连击优先，空隙 ≤1 立刻躲）
     → 下方可走自然下落 → 能量告急/石榴 profile 走石榴 BFS
     → ★ BFS 路径规划 → 兜底（抬头吸碎 / 跳）

BFS 路径规划（_reach_map）：把格子建成带权图
  - 走：1；软块：1（同色大块有少量折扣）；斯巴达：5（已打过的按剩余次数）；
    窗口内的距离层：1；
  - 硬块 / 地刺 / 无敌块 / 窗口外距离层 / 已拉黑格：不可通行。
从狗所在格做最短路，目标 = 能到达的「最深行」，返回路径第一步动作。
「换列 / 侧挖 / 提前变道」全部由全图最短路统一给出，不再靠局部打分：
有路必走、不原地打转；实在没有更深的落点时才退而求其次挖同行的块找路。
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
    SPARTAN = 5     # 需连续吸取 5 次（打 4 下后宝石消失成裂纹块，仍然要认成斯巴达块）
    HARD = 6        # 不可破坏
    POMEGRANATE = 7 # 艳色石榴
    DOG = 8
    OTHER = 9       # 其他道具/未知
    LAYER = 10      # 距离层/石块（百米间隔）：攻击一次解锁/击碎；窗口外是无敌块
    SPIKE = 11      # 地刺/陷阱：可视面积小（底色占比介于背景与方块之间），踩上去掉血，永不踏入


class Facing(IntEnum):
    NONE = 0
    LEFT = 1
    RIGHT = 2
    DOWN = 3
    UP = 4


SOFT_BLOCKS = (HoundCell.BLOCK_RED, HoundCell.BLOCK_BLUE, HoundCell.BLOCK_PURPLE, HoundCell.BLOCK_WHITE)
ALL_BLOCKS = SOFT_BLOCKS + (HoundCell.SPARTAN, HoundCell.HARD, HoundCell.LAYER)

PROFILES: tuple[str, ...] = ('depth', 'pomegranate', 'safe')
SPARTAN_HITS_TO_BREAK = 5
LAYER_MAX_ATTEMPTS = 2  # 距离层/暗蓝花纹块攻击尝试上限：2 次仍未消失视为不可破坏，绕路
# 距离层只在「百层整」附近出现（depth 100/200/…）：其它位置的同类花纹块是不可破坏的无敌块
# （真机深度 116 那局脚下整排 L 就是无敌块），直接绕开而不是去打。
LAYER_DEPTH_WINDOW = 3
# 同一格连挖这么多次仍不消失 → 判为无敌块，永久绕开（覆盖视觉把无敌块看成普通块的漏判）。
# 取 6 而不是 4：斯巴达块要 5 下才碎，硬块在高深度也需要多下，4 下就拉黑会把正常通路一起拉黑。
INVINCIBLE_DIG_LIMIT = 6
# 同一格连续这么多帧没走动 → 判定卡住，清空所有「打不动」黑名单并强制破局
STUCK_FRAMES = 22
# 头顶悬空块的空隙 ≤ 这个值时，连斯巴达连击也要先躲（砸下来就是掉血，连击可以之后重打）
OVERHEAD_URGENT_GAP = 1


def is_soft(cell: int) -> bool:
    return cell in SOFT_BLOCKS


def is_layer(cell: int) -> bool:
    return int(cell) == int(HoundCell.LAYER)


def is_diggable_once(cell: int) -> bool:
    return is_soft(cell) or is_layer(cell)


def is_block(cell: int) -> bool:
    return cell in ALL_BLOCKS


def is_walkable(cell: int) -> bool:
    return cell in (HoundCell.EMPTY, HoundCell.POMEGRANATE, HoundCell.OTHER)


def is_spike(cell: int) -> bool:
    """地刺/陷阱：不可落入、不可挖，踩上要立刻离开。"""
    return int(cell) == int(HoundCell.SPIKE)


def grid_hard_ratio(grid: list[list[int]]) -> float:
    """盘面里 HARD（不可识别占格）的比例：结算/遮罩画面会让整个盘面几乎全变成 HARD。"""
    total = 0
    hard = 0
    for row in grid:
        for cell in row:
            total += 1
            if int(cell) == int(HoundCell.HARD):
                hard += 1
    return (hard / total) if total > 0 else 0.0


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
    idle_seconds: float = 0.0   # 狗停滞在同一格的时间（操作层统计），用于强制脱困


@dataclass
class HoundsAction:
    """策略输出：动作种类 + 原因说明。"""

    kind: str = 'wait'   # wait / move_left / move_right / drop / dig_down / dig_left / dig_right / dig_up / jump / crouch
    reason: str = ''


class HoundsBrain:
    """噬魂犬3 规则 + BFS 路径规划策略。"""

    def __init__(self, profile: str = 'depth', energy_warn_seconds: float = 18.0, avoid_laser: bool = True) -> None:
        self.profile: str = profile if profile in PROFILES else 'depth'
        self.energy_warn_seconds: float = float(energy_warn_seconds)
        self.avoid_laser: bool = bool(avoid_laser)
        # 斯巴达块连续吸取记账：位置 -> 已吸取次数
        self._spartan_pos: tuple[int, int] | None = None
        self._spartan_hits: int = 0
        self._spartan_clear_frames: int = 0   # 连续多少帧把斯巴达格读成「可走」（防裂纹误判清零连击）
        self._spartan_over_frames: int = 0    # 打满 5 下后连续多少帧仍见块（防视觉延迟把刚打穿的块拉黑）
        # 距离层/石块记账：同一格最多尝试 LAYER_MAX_ATTEMPTS 次，仍未消失则视为不可破坏
        self._layer_pos: tuple[int, int] | None = None
        self._layer_hits: int = 0
        # 同一格最多尝试 LAYER_MAX_ATTEMPTS 次仍不消失 → 加入集合按不可破坏处理（跨列持久记忆）
        self._blocked_layers: set[tuple[int, int]] = set()
        # 横向换列方向记忆（-1 左 / +1 右），防止在相邻两列之间来回抖动
        self._prev_move_dir: int = 0
        # 打满 5 下仍不消失的「伪斯巴达」（其实是硬块）拉黑，避免无限连击
        self._exhausted: set[tuple[int, int]] = set()
        # 通用「无敌块」判定：同一格连挖多次不消失 → 永不攻击
        self._dig_pos: tuple[int, int] | None = None
        self._dig_hits: int = 0
        self._invincible: set[tuple[int, int]] = set()
        # 不稳定帧续行记忆：方块下落动画期间也要保持推进，不能原地干等挨砸
        self._resume_action: HoundsAction | None = None
        # 卡住检测：同一格连续多少帧没位移 / 破局方向
        self._last_dog_cell: tuple[int, int] | None = None
        self._stuck_frames: int = 0
        self._breakout_flip: int = 0

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: HoundsState) -> HoundsAction:
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return HoundsAction('wait', 'unstable' if not state.stable else 'no_dog')
        r, c = state.dog_pos
        if not (0 <= r < rows and 0 <= c < cols):
            return HoundsAction('wait', 'dog_out_of_grid')

        # 激光规避：狗在激光列内 → 下蹲（安全且不破坏地形）
        if self.avoid_laser and state.laser_cols and c in set(state.laser_cols):
            return HoundsAction('crouch', 'laser')

        # 已经站在地刺上了：先离开（掉血是持续的），优先横移到空格/可挖块，其次跳
        if is_spike(int(grid[r][c])):
            escape = self._leave_spike(state, r, c)
            if escape is not None:
                self._remember_lateral(escape)
                return escape

        # 记账清账（必须在读 _spartan_pos / _layer_pos / _invincible 之前做）
        self._reset_stale_tracking(rows, cols, grid, r, c)

        # 卡住检测：同一格连续 STUCK_FRAMES 帧没有任何位移 → 之前记的「打不动」很可能是误判
        # （视觉把普通块看成硬块、或斯巴达没打满），清空黑名单并强制破局，别在原地打转。
        # 注意：正在连续挖掘（dig_down/dig_up/dig_left/dig_right）不算卡死——原地连击斯巴达 5 下
        # 本来就要 0.5s+，旧版 22 帧就 breakout 会把第 3~5 下拦腰截断（真机「打两下不打了」）。
        if state.dog_pos == self._last_dog_cell:
            actively_digging = (self._resume_action is not None
                                and self._resume_action.kind.startswith('dig'))
            if actively_digging:
                self._stuck_frames = 0
            else:
                self._stuck_frames += 1
        else:
            self._last_dog_cell = state.dog_pos
            self._stuck_frames = 0
        if self._stuck_frames >= STUCK_FRAMES:
            self._stuck_frames = 0
            self._invincible.clear()
            self._exhausted.clear()
            self._blocked_layers.clear()
            self._dig_hits = 0
            self._reset_spartan()
            self._reset_layer()
            breakout = self._breakout_move(state, r, c)
            if breakout is not None:
                self._remember_lateral(breakout)
                return breakout

        if not state.stable:
            return self._decide_unstable(state, r, c)

        below_type = self._cell_type(grid, rows, cols, r + 1, c)
        combo = self._spartan_combo_action(state, r, c)

        # ★ 头顶掉落响应（最高战术优先级，稳定帧里第一个看）：
        #   先「躲」——横移到没有悬空威胁的列（走进去 / 侧挖进去都算）；
        #   躲不了再「闪」——向下闪一格（drop / dig_down）→ 跳。
        #   正在打斯巴达 5 连击、且落块还有 2 格以上距离时，连击优先（中途撤了连击清零白打）；
        #   空隙 ≤1 格就是马上砸到，连击也得先让路。
        threat = self._overhead_threat(state, r, c)
        if threat is not None and (combo is None or threat[0] <= OVERHEAD_URGENT_GAP):
            resp = self._respond_overhead(state, r, c, threat)
            if resp is not None:
                self._remember_lateral(resp)
                return resp

        # 斯巴达连击续击（仅次于激光/地刺/立刻落石）：连击一旦开始就必须一口气打满 5 下
        if combo is not None:
            self._prev_move_dir = 0
            return combo

        # 悬空/下方已挖空：自然下落；操作层会周期点「下」加速下落并触发下落攻击
        if r + 1 < rows and is_walkable(int(below_type)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'falling')

        # 能量见底 / 石榴 profile：先 BFS 去最近石榴
        energy_critical = (state.energy is not None
                           and state.energy <= self.energy_warn_seconds * 0.5
                           and self.profile != 'pomegranate')
        want_pomegranate = (self.profile == 'pomegranate') or (
            state.energy is not None and state.energy <= self.energy_warn_seconds
        )
        if want_pomegranate:
            step = self._plan_to_pomegranate(
                state, max_depth=4 if energy_critical else (12 if self.profile == 'pomegranate' else 8))
            if step is not None and step.kind != 'wait':
                self._remember_lateral(step)
                return step
            if (energy_critical and r + 1 < rows and is_soft(int(below_type))
                    and (r + 1, c) not in self._invincible):
                # 近处没有石榴：就地吃软块回能量，比横跳去抢远处石榴稳（每挖一块都回能量）
                self._prev_move_dir = 0
                return HoundsAction('dig_down', 'energy_dig')

        # 停滞在「上空全开」的列（没有块当盾，天花板新掉块直达）→ 先挪到有盖的列
        if (state.idle_seconds >= 1.2 and self._open_overhead(grid, r, c)
                and not (energy_critical and is_soft(int(below_type)))):
            dodge = self._respond_overhead(state, r, c, None)
            if dodge is not None and dodge.kind in ('move_left', 'move_right', 'dig_left', 'dig_right'):
                self._remember_lateral(dodge)
                return dodge

        # ★ BFS 路径规划：最深可达行 → 路径第一步（无更深落点时退而求其次挖同行的块）
        step = self._plan_next_step(state)
        if step is not None:
            self._remember_lateral(step)
            return step

        # 兜底：无路可下 → 抬头吸碎头顶可挖块 / 跳一下换节奏
        return self._fallback_action(state, r, c)

    # ------------------------------------------------------------ 不稳定帧
    def _decide_unstable(self, state: HoundsState, r: int, c: int) -> HoundsAction:
        """方块下落动画期间：绝不原地干等（会被天花板掉块连续砸中），保持推进。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)

        # 1) 斯巴达连击绝不能空拍（规则是「连续吸取 5 次」，空一拍就清零）
        combo = self._spartan_combo_action(state, r, c)
        if combo is not None:
            self._prev_move_dir = 0
            return HoundsAction(combo.kind, 'unstable_spartan')
        if (r + 1 < rows and int(below) == int(HoundCell.SPARTAN)
                and (r + 1, c) not in self._exhausted and (r + 1, c) not in self._invincible):
            self._prev_move_dir = 0
            self._spartan_hit_count(r + 1, c)
            return HoundsAction('dig_down', 'unstable_spartan')

        # 2) 头顶正有块砸下来：不稳定帧里先躲（能横移就横移、能向下闪就闪）
        threat = self._overhead_threat(state, r, c)
        if threat is not None and (combo is None or threat[0] <= OVERHEAD_URGENT_GAP):
            resp = self._respond_overhead(state, r, c, threat)
            if resp is not None and resp.kind != 'wait':
                self._remember_lateral(resp)
                return resp

        # 3) 继续向下推进：下方可挖（软块/斯巴达/窗口内距离层）→ 挖；可走 → 落
        if r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
            return HoundsAction('dig_down', 'unstable_dig')
        if r + 1 < rows and is_walkable(int(below)):
            return HoundsAction('drop', 'unstable_drop')

        # 4) 续行：沿用上一个已执行过的横移/侧挖（目标还成立才续）
        ra = self._resume_action
        if ra is not None and ra.kind in ('move_left', 'move_right', 'dig_left', 'dig_right'):
            nc = c - 1 if ra.kind in ('move_left', 'dig_left') else c + 1
            if 0 <= nc < cols:
                side_cell = int(grid[r][nc])
                side_ok = is_walkable(side_cell) or self._dig_cost(state, (r, nc), side_cell) > 0
                if side_ok:
                    return HoundsAction(ra.kind, 'unstable_move')

        # 5) 下落动画期间连「下 / 横」都不通：先吸碎头顶那块（只吸真能挖穿的，无敌块不管）
        if r - 1 >= 0:
            above = int(grid[r - 1][c])
            if self._dig_cost(state, (r - 1, c), above) > 0:
                self._prev_move_dir = 0
                return HoundsAction('dig_up', 'unstable_dig_up')
        return HoundsAction('wait', 'unstable_blocked')

    # ------------------------------------------------------------ 头顶掉落
    def _overhead_threat(self, state: HoundsState, r: int, c: int) -> tuple[int, int] | None:
        """狗所在列正上方是否有「悬空可掉落块」：返回 (gap, cell)；无威胁返回 None。

        gap = 狗与上方最近实体块之间的空格数（≥1 才会掉下来砸狗）。可掉落块 = 软块 / 斯巴达块
        （硬块、距离层、无敌块不会掉落；宝石/花纹块不算）。
        """
        gap, cell = self._gap_above(state.grid, r, c)
        if gap >= 1 and (is_soft(cell) or int(cell) == int(HoundCell.SPARTAN)):
            return gap, cell
        return None

    def _respond_overhead(self, state: HoundsState, r: int, c: int,
                          threat: tuple[int, int] | None) -> HoundsAction | None:
        """头顶落块响应：① 先横向「躲」；② 躲不了（左右都无路）再「闪」。

        threat=None 表示「没有悬空块、只是上空全开想找个有盖的列」（停滞兜底调用）。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        gap = threat[0] if threat is not None else 3
        best: tuple[float, HoundsAction] | None = None
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            # 目标列自己也得安全：上方不能同样悬着可掉落块
            tgap, tcell = self._gap_above(grid, r, nc)
            if tgap >= 1 and (is_soft(tcell) or int(tcell) == int(HoundCell.SPARTAN)):
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell):
                score = 3.0
                act = HoundsAction(move_name, 'dodge_drop')
            else:
                cost = self._dig_cost(state, (r, nc), cell)
                if cost <= 0:
                    continue
                # 空隙太小（gap≤1，马上砸到）来不及慢慢挖：只认「一下就能破」的软块/真距离层
                if gap <= 1 and cost > 1:
                    continue
                score = 2.4 - 0.2 * (cost - 1.0)
                act = HoundsAction(dig_name, 'dodge_drop')
            if not self._open_overhead(grid, r, nc):
                # 上方有块压着 = 有盾：天花板掉块先砸那块，自己更安全
                hard_cover = any(int(grid[rr][nc]) == int(HoundCell.HARD) for rr in range(0, r))
                score += 1.8 if hard_cover else 0.9
            if self._prev_move_dir == step:
                score += 0.35
            elif self._prev_move_dir == -step:
                score -= 0.6
            if best is None or score > best[0]:
                best = (score, act)
        if best is not None:
            return best[1]
        if threat is None:
            return None
        # ② 躲不了（左右都堵死/无路可走）→「闪」：向下闪一格 → 跳
        return self._flash_escape(state, r, c)

    def _flash_escape(self, state: HoundsState, r: int, c: int) -> HoundsAction:
        """横向无路可躲时的「闪」：先向下闪一格（空就落、块就挖），都不行就跳。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if r + 1 < rows and is_walkable(int(below)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'flash_down')
        if r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
            self._prev_move_dir = 0
            return HoundsAction('dig_down', 'flash_down')
        self._prev_move_dir = 0
        return HoundsAction('jump', 'flash_jump')

    # ------------------------------------------------------------ BFS 路径规划
    def _dig_cost(self, state: HoundsState, pos: tuple[int, int], cell: int) -> float:
        """破坏该格需要的攻击次数；0 = 不可破坏/不可通行（硬块、地刺、无敌块、已拉黑）。

        软块带「同色连通块」少许折扣：连成一片的同色块挖掉收益更高（连锁消除），同分时优先选它。
        """
        if pos in self._invincible:
            return 0.0
        cell = int(cell)
        if is_soft(cell):
            cluster = self._cluster_size(state.grid, state.rows, state.cols, pos[0], pos[1])
            return max(0.40, 1.0 - 0.15 * max(0, min(cluster, 5) - 1))
        if cell == int(HoundCell.SPARTAN):
            if pos in self._exhausted:
                return 0.0
            if self._spartan_pos == pos and 0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK:
                return float(SPARTAN_HITS_TO_BREAK - self._spartan_hits)
            return float(SPARTAN_HITS_TO_BREAK)
        if is_layer(cell):
            if not self._layer_attackable(pos, cell, state.depth):
                return 0.0
            if self._layer_pos == pos and self._layer_hits >= LAYER_MAX_ATTEMPTS:
                return 0.0
            return 1.0
        return 0.0

    def _edges(self, state: HoundsState, r: int, c: int) -> list[tuple[int, int, str, float]]:
        """从 (r,c) 出发的一步动作边：(nr, nc, action_kind, 代价)。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        edges: list[tuple[int, int, str, float]] = []
        for step, act_move, act_dig in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell):
                edges.append((r, nc, act_move, 1.0))
            else:
                cost = self._dig_cost(state, (r, nc), cell)
                if cost > 0:
                    edges.append((r, nc, act_dig, cost))
        if r + 1 < rows:
            cell = int(grid[r + 1][c])
            if is_walkable(cell):
                edges.append((r + 1, c, 'drop', 1.0))
            else:
                cost = self._dig_cost(state, (r + 1, c), cell)
                if cost > 0:
                    edges.append((r + 1, c, 'dig_down', cost))
        return edges

    def _reach_map(self, state: HoundsState) -> dict[tuple[int, int], tuple[float, str]]:
        """带权最短路（格子数 ≤ 63，SPFA 足够）：{(r,c): (最小代价, 从起点到这里的第一个动作)}。"""
        start = state.dog_pos
        if start is None:
            return {}
        best: dict[tuple[int, int], tuple[float, str]] = {start: (0.0, '')}
        dq: deque[tuple[int, int]] = deque([start])
        while dq:
            cur = dq.popleft()
            base, first = best[cur]
            for nr, nc, act, cost in self._edges(state, cur[0], cur[1]):
                tot = base + cost
                old = best.get((nr, nc))
                if old is None or tot < old[0] - 1e-9:
                    best[(nr, nc)] = (tot, first or act)
                    dq.append((nr, nc))
        return best

    def _plan_next_step(self, state: HoundsState) -> HoundsAction | None:
        """BFS 路径规划：选「能到达的最深行」为目标，返回路径第一步动作。

        没有更深落点时，退一步选「同行可挖推进」（挖掉挡路的块本身也是进度：
        消块涨分、可能打开新通路），不至于原地干等。
        """
        if state.dog_pos is None:
            return None
        sy, sx = state.dog_pos
        cols = state.cols
        reach = self._reach_map(state)
        center = (cols - 1) / 2.0
        best_score: float | None = None
        best_first: str = ''
        for (r, c), (cost, first) in reach.items():
            if not first:
                continue
            if r > sy:
                score = 1000.0 + (r - sy) * 100.0 - cost * 0.6
            elif first.startswith('dig'):
                # 同行的「可挖推进」：破块本身也是进度（消块加分 + 可能打通新路）
                score = 100.0 - cost * 0.6
            else:
                continue
            score -= abs(c - center) * 0.05
            if (first in ('move_left', 'dig_left') and self._prev_move_dir == 1) or (
                    first in ('move_right', 'dig_right') and self._prev_move_dir == -1):
                score -= 0.2
            if best_score is None or score > best_score:
                best_score = score
                best_first = first
        if not best_first:
            return None
        return self._action_for_step(state, best_first)

    def _action_for_step(self, state: HoundsState, first: str) -> HoundsAction | None:
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return None
        r, c = state.dog_pos
        if first == 'move_left':
            return HoundsAction('move_left', f'switch_col_{c - 1}')
        if first == 'move_right':
            return HoundsAction('move_right', f'switch_col_{c + 1}')
        if first == 'drop':
            return HoundsAction('drop', 'falling')
        if first == 'dig_down':
            cell = int(self._cell_type(grid, rows, cols, r + 1, c))
            if cell == int(HoundCell.SPARTAN):
                hits = self._spartan_hit_count(r + 1, c)
                return HoundsAction('dig_down',
                                    'break_spartan' if hits + 1 >= SPARTAN_HITS_TO_BREAK else 'hit_spartan')
            if is_layer(cell):
                return HoundsAction('dig_down', 'unlock_layer')
            return HoundsAction('dig_down', 'dig_soft')
        if first in ('dig_left', 'dig_right'):
            nc = c - 1 if first == 'dig_left' else c + 1
            cell = int(self._cell_type(grid, rows, cols, r, nc))
            if cell == int(HoundCell.SPARTAN):
                return HoundsAction(first, f'dig_spartan_{nc}')
            return HoundsAction(first, f'dig_col_{nc}')
        return None

    def _fallback_action(self, state: HoundsState, r: int, c: int) -> HoundsAction:
        """BFS 也找不到可下探/可推进的目标：抬头吸碎可挖块，再不行就跳一下换节奏。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        above = self._cell_type(grid, rows, cols, r - 1, c)
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), above) > 0:
            self._prev_move_dir = 0
            if int(above) == int(HoundCell.SPARTAN):
                return HoundsAction('dig_up', 'eat_upward')
            return HoundsAction('dig_up', 'clear_above')
        self._prev_move_dir = 0
        return HoundsAction('jump', 'stuck_jump')

    # ------------------------------------------------------------ 斯巴达连击
    def _spartan_combo_action(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """正在进行的斯巴达 5 连击：目标仍是相邻格且有未打完的次数 → 继续打。"""
        sp = self._spartan_pos
        if sp is None or sp in self._exhausted:
            return None
        if not (0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK):
            return None
        dr, dc = sp[0] - r, sp[1] - c
        if abs(dr) + abs(dc) != 1:
            return None
        if dr == 1:
            kind = 'dig_down'
        elif dr == -1:
            kind = 'dig_up'
        elif dc == -1:
            kind = 'dig_left'
        else:
            kind = 'dig_right'
        reason = 'break_spartan' if self._spartan_hits + 1 >= SPARTAN_HITS_TO_BREAK else 'hit_spartan'
        return HoundsAction(kind, reason)

    # ------------------------------------------------------------ 地刺脱离
    def _leave_spike(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """踩到地刺：立刻横移到可走/可挖的相邻格，都不行就向上吸或跳。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        options: list[tuple[float, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell):
                options.append((2.0, HoundsAction(move_name, 'spike_escape')))
            elif self._dig_cost(state, (r, nc), cell) > 0:
                options.append((1.4, HoundsAction(dig_name, 'spike_escape_dig')))
        if options:
            options.sort(key=lambda item: item[0], reverse=True)
            return options[0][1]
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), int(grid[r - 1][c])) > 0:
            return HoundsAction('dig_up', 'spike_escape_up')
        return HoundsAction('jump', 'spike_escape_jump')

    # ------------------------------------------------------------ 记账
    def note_action(self, action: HoundsAction) -> None:
        """操作层记录「已实际发出」的动作：不稳定帧用它续行，避免原地干等挨砸。"""
        if action.kind != 'wait':
            self._resume_action = action

    @staticmethod
    def _layer_window_ok(depth: int) -> bool:
        """距离层只在「百层整」附近出现；其它位置同花纹块是无敌块，不能打。"""
        try:
            d = int(depth or 0)
        except (TypeError, ValueError):
            return True
        if d <= 0:
            return True   # 深度未知（开局/OCR 未读到）：保守允许，仍受 2 次尝试上限保护
        m = d % 100
        return m <= LAYER_DEPTH_WINDOW or m >= 100 - LAYER_DEPTH_WINDOW

    def _layer_attackable(self, pos: tuple[int, int], cell: int, depth: int) -> bool:
        """这一格的距离层块是不是「真的能打穿解锁」（百层整窗口内、没被拉黑、没判死）。"""
        if not is_layer(int(cell)):
            return False
        return (self._layer_window_ok(depth)
                and pos not in self._blocked_layers
                and pos not in self._invincible)

    def _reset_stale_tracking(self, rows: int, cols: int, grid: list[list[int]],
                              dog_r: int, dog_c: int) -> None:
        # 斯巴达：只有「已打穿（变空/可走）」或「已经离得很远（>2 格）」才清零，
        # 视觉把它看成普通块/硬块时不清零（否则永远打不满 5 下）。
        # 邻接放宽到 2：旧版 ≤1 在「连击中途侧移一格躲落石 → 回来」时会把打了一半的连击清掉。
        if self._spartan_pos is not None:
            sr, sc = self._spartan_pos
            tgt = self._cell_type(grid, rows, cols, sr, sc)
            adjacent = abs(sr - dog_r) + abs(sc - dog_c) <= 2
            if is_walkable(tgt):
                # 受击后的斯巴达块龟裂变暗，视觉偶尔会把它误读成空格：连续 2 帧判空才信它真碎了。
                # 旧版一帧判空就 _reset_spartan → 连击记账清零 → 下一帧重头打（永远打不满 5 下）。
                self._spartan_clear_frames += 1
                if self._spartan_clear_frames >= 2 or not adjacent:
                    self._reset_spartan()
            elif not adjacent:
                self._reset_spartan()
            elif self._spartan_hits >= SPARTAN_HITS_TO_BREAK:
                # 打满 5 下仍未打穿：多半是硬块被误判，拉黑不再纠缠；
                # 但视觉有 1~2 帧延迟，连续 2 帧都还是块才拉黑（否则刚打穿的块会被当死路绕开）
                self._spartan_over_frames += 1
                if self._spartan_over_frames >= 2 or not adjacent:
                    self._exhausted.add((sr, sc))
                    self._reset_spartan()
            else:
                self._spartan_clear_frames = 0
                self._spartan_over_frames = 0
        # 距离层：2 次攻击仍未消失 → 视为不可破坏（拉黑），换路
        if self._layer_pos is not None:
            if self._cell_type(grid, rows, cols, *self._layer_pos) != int(HoundCell.LAYER):
                self._reset_layer()
            elif self._layer_hits >= LAYER_MAX_ATTEMPTS:
                self._blocked_layers.add(self._layer_pos)
                self._reset_layer()
        # 通用无敌块记账：同一格连挖多下不消失 → 拉黑，永不攻击
        if self._dig_pos is not None:
            if is_walkable(self._cell_type(grid, rows, cols, *self._dig_pos)):
                self._dig_pos = None
                self._dig_hits = 0
            elif self._dig_hits >= INVINCIBLE_DIG_LIMIT:
                self._invincible.add(self._dig_pos)
                self._dig_pos = None
                self._dig_hits = 0
        if self._invincible:
            self._invincible = {
                pos for pos in self._invincible
                if not is_walkable(self._cell_type(grid, rows, cols, *pos))
            }
        if self._blocked_layers:
            self._blocked_layers = {
                pos for pos in self._blocked_layers
                if self._cell_type(grid, rows, cols, *pos) == int(HoundCell.LAYER)
            }

    def _remember_lateral(self, action: HoundsAction) -> None:
        if action.kind in ('move_left', 'dig_left'):
            self._prev_move_dir = -1
        elif action.kind in ('move_right', 'dig_right'):
            self._prev_move_dir = 1
        elif action.kind in ('dig_down', 'dig_up', 'drop'):
            self._prev_move_dir = 0

    def _spartan_hit_count(self, r: int, c: int) -> int:
        if self._spartan_pos == (r, c):
            return self._spartan_hits
        self._spartan_pos = (r, c)
        self._spartan_hits = 0
        return 0

    def _reset_spartan(self) -> None:
        self._spartan_pos = None
        self._spartan_hits = 0
        self._spartan_clear_frames = 0
        self._spartan_over_frames = 0

    def _layer_hit_count(self, r: int, c: int) -> int:
        if self._layer_pos == (r, c):
            return self._layer_hits
        self._layer_pos = (r, c)
        self._layer_hits = 0
        return 0

    def _reset_layer(self) -> None:
        self._layer_pos = None
        self._layer_hits = 0

    def note_dig_executed(self, r: int, c: int, cell_type: int | None = None) -> None:
        """操作层在「确实发出了一次 dig」后调用，累计斯巴达块/距离层连续攻击次数。

        cell_type 省略时按旧测试语义视为斯巴达块；操作层应传入目标格真实类型，
        避免对普通软块/侧挖的计数污染斯巴达与距离层记账。
        """
        if cell_type is None:
            cell_type = int(HoundCell.SPARTAN)
        if int(cell_type) == int(HoundCell.SPARTAN):
            if self._spartan_pos == (r, c):
                self._spartan_hits += 1
            else:
                self._spartan_pos = (r, c)
                self._spartan_hits = 1
        elif (self._spartan_pos == (r, c) and self._spartan_hits > 0
              and int(cell_type) not in (int(HoundCell.EMPTY), int(HoundCell.POMEGRANATE),
                                         int(HoundCell.OTHER), int(HoundCell.DOG),
                                         int(HoundCell.LAYER))):
            # 斯巴达受击后视觉常改判成普通块/硬块：仍算续击，否则永远打不满 5 下
            self._spartan_hits += 1
        elif int(cell_type) == int(HoundCell.LAYER):
            if self._layer_pos == (r, c):
                self._layer_hits += 1
            else:
                self._layer_pos = (r, c)
                self._layer_hits = 1
        elif int(cell_type) not in (int(HoundCell.EMPTY), int(HoundCell.POMEGRANATE),
                                    int(HoundCell.OTHER), int(HoundCell.DOG)):
            # 普通块/误判成普通块的无敌块：按格累计，挖不动就拉黑
            if self._dig_pos == (r, c):
                self._dig_hits += 1
            else:
                self._dig_pos = (r, c)
                self._dig_hits = 1

    # ------------------------------------------------------------ 基础判定
    @staticmethod
    def _cell_type(grid: list[list[int]], rows: int, cols: int, r: int, c: int) -> int:
        if r < 0 or r >= rows or c < 0 or c >= cols:
            return int(HoundCell.HARD)
        return int(grid[r][c])

    @staticmethod
    def _has_hanging_block(grid: list[list[int]], r: int, c: int) -> bool:
        """头顶 3 格内是否存在可下落砸伤狗的普通灵魂块（固定花纹/石块不会掉落）。"""
        for rr in range(max(0, r - 3), r):
            if is_soft(int(grid[rr][c])):
                return True
        return False

    @staticmethod
    def _open_overhead(grid: list[list[int]], r: int, c: int) -> bool:
        """本列狗上方是否一路全空：全空 = 天花板新掉下来的块会直接砸到这一列。"""
        for rr in range(0, r):
            if not is_walkable(int(grid[rr][c])):
                return False
        return True

    def _breakout_move(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """破局：黑名单已清空，按「下 → 侧 → 上 → 跳」硬推一步（地刺 / 窗口外无敌块仍是墙）。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if r + 1 < rows and is_walkable(int(below)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'breakout_drop')
        if r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
            self._prev_move_dir = 0
            return HoundsAction('dig_down', 'breakout_dig')
        self._breakout_flip = 1 - self._breakout_flip
        step = 1 if self._breakout_flip == 0 else -1
        for _ in range(2):
            nc = c + step
            if 0 <= nc < cols:
                cell = int(grid[r][nc])
                if self._dig_cost(state, (r, nc), cell) > 0:
                    self._prev_move_dir = step
                    return HoundsAction('dig_right' if step > 0 else 'dig_left', 'breakout_side')
            step = -step
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), int(grid[r - 1][c])) > 0:
            self._prev_move_dir = 0
            return HoundsAction('dig_up', 'breakout_up')
        return HoundsAction('jump', 'breakout_jump')

    def _gap_above(self, grid: list[list[int]], r: int, c: int) -> tuple[int, int]:
        """返回 (狗与上方最近实体块之间的空格数, 该块类型)；上方全空返回 (-1, EMPTY)。"""
        if r <= 0:
            return -1, int(HoundCell.EMPTY)
        gap = 0
        for rr in range(r - 1, -1, -1):
            cell = int(grid[rr][c])
            if is_walkable(cell):
                gap += 1
                continue
            return gap, cell
        return -1, int(HoundCell.EMPTY)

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

    # ------------------------------------------------------------ 石榴寻路
    def _plan_to_pomegranate(self, state: HoundsState, max_depth: int = 8) -> HoundsAction | None:
        """在「可走/可挖」图上 BFS 到最近的艳色石榴，返回第一步动作。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return None
        sr, sc = state.dog_pos
        prev: dict[tuple[int, int], tuple[tuple[int, int] | None, str]] = {(sr, sc): (None, '')}
        dq: deque[tuple[int, int, float]] = deque([(sr, sc, 0.0)])
        goal: tuple[int, int] | None = None
        while dq:
            r, c, d = dq.popleft()
            if d >= max_depth:
                continue
            cands: list[tuple[int, int, str, float]] = []
            if c - 1 >= 0:
                cell = int(grid[r][c - 1])
                if is_walkable(cell):
                    cands.append((r, c - 1, 'move_left', 1.0))
                else:
                    cost = self._dig_cost(state, (r, c - 1), cell)
                    if cost > 0:
                        cands.append((r, c - 1, 'dig_left', cost))
            if c + 1 < cols:
                cell = int(grid[r][c + 1])
                if is_walkable(cell):
                    cands.append((r, c + 1, 'move_right', 1.0))
                else:
                    cost = self._dig_cost(state, (r, c + 1), cell)
                    if cost > 0:
                        cands.append((r, c + 1, 'dig_right', cost))
            if r + 1 < rows:
                cell = int(grid[r + 1][c])
                if is_walkable(cell):
                    cands.append((r + 1, c, 'drop', 1.0))
                else:
                    cost = self._dig_cost(state, (r + 1, c), cell)
                    if cost > 0:
                        cands.append((r + 1, c, 'dig_down', cost))
            for nr, nc, act, cost in cands:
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
        if first_act in ('drop', 'dig_down', 'move_left', 'move_right', 'dig_left', 'dig_right'):
            return HoundsAction(first_act, 'pomegranate')
        return None