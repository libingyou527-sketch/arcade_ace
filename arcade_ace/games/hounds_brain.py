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
    SPIKE_TRAP = 14  # 0.3.23 H40：200 层以下双蓝火刺砖机关（1×1 不可破坏；邻格为触发/刺面危险格）
    SHELTER = 15     # 0.3.25 H49：透明保护格（金羊毛护盾受掉落方块伤害后化成可站立实体方块）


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
# 0.3.23 H40–H44：200 层以下双蓝火刺砖机关（固定不可破坏 1×1 机关，邻格踩入触发、尖刺延时刺出后收回）
TRAP_HOLD_S = 1.8                     # 自触发后保守等待尖刺伸出+收回窗口；期间所有邻格禁止再踏入
TRAP_EXT_VIS_HOLD_S = 0.7             # 视觉若明确报伸出态（ext_mask≠0）的短保持
TRAP_MEMORY_S = 1.2                   # 视觉单帧漏检机关块的短期记忆，防闪烁时狗误入邻格
TRAP_DANGER_PENALTY = 600.0           # 触发格/刺面邻格仅作最后通路（比绕路/挖块贵得多）
TRAP_DEADLY_PENALTY = 2000.0
TRAP_MASK_ALL = 0b1111
# 0.3.25 H47/H48：斯巴达失败短冷却 + 跳上 1 格高方块脱困
SPARTAN_FAIL_CYCLES_MAX = 2
SPARTAN_COOLDOWN_S = 0.9
JUMP_CLIMB_COST = 2.5
# 0.3.26 H51–H53：跳墙提交锁、抬头挖安全闸、无进展看门狗
JUMP_COMMIT_S = 0.55
DROP_STALL_S = 0.45
DROP_PHANTOM_S = 2.5
MOVE_PHANTOM_S = 2.5
OVERHEAD_DIG_MAX_ATTEMPTS = 2
OVERHEAD_DIG_COOLDOWN_S = 2.5
# 0.3.27 H54–H57：紧迫悬块让位提交锁、二段逃生、头顶下落块列记忆、长按重试资格
OVERHEAD_FALL_MEMORY_S = 0.7
# 0.3.28 H58–H60：目标格横移拉黑+探针、能量感知护盾退场、挖掘无进展看门狗
MOVE_TARGET_BLOCK_S = 2.0
MOVE_FAIL_PROBE_HOLD_S = 2.5
DIG_NO_PROGRESS_ATTEMPTS = 3
DIG_NO_PROGRESS_WINDOW_S = 0.45
DIG_BLOCK_S = 1.5
SHELTER_HOLD_MAX_S = 0.9
# 0.3.29 H61–H64：护盾静态悬块独立计时 / 无响应帧不记账 / 100层前贪吃安全闸 / H55 二段逃生提交锁
SHELTER_STATIC_CONFIRM_S = 0.40
SHELTER_HOLD_HARD_MAX_S = 1.6
DIG_LONG_PROBE_COOLDOWN_S = 1.0
DIG_LONG_REPEAT_BLOCK_S = 3.0
LIFE_RECOVERY_WINDOW_S = 0.25
SECONDARY_COMMIT_S = 0.45
SECONDARY_OSC_WINDOW_S = 1.0
SECONDARY_OSC_FLIPS = 2
# 0.3.30 H65–H68：护盾安全横向逃生 / 低能量保命
LOW_ENERGY_POMEGRANATE_MAX = 15.0


def sent_no_move_escalation_action(kind: str, r: int, c: int, cols: int,
                                   left_safe: bool = True,
                                   right_safe: bool = True) -> HoundsAction | None:
    """0.3.30 H67 / 0.3.31 H69–H70：连续发键无位移时选择升级动作（纯函数，便于单测）。

    H70：左右安全标志由策略层按目标列落点/顶部落块/抖动/刺陷阱/拉黑检查给出；
    两侧都不安全时返回 None（不升级跳，避免从原地跳进更危险列）；默认 True 保持旧调用兼容。
    原方向是右/左 → 优先同方向跳离，原方向不安全才尝试另一侧；等待卡住 → 有安全侧则跳；
    已是跳类返回 None（不叠跳）。
    """
    if kind in ('jump', 'jump_left', 'jump_right'):
        return None
    can_right = bool(right_safe) and c + 1 < cols
    can_left = bool(left_safe) and c - 1 >= 0
    if kind in ('move_right', 'dig_right'):
        if can_right:
            return HoundsAction('jump_right', 'sent_no_move_escape')
        if can_left:
            return HoundsAction('jump_left', 'sent_no_move_escape')
        return None
    if kind in ('move_left', 'dig_left'):
        if can_left:
            return HoundsAction('jump_left', 'sent_no_move_escape')
        if can_right:
            return HoundsAction('jump_right', 'sent_no_move_escape')
        return None
    if can_right:
        return HoundsAction('jump_right', 'sent_no_move_escape')
    if can_left:
        return HoundsAction('jump_left', 'sent_no_move_escape')
    return None


def sent_no_move_dig_excluded(kind: str, cell: int) -> bool:
    """0.3.30 H67：斯巴达 5 连击 / 百层石块故意原地连打，不计入已发键无位移。"""
    return bool(kind.startswith('dig') and (is_spartan(int(cell)) or is_layer(int(cell))))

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
    # 0.3.25 H49：SHELTER 可站立（狗可进入/站在透明保护格里），但对下落方块仍是实体阻挡物。
    return int(cell) in (int(HoundCell.EMPTY), int(HoundCell.POMEGRANATE),
                         int(HoundCell.COIN), int(HoundCell.SHELTER))


def is_shelter(cell: int) -> bool:
    return int(cell) == int(HoundCell.SHELTER)


def executor_ignores_wait(kind: str) -> bool:
    """H46：wait 是「本帧不出招」不是指令，操作层不得刷新 _last_cmd_at/_last_action_key。"""
    return str(kind) == 'wait'


