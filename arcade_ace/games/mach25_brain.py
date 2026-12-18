"""25马赫策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

状态抽象：当前车道（整数/浮点）、前方尖锥列表、道具列表（均用「车道坐标 + 归一化 y」表示）。

策略不是只看当前车道左右一格，而是把前方「同一 y 带」的尖锥/道具合并成事件序列（远→近），
在车道状态空间上做带约束的动态规划：
- 每一步允许横移 1 格（距离足够时可 2 格），普通锥墙必须提前绕开，避免死胡同；
- 当前车道即将被撞（y≥0.72）时立即执行 dodge，优先级高于拾取与迟滞；
- 时钟（加时=分数，且第 3 个触发无敌）最高价值；加速次之；
- 无敌期间尖锥与加速/减速全部无效，只按时钟，不冒无意义的风险；
- 追求极致分数时允许「战术吃减速」：前方尖锥密度高且车速较快时主动降速保命；
- 迟滞判定：与「第一段保持在当前车道」的最优路径分数比较，优势不足则保持，避免左右抖动。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROFILES: tuple[str, ...] = ('high_score', 'pacifist', 'first_crash', 'invincible_hunt', 'survive')

HAZARD_TOLERANCE = 0.75      # 锥尖与候选车道的横向距离容差（单位：车道）
ITEM_TOLERANCE = 0.60
SWITCH_COST = 0.35
MARGIN_DEFAULT = 0.12
MARGIN_PACIFIST = 0.05
MAX_PLAN_EVENTS = 12         # 最多向前规划的事件带数量
EVENT_MERGE_Y = 0.055        # y 差小于该值的障碍合并成同一个「锥墙事件」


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
    speed: float = 1.0                 # 相对车速（加速道具后 >1）
    clocks_collected: int = 0         # 距离触发无敌已吃的时钟数（0/1/2）


@dataclass
class Mach25Action:
    """策略输出：steer ∈ {-1 左, 0 保持, +1 右}。"""

    steer: int = 0
    reason: str = ''
    target_lane: int | None = None


@dataclass
class _Event:
    y: float
    hazards: list[Hazard] = field(default_factory=list)
    items: list[TrackItem] = field(default_factory=list)


class Mach25Brain:
    """多步车道动态规划：提前绕锥墙、按价值吃道具、无敌/减速战术运营。"""

    def __init__(self, profile: str = 'high_score') -> None:
        self.profile: str = profile if profile in PROFILES else 'high_score'

    # ------------------------------------------------------------ 工具
    @staticmethod
    def lane_bounds(lane_count: int) -> tuple[int, int]:
        """返回整数车道范围 [lo, hi]：5 车道 → [-2, 2]，4 车道 → [-2, 1]。"""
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
        """某条车道上（横向容差内）所有道具的综合收益。"""
        if self.profile == 'pacifist':
            return 0.0
        bonus = 0.0
        for it in state.items:
            if abs(it.lane - lane) < ITEM_TOLERANCE:
                bonus += self._item_value(it, state)
        return bonus

    def _item_value(self, item: TrackItem, state: Mach25State) -> float:
        if self.profile == 'pacifist':
            return 0.0
        if state.invincible:
            # 无敌期间尖锥免疫；加速/减速全部无效，只有时钟仍会加时结算
            return 2.6 if item.kind == 'clock' else 0.0

        if item.kind == 'clock':
            # 时钟 = 额外存活时间 = 更高分数；第三个时钟触发无敌，价值更高
            v = 2.4
            if state.clocks_collected >= 2:
                v += 0.9
            if state.time_left is not None and state.time_left <= 8.0:
                v += 1.2
            return v
        if item.kind == 'boost':
            if self.profile == 'invincible_hunt':
                base = 0.9
            elif self.profile == 'high_score':
                base = 1.25
            elif self.profile == 'survive':
                base = 0.8
            else:
                base = 0.7
            if state.speed >= 1.35:
                base *= 0.55      # 已经高速时边际收益下降
            return base
        if item.kind == 'slow':
            # 战术减速：前方锥墙密集且当前速度较快时，主动降速换来更高的生存/容错
            dense = sum(1 for h in state.hazards if h.y >= 0.42)
            if self.profile in ('high_score', 'survive') and dense >= 5 and state.speed > 1.02:
                return 0.55
            if self.profile == 'survive' and dense >= 4:
                return 0.35
            return -1.4
        if item.kind == 'other':
            return 0.35 if self.profile in ('high_score', 'survive') else 0.15
        return 0.0

    # ------------------------------------------------------------ 事件建模
    @staticmethod
    def _build_events(state: Mach25State) -> list[_Event]:
        points: list[tuple[float, Hazard | TrackItem, str]] = []
        for h in state.hazards:
            if 0.08 <= h.y <= 1.05:
                points.append((h.y, h, 'h'))
        for it in state.items:
            if 0.08 <= it.y <= 1.05:
                points.append((it.y, it, 'i'))
        points.sort(key=lambda z: z[0])

        events: list[_Event] = []
        for y, obj, typ in points:
            if not events or y - events[-1].y > EVENT_MERGE_Y:
                events.append(_Event(y=y))
            else:
                events[-1].y = max(events[-1].y, y)
            if typ == 'h':
                events[-1].hazards.append(obj)  # type: ignore[arg-type]
            else:
                events[-1].items.append(obj)    # type: ignore[arg-type]
        if len(events) > MAX_PLAN_EVENTS:
            # 只保留离车最近的若事件（y 越大越近）
            events = events[-MAX_PLAN_EVENTS:]
        return events

    def _event_penalty(self, lane: int, ev: _Event, state: Mach25State) -> float:
        if state.invincible and self.profile != 'pacifist':
            return 0.0
        worst = 0.0
        for h in ev.hazards:
            if abs(h.lane - lane) < HAZARD_TOLERANCE:
                if h.y >= 0.80:
                    w = 80.0 + 40.0 * h.y
                    if self.profile == 'pacifist':
                        w += 30.0
                elif h.y >= 0.65:
                    w = 20.0 + 24.0 * h.y
                else:
                    w = 4.0 + 6.0 * h.y
                worst = max(worst, w)
        return worst

    def _event_reward(self, lane: int, ev: _Event, state: Mach25State) -> float:
        if self.profile == 'pacifist':
            return 0.0
        v = 0.0
        for it in ev.items:
            if abs(it.lane - lane) < ITEM_TOLERANCE:
                v += self._item_value(it, state)
        # 远处道具可能因后续画面滚动而变化，距离越远折扣越大
        return v * (0.85 + 0.15 * min(1.0, max(0.0, ev.y)))

    # ------------------------------------------------------------ 动态规划
    def _solve_path(self, events: list[_Event], cur: int, lo: int, hi: int,
                    state: Mach25State, first_fixed: int | None = None) -> tuple[float, list[int]]:
        """求解事件带上的最优车道序列，返回 (总分, 每个事件带上的目标车道列表)。"""
        lanes = list(range(lo, hi + 1))
        n = len(events)

        # 当前车道是否马上被撞：此时第一步只允许相邻一格，且必须尽快离开
        ignore = state.invincible and self.profile != 'pacifist'
        cur_near_blocked = (not ignore) and any(
            abs(h.lane - cur) < HAZARD_TOLERANCE and h.y >= 0.72 for h in state.hazards
        )

        memo: dict[tuple[int, int], tuple[float, list[int]]] = {}

        def solve(i: int, prev_lane: int) -> tuple[float, list[int]]:
            if i >= n:
                return 0.0, []
            key = (i, prev_lane)
            if key in memo:
                return memo[key]
            ev = events[i]
            if i == 0 and first_fixed is not None:
                allowed = [first_fixed]
            elif i == 0:
                gap = max(0.0, ev.y)
                max_step = 1 if cur_near_blocked else (3 if gap >= 0.16 else 2)
                allowed = [l for l in lanes if abs(l - prev_lane) <= max_step]
            else:
                gap = max(0.0, ev.y - events[i - 1].y)
                max_step = 2 if gap >= 0.16 else 1
                allowed = [l for l in lanes if abs(l - prev_lane) <= max_step]

            best_score = -1e18
            best_path: list[int] = [prev_lane]
            for lane in allowed:
                move_cost = SWITCH_COST * abs(lane - prev_lane)
                reward = self._event_reward(lane, ev, state)
                penalty = self._event_penalty(lane, ev, state)
                future, fpath = solve(i + 1, lane)
                total = reward - penalty - move_cost + future
                if total > best_score:
                    best_score = total
                    best_path = [lane] + fpath
            memo[key] = (best_score, best_path)
            return memo[key]

        return solve(0, cur)

    # ------------------------------------------------------------ 主决策
    def decide(self, state: Mach25State) -> Mach25Action:
        if self.profile == 'first_crash':
            return Mach25Action(0, 'first_crash_no_steer')

        lo, hi = self.lane_bounds(state.lane_count)
        cur = int(round(state.lane))
        cur = max(lo, min(hi, cur))
        ignore_hazards = state.invincible and self.profile != 'pacifist'
        margin = MARGIN_PACIFIST if self.profile == 'pacifist' else MARGIN_DEFAULT

        events = self._build_events(state)
        if not events:
            return Mach25Action(0, 'keep', cur)

        best_score, path = self._solve_path(events, cur, lo, hi, state)
        target = path[0] if path else cur

        # 与「第一段继续留在当前车道」的最优后续比较，防止无意义抖动
        stay_score, _ = self._solve_path(events, cur, lo, hi, state, first_fixed=cur)

        cur_threat = 0.0 if ignore_hazards else self.threat_at(cur, state.hazards)
        immediate_danger = cur_threat >= 0.72

        if immediate_danger:
            # 紧急闪避：只在相邻车道里选「眼前更安全且后续更优」的一条
            adj = [cur - 1, cur + 1]
            best_adj: int | None = None
            best_adj_score = -1e18
            for lane in adj:
                if lane < lo or lane > hi:
                    continue
                adj_threat = self.threat_at(lane, state.hazards)
                if adj_threat >= 0.80:
                    continue
                s, _p = self._solve_path(events, cur, lo, hi, state, first_fixed=lane)
                # 眼前威胁越低越优先，其次看整条路径
                s -= 6.0 * adj_threat
                if s > best_adj_score:
                    best_adj_score = s
                    best_adj = lane
            if best_adj is not None and best_adj != cur:
                return Mach25Action(1 if best_adj > cur else -1, 'dodge', best_adj)
            # 两侧都危险：退而求其次，朝全局最优路径走
            if target != cur:
                return Mach25Action(1 if target > cur else -1, 'dodge', target)

        if target == cur:
            return Mach25Action(0, 'keep', cur)

        if best_score - stay_score < margin:
            return Mach25Action(0, 'keep', cur)

        if cur_threat >= 0.55:
            return Mach25Action(1 if target > cur else -1, 'dodge', target)
        return Mach25Action(1 if target > cur else -1, 'switch', target)