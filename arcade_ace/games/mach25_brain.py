"""25马赫策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

状态抽象：当前车道（整数/浮点）、前方尖锥列表、道具列表（均用「车道坐标 + 归一化 y」表示）。

0.3.8 M3 重写（按 12-20 录屏校准结论）：
- **保命 > 道具**：先判紧急闪避（当前车道 y≥0.72 有锥），再做「同行锥合成行」的 5 道可达性 DP
  （只回答「当前车道还能不能过」），最后才跑价值路径 DP 决定要不要为了道具变道；
- **换邻道前查目标邻道换道窗口**（y∈[0.58,0.90]）内无锥才换；两侧都被占时选窗口威胁最小的一侧；
- 无敌期间尖锥与加速/减速全部无效，只按时钟；
- 减速牌（slow_sign）只记录，价值恒 0，不参与换道决策；删除旧版假「减速瓶」。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PROFILES: tuple[str, ...] = ('high_score', 'pacifist', 'first_crash', 'invincible_hunt', 'survive')

HAZARD_TOLERANCE = 0.75      # 锥尖与候选车道的横向距离容差（单位：车道）
# 0.3.9 M29：保命闪避选邻道时，候选威胁相近优先靠中间车道（每远离中心 1 道加 0.04 罚分）。
# 21:43 局车在 -0.89 道时两邻道窗口威胁并列 0，旧排序按车道号取小直接选了左边 -2 道（撞隐藏边锥）；
# 有并列/接近时选 0 道（中间）才有左右回旋余地，也不容易被顶到墙边。
SAFETY_EDGE_BIAS = 0.04
ITEM_TOLERANCE = 0.60
SWITCH_COST = 0.35
MARGIN_DEFAULT = 0.12
MARGIN_PACIFIST = 0.05
MAX_PLAN_EVENTS = 12         # 最多向前规划的事件带数量
EVENT_MERGE_Y = 0.055        # y 差小于该值的障碍合并成同一个「同行锥墙事件」
# ---- M3 新增口径 ----
CAR_Y = 0.86                 # 车头近似 y（25 马赫近场截断线上方一点）
IMMEDIATE_Y = 0.72           # 当前车道锥 y ≥ 这个值 → 立刻闪
DODGE_Y = 0.55               # 当前车道锥 y ≥ 这个值 → 变道原因记为 dodge
SWITCH_WINDOW_Y = (0.58, 0.90)   # 换道窗口：目标车道在这个 y 带里有锥就不换
ROW_SMALL_GAP = 0.05         # 两行锥 y 间距 < 这个值 → 来不及横移（step=0）
ROW_DOUBLE_GAP = 0.16        # 两行锥 y 间距 ≥ 这个值 → 允许一次横移 2 格


def steer_arrived(lane: float, target_lane: float, direction: int, tol: float) -> bool:
    """0.3.9 M7 单向到位判定：沿转向方向已到「目标 − tol」即算到位（过冲也算到位，不等回摆）。

    direction: +1 = 右转（车道号增大），-1 = 左转（车道号减小），0 = 无方向（退回 |差| ≤ tol）。
    右转：lane ≥ target − tol；左转：lane ≤ target + tol。
    旧判定 |lane − target| ≤ tol 在 0.2s 按住滑到 1.3+ 道（过冲 > tol）时会判「未到位」，
    一直按到 HOLD_MAX_S 上限越冲越远；单向判定在越过「目标 − tol」的瞬间就松手。
    """
    lane = float(lane)
    target_lane = float(target_lane)
    tol = float(tol)
    if direction > 0:
        return lane >= target_lane - tol
    if direction < 0:
        return lane <= target_lane + tol
    return abs(lane - target_lane) <= tol


def steer_release_reason(held: float, hold_s: float, max_s: float, arrived: bool) -> str | None:
    """0.3.9 M19（定稿口径：闭环到位优先，hold_s 最小按住、max_s 上限兜底）：按住方向键何时松手。

    12-21 19:26 局实测 250km/h 下按满 0.20s 只横移 0.3–0.6 道（M10 的 200ms≈0.93 道是 470km/h 标定），
    旧版「按满 hold_s 即松」让车停在 -1.21 / +0.56 等道间位置，躲不开同一车道上的锥。
    新口径（用户定稿，2026-12-21 已接受 0.20 / MAX=0.30）：
      - held >= max_s            → '超时'（防过冲兜底，强制松手）；
      - held >= hold_s 且 arrived → '到位'（实测车锚闭环到达「目标−tol」即松手，过冲优先）；
      - 其余                      → None（继续按住，等闭环到位）。
    抖动 ±0.3 道且非单调，所以不靠时长开环，精度交给 raw.car_x 闭环。
    """
    if held >= float(max_s):
        return '超时'
    if held >= float(hold_s) and arrived:
        return '到位'
    return None


def steer_edge_blocked(lane: float, steer: int, lo: int, hi: int, margin: float) -> bool:
    """0.3.9 M18 贴边保护（重写）：只有车已进入最外侧车道外半区，才禁止继续往外打。

    19:26 局 48.914s：实测车道 -1.20（道间位置，最左车道中心 -2.0）被旧公式
    lane-1 < lo-margin（-2.2 < -2.05）判成贴边禁止左打 → 唯一能躲开 -1.1 尖锥的方向被锁死。
    新口径只看「当前位置是否已到外沿半区」：右打 → lane ≥ hi − margin 才拦；
    左打 → lane ≤ lo + margin 才拦（margin 默认 0.45 ≈ 半个车道宽）；向内打永远放行。
    """
    if steer > 0:
        return float(lane) >= float(hi) - float(margin)
    if steer < 0:
        return float(lane) <= float(lo) + float(margin)
    return False


def ocr_defer_for_steer(steering: bool, since_release: float, defer_s: float) -> bool:
    """0.3.9 M14：打方向窗口是否应推迟 HUD/结算 OCR（纯函数，便于单测）。

    按住方向键期间（steering=True）或刚松手 since_release < defer_s 内返回 True：
    这两段里主循环每帧只做取帧+视觉+松手判定，跑 OCR 会同步阻塞 0.15~0.25s，把 0.20s 的按住拖长
    （12-21 17:45 局：0.20s 拖成 0.41s → 从 -0.48 道滑到 1.56 道撞障碍）。
    """
    if steering:
        return True
    return float(since_release) < float(defer_s)


@dataclass
class Hazard:
    """尖锥/路障。lane 为浮点车道坐标（0=中央，负左正右），y 为归一化屏幕 y（越大越靠近车）。"""

    lane: float
    y: float
    kind: str = 'cone'


@dataclass
class TrackItem:
    """路面道具。kind ∈ {'clock', 'boost', 'slow_sign', 'other'}；slow_sign 只记录不参与决策。"""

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
    """多步车道动态规划：提前绕锥墙、按价值吃道具、无敌/减速战术运营。

    0.3.9 M3 换道决策：`m3_enabled` 默认 **False**（配置 `mach25_enable_m3` 可开；验证期保持默认关，实机验证通过后
    再单独提交翻默认 True）。**M1 离线指标（`tools/eval_mach25_m1.py`，方案 A：holdout 带锥帧 ≥30 出参考数字、
    带锥数 ≥200 才判定、绝对车道 tol0.30 点估计 ≥0.90 且 Wilson 95% 下界 ≥0.85）只作视觉层诊断参考，
    不再是 M3 开关门禁（2026-12-21 解除）**；M3 去留由实机验证（换道到位率、撞锥、得分）决定。关闭时
    `decide()` 只返回 keep（reason='m3_disabled_keep'），操作层只做门禁 + 结算（M4/M5）。M10 标定已定稿
    （`MACH25_STEER_HOLD_S=0.20 / HOLD_MAX_S=0.30`）；打开后换道闭环按 M7 单向到位判定（沿转向方向 ≥ 目标−0.35 道即到位）。
    2026-12-21 参考数字：0.5s 原抽 tail 73 锥 0.685 / 0.2s 重抽 tail 69 锥 0.565（均 exit 4，仅参考）。
    """

    def __init__(self, profile: str = 'high_score', m3_enabled: bool = False) -> None:
        self.profile: str = profile if profile in PROFILES else 'high_score'
        self.m3_enabled: bool = bool(m3_enabled)

    # ------------------------------------------------------------ 工具
    @staticmethod
    def lane_bounds(lane_count: int) -> tuple[int, int]:
        """返回整数车道范围 [lo, hi]：5 车道 → [-2, 2]，4 车道 → [-2, 1]。"""
        lane_count = max(1, int(lane_count))
        half_lo = -(lane_count // 2)
        half_hi = lane_count - 1 + half_lo
        return half_lo, half_hi

    @staticmethod
    def threat_at(lane: float, hazards: list[Hazard], tolerance: float = HAZARD_TOLERANCE,
                  y_max: float | None = None) -> float:
        """候选车道的最近威胁值：0 表示无威胁，越大越靠近车（y_max 给定时只看 y ≤ y_max 的锥）。"""
        t = 0.0
        for h in hazards:
            if abs(h.lane - lane) < tolerance and h.y > t and (y_max is None or h.y <= y_max):
                t = h.y
        return t

    @staticmethod
    def window_threat(lane: float, hazards: list[Hazard], tolerance: float = HAZARD_TOLERANCE) -> float:
        """M3：换道窗口（y ∈ SWITCH_WINDOW_Y）内目标车道的最近威胁；0 表示窗口内无锥、可以换过去。"""
        y_lo, y_hi = SWITCH_WINDOW_Y
        t = 0.0
        for h in hazards:
            if abs(h.lane - lane) < tolerance and y_lo <= h.y <= y_hi and h.y > t:
                t = h.y
        return t

    @staticmethod
    def safety_dodge_steer(lane: float, hazards: list[Hazard], lo: int, hi: int,
                           near_y: float = 0.55) -> int:
        """0.3.9 M29：贴脸锥保命闪避选方向（纯函数，供操作层 _safety_steer 调用/单测）。

        当前车道有 y≥near_y 的锥才闪；候选=最近整数车道 ±1 夹在 [lo,hi]；
        排序键 = 窗口威胁 + SAFETY_EDGE_BIAS*|候选车道|（威胁并列/接近时优先靠中间，不默认撞向边道）。
        """
        near = [h for h in hazards if abs(h.lane - lane) < 0.6 and h.y >= near_y]
        if not near:
            return 0
        cur_t = max(h.y for h in near)
        base = max(lo, min(hi, int(round(lane))))
        best: tuple[float, int] | None = None
        for cand in (base - 1, base + 1):
            if cand < lo or cand > hi:
                continue
            wt = Mach25Brain.window_threat(cand, hazards)
            score = wt + SAFETY_EDGE_BIAS * abs(cand)
            key = (score, abs(cand))
            if best is None or key < (best[0], abs(best[1])):
                best = (score, cand)
        if best is None:
            return 0
        score, chosen = best
        wt = score - SAFETY_EDGE_BIAS * abs(chosen)
        if wt <= 0.0 or score < cur_t:
            return -1 if chosen < base else 1
        return 0

    # ------------------------------------------------------------ 同行锥合成行 → 5 道可达性 DP
    @staticmethod
    def _row_passable(lane: int, ev: _Event, tolerance: float = HAZARD_TOLERANCE) -> bool:
        for h in ev.hazards:
            if abs(h.lane - lane) < tolerance:
                return False
        return True

    @staticmethod
    def _row_step(gap: float) -> int:
        if gap < ROW_SMALL_GAP:
            return 0
        if gap < ROW_DOUBLE_GAP:
            return 1
        return 2

    def can_survive(self, rows: list[_Event], start: int, lo: int, hi: int) -> bool:
        """M3：从 start 车道出发，逐「同行锥行」做可达性 DP：存在一条每行都踩在无锥车道的路线 → True。

        只回答「能不能过」，不做收益/代价寻优（那是 _solve_path 的事），所以很便宜。
        """
        if not rows:
            return True
        reach = {start}
        prev_y = CAR_Y
        # 按「离车从近到远」的顺序走（y 大的先遇到）
        for ev in sorted(rows, key=lambda e: -e.y):
            step = self._row_step(max(0.0, prev_y - ev.y))
            nxt: set[int] = set()
            for l in reach:
                for c in range(max(lo, l - step), min(hi, l + step) + 1):
                    if self._row_passable(c, ev):
                        nxt.add(c)
            if not nxt:
                return False
            reach = nxt
            prev_y = ev.y
        return True

    # ------------------------------------------------------------ 道具价值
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
        if item.kind == 'slow_sign':
            return 0.0          # M2：减速牌只记录，绝不为了它/躲它变道（它撞到不死，只是降速）
        if state.invincible:
            # 无敌期间尖锥免疫；加速/减速全部无效，只有时钟仍会加时结算（M3：无敌只吃时钟）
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
        # 0.3.9 M21：按 y 降序（离车最近的先遇到）—— 与 can_survive 的时间顺序一致；
        # 旧版升序导致 _solve_path 的 path[0] 取到最远事件的车道（20:30 局 20.45s 为捡远处时钟，
        # 无视 y=0.765 的锥直接选 target=+2，实车横移撞锥）。
        points.sort(key=lambda z: -z[0])

        events: list[_Event] = []
        for y, obj, typ in points:
            if not events or events[-1].y - y > EVENT_MERGE_Y:
                events.append(_Event(y=y))
            else:
                events[-1].y = min(events[-1].y, y)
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

    # ------------------------------------------------------------ 动态规划（价值层）
    def _solve_path(self, events: list[_Event], cur: int, lo: int, hi: int,
                    state: Mach25State, first_fixed: int | None = None) -> tuple[float, list[int]]:
        """求解事件带上的最优车道序列，返回 (总分, 每个事件带上的目标车道列表)。"""
        lanes = list(range(lo, hi + 1))
        n = len(events)

        # 当前车道是否马上被撞：此时第一步只允许相邻一格，且必须尽快离开
        ignore = state.invincible and self.profile != 'pacifist'
        cur_near_blocked = (not ignore) and any(
            abs(h.lane - cur) < HAZARD_TOLERANCE and h.y >= IMMEDIATE_Y for h in state.hazards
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
                # 0.3.9 M21：最近事件离车纵向距离 = CAR_Y − ev.y（旧版用 ev.y 本身 → 0.765 的贴脸锥
                # 被当成「距离 0.765」一次允许跨 3 条车道）；步长与 _row_step / can_survive 同口径
                gap = max(0.0, CAR_Y - ev.y)
                max_step = 1 if cur_near_blocked else self._row_step(gap)
                allowed = [l for l in lanes if abs(l - prev_lane) <= max_step]
            else:
                # events 已按 y 降序（近→远），两事件间距 = 上一个更近事件的 y − 当前 y
                gap = max(0.0, events[i - 1].y - ev.y)
                max_step = self._row_step(gap)
                allowed = [l for l in lanes if abs(l - prev_lane) <= max_step]

            best_score = -1e18
            best_path: list[int] = [prev_lane]
            best_lane = prev_lane
            for lane in allowed:
                move_cost = SWITCH_COST * abs(lane - prev_lane)
                reward = self._event_reward(lane, ev, state)
                penalty = self._event_penalty(lane, ev, state)
                future, fpath = solve(i + 1, lane)
                total = reward - penalty - move_cost + future
                # 同分时倾向在更近的事件就完成变道（别等到贴脸事件才横移；无敌捡时钟用例）
                tie_earlier_move = (abs(total - best_score) <= 1e-9
                                    and abs(lane - prev_lane) > abs(best_lane - prev_lane))
                if total > best_score + 1e-9 or tie_earlier_move:
                    best_score = total
                    best_lane = lane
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
        # 0.3.9 M3 默认关闭：不换道、只保速（保持当前车道）——配置 mach25_enable_m3=True 即启用；
        # M1 离线指标（holdout ≥200 锥 + tol0.30≥0.90 + Wilson 下界≥0.85）仅作视觉层诊断参考、不是门禁（参考：0.5s tail 73 锥 0.685 / 0.2s tail 69 锥 0.565）
        if not self.m3_enabled:
            return Mach25Action(0, 'm3_disabled_keep', cur)
        ignore_hazards = state.invincible and self.profile != 'pacifist'
        margin = MARGIN_PACIFIST if self.profile == 'pacifist' else MARGIN_DEFAULT

        events = self._build_events(state)
        if ignore_hazards:
            # 0.3.9 M21：无敌期锥不构成威胁，纯锥事件不参与规划（否则近处锥占掉最近事件位，远处的时钟被当成次近事件）
            events = [ev for ev in events if ev.items]
        if not events:
            return Mach25Action(0, 'keep', cur)

        # 同行锥合成行（只含锥的事件带）→ 可达性 DP 的行
        rows = [] if ignore_hazards else [ev for ev in events if ev.hazards]
        hazards = [] if ignore_hazards else state.hazards
        cur_threat = 0.0 if ignore_hazards else self.threat_at(cur, state.hazards)

        # ---- 1) 贴脸紧急：当前车道 y ≥ IMMEDIATE_Y 有锥 → 立刻闪 ----
        if cur_threat >= IMMEDIATE_Y:
            adj = [l for l in (cur - 1, cur + 1) if lo <= l <= hi]
            if adj:
                # 两侧都有威胁时选「换道窗口内威胁最小」的一侧；再按可达性 + 价值路径排
                best_lane: int | None = None
                best_key: tuple[float, int, float] | None = None
                for lane in adj:
                    wt = self.window_threat(lane, hazards)
                    feasible = 0 if self.can_survive(rows, lane, lo, hi) else 1
                    s, _p = self._solve_path(events, cur, lo, hi, state, first_fixed=lane)
                    key = (wt, feasible, -s)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_lane = lane
                if best_lane is not None and best_lane != cur:
                    return Mach25Action(1 if best_lane > cur else -1, 'dodge', best_lane)
            return Mach25Action(0, 'keep', cur)

        # ---- 2) 可达性 DP：当前车道「还能不能过」；不能过而某邻道能过 → 提前换 ----
        if rows and not self.can_survive(rows, cur, lo, hi):
            adj = [l for l in (cur - 1, cur + 1) if lo <= l <= hi]
            viable = [l for l in adj if self.can_survive(rows, l, lo, hi)]
            pool = viable if viable else adj
            if pool:
                scored: list[tuple[float, float, int]] = []
                for lane in pool:
                    wt = self.window_threat(lane, hazards)
                    s, _p = self._solve_path(events, cur, lo, hi, state, first_fixed=lane)
                    scored.append((wt, -s, lane))
                scored.sort()
                # 有可行邻道时，优先「换道窗口内无锥」的；窗口里都有锥（都不可行）→ 选威胁最小的
                top_wt = scored[0][0]
                chosen = scored[0][2]
                if viable and top_wt > 0.0:
                    ok = [t for t in scored if t[0] <= 0.0]
                    if ok:
                        chosen = ok[0][2]
                reason = 'dodge' if cur_threat >= DODGE_Y else 'switch'
                return Mach25Action(1 if chosen > cur else -1, reason, chosen)
            return Mach25Action(0, 'keep', cur)

        # ---- 3) 价值层：为道具/更优路线变道（保命已在上面两步保证） ----
        best_score, path = self._solve_path(events, cur, lo, hi, state)
        target = path[0] if path else cur
        stay_score, _ = self._solve_path(events, cur, lo, hi, state, first_fixed=cur)

        if target == cur:
            return Mach25Action(0, 'keep', cur)
        if best_score - stay_score < margin:
            return Mach25Action(0, 'keep', cur)

        # M3：换邻道前查「第一步要踩进去的邻道」换道窗口内无锥才换；有锥 → 看另一侧，都不行就保持
        step_dir = 1 if target > cur else -1
        step_lane = cur + step_dir
        if self.window_threat(step_lane, hazards) > 0.0:
            other = cur - step_dir
            alt = None
            if lo <= other <= hi and self.window_threat(other, hazards) <= 0.0 \
                    and self.can_survive(rows, other, lo, hi):
                alt = other
            if alt is None:
                return Mach25Action(0, 'keep_window_blocked', cur)
            target = alt

        if cur_threat >= DODGE_Y:
            return Mach25Action(1 if target > cur else -1, 'dodge', target)
        return Mach25Action(1 if target > cur else -1, 'switch', target)
