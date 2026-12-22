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

import math
from dataclasses import dataclass, field

PROFILES: tuple[str, ...] = ('high_score', 'pacifist', 'first_crash', 'invincible_hunt', 'survive')

HAZARD_TOLERANCE = 0.75      # 锥尖与候选车道的横向距离容差（单位：车道）
# 0.3.9 M29：保命闪避选邻道时，候选威胁相近优先靠中间车道（每远离中心 1 道加 0.04 罚分）。
# 21:43 局车在 -0.89 道时两邻道窗口威胁并列 0，旧排序按车道号取小直接选了左边 -2 道（撞隐藏边锥）；
# 有并列/接近时选 0 道（中间）才有左右回旋余地，也不容易被顶到墙边。
SAFETY_EDGE_BIAS = 0.04
# 0.3.9 M31：保命选道口径（走廊感知，替代只看目标整数车道中心）
SAFETY_LANE_HALF = 0.65      # 锥落在车道中心 ±此值内算占道（车半宽+锥半宽≈0.55，留 0.10 余量）
SAFETY_AHEAD_EPS = 0.03      # 当前车身旁 ±此值内同格的锥算「已在脚下」，不挡反向离开
SAFETY_WINDOW_Y = 0.40       # y≥此值的锥参与换道走廊判定（防往相邻锥道/穿锥方向打）
SAFETY_NEAR_Y = 0.55         # 当前格有 y≥此值的锥才触发紧急闪避
SAFETY_TOWARD_PENALTY = 0.40  # 往「锥所在偏移方向」打的附加罚分（车 -1.0 锥 -1.06 时同分选右）
# 0.3.15 M45：12-22 16:44 局实测修正右墙——旧 M41 的 +2.65 是拿 y=0.92 宽路面算的，透视下偏大 1.2 道。
# 实局闭环：车中心 lane 1.54(car_x 0.612) 即被右墙弹回，1.46 处右边仍按住却位移 -0.16，1.25→1.45 到顶后回落；
# 之后连续右打倒扣直至 21.955 anchor_ok 丢失（撞墙结算）。右墙真实接触 ≈ +1.46，留 0.18 车道安全余量：
# 规划/驾驶目标上限改为 +1.28；左墙 -1.40 有既有实局依据，保持不变。M42–M44 的浮点目标/停滞延长/高速松手全部保留。
ROAD_LANE_MIN = -1.40
ROAD_LANE_MAX = 1.46
ROAD_CENTER_MIN = ROAD_LANE_MIN
ROAD_CENTER_MAX = ROAD_LANE_MAX - 0.18
PLAN_LANE_HALF = 0.95         # 防守规划的实际安全半宽（车半宽+锥半宽+擦碰余量）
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
# 0.3.17 M46：反向滑行判定（负位移不是「按键没生效」；位移/横向速度任一明显逆转向即判）
STEER_AGAINST_PROGRESS = 0.03
STEER_AGAINST_VEL = 0.5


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


def steer_arrived_predictive(lane: float, lane_vel: float, target_lane: float, direction: int,
                             tol: float, coast_tau: float) -> bool:
    """0.3.10 M35 / 0.3.17 M46：把横向惯性（含反向滑行）算进松手判定。

    预测停点 = lane + lane_vel × coast_tau（带符号）。已越过目标直接算到位（单向过冲口径）；
    尚未到目标时，只有预测停点进入「目标 ± tol」才松手——反向惯性时停点离目标更远，
    必须继续按住刹车，既不会提前松，也不会在车还在反方向滑时误判到位。
    """
    lane = float(lane)
    target = float(target_lane)
    tau = max(0.0, float(coast_tau))
    vel = float(lane_vel)
    stop = lane + vel * tau
    if direction > 0:
        if lane >= target:
            return True
        return stop >= target - float(tol)
    if direction < 0:
        if lane <= target:
            return True
        return stop <= target + float(tol)
    return abs(stop - target) <= float(tol)


