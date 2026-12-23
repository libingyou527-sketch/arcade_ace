"""噬魂犬3 策略算法（0.3.9 H10 重写：安全优先的统一带权寻路 + 计划承诺）。

重写原因（12-21 22:48 录屏 + ring 实证）：
- 旧版「BFS 只看挖掘代价」与「头顶掉落单独抢先处理」互相打架：BFS 认为左移 1 步最便宜，
  但左格正上方紧贴可落块，躲避逻辑又把人踢回原格 → 在 (4,5) 原地左右翻转 20 秒；
- 不稳定帧另起一套优先级、卡住后操作层还「自动反向」补键，结果自己走进落块列掉命。

新口径（只有一套优先级，所有决策共用同一张危险地图）：
1. 激光列 → 下蹲；踩地刺 → 立刻离开；正在进行的斯巴达 5 连击 → 打完（除非头顶紧贴块）；
2. 危险格统一定义：某格所在列的正上方最近实体块是可落块（软块/斯巴达）→ 该格有落块危险，
   空格越少罚分越高；紧邻列有「白色可落块」额外罚分（白色落块会爆裂波及相邻列）；
   BFS/Dijkstra 的每条边都加这份罚分 → 不会再选「更便宜但头顶悬块」的格子；
3. 当前格已有头顶悬块 → 先横移到安全列（只走空格或 1 下能破的块，目标列也不许有悬块）；
   横移都不行再向下闪（空格 / 1 下软块）或跳；
4. 其余时间只做一件事：在「带危险罚分的可达图」上找能到达的最深行，返回路径第一步；
   没有更深落点才考虑同行可挖推进；斯巴达 5 下、百层石块 1 下、硬块/地刺/无敌块永不挖；
5. 不稳定帧不再自创动作：只有立刻危险/激光/地刺/进行中的斯巴达连击立即执行，其余 wait；
6. 同一横移连续发出 3 次狗格没变 → 该格该方向短时拉黑（0.8s），让寻路换路；
   操作层不再「自动反向」乱补键。
"""

from __future__ import annotations

import heapq
import time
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
    POMEGRANATE = 7  # 艳色石榴
    DOG = 8
    OTHER = 9       # 其他道具/未知
    LAYER = 10      # 百层石块（灰蓝钻石石板，仅「百层整」出现）：挖一次击碎解锁；其它花纹块=HARD 永不挖
    SPIKE = 11      # 地刺/陷阱：可视面积小（底色占比介于背景与方块之间），踩上去掉血，永不踏入
    SPARTAN_CRACKED = 12  # 0.3.14 H18：已掉火心的龟裂/碎木斯巴达（仍要再吸 1 下清掉，与完整紫火心区分）
    COIN = 13       # 0.3.21 H30：金/银问号币（明确道具）；与未知 OTHER 分开，避免未知格被当道具吸引


def is_spartan(cell: int) -> bool:
    """完整紫火心斯巴达 与 龟裂/碎木斯巴达 都算斯巴达块（都按 5 连击记账）。"""
    return int(cell) in (int(HoundCell.SPARTAN), int(HoundCell.SPARTAN_CRACKED))


class Facing(IntEnum):
    NONE = 0
    LEFT = 1
    RIGHT = 2
    DOWN = 3
    UP = 4


SOFT_BLOCKS = (HoundCell.BLOCK_RED, HoundCell.BLOCK_BLUE, HoundCell.BLOCK_PURPLE, HoundCell.BLOCK_WHITE)
ALL_BLOCKS = SOFT_BLOCKS + (HoundCell.SPARTAN, HoundCell.SPARTAN_CRACKED, HoundCell.HARD, HoundCell.LAYER)

PROFILES: tuple[str, ...] = ('depth', 'pomegranate', 'safe')
SPARTAN_HITS_TO_BREAK = 5
LAYER_MAX_ATTEMPTS = 2
INVINCIBLE_DIG_LIMIT = 6
INVINCIBLE_TTL_S = 2.5   # 0.3.10 H14：撞 6 次没碎的无敌块 2.5s 后重探（旧版永久拉黑直到滚屏，导致原地卡 10s）
SPARTAN_CONFIRM_FRAMES = 2
# 同一横移连续发出这么多次狗格没变 → 短时拉黑该方向，让寻路换别的路
MOVE_FAIL_LIMIT = 3
MOVE_BLOCK_S = 0.8
STUCK_JUMP_MIN_INTERVAL_S = 1.2
# 危险格罚分：数值远大于一次挖掘/移动代价（软块 1、斯巴达 5），保证宁挖 5 下斯巴达也不站悬块格
OVERHEAD_PENALTY_TIGHT = 140.0
OVERHEAD_PENALTY_GAP1 = 90.0
OVERHEAD_PENALTY_SUSPENDED = 55.0
SHAKE_COLUMN_PENALTY = 70.0   # H27：正在抖动的列按“头顶隔空悬块”同量级罚分，规划尽量绕开
# 0.3.10 H13：严格安全寻路完全无路时的风险兜底（只在无安全路时启用；进入悬块下方后短时提交，
# 避免 H11 的 escape_overhead 下一帧立刻把人踢回原格 → 左右乒乓到死）
RISK_COMMIT_S = 0.9
# 0.3.18 H23：第一关 100 层前优先吃左右/上方可见的石榴和问号币（官方攻略：0~100m 尽量吃石榴和道具）；
# 路径最多绕 5 格/1 块代价，避免为了远景道具无限横移；头上有悬块时允许“吃一口就撤”，短暂提交防半帧弹回。
EARLY_HARVEST_DEPTH = 100
EARLY_HARVEST_MAX_COST = 5.0
EARLY_COLLECT_COMMIT_S = 0.22
# 0.3.19 H25：用视觉帧时间戳序列识别“正在下落”的块（只提前触发已有头顶逃生，不改寻路权重）。
# 条件从严：同一列最近实体块同类、连续 3 帧中明显下移 >=1 格，且 3 帧跨度 <=0.6s；单帧顶部抖动不触发。
FALLING_LOOKBACK_ROWS = 3
FALLING_HISTORY_LOOKBACK_ROWS = 6
FALLING_HISTORY_S = 0.60
FALLING_FRAME_GAP_S = 0.30
FALLING_MAX_SAMPLES = 6
# 0.3.20 H27/H28：物块下落前会先抖动一会（官方/实机确认）。
# 先用视觉前景横向质心相邻帧位移观测：连续 2 次帧间位移 >= 2.8% 格宽且左右换向（或总摆幅足够）
# 才记该列 shaking；单帧遮挡/颜色变化不触发。只提前触发已有头顶逃生、禁止走进抖列，H25 下落跟踪兜底。
SHAKE_FRAME_GAP_S = 0.25
SHAKE_HISTORY_S = 0.45
SHAKE_MAX_SAMPLES = 5
SHAKE_LOOKBACK_ROWS = 4
SHAKE_NEIGHBOR_COLS = 2
SHAKE_MIN_DX = 0.028
SHAKE_MIN_SAMPLES = 3
STUCK_FORCE_BREAKOUT_S = 1.3   # 0.3.20 H28：fallback 连续 stuck_wait 超过此值强制出洞，避免能量耗尽
# 0.3.21 H31：紧急逃生横移使用更长持续按（普通 switch_col 仍 90ms），并随连续失败次数加长
HOUNDS_MOVE_ESCAPE_TAP_S = 0.15
HOUNDS_MOVE_ESCAPE_RETRY_TAP_S = 0.18
HOUNDS_MOVE_ESCAPE_THROTTLE_S = 0.14
# 0.3.21 H34：两列往返振荡检测窗口（1.2s 内列切换 ≥3 次 → 暂时禁止回到另一列）
OSC_WINDOW_S = 1.2
OSC_MIN_COL_CHANGES = 4
ESCAPE_UNKNOWN_COST = 50.0     # H30：邻格 OTHER 只作最后逃生备选（成本远高于普通格/软块）
# 0.3.22 H35–H39：裂纹斯巴达只差 1 下、确认帧硬等待、封路口袋按可达深度选出口、动作防打断
SPARTAN_LOCK_S = 0.65                 # H38：刚打斯巴达后同目标动作保护窗口（防 breakout/switch 抢拍）
POCKET_BARRIER_LOOKAHEAD = 3          # H36：向下检查几行寻找「整行 HARD/不可挖、仅一列缺口」的封路墙
H38_MOVE_FAIL_BLACKLIST = 2           # H38：横移连续失败次数阈值（远离出口方向短时拉黑）
H38_OPPOSITE_BLOCK_S = 1.0


def is_soft(cell: int) -> bool:
    return cell in SOFT_BLOCKS


def is_layer(cell: int) -> bool:
    return int(cell) == int(HoundCell.LAYER)


def is_diggable_once(cell: int) -> bool:
    return is_soft(cell) or is_layer(cell)


def is_block(cell: int) -> bool:
    return cell in ALL_BLOCKS


def is_walkable(cell: int) -> bool:
    # 0.3.21 H30：OTHER(9)=未知/异常占格，不再当可走空地（旧版 is_walkable 包含 OTHER 导致狗被
    # 深度121那格 ? 吸引并在 (4,0)/(4,1) 间往返）；问号币单独用 COIN(13)。
    return cell in (HoundCell.EMPTY, HoundCell.POMEGRANATE, HoundCell.COIN)


def is_spike(cell: int) -> bool:
    """地刺/陷阱：不可落入、不可挖，踩上要立刻离开。"""
    return int(cell) == int(HoundCell.SPIKE)


def is_movable_block(cell: int) -> bool:
    """会受重力下落的块：普通软块 + 斯巴达块。"""
    return is_soft(cell) or is_spartan(cell)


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


def board_looks_ended(hard_ratio: float, dog_found: bool, threshold: float = 0.92) -> bool:
    """0.3.11 H16：是否像「结算/遮罩」盘面（旧判据只看硬格比例）。

    实测活局 Depth166：两侧整列固定 HARD 墙 + 顶部花纹，硬格占比 65~68%，再加 18fps 丢狗一帧
    也会变 dog=None；旧阈值 0.55 直接把活局判 ended 退出。新判据必须同时满足：
    几乎全盘 HARD（≥0.92）且本帧完全找不到狗。正常深盘（<0.92）永不触发。
    """
    return (not dog_found) and float(hard_ratio) >= float(threshold)


def board_looks_invalid(hard_ratio: float, dog_found: bool,
                        threshold: float = 0.92, any_dog_threshold: float = 0.80) -> bool:
    """0.3.18 H23：结算/标题页判定。真机 20:23 局 噬魂犬结束后回到商店“开始游戏”页，
    网格 54/63 HARD = 85.7% 且误检出假狗 (6,0)，旧判据（≥92% 且无狗）永远进不了 suspect。
    活局深盘实测最高 68%，因此 ≥80% 无论有没有狗都按“不像棋盘”处理（仍要连续 1.2s + OCR/4.5s 兜底）。"""
    return float(hard_ratio) >= float(any_dog_threshold) or board_looks_ended(hard_ratio, dog_found, threshold)