def is_spike(cell: int) -> bool:
    """地刺/陷阱 + 0.3.23 H40 双蓝火刺砖机关块：不可落入、不可挖，踩入邻格要立刻离开。"""
    return int(cell) in (int(HoundCell.SPIKE), int(HoundCell.SPIKE_TRAP))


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
    spike_traps: list[tuple[int, int, int, int]] = field(default_factory=list)  # H40：[(r,c,mask,ext)] 刺砖机关
    dog_sheltered: bool = False  # 0.3.25 H49：狗当前在透明保护格内（金羊毛护盾化方块）
    shelter_cells: tuple[tuple[int, int], ...] = field(default_factory=tuple)  # H49：本帧识别到的透明格坐标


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
        # 0.3.25 H47：斯巴达失败看门狗（不永久拉黑；短冷却让位给口袋出口/另一侧通路）
        self._spartan_fail_cycles: int = 0
        self._spartan_full_need: set[tuple[int, int]] = set()   # 初始 C 但 1 下未清 → 升级按 5 下
        self._spartan_cooldown_until: dict[tuple[int, int], float] = {}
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
        # 0.3.26 H51：跳墙提交锁（发出 jump_left/jump_right 后等待落地，期间不反向取消）
        self._jump_commit: dict | None = None
        # 0.3.26 H52：抬头挖次数限制（同一头顶格最多 2 次，未破短冷却）
        self._overhead_dig_pos: tuple[int, int] | None = None
        self._overhead_dig_count: int = 0
        self._overhead_spent: dict[tuple[int, int], float] = {}
        self._dog_cell_streak: int = 0
        # 0.3.27 H56：头顶直接位短时下落记忆（同一头顶位/同列 0.7s）；H57 标识本帧 gap0 横移逃生
        self._overhead_fall_mem: dict[tuple[int, int], float] = {}
        self._overhead_prev_obs: tuple[tuple[int, int], int] | None = None
        self._overhead_mem_col: int | None = None
        self._overhead_fall_hit_cell: int | None = None
        self._last_overhead_gap: int | None = None
        # 0.3.26 H53：无进展看门狗（按深度记忆，滚屏/深度变化清空）
        self._last_state_depth: int = 0
        self._drop_watch: dict | None = None
        self._drop_phantom: set[tuple[int, int]] = set()
        self._drop_phantom_until: dict[tuple[int, int], float] = {}
        self._phantom_move_until: dict[tuple[tuple[int, int], str], float] = {}
        # 0.3.28 H58：横移失败目标格拉黑（逐格，非方向）与失败后一次挖掘探针；格类型变化记忆
        self._move_target_blocked: dict[tuple[int, int], float] = {}
        self._move_probe_done_until: dict[tuple[int, int], float] = {}
        self._dig_probe_pending: tuple[tuple[int, int], tuple[int, int], str] | None = None
        self._cell_prev_type: dict[tuple[int, int], int] = {}
        self._cell_changed_until: dict[tuple[int, int], float] = {}
        # 0.3.28 H59：透明护盾格等待计时
        self._shelter_hold_since: float = 0.0
        # 0.3.28 H60：挖掘无进展看门狗（非斯巴达/百层格）与拉黑
        self._dig_watch: dict | None = None
        self._dig_long_pending: tuple[tuple[int, int], str] | None = None
        # 0.3.30 H68：最近一次石榴被安全闸拒绝的原因（便于 ring/单测验证）
        self._pomegranate_reject_reason: str = ''
        self._dig_blocked: dict[tuple[int, int], float] = {}
        # 0.3.29 H61：护盾内正上方格独立稳定计时（不再随假滚屏/坐标缓存重置）
        self._shelter_above_since: float = 0.0
        self._shelter_above_sig: tuple[int, ...] | None = None
        # 0.3.29 H62：掉命恢复窗口 + H60 长探针冷却/重复计数
        self._last_state_lives: int | None = None
        self._last_state_stable: bool = True
        self._life_recovery_until: float = 0.0
        self._dig_long_cooldown_until: dict[tuple[int, int], float] = {}
        self._dig_long_counts: dict[tuple[int, int], int] = {}
        # 0.3.29 H64：H55 二段逃生方向提交锁 + 同排反向翻转记录
        self._secondary_lock_dir: int = 0
        self._secondary_lock_until: float = 0.0
        self._secondary_flip_hist: list[tuple[float, int, int]] = []
        # 0.3.29 H63：护盾刚消失后的短保护窗（不在窗口内盲吃悬块下方道具）
        self._shelter_lost_until: float = 0.0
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
        self._pocket_best_target: tuple[int, int] | None = None
        self._pocket_options: list[dict] = []
        self._pocket_diag: dict = {}
        # 0.3.25 H49：透明格消失 2 帧确认计数
        self._shelter_lost_frames: int = 0
        self._sheltered_prev: bool = False
        # 0.3.23 H40–H44：刺砖机关状态机（机关位置记忆/方向/自触发延时保持/危险格集合）
        self._trap_known: dict[tuple[int, int], float] = {}
        self._trap_masks: dict[tuple[int, int], int] = {}
        self._trap_hold_until: dict[tuple[int, int], float] = {}
        self._trap_emitters: set[tuple[int, int]] = set()
        self._trap_danger: dict[tuple[int, int], dict] = {}

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: HoundsState) -> HoundsAction:
        rows, cols, grid = state.rows, state.cols, state.grid
        self._last_overhead_gap = None
        self._last_state_stable = bool(state.stable)
        if state.dog_pos is None:
            return HoundsAction('wait', 'unstable' if not state.stable else 'no_dog')
        r, c = state.dog_pos
        if not (0 <= r < rows and 0 <= c < cols):
            return HoundsAction('wait', 'dog_out_of_grid')

        now_mono = time.monotonic()
        # 0.3.29 H62：掉命后清 H57/H58/H60 临时状态并给 0.25s 恢复窗口（无响应帧不记账/不探针）
        if self._last_state_lives is not None and state.lives is not None \
                and int(state.lives) != int(self._last_state_lives):
            self._reset_after_life_change(now_mono)
        if state.lives is not None:
            self._last_state_lives = int(state.lives)
        # 0.3.26 H53：深度变化/滚屏后清空“假可落/假可走格”记忆（同一屏幕坐标在新盘面含义已变）
        depth_changed = bool(self._last_state_depth and int(state.depth) != int(self._last_state_depth))
        if depth_changed:
            self._drop_phantom.clear()
            self._drop_phantom_until.clear()
            self._phantom_move_until.clear()
            self._move_target_blocked.clear()
            self._move_probe_done_until.clear()
            self._dig_probe_pending = None
            self._cell_prev_type.clear()
            self._cell_changed_until.clear()
            self._dig_watch = None
            self._dig_long_pending = None
            self._dig_blocked.clear()
            self._dig_long_cooldown_until.clear()
            self._dig_long_counts.clear()
            self._secondary_lock_dir = 0
            self._secondary_lock_until = 0.0
            self._secondary_flip_hist = []
            self._overhead_fall_mem.clear()
            self._overhead_prev_obs = None
            self._overhead_mem_col = None
        # H53：假可落格 2.5s 到期自动解除（同深度内若盘面已变可重新尝试下落）
        for _dp, _du in list(self._drop_phantom_until.items()):
            if now_mono >= float(_du):
                self._drop_phantom.discard(_dp)
                self._drop_phantom_until.pop(_dp, None)
        self._last_state_depth = int(state.depth)

        # 0.3.26 H53：drop 看门狗——连续下发 drop 但狗格与深度都不动，判定正下方实际不可落
        if self._drop_watch is not None:
            w = self._drop_watch
            if (r, c) != tuple(w['pos']) or int(state.depth) != int(w['depth']):
                self._drop_watch = None
            elif now_mono - float(w['since']) >= DROP_STALL_S:
                br = int(w['pos'][0]) + 1
                if br < rows:
                    self._drop_phantom.add((br, c))
                    self._drop_phantom_until[(br, c)] = now_mono + DROP_PHANTOM_S
                self._drop_watch = None

        # 0.3.26 H51：跳墙提交锁——空中/翻墙过渡帧不反向取消；到达落点提前结束；
        # 仍在起点且无立即头顶/机关/激光威胁时静默等待；超时才算失败并允许重试/换路。
        if self._jump_commit is not None:
            jc = self._jump_commit
            if now_mono >= float(jc['until']):
                self._jump_commit = None
            else:
                origin = tuple(jc['origin'])
                landing = tuple(jc['landing'])
                here = (r, c)
                if here == landing:
                    self._jump_commit = None
                    self._same_send_count = 0
                elif here != origin:
                    # 翻墙途中狗常短暂投影到墙格/上格，视觉格不可信 → 一律静默等落地，绝不发反向键
                    return HoundsAction('wait', 'jump_commit')
                else:
                    shake_here = self._shaking_info.get(c)
                    emergency = bool(
                        (self.avoid_laser and state.laser_cols and c in set(state.laser_cols))
                        or self._is_trap_danger(r, c)
                        or self._unknown_overhead(grid, r, c) is not None
                        or (shake_here is not None and int(shake_here[0]) < r))
                    if not emergency:
                        return HoundsAction('wait', 'jump_commit')
                    self._jump_commit = None

        prev_dog_cell = self._last_dog_cell
        if self._last_dog_cell == (r, c):
            self._dog_cell_streak += 1
        else:
            self._dog_cell_streak = 1
        self._last_dog_cell = (r, c)
        self._maybe_reset_scroll_caches(state, depth_changed=depth_changed)
        self._update_traps(state, r, c)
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

        # 0.3.23 H41/H43：踩进刺砖邻格（触发格/刺面）→ 下一帧立刻往远离机关且非危险格逃；
        # 自触发后该机关四邻格在 TRAP_HOLD_S 内按 deadly 处理，不再让寻路/逃生走回去。
        if self._is_trap_danger(r, c):
            trap_esc = self._trap_escape(state, r, c)
            if trap_esc is not None:
                if trap_esc.kind != 'wait':
                    self._remember_lateral(trap_esc)
                return trap_esc

        if is_spike(int(grid[r][c])):
            escape = self._leave_spike(state, r, c)
            if escape is not None:
                self._remember_lateral(escape)
                return escape

        # 0.3.25 H49：透明保护格（金羊毛护盾受掉落方块伤害化成可站立方块）：
        # 狗在格内时，若头顶有落块/未知悬格/抖动/正在下落 → 留在格内等待，禁止抬头挖/横移/下落；
        # 激光与地刺刺砖不享受该保护（上面已优先处理）。透明格消失需连续 2 帧确认才恢复普通状态。
        cell_here = int(grid[r][c])
        in_shelter = (bool(getattr(state, 'dog_sheltered', False))
                      or cell_here == int(HoundCell.SHELTER)
                      or (r, c) in set(getattr(state, 'shelter_cells', ()) or ()))
        if in_shelter:
            self._sheltered_prev = True
            self._shelter_lost_frames = 0
        elif getattr(self, '_sheltered_prev', False):
            self._shelter_lost_frames = int(getattr(self, '_shelter_lost_frames', 0)) + 1
            if self._shelter_lost_frames >= 2:
                self._sheltered_prev = False
        sheltered_eff = bool(self._sheltered_prev and self._shelter_lost_frames < 2)
        # 0.3.28 H59：护盾受击固化成实体块时会把狗挤到相邻格；检测到「上一格已非可走/透明格」
        # 立即清掉护盾等待与旧横移/振荡上下文，避免继续按护盾内旧状态空等。
        if (sheltered_eff and prev_dog_cell is not None and tuple(prev_dog_cell) != (r, c)):
            pr, pc = int(prev_dog_cell[0]), int(prev_dog_cell[1])
            prev_cell = self._cell_type(grid, rows, cols, pr, pc)
            if not is_walkable(prev_cell) and not is_shelter(prev_cell):
                self._sheltered_prev = False
                self._shelter_lost_frames = 2
                sheltered_eff = False
                self._shelter_hold_since = 0.0
                self._shelter_above_since = 0.0
                self._shelter_above_sig = None
                self._prev_dir = 0
                self._same_send_count = 0
                self._osc_hist = []
                self._osc_forbid_cols = set()
                self._commit_pos = None
                self._commit_until = 0.0
                self._last_overhead_gap = None
        if not sheltered_eff:
            self._shelter_hold_since = 0.0

        self._sync_tracking(state, r, c)
        self._expire_move_blocks()
        self._update_oscillation(r, c)
        self._update_pocket(state, r, c)
        # 0.3.27 H56：更新头顶下落列记忆（上一帧实块→本帧空格/硬块 或 未知/金币占位）
        self._update_overhead_fall_memory(state, r, c, self._trap_now(state))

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
        # 0.3.27 H56：短时头顶下落记忆——上一帧实块下落后本帧视觉跳成 HARD/EMPTY 时仍按 gap0 确认威胁处理
        fall_mem_cell = self._overhead_fall_hit_cell
        if fall_mem_cell is not None and (threat is None or threat[0] > 0):
            threat = (0, int(fall_mem_cell))
        # H45：头顶同列块正在抖动 = 即将下落（游戏下落前抖动），必须按确认下落绕过 H13 风险提交立刻逃；
        # 静态悬块（无抖动命中）仍保留风险提交，避免 Depth116 历史用例回归乒乓。
        shake_above = bool(shake_here is not None and int(shake_here[0]) < r)
        overhead_soft = bool(r > 0 and is_soft(int(grid[r - 1][c])))
        overhead_shaking = bool(shake_here is not None and int(shake_here[0]) == r - 1)
        # H52：头抬挖必须同时满足「正上方紧贴普通软块 + 该块本帧确认抖动 + 狗位连续 2 帧稳定」；
        # OTHER/COIN 是 H32 的下落占位格，绝不能当可挖普通块（H50 曾因此对 COIN 抬头挖 40ms 后掉命）。
        allow_overhead_dig_up = bool(
            self._dog_cell_streak >= 2 and overhead_soft and overhead_shaking
            and not sheltered_eff and r > 0)
        confirmed_here = bool(unknown_above is not None or shake_above or fall_mem_cell is not None)
        # H25/H33：帧间下落跟踪（提前算好供透明格保护判断复用）
        falling = self._motion.falling_cols(grid, (r, c))
        dog_fall = falling.get(c)
        if sheltered_eff and (threat is not None or shake_above or dog_fall is not None):
            # 0.3.30 H65：取消固定 0.9s/1.6s 定时离场与“无条件等待压过横向逃生”。
            # 护盾内头顶 gap<=1/未知/抖动/正在下落时：左右存在「可走且目标列上方无悬块」的
            # 安全列 → 立即横移逃生（180ms 长按）；左右都不可逃才留盾等待，不设强制离场。
            # 能量已低且无安全横移口时，才尝试向下落/挖一格，绝不横向送死。
            now_shelter = time.monotonic()
            if self._shelter_hold_since <= 0.0:
                self._shelter_hold_since = now_shelter
            hold_for = now_shelter - self._shelter_hold_since
            confirmed_now = bool(confirmed_here or shake_above or dog_fall is not None)
            energy_low = (state.energy is not None
                          and float(state.energy) <= float(self.energy_warn_seconds))
            danger_close = bool(
                confirmed_now
                or (threat is not None and int(threat[0]) <= 1)
                or (dog_fall is not None and int(dog_fall[0]) <= 1))
            if danger_close:
                lateral = self._shelter_lateral_escape(state, r, c)
                if lateral is not None:
                    self._remember_lateral(lateral)
                    return lateral
                if energy_low and r + 1 < rows:
                    below_s = int(grid[r + 1][c])
                    if (is_walkable(below_s) and not is_spike(below_s)
                            and not self._is_trap_danger(r + 1, c)
                            and not self._is_trap_emitter(r + 1, c)):
                        self._prev_dir = 0
                        return HoundsAction('drop', 'shelter_energy_exit')
                    if is_diggable_once(below_s):
                        cost_s = self._dig_cost(state, (r + 1, c), below_s, from_pos=(r, c))
                        if 0.0 < cost_s <= 1.0:
                            self._prev_dir = 0
                            return HoundsAction('dig_down', 'shelter_energy_exit')
            return HoundsAction('wait', 'shelter_hold')
        else:
            if self._shelter_hold_since > 0.0 or self._sheltered_prev:
                self._shelter_lost_until = time.monotonic() + 0.5
            self._shelter_hold_since = 0.0
            self._shelter_above_since = 0.0
            self._shelter_above_sig = None
        immediate = (threat is not None and threat[0] <= 1) or shake_above
        if immediate:
            esc_threat = threat or (0, int(shake_here[1]))
            # H33：确认下落（头顶 ? / 帧间下移 / H56 列记忆）必须立即逃，不被 H13 提交压住；静态悬块仍保留提交抑制
            if confirmed_here or not self._commit_active(r, c):
                # H50/H52：抬头挖只作为「紧贴软块确认抖动 + 狗位稳定 + 无左右/下落/跳逃生」的最后手段
                escape = self._escape_overhead(
                    state, r, c, esc_threat, confirmed_fall=confirmed_here,
                    allow_dig_up=allow_overhead_dig_up, allow_secondary=True)
                if escape is not None:
                    self._mark_gap0_escape(escape, esc_threat)
                    if escape.kind != 'wait':
                        self._remember_lateral(escape)
                    return escape
            elif int(esc_threat[0]) == 0:
                # 0.3.27 H54：头顶紧贴悬块（gap=0）且存在“严格安全列”主逃生横移时，H13 风险提交必须让位；
                # gap≥1 静态悬块仍走原提交抑制，避免 Depth116 乒乓回归。
                escape = self._escape_overhead(
                    state, r, c, esc_threat, confirmed_fall=confirmed_here,
                    allow_dig_up=False, allow_secondary=False, lateral_only=True)
                if (escape is not None
                        and escape.kind in ('move_left', 'move_right', 'dig_left', 'dig_right')
                        and escape.reason == 'dodge_drop'):
                    self._mark_gap0_escape(escape, esc_threat)
                    self._remember_lateral(escape)
                    return escape
        elif self._commit_pos == (r, c):
            # 已到安全格（无头顶威胁），提交自然结束
            self._commit_pos = None
            self._commit_until = 0.0

        # 1b) 0.3.19 H25：视觉帧时间戳序列显示狗列正在下落且已进入 3 格内 →
        # H33：已确认正在下落，无条件打断提交/连挖，优先执行头顶逃生（结果换 reason 便于日志辨认）。
        if dog_fall is not None:
            escape = self._escape_overhead(state, r, c,
                                           (int(dog_fall[0]), int(dog_fall[1])),
                                           confirmed_fall=True, allow_dig_up=False)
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
            if (r + 1 < rows and is_walkable(int(below))
                    and (r + 1, c) not in self._drop_phantom
                    and not self._is_trap_danger(r + 1, c) and not self._is_trap_emitter(r + 1, c)):
                self._prev_dir = 0
                return HoundsAction('drop', 'falling_unstable')
            return HoundsAction('wait', 'unstable')

        # 3a) 0.3.28 H60：挖掘无进展看门狗——同一非斯巴达/非百层目标连续 3 次（或 ≥0.45s）
        # 无变化后，先补发一次加长挖掘探针；仍无变化由 _sync_tracking 拉黑 1.5s 换路。
        if self._dig_long_pending is not None:
            tp, tkind = self._dig_long_pending
            tr, tc = int(tp[0]), int(tp[1])
            tcell = self._cell_type(grid, rows, cols, tr, tc)
            if (abs(tr - r) + abs(tc - c) == 1 and not is_walkable(tcell)
                    and not is_spartan(tcell) and not is_layer(tcell)):
                self._dig_long_pending = None
                if self._dig_watch is not None and tuple(self._dig_watch.get('pos', ())) == (tr, tc):
                    self._dig_watch['pending'] = False
                self._remember_lateral(HoundsAction(tkind, 'dig_long_probe'))
                return HoundsAction(tkind, 'dig_long_probe')
            self._dig_long_pending = None

        # 3a2) 0.3.28 H58：横移连续失败后的目标格挖掘探针（只发一次；目标格已被拉黑 2.0s）。
        if self._dig_probe_pending is not None:
            ppos, ptgt, pkind = self._dig_probe_pending
            self._dig_probe_pending = None
            tr, tc = int(ptgt[0]), int(ptgt[1])
            if tuple(ppos) == (r, c) and abs(tr - r) + abs(tc - c) == 1:
                tcell = self._cell_type(grid, rows, cols, tr, tc)
                if (not is_spartan(tcell) and not is_layer(tcell)
                        and not is_shelter(tcell) and not self._is_trap_emitter(tr, tc)):
                    self._remember_lateral(HoundsAction(pkind, 'move_fail_probe'))
                    return HoundsAction(pkind, 'move_fail_probe')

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

        if (r + 1 < rows and is_walkable(int(below))
                and (r + 1, c) not in self._drop_phantom
                and not self._is_trap_danger(r + 1, c) and not self._is_trap_emitter(r + 1, c)):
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
                    and not self._is_invincible((r + 1, c))
                    and self._energy_dig_allowed(r + 1, c)):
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
        # H49：SHELTER 虽是狗可站立格，但对下落块是实体阻挡物，不能算「上方透空」
        return int(cell) in (int(HoundCell.EMPTY), int(HoundCell.DOG),
                             int(HoundCell.POMEGRANATE), int(HoundCell.COIN))

    # ------------------------------------------------------------ 0.3.23 H40–H44 刺砖机关状态机
    @staticmethod
    def _trap_now(state: HoundsState) -> float:
        ts = float(getattr(state, 'ts', 0.0) or 0.0)
        return ts if ts > 0.0 else time.monotonic()

    def _update_traps(self, state: HoundsState, r: int, c: int) -> None:
        """把视觉机关列表归一成「机关块 + 邻格危险集合 + 自触发延时保持」。

        - 机关方向 mask 未知（0）时按四向 0b1111，宁多绕路不冒险；
        - 狗踩进任意邻格即视为自己触发了该机关 → 四邻格进入 TRAP_HOLD_S 的 deadly 保持；
        - 视觉若给伸出态 ext_mask≠0 → 该机关 deadly 保持 TRAP_EXT_VIS_HOLD_S；
        - 机关块单帧闪丢用 TRAP_MEMORY_S 记忆兜底；滚屏时在 `_maybe_reset_scroll_caches` 清空。
        """
        now = self._trap_now(state)
        rows, cols = int(state.rows), int(state.cols)
        grid = state.grid
        seen: set[tuple[int, int]] = set()

        def _add(pos: tuple[int, int], mask: int, ext: int) -> None:
            if not (0 <= pos[0] < rows and 0 <= pos[1] < cols):
                return
            if mask == 0:
                mask = TRAP_MASK_ALL
            mask &= TRAP_MASK_ALL
            if mask == 0:
                mask = TRAP_MASK_ALL
            seen.add(pos)
            self._trap_known[pos] = now
            self._trap_masks[pos] = mask
            if ext:
                self._trap_hold_until[pos] = max(
                    self._trap_hold_until.get(pos, 0.0), now + TRAP_EXT_VIS_HOLD_S)
            for bit, (dr, dc) in enumerate(((-1, 0), (1, 0), (0, -1), (0, 1))):
                if not (mask & (1 << bit)):
                    continue
                nr, nc = pos[0] + dr, pos[1] + dc
                if 0 <= nr < rows and 0 <= nc < cols and (nr, nc) == (r, c):
                    self._trap_hold_until[pos] = max(
                        self._trap_hold_until.get(pos, 0.0), now + TRAP_HOLD_S)
                    break

        for item in list(getattr(state, 'spike_traps', ()) or ()):
            try:
                if len(item) < 2:
                    continue
                tr, tc = int(item[0]), int(item[1])
                mask = int(item[2]) if len(item) > 2 else 0
                ext = int(item[3]) if len(item) > 3 else 0
            except Exception:
                continue
            _add((tr, tc), mask, ext)
        # 兼容：视觉把格子标成 SPIKE_TRAP 但未填 spike_traps（或测试直接摆格）也登记成四向机关
        for rr in range(rows):
            for cc in range(cols):
                if int(grid[rr][cc]) == int(HoundCell.SPIKE_TRAP) and (rr, cc) not in seen:
                    _add((rr, cc), 0, 0)

        # 清理超期记忆/保持
        for pos in list(self._trap_known):
            if now - self._trap_known[pos] > TRAP_MEMORY_S:
                self._trap_known.pop(pos, None)
                self._trap_masks.pop(pos, None)
                self._trap_hold_until.pop(pos, None)
        self._trap_emitters = set(self._trap_known)

        danger: dict[tuple[int, int], dict] = {}
        for pos, last in self._trap_known.items():
            if now - last > TRAP_MEMORY_S:
                continue
            mask = int(self._trap_masks.get(pos, TRAP_MASK_ALL))
            deadly = now < float(self._trap_hold_until.get(pos, 0.0))
            for bit, (dr, dc) in enumerate(((-1, 0), (1, 0), (0, -1), (0, 1))):
                if not (mask & (1 << bit)):
                    continue
                nr, nc = pos[0] + dr, pos[1] + dc
                if not (0 <= nr < rows and 0 <= nc < cols):
                    continue
                if (nr, nc) in self._trap_emitters:
                    continue
                info = danger.setdefault((nr, nc), {'emitters': [], 'deadly': False})
                info['emitters'].append(pos)
                info['deadly'] = bool(info['deadly'] or deadly)
        self._trap_danger = danger

    def _trap_diag(self) -> dict:
        now_traps = []
        for pos, mask in sorted(self._trap_masks.items()):
            hold_until = float(self._trap_hold_until.get(pos, 0.0))
            now_traps.append([int(pos[0]), int(pos[1]), int(mask), round(max(0.0, hold_until), 2)])
        return {
            'n': len(self._trap_emitters),
            'danger': len(self._trap_danger),
            'deadly': sum(1 for v in self._trap_danger.values() if v.get('deadly')),
            'traps': now_traps,
        }

    def _is_trap_emitter(self, r: int, c: int) -> bool:
        return (r, c) in self._trap_emitters

    def _is_trap_danger(self, r: int, c: int) -> bool:
        return (r, c) in self._trap_danger

    def _is_trap_deadly(self, r: int, c: int) -> bool:
        info = self._trap_danger.get((r, c))
        return bool(info is not None and info.get('deadly'))

    def _trap_cell_safe_target(self, r: int, c: int) -> bool:
        """刺砖邻格是否可作逃生落点：不能在危险集合，也不能是机关块本身。"""
        return not self._is_trap_danger(r, c) and not self._is_trap_emitter(r, c)

    def _trap_escape(self, state: HoundsState, r: int, c: int) -> HoundsAction:
        """H41/H43：踩进刺砖邻格后立即远离机关逃出（横移空格 > 横挖一下能破 > 下落 > 竖挖 > 跳）。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        info = self._trap_danger.get((r, c)) or {}
        emitters = list(info.get('emitters', []))
        options: list[tuple[float, int, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if not (0 <= nc < cols):
                continue
            nr, ncell = r, int(grid[r][nc])
            if not self._trap_cell_safe_target(nr, nc) or is_spike(ncell):
                continue
            # 远离机关方向加分（机关在右边 → 往左逃）
            away = 0.0
            if emitters:
                ecol = sum(p[1] for p in emitters) / max(1, len(emitters))
                if (step < 0 and ecol >= c) or (step > 0 and ecol <= c):
                    away = 0.45
            if is_walkable(ncell):
                if self._edge_blocked((r, c), move_name):
                    continue
                options.append((4.0 + away, step, HoundsAction(move_name, 'trap_escape')))
            else:
                cost = self._dig_cost(state, (r, nc), ncell, from_pos=(r, c))
                if 0.0 < cost <= 1.0:
                    options.append((2.6 - 0.2 * cost + away, step,
                                    HoundsAction(dig_name, 'trap_escape_dig')))
        if options:
            options.sort(key=lambda z: (-z[0], -z[1]))
            return options[0][2]
        # 向下闪：空格直接落，或一下能破的软块/百层块挖开落
        if r + 1 < rows:
            below = int(grid[r + 1][c])
            if (is_walkable(below) and self._trap_cell_safe_target(r + 1, c)
                    and not is_spike(below)):
                self._prev_dir = 0
                return HoundsAction('drop', 'trap_escape_drop')
            cost = self._dig_cost(state, (r + 1, c), below, from_pos=(r, c))
            if 0.0 < cost <= 1.5:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'trap_escape_dig')
        # 横向没有可走/一下破的就挖任意可挖邻块（仍排除机关块本身）
        for step, dig_name in ((-1, 'dig_left'), (1, 'dig_right')):
            nc = c + step
            if 0 <= nc < cols and not self._is_trap_emitter(r, nc):
                cell = int(grid[r][nc])
                if self._dig_cost(state, (r, nc), cell, from_pos=(r, c)) > 0.0:
                    return HoundsAction(dig_name, 'trap_escape_dig')
        if r - 1 >= 0 and not self._is_trap_emitter(r - 1, c):
            above = int(grid[r - 1][c])
            if self._dig_cost(state, (r - 1, c), above, from_pos=(r, c)) > 0.0:
                return HoundsAction('dig_up', 'trap_escape_up')
        return HoundsAction('jump', 'trap_escape_jump')

    def _adjacent_collectible_action(self, state: HoundsState, r: int, c: int,
                                     allow_unsafe: bool = False) -> HoundsAction | None:
        """0.3.14 H19 / 0.3.18 H23：左右紧邻石榴或问号币顺手吃（不挖，直接横移）。

        allow_unsafe=True（仅 100 层前 safe 档）：目标格头顶有悬块也吃，靠 0.22s 提交+下一帧逃生撤回来。
        """
        rows, cols = state.rows, state.cols
        grid = state.grid
        energy_critical = (state.energy is not None
                           and float(state.energy) <= LOW_ENERGY_POMEGRANATE_MAX)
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
            is_pome = (cell == int(HoundCell.POMEGRANATE))
            def _reject(why: str) -> None:
                if is_pome:
                    self._pomegranate_reject_reason = why
            # 0.3.28 H58：横移已证实失败/目标格拉黑时不再反复去吃（Depth173 左侧 I 进不去仍无限 move_left）
            if self._edge_blocked((r, c), kind) or self._cell_move_blocked(r, nc):
                _reject('edge_blocked')
                continue
            if not self._trap_cell_safe_target(r, nc):
                _reject('trap')
                continue   # H41：刺砖邻格/机关格上的道具不贪吃
            if nc in self._shaking_info:
                _reject('shaking')
                continue   # H27：目标列正在抖动（可能下落）不贪吃
            # 0.3.29 H63：100 层前贪吃安全闸——即使 allow_unsafe=True 也必须满足：
            # 目标格正上方无未知/下落占位且最近实体 gap≥2（静态悬块），无 H56 下落列记忆，
            # 不在掉命恢复窗口/护盾刚消失窗口；否则拒绝在悬块正下方横移吃一口。
            # 0.3.30 H68：能量≤15% 且目标是石榴时，允许忽略「上方近期刚变化」的 change_above，
            # 但 gap≤1、未知占位、下落记忆、恢复窗口仍一律拒绝。
            now_h63 = time.monotonic()
            if now_h63 < float(self._life_recovery_until) \
                    or now_h63 < float(self._shelter_lost_until):
                _reject('recovery')
                continue
            unk = self._unknown_overhead(grid, r, nc)
            if unk is not None and int(unk[0]) <= 1:
                _reject('unknown_above')
                continue
            gap_above, _above_cell = self._gap_above(grid, r, nc)
            if 0 <= gap_above < 2:
                _reject('gap_lt2')
                continue
            fall_mem_hit = any(
                cc == nc and rr < r and float(until) > now_h63
                for (rr, cc), until in self._overhead_fall_mem.items())
            change_above = any(
                cc == nc and rr < r and float(until) > now_h63
                for (rr, cc), until in self._cell_changed_until.items())
            if fall_mem_hit:
                _reject('fall_mem')
                continue
            if change_above and not (energy_critical and is_pome):
                _reject('change_above')
                continue
            if allow_unsafe or self._walk_in_safe(state, r, nc):
                if is_pome:
                    act = HoundsAction(kind, f'adjacent_pomegranate_{side}')
                    self._pomegranate_reject_reason = ''
                else:
                    act = HoundsAction(kind, f'adjacent_item_{side}')
                if self._pocket_blocks_collectible(state, r, c, act):
                    _reject('pocket_blocks')
                    continue   # H37：封路口袋/能量危急时不为侧边道具远离出口
                return act
            _reject('not_safe')
        return None

    # 兼容旧调用名（H19 单测/外部脚本）
    def _adjacent_pomegranate_action(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        return self._adjacent_collectible_action(state, r, c, allow_unsafe=False)

    def _walk_in_safe(self, state: HoundsState, r: int, c: int) -> bool:
        """0.3.9 H11：空格要踏进去前，正上方不能紧贴/隔 1 格有可落块（否则躲避逻辑会立刻把人踢回来）。"""
        cell = int(self._cell_type(state.grid, state.rows, state.cols, r, c))
        if is_shelter(cell):
            return True   # H49：透明保护格本身就是防落块的掩体，头顶有块也允许踏入/站立
        sh = self._shaking_info.get(c)
        if sh is not None and int(sh[0]) < r:
            return False   # H27：目标列上方有可落块正在抖动，禁止走入
        threat = self._overhead_threat(state, r, c)
        if self._unknown_overhead(state.grid, r, c) is not None:
            return False
        return threat is None or threat[0] >= 2

    def _relaxed_cell_unsafe(self, state: HoundsState, r: int, c: int) -> bool:
        """H45b：relaxed 风险兜底也绝不能进入「上方正在抖动」或 gap0 未知悬格；
        这些格不是可解释的静态悬块风险，而是本帧就要被砸的死位（15:24 第三命复盘）。"""
        cell = int(self._cell_type(state.grid, state.rows, state.cols, r, c))
        if is_shelter(cell):
            return False   # H49：透明保护格可安全进入
        sh = self._shaking_info.get(c)
        if sh is not None and int(sh[0]) < r:
            return True
        unk = self._unknown_overhead(state.grid, r, c)
        if unk is not None and int(unk[0]) <= 0:
            return True
        return False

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
            if self._is_trap_danger(r, nc) and self._is_trap_deadly(r, nc):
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
            if not is_spike(cell) and not self._is_trap_deadly(r + 1, c):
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
        self._pocket_best_target = tuple(best['target']) if best is not None else None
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
        if r + 1 < rows and is_walkable(int(below)) and not self._is_trap_danger(r + 1, c):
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
        if self._is_trap_danger(tr, tc) or self._is_trap_emitter(tr, tc):
            return   # H41：风险提交不能把狗送进刺砖邻格
        # 若新位置或当前格有紧贴/隔1悬块，提交新位置；不动（挖掘）则提交当前格
        danger_target = self._walk_in_safe(state, tr, tc) is False
        danger_here = self._walk_in_safe(state, r, c) is False
        if danger_target or (action.kind.startswith('dig') and danger_here):
            self._commit_pos = (tr, tc) if action.kind in ('move_left', 'move_right', 'drop') else (r, c)
            self._commit_until = time.monotonic() + RISK_COMMIT_S

    @staticmethod
    def _rows_shift_consistent(prev: tuple[tuple[int, ...], ...],
                               sig: tuple[tuple[int, ...], ...]) -> bool:
        """0.3.29 H61：整盘真滚屏判据——高比例行沿同一方向整体平移（忽略狗格）。

        旧版 diff>=4 会把局部落块/金币闪烁当成滚屏，清掉拉黑与护盾计时（第三命死在护盾里即此回归）。
        真滚屏时相邻行内容整体上/下移 k 行（k=±1/±2），逐格匹配率应显著高；随机局部变化匹配率很低。
        """
        rows = len(sig)
        cols = len(sig[0])
        if rows < 4 or cols < 3:
            return False
        zero_total = 0
        zero_match = 0
        for rr in range(rows):
            for cc in range(cols):
                a = prev[rr][cc]
                b = sig[rr][cc]
                if a == int(HoundCell.DOG) or b == int(HoundCell.DOG):
                    continue
                zero_total += 1
                if a == b:
                    zero_match += 1
        if zero_total < 8:
            return False
        changed = sum(1 for rr in range(rows) for cc in range(cols)
                      if prev[rr][cc] != sig[rr][cc]
                      and prev[rr][cc] != int(HoundCell.DOG) and sig[rr][cc] != int(HoundCell.DOG))
        # H11/H13 兼容：整盘大面积改写（≥35% 格变化）按滚屏处理
        if changed >= max(8, int(0.35 * zero_total)):
            return True
        for k in (-1, 1, -2, 2):
            matched = 0
            total = 0
            rows_hit = 0
            rows_used = 0
            for rr in range(rows):
                src = rr + k
                if not (0 <= src < rows):
                    continue
                rows_used += 1
                m = 0
                t = 0
                for cc in range(cols):
                    a = prev[src][cc]
                    b = sig[rr][cc]
                    if a == int(HoundCell.DOG) or b == int(HoundCell.DOG):
                        continue
                    t += 1
                    if a == b:
                        m += 1
                matched += m
                total += t
                if t >= 2 and m >= max(2, int(0.6 * t)):
                    rows_hit += 1
            if (rows_used >= max(3, rows - 2) and total >= 8
                    and matched >= 0.55 * total
                    and rows_hit >= max(2, int(0.5 * rows_used))
                    and matched - zero_match >= max(1, int(0.15 * zero_total))):
                return True
        return False

    def _maybe_reset_scroll_caches(self, state: HoundsState,
                                   depth_changed: bool = False) -> None:
        """0.3.9 H11：盘面明显滚动（多格同时变化）后，旧屏坐标上的拉黑全部作废。

        0.3.29 H61：只在「深度变化」或「整盘行同向平移一致」时清坐标缓存；局部落块/金币闪烁不再清。
        护盾等待计时 `_shelter_hold_since` / 正上方稳定计时不属于坐标缓存，滚屏也不重置
        （只有真正离开护盾/护盾被固化挤出时才清，见 decide）。
        """
        sig = tuple(tuple(int(v) for v in row) for row in state.grid)
        prev = self._last_grid_sig
        self._last_grid_sig = sig
        if prev is None or len(prev) != len(sig) or len(prev[0]) != len(sig[0]):
            return
        if not (depth_changed or self._rows_shift_consistent(prev, sig)):
            return
        if True:
            self._exhausted.clear()
            self._blocked_layers.clear()
            self._invincible.clear()
            self._invincible_at.clear()
            self._move_block_until.clear()
            self._phantom_move_until.clear()
            self._move_target_blocked.clear()
            self._move_probe_done_until.clear()
            self._dig_probe_pending = None
            self._cell_prev_type.clear()
            self._cell_changed_until.clear()
            self._dig_watch = None
            self._dig_long_pending = None
            self._dig_blocked.clear()
            self._dig_long_cooldown_until.clear()
            self._dig_long_counts.clear()
            self._drop_phantom.clear()
            self._drop_phantom_until.clear()
            self._drop_watch = None
            self._jump_commit = None
            self._overhead_dig_pos = None
            self._overhead_dig_count = 0
            self._overhead_spent.clear()
            self._overhead_fall_mem.clear()
            self._overhead_prev_obs = None
            self._overhead_mem_col = None
            # 0.3.10 H13：旧盘坐标上的斯巴达连击/百层/普通挖掘记账也必须清。
            # 12-22 13:10 Depth42→45 滚屏后新盘 (5,3) 又是斯巴达，但 _spartan_pos 仍是 (5,3)+hits=5，
            # 两帧后被加进 _exhausted 当成已挖空 → 唯一向下路被堵，左右乒乓 37s 掉命。
            self._reset_spartan()
            self._spartan_full_need.clear()
            self._spartan_cooldown_until.clear()
            self._reset_layer()
            self._dig_pos = None
            self._dig_hits = 0
            self._commit_pos = None
            self._commit_until = 0.0
            self._motion.reset()
            self._last_motion_row = None
            self._shake.reset()
            # H40：刺砖机关记忆/自触发保持也属于旧盘坐标，滚屏后必须清空重新由视觉登记
            self._trap_known.clear()
            self._trap_masks.clear()
            self._trap_hold_until.clear()
            self._trap_emitters.clear()
            self._trap_danger.clear()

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
        here_shelter = is_shelter(int(self._cell_type(state.grid, state.rows, state.cols, r, c)))
        if not here_shelter:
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
        # 透明保护格不提供落块罚分（在格内受保护）；其余振荡/刺砖罚分照旧
        # H34：振荡保护期内禁止作为寻路落点（H36：封路口袋出口路径列例外）
        if c in self._osc_forbid_cols and not self._pocket_col_allowed(state, c):
            pen += 120.0
        # H41：刺砖机关邻格高罚分（仅作最后通路），伸出/自触发保持期内按 deadly 级别罚
        if self._is_trap_emitter(r, c):
            pen += TRAP_DEADLY_PENALTY
        elif self._is_trap_danger(r, c):
            pen += TRAP_DEADLY_PENALTY if self._is_trap_deadly(r, c) else TRAP_DANGER_PENALTY
        return pen

    def _update_overhead_fall_memory(self, state: HoundsState, r: int, c: int, now: float) -> None:
        """0.3.27 H56：记录「头顶直接位」短时下落证据（0.7s）。

        - 当前直接位为 OTHER/COIN 占位格 → 记录；
        - 同一直接位上一帧是实块（软块/斯巴达），本帧读成 EMPTY/HARD → 记录（下落过程视觉跳变）；
        - 同列出现新的稳定实体（正常块/刺/道具等）→ 清除；狗换列 / 滚屏 / 深度变化 → 清除。
        只用于威胁判定，不改变 H52 的抬头挖禁令。
        """
        pos = (r - 1, c)
        # 过期清理
        for key, until in list(self._overhead_fall_mem.items()):
            if now >= float(until):
                self._overhead_fall_mem.pop(key, None)
        self._overhead_fall_hit_cell = None
        if r <= 0:
            self._overhead_prev_obs = None
            return
        # 狗换列：旧列记忆作废
        if self._overhead_mem_col is not None and self._overhead_mem_col != c:
            self._overhead_fall_mem.clear()
        self._overhead_mem_col = c
        # 只保留当前列记忆，避免旧列残留（同一列语义）
        for key in list(self._overhead_fall_mem):
            if key[1] != c:
                self._overhead_fall_mem.pop(key, None)
        cell = int(state.grid[pos[0]][c])
        prev_obs = self._overhead_prev_obs
        prev_same = bool(prev_obs is not None and prev_obs[0] == pos)
        prev_cell = int(prev_obs[1]) if prev_same else None
        if cell in (int(HoundCell.OTHER), int(HoundCell.COIN)):
            self._overhead_fall_mem[pos] = now + OVERHEAD_FALL_MEMORY_S
        elif (prev_same and prev_cell is not None
              and is_movable_block(prev_cell)
              and cell in (int(HoundCell.EMPTY), int(HoundCell.HARD))):
            self._overhead_fall_mem[pos] = now + OVERHEAD_FALL_MEMORY_S
        # 新稳定实体出现（正常可落块/刺/道具/硬障碍之外的新实体）→ 清掉该位下落记忆
        if pos in self._overhead_fall_mem and cell not in (
                int(HoundCell.EMPTY), int(HoundCell.HARD),
                int(HoundCell.OTHER), int(HoundCell.COIN)):
            self._overhead_fall_mem.pop(pos, None)
        self._overhead_prev_obs = (pos, cell)
        if pos in self._overhead_fall_mem and float(self._overhead_fall_mem[pos]) > now:
            self._overhead_fall_hit_cell = cell

    def _mark_gap0_escape(self, escape: HoundsAction, threat: tuple[int, int]) -> None:
        """0.3.27 H57：标记本帧是否为 gap=0 紧迫威胁下的横移逃生，供操作层决定长按重试资格。"""
        if (int(threat[0]) == 0 and escape.kind in ('move_left', 'move_right')
                and escape.reason in ('dodge_drop', 'dodge_drop_secondary')):
            self._last_overhead_gap = 0
        else:
            self._last_overhead_gap = None

    def is_gap0_escape_move(self, action: HoundsAction) -> bool:
        """0.3.27 H57：当前动作是否为头顶 gap=0 紧迫威胁下的横移逃生。"""
        return bool(self._last_overhead_gap == 0
                    and action.kind in ('move_left', 'move_right')
                    and action.reason in ('dodge_drop', 'dodge_drop_secondary'))

    # ------------------------------------------------------------ 头顶躲避
    def _shelter_lateral_escape(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """0.3.30 H65：护盾格内头顶紧贴危险时，寻找左右真正安全的横移出口。

        只认「可走/透明格、目标列上方无悬块或未知占位、非抖动/刺/陷阱邻格、未被拉黑」的列；
        返回 180ms 长按逃生动作（reason=dodge_drop_shelter，操作层按逃生长按执行）。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        center = (cols - 1) / 2.0
        opts: list[tuple[float, HoundsAction]] = []
        for step, move_name in ((-1, 'move_left'), (1, 'move_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            if not (is_walkable(cell) or is_shelter(cell)):
                continue
            if is_spike(cell) or not self._trap_cell_safe_target(r, nc):
                continue
            if nc in self._osc_forbid_cols:
                continue
            if self._edge_blocked((r, c), move_name) or self._cell_move_blocked(r, nc):
                continue
            if not is_shelter(cell):
                if nc in self._shaking_info:
                    continue
                tgap, tcell = self._gap_above(grid, r, nc)
                if tgap >= 0 and is_movable_block(tcell):
                    continue
                if self._unknown_overhead(grid, r, nc) is not None:
                    continue
            score = 1.0 - 0.05 * abs(nc - center)
            if step == self._prev_dir:
                score += 0.3
            if is_shelter(cell):
                score += 0.8
            opts.append((score, HoundsAction(move_name, 'dodge_drop_shelter')))
        if not opts:
            return None
        opts.sort(key=lambda z: -z[0])
        return opts[0][1]

    def h67_jump_side_safe(self, state: HoundsState, r: int, c: int, step: int) -> bool:
        """0.3.31 H70：H67 升级跳前检查目标侧落点是否安全。

        step=-1 左 / +1 右。只允许两类落点：
        1) 同行相邻格可走/透明格，且下方有实体或透明格支撑（防跳进悬空孤立柱）；
        2) 同行相邻 1 格高实体块顶（保留 H48 跳上块顶），顶格必须可站且上方安全。
        统一拒绝：抖动列、刺/陷阱邻格、已拉黑列/方向、目标落点上方 gap≤1 可落块或未知占位。
        """
        rows, cols, grid = state.rows, state.cols, state.grid
        nc = int(c) + int(step)
        if int(step) == 0 or nc < 0 or nc >= cols or not (0 <= int(r) < rows):
            return False
        if nc in self._shaking_info or nc in self._osc_forbid_cols:
            return False
        if self._edge_blocked((int(r), int(c)), 'jump_left' if step < 0 else 'jump_right'):
            return False
        if self._cell_move_blocked(int(r), nc):
            return False
        if not self._trap_cell_safe_target(int(r), nc):
            return False
        cell = int(grid[int(r)][nc])
        if is_spike(cell):
            return False
        if is_walkable(cell) or is_shelter(cell):
            # 目标横格必须有下方支撑（底层视作地板）；否则会跳到空中孤格
            if int(r) + 1 < rows:
                below = int(grid[int(r) + 1][nc])
                if not (is_block(below) or is_shelter(below)):
                    return False
            if not is_shelter(cell):
                tgap, tcell = self._gap_above(grid, int(r), nc)
                if 0 <= tgap <= 1 and is_movable_block(tcell):
                    return False
                if self._unknown_overhead(grid, int(r), nc) is not None:
                    return False
            return True
        # H48：允许跳上相邻 1 格高实体块顶，但顶格必须可站且上方安全
        if is_block(cell) and int(r) - 1 >= 0:
            if self._cell_move_blocked(int(r) - 1, nc):
                return False
            upcell = int(grid[int(r) - 1][nc])
            if is_spike(upcell):
                return False
            if not (is_walkable(upcell) or is_shelter(upcell)):
                return False
            if not is_shelter(upcell):
                tgap, tcell = self._gap_above(grid, int(r) - 1, nc)
                if 0 <= tgap <= 1 and is_movable_block(tcell):
                    return False
                if self._unknown_overhead(grid, int(r) - 1, nc) is not None:
                    return False
            return True
        return False

    def _escape_overhead(self, state: HoundsState, r: int, c: int,
                         threat: tuple[int, int],
                         confirmed_fall: bool = False,
                         allow_dig_up: bool = True,
                         allow_secondary: bool = False,
                         lateral_only: bool = False) -> HoundsAction | None:
        """当前格头顶有落块：① 横移到安全列/透明保护格；② 向下闪；③ 跳（限频）；④ 稳定确认时才向上击块。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        gap = threat[0]
        center = (cols - 1) / 2.0
        options: list[tuple[float, int, HoundsAction]] = []
        for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            cell = int(grid[r][nc])
            target_shelter = is_shelter(cell)
            if nc in self._shaking_info and not target_shelter:
                continue   # H27：目标列正在抖动，不往那边躲（透明保护格除外）
            if is_spike(cell):
                continue
            if not self._trap_cell_safe_target(r, nc):
                continue   # H41：头顶逃生也不踩进刺砖邻格
            # 目标列自己也不能有头顶悬块/未知悬格（H49：透明保护格本身可挡落块）
            if not target_shelter:
                tgap, tcell = self._gap_above(grid, r, nc)
                if tgap >= 0 and is_movable_block(tcell):
                    continue
                if self._unknown_overhead(grid, r, nc) is not None:
                    continue
            else:
                tgap = -1
            if target_shelter:
                cost = 0.8
                act = HoundsAction(move_name, 'dodge_drop')
            elif int(cell) == int(HoundCell.OTHER):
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
            if self._edge_blocked((r, c), move_name) or self._cell_move_blocked(r, nc):
                continue
            score = -cost - 0.08 * abs(nc - center)
            if is_walkable(cell):
                score += 0.25
            if target_shelter:
                score += 1.5   # H49：优先往透明保护格躲
            if step == self._prev_dir:
                score += 0.3
            elif step == -self._prev_dir:
                score -= 0.15
            options.append((score, step, act))
        if options:
            options.sort(key=lambda z: (-z[0], -z[1]))
            return options[0][2]

        if lateral_only:
            return None

        # 0.3.27 H55：没有严格安全列时的二段逃生——相邻列非刺/陷阱/抖动/未知悬格，
        # 目标格可走或一次可挖软块/百层块，且目标列正下方也能走/一次可挖（下一步立即下落或下挖）。
        # 优先级严格低于上面的主选项；不恢复抬头挖（H50/H52 不动）。
        if allow_secondary and gap == 0:
            sec_options: list[tuple[float, int, HoundsAction]] = []
            for step, move_name, dig_name in ((-1, 'move_left', 'dig_left'), (1, 'move_right', 'dig_right')):
                nc = c + step
                if nc < 0 or nc >= cols:
                    continue
                cell = int(grid[r][nc])
                if nc in self._shaking_info:
                    continue
                if is_spike(cell):
                    continue
                if not self._trap_cell_safe_target(r, nc):
                    continue
                if self._unknown_overhead(grid, r, nc) is not None:
                    continue
                if self._edge_blocked((r, c), move_name) or self._cell_move_blocked(r, nc):
                    continue
                if nc in self._osc_forbid_cols:
                    continue   # H64：H34 振荡禁列在二段逃生同样生效，不把车在两个半死列之间送
                walk_bonus = 0.0
                if is_walkable(cell):
                    cost = 1.0
                    act = HoundsAction(move_name, 'dodge_drop_secondary')
                    walk_bonus = 0.25
                elif is_diggable_once(cell):
                    cost = self._dig_cost(state, (r, nc), cell)
                    if cost <= 0.0 or cost > 1.0:
                        continue
                    act = HoundsAction(dig_name, 'dodge_drop_secondary')
                else:
                    continue
                if r + 1 >= rows:
                    continue
                below = int(grid[r + 1][nc])
                if is_spike(below) or not self._trap_cell_safe_target(r + 1, nc):
                    continue
                below_ok = False
                if is_walkable(below) and (r + 1, nc) not in self._drop_phantom:
                    below_ok = True
                elif is_diggable_once(below):
                    bcost = self._dig_cost(state, (r + 1, nc), below)
                    if 0.0 < bcost <= 1.0:
                        below_ok = True
                if not below_ok:
                    continue
                score = -cost - 0.08 * abs(nc - center) + walk_bonus
                if step == self._prev_dir:
                    score += 0.3
                elif step == -self._prev_dir:
                    score -= 0.15
                sec_options.append((score, step, act))
            if sec_options:
                sec_options.sort(key=lambda z: (-z[0], -z[1]))
                now_sec = time.monotonic()
                self._secondary_flip_hist = [
                    z for z in self._secondary_flip_hist
                    if now_sec - z[0] <= SECONDARY_OSC_WINDOW_S and z[1] == r]
                # H64：0.45s 方向提交锁——旧侧仍是合法二段逃生选项时不反向（避免 H55 两列振荡）
                locked = self._secondary_lock_dir if now_sec < self._secondary_lock_until else 0
                chosen = None
                if locked:
                    for cand in sec_options:
                        if int(cand[1]) == int(locked):
                            chosen = cand
                            break
                if chosen is None:
                    chosen = sec_options[0]   # 无锁/旧侧失效：先取最优候选，再由下方振荡阀裁决
                # 同行 1.0s 内往返 ≥2 次：不再返回二段横移，落到下方 flash_down 优先向下挖/落
                flips = 0
                prev_step = 0
                for _t, _rr, st in self._secondary_flip_hist:
                    if prev_step and int(st) != prev_step:
                        flips += 1
                    prev_step = int(st)
                last_step = int(self._secondary_flip_hist[-1][2]) if self._secondary_flip_hist else 0
                if flips >= SECONDARY_OSC_FLIPS and last_step:
                    # 禁止再走回刚刚离开的那一列（反向），锁也一并清掉
                    if chosen is not None and int(chosen[1]) == -last_step:
                        chosen = None
                    for cand in sec_options:
                        if int(cand[1]) == -last_step:
                            continue
                        if chosen is None:
                            chosen = cand
                if chosen is not None:
                    step = int(chosen[1])
                    if not self._secondary_flip_hist or int(self._secondary_flip_hist[-1][2]) != step:
                        self._secondary_flip_hist.append((now_sec, r, step))
                    self._secondary_lock_dir = step
                    self._secondary_lock_until = now_sec + SECONDARY_COMMIT_S
                    return chosen[2]
                self._secondary_lock_dir = 0
                self._secondary_lock_until = 0.0

        # 左右都堵死 → 向下闪：先看空格（落），再看一下能破的软块/百层石块
        if r + 1 < rows:
            below = int(grid[r + 1][c])
            if (is_walkable(below) and not is_spike(below)
                    and (r + 1, c) not in self._drop_phantom
                    and self._trap_cell_safe_target(r + 1, c)):
                self._prev_dir = 0
                return HoundsAction('drop', 'flash_down')
            cost = self._dig_cost(state, (r + 1, c), below)
            if cost > 0.0 and cost <= 1.0:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'flash_down')
        # H18（H33 收紧）：只有确认正在下落（头顶 ?/帧间位移）且紧贴、左右/下都躲不了、正上方普通软块才上击；
        # 静态悬块不再原地抬头挖（12-23 09:26 死因：左格闪成 ? 时对静态块连挖 1s 被砸）。
        # H32：抖动观测已失真，不再当作“确定要砸”的判据。
        # H50：抖动/正在下落的头顶块绝不允许抬头挖；必须稳定帧且左右/下方都无路才允许。
        _tcell = int(threat[1])
        overhead_pos = (r - 1, c)
        spent_until = self._overhead_spent.get(overhead_pos, 0.0)
        if spent_until > 0.0 and time.monotonic() >= spent_until:
            self._overhead_spent.pop(overhead_pos, None)
            spent_until = 0.0
        # H52：只允许抬头挖「明确普通软块」；OTHER/COIN 是下落占位格，绝不挖。
        if (allow_dig_up and confirmed_fall and not is_shelter(int(grid[r][c]))
                and gap == 0 and r - 1 >= 0
                and is_soft(_tcell) and is_soft(int(grid[r - 1][c]))
                and spent_until == 0.0
                and (r - 1, c) not in self._exhausted):
            self._prev_dir = 0
            return HoundsAction('dig_up', 'overhead_break_up')
        self._prev_dir = 0
        if time.monotonic() - self._last_jump_at >= STUCK_JUMP_MIN_INTERVAL_S:
            return HoundsAction('jump', 'flash_jump')
        return HoundsAction('wait', 'overhead_cornered')

    # ------------------------------------------------------------ 挖掘代价 / 边
    def _edge_blocked(self, pos: tuple[int, int], kind: str) -> bool:
        now = time.monotonic()
        until = self._move_block_until.get((pos, kind), 0.0)
        if now < until:
            return True
        phantom_until = self._phantom_move_until.get((pos, kind), 0.0)
        if phantom_until > 0.0:
            if now < phantom_until:
                return True
            self._phantom_move_until.pop((pos, kind), None)
        return False

    def _cell_move_blocked(self, r: int, c: int) -> bool:
        """0.3.28 H58：目标格近期横移多次失败 → 暂时不把它当可走入格。"""
        until = self._move_target_blocked.get((int(r), int(c)), 0.0)
        return time.monotonic() < float(until)

    def _cell_dig_blocked(self, r: int, c: int) -> bool:
        """0.3.28 H60：非斯巴达目标格挖掘无进展且加长探针仍无效 → 短时视为不可挖。"""
        until = self._dig_blocked.get((int(r), int(c)), 0.0)
        return time.monotonic() < float(until)

    def _expire_move_blocks(self) -> None:
        now = time.monotonic()
        for key in list(self._move_block_until):
            if self._move_block_until[key] <= now:
                self._move_block_until.pop(key, None)
        for key in list(self._move_target_blocked):
            if self._move_target_blocked[key] <= now:
                self._move_target_blocked.pop(key, None)
        for key in list(self._move_probe_done_until):
            if self._move_probe_done_until[key] <= now:
                self._move_probe_done_until.pop(key, None)
        for key in list(self._dig_blocked):
            if self._dig_blocked[key] <= now:
                self._dig_blocked.pop(key, None)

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
        if self._cell_dig_blocked(pos[0], pos[1]):
            return 0.0
        if is_soft(cell):
            # 0.3.11 H15：官方机制「同色相连的普通方块一次消除」（吃一块，4 连通同色整群一起消失）。
            # 旧版每块都按 1 次计，看不到大连消群；现在按连通群规模给折扣（最多 5 块折到 0.3），
            # 让规划优先吃大连消块（开洞/拆悬块支撑更快）；实际按键仍只按 1 下。
            group = self._same_color_group_size(state, pos[0], pos[1], cell)
            return max(0.3, 1.0 - 0.15 * min(4, max(0, group - 1)))
        if is_spartan(cell):
            if pos in self._exhausted or self._spartan_cooling(pos):
                return 0.0
            need = SPARTAN_HITS_TO_BREAK
            if self._spartan_pos == pos:
                need = max(1, int(self._spartan_need))
                if self._spartan_hits >= need:
                    # 已打满所需次数还在画面上：等确认帧（视觉延迟），绝不发第 6 下（或裂纹第 2 下）
                    return 0.0
                if self._spartan_hits > 0:
                    return float(need - self._spartan_hits)
            elif cell == int(HoundCell.SPARTAN_CRACKED) and pos not in self._spartan_full_need:
                # H35：尚未开打、初始视觉即裂纹 C → 寻路按只需 1 下计；
                # H47：若 C 首下未清（曾升级），后续按完整 5 连击计
                need = 1
            return float(need)
        if is_layer(cell):
            if pos in self._blocked_layers:
                return 0.0
            if self._layer_pos == pos and self._layer_hits >= LAYER_MAX_ATTEMPTS:
                return 0.0
            return 1.0
        return 0.0

    def _jump_side_options(self, state: HoundsState, r: int, c: int,
                           relaxed: bool = False) -> list[tuple[int, float]]:
        """H48：可跳到 (r-1, c±1) 的跳墙选项 [(step, cost)]。

        条件：邻格 (r, c±1) 是 1 格高实体块（含不可挖 HARD/斯巴达/软块），落点 (r-1, c±1) 可站立且
        非地刺/刺砖/未知格/透明格；落点头顶危险只按寻路罚分计入，relaxed 时仍禁抖列与 gap0 未知悬格。
        """
        if r <= 0:
            return []
        rows, cols, grid = state.rows, state.cols, state.grid
        out: list[tuple[int, float]] = []
        for step in (-1, 1):
            nc = c + step
            if nc < 0 or nc >= cols:
                continue
            wall = int(grid[r][nc])
            if is_spike(wall) or is_walkable(wall) or not is_block(wall):
                continue
            land = int(grid[r - 1][nc])
            # 只落在纯空格（不把石榴/问号币/透明格当跳墙落点，避免改变既有石榴/道具寻路优先级）
            if int(land) != int(HoundCell.EMPTY) or self._cell_move_blocked(r - 1, nc):
                continue
            if self._is_trap_danger(r - 1, nc) or self._is_trap_emitter(r - 1, nc):
                continue
            if self._edge_blocked((r, c), 'jump_left' if step < 0 else 'jump_right'):
                continue
            if relaxed:
                if self._relaxed_cell_unsafe(state, r - 1, nc):
                    continue
            elif not self._walk_in_safe(state, r - 1, nc):
                continue
            cost = JUMP_CLIMB_COST + self._cell_penalty(state, r - 1, nc)
            out.append((step, cost))
        return out

    def _jump_escape_action(self, state: HoundsState, r: int, c: int,
                            reason_prefix: str = 'climb_jump') -> HoundsAction | None:
        opts = self._jump_side_options(state, r, c)
        if not opts:
            return None
        center = (state.cols - 1) / 2.0
        opts.sort(key=lambda z: (z[1], abs((c + z[0]) - center), z[0]))
        step = int(opts[0][0])
        side = 'left' if step < 0 else 'right'
        self._prev_dir = step
        return HoundsAction('jump_' + side, f'{reason_prefix}_{side}')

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
                if self._is_trap_deadly(r, nc):
                    continue   # H41/H43：机关伸出/自触发保持期内禁止再踏入邻格
                if is_shelter(cell):
                    # H49：透明保护格可进入，且不受头顶悬块/抖动列阻拦（本身防落块）
                    if self._edge_blocked((r, c), move_name) or self._cell_move_blocked(r, nc):
                        continue
                    cost = 0.8 + self._cell_penalty(state, r, nc)
                else:
                    if not relaxed and not self._walk_in_safe(state, r, nc):
                        continue
                    if relaxed and self._relaxed_cell_unsafe(state, r, nc):
                        continue   # H45b：兜底也不进正在抖动头上/紧贴未知悬格
                    if self._edge_blocked((r, c), move_name) or self._cell_move_blocked(r, nc):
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
        # H48：跳上相邻 1 格高方块（含 HARD 围堵/最低格无路）
        for step, cost in self._jump_side_options(state, r, c, relaxed=relaxed):
            if step == -self._prev_dir and self._prev_dir != 0:
                cost += 0.15
            out.append((r - 1, c + step, 'jump_left' if step < 0 else 'jump_right', cost))
        if r + 1 < rows:
            cell = int(grid[r + 1][c])
            if is_spike(cell):
                return out
            if is_walkable(cell):
                if (r + 1, c) in self._drop_phantom:
                    pass   # H53：连续 drop 无进展 → 本深度内不再把此格当可下落目标
                elif self._cell_move_blocked(r + 1, c):
                    pass   # H58：横移/下落目标格近期已证实不可进入
                elif self._is_trap_deadly(r + 1, c):
                    return out   # H41：保持期内不往机关邻格下落
                elif (relaxed and not self._relaxed_cell_unsafe(state, r + 1, c)) \
                        or self._walk_in_safe(state, r + 1, c):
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
        best_climb: tuple[float, str] | None = None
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
            elif r < sy and first in ('jump_left', 'jump_right'):
                score = -cost - 0.05 * abs(c - center)
                if best_climb is None or score > best_climb[0]:
                    best_climb = (score, first)
        if best_deep is not None:
            return self._action_for_step(state, best_deep[1])
        if best_same is not None:
            return self._action_for_step(state, best_same[1])
        if best_climb is not None:
            return self._action_for_step(state, best_climb[1])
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
        if first in ('jump_left', 'jump_right'):
            side = 'left' if first == 'jump_left' else 'right'
            return HoundsAction(first, f'climb_jump_{side}')
        if first == 'dig_down':
            cell = int(self._cell_type(grid, rows, cols, r + 1, c))
            if is_spartan(cell):
                hits = self._spartan_hits_for((r + 1, c))
                need = self._spartan_need_for((r + 1, c))
                if self._spartan_pos != (r + 1, c) and cell == int(HoundCell.SPARTAN_CRACKED) \
                        and (r + 1, c) not in self._spartan_full_need:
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
                if self._is_trap_danger(r, tc) or self._is_trap_emitter(r, tc):
                    continue   # H41：强制出洞也不踏刺砖邻格
                if (tc in self._osc_forbid_cols
                        and not (self._pocket_active and tc == self._pocket_exit_col)):
                    continue
            elif act.kind == 'drop':
                if not self._walk_in_safe(state, tr, tc):
                    continue
                if self._is_trap_danger(tr, tc) or self._is_trap_emitter(tr, tc):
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
            if is_walkable(cell) and self._walk_in_safe(state, r, nc) \
                    and not self._is_trap_danger(r, nc) and not self._is_trap_emitter(r, nc):
                self._prev_dir = step
                return HoundsAction(kind, 'breakout_side')
        # 2) 挖下方任意可挖块（普通软块/斯巴达/百层石块；HARD/地刺仍禁止）
        if r + 1 < rows:
            below = int(grid[r + 1][c])
            if self._dig_cost(state, (r + 1, c), below, from_pos=(r, c)) > 0.0:
                self._prev_dir = 0
                return HoundsAction('dig_down', 'breakout_dig')
        # 2b) H48：左右/下方全是 HARD 等不可挖块且上方有可站立面 → 直接跳上 1 格高方块脱困
        jump_esc = self._jump_escape_action(state, r, c, reason_prefix='pit_jump')
        if jump_esc is not None:
            return jump_esc
        # 3) 带头顶风险的可走邻列（仍避开地刺/边墙/已拉黑方向）
        for step in steps:
            nc = c + step
            kind = 'move_left' if step < 0 else 'move_right'
            if not (0 <= nc < cols) or nc in self._osc_forbid_cols or self._edge_blocked((r, c), kind):
                continue
            if is_walkable(int(grid[r][nc])) and not self._is_trap_danger(r, nc) \
                    and not self._is_trap_emitter(r, nc):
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
        if low_energy and r + 1 < rows and self._energy_dig_allowed(r + 1, c):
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
        # H48：无路可走时优先尝试跳上邻格 1 格高方块（最低格被 HARD 围住）
        jump_esc = self._jump_escape_action(state, r, c, reason_prefix='pit_jump')
        if jump_esc is not None:
            return jump_esc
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
        """H35：该位置的斯巴达还需要几下；完整 S=5，初次识别即裂纹 C=1（H47：升级过则 5）。"""
        if self._spartan_pos == pos:
            return max(1, int(self._spartan_need))
        if pos in self._spartan_full_need:
            return SPARTAN_HITS_TO_BREAK
        return SPARTAN_HITS_TO_BREAK

    def _spartan_cooling(self, pos: tuple[int, int]) -> bool:
        """H47：斯巴达连续失败后的短冷却（不永久拉黑，到点仍由寻路决定是否重试）。"""
        return time.monotonic() < float(self._spartan_cooldown_until.get(pos, 0.0))

    def _spartan_combo_action(self, state: HoundsState, r: int, c: int) -> HoundsAction | None:
        """H35：连击打到 need 下；打满后画面未消失先返回 wait/spartan_confirm_hold（防 fallback 抢拍）。"""
        sp = self._spartan_pos
        if sp is None or sp in self._exhausted or self._spartan_cooling(sp):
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
            if self._is_trap_danger(r, c) or self._is_trap_emitter(r, c):
                continue   # H41：刺砖邻格/机关格上的道具不规划去吃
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
                        if self._is_trap_danger(nr, nc) or self._is_trap_emitter(nr, nc):
                            continue   # H41：不走到刺砖邻格等吃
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
                        if self._is_trap_danger(tr, tc) or self._is_trap_emitter(tr, tc):
                            continue   # H41：不在刺砖邻格站桩打支撑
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
    def _reset_after_life_change(self, now: float) -> None:
        """0.3.29 H62：掉命瞬间画面/狗位会有 1–2 帧错位，清 H57/H58/H60 临时状态并设恢复窗口。"""
        self._life_recovery_until = float(now) + LIFE_RECOVERY_WINDOW_S
        self._move_target_blocked.clear()
        self._move_probe_done_until.clear()
        self._dig_probe_pending = None
        self._dig_watch = None
        self._dig_long_pending = None
        self._dig_blocked.clear()
        self._dig_long_cooldown_until.clear()
        self._dig_long_counts.clear()
        self._move_block_until.clear()
        self._phantom_move_until.clear()
        self._same_send_count = 0
        self._shelter_hold_since = 0.0
        self._shelter_above_since = 0.0
        self._shelter_above_sig = None
        self._overhead_fall_mem.clear()
        self._overhead_prev_obs = None
        self._overhead_mem_col = None
        self._overhead_fall_hit_cell = None
        self._secondary_lock_dir = 0
        self._secondary_lock_until = 0.0
        self._secondary_flip_hist = []

    def _energy_dig_allowed(self, tr: int, tc: int) -> bool:
        """0.3.30 H68：低能量保命——能量≤15% 时禁止在同一目标上无目标地反复乱挖。

        目标已进入 H60 短时拉黑，或同一目标已累计 ≥2 次无进展尝试时，不再发 energy_dig/explore_dig。
        """
        now = time.monotonic()
        if now < float(self._dig_blocked.get((tr, tc), 0.0)):
            return False
        w = self._dig_watch
        if w is not None and tuple(int(v) for v in w.get('pos', ())) == (tr, tc):
            if bool(w.get('long_sent')) or int(w.get('attempts', 0) or 0) >= 2:
                return False
        return True

    def note_action_suppressed(self, action: HoundsAction) -> None:
        """0.3.30 H66：操作层「未真正发键」（H1 压住/最小间隔/横移 busy/节流/无狗/恢复窗口）时回调。

        只清 pending/长探针标记，不写 suppressed_until、不写挖掘冷却：这些不是失败，不应冻结 H60 看门狗。
        被压住的 H60 长探针不得算 long_sent、不得拉黑；H58 探针被压住也取消。
        """
        now = time.monotonic()
        if self._last_dog_cell is None:
            return
        r, c = int(self._last_dog_cell[0]), int(self._last_dog_cell[1])
        target: tuple[int, int] | None = None
        if action.kind == 'dig_left':
            target = (r, c - 1)
        elif action.kind == 'dig_right':
            target = (r, c + 1)
        elif action.kind == 'dig_up':
            target = (r - 1, c)
        elif action.kind == 'dig_down':
            target = (r + 1, c)
        if target is not None:
            w = self._dig_watch
            if w is not None and tuple(int(v) for v in w.get('pos', ())) == target:
                w['pending'] = False
            if self._dig_long_pending is not None and self._dig_long_pending[0] == target:
                self._dig_long_pending = None
        if self._dig_probe_pending is not None:
            if action.kind in ('move_left', 'move_right'):
                step = -1 if action.kind == 'move_left' else 1
                if self._dig_probe_pending[1] == (r, c + step):
                    self._dig_probe_pending = None

    def note_move_failure(self, action: HoundsAction) -> None:
        """0.3.28 H58：操作层上报横移未生效（2 次或 H57 长按后仍失败）。

        逐格拉黑目标 2.0s，使相邻道具/寻路/逃生都不再往该格撞；若目标格是问号币/未知格
        或刚从实体/地刺变成可走格（典型误判），下一帧补一次朝该格的挖掘探针。
        0.3.29 H62：无狗/不稳定帧/掉命恢复窗口内一律不记账。
        """
        if self._last_dog_cell is None or not self._last_state_stable:
            return
        now0 = time.monotonic()
        if now0 < float(self._life_recovery_until):
            return
        pos = tuple(int(v) for v in self._last_dog_cell)
        if action.kind == 'move_left':
            step, dig = -1, 'dig_left'
        elif action.kind == 'move_right':
            step, dig = 1, 'dig_right'
        else:
            return
        target = (pos[0], pos[1] + step)
        now = time.monotonic()
        self._move_target_blocked[target] = now + MOVE_TARGET_BLOCK_S
        cell = self._cell_prev_type.get(target)
        recent_changed = now < float(self._cell_changed_until.get(target, 0.0))
        qualifies = bool(
            recent_changed
            or cell in (int(HoundCell.COIN), int(HoundCell.OTHER),
                        int(HoundCell.SPARTAN_CRACKED)))
        if qualifies and now >= float(self._move_probe_done_until.get(target, 0.0)):
            self._move_probe_done_until[target] = now + MOVE_FAIL_PROBE_HOLD_S
            self._dig_probe_pending = (pos, target, dig)

    def note_action(self, action: HoundsAction) -> None:
        """操作层在「确实发出动作」后调用：统计同格同方向连续失败、限频跳。"""
        if action.kind == 'jump':
            self._last_jump_at = time.monotonic()
        if action.kind in ('jump_left', 'jump_right'):
            # H48：跳墙连续 3 次同格同向仍没跳上去 → 短时拉黑该跳墙方向，避免对着 2 格高墙反复跳
            if self._last_dog_cell is not None:
                pos = self._last_dog_cell
                step = -1 if action.kind == 'jump_left' else 1
                # H51：发出即进入提交锁，等待翻墙/落地；期间不允许反向键把跳跃打断。
                if 0 <= pos[0] - 1 < 64 and 0 <= pos[1] + step < 64:
                    self._jump_commit = {
                        'origin': tuple(pos),
                        'landing': (int(pos[0]) - 1, int(pos[1]) + step),
                        'dir': int(step),
                        'kind': action.kind,
                        'until': time.monotonic() + JUMP_COMMIT_S,
                    }
                if action.kind == self._last_sent_kind and pos == self._last_sent_pos:
                    self._same_send_count += 1
                else:
                    self._last_sent_kind = action.kind
                    self._last_sent_pos = pos
                    self._same_send_count = 1
                if self._same_send_count >= MOVE_FAIL_LIMIT:
                    self._move_block_until[(pos, action.kind)] = time.monotonic() + MOVE_BLOCK_S
                    self._same_send_count = 0
            return
        if action.kind == 'dig_up':
            # H52：同一头顶格最多连续抬头挖 2 次，未破坏则短冷却，避免对不破块/误判格自杀式连挖
            if self._last_dog_cell is not None and int(self._last_dog_cell[0]) > 0:
                op = (int(self._last_dog_cell[0]) - 1, int(self._last_dog_cell[1]))
                if self._overhead_dig_pos == op:
                    self._overhead_dig_count += 1
                else:
                    self._overhead_dig_pos = op
                    self._overhead_dig_count = 1
                if self._overhead_dig_count >= OVERHEAD_DIG_MAX_ATTEMPTS:
                    self._overhead_spent[op] = time.monotonic() + OVERHEAD_DIG_COOLDOWN_S
                    self._overhead_dig_pos = None
                    self._overhead_dig_count = 0
            return
        if action.kind == 'drop':
            # H53：记录第一次 drop 的时刻；同格同深度重复 drop 不重置计时
            if self._last_dog_cell is not None:
                pos = tuple(self._last_dog_cell)
                depth = int(self._last_state_depth)
                if (self._drop_watch is None or tuple(self._drop_watch['pos']) != pos
                        or int(self._drop_watch['depth']) != depth):
                    self._drop_watch = {'pos': pos, 'depth': depth, 'since': time.monotonic()}
            return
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
            now = time.monotonic()
            self._move_block_until[(pos, action.kind)] = now + MOVE_BLOCK_S
            # H53：短拉黑 0.8s 过期后旧逻辑会反复重试同一格；加长到 2.5s 并让 _edge_blocked 生效（不自动反向）
            self._phantom_move_until[(pos, action.kind)] = now + MOVE_PHANTOM_S
            self._same_send_count = 0

    def note_dig_executed(self, r: int, c: int, cell_type: int | None = None,
                          long_probe: bool = False) -> None:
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
                # H47：曾出现「C 一下没清」的位置升级为完整 5 连击，避免反复打一下等确认
                self._spartan_need = (1 if (cell_type == int(HoundCell.SPARTAN_CRACKED)
                                            and pos not in self._spartan_full_need)
                                      else SPARTAN_HITS_TO_BREAK)
                self._spartan_hits = 1
                self._spartan_fail_cycles = 0
            self._spartan_clear_frames = 0
            self._spartan_over_frames = 0
            self._spartan_last_dig_at = time.monotonic()
            if self._dig_watch is not None and tuple(self._dig_watch.get('pos', ())) == pos:
                self._dig_watch = None
                self._dig_long_pending = None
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
            if self._dig_watch is not None and tuple(self._dig_watch.get('pos', ())) == pos:
                self._dig_watch = None
                self._dig_long_pending = None
            return
        if not is_walkable(cell_type) and cell_type != int(HoundCell.DOG):
            if self._dig_pos == pos:
                self._dig_hits += 1
            else:
                self._dig_pos = pos
                self._dig_hits = 1
        # 0.3.28 H60：非斯巴达/非百层/非抬头挖目标的挖掘无进展看门狗（H52 抬头挖仍独立记账）。
        now = time.monotonic()
        overhead_target = bool(
            self._last_dog_cell is not None
            and pos[0] == int(self._last_dog_cell[0]) - 1
            and pos[1] == int(self._last_dog_cell[1]))
        if long_probe:
            # 0.3.29 H62：只有真正执行的长探针才计数；同格第 2 次仍无进展 → 3.0s 短时不可挖
            self._dig_long_counts[pos] = int(self._dig_long_counts.get(pos, 0)) + 1
            w = self._dig_watch
            if w is not None and tuple(w.get('pos', ())) == pos:
                w['long_sent'] = True
                w['long_sent_at'] = now
                w['pending'] = False
            return
        if is_walkable(cell_type) or overhead_target:
            if self._dig_watch is not None and tuple(self._dig_watch.get('pos', ())) == pos:
                self._dig_watch = None
                self._dig_long_pending = None
            return
        if self._last_dog_cell is None:
            return
        dr = pos[0] - int(self._last_dog_cell[0])
        dc = pos[1] - int(self._last_dog_cell[1])
        if dr == 0 and dc == -1:
            dig_kind = 'dig_left'
        elif dr == 0 and dc == 1:
            dig_kind = 'dig_right'
        elif dr == 1 and dc == 0:
            dig_kind = 'dig_down'
        else:
            return
        w = self._dig_watch
        if w is None or tuple(w.get('pos', ())) != pos:
            self._dig_long_pending = None
            self._dig_watch = {
                'pos': pos, 'kind': dig_kind, 'since': now,
                'attempts': 1, 'pending': False, 'long_sent': False,
            }
        elif not w.get('long_sent'):
            w['kind'] = dig_kind
            w['attempts'] = int(w.get('attempts', 0)) + 1

    def _update_cell_change_memory(self, state: HoundsState) -> None:
        """0.3.28 H58：记忆格类型变化；非可走/地刺/块 → 可走格 3s 内视为可疑误判格。"""
        now = time.monotonic()
        rows, cols, grid = state.rows, state.cols, state.grid
        seen: set[tuple[int, int]] = set()
        for rr in range(rows):
            for cc in range(cols):
                pos = (rr, cc)
                seen.add(pos)
                cell = int(grid[rr][cc])
                prev = self._cell_prev_type.get(pos)
                if (prev is not None and prev != cell
                        and prev != int(HoundCell.DOG)
                        and not is_walkable(prev) and is_walkable(cell)):
                    self._cell_changed_until[pos] = now + 3.0
                self._cell_prev_type[pos] = cell
        for pos in list(self._cell_prev_type):
            if pos not in seen:
                self._cell_prev_type.pop(pos, None)
                self._cell_changed_until.pop(pos, None)
        for pos, until in list(self._cell_changed_until.items()):
            if float(until) <= now:
                self._cell_changed_until.pop(pos, None)

    def _update_dig_watch(self, state: HoundsState, dog_r: int, dog_c: int) -> None:
        """0.3.28 H60：非斯巴达/非百层目标连续挖掘无进展 → 请求一次加长探针；探针后仍不变则拉黑。

        0.3.29 H62：不稳定/无狗/掉命恢复窗口/冷却期内不推进；只有操作层真实执行长探针
        (`note_dig_executed(long_probe=True)`) 才置 long_sent；被 H1 压住的由 `note_action_suppressed`
        清 pending 并短退避；同格第 2 次长探针仍无变化改拉黑 3.0s。
        """
        w = self._dig_watch
        if w is None:
            return
        if state.dog_pos is None or not state.stable:
            return
        now0 = time.monotonic()
        if now0 < float(self._life_recovery_until):
            return
        pos = tuple(int(v) for v in w.get('pos', ()))
        if len(pos) != 2:
            self._dig_watch = None
            self._dig_long_pending = None
            return
        pr, pc = pos
        rows, cols, grid = state.rows, state.cols, state.grid
        cell = self._cell_type(grid, rows, cols, pr, pc)
        adjacent = (abs(pr - int(dog_r)) + abs(pc - int(dog_c)) == 1)
        if (not adjacent or is_walkable(cell) or is_spartan(cell) or is_layer(cell)):
            self._dig_watch = None
            self._dig_long_pending = None
            self._dig_long_counts.pop((pr, pc), None)
            return
        now = time.monotonic()
        if w.get('long_sent'):
            cnt = int(self._dig_long_counts.get((pr, pc), 0) or 0)
            block_s = DIG_LONG_REPEAT_BLOCK_S if cnt >= 2 else DIG_BLOCK_S
            self._dig_blocked[(pr, pc)] = now + block_s
            if cnt >= 2:
                self._dig_long_counts.pop((pr, pc), None)
            self._dig_watch = None
            self._dig_long_pending = None
            if self._dig_pos == (pr, pc):
                self._dig_pos = None
                self._dig_hits = 0
            return
        if now < float(w.get('suppressed_until', 0.0)):
            return
        if now < float(self._dig_long_cooldown_until.get((pr, pc), 0.0)):
            return
        if w.get('pending'):
            return
        attempts = int(w.get('attempts', 0) or 0)
        since = float(w.get('since', now) or now)
        if attempts >= DIG_NO_PROGRESS_ATTEMPTS or (
                attempts >= 2 and now - since >= DIG_NO_PROGRESS_WINDOW_S):
            w['pending'] = True
            self._dig_long_pending = ((pr, pc), str(w.get('kind', 'dig_down')))

    def _sync_tracking(self, state: HoundsState, dog_r: int, dog_c: int) -> None:
        rows, cols, grid = state.rows, state.cols, state.grid
        self._update_cell_change_memory(state)
        self._update_dig_watch(state, dog_r, dog_c)
        if self._spartan_pos is not None:
            sr, sc = self._spartan_pos
            tgt = self._cell_type(grid, rows, cols, sr, sc)
            adjacent = abs(sr - dog_r) + abs(sc - dog_c) <= 2
            if is_walkable(tgt):
                # 斯巴达受击变暗偶尔会被读成空格：连续 2 帧为空才信它真碎了
                self._spartan_clear_frames += 1
                if self._spartan_clear_frames >= SPARTAN_CONFIRM_FRAMES or not adjacent:
                    self._spartan_cooldown_until.pop(self._spartan_pos, None)
                    self._spartan_full_need.discard(self._spartan_pos)
                    self._reset_spartan()
            elif not adjacent:
                self._reset_spartan()
            elif self._spartan_hits >= max(1, int(self._spartan_need)):
                self._spartan_over_frames += 1
                if self._spartan_over_frames >= SPARTAN_CONFIRM_FRAMES:
                    # 0.3.16 H22：5 次「发包」不等于 5 次命中！不永久拉黑，未清则补打。
                    # 0.3.25 H47：但也不能无限死磕一个打不碎的块——看门狗按周期计数：
                    #  • 初始 C 只打 1 下未清 → 升级 need=5（hits 归 0，下一帧重新开 5 连击）；
                    #  • 若口袋/另一侧存在更优出口且打满一周期仍未清 → 立即短冷却让位；
                    #  • 否则允许再打一个完整周期，连续 2 周期仍失败 → 短冷却 0.9s（不永久拉黑）。
                    sp_pos = self._spartan_pos
                    alt = getattr(self, '_pocket_best_target', None)
                    has_alt = bool(self._pocket_active and alt is not None and sp_pos is not None
                                   and tuple(alt) != tuple(sp_pos))
                    self._spartan_fail_cycles = int(self._spartan_fail_cycles) + 1
                    if int(self._spartan_need) <= 1:
                        if sp_pos is not None:
                            self._spartan_full_need.add(sp_pos)
                        self._spartan_need = SPARTAN_HITS_TO_BREAK
                        self._spartan_hits = 1   # H47：首下已计入，下一帧直接续打第 2~5 下
                        self._spartan_clear_frames = 0
                        self._spartan_over_frames = 0
                    elif has_alt or self._spartan_fail_cycles >= SPARTAN_FAIL_CYCLES_MAX:
                        if sp_pos is not None:
                            self._spartan_cooldown_until[sp_pos] = time.monotonic() + SPARTAN_COOLDOWN_S
                        self._reset_spartan()
                    else:
                        # 保留 H22：未超冷却/还有另一侧没试过 → 重置到 need-1 补最后一下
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
        self._spartan_fail_cycles = 0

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
