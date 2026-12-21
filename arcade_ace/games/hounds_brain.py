"""噬魂犬3 策略算法（0.3.5 重写：BFS 路径规划 + 头顶掉落优先躲避 + 裂纹斯巴达 5 连击）。

决策管线（decide，固定优先级）：
  1. 激光列 → 下蹲；踩到地刺 → 立刻离开；
  2. 记账清理（斯巴达连击 / 百层石块 / 无敌块黑名单）；
  3. 卡死检测：同一格停滞 STUCK_FRAMES 帧 → 清 `_exhausted` 并强制破局（0.3.7 A3：不清 `_blocked_layers`/`_invincible`）；
  4. 不稳定帧（方块下落动画）：斯巴达连击 > 头顶威胁躲避 > 继续向下挖/落 > 续行 > 抬头吸；
  5. 稳定帧：
     ★ 头顶掉落响应：先「躲」（横移到没有悬空威胁的列，走/挖都算）；
        躲不了（左右都堵死）再「闪」（向下闪一格 → 跳）
     → 斯巴达连击续击（空隙 ≥2 格时连击优先，空隙 ≤1 立刻躲）
     → 下方可走自然下落 → 能量告急/石榴 profile 走石榴 BFS
     → ★ BFS 路径规划 → 兜底（抬头吸碎 / 跳）

BFS 路径规划（_reach_map）：把格子建成带权图
  - 走：1；软块：1（同色大块有少量折扣）；斯巴达：5（已打过的按剩余次数）；
    百层石块(LAYER)：1（一次挖开）；深蓝螺旋无敌块在视觉层就是 HARD → 不可通行；
  - 硬块 / 地刺 / 无敌块 / 已拉黑格：不可通行。
从狗所在格做最短路，目标 = 能到达的「最深行」，返回路径第一步动作。
「换列 / 侧挖 / 提前变道」全部由全图最短路统一给出，不再靠局部打分：
有路必走、不原地打转；实在没有更深的落点时才退而求其次挖同行的块找路。

0.3.7：
  - A3：百层石块不再用 depth 窗口门控（depth OCR 滞后不可靠）——视觉 LAYER 即可挖；
        无敌块在视觉层归 HARD；卡死破局不再清「打不动」黑名单（避免打两次→清空→再打）。
  - B4：同行可挖推进按「距离 + 挖后可达性」打 40~80 分（不是固定 100 分）。
  - B5：兜底顺序 头顶可挖 → 同行最近可挖目标 → 向下可挖 → 跳（两次跳 ≥1.2s）。
"""

from __future__ import annotations

