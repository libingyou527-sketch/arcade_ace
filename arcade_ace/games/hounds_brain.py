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
    LAYER = 10      # 距离层/石块（百米间隔）：攻击一次解锁/击碎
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
# 距离层只在「百层整」附近出现（depth 100/200/…）：其它位置的同类花纹块是不可破坏的无敌块，
# 直接绕开而不是去打（真机日志里出现过一直对着无敌块攻击）。
LAYER_DEPTH_WINDOW = 3
# 同一格连挖这么多次仍不消失 → 判为无敌块，永久绕开（覆盖视觉把无敌块看成普通块的漏判）。
# 取 6 而不是 4：斯巴达块要 5 下才碎，硬块在高深度也需要多下，4 下就拉黑会把正常通路一起拉黑
# （真机深度 226 那局整盘几乎全 H，狗连续 4 下打不穿就被判死路 → 卡在原地打转）。
INVINCIBLE_DIG_LIMIT = 6
# 同一格连续这么多帧没走动 → 判定卡住，清空所有「打不动」黑名单并强制破局
STUCK_FRAMES = 22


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
    """噬魂犬3 规则 + 路径规划策略。"""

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
        # 下落块攻击记账：同一威胁只打这么多下，打不碎就改横移躲
        self._falling_atk_pending: int = 0
        self._falling_atk_signature: tuple[int, int, int] | None = None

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

        # 卡住检测：同一格连续 22 帧没有任何位移 → 之前记的「打不动」很可能是误判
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
            # 不稳定 = 方块正在下落。此时原地干等最危险：天花板掉块会连续砸中不动的狗。
            # 所以保持推进：优先向下挖/自然下落，下方堵死才沿用上一步横移。
            below_u = self._cell_type(grid, rows, cols, r + 1, c)
            # 斯巴达 5 连击绝不能被打断（规则是「连续吸取 5 次」，中间空一拍游戏里就清零）：
            # 不稳定帧照样打下去——这是旧版「打两下不打了 / 被斯巴达堵住就逻辑冲突」的最大来源。
            if (self._spartan_pos == (r + 1, c) and 0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK
                    and (r + 1, c) not in self._exhausted):
                self._prev_move_dir = 0
                return HoundsAction('dig_down', 'unstable_spartan')
            if (r + 1 < rows and int(below_u) == int(HoundCell.SPARTAN)
                    and (r + 1, c) not in self._exhausted and (r + 1, c) not in self._invincible):
                self._prev_move_dir = 0
                self._spartan_hit_count(r + 1, c)
                return HoundsAction('dig_down', 'unstable_spartan')
            # 只挖软块 / 百层整窗口内的距离层：窗口外的同花纹块是不可破坏的无敌块（不会掉、打不动）
            if (r + 1 < rows
                    and (is_soft(int(below_u)) or self._layer_attackable((r + 1, c), int(below_u), state.depth))
                    and (r + 1, c) not in self._invincible):
                return HoundsAction('dig_down', 'unstable_dig')
            if r + 1 < rows and is_walkable(int(below_u)):
                return HoundsAction('drop', 'unstable_drop')
            ra = self._resume_action
            if ra is not None and ra.kind in ('move_left', 'move_right', 'dig_left', 'dig_right'):
                nc = c - 1 if ra.kind in ('move_left', 'dig_left') else c + 1
                if 0 <= nc < cols:
                    side_cell = int(grid[r][nc])
                    side_ok = (is_walkable(side_cell) or is_soft(side_cell)
                               or self._layer_attackable((r, nc), side_cell, state.depth))
                    if side_ok:
                        return HoundsAction(ra.kind, 'unstable_move')
            # 下落动画期间连「下 / 横」都不通：先吸碎头顶那块，总比站着被砸强（只吸真能挖穿的，无敌块不管）
            if r - 1 >= 0:
                above_u = int(grid[r - 1][c])
                above_ok = (is_soft(above_u)
                            or self._layer_attackable((r - 1, c), above_u, state.depth))
                if above_ok and (r - 1, c) not in self._invincible:
                    self._prev_move_dir = 0
                    return HoundsAction('dig_up', 'unstable_dig_up')
            return HoundsAction('wait', 'unstable_blocked')

        below_type = self._cell_type(grid, rows, cols, r + 1, c)
        self._reset_stale_tracking(rows, cols, grid, r, c)
        # 能量见底：优先就地吃能量（挖软块），不要为了躲/绕路把时间耗光
        energy_critical = (state.energy is not None
                           and state.energy <= self.energy_warn_seconds * 0.5
                           and self.profile != 'pomegranate')

        # 0) 斯巴达续击（最高优先级，仅次于激光/地刺/破局）：连击一旦开始就必须一口气打满 5 下
        #    （规则是「连续吸取」，中间空一拍或换动作游戏里就清零 → 真机「斯巴达块打两下不打了」）。
        #    0.3.3 里它在落石闪避/自然下落/石榴绕路之后，低能量绕路或视觉把裂纹块误判成可走时都会被抢走。
        #    中途也不因落石/空旷/停滞让路：真机里被打断一次就等于前功尽弃。
        tgt_pos = (r + 1, c)
        spartan_combo = (self._spartan_pos == tgt_pos
                         and 0 < self._spartan_hits < SPARTAN_HITS_TO_BREAK
                         and tgt_pos not in self._exhausted)
        if spartan_combo:
            self._prev_move_dir = 0
            if self._spartan_hits + 1 >= SPARTAN_HITS_TO_BREAK:
                return HoundsAction('dig_down', 'break_spartan')
            return HoundsAction('dig_down', 'hit_spartan')

        # 「正在处理斯巴达」= 脚下就是一块没拉黑的斯巴达（下一步就要开打；连击中的已在上面返回）
        spartan_in_progress = (
            int(below_type) == int(HoundCell.SPARTAN)
            and tgt_pos not in self._exhausted and tgt_pos not in self._invincible)

        # 顶部掉块自保（优先级仅次于激光）：头顶与方块之间有空隙 = 那块正在/即将砸下来，
        # 往下挖只会让它跟着砸，正确做法是横移出本列。
        if self._falling_threat(grid, r, c):
            dodge = self._dodge_drop(state, side_only=True)
            if dodge is not None:
                self._remember_lateral(dodge)
                return dodge

        # 天花板掉块自保：本列上方全空（没有块压着当盾）且已经停滞 → 先挪到有盖的列。
        # 但正在打斯巴达连击时不躲：中途撤退会把 5 连击打断（就是「打两下不打了」的另一种表现）。
        if (state.idle_seconds >= 1.2 and self._open_overhead(grid, r, c)
                and not spartan_in_progress
                and not (energy_critical and is_soft(int(below_type)))):
            dodge = self._dodge_drop(state)
            if dodge is not None:
                self._remember_lateral(dodge)
                return dodge

        # 悬空/下方已挖空：自然下落；操作层会周期点「下」加速下落并触发下落攻击
        if r + 1 < rows and is_walkable(int(below_type)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'falling')

        # 能量告急 / 刷石榴 profile：BFS 去最近石榴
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

        below_invincible = (r + 1, c) in self._invincible
        layer_real = self._layer_window_ok(state.depth)
        below_soft = is_soft(int(below_type)) and not below_invincible
        below_spartan = int(below_type) == int(HoundCell.SPARTAN) and not below_invincible
        below_layer = (is_layer(int(below_type)) and layer_real
                       and (r + 1, c) not in self._blocked_layers)
        blocked_layer = (is_layer(int(below_type))
                         and ((r + 1, c) in self._blocked_layers or not layer_real))
        if blocked_layer:
            # 非「百层整」位置的同类花纹块是不可破坏的无敌块：直接记死，别再去打
            self._blocked_layers.add((r + 1, c))
        below_hard = ((int(below_type) == int(HoundCell.HARD)) or (r + 1 >= rows) or blocked_layer
                      or below_invincible or is_spike(int(below_type))
                      or (below_spartan and (r + 1, c) in self._exhausted))
        hanging = self._has_hanging_block(grid, r, c)

        # 头顶刚砸下来的块也要打掉：下方是硬块/斯巴达打不动、人又已经停滞 ≥0.9s 时，
        # 干等就是被上面那块反复砸。向上吸碎它，既消威胁又能腾出上方空间。
        # 只吸「真能挖穿」的：软块，或百层整窗口内的距离层（无敌块/被拉黑的层块绝不攻击）。
        # 斯巴达连击进行中已在最前面返回，绝不会抬头（一分心连击清零，等于白打）。
        above_cell = self._cell_type(grid, rows, cols, r - 1, c)
        above_diggable = (is_soft(int(above_cell))
                          or self._layer_attackable((r - 1, c), int(above_cell), state.depth))
        if (r - 1 >= 0 and above_diggable
                and (r - 1, c) not in self._invincible
                and state.idle_seconds >= 0.9
                and (below_hard or below_spartan)
                and not spartan_combo):
            self._prev_move_dir = 0
            return HoundsAction('dig_up', 'clear_above')

        # 1) 普通灵魂块：默认一次挖穿；仅当「顺路近处石榴」或「侧边同色大块连锁明显更优」才绕一步
        if below_soft:
            if not hanging and self.profile in ('depth', 'safe'):
                near_pom = self._plan_to_pomegranate(state, max_depth=4)
                if near_pom is not None:
                    self._remember_lateral(near_pom)
                    return HoundsAction(near_pom.kind, 'pomegranate_opportunist')
            below_cluster = self._cluster_size(grid, rows, cols, r + 1, c)
            below_score = float(below_cluster) - (3.2 if hanging else 0.0)
            best_side: tuple[float, HoundsAction] | None = None
            for step, dig_name in ((-1, 'dig_left'), (1, 'dig_right')):
                nc = c + step
                if nc < 0 or nc >= cols:
                    continue
                if not is_soft(int(grid[r][nc])):
                    continue
                side_cluster = self._cluster_size(grid, rows, cols, r, nc)
                side_hang = self._has_hanging_block(grid, r, nc)
                side_score = float(side_cluster) - (1.6 if side_hang else 0.0)
                if self._prev_move_dir == -step:
                    side_score -= 0.8
                if best_side is None or side_score > best_side[0]:
                    best_side = (side_score, HoundsAction(dig_name, f'combo_col_{nc}'))
            if best_side is not None and best_side[0] >= below_score + 1.0:
                self._remember_lateral(best_side[1])
                return best_side[1]
            self._prev_move_dir = 0
            return HoundsAction('dig_down', 'dig_soft')

        # 2) 斯巴达灵魂块（坚固块）：必须连续攻击 5 次，中途不能撤——撤了连击清零等于白打。
        #    落石威胁已由顶部 `_falling_threat` 分支处理（连击且 gap≥1 才豁免），这里不再打断。
        if below_spartan and (r + 1, c) not in self._exhausted:
            hits = self._spartan_hit_count(r + 1, c)
            self._prev_move_dir = 0
            if hits + 1 >= SPARTAN_HITS_TO_BREAK:
                return HoundsAction('dig_down', 'break_spartan')
            return HoundsAction('dig_down', 'hit_spartan')

        # 3) 距离层/石块（暗蓝花纹横排）：攻击一次尝试解锁；连续 2 次不消失视为不可破坏并绕路
        if below_layer:
            layer_hits = self._layer_hit_count(r + 1, c)
            if layer_hits >= LAYER_MAX_ATTEMPTS:
                self._blocked_layers.add((r + 1, c))
                below_hard = True
            else:
                self._prev_move_dir = 0
                return HoundsAction('dig_down', 'unlock_layer')

        # 4) 不可破坏（花纹方块/砖块/尖刺/边界）或已拉黑的伪距离层
        if below_hard:
            if hanging:
                evac = self._evacuate(state)
                if evac is not None:
                    self._remember_lateral(evac)
                    return evac
            side = self._move_to_better_column(state)
            if side is not None:
                self._remember_lateral(side)
                return side
            # 头顶压着软块或斯巴达块：抬头把它吸碎（「头上有物块 → 原地 jump 死循环」的出口）
            if r - 1 >= 0 and (is_soft(int(grid[r - 1][c]))
                               or (int(grid[r - 1][c]) == int(HoundCell.SPARTAN)
                                   and (r - 1, c) not in self._exhausted
                                   and (r - 1, c) not in self._invincible)):
                self._prev_move_dir = 0
                return HoundsAction('dig_up', 'eat_upward')
            self._prev_move_dir = 0
            return HoundsAction('jump', 'stuck_jump')

        # 兜底：未知占格按不可破坏处理，绝不主动攻击
        self._prev_move_dir = 0
        return HoundsAction('wait', 'blocked')

    # ------------------------------------------------------------ 候选动作评估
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
            elif is_soft(cell) or self._layer_attackable((r, nc), cell, state.depth):
                options.append((1.4, HoundsAction(dig_name, 'spike_escape_dig')))
        if options:
            options.sort(key=lambda item: item[0], reverse=True)
            return options[0][1]
        if r - 1 >= 0 and is_soft(int(grid[r - 1][c])):
            return HoundsAction('dig_up', 'spike_escape_up')
        return HoundsAction('jump', 'spike_escape_jump')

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
                cont = 0.9 if self._can_descend(grid, rows, cols, r, c, state.depth) else -1.4
                cluster = self._cluster_size(grid, rows, cols, r + 1, c)
                score = 4.0 + 0.55 * min(8, cluster) + 0.8 * center_bias(c) + cont - hang_pen
                ranked.append((score, HoundsAction('dig_down', 'dig_soft')))

        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if (r, nc) in self._invincible:
                continue
            # 斯巴达块优先级 = 普通软块（同样 5 下内能破、同样算进度）；距离层只在百层整窗口内才可挖
            side_spartan = (cell == int(HoundCell.SPARTAN) and (r, nc) not in self._exhausted)
            side_layer = self._layer_attackable((r, nc), cell, state.depth)
            if not (is_walkable(cell) or is_soft(cell) or side_spartan or side_layer):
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
                # 斯巴达/距离层没有同色连锁（cluster=0）：按「普通孤立块」(cluster=1) 计分 → 与普通块同权
                cluster = self._cluster_size(grid, rows, cols, r, nc)
                base += 0.35 * min(6, max(1, cluster))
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
        """这一格的距离层块是不是「真的能打穿解锁」（百层整窗口内、没被拉黑、没判死）。

        窗口外的同花纹块是不可破坏的无敌块 —— 0.3.3 的 unstable dig_up / clear_above / _evacuate /
        _leave_spike / 石榴 BFS 直接用 is_diggable_once 把无敌块也当可挖 → 一直打无敌块。
        """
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
        if self._layer_pos is not None and self._cell_type(grid, rows, cols, *self._layer_pos) != int(HoundCell.LAYER):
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
        """破局：不信任任何「打不动/不可走」记账，按「下 → 横 → 跳」硬推一步。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if r + 1 < rows and is_walkable(int(below)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'breakout_drop')
        if r + 1 < rows and not is_spike(int(below)):
            self._prev_move_dir = 0
            return HoundsAction('dig_down', 'breakout_dig')
        self._breakout_flip = 1 - self._breakout_flip
        step = 1 if self._breakout_flip == 0 else -1
        for _ in range(2):
            nc = c + step
            if 0 <= nc < cols:
                cell = int(grid[r][nc])
                if not is_spike(cell) and not is_walkable(cell):
                    self._prev_move_dir = step
                    return HoundsAction('dig_right' if step > 0 else 'dig_left', 'breakout_side')
            step = -step
        return HoundsAction('jump', 'breakout_jump')

    def _falling_threat(self, grid: list[list[int]], r: int, c: int) -> bool:
        """本列头顶是否有「悬空可落块」：狗与上方最近实体块之间夹着空格（块正悬着，随时砸下来）。

        贴着狗（空隙 0）的方块是压住的，不会砸；空隙 ≥1 才会落。
        """
        gap, cell = self._gap_above(grid, r, c)
        return gap >= 1 and (is_soft(cell) or cell == int(HoundCell.SPARTAN))

    def _gap_above(self, grid: list[list[int]], r: int, c: int) -> tuple[int, int]:
        """返回 (狗与上方最近实体块之间的空格数, 该块类型)；上方全空返回 (-1, EMPTY)。"""
        gap = 0
        for rr in range(r - 1, -1, -1):
            cell = int(grid[rr][c])
            if is_walkable(cell):
                gap += 1
                continue
            return gap, cell
        return -1, int(HoundCell.EMPTY)

    def _dodge_drop(self, state: HoundsState, side_only: bool = False) -> HoundsAction | None:
        """躲天花板掉块：优先横移到「上方有盖」的列，其次向下推进让位。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        best: tuple[float, HoundsAction] | None = None
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if not (is_walkable(cell) or is_soft(cell)
                    or self._layer_attackable((r, nc), cell, state.depth)):
                continue
            if (r, nc) in self._invincible:
                continue
            score = 1.0 if is_walkable(cell) else 0.4
            if not self._open_overhead(grid, r, nc):
                # 上方有块压着 = 有盾：天花板掉块先砸那块，自己更安全
                hard_cover = any(int(grid[rr][nc]) == int(HoundCell.HARD) for rr in range(0, r))
                score += 1.8 if hard_cover else 0.9
            if self._falling_threat(grid, r, nc):
                score -= 2.5      # 目标列也不能是悬空块底下
            if self._prev_move_dir == step:
                score += 0.35
            elif self._prev_move_dir == -step:
                score -= 0.6
            if best is None or score > best[0]:
                best = (score, HoundsAction(move_name if is_walkable(cell) else dig_name, 'dodge_drop'))
        if best is not None:
            return best[1]
        if side_only:
            return None       # 悬空块正上方时不能往下钻（会一路被跟着砸）
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if (r + 1 < rows
                and (is_soft(int(below)) or self._layer_attackable((r + 1, c), int(below), state.depth))
                and (r + 1, c) not in self._invincible):
            return HoundsAction('dig_down', 'dodge_dig')
        if r + 1 < rows and is_walkable(int(below)):
            return HoundsAction('drop', 'dodge_fall')
        return None

    def _can_descend(self, grid: list[list[int]], rows: int, cols: int, r: int, c: int,
                     depth: int = 0) -> bool:
        """下方 3 格内至少 2 格是软块/真距离层/斯巴达/空/石榴 → 视为还能继续下探。

        斯巴达块必须算「能下去」：它只是要多打 5 下。真机里出现过整排无敌格只有这一个缺口、
        缺口正好是斯巴达块，旧逻辑判成「没路」就换列去找别的路，结果原地绕圈。
        距离层只有百层整窗口内才算（窗口外是无敌块，钻不下去）。
        """
        good = 0
        for rr in range(r + 1, min(rows, r + 4)):
            cell = int(grid[rr][c])
            if (is_soft(cell) or is_walkable(cell) or cell == int(HoundCell.SPARTAN)
                    or self._layer_attackable((rr, c), cell, depth)):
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
        """下方不可破坏时向左右换列：只走/挖软块与距离层，带方向惯性防止两列间抖动。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        r, c = state.dog_pos  # type: ignore[misc]
        center = (cols - 1) / 2.0
        options: list[tuple[float, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if (r, nc) in self._invincible:
                continue
            # 侧边斯巴达块也能破（5 连击）：被斯巴达三面堵死时它是唯一出路，不能当墙；
            # 距离层仅限百层整窗口内（窗口外的同花纹块是无敌块，不算出路）。
            side_spartan = (cell == int(HoundCell.SPARTAN) and (r, nc) not in self._exhausted)
            side_layer = self._layer_attackable((r, nc), cell, state.depth)
            if not (is_walkable(cell) or is_soft(cell) or side_spartan or side_layer):
                continue
            below = self._cell_type(grid, rows, cols, r + 1, nc)
            below_blocked = (r + 1, nc) in self._blocked_layers or (r + 1, nc) in self._invincible
            # 斯巴达块也是「有进展」：5 下能打穿，不能因为它不是软块就判成死路；
            # 距离层只有百层整窗口内才算进展（窗口外是无敌块，打了白打）
            below_progress = ((below == int(HoundCell.EMPTY) or is_walkable(int(below))
                               or is_soft(int(below))
                               or self._layer_attackable((r + 1, nc), int(below), state.depth)
                               or (int(below) == int(HoundCell.SPARTAN)
                                   and (r + 1, nc) not in self._exhausted))
                              and not below_blocked)
            score: float
            if is_walkable(cell):
                # 走到空格：下方可继续下探，或这一列旁边还能横向挖到软块（底行/平台清理）
                toward_soft = False
                cc = nc + step
                while 0 <= cc < cols:
                    t = int(grid[r][cc])
                    if is_soft(t):
                        toward_soft = True
                        break
                    if not is_walkable(t):
                        break
                    cc += step
                if not below_progress and not toward_soft:
                    continue
                score = 1.6 + (1.0 if below_progress else 0.4)
                act = HoundsAction(move_name, f'switch_col_{nc}')
            else:
                # 寻路优先级：斯巴达块 = 普通软块（旧版把斯巴达侧挖压到 0.85 分，
                # 「被斯巴达块堵住后放着能挖的斯巴达不挖、绕远路/原地僵持」就是它造成的）
                score = 1.15
                # 斯巴达/距离层没有同色连锁（cluster=0）：按「普通孤立块」(cluster=1) 计分 → 与普通块同权
                score += 0.15 * min(4, max(1, self._cluster_size(grid, rows, cols, r, nc)))
                if below_progress:
                    score += 0.25
                act = HoundsAction(dig_name, f'dig_spartan_{nc}' if side_spartan else f'dig_col_{nc}')
            if cell == int(HoundCell.POMEGRANATE):
                score += 1.5
            if self._has_hanging_block(grid, r, nc):
                score -= 1.4
            score += 0.25 * (1.0 - abs(nc - center) / max(1.0, cols / 2.0))
            if self._prev_move_dir == step:
                score += 0.45
            elif self._prev_move_dir == -step:
                score -= 1.3
            options.append((score, act))
        if not options:
            return None
        options.sort(key=lambda item: item[0], reverse=True)
        return options[0][1]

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
                below_ok = (is_soft(int(below))
                            or self._layer_attackable((r + 1, nc), int(below), state.depth)
                            or (int(below) == int(HoundCell.SPARTAN)
                                and (r + 1, nc) not in self._exhausted))
                sc = 3.0 if below_ok else 2.0
                if is_walkable(below):
                    sc += 0.5
                if hanging:
                    sc -= 3.0
                sc += 0.4 * (1.0 - abs(nc - center) / max(1.0, cols / 2.0))
                options.append((sc, HoundsAction(name, 'evac_move')))
            elif is_soft(cell) or self._layer_attackable((r, nc), cell, state.depth):
                sc = 2.5 if not hanging else 0.5
                if is_soft(cell):
                    sc += 0.25 * min(6, self._cluster_size(grid, rows, cols, r, nc))
                options.append((sc, HoundsAction('dig_left' if step < 0 else 'dig_right', 'evac_dig')))
            elif cell == int(HoundCell.SPARTAN) and (r, nc) not in self._exhausted:
                # 侧边是斯巴达块：寻路优先级与普通块相同（5 下能破 = 有出路），不再压到 0.6
                sc = 2.5 if not hanging else 0.5
                options.append((sc, HoundsAction('dig_left' if step < 0 else 'dig_right', 'evac_dig_spartan')))
        if r - 1 >= 0 and is_soft(int(grid[r - 1][c])):
            options.append((1.5, HoundsAction('dig_up', 'evac_eat_up')))
        elif (r - 1 >= 0 and int(grid[r - 1][c]) == int(HoundCell.SPARTAN)
              and (r - 1, c) not in self._exhausted and (r - 1, c) not in self._invincible):
            options.append((0.9, HoundsAction('dig_up', 'evac_dig_up_spartan')))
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
            # 可挖 = 软块 / 百层整窗口内的距离层 / 未拉黑的斯巴达块（5 下能破，与普通块同权）；
            # 无敌块（非窗口层块、已判死格）一律不进 BFS，避免「一路盯着打不动的块走」。
            def _diggable(rr: int, cc: int, cell_v: int) -> bool:
                if (rr, cc) in self._invincible or (rr, cc) in self._blocked_layers:
                    return False
                if is_soft(cell_v):
                    return True
                if self._layer_attackable((rr, cc), cell_v, state.depth):
                    return True
                return cell_v == int(HoundCell.SPARTAN) and (rr, cc) not in self._exhausted

            candidates: list[tuple[int, int, str, int]] = []
            if c - 1 >= 0:
                cell = int(grid[r][c - 1])
                if is_walkable(cell):
                    candidates.append((r, c - 1, 'move_left', 1))
                elif _diggable(r, c - 1, cell):
                    candidates.append((r, c - 1, 'dig_left', 2))
            if c + 1 < cols:
                cell = int(grid[r][c + 1])
                if is_walkable(cell):
                    candidates.append((r, c + 1, 'move_right', 1))
                elif _diggable(r, c + 1, cell):
                    candidates.append((r, c + 1, 'dig_right', 2))
            if r + 1 < rows:
                cell = int(grid[r + 1][c])
                if is_walkable(cell):
                    candidates.append((r + 1, c, 'drop', 1))
                elif _diggable(r + 1, c, cell):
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