def steer_motion_against(lane: float, lane_vel: float, start_lane: float, steer_dir: int) -> bool:
    """0.3.17 M46：车是否正在朝转向的反方向移动/滑行。

    12-22 17:07 局 40.569s 左打时 lane 1.23→1.42（moved=-0.19）、横向速度仍向右；
    旧 M43 只看 moved<0.05 就当成「没生效」延长到 0.32s，反向滑行被拖成过冲。负位移/反向速度
    必须与「按键没生效」(位移≈0 且速度≈0) 区分开。
    """
    d = int(steer_dir)
    if d == 0:
        return False
    moved = (float(lane) - float(start_lane)) * d
    if moved < -STEER_AGAINST_PROGRESS:
        return True
    return float(lane_vel) * d < -STEER_AGAINST_VEL


def steer_step_target(lane: float, steer: int, target_lane: float | None, lo: float, hi: float) -> float:
    """0.3.10 M34：本次按住要到位判定的相邻整数车道。

    默认 round(lane)+steer 再 clamp；若动作自带 target_lane 且比默认目标离当前车更近（典型：惯性滑到
    true lane 2.4/2.8 越界后 edge_recover 要回 2 道，默认 round(2.4)-1=1 会跨过正确车道 2），则采用 target_lane。
    远目标（如 safety 在 0 道给 +1、target=2）仍只按相邻一格决策，不拉到 2 道。
    """
    lane_f = float(lane)
    raw = min(max(float(round(lane_f)) + float(int(steer)), float(lo)), float(hi))
    if target_lane is not None:
        tl = min(max(float(target_lane), float(lo)), float(hi))
        if abs(tl - lane_f) < abs(raw - lane_f) - 1e-9:
            return tl
    return raw


def anchor_lost_expired(anchor_ok: bool, lost_since: float | None, now: float, limit: float) -> bool:
    """0.3.17 M48：车锚连续丢失超过 limit 秒 → 应立刻松手（纯函数，便于单测）。"""
    if anchor_ok or lost_since is None:
        return False
    return (float(now) - float(lost_since)) >= max(0.0, float(limit))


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


def tap_hold_bounds(dist_lanes: float, speed_ratio: float = 1.0) -> tuple[float, float]:
    """0.3.11 M39：按键时长 ↔ 横向位移模型（按 12-22 14:33/14:34 两局 18fps 实跑重标）。

    旧 M38 用 60fps 录屏拟合出「1 道≈0.145s」，再除以速度比 → 350~470KM/H 只给 0.10~0.15s 上限；
    新两局校准实测：250KM/H 按 0.19~0.22s 总位移约 0.9~1.0 道；349KM/H 按 0.14~0.17s 位移
    0.0~0.13 道；398~472KM/H 按 0.14~0.16s 位移 0.0~0.06 道（车停在道间 -1.62，被 -1.26 的锥擦中）。
    即：高速段旧公式按得太短，且输入有约 0.08s 死区；横向加速度随速度比平方衰减。
    模型：dead=0.08s，松手后惯性 τ=0.28s，加速度 A=24.5/ratio²；解 0.5*A*x² + A*τ*x = d（x=T-dead）。
      250KM/H 1 道 → ~0.20s；350KM/H → ~0.24s；400KM/H → ~0.30s；470KM/H → ~0.41s。
    返回 (hold_s, max_s)：hold_s 是按预测该按到的时长（到位即可提前松），max_s 是超时兜底。
    """
    d = max(0.25, min(2.5, float(abs(dist_lanes))))
    sr = max(0.90, min(1.90, float(speed_ratio or 1.0)))
    dead = 0.08
    tau = 0.28
    acc = 24.5 / (sr * sr)
    # 0.5*acc*x^2 + acc*tau*x - d = 0
    b = acc * tau
    x = (-b + math.sqrt(b * b + 2.0 * acc * d)) / acc
    center = dead + max(0.02, x)
    center = max(0.12, min(0.62, center))
    min_hold = max(0.10, center - 0.03)
    max_hold = min(0.70, max(min_hold + 0.06, center * 1.25 + 0.05))
    return round(min_hold, 3), round(max_hold, 3)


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