import time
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
    LAYER = 10      # 百层石块（灰蓝钻石石板，仅「百层整」出现）：挖一次击碎解锁；其它花纹块=HARD 永不挖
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
LAYER_MAX_ATTEMPTS = 2  # 百层石块攻击尝试上限：2 次仍未消失视为不可破坏，按格拉黑色绕路（深度 OCR 滞后，不再用 depth 窗口门控）
# 同一格连挖这么多次仍不消失 → 判为无敌块，永久绕开（覆盖视觉把无敌块看成普通块的漏判）。
# 取 6 而不是 4：斯巴达块要 5 下才碎，硬块在高深度也需要多下，4 下就拉黑会把正常通路一起拉黑。
INVINCIBLE_DIG_LIMIT = 6
# 同一格连续这么多帧没走动 → 判定卡住，清空「伪斯巴达」记账并强制破局
STUCK_FRAMES = 22
# 兜底跳的最小间隔：连跳 30 秒毫无收益（真机 21:26:53-21:27:28 刷了 29 次 stuck/breakout jump）
STUCK_JUMP_MIN_INTERVAL_S = 1.2
# 头顶悬空块的空隙 ≤ 这个值时，连斯巴达连击也要先躲（砸下来就是掉血，连击可以之后重打）
# 0.3.9 H5：1 → 0 —— 正上方「紧贴块」（gap==0）才是最高优先级威胁（真机三命都是头顶紧贴块仍原地挖）。
OVERHEAD_URGENT_GAP = 0
# 0.3.9 H6：「挖了就撤」—— 本列上方有可落块且刚在本列 dig/break 后，这么久之内必须离开本列，否则强制 dodge_drop。
OVERHEAD_FALL_DELAY_S = 0.45
# 0.3.9 H8：不稳定帧（方块下落动画）同方向最小保持时长；或狗位移满 1 格后才允许换向
UNSTABLE_DIR_MIN_HOLD_S = 0.25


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
        # 百层石块记账：同一格最多尝试 LAYER_MAX_ATTEMPTS 次，仍未消失则视为不可破坏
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
        # 上一次「已实际发出」的跳的时刻（兜底跳限频，B5）
        self._last_jump_at: float = -1e9
        # 0.3.9 H6：「挖了就撤」记账 —— 最近一次 dig/break 的时刻与狗当时所在列（本列上方有可落块 → 0.45s 内必须撤离）
        self._dig_evac_until: float = -1e9
        self._dig_evac_col: int | None = None
        # 0.3.9 H8：不稳定帧方向锁定 —— 记住最近一次在 unstable 帧发出的横向方向 / 起始时刻 / 起始格
        self._unstable_dir: int = 0
        self._unstable_dir_at: float = -1e9
        self._unstable_dir_cell: tuple[int, int] | None = None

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

        # 卡住检测：同一格连续 STUCK_FRAMES 帧没有任何位移 → 强制破局。
        # 注意：
        #  - 正在连续挖掘（dig_down/dig_up/dig_left/dig_right）不算卡死——原地连击斯巴达 5 下
        #    本来就要 0.5s+，旧版 22 帧就 breakout 会把第 3~5 下拦腰截断（真机「打两下不打了」）。
        #  - 0.3.7 A3：破局**不再清 `_blocked_layers` / `_invincible`**——真机 21:27 就是「打 2 次拉黑 →
        #    22 帧卡住清空 → 再打同一块」的死循环；这两份是「已实测打不动」的持久事实，不清。
        #    只清 `_exhausted`（打满 5 下仍不消失的伪斯巴达）与斯巴达连击记账（可能是连击计数被打断）。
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
            self._exhausted.clear()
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
        #   0.3.9 H5：_overhead_threat 改 gap >= 0（正上方紧贴块 = 最高优先级威胁）；删掉「有盾 +0.9/+1.8」；
        #   目标列上方检查 tgap >= 0；gap==0 时斯巴达 combo 让路；gap==0 逃命只允许走空格或 cost==1 的侧挖。
        #   0.3.9 H6：「挖了就撤」——刚在本列 dig/break 且本列上方有可落块 → 0.45s 内必须离开本列。
        threat = self._overhead_threat(state, r, c)
        evac = self._dig_evacuate_due(state, r, c, threat)
        if evac is not None:
            resp = self._respond_overhead(state, r, c, evac)
            if resp is not None and resp.kind != 'wait':
                self._remember_lateral(resp)
                return resp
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
        """方块下落动画期间：绝不原地干等（会被天花板掉块连续砸中），保持推进。

        0.3.9 H5：先判头顶威胁（gap==0 紧贴块时连不稳定帧的斯巴达连击也得让路，先去躲）。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)
        threat = self._overhead_threat(state, r, c)
        urgent_threat = threat is not None and threat[0] <= OVERHEAD_URGENT_GAP
        evac = self._dig_evacuate_due(state, r, c, threat)
        if evac is not None:
            # H6：挖了就撤（不稳定帧同样生效；gap==0 时逃命只允许走空格或 cost==1 的侧挖）
            resp = self._respond_overhead(state, r, c, evac)
            if resp is not None and resp.kind != 'wait':
                self._remember_lateral(resp)
                return resp

        # 1) 斯巴达连击绝不能空拍（规则是「连续吸取 5 次」，空一拍就清零）——0.3.9 H5：gap==0 时让路
        combo = self._spartan_combo_action(state, r, c)
        if combo is not None and not urgent_threat:
            self._prev_move_dir = 0
            return HoundsAction(combo.kind, 'unstable_spartan')
        if (not urgent_threat and r + 1 < rows and int(below) == int(HoundCell.SPARTAN)
                and (r + 1, c) not in self._exhausted and (r + 1, c) not in self._invincible):
            self._prev_move_dir = 0
            self._spartan_hit_count(r + 1, c)
            return HoundsAction('dig_down', 'unstable_spartan')

        # 2) 头顶正有块砸下来：不稳定帧里先躲（能横移就横移、能向下闪就闪）
        if threat is not None and (combo is None or urgent_threat):
            resp = self._respond_overhead(state, r, c, threat)
            if resp is not None and resp.kind != 'wait':
                self._remember_lateral(resp)
                return resp

        # 3) 继续向下推进：下方可挖（软块/斯巴达/百层石块）→ 挖；可走 → 落
        if r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
            return HoundsAction('dig_down', 'unstable_dig')
        if r + 1 < rows and is_walkable(int(below)):
            return HoundsAction('drop', 'unstable_drop')

        # 4) 续行：沿用上一个已执行过的横移/侧挖（目标还成立才续）
        #    0.3.9 H8：unstable 帧不换向 —— 沿用 _resume_action 方向；同方向最小保持 ≥ UNSTABLE_DIR_MIN_HOLD_S
        #    或狗位移满 1 格才允许换向（否则视觉抖动会让狗在相邻两列间反复横跳挨砸）。
        ra = self._resume_action
        locked = self._unstable_dir_locked(r, c)
        want = locked
        if want == 0 and ra is not None and ra.kind in ('move_left', 'move_right', 'dig_left', 'dig_right'):
            want = -1 if ra.kind in ('move_left', 'dig_left') else 1
        if want != 0:
            nc = c + want
            if 0 <= nc < cols:
                side_cell = int(grid[r][nc])
                if is_walkable(side_cell) or self._dig_cost(state, (r, nc), side_cell) > 0:
                    self._note_unstable_dir(want, r, c)
                    if ra is not None and ra.kind in ('move_left', 'move_right', 'dig_left', 'dig_right'):
                        ra_dir = -1 if ra.kind in ('move_left', 'dig_left') else 1
                        if ra_dir == want:
                            return HoundsAction(ra.kind, 'unstable_move')
                    if is_walkable(side_cell):
                        return HoundsAction('move_left' if want < 0 else 'move_right', 'unstable_move')
                    return HoundsAction('dig_left' if want < 0 else 'dig_right', 'unstable_move')
                if locked != 0:
                    # 锁定方向走不通：宁可不换向（交给下面的 dig_up / wait），也不在 0.25s 内反向打脸
                    pass

        # 5) 下落动画期间连「下 / 横」都不通：先吸碎头顶那块（只吸真能挖穿的，无敌块不管）
        if r - 1 >= 0:
            above = int(grid[r - 1][c])
            if self._dig_cost(state, (r - 1, c), above) > 0:
                self._prev_move_dir = 0
                return HoundsAction('dig_up', 'unstable_dig_up')
        return HoundsAction('wait', 'unstable_blocked')

    # ------------------------------------------------------------ 头顶掉落
    def _overhead_threat(self, state: HoundsState, r: int, c: int) -> tuple[int, int] | None:
        """狗所在列正上方是否有「悬空/紧贴可掉落块」：返回 (gap, cell)；无威胁返回 None。

        gap = 狗与上方最近实体块之间的空格数。0.3.9 H5：**gap >= 0 都算威胁** —— gap==0 是正上方
        紧贴块（真机三命都是头顶紧贴块仍原地挖，0.4~1.0s 后被砸中）。可掉落块 = 软块 / 斯巴达块
        （硬块、百层石块、无敌块不会掉落；宝石/花纹块不算）。
        每次都用**当前帧** grid 现算（滚屏移入新行后直接按新行重算，不拿滚屏前的 gap）。
        """
        gap, cell = self._gap_above(state.grid, r, c)
        if gap >= 0 and (is_soft(cell) or int(cell) == int(HoundCell.SPARTAN)):
            return gap, cell
        return None

    def _dig_evacuate_due(self, state: HoundsState, r: int, c: int,
                          threat: tuple[int, int] | None) -> tuple[int, int] | None:
        """0.3.9 H6「挖了就撤」：本列上方有可落块且刚在本列 dig/break → OVERHEAD_FALL_DELAY_S 内必须离开本列。

        计时由 `note_dig_executed` 打点（操作层确实发出 dig 时）；狗一旦离开那一列（c != 挖掘列）即达标。
        threat 由调用方用当前帧 grid 现算（滚屏换行后同样生效，不会拿旧 grid 判 gap）。
        """
        if threat is None or self._dig_evac_col is None:
            return None
        if time.monotonic() > self._dig_evac_until:
            return None
        if self._dig_evac_col != c:
            return None   # 已经离开挖掘时那一列 → 撤离完成
        return threat

    def _respond_overhead(self, state: HoundsState, r: int, c: int,
                          threat: tuple[int, int] | None) -> HoundsAction | None:
        """头顶落块响应：① 先横向「躲」；② 躲不了（左右都无路）再「闪」。

        threat=None 表示「没有悬空块、只是上空全开想找个有盖的列」（停滞兜底调用）。
        0.3.9 H5：目标列上方检查 tgap >= 0；删掉「有盾 +0.9/+1.8」（上方压着块不是安全，是风险）；
        gap==0（紧贴）时逃命只允许走到空格或 cost==1 的侧挖，不允许原地继续挖（_flash_escape 禁 dig_down）。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        gap = threat[0] if threat is not None else 3
        best: tuple[float, HoundsAction] | None = None
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            # 目标列自己也得安全：上方不能同样悬着/紧贴可掉落块（0.3.9 H5：tgap >= 0 都算）
            tgap, tcell = self._gap_above(grid, r, nc)
            if tgap >= 0 and (is_soft(tcell) or int(tcell) == int(HoundCell.SPARTAN)):
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell):
                score = 3.0
                act = HoundsAction(move_name, 'dodge_drop')
            else:
                cost = self._dig_cost(state, (r, nc), cell)
                if cost <= 0:
                    continue
                # 空隙太小（gap<=1，马上砸到）来不及慢慢挖：只认「一下就能破」的软块/百层石块
                if gap <= 1 and cost > 1:
                    continue
                score = 2.4 - 0.2 * (cost - 1.0)
                act = HoundsAction(dig_name, 'dodge_drop')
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
        #    0.3.9 H5：gap==0 紧贴块时不允许原地 dig_down（那是「原地继续挖」），只允许落进下方空格或跳
        return self._flash_escape(state, r, c, allow_dig=(gap > 0))

    def _flash_escape(self, state: HoundsState, r: int, c: int, allow_dig: bool = True) -> HoundsAction:
        """横向无路可躲时的「闪」：先向下闪一格（空就落、块就挖），都不行就跳。

        0.3.9 H5：allow_dig=False（上方紧贴块 gap==0）时不做 dig_down —— 逃命只认「走到空格」或侧挖。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if r + 1 < rows and is_walkable(int(below)):
            self._prev_move_dir = 0
            return HoundsAction('drop', 'flash_down')
        if allow_dig and r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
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

    @staticmethod
    def _dig_target_of(state: HoundsState, first: str) -> tuple[int, int] | None:
        """第一步是 dig_xxx 时，它挖的是狗旁边哪一格。"""
        if state.dog_pos is None:
            return None
        r, c = state.dog_pos
        if first == 'dig_down':
            return (r + 1, c)
        if first == 'dig_left':
            return (r, c - 1)
        if first == 'dig_right':
            return (r, c + 1)
        return None

    def _lateral_bias(self, first: str) -> float:
        if ((first in ('move_left', 'dig_left') and self._prev_move_dir == 1)
                or (first in ('move_right', 'dig_right') and self._prev_move_dir == -1)):
            return -0.2
        return 0.0

    def _post_dig_space(self, state: HoundsState, target: tuple[int, int]) -> int:
        """B4「挖后可达性」：把 target 当成空格后，从它出发**只走可走格**能新通到多少格
        （不含狗当前不靠挖就站得到的区域）。挖开一块后面是空腔 → 分高；孤立死块 → 0。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        seen: set[tuple[int, int]] = set()
        if state.dog_pos is not None:
            dq: deque[tuple[int, int]] = deque([state.dog_pos])
            seen.add(state.dog_pos)
            while dq:
                rr, cc = dq.popleft()
                for nr, nc in ((rr - 1, cc), (rr + 1, cc), (rr, cc - 1), (rr, cc + 1)):
                    if 0 <= nr < rows and 0 <= nc < cols and (nr, nc) not in seen \
                            and is_walkable(int(grid[nr][nc])):
                        seen.add((nr, nc))
                        dq.append((nr, nc))
        seen2: set[tuple[int, int]] = {target}
        dq = deque([target])
        new_cells = 0
        while dq:
            rr, cc = dq.popleft()
            for nr, nc in ((rr - 1, cc), (rr + 1, cc), (rr, cc - 1), (rr, cc + 1)):
                if not (0 <= nr < rows and 0 <= nc < cols):
                    continue
                if (nr, nc) in seen2 or (nr, nc) in seen:
                    continue
                if is_walkable(int(grid[nr][nc])):
                    seen2.add((nr, nc))
                    new_cells += 1
                    dq.append((nr, nc))
        return new_cells

    def _same_row_dig_score(self, state: HoundsState, sy: int, r: int, c: int, first: str, cost: float) -> float:
        """B4：没有更深落点时「同行可挖推进」候选的排序分（40~80，有依据、不随机）。

        40 基础分
        + min(20, 4 × 挖后可新到达的格数)   —— 挖后可达性（_post_dig_space：这块后面是不是空腔/通路）
        + 20 / cost                          —— 挖掘代价越小分越高（软块 1 下 +20，斯巴达 5 下 +4）
        - 0.8 × max(0, sy - r)               —— 距离：目标行离狗所在行越远越扣
        - 0.05 × |c - 中心列| ± 0.2（与上次横向方向相反时扣）
        """
        cols = state.cols
        center = (cols - 1) / 2.0
        score = 40.0
        target = self._dig_target_of(state, first)
        if target is not None:
            space = self._post_dig_space(state, target)
            score += min(20.0, 4.0 * space)
        score += 20.0 / max(1.0, cost)
        score -= 0.8 * max(0, sy - r)
        score -= 0.05 * abs(c - center)
        score += self._lateral_bias(first)
        return score

    def _plan_next_step(self, state: HoundsState) -> HoundsAction | None:
        """BFS 路径规划：选「能到达的最深行」为目标，返回路径第一步动作。

        没有更深落点时，退一步选「同行可挖推进」（挖掉挡路的块本身也是进度：
        消块涨分、可能打开新通路）：按 _same_row_dig_score 的 40~80 分排序挑最优（B4）。
        """
        if state.dog_pos is None:
            return None
        sy, sx = state.dog_pos
        cols = state.cols
        reach = self._reach_map(state)
        center = (cols - 1) / 2.0
        best_deep: float | None = None
        best_deep_first: str = ''
        best_same: float | None = None
        best_same_first: str = ''
        for (r, c), (cost, first) in reach.items():
            if not first:
                continue
            if r > sy:
                score = 1000.0 + (r - sy) * 100.0 - cost * 0.6
                score -= abs(c - center) * 0.05
                score += self._lateral_bias(first)
                if best_deep is None or score > best_deep:
                    best_deep = score
                    best_deep_first = first
            elif first.startswith('dig'):
                score = self._same_row_dig_score(state, sy, r, c, first, cost)
                if best_same is None or score > best_same:
                    best_same = score
                    best_same_first = first
        if best_deep_first:
            return self._action_for_step(state, best_deep_first)
        if best_same_first:
            return self._action_for_step(state, best_same_first)
        return None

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
        """BFS 找不到「能下探的 dig 目标」时的兜底（0.3.7 B5 重排）：
        ① 抬头吸头顶可挖块（eat_upward / clear_above）
        ② 同行左右扫描：朝最近的可挖目标走/挖（曼哈顿距离=列差，不跑重 BFS）
        ③ 向下可挖（dig_soft / hit_spartan / unlock_layer）
        ④ 跳（两次跳之间至少隔 STUCK_JUMP_MIN_INTERVAL_S；间隔内原地 wait 不刷跳）
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        above = self._cell_type(grid, rows, cols, r - 1, c)
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), above) > 0:
            self._prev_move_dir = 0
            if int(above) == int(HoundCell.SPARTAN):
                return HoundsAction('dig_up', 'eat_upward')
            return HoundsAction('dig_up', 'clear_above')

        # ② 同行左右最近的可挖目标：中间必须是可走格（不然走不过去，该方向作废）
        best: tuple[float, HoundsAction] | None = None
        for step in (-1, 1):
            for dist in range(1, cols):
                nc = c + step * dist
                if nc < 0 or nc >= cols:
                    break
                cell = int(grid[r][nc])
                if is_walkable(cell):
                    continue
                cost = self._dig_cost(state, (r, nc), cell)
                if cost > 0:
                    score = -float(dist) + (0.5 if self._prev_move_dir == step else 0.0) - cost * 0.1
                    if dist == 1:
                        act = HoundsAction('dig_right' if step > 0 else 'dig_left', f'dig_col_{nc}')
                    else:
                        act = HoundsAction('move_right' if step > 0 else 'move_left', f'switch_col_{nc}')
                    if best is None or score > best[0]:
                        best = (score, act)
                break   # 撞到第一个非空格就停：可挖=目标，不可挖=死路
        if best is not None:
            self._remember_lateral(best[1])
            return best[1]

        # ③ 向下可挖
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if r + 1 < rows and self._dig_cost(state, (r + 1, c), below) > 0:
            self._prev_move_dir = 0
            if int(below) == int(HoundCell.SPARTAN):
                hits = self._spartan_hit_count(r + 1, c)
                return HoundsAction('dig_down',
                                    'break_spartan' if hits + 1 >= SPARTAN_HITS_TO_BREAK else 'hit_spartan')
            if is_layer(below):
                return HoundsAction('dig_down', 'unlock_layer')
            return HoundsAction('dig_down', 'dig_soft')

        # ④ 跳：限频，别原地连跳
        if time.monotonic() - self._last_jump_at < STUCK_JUMP_MIN_INTERVAL_S:
            return HoundsAction('wait', 'stuck_wait')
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
        if action.kind == 'jump':
            self._last_jump_at = time.monotonic()

    def _layer_attackable(self, pos: tuple[int, int], cell: int, depth: int = 0) -> bool:
        """这一格是不是「能挖的百层石块」（0.3.7 A3：不再用 depth 窗口门控——depth OCR 3 秒一次且滞后 ±5）。

        百层石块在视觉层就是独立类目 LAYER（灰蓝钻石石板，只在百层整出现）；深蓝螺旋无敌块在视觉层
        已归 HARD，到不了这里。只保留「按格拉黑（2 次未消失）」「通用无敌块拉黑」两道保险。
        depth 参数保留只为兼容旧调用签名（不再参与判定）。
        """
        if not is_layer(int(cell)):
            return False
        return pos not in self._blocked_layers and pos not in self._invincible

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
        # 百层石块：2 次攻击仍未消失 → 视为不可破坏（拉黑），换路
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

    def _unstable_dir_locked(self, r: int, c: int) -> int:
        """0.3.9 H8：不稳定帧方向锁。

        同方向还没保持满 UNSTABLE_DIR_MIN_HOLD_S、且狗还在同一格（没位移 1 格）→ 返回锁定方向（-1/+1）；
        否则返回 0（解锁）。狗一换格就算「位移 1 格」，立刻解锁。
        """
        if self._unstable_dir == 0:
            return 0
        if self._unstable_dir_cell != (r, c):
            self._unstable_dir = 0
            return 0
        if time.monotonic() - self._unstable_dir_at >= UNSTABLE_DIR_MIN_HOLD_S:
            self._unstable_dir = 0
            return 0
        return self._unstable_dir

    def _note_unstable_dir(self, direction: int, r: int, c: int) -> None:
        """0.3.9 H8：记录不稳定帧刚刚选择的横向方向（同向同格不重置计时；换向或换格重新起算）。"""
        if direction == self._unstable_dir and self._unstable_dir_cell == (r, c):
            return
        self._unstable_dir = direction
        self._unstable_dir_at = time.monotonic()
        self._unstable_dir_cell = (r, c)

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
        """操作层在「确实发出了一次 dig」后调用，累计斯巴达块/百层石块连续攻击次数。

        cell_type 省略时按旧测试语义视为斯巴达块；操作层应传入目标格真实类型，
        避免对普通软块/侧挖的计数污染斯巴达与百层石块记账。
        """
        if cell_type is None:
            cell_type = int(HoundCell.SPARTAN)
        # 0.3.9 H6：「挖了就撤」打点 —— 记下挖掘时刻与狗当时所在列（本列上方有可落块 → 0.45s 内必须离开本列）
        self._dig_evac_until = time.monotonic() + OVERHEAD_FALL_DELAY_S
        self._dig_evac_col = self._last_dog_cell[1] if self._last_dog_cell is not None else None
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
    def _open_overhead(grid: list[list[int]], r: int, c: int) -> bool:
        """本列狗上方是否一路全空：全空 = 天花板新掉下来的块会直接砸到这一列。"""
        for rr in range(0, r):
            if not is_walkable(int(grid[rr][c])):
                return False
        return True

    def _breakout_move(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """破局：按「下 → 侧 → 上 → 跳」硬推一步（地刺 / 硬块 / 已拉黑的无敌块仍是墙）。"""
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