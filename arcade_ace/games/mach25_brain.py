"""25马赫策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

状态抽象：当前车道（整数/浮点）、前方尖锥列表、道具列表（均用「车道坐标 + 归一化 y」表示）。
决策：对当前车道及左右相邻车道评分（威胁距离 + 道具收益 + 变道代价），带迟滞防抖。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROFILES: tuple[str, ...] = ('high_score', 'pacifist', 'first_crash', 'invincible_hunt', 'survive')

HAZARD_TOLERANCE = 0.75      # 锥尖与候选车道的横向距离容差（单位：车道）
ITEM_TOLERANCE = 0.60
THREAT_WEIGHT = 3.0
SWITCH_COST = 0.35
MARGIN_DEFAULT = 0.12
MARGIN_PACIFIST = 0.05


@dataclass
class Hazard:
    """尖锥/路障。lane 为浮点车道坐标（0=中央，负左正右），y 为归一化屏幕 y（越大越靠近车）。"""

    lane: float
    y: float
    kind: str = 'cone'


@dataclass
class TrackItem:
    """路面道具。kind ∈ {'clock', 'boost', 'slow', 'other'}。"""

    kind: str
    lane: float
    y: float


@dataclass
class Mach25State:
    """一帧 25 马赫的抽象状态。"""

    lane: float = 0.0
    hazards: list[Hazard] = field(default_factory=list)
    items: list[TrackItem] = field(default_factory=list)
    invincible: bool = False
    time_left: float | None = None
    score: int = 0
    lane_count: int = 5
    frame_id: int = 0


@dataclass
class Mach25Action:
    """策略输出：steer ∈ {-1 左, 0 保持, +1 右}。"""

    steer: int = 0
    reason: str = ''
    target_lane: int | None = None


class Mach25Brain:
    """基于车道评分的避障 + 拾取策略。"""

    def __init__(self, profile: str = 'high_score') -> None:
        self.profile: str = profile if profile in PROFILES else 'high_score'

    # ------------------------------------------------------------ 工具
    @staticmethod
    def lane_bounds(lane_count: int) -> tuple[int, int]:
        """返回整数车道范围 [lo, hi]：4 车道 → [-2, 1]？采用对称中心：5 车道 → [-2, 2]。"""
        lane_count = max(1, int(lane_count))
        half_lo = -(lane_count // 2)
        half_hi = lane_count - 1 + half_lo
        return half_lo, half_hi

    @staticmethod
    def threat_at(lane: float, hazards: list[Hazard], tolerance: float = HAZARD_TOLERANCE) -> float:
        """候选车道的最近威胁值：0 表示无威胁，越大越靠近车。"""
        t = 0.0
        for h in hazards:
            if abs(h.lane - lane) < tolerance and h.y > t:
                t = h.y
        return t

    def item_bonus(self, lane: float, state: Mach25State) -> float:
        # 无敌期间仍可拾取道具（延长/补充无敌与加时）；唯 pacifist 不拾取任何道具
        if self.profile == 'pacifist':
            return 0.0
        bonus = 0.0
        for it in state.items:
            if abs(it.lane - lane) >= ITEM_TOLERANCE:
                continue
            if it.kind == 'clock':
                # 时钟价值足以抵消一次变道代价（0.35）并越过迟滞阈值（0.12）
                bonus += 0.55
            elif it.kind == 'boost':
                bonus += 0.60 if self.profile in ('invincible_hunt', 'high_score') else 0.30
            elif it.kind == 'slow':
                bonus -= 0.35
        return bonus

    # ------------------------------------------------------------ 主决策
    def decide(self, state: Mach25State) -> Mach25Action:
        if self.profile == 'first_crash':
            return Mach25Action(0, 'first_crash_no_steer')

        lo, hi = self.lane_bounds(state.lane_count)
        cur = int(round(state.lane))
        cur = max(lo, min(hi, cur))
        candidates = [cur]
        if cur - 1 >= lo:
            candidates.append(cur - 1)
        if cur + 1 <= hi:
            candidates.append(cur + 1)

        ignore_hazards = state.invincible and self.profile != 'pacifist'
        margin = MARGIN_PACIFIST if self.profile == 'pacifist' else MARGIN_DEFAULT

        def score_of(lane: int) -> float:
            if self.profile == 'pacifist':
                # 视若珍宝：只求远离尖锥与圆环，不拾取任何道具
                t = self.threat_at(lane, state.hazards)
                return THREAT_WEIGHT * (1.0 - t) - SWITCH_COST * abs(lane - cur)
            t = 0.0 if ignore_hazards else self.threat_at(lane, state.hazards)
            s = THREAT_WEIGHT * (1.0 - t) - SWITCH_COST * abs(lane - cur)
            s += self.item_bonus(lane, state)
            return s

        cur_score = score_of(cur)
        best_lane = cur
        best_score = cur_score
        for lane in candidates:
            if lane == cur:
                continue
            s = score_of(lane)
            if s > best_score:
                best_score = s
                best_lane = lane

        if best_lane == cur or best_score - cur_score < margin:
            return Mach25Action(0, 'keep', cur)

        # 危险时允许更小的迟滞门槛（避免犹豫）
        cur_threat = 0.0 if ignore_hazards else self.threat_at(cur, state.hazards)
        if cur_threat >= 0.70:
            steer = 1 if best_lane > cur else -1
            return Mach25Action(steer, 'dodge', best_lane)

        if best_score - cur_score >= margin:
            return Mach25Action(1 if best_lane > cur else -1, 'switch', best_lane)
        return Mach25Action(0, 'keep', cur)