def steer_should_extend(anchor_ok: bool, arrived: bool, held: float, max_s: float,
                        lane: float, target: float, steer_dir: int, start_lane: float,
                        extended: bool, extend_s: float = 0.32, progress: float = 0.05,
                        lane_vel: float = 0.0) -> bool:
    """0.3.14 M43 / 0.3.17 M46：按满 MAX 且沿转向方向几乎没位移 → 延长按住；反向滑行绝不延长。"""
    if not anchor_ok or arrived:
        return False
    if held >= max_s + extend_s - 1e-6:
        return False
    if steer_motion_against(lane, lane_vel, start_lane, steer_dir):
        return False  # M46：负位移/反向速度是反向滑行，不是按键没生效
    moved = (float(lane) - float(start_lane)) * int(steer_dir)
    if moved >= progress:
        return False
    if (float(target) - float(lane)) * int(steer_dir) <= 0.10:
        return False
    return not extended


def steer_wall_overshoot(lane: float, lane_vel: float, steer: int, lo: int, hi: int, coast_tau: float,
                         margin: float = 0.18) -> bool:
    """0.3.11 M40：按住期间贴边过冲硬护栏（不受最小按住时长约束，命中立刻松手）。

    12-22 15:00 局：实测 lane 0.52 右打去 2 道，最小按满护栏 0.22s 把松手拖到 lane≈1.79，
    松手后惯性继续滑到 2.27（车右沿 2.27+半宽≈2.52 越过外沿≈2.5）直接撞墙。
    这里把「按当前横向速度松手后的预测停点」对外沿做硬检查：预测会越过 hi+margin（或
    当前位置已越过外沿）时，哪怕还没按满 hold_s 也立即返回 True 让定时器松手。
    只在向外打时生效；向内回盘永远放行。
    """
    if steer == 0:
        return False
    tau = max(0.0, float(coast_tau))
    lane_f = float(lane)
    vel = float(lane_vel)
    if steer > 0:
        stop = lane_f + max(0.0, vel) * tau
        return stop > float(hi) + float(margin) or lane_f > float(hi) + float(margin) * 0.5
    stop = lane_f + min(0.0, vel) * tau
    return stop < float(lo) - float(margin) or lane_f < float(lo) - float(margin) * 0.5


def ocr_defer_for_steer(steering: bool, since_release: float, defer_s: float) -> bool:
    """0.3.9 M14：打方向窗口是否应推迟 HUD/结算 OCR（纯函数，便于单测）。

    按住方向键期间（steering=True）或刚松手 since_release < defer_s 内返回 True：
    这两段里主循环每帧只做取帧+视觉+松手判定，跑 OCR 会同步阻塞 0.15~0.25s，把 0.20s 的按住拖长
    （12-21 17:45 局：0.20s 拖成 0.41s → 从 -0.48 道滑到 1.56 道撞障碍）。
    """
    if steering:
        return True
    return float(since_release) < float(defer_s)


_CONE_YH = 0.295
_CONE_SIZE_K = 0.36
_CONE_SIZE_MIN_H = 0.025
_CONE_Y_SIZE_TOL = 0.16
_CONE_SIZE_RATE_MIN = 0.04
_CONE_TTC_MIN_S = 0.05
_CONE_TTC_MAX_S = 3.0


@dataclass
class Hazard:
    """尖锥/路障。lane 为浮点车道坐标（0=中央，负左正右），y 为归一化屏幕 y（越大越靠近车）。

    0.3.18 M50：h/w 为归一化像素高/宽；y_est 为“底部 y + 锥像素高度反推距离”融合后的观测 y；
    ttc 为融合后的预计撞击时间（秒，0=未估计）。旧调用方只传 lane/y 时全部保持原行为。
    """

    lane: float
    y: float
    kind: str = 'cone'
    h: float = 0.0
    w: float = 0.0
    y_est: float = 0.0
    ttc: float = 0.0