class GridMotionTracker:
    """H25：最近若干帧网格的轻量运动跟踪（纯逻辑，供下落块提前预警）。

    只比较同一列、狗所在行上方的“最近实体块”：连续 3 帧里同类块所在行严格下移（第 3 帧 > 第 2 帧，
    第 2 帧 >= 第 1 帧），且当前块距狗不超过 FALLING_LOOKBACK_ROWS 行，才认为它正在下落。
    盘面滚动/长时间断帧会清空历史，避免把滚屏误当落块。
    """

    def __init__(self) -> None:
        self._samples: list[tuple[float, tuple[tuple[int, ...], ...], tuple[int, int]]] = []

    def reset(self) -> None:
        self._samples.clear()

    def update(self, ts: float, grid: list[list[int]], dog_pos: tuple[int, int] | None) -> None:
        if ts <= 0 or dog_pos is None:
            return
        if self._samples:
            last_ts = self._samples[-1][0]
            if ts < last_ts - 1e-6 or ts - last_ts > FALLING_FRAME_GAP_S:
                self._samples.clear()
        sig = tuple(tuple(int(v) for v in row) for row in grid)
        self._samples.append((float(ts), sig, (int(dog_pos[0]), int(dog_pos[1]))))
        cutoff = float(ts) - FALLING_HISTORY_S
        self._samples = [s for s in self._samples if s[0] >= cutoff]
        if len(self._samples) > FALLING_MAX_SAMPLES:
            del self._samples[:len(self._samples) - FALLING_MAX_SAMPLES]

    @staticmethod
    def _nearest_block(grid: tuple[tuple[int, ...], ...] | list[list[int]],
                       r: int, c: int, max_rows: int) -> tuple[int, int] | None:
        rows = len(grid)
        for off in range(1, max_rows + 1):
            rr = r - off
            if rr < 0 or rr >= rows:
                break
            if c < 0 or c >= len(grid[rr]):
                return None
            cell = int(grid[rr][c])
            # 0.3.21 H32：OTHER/COIN 也可能是下落动画里的普通块（W↔? 闪烁），都按“占位格”参与
            # 帧间下移判定；只有空地/石榴/狗格视为可通过。
            if cell in (int(HoundCell.EMPTY), int(HoundCell.POMEGRANATE), int(HoundCell.DOG)):
                continue
            return rr, cell
        return None

    @staticmethod
    def _falling_compatible(cur_cell: int, prev_cell: int) -> bool:
        """H32：同类可落块，或任一方是未知/问号币占位（识别类别闪烁）即算同一块。"""
        if cur_cell == prev_cell:
            return cur_cell in (*[int(v) for v in SOFT_BLOCKS],
                               int(HoundCell.SPARTAN), int(HoundCell.SPARTAN_CRACKED),
                               int(HoundCell.OTHER), int(HoundCell.COIN))
        unknowns = (int(HoundCell.OTHER), int(HoundCell.COIN))
        return ((cur_cell in unknowns and is_movable_block(prev_cell))
                or (prev_cell in unknowns and is_movable_block(cur_cell)))

    def _falling_at(self, r: int, c: int) -> tuple[int, int, int] | None:
        """(col) 是否正在下落；返回 (gap, cell, moved_rows)。"""
        if len(self._samples) < 3:
            return None
        s_cur, s_prev, s_prev2 = self._samples[-1], self._samples[-2], self._samples[-3]
        if s_cur[0] - s_prev[0] > FALLING_FRAME_GAP_S or s_prev[0] - s_prev2[0] > FALLING_FRAME_GAP_S:
            return None
        if s_cur[0] - s_prev2[0] > FALLING_HISTORY_S:
            return None
        cur = self._nearest_block(s_cur[1], r, c, FALLING_LOOKBACK_ROWS + 1)
        if cur is None:
            return None
        cur_r, cur_cell = cur
        if not (is_movable_block(cur_cell) or int(cur_cell) in (int(HoundCell.OTHER), int(HoundCell.COIN))):
            return None
        prev = self._nearest_block(s_prev[1], r, c, FALLING_HISTORY_LOOKBACK_ROWS)
        prev2 = self._nearest_block(s_prev2[1], r, c, FALLING_HISTORY_LOOKBACK_ROWS)
        if prev is None or prev2 is None:
            return None
        pr, pcell = prev
        p2r, p2cell = prev2
        if not (self._falling_compatible(cur_cell, pcell) and self._falling_compatible(cur_cell, p2cell)):
            return None
        if cur_r > pr and pr >= p2r:
            gap = max(0, (r - 1) - cur_r)
            return gap, cur_cell, cur_r - pr
        return None

    def falling_cols(self, grid: list[list[int]], dog_pos: tuple[int, int] | None) -> dict[int, tuple[int, int, int]]:
        """返回狗所在列及左右相邻列中正在下落的最近块：{col: (gap, cell, moved_rows)}。"""
        if dog_pos is None or len(self._samples) < 3:
            return {}
        rows, cols = len(grid), len(grid[0]) if grid else 0
        r, c = int(dog_pos[0]), int(dog_pos[1])
        out: dict[int, tuple[int, int, int]] = {}
        for col in (c - 1, c, c + 1):
            if col < 0 or col >= cols:
                continue
            item = self._falling_at(r, col)
            if item is not None:
                out[col] = item
        return out


class ShakeTracker:
    """0.3.20 H27：物块下落前抖动的轻量跟踪（纯逻辑，可单测）。

    输入每帧 vision 给出的 {(r,c): 前景质心 x 归一化值}；同一格同一可落块在最近 3 帧中
    出现 2 次连续帧间横向位移 >= SHAKE_MIN_DX，且方向反转（或两次位移同向但总摆幅 >= 2.2*阈值），
    才认为该格正在抖动。滚屏/长断帧清空历史，排除被攻击目标格与激光列由调用方传入。
    """

    def __init__(self) -> None:
        self._samples: list[tuple[float, dict[tuple[int, int], float]]] = []

    def reset(self) -> None:
        self._samples.clear()

    def update(self, ts: float, obs: dict[tuple[int, int], float] | None) -> None:
        ts = float(ts or 0.0)
        if ts <= 0.0:
            return
        if not obs:
            # 空观测帧会断开连续 2 帧条件，但不必立刻清历史（下一帧重新连续计数）
            self._samples.append((ts, {}))
            self._trim(ts)
            return
        if self._samples:
            last_ts = self._samples[-1][0]
            if ts < last_ts - 1e-6 or ts - last_ts > SHAKE_FRAME_GAP_S:
                self._samples.clear()
        self._samples.append((ts, {k: float(v) for k, v in obs.items()}))
        self._trim(ts)

    def _trim(self, ts: float) -> None:
        cutoff = ts - SHAKE_HISTORY_S
        self._samples = [s for s in self._samples if s[0] >= cutoff]
        if len(self._samples) > SHAKE_MAX_SAMPLES:
            del self._samples[:len(self._samples) - SHAKE_MAX_SAMPLES]

    def shaking_cells(self, grid: list[list[int]], dog_pos: tuple[int, int] | None,
                      exclude: set[tuple[int, int]] | None = None) -> dict[int, tuple[int, int, float]]:
        """返回 {col: (block_row, cell, swing)}：dog 行上方最近可落块正在抖动的列。"""
        if dog_pos is None or len(self._samples) < SHAKE_MIN_SAMPLES:
            return {}
        rows, cols = len(grid), len(grid[0]) if grid else 0
        dr, dc = int(dog_pos[0]), int(dog_pos[1])
        usable = [s for s in self._samples if s[1]]
        if len(usable) < SHAKE_MIN_SAMPLES:
            return {}
        s0, s1, s2 = usable[-3], usable[-2], usable[-1]
        if (s1[0] - s0[0] > SHAKE_FRAME_GAP_S or s2[0] - s1[0] > SHAKE_FRAME_GAP_S
                or s2[0] - s0[0] > SHAKE_HISTORY_S):
            return {}
        ex = exclude or set()
        out: dict[int, tuple[int, int, float]] = {}
        for (r, c), x2 in s2[1].items():
            if not (0 <= r < dr and 0 <= c < cols and r < rows):
                continue
            gap = dr - 1 - r
            if gap < 0 or gap >= SHAKE_LOOKBACK_ROWS:
                continue
            if abs(c - dc) > SHAKE_NEIGHBOR_COLS or (r, c) in ex:
                continue
            cell = int(grid[r][c])
            if not is_movable_block(cell):
                continue
            x1 = s1[1].get((r, c))
            x0 = s0[1].get((r, c))
            if x1 is None or x0 is None:
                continue
            dx1, dx2 = x1 - x0, x2 - x1
            if abs(dx1) < SHAKE_MIN_DX or abs(dx2) < SHAKE_MIN_DX:
                continue
            # 抖动应为左右往复；若视觉质心单向连续漂移（同向且总摆幅不足）不算
            if not (dx1 * dx2 < 0.0 or abs(dx1) + abs(dx2) >= 2.2 * SHAKE_MIN_DX):
                continue
            mag = abs(dx1) + abs(dx2)
            prev = out.get(c)
            if prev is None or r > prev[0]:
                out[c] = (int(r), int(cell), float(mag))
        return out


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
    ts: float = 0.0             # H25：本帧视觉观测时间戳（秒，单调递增即可；0=未提供）
    idle_seconds: float = 0.0   # 狗停滞在同一格的时间（操作层统计，供外部诊断保留）
    shake_obs: dict[tuple[int, int], float] = field(default_factory=dict)  # H27：视觉格前景横向质心观测


@dataclass
class HoundsAction:
    """策略输出：动作种类 + 原因说明。"""

    kind: str = 'wait'   # wait / move_left / move_right / drop / dig_down / dig_left / dig_right / dig_up / jump / crouch
    reason: str = ''