def hazard_effective_y(h: Hazard) -> float:
    y_est = float(getattr(h, 'y_est', 0.0) or 0.0)
    return y_est if y_est > 0.0 else float(h.y)


def hazard_ttc(h: Hazard, y_rate: float = 0.35, car_y: float = 0.84) -> float:
    """M50：优先用融合 TTC；没有时退回旧口径 (car_y - y)/y_rate。"""
    ttc = float(getattr(h, 'ttc', 0.0) or 0.0)
    if ttc > 0.0:
        return max(0.0, min(_CONE_TTC_MAX_S, ttc))
    rate = max(0.14, min(1.2, float(y_rate or 0.35)))
    return max(0.0, (float(car_y) - hazard_effective_y(h)) / rate)


def fuse_cone_observation(y: float, h: float, y_prev: float | None, h_prev: float | None,
                          dt: float, y_rate: float, k_size: float | None = None,
                          car_y: float = 0.84) -> tuple[float, float, float]:
    """M50：由「锥底到车头的可见道路长度 (car_y-y)」+「锥像素高度」估距离/TTC。

    透视下 h_norm = Kc*(y_bottom - YH) → y_size = YH + h_norm/Kc；
    h 的增长速率给相对 TTC：h=Kc'/(Z0-vt) 时 TTC ≈ h/(dh/dt)。
    返回 (y_est, ttc, y_size)；样本不可信时退回原 y / y_rate 口径。
    """
    k = float(k_size or _CONE_SIZE_K)
    if k <= 1e-6:
        k = _CONE_SIZE_K
    yh = _CONE_YH
    rate = max(0.14, min(1.2, float(y_rate or 0.35)))
    y_size = 0.0
    y_est = float(y)
    min_h = _CONE_SIZE_MIN_H
    if float(h) >= min_h:
        cand = yh + float(h) / k
        if 0.0 <= cand <= 1.1 and abs(cand - float(y)) <= _CONE_Y_SIZE_TOL:
            y_size = cand
            y_est = 0.65 * float(y) + 0.35 * cand
    t_y = max(0.0, (float(car_y) - y_est) / rate)
    ttc = t_y
    if (float(h) >= min_h and h_prev is not None and float(h_prev) > 0.0
            and 0.015 <= float(dt) <= 0.25):
        h_ratio = float(h) / float(h_prev)
        growth = (float(h) - float(h_prev)) / float(dt)
        if 0.9 <= h_ratio <= 2.2 and growth >= _CONE_SIZE_RATE_MIN:
            t_size = float(h) / max(growth, 1e-6)
            if 0.35 * t_y <= t_size <= 2.5 * t_y:
                ttc = 0.5 * t_y + 0.5 * t_size
    ttc = max(_CONE_TTC_MIN_S, min(_CONE_TTC_MAX_S, ttc))
    return y_est, ttc, y_size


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
    lane_vel: float = 0.0             # 0.3.17 M46/M49：实测横向速度（道/秒，带符号）


@dataclass
class Mach25Action:
    """策略输出：steer ∈ {-1 左, 0 保持, +1 右}。"""

    steer: int = 0
    reason: str = ''
    target_lane: float | None = None


@dataclass
class _Event:
    y: float
    hazards: list[Hazard] = field(default_factory=list)
    items: list[TrackItem] = field(default_factory=list)


class Mach25Brain:
    """多步车道动态规划：提前绕锥墙、按价值吃道具、无敌/减速战术运营。

    0.3.9 M3 换道决策：`m3_enabled` 默认 **False**（配置 `mach25_enable_m3` 可开；验证期保持默认关，实机验证通过后
    再单独提交翻默认 True）。离线固定车道评估已废弃（跑道不固定，离线指标无代表意义）；M3 去留只由实机验证
    （换道到位率、撞锥、得分）决定。关闭时 `decide()` 只返回 keep（reason='m3_disabled_keep'），操作层只做
    门禁 + 结算（M4/M5）。M10 标定已定稿（`MACH25_STEER_HOLD_S=0.20 / HOLD_MAX_S=0.30`）；打开后换道闭环按
    M7 单向到位判定（沿转向方向 ≥ 目标−0.35 道即到位）。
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
    def _hazard_blocks_move(lane: float, target: float, h: Hazard,
                            window_y: float = SAFETY_WINDOW_Y,
                            lane_half: float = SAFETY_LANE_HALF,
                            ahead_eps: float = SAFETY_AHEAD_EPS) -> bool:
        """从 lane 横移到 target 的「走廊」是否被锥 h 挡住。

        旧版只查目标整数车道中心 ±0.75 的窗口威胁，车在 -0.62、锥在 -1.06 时会判「-2 道清空」、
        实际横移正好穿锥。新口径分三段：
        - 锥在目标车道 ±lane_half 内 → 挡；
        - 向右移：锥在 (lane+eps, target+half) 这段前方走廊内 → 挡（已在车左侧/脚下的不挡，允许离开）；
        - 向左移：对称，锥在 (target-half, lane-eps) 内 → 挡。
        """
        if h.y < window_y:
            return False
        if abs(h.lane - target) < lane_half:
            return True
        if target > lane:
            return (h.lane > lane + ahead_eps) and (h.lane < target + lane_half)
        if target < lane:
            return (h.lane < lane - ahead_eps) and (h.lane > target - lane_half)
        return False

    @staticmethod
    def corridor_threat(lane: float, target: float, hazards: list[Hazard],
                        window_y: float = SAFETY_WINDOW_Y,
                        lane_half: float = SAFETY_LANE_HALF) -> float:
        """从 lane 横移到 target 的走廊内最高威胁 y（0 = 全程无锥）。"""
        t = 0.0
        for h in hazards:
            if Mach25Brain._hazard_blocks_move(lane, target, h, window_y, lane_half) and h.y > t:
                t = float(h.y)
        return t

    @staticmethod
    def switch_path_safe(lane: float, target: float, hazards: list[Hazard],
                         window_y: float = 0.35) -> bool:
        """主动换道/为道具变道前的安全校验：当前格近处无锥，且横移走廊（含目标车道）无锥。

        22:48 局实录：车在 0 道（+0.30），脑为吃道具把目标定到 -1 道，而 -1 道 y=.54 已有锥；
        旧 window_threat 窗口从 y=.58 起算没看见，车切进 -1 道后 0.4s 撞锥。故主动换道改用更宽窗口。
        """
        if abs(float(target) - float(lane)) < 1e-6:
            return True
        for h in hazards:
            if h.y >= max(window_y, 0.45) and abs(h.lane - lane) < 0.40:
                return False
        return Mach25Brain.corridor_threat(lane, target, hazards, window_y=window_y) <= 0.0

    @staticmethod
    def safety_dodge_steer(lane: float, hazards: list[Hazard], lo: int, hi: int,
                           near_y: float = SAFETY_NEAR_Y) -> int:
        """0.3.9 M31：走廊感知的贴脸锥保命闪避方向（纯函数，供操作层 _safety_steer/单测）。

        1. 当前车道 ±SAFETY_LANE_HALF 内有 y≥near_y 的锥才触发；
        2. 候选 = 范围内所有整数车道（按 |候选−lane| 升序），对每个候选计算横移走廊威胁
           （见 _hazard_blocks_move，含目标车道本身与途中穿过的锥）；
        3. 排序键 = 2*走廊威胁 + 0.10*横移距离 + SAFETY_EDGE_BIAS*|车道| + 朝锥偏移方向罚分；
           即：先保证不穿锥/不切进锥道，再偏好近、靠中、远离当前锥的一侧；
        4. 不再有「优先级几乎总选左」的 base±1 对称假设；车在 -0.62、锥在 -1.06 时选 +1（右），
           而不是旧版的 -1（左，正穿锥）。
        """
        near = [h for h in hazards if abs(h.lane - lane) < SAFETY_LANE_HALF and h.y >= near_y]
        if not near:
            return 0
        # 0.3.15 M45：候选按真实安全中心边界 [-1.40,+1.28] 夹紧，别再把右墙外/墙边当逃生道
        candidates = []
        for c in range(lo, hi + 1):
            eff = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(c)))
            if abs(eff - float(lane)) >= 0.5:
                candidates.append(eff)
        if not candidates:
            candidates = [max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(c)))
                          for c in range(lo, hi + 1) if abs(float(c) - lane) > 1e-6]
        if not candidates:
            return 0
        best: tuple[float, float, int, int] | None = None  # (score, key, cand, direction)
        for cand in candidates:
            ct = Mach25Brain.corridor_threat(lane, cand, hazards, window_y=SAFETY_WINDOW_Y)
            direction = 1 if cand > lane else -1
            score = (2.0 * ct + 0.10 * abs(cand - lane)
                     + SAFETY_EDGE_BIAS * abs(cand))
            key = (score, abs(cand - lane))
            if best is None or key < best[:2]:
                best = (score, abs(cand - lane), cand, direction)
        if best is None:
            return 0
        return best[3]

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

    # ------------------------------------------------------------ 0.3.10 M38-beta 防守车道规划
    def plan_lane(self, state: Mach25State, y_rate: float = 0.35) -> Mach25Action | None:
        """先保命、再谈吃道具的「提前一格」防守选道（返回 None = 当前无威胁，交给 decide 做收益规划）。

        与旧 safety_dodge 的区别：
        1. 从 y≥0.36 就评估（旧 safety 要 y≥0.55 才触发，250KM/H 只剩 ~0.5s，常常来不及）；
        2. 同时看「纵向剩余时间 margin」与「横移所需时间」：t_hit=(0.84-y)/y_rate，
           t_need=0.12+0.12*dist；margin 小的车道重罚，已经来不及变道的锥道直接 100+ 罚分；
        3. 评估横移走廊：目标车道本身或扫过路径上有近处锥都罚，避免从两道锥中间斜穿/切进邻锥道；
        4. 只要当前实际车道（浮点 lane）被任何 y∈[0.36,0.84] 的锥覆盖，stay_cost 至少 8 分，
           即使很远也提前选边（换道是提前动作，不是贴脸闪现）；所有候选都被占才 keep。
        5. 候选按 (cost, 距离, 靠中) 稳定排序，同一局面不会左右抖动；外侧道加 0.20 分轻微靠中。
        """
        if self.profile == 'first_crash' or state.invincible:
            return None
        if not state.hazards:
            return None
        lo, hi = self.lane_bounds(state.lane_count)
        cur_raw = float(state.lane)
        # 0.3.15 M45：规划只在真实可行驶物理边界内进行（左墙 -1.40 / 右墙接触 1.46，中心上限 1.28）
        cur = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, cur_raw))
        car_y = 0.84
        half = PLAN_LANE_HALF
        rate = max(0.14, min(1.2, float(y_rate or 0.35)))
        hazards = [h for h in state.hazards if 0.30 <= hazard_effective_y(h) <= car_y + 0.03]
        if not hazards:
            return None

        def lane_cost(cand: float, is_stay: bool) -> float:
            cost = 0.0
            dist = abs(float(cand) - cur)
            need_t = 0.0 if is_stay else 0.12 + 0.12 * dist
            for h in hazards:
                hy = hazard_effective_y(h)
                if hy < 0.36:
                    continue
                if abs(float(h.lane) - float(cand)) < half:
                    t_hit = hazard_ttc(h, rate, car_y)
                    margin = t_hit - need_t
                    cost += 8.0
                    if margin <= 0.0:
                        cost += 120.0 + 60.0 * (0.15 - margin)
                    elif margin < 0.50:
                        cost += 24.0 * (0.50 - margin) / 0.50
                    elif margin < 1.00:
                        cost += 3.0 * (1.00 - margin)
            if not is_stay:
                x_lo = min(cur, float(cand)) - 0.62
                x_hi = max(cur, float(cand)) + 0.62
                for h in hazards:
                    hy = hazard_effective_y(h)
                    if hy < 0.38 or abs(float(h.lane) - float(cand)) >= half:
                        continue
                    if x_lo < float(h.lane) < x_hi:
                        t_hit = hazard_ttc(h, rate, car_y)
                        if t_hit < need_t + 0.12:
                            cost += 35.0
                cost += 0.70 * dist + 0.20 * abs(float(cand))
            return cost

        stay_cost = lane_cost(cur, True)
        if stay_cost <= 0.0:
            return None
        # 候选不再只有 5 个整数车道：加入墙内可达整数道 + 相邻锥之间「安全空隙的中点」。
        # 15:31 局锥在 -0.53 / +1.68，整数道全被 0.95 半宽覆盖，旧版只剩最左 -2（实际是墙外），
        # 车被左墙卡在 -1.41 与锥擦撞；两锥间中点 +0.575 才是真正能过的连续车道。
        cand_set: set[float] = {round(cur, 3)}
        for c in range(lo, hi + 1):
            ef = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(c)))
            if abs(ef - cur) <= 2.05:
                cand_set.add(round(ef, 3))
        blocked: list[tuple[float, float]] = []
        for h in hazards:
            if hazard_effective_y(h) < 0.36:
                continue
            a = max(ROAD_CENTER_MIN, float(h.lane) - half)
            b = min(ROAD_CENTER_MAX, float(h.lane) + half)
            if b > a:
                blocked.append((a, b))
        blocked.sort()
        merged: list[tuple[float, float]] = []
        for a, b in blocked:
            if merged and a <= merged[-1][1] + 1e-6:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        pos = ROAD_CENTER_MIN
        for a, b in merged + [(ROAD_CENTER_MAX, ROAD_CENTER_MAX)]:
            if a - pos > 0.08:
                mid = round((pos + a) / 2.0, 3)
                if abs(mid - cur) <= 2.05:
                    cand_set.add(mid)
            pos = max(pos, b)
        scored: list[tuple[float, float, float, float]] = []
        for c in sorted(cand_set):
            # 当前就在该位置附近 → 同一位置不算「换道」
            if abs(float(c) - cur) < 0.08:
                cost = stay_cost
            else:
                cost = lane_cost(float(c), False)
            scored.append((cost, abs(float(c) - cur), abs(float(c)), float(c)))
        scored.sort()
        best_cost, best_dist, _, best = scored[0]
        if best_dist < 0.15 or best_cost >= stay_cost - 0.35:
            return Mach25Action(0, 'lane_plan_keep', round(max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, cur_raw)), 2))
        return Mach25Action(1 if best > cur else -1, 'lane_plan', round(best, 2))

    # ------------------------------------------------------------ 0.3.17 M49 轨迹选道（先 shadow）
    @staticmethod
    def simulate_lane_path(lane: float, lane_vel: float, steer: int, target: float,
                           horizon: float = 0.60, dt: float = 0.05) -> list[float]:
        """M49：按初始横向速度/转向方向粗模拟未来 0.6s 的车道位置（只用于 shadow 对比，不参与控制）。"""
        x = float(lane)
        v = float(lane_vel)
        s = int(steer)
        xs = [x]
        steps = max(1, int(round(float(horizon) / float(dt))))
        for _ in range(steps):
            if s == 0:
                a = -v / 0.25          # 松手后惯性衰减
            elif (float(target) - x) * s <= 0.05:
                a = -v / 0.18          # 已到目标附近，避免继续加速
            else:
                a = s * 18.0           # 朝目标方向加速/反向刹车
            v += a * float(dt)
            if s == 0:
                v = max(-6.0, min(6.0, v))
            elif v * s > 5.5:
                v = s * 5.5
            x += v * float(dt)
            xs.append(x)
        return xs

    @staticmethod
    def trajectory_collides(xs: list[float], hazards: list[Hazard], y_rate: float = 0.35,
                            dt: float = 0.05) -> bool:
        """M49：用锥的纵向逼近速率估算撞击时刻，查模拟轨迹是否与任一锥/边墙相撞。"""
        rate = max(0.14, min(1.2, float(y_rate or 0.35)))
        max_t = (len(xs) - 1) * float(dt)
        half = float(SAFETY_LANE_HALF)
        for h in hazards:
            hy = hazard_effective_y(h)
            if hy < 0.35 or hy > 0.86:
                continue
            t_hit = hazard_ttc(h, rate, 0.84)
            if t_hit > max_t:
                continue
            idx = max(0, min(len(xs) - 1, int(round(t_hit / dt))))
            if abs(float(xs[idx]) - float(h.lane)) < half:
                return True
        for x in xs:
            if x < ROAD_CENTER_MIN - 0.05 or x > ROAD_CENTER_MAX + 0.05:
                return True
        return False

    def trajectory_recommend(self, state: Mach25State, y_rate: float = 0.35) -> Mach25Action | None:
        """M49 轨迹采样推荐：当前保持/左/右各模拟 0.6s，当前路径安全→keep，否则给安全侧；仅 shadow 日志。"""
        if self.profile == 'first_crash' or state.invincible or not state.hazards:
            return None
        cur = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(state.lane)))
        keep_xs = self.simulate_lane_path(cur, state.lane_vel, 0, cur)
        if not self.trajectory_collides(keep_xs, state.hazards, y_rate):
            return Mach25Action(0, 'm49_shadow_keep', round(cur, 2))
        safe: list[tuple[float, float, int, float]] = []
        for s in (-1, 1):
            target = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX,
                                              steer_step_target(cur, s, None, ROAD_CENTER_MIN, ROAD_CENTER_MAX)))
            if abs(target - cur) < 0.08:
                continue
            xs = self.simulate_lane_path(cur, state.lane_vel, s, target)
            if not self.trajectory_collides(xs, state.hazards, y_rate):
                safe.append((abs(target - cur), abs(target), s, target))
        if safe:
            safe.sort()
            _, _, s, target = safe[0]
            return Mach25Action(s, 'm49_shadow', round(target, 2))
        return Mach25Action(0, 'm49_no_safe', round(cur, 2))

    # ------------------------------------------------------------ 主决策
    def decide(self, state: Mach25State) -> Mach25Action:
        if self.profile == 'first_crash':
            return Mach25Action(0, 'first_crash_no_steer')

        lo, hi = self.lane_bounds(state.lane_count)
        cur = int(round(state.lane))
        cur = max(lo, min(hi, cur))
        # 0.3.9 M3 默认关闭：不换道、只保速（保持当前车道）——配置 mach25_enable_m3=True 即启用；
        # 离线固定车道评估已废弃（跑道不固定），M3 去留只由实机验证决定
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
            # 0.3.9 M31：贴脸闪避也改用走廊感知（与操作层 safety_dodge_steer 同口径），
            # 不再用 ±0.75 的 window_threat 误把旁边锥道当清空/把反向穿锥当最优。
            d = self.safety_dodge_steer(state.lane, hazards, lo, hi, near_y=IMMEDIATE_Y)
            if d == 0:
                base = max(lo, min(hi, int(round(state.lane))))
                adj = [l for l in (base - 1, base + 1) if lo <= l <= hi]
                feasible = [l for l in adj if self.can_survive(rows, l, lo, hi)]
                pool = feasible if feasible else adj
                if pool:
                    pool.sort(key=lambda l: (self.window_threat(l, hazards), abs(l)))
                    d = 1 if pool[0] > state.lane else -1
            if d != 0:
                target = max(lo, min(hi, int(round(state.lane + d))))
                if target == cur and abs(state.lane - cur) < 0.35:
                    target = max(lo, min(hi, cur + d))
                return Mach25Action(d, 'dodge', target)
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