class HoundsBrain:
    """噬魂犬3 统一安全寻路策略（纯逻辑、可独立单测）。"""

    def __init__(self, profile: str = 'safe', energy_warn_seconds: float = 18.0, avoid_laser: bool = True) -> None:
        # 0.3.9 H12：默认 profile 改为「稳健推进」safe（代码兜底与配置默认同步）
        self.profile: str = profile if profile in PROFILES else 'safe'
        self.energy_warn_seconds: float = float(energy_warn_seconds)
        self.avoid_laser: bool = bool(avoid_laser)
        # 斯巴达 5 连击记账
        self._spartan_pos: tuple[int, int] | None = None
        self._spartan_hits: int = 0
        self._spartan_need: int = SPARTAN_HITS_TO_BREAK   # H35：S 需 5 下，初始即为 C 时只需 1 下
        self._spartan_clear_frames: int = 0
        self._spartan_over_frames: int = 0
        self._spartan_last_dig_at: float = 0.0            # H38：最近一次确认命中斯巴达的时刻（单调钟）
        self._exhausted: set[tuple[int, int]] = set()
        # 百层石块 / 通用无敌块拉黑
        self._layer_pos: tuple[int, int] | None = None
        self._layer_hits: int = 0
        self._blocked_layers: set[tuple[int, int]] = set()
        self._dig_pos: tuple[int, int] | None = None
        self._dig_hits: int = 0
        self._invincible: set[tuple[int, int]] = set()
        self._invincible_at: dict[tuple[int, int], float] = {}
        # 横移失败短时拉黑：{(dog_pos, kind): monotonic_until}
        self._move_block_until: dict[tuple[tuple[int, int], str], float] = {}
        self._last_dog_cell: tuple[int, int] | None = None
        self._last_sent_kind: str = ''
        self._last_sent_pos: tuple[int, int] | None = None
        self._same_send_count: int = 0
        self._prev_dir: int = 0       # -1 左 / +1 右，用于同分偏好与防抖
        self._last_jump_at: float = -1e9
        # 0.3.9 H11：屏幕坐标缓存随滚动失效（旧版 _exhausted 永久拉黑同一屏幕格 → 滚屏后新块被当成已挖空）
        self._last_grid_sig: tuple[tuple[int, ...], ...] | None = None
        # 0.3.10 H13：风险路径提交（只对「已在提交格且未过期」时抑制头顶 escape）
        self._commit_pos: tuple[int, int] | None = None
        self._commit_until: float = 0.0
        # 0.3.19 H25：视觉帧时间戳序列（下落块预警）
        self._motion: GridMotionTracker = GridMotionTracker()
        self._last_motion_row: int | None = None
        # 0.3.20 H27/H28：下落前抖动预警 + 困死强制出洞
        self._shake: ShakeTracker = ShakeTracker()
        self._shaking_info: dict[int, tuple[int, int, float]] = {}
        self.last_shaking_cols: tuple[int, ...] = ()
        self._stuck_wait_since: float = 0.0
        self._stuck_pos: tuple[int, int] | None = None
        # 0.3.21 H34：两列往返振荡检测（同一行 1.2s 内列切换 ≥3 次 → 暂时禁止回到另一列并强制产出）
        self._osc_hist: list[tuple[float, int, int]] = []
        self._osc_last_pos: tuple[int, int] | None = None
        self._osc_forbid_cols: set[int] = set()
        # 0.3.22 H36/H37：封路口袋出口评估（每帧 decide 开头刷新）
        self._pocket_active: bool = False
        self._pocket_exit_col: int | None = None
        self._pocket_barrier_row: int | None = None
        self._pocket_best: HoundsAction | None = None
        self._pocket_options: list[dict] = []
        self._pocket_diag: dict = {}

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: HoundsState) -> HoundsAction:
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return HoundsAction('wait', 'unstable' if not state.stable else 'no_dog')
        r, c = state.dog_pos
        if not (0 <= r < rows and 0 <= c < cols):
            return HoundsAction('wait', 'dog_out_of_grid')
        self._last_dog_cell = (r, c)
        self._maybe_reset_scroll_caches(state)
        if self._last_motion_row is not None and self._last_motion_row != r:
            self._motion.reset()
            self._shake.reset()
        self._last_motion_row = r
        self._motion.update(float(state.ts), grid, (r, c))
        self._shake.update(float(state.ts), state.shake_obs)
        laser_set = set(int(v) for v in (state.laser_cols or ()))
        exclude_shake = {pos for pos in (self._dig_pos, self._spartan_pos, self._layer_pos)
                         if pos is not None}
        self._shaking_info = {
            col: info for col, info in self._shake.shaking_cells(
                grid, (r, c), exclude=exclude_shake).items()
            if col not in laser_set
        }
        self.last_shaking_cols = tuple(sorted(self._shaking_info))

        if self.avoid_laser and state.laser_cols and c in set(state.laser_cols):
            return HoundsAction('crouch', 'laser')

        if is_spike(int(grid[r][c])):
            escape = self._leave_spike(state, r, c)
            if escape is not None:
                self._remember_lateral(escape)
                return escape

        self._sync_tracking(state, r, c)
        self._expire_move_blocks()
        self._update_oscillation(r, c)
        self._update_pocket(state, r, c)

        # 1) 当前格头顶紧贴/隔 1 格有可落块：先逃（横移到安全列 → 向下闪 → 跳）。
        # H13：gap≥2 的悬块不触发 immediate escape（只由 _cell_penalty 计 55 分 → 与 _walk_in_safe 对齐，
        # 12-22 13:10 Depth45 在 (4,4) 头顶隔 2 格白块被 dodge_drop 弹回 (4,3) 无限乒乓）
        # H23：白块下落/爆裂更危险（20:26 局 2→1 帧：gap=2 的白块在 unstable/stable 抖动中仍砸中），
        # 白块 gap≤2 或邻列有白块且本帧不稳定时允许逃；普通 R/P/S 悬块仍按 H13 不触发。
        # 0.3.20 H26：删除 H24 白块“会爆裂/下方必死”的特殊禁令与相邻列惩罚——官方 wiki/攻略实测
        # 红/白/蓝/紫都是普通灵魂块（同色相连一起消失），白块没有波及邻列；H24 反而把两次掉命后的
        # 合法出口（白块/白块上方）全封死导致困死。保留 H23 早期吃石榴与普通悬块逃生。
        threat = self._overhead_threat(state, r, c)
        unknown_above = self._unknown_overhead(state.grid, r, c)
        if unknown_above is not None and (threat is None or unknown_above[0] < threat[0]):
            threat = unknown_above
        shake_here = self._shaking_info.get(c)
        if shake_here is not None and shake_here[0] < r:
            gap_sh = r - 1 - int(shake_here[0])
            if gap_sh >= 0:
                # H27：同列有可落块正在抖动 → 提前预警；H32：抖动观测已失真，不再作为强行原地挖的依据
                threat = (int(gap_sh), int(shake_here[1])) if threat is None else threat
        confirmed_here = unknown_above is not None
        immediate = (threat is not None and threat[0] <= 1) or (shake_here is not None and shake_here[0] < r)
        if immediate:
            # H33：确认下落（头顶 ? / 帧间下移）必须立即逃，不被 H13 提交压住；静态悬块仍保留提交抑制
            if confirmed_here or not self._commit_active(r, c):
                esc_threat = threat or (0, int(shake_here[1]))
                escape = self._escape_overhead(state, r, c, esc_threat, confirmed_fall=confirmed_here)
                if escape is not None:
                    if escape.kind != 'wait':
                        self._remember_lateral(escape)
                    return escape
        elif self._commit_pos == (r, c):
            # 已到安全格（无头顶威胁），提交自然结束
            self._commit_pos = None
            self._commit_until = 0.0

        # 1b) 0.3.19 H25：视觉帧时间戳序列显示狗列正在下落且已进入 3 格内 →
        # H33：已确认正在下落，无条件打断提交/连挖，优先执行头顶逃生（结果换 reason 便于日志辨认）。
        falling = self._motion.falling_cols(grid, (r, c))
        dog_fall = falling.get(c)
        if dog_fall is not None:
            escape = self._escape_overhead(state, r, c,
                                           (int(dog_fall[0]), int(dog_fall[1])), confirmed_fall=True)
            if escape is not None and escape.kind != 'wait':
                escape = HoundsAction(escape.kind, 'falling_block_escape')
                self._remember_lateral(escape)
                return escape

        # 2) 斯巴达 5 连击：一旦开打就连续打满；不稳定帧同样不能空拍
        combo = self._spartan_combo_action(state, r, c)
        if combo is not None:
            self._prev_dir = 0
            return combo

        # 3) 不稳定帧（方块下落动画）：紧急情况已在上面处理；下方可走格时继续按「下」加速下落/触发下落攻击
        # （0.3.10 H14：旧版动画期间一律 wait，配合 H1 门控在白块下落动画里一站 0.9s+）
        below = self._cell_type(grid, rows, cols, r + 1, c)
        if not state.stable:
            if r + 1 < rows and is_walkable(int(below)):
                self._prev_dir = 0
                return HoundsAction('drop', 'falling_unstable')
            return HoundsAction('wait', 'unstable')

        # 3b) 身边石榴/问号币顺手吃。H19：必须排在「下方可走就直接 drop」之前——否则脚下是空格时
        # 每帧都先往下掉，永远轮不到吃左侧石榴。H23：第一关 100 层前放宽为“吃一口就撤”（目标头顶有
        # 悬块也允许踏入，短暂提交 0.22s 让横移生效，下一帧由头顶逃生退回来），100 层后仍要求目标头顶安全。
        early_harvest = self.profile == 'safe' and int(state.depth) < EARLY_HARVEST_DEPTH
        adj_collect = self._adjacent_collectible_action(state, r, c, allow_unsafe=early_harvest)
        if adj_collect is not None:
            nc = c - 1 if adj_collect.kind == 'move_left' else c + 1
            if early_harvest and not self._walk_in_safe(state, r, nc):
                self._commit_pos = (r, nc)
                self._commit_until = time.monotonic() + EARLY_COLLECT_COMMIT_S
            self._remember_lateral(adj_collect)
            return adj_collect

        # 3c) H23：100 层前左右/前方有石榴或问号币 → 优先绕去吃（安全路径、代价 ≤ EARLY_HARVEST_MAX_COST）。
        if early_harvest:
            collect = self._plan_to_collectible(state, max_cost=EARLY_HARVEST_MAX_COST, approach_neighbors=True)
            if collect is not None and not self._moves_into_forbidden(c, collect):
                self._remember_lateral(collect)
                return collect

        if r + 1 < rows and is_walkable(int(below)):
            self._prev_dir = 0
            return HoundsAction('drop', 'falling')

        # 3d) 0.3.21 H34：同一行两列往返振荡 ≥3 次 → 暂禁反向列并强制做产出动作（向下挖/落下），
        # 防止深度121那种 (4,0)↔(4,1) 因 ? ↔ 道具类别闪烁被互拉 9 秒卡死。
        if self._osc_forbid_cols:
            anti = self._anti_oscillation_action(state, r, c, below)
            if anti is not None:
                if anti.kind != 'wait':
                    self._remember_lateral(anti)
                return anti

        # 4) 能量偏低 / 石榴 profile：先走安全最短路去最近石榴
        # H12→H20：safe 稳健推进把找石榴阈值从 1.5 倍(27) 放宽到 3.0 倍(54)。
        # 15:57 局 Depth46 能量 46%（约 23s 续航）旧阈值 27 完全不看石榴，用户看到「身边石榴不捡直接往下挖」；
        # 能量 2%/s 时 54% 留出 ~27s 找路+挖掘余量。depth/pomegranate 不变。
        warn_mult = 3.0 if self.profile == 'safe' else 1.0
        warn_s = self.energy_warn_seconds * warn_mult
        energy_critical = (state.energy is not None
                           and state.energy <= warn_s * 0.5
                           and self.profile != 'pomegranate')
        want_pomegranate = (self.profile == 'pomegranate') or (
            state.energy is not None and state.energy <= warn_s
        )
        if want_pomegranate:
            step = self._plan_to_pomegranate(state)
            if step is not None and not self._moves_into_forbidden(c, step):
                self._remember_lateral(step)
                return step
            # 0.3.9 H11：石榴在上方够不到时，打碎它正下方的可挖支撑块，让石榴掉下来（用户手操路径）
            drop_support = self._plan_drop_support(state)
            if drop_support is not None:
                self._remember_lateral(drop_support)
                return drop_support
            if (energy_critical and r + 1 < rows and is_diggable_once(int(below))
                    and not self._is_invincible((r + 1, c))):
                self._prev_dir = 0
                return HoundsAction('dig_down', 'energy_dig')

        # 5) 统一带权寻路：最深可达行 → 第一步（严格安全路径永远优先）
        step = self._plan_next_step(state)
        if step is not None and not self._moves_into_forbidden(c, step):
            self._remember_lateral(step)
            return step

        # 5b) H13：严格无路 → 放宽「悬块下方」限制做风险兜底（仍保留高额 _cell_penalty、仍禁 HARD/刺球），
        # 先进悬块下方并提交 ~0.9s，避免下一帧被 escape_overhead 踢回来回乒乓（Depth116 死锁：唯一通路
        # 要沿 row4 穿过悬块下方/挖左侧软块去石榴）。
        for relaxed_call in (lambda: self._plan_to_pomegranate(state, relaxed=True),
                             lambda: self._plan_next_step(state, relaxed=True)):
            step = relaxed_call()
            if step is not None and not self._moves_into_forbidden(c, step):
                self._remember_lateral(step)
                self._note_risk_commit(state, r, c, step)
                return step

        # 6) 兜底：低能量先试着挖开挡路块继续向下探索 / 抬头吸头顶可挖块 / 限频跳
        return self._fallback_action(state, r, c)

    # ------------------------------------------------------------ 危险定义
    @staticmethod
    def _cell_type(grid: list[list[int]], rows: int, cols: int, r: int, c: int) -> int:
        if r < 0 or r >= rows or c < 0 or c >= cols:
            return int(HoundCell.HARD)
        return int(grid[r][c])

    @staticmethod
    def _is_open(cell: int) -> bool:
        return is_walkable(cell) or int(cell) == int(HoundCell.DOG)

    def _adjacent_collectible_action(self, state: HoundsState, r: int, c: int,
                                     allow_unsafe: bool = False) -> HoundsAction | None:
        """0.3.14 H19 / 0.3.18 H23：左右紧邻石榴或问号币顺手吃（不挖，直接横移）。

        allow_unsafe=True（仅 100 层前 safe 档）：目标格头顶有悬块也吃，靠 0.22s 提交+下一帧逃生撤回来。
        """
        rows, cols = state.rows, state.cols
        grid = state.grid
        for dc, kind, side in ((-1, 'move_left', 'left'), (1, 'move_right', 'right')):
            nc = c + dc
            if not (0 <= nc < cols):
                continue
            if nc in self._osc_forbid_cols:
                continue   # H34：刚在两列往返振荡，暂不回到另一列
            cell = int(self._cell_type(grid, rows, cols, r, nc))
            # H30：只有明确石榴/问号币才顺手吃；未知 OTHER 不再当道具吸引（问号币已独立为 COIN）
            if cell not in (int(HoundCell.POMEGRANATE), int(HoundCell.COIN)):
                continue
            if nc in self._shaking_info:
                continue   # H27：目标列正在抖动（可能下落）不贪吃
            if allow_unsafe or self._walk_in_safe(state, r, nc):
                if cell == int(HoundCell.POMEGRANATE):
                    act = HoundsAction(kind, f'adjacent_pomegranate_{side}')
                else:
                    act = HoundsAction(kind, f'adjacent_item_{side}')
                if self._pocket_blocks_collectible(state, r, c, act):
                    continue   # H37：封路口袋/能量危急时不为侧边道具远离出口
                return act
        return None

    # 兼容旧调用名（H19 单测/外部脚本）
    def _adjacent_pomegranate_action(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        return self._adjacent_collectible_action(state, r, c, allow_unsafe=False)

    def _walk_in_safe(self, state: HoundsState, r: int, c: int) -> bool:
        """0.3.9 H11：空格要踏进去前，正上方不能紧贴/隔 1 格有可落块（否则躲避逻辑会立刻把人踢回来）。"""
        sh = self._shaking_info.get(c)
        if sh is not None and int(sh[0]) < r:
            return False   # H27：目标列上方有可落块正在抖动，禁止走入
        threat = self._overhead_threat(state, r, c)
        if self._unknown_overhead(state.grid, r, c) is not None:
            return False
        return threat is None or threat[0] >= 2

    # ------------------------------------------------------------ H34 振荡 / 抗饿死
    def _update_oscillation(self, r: int, c: int) -> None:
        now = time.monotonic()
        if self._osc_last_pos is None:
            self._osc_last_pos = (r, c)
            self._osc_hist = [(now, r, c)]
        elif (r, c) != self._osc_last_pos:
            if r != self._osc_last_pos[0]:
                self._osc_hist = [(now, r, c)]
            else:
                self._osc_hist.append((now, r, c))
            self._osc_last_pos = (r, c)
        cutoff = now - OSC_WINDOW_S
        self._osc_hist = [z for z in self._osc_hist if z[0] >= cutoff]
        self._osc_forbid_cols = set()
        if len(self._osc_hist) >= OSC_MIN_COL_CHANGES:
            same_row = {z[1] for z in self._osc_hist}
            cols = {z[2] for z in self._osc_hist}
            changes = sum(1 for i in range(1, len(self._osc_hist))
                          if self._osc_hist[i][2] != self._osc_hist[i - 1][2])
            if len(same_row) == 1 and len(cols) == 2 and changes >= OSC_MIN_COL_CHANGES - 1:
                other = [x for x in cols if x != c]
                if other and abs(other[0] - c) == 1:
                    self._osc_forbid_cols = {int(other[0])}

    def _pocket_col_allowed(self, state: HoundsState, c: int) -> bool:
        """H36：封路口袋中，狗与唯一出口列之间的列（含出口）不受 H34 振荡禁列惩罚/拦截。"""
        if not self._pocket_active or self._pocket_exit_col is None or state.dog_pos is None:
            return False
        dc = int(state.dog_pos[1])
        lo, hi = min(dc, int(self._pocket_exit_col)), max(dc, int(self._pocket_exit_col))
        return lo <= int(c) <= hi

    def _moves_into_forbidden(self, c: int, action: HoundsAction) -> bool:
        if action.kind == 'move_left':
            nc = c - 1
        elif action.kind == 'move_right':
            nc = c + 1
        else:
            return False
        if nc not in self._osc_forbid_cols:
            return False
        # H36：封路口袋的唯一出口路径列可临时绕过 H34 振荡禁列（否则唯一活路被禁死）
        if self._pocket_active and self._pocket_exit_col is not None:
            lo = min(int(c), int(self._pocket_exit_col))
            hi = max(int(c), int(self._pocket_exit_col))
            if lo <= nc <= hi:
                return False
        return True

    # ------------------------------------------------------------ H36/H37 封路口袋出口
    def _pocket_barrier(self, state: HoundsState, r: int) -> tuple[int | None, int | None]:
        """H36：找狗下方最近的「整行 HARD/不可挖/无敌块，仅剩一列缺口」封路墙。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        for rr in range(r + 1, min(rows, r + 1 + POCKET_BARRIER_LOOKAHEAD)):
            gaps: list[int] = []
            for cc in range(cols):
                cell = int(grid[rr][cc])
                pos = (rr, cc)
                blocked = (int(cell) == int(HoundCell.HARD) or is_spike(cell)
                           or pos in self._blocked_layers or self._is_invincible(pos))
                if not blocked:
                    gaps.append(cc)
            if len(gaps) == 1:
                return rr, gaps[0]
        return None, None

    def _probe_exit_options(self, state: HoundsState, r: int, c: int) -> list[dict]:
        """H36：对每个相邻可执行动作，模拟执行后从落点可达的最深行（relaxed 可达图）。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        center = (cols - 1) / 2.0
        out: list[dict] = []
        probes: list[tuple[str, str, int, int, float]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if not (0 <= nc < cols):
                continue
            cell = int(grid[r][nc])
            if is_spike(cell):
                continue
            if is_walkable(cell):
                if self._edge_blocked((r, c), move_name):
                    continue
                probes.append((move_name, move_name, r, nc, 1.0))
            else:
                cost = self._dig_cost(state, (r, nc), cell, from_pos=(r, c))
                if cost > 0.0:
                    probes.append((dig_name, 'dig_side', r, nc, cost))
        if r + 1 < rows:
            cell = int(grid[r + 1][c])
            if not is_spike(cell):
                if is_walkable(cell):
                    probes.append(('drop', 'drop', r + 1, c, 1.0))
                else:
                    cost = self._dig_cost(state, (r + 1, c), cell, from_pos=(r, c))
                    if cost > 0.0:
                        probes.append(('dig_down', 'dig_down', r + 1, c, cost))
        if r - 1 >= 0:
            cell = int(grid[r - 1][c])
            cost = self._dig_cost(state, (r - 1, c), cell, from_pos=(r, c))
            if cost > 0.0 and not is_spike(cell):
                probes.append(('dig_up', 'dig_up', r - 1, c, cost))
        for kind, probe_kind, tr, tc, cost in probes:
            reach = self._reach_map(state, relaxed=True, start=(tr, tc))
            max_r = max((rr for rr, _cc in reach), default=tr)
            score = (max_r - r) * 100.0 - min(40.0, cost) * 0.5 - 0.05 * abs(tc - center)
            out.append({'kind': kind, 'probe_kind': probe_kind, 'target': (tr, tc), 'cost': cost,
                        'max_r': max_r, 'score': score})
        out.sort(key=lambda z: (-z['score'], abs(z['target'][1] - center)))
        return out

    def _update_pocket(self, state: HoundsState, r: int, c: int) -> None:
        """H36：刷新封路口袋状态与出口列（每帧 decide 开头 + _forced_breakout 直接调用时）。"""
        barrier_row, bar_gap = self._pocket_barrier(state, r)
        options = self._probe_exit_options(state, r, c)
        self._pocket_options = list(options)
        deeper = [o for o in options if o['max_r'] > r]
        best = deeper[0] if deeper else (options[0] if options else None)
        dead_side = any(o['probe_kind'] == 'move' and o['max_r'] <= r for o in options)
        deep_cols = {o['target'][1] for o in deeper}
        self._pocket_active = bool(
            barrier_row is not None
            or (dead_side and best is not None and best['max_r'] > r and len(deep_cols) == 1)
        )
        if bar_gap is not None:
            # H36：HARD 封路墙唯一缺口列才是真正的 exit_col（哪怕眼前第一步是先打墙前一块）
            self._pocket_exit_col = int(bar_gap)
        elif best is not None and best['max_r'] > r:
            self._pocket_exit_col = int(best['target'][1])
        else:
            self._pocket_exit_col = None
        self._pocket_barrier_row = barrier_row
        self._pocket_best = self._pocket_action_from_option(best) if best is not None else None
        self._pocket_diag = {
            'active': bool(self._pocket_active),
            'exit_col': self._pocket_exit_col,
            'barrier_row': barrier_row,
            'gap_col': bar_gap,
            'best': None if best is None else {'kind': best['kind'], 'max_r': best['max_r'],
                                               'target': list(best['target'])},
            'depth_options': [{'kind': o['kind'], 'max_r': o['max_r'], 'target': list(o['target'])}
                              for o in options[:4]],
        }

    def _pocket_action_from_option(self, opt: dict | None) -> HoundsAction | None:
        if opt is None:
            return None
        kind = str(opt['kind'])
        if kind == 'move_left':
            return HoundsAction('move_left', 'pocket_escape' if self._pocket_active else 'breakout_side')
        if kind == 'move_right':
            return HoundsAction('move_right', 'pocket_escape' if self._pocket_active else 'breakout_side')
        if kind == 'drop':
            return HoundsAction('drop', 'pocket_escape' if self._pocket_active else 'breakout_side')
        if kind == 'dig_down':
            return HoundsAction('dig_down', 'breakout_dig')
        if kind in ('dig_left', 'dig_right'):
            return HoundsAction(kind, 'pocket_escape' if self._pocket_active else 'breakout_side')
        if kind == 'dig_up':
            return HoundsAction('dig_up', 'breakout_up')
        return None

    def _pocket_blocks_collectible(self, state: HoundsState, r: int, c: int,
                                   action: HoundsAction) -> bool:
        """H37：封路口袋或能量危急时，吃道具动作不得远离唯一出口；石榴在出口方向/本身允许。"""
        if action.kind == 'move_left':
            nc = c - 1
        elif action.kind == 'move_right':
            nc = c + 1
        else:
            return False
        exit_c = self._pocket_exit_col
        if self._pocket_active and exit_c is not None:
            if abs(nc - exit_c) > abs(c - exit_c):
                return True
            if exit_c == c:
                return True   # 已在出口列：任何横向吃道具都是偏离
            return False
        # 能量危急但非口袋：只拦「远离出口方向」的问号币/普通道具，石榴本身回能允许
        if exit_c is not None and getattr(state, 'energy', None) is not None:
            try:
                critical = float(state.energy) <= self.energy_warn_seconds * (3.0 if self.profile == 'safe' else 1.0) * 0.5
            except Exception:
                critical = False
            if critical and action.reason.startswith(('adjacent_item', 'item_path')):
                if abs(nc - exit_c) > abs(c - exit_c):
                    return True
        return False

    def _anti_oscillation_action(self, state: HoundsState, r: int, c: int,
                                 below: int) -> HoundsAction | None:
        """H34：振荡判定命中时的强制产出动作：优先向下挖（软块，能连挖/让路），其次向下落。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        if r + 1 < rows and is_diggable_once(int(below)) and not is_spartan(int(below)):
            if (r + 1, c) not in self._exhausted and (r + 1, c) not in self._blocked_layers:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'anti_oscillation_dig')
        if r + 1 < rows and is_walkable(int(below)):
            self._prev_dir = 0
            return HoundsAction('drop', 'anti_oscillation_drop')
        if r + 1 < rows and is_diggable_once(int(below)) and not self._is_invincible((r + 1, c)):
            # 斯巴达：仍走既有连击记账入口（避免绕开 5 连击状态机）
            self._prev_dir = 0
            return HoundsAction('dig_down', 'anti_oscillation_dig')
        # 向下不可挖：向未禁的一侧挖一下（仅软块/未耗尽）
        for dc in (-1, 1):
            nc = c + dc
            if nc < 0 or nc >= cols or nc in self._osc_forbid_cols:
                continue
            cell = int(grid[r][nc])
            if is_soft(cell) and self._dig_cost(state, (r, nc), cell) > 0 and (r, nc) not in self._exhausted:
                self._prev_dir = 0
                return HoundsAction('dig_left' if dc < 0 else 'dig_right', 'anti_oscillation_dig')
        return None

    def _unknown_overhead(self, grid: list[list[int]], r: int, c: int) -> tuple[int, int] | None:
        """H32/H33：正上方最近实体若是未知/问号占位（OTHER/COIN），按悬落高风险返回 (gap, cell)。"""
        gap = 0
        for rr in range(r - 1, -1, -1):
            cell = int(grid[rr][c])
            if cell in (int(HoundCell.EMPTY), int(HoundCell.DOG), int(HoundCell.POMEGRANATE)):
                gap += 1
                continue
            if cell in (int(HoundCell.OTHER), int(HoundCell.COIN)):
                return gap, cell
            return None
        return None

    def _commit_active(self, r: int, c: int) -> bool:
        return self._commit_pos == (r, c) and time.monotonic() < self._commit_until

    def _note_risk_commit(self, state: HoundsState, r: int, c: int, action: HoundsAction) -> None:
        """H13：走风险兜底时，若目标/当前格头顶有 gap<=1 可落块，短时提交，允许在悬块下完成移动/挖掘。"""
        rows, cols = state.rows, state.cols
        tr, tc = r, c
        if action.kind == 'move_left':
            tc = c - 1
        elif action.kind == 'move_right':
            tc = c + 1
        elif action.kind == 'drop':
            tr = r + 1
        if not (0 <= tr < rows and 0 <= tc < cols):
            return
        # 若新位置或当前格有紧贴/隔1悬块，提交新位置；不动（挖掘）则提交当前格
        danger_target = self._walk_in_safe(state, tr, tc) is False
        danger_here = self._walk_in_safe(state, r, c) is False
        if danger_target or (action.kind.startswith('dig') and danger_here):
            self._commit_pos = (tr, tc) if action.kind in ('move_left', 'move_right', 'drop') else (r, c)
            self._commit_until = time.monotonic() + RISK_COMMIT_S

    def _maybe_reset_scroll_caches(self, state: HoundsState) -> None:
        """0.3.9 H11：盘面明显滚动（多格同时变化）后，旧屏坐标上的拉黑全部作废。"""
        sig = tuple(tuple(int(v) for v in row) for row in state.grid)
        prev = self._last_grid_sig
        self._last_grid_sig = sig
        if prev is None or len(prev) != len(sig) or len(prev[0]) != len(sig[0]):
            return
        diff = 0
        for row_a, row_b in zip(prev, sig):
            for a, b in zip(row_a, row_b):
                if a != b and not (a == int(HoundCell.DOG) and b == int(HoundCell.DOG)):
                    diff += 1
                    if diff >= 4:
                        break
            if diff >= 4:
                break
        if diff >= 4:
            self._exhausted.clear()
            self._blocked_layers.clear()
            self._invincible.clear()
            self._invincible_at.clear()
            self._move_block_until.clear()
            # 0.3.10 H13：旧盘坐标上的斯巴达连击/百层/普通挖掘记账也必须清。
            # 12-22 13:10 Depth42→45 滚屏后新盘 (5,3) 又是斯巴达，但 _spartan_pos 仍是 (5,3)+hits=5，
            # 两帧后被加进 _exhausted 当成已挖空 → 唯一向下路被堵，左右乒乓 37s 掉命。
            self._reset_spartan()
            self._reset_layer()
            self._dig_pos = None
            self._dig_hits = 0
            self._commit_pos = None
            self._commit_until = 0.0
            self._motion.reset()
            self._last_motion_row = None
            self._shake.reset()

    def _gap_above(self, grid: list[list[int]], r: int, c: int) -> tuple[int, int]:
        """狗/目标格 (r,c) 与正上方最近实体块之间的空格数；上方全空返回 (-1, EMPTY)。

        狗自身格（DOG）按空格处理，这样评估「向下走一格」时仍能看到原列上方的悬块。
        """
        if r <= 0:
            return -1, int(HoundCell.EMPTY)
        gap = 0
        for rr in range(r - 1, -1, -1):
            cell = int(grid[rr][c])
            if self._is_open(cell):
                gap += 1
                continue
            return gap, cell
        return -1, int(HoundCell.EMPTY)

    def _overhead_threat(self, state: HoundsState, r: int, c: int) -> tuple[int, int] | None:
        """(r,c) 正上方最近实体块是可落块 → 返回 (gap, cell)；否则 None。"""
        gap, cell = self._gap_above(state.grid, r, c)
        if gap >= 0 and is_movable_block(cell):
            return gap, cell
        return None

    def _cell_penalty(self, state: HoundsState, r: int, c: int) -> float:
        """把「站在 (r,c) 头上有落块」的代价货币化；远大于任何一次挖掘代价。"""
        pen = 0.0
        gap, cell = self._gap_above(state.grid, r, c)
        if gap >= 0 and is_movable_block(cell):
            if gap == 0:
                pen += OVERHEAD_PENALTY_TIGHT
            elif gap == 1:
                pen += OVERHEAD_PENALTY_GAP1
            else:
                pen += OVERHEAD_PENALTY_SUSPENDED
        sh = self._shaking_info.get(c)
        if sh is not None and int(sh[0]) < r:
            pen += SHAKE_COLUMN_PENALTY
        # H34：振荡保护期内禁止作为寻路落点（H36：封路口袋出口路径列例外）
        if c in self._osc_forbid_cols and not self._pocket_col_allowed(state, c):
            pen += 120.0
        return pen

    # ------------------------------------------------------------ 头顶躲避
    def _escape_overhead(self, state: HoundsState, r: int, c: int,
                         threat: tuple[int, int],
                         confirmed_fall: bool = False) -> HoundsAction | None:
        """当前格头顶有落块：① 横移到安全列；② 向下闪；③ 跳（限频）；④ 确认下落时向上击块。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        gap = threat[0]
        center = (cols - 1) / 2.0
        options: list[tuple[float, int, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            if nc in self._shaking_info:
                continue   # H27：目标列正在抖动，不往那边躲
            cell = int(grid[r][nc])
            if is_spike(cell):
                continue
            # 目标列自己也不能有头顶悬块/未知悬格
            tgap, tcell = self._gap_above(grid, r, nc)
            if tgap >= 0 and is_movable_block(tcell):
                continue
            if self._unknown_overhead(grid, r, nc) is not None:
                continue
            if int(cell) == int(HoundCell.OTHER):
                # H30：未知格只作最后逃生备选（成本远高于普通软块），不参与“看不到就原地挖”的 H18
                cost = ESCAPE_UNKNOWN_COST
                act = HoundsAction(move_name, 'dodge_drop_unknown')
            elif is_walkable(cell):
                cost = 1.0
                act = HoundsAction(move_name, 'dodge_drop')
            else:
                cost = self._dig_cost(state, (r, nc), cell)
                if cost <= 0.0:
                    continue
                # 空隙 0/1 格时来不及慢慢挖：只认一下能破的软块/百层石块；
                # H12 例外：目标列正上方完全没有落块（tgap < 0，真正安全列）时，允许连挖斯巴达
                # （最多 5 下）打通逃生口——12-22 局右侧斯巴达 (4,3) 上方全空，却因 gap<=1&cost>1
                # 被跳过 → 只打两下就转 wait(overhead_cornered) 死等 48s 掉命。
                if gap <= 1 and cost > 1.0:
                    if not (tgap < 0 and is_spartan(cell)
                            and (r, nc) not in self._exhausted):
                        continue
                act = HoundsAction(dig_name, 'dodge_drop')
            if self._edge_blocked((r, c), move_name):
                continue
            score = -cost - 0.08 * abs(nc - center)
            if is_walkable(cell):
                score += 0.25
            if step == self._prev_dir:
                score += 0.3
            elif step == -self._prev_dir:
                score -= 0.15
            options.append((score, step, act))
        if options:
            options.sort(key=lambda z: (-z[0], -z[1]))
            return options[0][2]

        # 左右都堵死 → 向下闪：先看空格（落），再看一下能破的软块/百层石块
        if r + 1 < rows:
            below = int(grid[r + 1][c])
            if is_walkable(below):
                self._prev_dir = 0
                return HoundsAction('drop', 'flash_down')
            cost = self._dig_cost(state, (r + 1, c), below)
            if cost > 0.0 and cost <= 1.0:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'flash_down')
        # H18（H33 收紧）：只有确认正在下落（头顶 ?/帧间位移）且紧贴、左右/下都躲不了、正上方普通软块才上击；
        # 静态悬块不再原地抬头挖（12-23 09:26 死因：左格闪成 ? 时对静态块连挖 1s 被砸）。
        # H32：抖动观测已失真，不再当作“确定要砸”的判据。
        _tcell = int(threat[1])
        if (confirmed_fall and gap == 0 and r - 1 >= 0
                and (is_soft(_tcell) or _tcell in (int(HoundCell.OTHER), int(HoundCell.COIN)))
                and (r - 1, c) not in self._exhausted):
            self._prev_dir = 0
            return HoundsAction('dig_up', 'overhead_break_up')
        self._prev_dir = 0
        if time.monotonic() - self._last_jump_at >= STUCK_JUMP_MIN_INTERVAL_S:
            return HoundsAction('jump', 'flash_jump')
        return HoundsAction('wait', 'overhead_cornered')

    # ------------------------------------------------------------ 挖掘代价 / 边
    def _edge_blocked(self, pos: tuple[int, int], kind: str) -> bool:
        until = self._move_block_until.get((pos, kind), 0.0)
        return time.monotonic() < until

    def _expire_move_blocks(self) -> None:
        now = time.monotonic()
        for key in list(self._move_block_until):
            if self._move_block_until[key] <= now:
                self._move_block_until.pop(key, None)

    def _is_invincible(self, pos: tuple[int, int]) -> bool:
        """0.3.10 H14：砍 6 下没碎的无敌块只拉黑 INVINCIBLE_TTL_S，过期后允许重新探测。"""
        if pos not in self._invincible:
            return False
        if time.monotonic() - self._invincible_at.get(pos, 0.0) >= INVINCIBLE_TTL_S:
            self._invincible.discard(pos)
            self._invincible_at.pop(pos, None)
            return False
        return True

    def _mark_invincible(self, pos: tuple[int, int]) -> None:
        self._invincible.add(pos)
        self._invincible_at[pos] = time.monotonic()

    @staticmethod
    def _same_color_group_size(state: HoundsState, r: int, c: int, cell: int) -> int:
        """4 连通同色普通方块群大小（含自身）；非普通软块返回 1。"""
        cell = int(cell)
        if not is_soft(cell):
            return 1
        rows, cols, grid = state.rows, state.cols, state.grid
        seen = {(r, c)}
        stack = [(r, c)]
        while stack:
            cr, cc = stack.pop()
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = cr + dr, cc + dc
                if 0 <= nr < rows and 0 <= nc < cols and (nr, nc) not in seen and int(grid[nr][nc]) == cell:
                    seen.add((nr, nc))
                    stack.append((nr, nc))
        return len(seen)

    def _dig_cost(self, state: HoundsState, pos: tuple[int, int], cell: int,
                  from_pos: tuple[int, int] | None = None) -> float:
        """破坏该格需要的攻击次数；0 = 不可破坏/不可通行。from_pos=计算该边的起点（默认狗当前格）。"""
        cell = int(cell)
        if self._is_invincible(pos):
            return 0.0
        if is_soft(cell):
            # 0.3.11 H15：官方机制「同色相连的普通方块一次消除」（吃一块，4 连通同色整群一起消失）。
            # 旧版每块都按 1 次计，看不到大连消群；现在按连通群规模给折扣（最多 5 块折到 0.3），
            # 让规划优先吃大连消块（开洞/拆悬块支撑更快）；实际按键仍只按 1 下。
            group = self._same_color_group_size(state, pos[0], pos[1], cell)
            return max(0.3, 1.0 - 0.15 * min(4, max(0, group - 1)))
        if is_spartan(cell):
            if pos in self._exhausted:
                return 0.0
            need = SPARTAN_HITS_TO_BREAK
            if self._spartan_pos == pos:
                need = max(1, int(self._spartan_need))
                if self._spartan_hits >= need:
                    # 已打满所需次数还在画面上：等确认帧（视觉延迟），绝不发第 6 下（或裂纹第 2 下）
                    return 0.0
                if self._spartan_hits > 0:
                    return float(need - self._spartan_hits)
            elif cell == int(HoundCell.SPARTAN_CRACKED):
                # H35：尚未开打、初始视觉即裂纹 C → 寻路按只需 1 下计
                need = 1
            return float(need)
        if is_layer(cell):
            if pos in self._blocked_layers:
                return 0.0
            if self._layer_pos == pos and self._layer_hits >= LAYER_MAX_ATTEMPTS:
                return 0.0
            return 1.0
        return 0.0

    def _edges(self, state: HoundsState, r: int, c: int,
               relaxed: bool = False) -> list[tuple[int, int, str, float]]:
        rows, cols, grid = state.rows, state.cols, state.grid
        out: list[tuple[int, int, str, float]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if is_spike(cell):
                continue
            if is_walkable(cell):
                if not relaxed and not self._walk_in_safe(state, r, nc):
                    continue
                if self._edge_blocked((r, c), move_name):
                    continue
                cost = 1.0 + self._cell_penalty(state, r, nc)
                if step == -self._prev_dir and self._prev_dir != 0:
                    cost += 0.15
                out.append((r, nc, move_name, cost))
            else:
                # 0.3.9 H11：从侧面挖块不进入该列，即使块上方有悬块也允许（先拆支撑/清障）
                cost = self._dig_cost(state, (r, nc), cell, from_pos=(r, c))
                if cost > 0.0:
                    out.append((r, nc, dig_name, cost + self._cell_penalty(state, r, nc)))
        if r + 1 < rows:
            cell = int(grid[r + 1][c])
            if is_spike(cell):
                return out
            if is_walkable(cell):
                if relaxed or self._walk_in_safe(state, r + 1, c):
                    out.append((r + 1, c, 'drop', 1.0 + self._cell_penalty(state, r + 1, c)))
            else:
                cost = self._dig_cost(state, (r + 1, c), cell, from_pos=(r, c))
                if cost > 0.0:
                    out.append((r + 1, c, 'dig_down', cost + self._cell_penalty(state, r + 1, c)))
        return out

    def _reach_map(self, state: HoundsState, relaxed: bool = False,
                   start: tuple[int, int] | None = None) -> dict[tuple[int, int], tuple[float, str]]:
        """Dijkstra（格子 ≤63）：{(r,c): (最小代价, 从起点到这里的第一个动作)}。"""
        start = state.dog_pos if start is None else start
        if start is None:
            return {}
        best: dict[tuple[int, int], tuple[float, str]] = {start: (0.0, '')}
        pq: list[tuple[float, int, int, str]] = [(0.0, start[0], start[1], '')]
        while pq:
            dist, r, c, first = heapq.heappop(pq)
            cur = best.get((r, c))
            if cur is not None and dist > cur[0] + 1e-9:
                continue
            for nr, nc, act, cost in self._edges(state, r, c, relaxed=relaxed):
                nd = dist + cost
                old = best.get((nr, nc))
                if old is None or nd < old[0] - 1e-9:
                    first2 = first or act
                    best[(nr, nc)] = (nd, first2)
                    heapq.heappush(pq, (nd, nr, nc, first2))
        return best

    # ------------------------------------------------------------ 主规划
    def _plan_next_step(self, state: HoundsState, relaxed: bool = False) -> HoundsAction | None:
        sy, sx = state.dog_pos  # type: ignore[misc]
        cols = state.cols
        center = (cols - 1) / 2.0
        reach = self._reach_map(state, relaxed=relaxed)
        best_deep: tuple[float, str] | None = None
        best_same: tuple[float, str] | None = None
        for (r, c), (cost, first) in reach.items():
            if not first or (r, c) == state.dog_pos:
                continue
            if r > sy:
                # 越深越好；同深度代价越小越好；优先不贴边
                score = (r - sy) * 100.0 - cost - 0.05 * abs(c - center)
                if best_deep is None or score > best_deep[0]:
                    best_deep = (score, first)
            elif r == sy and first.startswith('dig'):
                dist = abs(c - sx)
                score = -5.0 * cost - 0.05 * dist - 0.05 * abs(c - center)
                if best_same is None or score > best_same[0]:
                    best_same = (score, first)
        if best_deep is not None:
            return self._action_for_step(state, best_deep[1])
        if best_same is not None:
            return self._action_for_step(state, best_same[1])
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
            if is_spartan(cell):
                hits = self._spartan_hits_for((r + 1, c))
                need = self._spartan_need_for((r + 1, c))
                if self._spartan_pos != (r + 1, c) and cell == int(HoundCell.SPARTAN_CRACKED):
                    need = 1
                return HoundsAction('dig_down',
                                    'break_spartan' if hits + 1 >= need else 'hit_spartan')
            if is_layer(cell):
                return HoundsAction('dig_down', 'unlock_layer')
            return HoundsAction('dig_down', 'dig_soft')
        if first in ('dig_left', 'dig_right'):
            nc = c - 1 if first == 'dig_left' else c + 1
            cell = int(self._cell_type(grid, rows, cols, r, nc))
            if is_spartan(cell):
                return HoundsAction(first, f'dig_spartan_{nc}')
            return HoundsAction(first, f'dig_col_{nc}')
        return None

    def _spartan_recently_hit(self, state: HoundsState, r: int, c: int) -> bool:
        """H38：刚打过的斯巴达目标仍在邻格且未清掉 → 禁止换道/breakout 抢拍。"""
        sp = self._spartan_pos
        if sp is None or self._spartan_last_dig_at <= 0.0:
            return False
        if time.monotonic() - self._spartan_last_dig_at > SPARTAN_LOCK_S:
            return False
        if abs(sp[0] - r) + abs(sp[1] - c) != 1:
            return False
        cell = int(self._cell_type(state.grid, state.rows, state.cols, sp[0], sp[1]))
        if is_walkable(cell) or is_spike(cell):
            return False
        return bool(self._spartan_hits > 0
                    or time.monotonic() - self._spartan_last_dig_at <= 0.30)

    def _forced_breakout(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """0.3.20 H28 + 0.3.22 H36/H38：困死超时强制出洞（先选可达最深出口，再走旧优先级）。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        self._update_pocket(state, r, c)
        if self._spartan_recently_hit(state, r, c):
            return HoundsAction('wait', 'spartan_confirm_hold')
        # H36：候选动作按可达最深行评分；右侧死路（max_r≤r）不会排在左出口前
        for opt in sorted(self._pocket_options, key=lambda z: -z['score']):
            if opt['max_r'] <= r:
                continue
            act = self._pocket_action_from_option(opt)
            if act is None:
                continue
            tr, tc = opt['target']
            if act.kind in ('move_left', 'move_right'):
                if self._edge_blocked((r, c), act.kind) or not self._walk_in_safe(state, r, tc):
                    continue
                if (tc in self._osc_forbid_cols
                        and not (self._pocket_active and tc == self._pocket_exit_col)):
                    continue
            elif act.kind == 'drop':
                if not self._walk_in_safe(state, tr, tc):
                    continue
            return act
        # 1) 优先横移到无头顶悬块/无抖动威胁的空格邻列（靠近出口的方向优先）
        steps = [1, -1] if (self._pocket_exit_col is not None and self._pocket_exit_col > c) else [-1, 1]
        if self._prev_dir in (-1, 1):
            steps = [self._prev_dir, -self._prev_dir]
        for step in steps:
            if step not in (-1, 1):
                step = 1 if step > 0 else -1
            nc = c + step
            kind = 'move_left' if step < 0 else 'move_right'
            if not (0 <= nc < cols) or nc in self._osc_forbid_cols or self._edge_blocked((r, c), kind):
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell) and self._walk_in_safe(state, r, nc):
                self._prev_dir = step
                return HoundsAction(kind, 'breakout_side')
        # 2) 挖下方任意可挖块（普通软块/斯巴达/百层石块；HARD/地刺仍禁止）
        if r + 1 < rows:
            below = int(grid[r + 1][c])
            if self._dig_cost(state, (r + 1, c), below, from_pos=(r, c)) > 0.0:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'breakout_dig')
        # 3) 带头顶风险的可走邻列（仍避开地刺/边墙/已拉黑方向）
        for step in steps:
            nc = c + step
            kind = 'move_left' if step < 0 else 'move_right'
            if not (0 <= nc < cols) or nc in self._osc_forbid_cols or self._edge_blocked((r, c), kind):
                continue
            if is_walkable(int(grid[r][nc])):
                self._prev_dir = step
                return HoundsAction(kind, 'breakout_side')
        # 4) 横向挖开邻列块 / 向上挖开头顶块
        for step, dig_name in ((-1, 'dig_left'), (1, 'dig_right')):
            nc = c + step
            if 0 <= nc < cols and nc not in self._osc_forbid_cols and self._dig_cost(
                    state, (r, nc), int(grid[r][nc]), from_pos=(r, c)) > 0.0:
                self._prev_dir = step
                return HoundsAction(dig_name, 'breakout_side')
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), int(grid[r - 1][c]),
                                         from_pos=(r, c)) > 0.0:
            self._prev_dir = 0
            return HoundsAction('dig_up', 'breakout_up')
        if time.monotonic() - self._last_jump_at >= STUCK_JUMP_MIN_INTERVAL_S:
            self._prev_dir = 0
            return HoundsAction('jump', 'breakout_jump')
        return None

    def _fallback_action(self, state: HoundsState, r: int, c: int) -> HoundsAction:
        rows, cols, grid = state.rows, state.cols, state.grid
        # 0.3.20 H28：同一格 fallback 连续 stuck_wait 超过 STUCK_FORCE_BREAKOUT_S 强制出洞，
        # 不再原地 jump/wait 等能量耗尽（21:51 局两次耗时 8s/13s 卡死掉命）。
        now = time.monotonic()
        if self._stuck_pos != (r, c):
            self._stuck_pos = (r, c)
            self._stuck_wait_since = 0.0
        stuck_for = max(float(state.idle_seconds or 0.0),
                        (now - self._stuck_wait_since) if self._stuck_wait_since > 0 else 0.0)
        if stuck_for >= STUCK_FORCE_BREAKOUT_S:
            breakout = self._forced_breakout(state, r, c)
            if breakout is not None:
                if self._stuck_wait_since <= 0:
                    self._stuck_wait_since = now
                return breakout
        # H35/H38：斯巴达刚命中保护期内（含 2 帧确认）强制等待，不让 explore/jump 插队
        if self._spartan_recently_hit(state, r, c):
            return HoundsAction('wait', 'spartan_confirm_hold')
        # 0.3.9 H11：没有更深路径时先挖开身边可挖块继续找路（低能量不再原地 stuck_wait）
        low_energy = state.energy is not None and state.energy <= self.energy_warn_seconds * 2.0
        if low_energy and r + 1 < rows:
            cell = int(grid[r + 1][c])
            if self._dig_cost(state, (r + 1, c), cell) > 0.0:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'explore_dig_down')
        if low_energy:
            for step, dig_name in ((-1, 'dig_left'), (1, 'dig_right')):
                nc = c + step
                if 0 <= nc < cols and self._dig_cost(state, (r, nc), int(grid[r][nc])) > 0.0:
                    self._prev_dir = step
                    return HoundsAction(dig_name, 'explore_dig_side')
        if r - 1 >= 0:
            above = int(grid[r - 1][c])
            if self._dig_cost(state, (r - 1, c), above) > 0.0:
                self._prev_dir = 0
                return HoundsAction('dig_up', 'clear_above')
        if time.monotonic() - self._last_jump_at >= STUCK_JUMP_MIN_INTERVAL_S:
            self._prev_dir = 0
            return HoundsAction('jump', 'stuck_jump')
        if self._stuck_wait_since <= 0:
            self._stuck_wait_since = now
        return HoundsAction('wait', 'stuck_wait')

    # ------------------------------------------------------------ 斯巴达连击
    def _spartan_hits_for(self, pos: tuple[int, int]) -> int:
        return self._spartan_hits if self._spartan_pos == pos else 0

    def _spartan_need_for(self, pos: tuple[int, int]) -> int:
        """H35：该位置的斯巴达还需要几下；完整 S=5，初次识别即裂纹 C=1。"""
        if self._spartan_pos == pos:
            return max(1, int(self._spartan_need))
        return SPARTAN_HITS_TO_BREAK

    def _spartan_combo_action(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """H35：连击打到 need 下；打满后画面未消失先返回 wait/spartan_confirm_hold（防 fallback 抢拍）。"""
        sp = self._spartan_pos
        if sp is None or sp in self._exhausted:
            return None
        need = max(1, int(self._spartan_need))
        adjacent = abs(sp[0] - r) + abs(sp[1] - c) == 1
        if not adjacent:
            return None
        cell = int(self._cell_type(state.grid, state.rows, state.cols, sp[0], sp[1]))
        if self._spartan_hits >= need:
            # H35：第 5 下（或裂纹第 1 下）已发出，等 2 帧视觉清除；期间必须原地等待，
            # 绝不落入 _fallback_action 的 breakout_side / 吃道具 / 环境箱。
            if not is_walkable(cell):
                return HoundsAction('wait', 'spartan_confirm_hold')
            return None
        if not (0 < self._spartan_hits < need):
            return None
        dr, dc = sp[0] - r, sp[1] - c
        if dr == 1:
            kind = 'dig_down'
        elif dr == -1:
            kind = 'dig_up'
        elif dc == -1:
            kind = 'dig_left'
        else:
            kind = 'dig_right'
        reason = 'break_spartan' if self._spartan_hits + 1 >= need else 'hit_spartan'
        return HoundsAction(kind, reason)

    # ------------------------------------------------------------ 地刺 / 石榴
    def _leave_spike(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        rows, cols, grid = state.rows, state.cols, state.grid
        options: list[tuple[float, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if is_walkable(cell):
                options.append((2.0, HoundsAction(move_name, 'spike_escape')))
            elif self._dig_cost(state, (r, nc), cell) > 0.0:
                options.append((1.4, HoundsAction(dig_name, 'spike_escape_dig')))
        if options:
            options.sort(key=lambda item: item[0], reverse=True)
            return options[0][1]
        if r - 1 >= 0 and self._dig_cost(state, (r - 1, c), int(grid[r - 1][c])) > 0.0:
            return HoundsAction('dig_up', 'spike_escape_up')
        return HoundsAction('jump', 'spike_escape_jump')

    def _plan_to_collectible(self, state: HoundsState, relaxed: bool = False,
                             max_cost: float = 1e9,
                             targets: tuple[int, ...] | None = None,
                             approach_neighbors: bool = False) -> HoundsAction | None:
        """0.3.18 H23：安全最短路去最近石榴/问号币；目标头顶不安全时改为先走到其相邻安全格
        （下一帧由 _adjacent_collectible_action 吃一口就撤）。"""
        if state.dog_pos is None:
            return None
        rows, cols, grid = state.rows, state.cols, state.grid
        if targets is None:
            targets = (int(HoundCell.POMEGRANATE), int(HoundCell.COIN))
        tset = set(int(t) for t in targets)
        reach = self._reach_map(state, relaxed=relaxed)
        start = state.dog_pos
        best: tuple[tuple[float, int, int], str, int] | None = None
        for (r, c), (cost, first) in reach.items():
            if not first or (r, c) == start or cost > max_cost:
                continue
            cell = int(grid[r][c])
            if cell not in tset:
                continue
            if not relaxed and not self._walk_in_safe(state, r, c):
                continue
            cand = ((cost, 0 if cell == int(HoundCell.POMEGRANATE) else 1,
                     abs(r - start[0]) + abs(c - start[1])), first, cell)
            act_probe = self._action_for_step(state, first)
            if act_probe is not None and self._pocket_blocks_collectible(state, start[0], start[1], act_probe):
                continue   # H37：不为道具偏离封路口袋唯一出口
            if best is None or cand[0] < best[0]:
                best = cand
        # 目标被悬块压住/直走不安全：走到目标四邻的可达安全格，下一帧做相邻吃
        if approach_neighbors:
            for r in range(rows):
                for c in range(cols):
                    cell = int(grid[r][c])
                    if cell not in tset:
                        continue
                    for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                        if not (0 <= nr < rows and 0 <= nc < cols) or (nr, nc) == start:
                            continue
                        got = reach.get((nr, nc))
                        if got is None or not got[1]:
                            continue
                        cost, first = got
                        if cost > max_cost:
                            continue
                        cand = ((cost + 0.25, 0 if cell == int(HoundCell.POMEGRANATE) else 1,
                                 abs(nr - start[0]) + abs(nc - start[1])), first, cell)
                        act_probe = self._action_for_step(state, first)
                        if act_probe is not None and self._pocket_blocks_collectible(
                                state, start[0], start[1], act_probe):
                            continue
                        if best is None or cand[0] < best[0]:
                            best = cand
        if best is None:
            return None
        act = self._action_for_step(state, best[1])
        if act is None:
            return None
        reason = 'pomegranate_path' if best[2] == int(HoundCell.POMEGRANATE) else 'item_path'
        return HoundsAction(act.kind, reason)

    def _plan_to_pomegranate(self, state: HoundsState, relaxed: bool = False) -> HoundsAction | None:
        return self._plan_to_collectible(state, relaxed=relaxed, targets=(int(HoundCell.POMEGRANATE),))

    def _plan_drop_support(self, state: HoundsState) -> HoundsAction | None:
        """0.3.9 H11：石榴在上方够不到时，计划去打碎它下方最近的可挖块（支撑块），让石榴掉下来。

        只考虑能站在支撑块四邻（空格/可达格）且该站位不在悬块下的方案；返回走到站位的第一步，
        已经站在站位时直接 dig_* 支撑块。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        if state.dog_pos is None:
            return None
        dr, dc = state.dog_pos
        reach = self._reach_map(state)
        best: tuple[float, str | None, HoundsAction] | None = None
        for pr in range(rows):
            for pc in range(cols):
                if int(grid[pr][pc]) != int(HoundCell.POMEGRANATE):
                    continue
                sr = pr + 1
                if sr >= rows:
                    continue
                # 石榴下方可以隔空几格，但只支持正下方最近一块可挖支撑
                while sr < rows and is_walkable(int(grid[sr][pc])) and int(grid[sr][pc]) != int(HoundCell.POMEGRANATE):
                    sr += 1
                if sr >= rows:
                    continue
                support_cell = int(grid[sr][pc])
                test_from = (sr, pc - 1) if pc - 1 >= 0 else (sr, pc + 1)
                if self._dig_cost(state, (sr, pc), support_cell, from_pos=test_from) <= 0.0:
                    continue
                for (tr, tc, kind) in ((sr, pc - 1, 'dig_right'), (sr, pc + 1, 'dig_left'), (sr + 1, pc, 'dig_up')):
                    if not (0 <= tr < rows and 0 <= tc < cols):
                        continue
                    if (tr, tc) == (pr, pc):
                        continue
                    if (tr, tc) != (dr, dc):
                        if not self._walk_in_safe(state, tr, tc):
                            continue
                        got = reach.get((tr, tc))
                        if got is None or not got[1]:
                            continue
                        cost, first = got
                        act = self._action_for_step(state, first)
                        if act is None:
                            continue
                        act = HoundsAction(act.kind, 'fruit_support_path')
                        score = cost + 0.1 * abs(sr - dr)
                        if best is None or score < best[0]:
                            best = (score, first, act)
                    else:
                        # 已经站在支撑块旁边：直接挖
                        if kind not in ('dig_left', 'dig_right', 'dig_up'):
                            continue
                        act = HoundsAction(kind, 'break_fruit_support')
                        score = 0.1 * abs(sr - dr)
                        if best is None or score < best[0]:
                            best = (score, None, act)
        return best[2] if best is not None else None

    # ------------------------------------------------------------ 记账
    def note_action(self, action: HoundsAction) -> None:
        """操作层在「确实发出动作」后调用：统计同格同方向连续失败、限频跳。"""
        if action.kind == 'jump':
            self._last_jump_at = time.monotonic()
        if action.kind not in ('move_left', 'move_right'):
            # 0.3.13 H17：跳/等待/挖不重置「同格同向横移失败」计数。深度67 卡死时 move_left 与
            # stuck_jump 交替发出，旧版每次 jump 把计数清零 → 永远到不了 MOVE_FAIL_LIMIT(3)，
            # 同一方向撞墙式重试 17.6s。格位变化或换方向时才由下面的 pos/kind 比较自然清零。
            return
        if self._last_dog_cell is None:
            return
        pos = self._last_dog_cell
        if action.kind == self._last_sent_kind and pos == self._last_sent_pos:
            self._same_send_count += 1
        else:
            self._last_sent_kind = action.kind
            self._last_sent_pos = pos
            self._same_send_count = 1
        # H38：横移连续失败 2 次，且已知出口在反方向 → 短时拉黑「远离出口」的那侧
        if (self._same_send_count >= H38_MOVE_FAIL_BLACKLIST
                and self._pocket_active and self._pocket_exit_col is not None):
            exit_dir = (1 if self._pocket_exit_col > pos[1]
                        else (-1 if self._pocket_exit_col < pos[1] else 0))
            act_dir = 1 if action.kind == 'move_right' else -1
            if exit_dir != 0 and act_dir == -exit_dir:
                self._move_block_until[(pos, action.kind)] = time.monotonic() + H38_OPPOSITE_BLOCK_S
        if self._same_send_count >= MOVE_FAIL_LIMIT:
            self._move_block_until[(pos, action.kind)] = time.monotonic() + MOVE_BLOCK_S
            self._same_send_count = 0

    def note_dig_executed(self, r: int, c: int, cell_type: int | None = None) -> None:
        """操作层在确实发出一次挖掘后调用，累计斯巴达/百层/通用无敌块计数。"""
        if cell_type is None:
            cell_type = int(HoundCell.SPARTAN)
        cell_type = int(cell_type)
        pos = (r, c)
        if is_spartan(cell_type):
            if self._spartan_pos == pos and self._spartan_hits > 0:
                self._spartan_hits += 1
            else:
                self._spartan_pos = pos
                # H35：初始画面已是裂纹 C → 只需 1 下；初始完整紫火心 S → 5 下
                self._spartan_need = (1 if cell_type == int(HoundCell.SPARTAN_CRACKED)
                                      else SPARTAN_HITS_TO_BREAK)
                self._spartan_hits = 1
            self._spartan_clear_frames = 0
            self._spartan_over_frames = 0
            self._spartan_last_dig_at = time.monotonic()
            return
        # 斯巴达受击后视觉常把它改判成普通块/硬块：仍算续击，否则永远打不满 5 下
        if (self._spartan_pos == pos and 0 < self._spartan_hits < max(1, self._spartan_need)
                and not is_walkable(cell_type) and not is_layer(cell_type)):
            self._spartan_hits += 1
            self._spartan_clear_frames = 0
            self._spartan_over_frames = 0
            self._spartan_last_dig_at = time.monotonic()
            return
        if is_layer(cell_type):
            if self._layer_pos == pos:
                self._layer_hits += 1
            else:
                self._layer_pos = pos
                self._layer_hits = 1
            return
        if not is_walkable(cell_type) and cell_type != int(HoundCell.DOG):
            if self._dig_pos == pos:
                self._dig_hits += 1
            else:
                self._dig_pos = pos
                self._dig_hits = 1

    def _sync_tracking(self, state: HoundsState, dog_r: int, dog_c: int) -> None:
        rows, cols, grid = state.rows, state.cols, state.grid
        if self._spartan_pos is not None:
            sr, sc = self._spartan_pos
            tgt = self._cell_type(grid, rows, cols, sr, sc)
            adjacent = abs(sr - dog_r) + abs(sc - dog_c) <= 2
            if is_walkable(tgt):
                # 斯巴达受击变暗偶尔会被读成空格：连续 2 帧为空才信它真碎了
                self._spartan_clear_frames += 1
                if self._spartan_clear_frames >= SPARTAN_CONFIRM_FRAMES or not adjacent:
                    self._reset_spartan()
            elif not adjacent:
                self._reset_spartan()
            elif self._spartan_hits >= max(1, int(self._spartan_need)):
                self._spartan_over_frames += 1
                if self._spartan_over_frames >= SPARTAN_CONFIRM_FRAMES:
                    # 0.3.16 H22：5 次「发包」不等于 5 次命中！17:06 局连发 5 下后 C 仍在盘面，
                    # 旧逻辑把它加入 _exhausted 永久拉黑 → 68s 无路可走连掉 2 命。
                    # 只要画面仍是斯巴达（S/C）就绝不拉黑：把连击重置到 need-1，下一帧继续补最后一下。
                    # H35：裂纹 need=1 时重置到 0，让寻路重新按 1 下成本安排补刀。
                    self._spartan_hits = max(0, int(self._spartan_need) - 1)
                    self._spartan_clear_frames = 0
                    self._spartan_over_frames = 0
            else:
                self._spartan_clear_frames = 0
                self._spartan_over_frames = 0

        if self._layer_pos is not None:
            if self._cell_type(grid, rows, cols, *self._layer_pos) != int(HoundCell.LAYER):
                self._reset_layer()
            elif self._layer_hits >= LAYER_MAX_ATTEMPTS:
                self._blocked_layers.add(self._layer_pos)
                self._reset_layer()

        if self._dig_pos is not None:
            if is_walkable(self._cell_type(grid, rows, cols, *self._dig_pos)):
                self._dig_pos = None
                self._dig_hits = 0
            elif self._dig_hits >= INVINCIBLE_DIG_LIMIT:
                self._mark_invincible(self._dig_pos)
                self._dig_pos = None
                self._dig_hits = 0

        if self._invincible:
            now_inv = time.monotonic()
            self._invincible = {
                pos for pos in self._invincible
                if not is_walkable(self._cell_type(grid, rows, cols, *pos))
                and (now_inv - self._invincible_at.get(pos, 0.0)) < INVINCIBLE_TTL_S
            }
            self._invincible_at = {k: v for k, v in self._invincible_at.items() if k in self._invincible}
        if self._blocked_layers:
            self._blocked_layers = {
                pos for pos in self._blocked_layers
                if self._cell_type(grid, rows, cols, *pos) == int(HoundCell.LAYER)
            }

    def _reset_spartan(self) -> None:
        self._spartan_pos = None
        self._spartan_hits = 0
        self._spartan_need = SPARTAN_HITS_TO_BREAK
        self._spartan_clear_frames = 0
        self._spartan_over_frames = 0
        self._spartan_last_dig_at = 0.0

    def _reset_layer(self) -> None:
        self._layer_pos = None
        self._layer_hits = 0

    def _remember_lateral(self, action: HoundsAction) -> None:
        if action.kind in ('move_left', 'dig_left'):
            self._prev_dir = -1
        elif action.kind in ('move_right', 'dig_right'):
            self._prev_dir = 1
        elif action.kind in ('drop', 'dig_down', 'dig_up'):
            self._prev_dir = 0