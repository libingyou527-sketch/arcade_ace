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
from dataclasses import dataclass, field, replace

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
# 0.3.20 M56：修正 M45 的 3 车道误判。12-22 21:52 截图在车行 y=.86 实测绿色路面宽
# 0.444 屏幕宽 = 5.24 个 lane_pitch（lane_pitch=.08475），即 5 车道 [-2..2]、左右墙约 ±2.6 道；
# ring 里 ±2.1 的锥是真实外侧车道锥，不是墙饰鬼影。M45 把 lane≈1.46 当成墙，导致外侧两车道
# 永远不可达；7.9s 中/右三车道同时有锥时只能 keep 撞死。现在候选恢复 [-2..2]，中心安全带 ±2.05，
# 超出 ±2.05 才触发回正；M42/M44 的浮点目标/停滞延长/高速松手全部保留。
ROAD_LANE_MIN = -2.25
ROAD_LANE_MAX = 2.25
ROAD_CENTER_MIN = -2.05
ROAD_CENTER_MAX = 2.05
PLAN_HAZARD_LANE_MARGIN = 0.55  # 只丢掉墙外 > ±2.8 的假锥；±2.1 是真外侧锥，必须保留
PLAN_GAP_MIN_WIDTH = 0.28       # 空隙口袋候选最小宽度；只在整数道全被覆盖时作应急
PLAN_MOVE_MIN_PROGRESS = 0.04   # M58：沿转向方向至少真实移动此距离，才允许“到位”松手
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
# 0.3.19 M52：横向控制模型（12-22 21:09 ring 标定：按键响应≈0.08s、加速度≈24~30道/s²、松手惯性 τ≈0.34s）
STEER_RESPONSE_LATENCY_S = 0.08
STEER_MODEL_ACCEL = 24.0
STEER_CONTROL_COAST_TAU_S = 0.34
STEER_CONTROL_DEADBAND = 0.10
STEER_BRAKE_OVERSHOOT = 0.18
# 0.3.19 M53：时序轨迹规划（不再用静态并集/累加锥罚分）
PLAN_TIME_HORIZON_S = 1.40
PLAN_TIME_DT = 0.05
PLAN_TIME_ACCEL = 28.0
PLAN_TIME_MAX_SPEED = 8.5
PLAN_TIME_COAST_TAU = 0.34
PLAN_TIME_DEADBAND = 0.035
PLAN_TIME_BRAKE_MARGIN = 0.10
PLAN_HARD_VETO_S = 0.55
PLAN_TARGET_BONUS = 0.45
PLAN_TARGET_TOL = 0.18
PLAN_CENTER_SNAP_MIN = 0.20     # 无近锥时离整数中心超过此值就吸附回车道中心
# 0.3.23 M71–M72：目标承诺（仅安全且可达时延续）+ 扫掠可达性（TTC 误差窗/目标可达距离）
PLAN_TARGET_CLEAR_HORIZON_S = 1.0   # M71：旧目标车道必须未来 1.0s 无锥才允许覆盖新规划
PLAN_SWEEP_HALF_S = 0.08            # M72：撞击时刻前后扫掠采样半窗（覆盖 TTC 抖动）
PLAN_REACH_TOL = 0.55               # M72：1.4s 模拟终点离目标 ≤ 此值才算可达
PLAN_UNREACHABLE_PENALTY = 0.8      # M72：安全但不可达目标的软惩罚（不越过保命排序）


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
                             tol: float, coast_tau: float, latency: float = 0.0,
                             accel: float = 0.0) -> bool:
    """0.3.10 M35 / 0.3.17 M46 / 0.3.19 M52：把横向惯性+按键响应延迟算进松手判定。

    预测停点 = lane + lane_vel × (coast_tau + latency) + 0.5 × dir × accel × latency × (latency + 2τ)
    默认 latency=accel=0 时与旧公式 lane + lane_vel × τ 完全一致（旧单测/旧调用不变）。
    """
    lane = float(lane)
    target = float(target_lane)
    tau = max(0.0, float(coast_tau))
    vel = float(lane_vel)
    lat = max(0.0, float(latency))
    acc = max(0.0, float(accel))
    d = 1.0 if direction > 0 else (-1.0 if direction < 0 else 0.0)
    stop = lane + vel * (tau + lat) + d * 0.5 * acc * lat * (lat + 2.0 * tau)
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


def brake_reverse_extend_allowed(lane: float, lane_vel: float, start_lane: float, steer_dir: int,
                                 held: float, max_s: float, is_brake: bool = False,
                                 near_guard: bool = False, extend_s: float = 0.26,
                                 against_speed_min: float = 0.8) -> bool:
    """0.3.23 M73：制动/近锥保护下，反向滑行是否允许继续按住刹停。

    旧 M46 只要 `steer_motion_against` 就拒绝延长；但刹车场景车仍带 -8.5 道/s 反向惯性时，
    松手会直接滑向危险侧。仅 brake 或近锥保护且反向速度 > 阈值、未超 max_s+extend_s 时延长。
    """
    if not steer_motion_against(lane, lane_vel, start_lane, steer_dir):
        return False
    if not (is_brake or near_guard):
        return False
    against_speed = -float(lane_vel) * int(steer_dir)
    return against_speed > float(against_speed_min) and float(held) < float(max_s) + float(extend_s)


def anchor_recovery_required(lost_since: float | None, now: float, release_s: float,
                             long_streak: int, short_streak: int) -> int:
    """0.3.23 M75：上一帧失锚后重捕获所需连续自洽帧数（0=当前未失锚）。"""
    if lost_since is None:
        return 0
    return int(long_streak) if (float(now) - float(lost_since)) >= float(release_s) else int(short_streak)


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


def fit_lane_velocity(samples: list[tuple[float, float]], prev_vel: float = 0.0,
                      blend: float = 0.55) -> float:
    """M51：用最近若干帧 (mono, lane) 最小二乘拟合横向速度（道/秒，带符号），样本不足时平滑回退。"""
    pts = [(float(t), float(x)) for (t, x) in list(samples)[-8:]]
    if len(pts) >= 3:
        n = float(len(pts))
        sx = sum(t for t, _ in pts)
        sy = sum(x for _, x in pts)
        sxx = sum(t * t for t, _ in pts)
        sxy = sum(t * x for t, x in pts)
        den = n * sxx - sx * sx
        if den > 1e-9:
            slope = (n * sxy - sx * sy) / den
            slope = max(-12.0, min(12.0, slope))
            b = max(0.0, min(1.0, float(blend)))
            return b * slope + (1.0 - b) * float(prev_vel)
    if len(pts) >= 2:
        dt = pts[-1][0] - pts[-2][0]
        if 0.03 <= dt <= 0.35:
            raw = max(-12.0, min(12.0, (pts[-1][1] - pts[-2][1]) / dt))
            return 0.5 * raw + 0.5 * float(prev_vel)
    return float(prev_vel)


def _weighted_lane_slope(samples: list[tuple[float, float]], tau_s: float = 0.12) -> float:
    """M57：指数加权最小二乘斜率（越新的样本权重越大，避免 0.36s 窗口把转向拐点抹平）。"""
    if len(samples) < 2:
        return 0.0
    t_end = float(samples[-1][0])
    tau = max(0.03, float(tau_s))
    ws = [math.exp(-max(0.0, t_end - float(t)) / tau) for t, _ in samples]
    sw = sum(ws)
    if sw <= 1e-9:
        return 0.0
    mt = sum(w * float(t) for w, (t, _) in zip(ws, samples)) / sw
    mx = sum(w * float(x) for w, (_, x) in zip(ws, samples)) / sw
    num = sum(w * (float(t) - mt) * (float(x) - mx) for w, (t, x) in zip(ws, samples))
    den = sum(w * (float(t) - mt) ** 2 for w, (t, _) in zip(ws, samples))
    if den <= 1e-9:
        return 0.0
    return max(-12.0, min(12.0, num / den))


def fit_lane_velocity_adaptive(samples: list[tuple[float, float]], prev_vel: float = 0.0,
                               blend: float = 0.55) -> tuple[float, float, float]:
    """M57：短窗 EWLS + 最新段速度注入，返回 (v_used, v_fast, v_slow)。

    - v_slow：旧 8 帧最小二乘（抗噪但 0.36s 滞后）；
    - v_fast：最新两帧差分（单帧车锚噪声大，但能捕捉刚起步/反向）；
    - 当 v_fast 与 v_slow 反向或差值 ≥2 道/秒且 |v_fast|≥3 时，信任最新段（0.65/0.35），
      解决 7.42s 实际已向右 10 道/秒、旧 LS 仍报 -1.78 的滞后。
    """
    pts = [(float(t), float(x)) for (t, x) in list(samples)[-10:]]
    if not pts:
        return float(prev_vel), float(prev_vel), float(prev_vel)
    v_slow = fit_lane_velocity(pts[-8:], prev_vel, blend)
    if len(pts) < 2:
        return v_slow, v_slow, v_slow
    t1, x1 = pts[-2]
    t2, x2 = pts[-1]
    dt = t2 - t1
    if 0.015 <= dt <= 0.12:
        v_fast = max(-12.0, min(12.0, (x2 - x1) / dt))
    else:
        v_fast = v_slow
    v_ew = _weighted_lane_slope(pts[-6:], 0.12)
    v_used = 0.70 * v_ew + 0.30 * prev_vel
    if abs(v_fast) >= 3.0 and (v_fast * v_ew < 0.0 or abs(v_fast - v_ew) >= 2.0):
        v_used = 0.65 * v_fast + 0.35 * v_ew
    v_used = max(-12.0, min(12.0, v_used))
    return v_used, max(-12.0, min(12.0, v_fast)), max(-12.0, min(12.0, v_slow))


def steer_progress_ready(lane: float, start_lane: float, target_lane: float,
                         direction: int, tol: float,
                         min_progress: float = PLAN_MOVE_MIN_PROGRESS) -> bool:
    """M58：还没沿转向方向真实移动前，禁止用速度预测判“到位”。

    21:52 局 7.987 左打目标 0.41：8.099 只按了 0.11s，车 0.71→0.72（反向 +0.01），
    旧预测因速度方向翻转+惯性项直接判到位松手。现在要求真实位移 ≥ min_progress；
    若车本来已进入目标单向容差内，则直接放行（兼容过冲/近距离微调）。
    """
    d = 1 if int(direction) > 0 else (-1 if int(direction) < 0 else 0)
    if d == 0:
        return True
    lane = float(lane)
    target = float(target_lane)
    tol = max(0.0, float(tol))
    mp = max(0.0, float(min_progress))
    # 0.3.29 M99：容差提前放行只对「起始就在容差内」或默认 min_progress 的旧调用生效；
    # M96 贴脸近锥把 min_progress 提到 0.55 时，必须真实沿方向位移 ≥ min_progress 才允许到位松手
    # （09.751 只按 0.22s/位移 +0.22 就判到位，绕过 min_progress，导致人还在锥旁就松手）。
    start_in_tol = ((d > 0 and float(start_lane) >= target - tol)
                    or (d < 0 and float(start_lane) <= target + tol))
    if (d > 0 and lane >= target - tol) or (d < 0 and lane <= target + tol):
        if mp <= PLAN_MOVE_MIN_PROGRESS + 1e-9 or start_in_tol:
            return True
    return (lane - float(start_lane)) * d >= mp


def lateral_control_steer(lane: float, lane_vel: float, target_lane: float | None,
                          lo: float, hi: float, coast_tau: float = STEER_CONTROL_COAST_TAU_S,
                          deadband: float = STEER_CONTROL_DEADBAND,
                          overshoot_margin: float = STEER_BRAKE_OVERSHOOT) -> int:
    """M52：位置+速度闭环横向控制。返回 -1 左 / 0 松 / +1 右。

    - 预测松手停点 `lane + v*(τ+响应延迟)`；超过目标 `overshoot_margin` 且仍有外冲速度 → 反打刹车；
    - 否则朝目标方向压键；到目标 ±deadband 且速度小 → 松手；
    - 贴真实路墙时不向外发键（向内/刹车不受限）。
    """
    if target_lane is None:
        return 0
    x = float(lane)
    v = float(lane_vel)
    tgt = max(float(lo), min(float(hi), float(target_lane)))
    err = tgt - x
    if abs(err) <= float(deadband) and abs(v) <= 1.0:
        return 0
    stop = x + v * (max(0.0, float(coast_tau)) + STEER_RESPONSE_LATENCY_S)
    if err > 0.0:
        if stop > tgt + float(overshoot_margin) and v > 0.8:
            d = -1
        elif err > float(deadband):
            d = 1
        else:
            d = 0
    elif err < 0.0:
        if stop < tgt - float(overshoot_margin) and v < -0.8:
            d = 1
        elif err < -float(deadband):
            d = -1
        else:
            d = 0
    else:
        d = 0
    if d > 0 and x >= float(hi) - 0.02:
        return 0
    if d < 0 and x <= float(lo) + 0.02:
        return 0
    return d


def simulate_plan_trajectory(lane: float, lane_vel: float, target_lane: float,
                             horizon: float = PLAN_TIME_HORIZON_S, dt: float = PLAN_TIME_DT,
                             accel: float = PLAN_TIME_ACCEL,
                             max_speed: float = PLAN_TIME_MAX_SPEED,
                             coast_tau: float = PLAN_TIME_COAST_TAU) -> list[float]:
    """M53：按与实车相近的横向加速/刹车/惯性模型，模拟「去 target」的未来轨迹（含 0.08s 响应延迟）。"""
    x = float(lane)
    v = float(lane_vel)
    tgt = float(target_lane)
    xs = [x]
    steps = max(1, int(round(float(horizon) / float(dt))))
    latency = STEER_RESPONSE_LATENCY_S
    for i in range(steps):
        if i * dt < latency:
            a = 0.0
        else:
            err = tgt - x
            stop = x + v * (float(coast_tau) + latency)
            if abs(err) <= PLAN_TIME_DEADBAND and abs(v) <= 1.0:
                a = -v / max(0.05, float(coast_tau))
            elif err > 0.0:
                if v < -0.8:
                    a = accel
                elif stop > tgt + PLAN_TIME_BRAKE_MARGIN and v > 0.8:
                    a = -accel
                elif v < max_speed:
                    a = accel
                else:
                    a = 0.0
            elif err < 0.0:
                if v > 0.8:
                    a = -accel
                elif stop < tgt - PLAN_TIME_BRAKE_MARGIN and v < -0.8:
                    a = accel
                elif v > -max_speed:
                    a = -accel
                else:
                    a = 0.0
            else:
                a = -v / max(0.05, float(coast_tau))
        v = max(-max_speed, min(max_speed, v + a * dt))
        x += v * dt
        xs.append(x)
    return xs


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
# 0.3.19 M54：双参数锥尺寸模型 h = K*(y - Y0)（12-22 21:09 局 76 样本拟合 K=0.3288,Y0=0.3605，残差 std≈0.0011）
_CONE_MODEL_K = 0.3288
_CONE_MODEL_Y0 = 0.3605
_CONE_MODEL_K_RANGE = (0.26, 0.42)
_CONE_MODEL_Y0_RANGE = (0.28, 0.45)
_CONE_SIZE_MIN_H = 0.025
_CONE_Y_SIZE_TOL = 0.16
_CONE_SIZE_RATE_MIN = 0.04
_CONE_TTC_MIN_S = 0.05
_CONE_TTC_MAX_S = 3.0
_CONE_TTC_MIN_H = 0.04
_CONE_TTC_MIN_SAMPLES = 4
_CONE_TTC_TRACK_N = 5
_CONE_TTC_REL_TOL = 0.30
_CONE_TTC_JUMP_MAX_S = 0.15
# 0.3.24 M76–M80：横格优先的简化避让架构（用户定稿：避让第一优先，安全时才吃道具）。
# 注意：横格尺失效/低置信时必须回退 y/ttc 兜底（M68/M74 的横格只在有效时可信）。
M76_COLLISION_HALF = 0.95          # 车+锥横向碰撞半宽（连续车道，不能用四舍五入整数）
M76_TRIGGER_RUNG = 5.0            # 当前车道锥 ≤5 横格 → 立即避让
M76_SAFE_RUNG = 7.0               # 候选/道具车道 ≤7 横格有锥不算安全
M76_FALLBACK_Y = 0.68             # 横格无效兜底：锥 y≥此值视为近锥
M76_FALLBACK_TTC = 0.45           # 横格无效兜底：TTC≤此值视为近锥
M76_FALLBACK_DIST = 4.0           # 横格无效但兜底命中时，等效横格距离（同时触发 5/7 阈值）
M76_RUNG_CONF_MIN = 0.45
M76_TARGET_LOCK_S = 0.35
M76_FLIP_ADVANTAGE_RUNG = 2.5
M76_ABORT_RUNG = 3.5
M76_RUNG_CAP = 12.0
M76_CLEAR_INF = 99.0
# 0.3.25 M81–M85：横格优先架构修正
M81_RUNG_FAR_SUSPECT = 14.0       # 横格峰值显示超 12 的 clamp 上限（仅诊断标记用，仍 clamp 到 RUNG_CAP）
M82_FALLBACK_MIN_Y = 0.50         # 地平线噪声门槛：eff_y < 0.50 一律按未知远处理，不走 y/TTC 兜底
M82_FALLBACK_NEAR_Y = 0.60        # eff_y≥0.60 才允许仅凭 TTC 判近锥
M82_FALLBACK_MIN_H_FAR = 0.035    # eff_y<0.68 时锥像素高度至少 3.5% 屏高
M82_FALLBACK_MIN_H_MID = 0.06     # 0.50≤eff_y<0.60 时至少 6% 屏高（挡地平线小噪点）
# 0.3.26 M86–M88：横格非单调/TTC 冲突交叉校验、目标道未来占用预测、降噪门槛细分
M86_RUNG_CONFLICT_TTC_S = 0.55
M86_RUNG_CONFLICT_MIN_Y = 0.55
M86_RUNG_CONFLICT_MIN_H = 0.04
M86_RUNG_JUMP_ABS = 1.5
M86_RUNG_JUMP_RATIO = 0.45
M87_PRED_HORIZON_S = 0.25
M87_SWEEP_MIN_VEL = 0.8
M87_OLD_ABORT_RUNG = M76_TRIGGER_RUNG
M88_FALLBACK_MIN_H_NEAR = 0.04    # 0.56≤eff_y<0.60 的真实锥样本 h≈0.052；0.50~0.56 仍按 0.06 挡噪
# 0.3.27 M89：小尺寸同车道近锥被横格尺标成 far(12) 的冲突补齐。
# 注意下限 0.32s：M81 历史远锥样本（y=.534/h=.03/ttc=.30/far=12）正处于这一带，必须仍按 12 格，不能回归。
M89_RUNG_CONFLICT_MIN_TTC_S = 0.32
M89_RUNG_CONFLICT_TTC_S = 0.65
M89_RUNG_CONFLICT_MIN_Y = 0.47
M89_RUNG_CONFLICT_MIN_H = 0.025
# 0.3.27 M90–M92：朝锥侧刹车禁止 / 密集带目标提交 / 近锥反打延长 / 疑似撞击诊断收紧
M90_BRAKE_CONE_TTC_S = 0.70
M90_DENSE_COMMIT_S = 0.35
M90_DENSE_EMERGENCY_TTC_S = 0.30
M91_REVERSE_EXTEND_PROGRESS = 0.30
M91_REVERSE_EXTEND_S = 0.26
M92_IMPACT_CONFIRM_WINDOW_S = 0.35
# 0.3.28 M93–M97：加速段预测松手 / 动态可达边界与最小清锥目标 / 压边优先 / 近锥紧急清锥 / 压边冻结诊断
M93_ACCEL_SPEED_KMH = 350
M93_ACCEL_RISE_KMH = 40.0
M93_ACCEL_RISE_WINDOW_S = 1.0
M93_ACCEL_COAST_TAU_S = 0.12
M93_ACCEL_ARRIVE_TOL = 0.14
M93_ACCEL_MAX_HOLD_S = 0.22
M94_EDGE_STALL_HOLD_S = 0.18
M94_EDGE_STALL_MOVE = 0.05
M94_EDGE_STALL_COUNT = 2
M94_EDGE_MARGIN = 0.15
M94_CONE_CLEAR = 0.75
M95_EDGE_PRED_MARGIN = 0.10
M96_NEAR_CONE_Y = 0.65
M96_NEAR_CONE_HALF = 0.75
M96_NEAR_CONE_CLEAR = 0.75
M96_NEAR_CONE_MIN_MOVE = 0.55
M96_LONG_BLIND_NEAR_Y = 0.68
M96_LONG_BLIND_HOLD_S = 0.28
M97_EDGE_FREEZE_MARGIN = 0.45


M98_M96_ACCEL_ONLY = True
M100_RUNG_BRAKE_WIDE_HALF = 1.25
M100_RUNG_BRAKE_WIDE_TTC_S = 0.85
M100_FLIP_LOCK_S = 0.35
M100_SWEPT_Y = 0.55
M100_SWEPT_HALF = 0.70
# 0.3.30 M101–M104：刹车重定向 / 轨迹深度禁刹 / 方向迟滞+速度感知 / M96 加速段提前触发
M102_TRAJ_OVERLAP_HALF = 0.45
M102_TRAJ_TTC_S = 0.45
M102_TRAJ_MIN_TTC_S = 0.12
M102_TRAJ_MAX_LANE_SEP = 1.0
M103_COMMIT_LOCK_S = 0.55
M103_SPEED_LOCK_S = 0.50
M103_SPEED_MIN = 1.0
M103_TARGET_TOL = 0.25
M103_SWEPT_Y = 0.58
M103_BOOST_KMH = 398
M103_BOOST_EXTEND_S = 0.20
M104_EARLY_Y = 0.52
M104_PRED_TTC_S = 0.45
M104_PRED_OVERLAP = 0.45
M104_TOWARD_SEP = 0.65

def m93_acceleration_phase(speed_kmh: int | None, recent_speeds: list[float] | None = None,
                           threshold_kmh: float = M93_ACCEL_SPEED_KMH,
                           rise_kmh: float = M93_ACCEL_RISE_KMH) -> bool:
    """M93：加速段判定——当前速度≥350 或近期 1s 内速度抬升≥40 KM/H。"""
    try:
        cur = float(speed_kmh) if speed_kmh is not None else None
    except Exception:
        cur = None
    if cur is not None and cur >= float(threshold_kmh):
        return True
    if cur is not None and recent_speeds:
        vals = [float(v) for v in recent_speeds if v is not None and float(v) > 0.0]
        if vals and (cur - min(vals)) >= float(rise_kmh) and cur >= 280.0:
            return True
    return False


def m93_control_coast_tau(accel_phase: bool, high_speed: bool,
                          accel_tau: float = M93_ACCEL_COAST_TAU_S,
                          normal_tau: float = 0.34, high_tau: float = 0.04) -> float:
    """M93：控制/松手预测用的滑行 tau；加速段优先用 0.12s，其余保持 M44/M52 原值。"""
    if bool(accel_phase):
        return float(accel_tau)
    return float(high_tau) if bool(high_speed) else float(normal_tau)


def m93_accel_hold_cap(hold_s: float, max_s: float, accel_phase: bool,
                       cap_s: float = M93_ACCEL_MAX_HOLD_S) -> tuple[float, float]:
    """M93：加速段单次按住上限收紧到 0.22s（普通段原样返回）。"""
    h = float(hold_s)
    m = float(max_s)
    if not bool(accel_phase):
        return h, m
    m = min(m, float(cap_s))
    h = min(h, m)
    return max(0.06, h), max(h, m)


def m94_dynamic_safe_bounds(steer_lo: float, steer_hi: float,
                            dyn_edge_lo: float | None, dyn_edge_hi: float | None,
                            margin: float = M94_EDGE_MARGIN) -> tuple[float, float]:
    """M94：未观测到压边时沿用原边界；观测到压边后向内收 margin 作为可达边界。"""
    lo = float(steer_lo)
    hi = float(steer_hi)
    if dyn_edge_lo is not None and float(dyn_edge_lo) > lo + 0.01:
        lo = max(lo, float(dyn_edge_lo) + float(margin))
    if dyn_edge_hi is not None and float(dyn_edge_hi) < hi - 0.01:
        hi = min(hi, float(dyn_edge_hi) - float(margin))
    if lo > hi:
        mid = 0.5 * (float(steer_lo) + float(steer_hi))
        lo = min(mid, hi)
    return lo, hi


def m94_update_edge_bound(side: int, lane: float, edge_lo: float, edge_hi: float,
                          prev_lo: float | None, prev_hi: float | None) -> tuple[float, float]:
    """M94：把实测压边车道写为动态边界（右侧只收紧 hi，左侧只收紧 lo）。"""
    if int(side) > 0:
        return float(edge_lo), min(float(edge_hi), float(lane))
    if int(side) < 0:
        return max(float(edge_lo), float(lane)), float(edge_hi)
    return float(edge_lo), float(edge_hi)


def m94_compact_dodge_target(lane: float, target: float, hazards: list[Hazard] | None,
                             safe_lo: float, safe_hi: float,
                             clear: float = M94_CONE_CLEAR) -> float:
    """M94：把“选过头的远车道目标”收紧为刚好清出最近侧锥的最小目标，并钳到动态可达边界。

    例：车 0.91、锥最右 +0.60，原目标 2.0 → 清锥线 1.35（取 1.40 左右），不再冲到右边缘。
    """
    x = float(lane)
    tgt = max(float(safe_lo), min(float(safe_hi), float(target)))
    hazards = list(hazards or [])
    if abs(tgt - x) <= 0.05 or not hazards:
        return tgt
    if tgt > x:
        need = x
        for h in hazards:
            hl = float(h.lane)
            req = hl + float(clear)
            if x < req <= tgt:
                need = max(need, req)
        if need > x + 0.08:
            tgt = min(tgt, need)
    else:
        need = x
        for h in hazards:
            hl = float(h.lane)
            req = hl - float(clear)
            if tgt <= req < x:
                need = min(need, req)
        if need < x - 0.08:
            tgt = max(tgt, need)
    return max(float(safe_lo), min(float(safe_hi), tgt))


def m96_near_cone_escape_target(lane: float, hazards: list[Hazard] | None,
                                safe_lo: float, safe_hi: float,
                                clear: float = M96_NEAR_CONE_CLEAR,
                                half: float = M96_NEAR_CONE_HALF,
                                near_y: float = M96_NEAR_CONE_Y,
                                car_y: float = CAR_Y) -> tuple[int, float, float] | None:
    """M96/M99：重捕获/近锥贴脸时给出“最小清锥位移目标”（dir, target, 最近锥y）；无近锥返回 None。

    0.3.29 M99 方向与最小位移修正：
      - 只选车当前所在的一侧（lane ≥ 锥车道 → 只往右；lane < 锥车道 → 只往左），绝不朝锥中线反穿；
      - 只有几乎压在锥中线（|lane-cone.lane|<0.15）才按左右边界余量选侧；
      - 目标必须离该锥 ≥ clear 且相对当前同向移动 ≥0.18；被动态边界压得清不开就返回 None
        （不再用 x + clear 兜底硬凑目标）。
    """
    x = float(lane)
    hz = [h for h in list(hazards or [])
          if abs(float(h.lane) - x) <= float(half)
          and float(near_y) <= hazard_effective_y(h) <= float(car_y) + 0.10]
    if not hz:
        return None
    nearest = max(hz, key=lambda h: hazard_effective_y(h))
    cl = float(nearest.lane)
    if x >= cl + 0.15:
        d = 1
    elif x <= cl - 0.15:
        d = -1
    else:
        d = 1 if (float(safe_hi) - x) >= (x - float(safe_lo)) else -1
    tgt = max(float(safe_lo), min(float(safe_hi), cl + d * float(clear)))
    if abs(tgt - cl) < float(clear) - 1e-6:
        return None   # 动态边界/外墙压住，这一侧清不开锥
    if (tgt - x) * d < 0.18:
        return None   # 同向真实位移不够
    cur_sep = min(abs(x - float(h.lane)) for h in hz)
    best_sep = min(abs(tgt - float(h.lane)) for h in hz)
    if best_sep <= cur_sep + 0.08:
        return None
    return int(d), round(float(tgt), 2), float(hazard_effective_y(nearest))


def m97_impact_kind(reason: str, lane: float, safe_lo: float, safe_hi: float,
                    margin: float = M97_EDGE_FREEZE_MARGIN) -> str:
    """M97：把疑似撞击确认细分：靠边冻结=压边擦碰（非致命），其余=撞锥候选。"""
    if not reason:
        return ''
    if '冻结' in str(reason) and (float(lane) >= float(safe_hi) - float(margin)
                                  or float(lane) <= float(safe_lo) + float(margin)):
        return 'anchor_freeze_edge'
    return 'impact_cone'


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
    rung_dist: float = 0.0   # 0.3.22 M66：本帧离车横格距离（正=在前方；0=无效）
    rung_ttc: float = 0.0    # 0.3.22 M67：横格距离序列拟合出的 TTC（秒；0=未估计）
    rung_valid: bool = False  # 0.3.25 M81：横格距离已由有效横格尺评估（即使为 0/已越过，也不再回落 y/TTC）
    rung_far: bool = False    # 0.3.25 M81：横格尺有效但距离 > RUNG_CAP，已 clamp 到 RUNG_CAP，不喂回归
    rung_unreliable: bool = False  # 0.3.26 M86：y 增大但横格反向变大/剧烈跳变，本帧横格不可信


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


def rung_ordinal(peaks: list[float], y: float) -> float:
    """M66：把屏幕 y 映射到「横格序数」——peaks 为从远到近升序的横格 y（归一化）。

    直接数可见横格：最远峰=0，下一格=1……；峰间/两端用相邻格距线性插值/外推。
    这样不要求跑道在 u=1/(y-yh) 空间严格等距（真机弯道/坡道格距比理想透视更大），
    仍能给出连续的「离车几格」刻度。
    """
    ys = [float(v) for v in peaks if 0.0 < float(v) < 1.0]
    ys.sort()
    if not ys:
        return 0.0
    y = float(y)
    if len(ys) == 1:
        return (y - ys[0]) / max(0.02, ys[0] * 0.25)
    if y <= ys[0]:
        gap = max(1e-4, ys[1] - ys[0])
        return (y - ys[0]) / gap
    if y >= ys[-1]:
        gap = max(1e-4, ys[-1] - ys[-2])
        return float(len(ys) - 1) + (y - ys[-1]) / gap
    for i in range(len(ys) - 1):
        if ys[i] <= y <= ys[i + 1]:
            span = max(1e-6, ys[i + 1] - ys[i])
            return float(i) + (y - ys[i]) / span
    return float(len(ys) - 1)


def rung_distance(peaks: list[float], y_obj: float, y_car: float) -> float:
    """M66：物体到车的横格距离（正=在前方；车已压过则返回 0）。"""
    if not peaks or len(peaks) < 2:
        return 0.0
    try:
        d = rung_ordinal(peaks, float(y_car)) - rung_ordinal(peaks, float(y_obj))
    except Exception:
        return 0.0
    return max(0.0, float(d))


def fuse_rung_ttc(ttc_old: float, ttc_rung: float, rung_dist: float = 0.0,
                  rung_ok: bool = True, conf: float = 1.0, min_conf: float = 0.45) -> float:
    """M67：把横格 TTC 与旧尺寸/纵速 TTC 融合。

    - 横格低置信/无有效拟合 → 完全回退旧模型；
    - 两者接近（差 ≤40%）→ 0.65 横格 + 0.35 旧值；
    - 差 >40%：只允许横格在「更早且离车 ≤4.5 格」时把 TTC 提前（保命），
      其余情况沿用旧值并交由 ring 记录偏差，避免横格噪声把 TTC 往后拖或硬切抖动。
    """
    try:
        old = float(ttc_old or 0.0)
        rung = float(ttc_rung or 0.0)
        if (not rung_ok) or float(conf or 0.0) < float(min_conf) or rung <= 0.0:
            return max(0.0, old)
        if old <= 0.0:
            return rung
        if abs(rung - old) <= 0.40 * max(old, 0.10):
            return 0.65 * rung + 0.35 * old
        if rung < old and float(rung_dist or 0.0) <= 4.5:
            return rung
        return old
    except Exception:
        return max(0.0, float(ttc_old or 0.0))


def rung_approach_unreliable(prev_rung: float, rung_dist: float,
                             prev_y: float, y: float) -> bool:
    """M86：锥在靠近（y 增大）但横格反而变大/单帧剧烈跳变 → 本帧横格尺不可信。"""
    try:
        pr, rd, py, yy = float(prev_rung), float(rung_dist), float(prev_y), float(y)
    except Exception:
        return False
    if pr <= 0.0 or rd <= 0.0 or yy <= py + 0.004:
        return False
    if rd - pr >= M86_RUNG_JUMP_ABS:
        return True
    if pr >= 4.0 and (pr - rd) >= M86_RUNG_JUMP_RATIO * pr:
        return True
    return False


def rung_ttc_conflict(h: Hazard, y_rate: float = 0.35, car_y: float = CAR_Y,
                      car_lane: float | None = None) -> bool:
    """M86/M89：横格显示“远”(>7格/far) 但尺寸/TTC 已逼近 → 横格不可信，按近锥处理。

    M89 增补：同车道（|lane-car_lane|≤M76_COLLISION_HALF）的小尺寸近锥（y≥0.47、h≥0.025），
    横格仍报 12/far 且 TTC 落在 (0.32, 0.65] 秒时，也判冲突走 4 格回退；下限刻意避开
    M81 历史远锥 ttc≈0.30 样本，防止“远锥洗白”修复回归。
    """
    far = bool(getattr(h, 'rung_far', False))
    d = float(getattr(h, 'rung_dist', 0.0) or 0.0)
    if not far and d <= M76_SAFE_RUNG:
        return False
    eff = hazard_effective_y(h)
    hh = float(getattr(h, 'h', 0.0) or 0.0)
    ttc = hazard_ttc(h, y_rate, car_y)
    # M86 原有判据保持不变
    if eff >= M86_RUNG_CONFLICT_MIN_Y and hh >= M86_RUNG_CONFLICT_MIN_H:
        if 0.0 < ttc <= M86_RUNG_CONFLICT_TTC_S:
            return True
        if bool(getattr(h, 'rung_unreliable', False) and eff >= 0.62):
            return True
    # M89：同车道小尺寸近锥盲区（例如 13.5s 实局 x=1.04,y=.493,h=.031,ttc=.59,rung=12）
    if (car_lane is not None
            and eff >= M89_RUNG_CONFLICT_MIN_Y and hh >= M89_RUNG_CONFLICT_MIN_H
            and M89_RUNG_CONFLICT_MIN_TTC_S < ttc <= M89_RUNG_CONFLICT_TTC_S
            and abs(float(h.lane) - float(car_lane)) <= M76_COLLISION_HALF):
        return True
    return False


def brake_side_cone_threat(lane: float, brake_dir: int, hazards: list[Hazard] | None,
                           y_rate: float = 0.35, car_y: float = CAR_Y,
                           lane_half: float = M76_COLLISION_HALF,
                           ttc_max: float = M90_BRAKE_CONE_TTC_S,
                           wide: bool = False) -> bool:
    """M90：刹车方向（左=-1/右=+1）是否有 TTC≤0.70s 且横向落在撞击带内的逼近锥。

    同车道锥无论左右刹车都算（“含当前同车道锥”）；已越过车头的锥不算。
    0.3.29 M100：`wide=True`（rung dodge 目标专用）把横向门槛扩到相邻锥道（≥1.25 道）、
    TTC 门槛放宽到 0.85s，且不再跳过位于刹车侧方向的相邻车道锥——横向过冲刹车不得朝锥侧反打。
    """
    d = int(brake_dir or 0)
    if d == 0:
        return False
    x = float(lane)
    if bool(wide):
        half = max(float(lane_half), float(M100_RUNG_BRAKE_WIDE_HALF))
        ttc_max = max(float(ttc_max), float(M100_RUNG_BRAKE_WIDE_TTC_S))
    else:
        half = float(lane_half)
    for h in list(hazards or []):
        hl = float(getattr(h, 'lane', 0.0))
        if abs(hl - x) > half:
            continue
        if (not bool(wide)):
            if d < 0 and hl > x + 0.05:
                continue
            if d > 0 and hl < x - 0.05:
                continue
        if hazard_effective_y(h) > float(car_y) + 0.08:
            continue
        ttc = hazard_ttc(h, y_rate, car_y)
        if 0.0 < ttc <= float(ttc_max):
            return True
    return False


def brake_trajectory_cone_threat(lane: float, lane_vel: float, brake_dir: int,
                                 hazards: list[Hazard] | None, y_rate: float = 0.35,
                                 car_y: float = CAR_Y,
                                 ttc_max: float = M102_TRAJ_TTC_S,
                                 overlap: float = M102_TRAJ_OVERLAP_HALF,
                                 max_lane_sep: float = M102_TRAJ_MAX_LANE_SEP) -> bool:
    """0.3.30 M102：按刹车方向持续操作后，TTC 内预测轨迹是否真会压到锥。

    - 仅用于 rung dodge 且车锚有效时；失锚/非 rung 调用方仍用原 M90 窄口径；
    - 已快擦过车头（TTC<0.12s）或横向 >1.0 道的锥不参与禁刹；
    - 刹车方向与当前横速相反时按 decay 衰减位移（刹车不会立刻让车反向）；
      同向时按全速外推。只有预测落点与锥横向重叠 ≤0.45 道才禁止。
    """
    d = int(brake_dir or 0)
    if d == 0:
        return False
    x = float(lane)
    v = float(lane_vel or 0.0)
    for h in list(hazards or []):
        if hazard_effective_y(h) > float(car_y) + 0.08:
            continue
        hl = float(getattr(h, 'lane', 0.0))
        if abs(hl - x) > float(max_lane_sep):
            continue
        ttc = hazard_ttc(h, y_rate, car_y)
        if ttc < float(M102_TRAJ_MIN_TTC_S) or ttc > float(ttc_max):
            continue
        factor = 0.35 if (v * d < -0.05) else 1.0
        pred = x + v * ttc * factor + d * 0.30 * ttc
        if abs(hl - pred) <= float(overlap):
            return True
    return False


def m101_redirect_side(lane: float, target: float, safe_lo: float, safe_hi: float,
                       fallback_dir: int = 0) -> int:
    """0.3.30 M101：禁刹时不能原地不动——选净空方向立即给有效转向（贴墙护栏优先）。

    优先朝原目标侧；该侧已贴动态边界/无空间时换另一侧；两侧都无空间时取空间更大侧。
    """
    x = float(lane)
    tgt = float(target)
    lo, hi = float(safe_lo), float(safe_hi)

    def usable(d: int) -> bool:
        if d > 0:
            return (hi - x) > 0.04
        if d < 0:
            return (x - lo) > 0.04
        return False

    go = 1 if tgt > x + 0.03 else (-1 if tgt < x - 0.03 else int(fallback_dir or 0))
    if go and usable(go):
        return int(go)
    other = -go if go else (1 if (hi - x) >= (x - lo) else -1)
    if usable(other):
        return int(other)
    return 1 if (hi - x) >= (x - lo) else -1


def m103_commit_target_clear(target: float, hazards: list[Hazard] | None,
                             y_min: float = 0.45, half: float = 0.55) -> bool:
    """0.3.30 M103：提交目标附近是否仍无已逼近的锥（旧方向仍清锥才继续锁）。"""
    tgt = float(target)
    for h in list(hazards or []):
        if hazard_effective_y(h) < float(y_min):
            continue
        if hazard_effective_y(h) > CAR_Y + 0.10:
            continue
        if abs(float(h.lane) - tgt) <= float(half):
            return False
    return True


def m104_early_trigger_hazards(lane: float, lane_vel: float,
                               hazards: list[Hazard] | None,
                               y_rate: float = 0.35, car_y: float = CAR_Y,
                               near_y: float = M104_EARLY_Y,
                               half: float = M96_NEAR_CONE_HALF,
                               ttc_max: float = M104_PRED_TTC_S,
                               overlap: float = M104_PRED_OVERLAP,
                               toward_sep: float = M104_TOWARD_SEP) -> list[Hazard]:
    """0.3.30 M104：加速段 M96 提前触发过滤——y≥0.52 且预测 TTC 内会重叠，或横速正朝锥侧且间距<0.65 道。"""
    x = float(lane)
    v = float(lane_vel or 0.0)
    out: list[Hazard] = []
    for h in list(hazards or []):
        y = hazard_effective_y(h)
        if y < float(near_y) or y > float(car_y) + 0.10:
            continue
        hl = float(h.lane)
        if abs(hl - x) > float(half):
            continue
        ttc = hazard_ttc(h, y_rate, car_y)
        if ttc > float(ttc_max):
            continue
        pred = x + v * ttc
        hit = abs(pred - hl) <= float(overlap)
        toward = bool(v != 0.0 and (hl - x) * v > 0.0 and abs(hl - x) < float(toward_sep))
        if hit or toward:
            out.append(h)
    return out

def m91_reverse_extend_allowed(lane: float, lane_vel: float, start_lane: float,
                               steer_dir: int, held: float, max_s: float,
                               is_near_guard: bool = False, is_brake: bool = False,
                               progress_needed: float = M91_REVERSE_EXTEND_PROGRESS,
                               extend_s: float = M91_REVERSE_EXTEND_S) -> bool:
    """M91：近锥保护/制动保护下，反打方向真实位移未达 0.30 道时，即使反向残留速度已 <0.8
    也继续延长（上限 max_s+extend_s）；普通转向不适用（仍走 M46）。"""
    if not (bool(is_near_guard) or bool(is_brake)):
        return False
    sd = int(steer_dir or 0)
    if sd == 0:
        return False
    if not steer_motion_against(float(lane), float(lane_vel), float(start_lane), sd):
        return False
    moved = (float(lane) - float(start_lane)) * sd
    if moved >= float(progress_needed):
        return False
    return float(held) < float(max_s) + float(extend_s)


def m92_impact_confirm_reason(pending: dict | None, anchor_ok: bool, car_x: float,
                              speed_kmh: int | None, now: float) -> str:
    """M92：核对疑似撞击候选窗口内的后续证据；返回确认原因，空串表示未确认/已过期。"""
    if not pending:
        return ''
    if float(now) > float(pending.get('until', 0.0)):
        return ''
    if not bool(anchor_ok):
        return '车锚丢失'
    cx = float(car_x)
    if abs(cx - float(pending.get('car_x', cx))) <= 0.0025:
        return '车锚x冻结'
    spd = speed_kmh
    pspd = pending.get('speed')
    if spd is not None and pspd is not None and float(pspd) - float(spd) >= 40.0:
        return '速度骤降%.0f→%.0fkm/h' % (float(pspd), float(spd))
    return ''


def hazard_lane_rung_distance(h: Hazard, y_rate: float = 0.35, car_y: float = CAR_Y,
                              rung_ok: bool = True, rung_conf: float = 1.0,
                              car_lane: float | None = None) -> float | None:
    """M76/M81/M82/M86/M89：单个锥在「当前车道」上的有效横格距离。

    - 横格尺有效（ok、conf≥0.45）：优先用 h.rung_dist / h.rung_far；若 M81 的 rung_valid=True
      表示本锥已由横格尺评估（dist=0 即已越过/在车后），直接返回 None，绝不回落 y/TTC 兜底；
    - M86 交叉校验：横格 >7 格/far 但锥已到中近景（y≥0.55、h≥0.04）且 TTC≤0.55s（或横格非单调）
      → 不允许“越近越远”洗白，按近锥 M76_FALLBACK_DIST=4 格处理；
    - M89 同车道小尺寸近锥（y≥0.47、h≥0.025、TTC 0.32~0.65s）也按冲突回退；
    - 横格尺无效/旧测试手造 Hazard 未评估：才走 y/TTC 兜底；M82/M88 细标定尺寸门槛。
    """
    if rung_ok and float(rung_conf or 0.0) >= M76_RUNG_CONF_MIN:
        base: float | None = None
        if bool(getattr(h, 'rung_far', False)):
            base = M76_RUNG_CAP
        else:
            d = float(getattr(h, 'rung_dist', 0.0) or 0.0)
            if 0.0 < d <= M76_RUNG_CAP:
                base = min(M76_RUNG_CAP, d)
            elif bool(getattr(h, 'rung_valid', False)):
                return None   # 横格尺已评估但为 0 → 已越过/在车后，不回落兜底误判
        if base is not None:
            if base > M76_SAFE_RUNG and rung_ttc_conflict(h, y_rate, car_y, car_lane=car_lane):
                return min(base, M76_FALLBACK_DIST)
            return base
    eff = hazard_effective_y(h)
    if eff > float(car_y) + 0.08:
        return None
    hh = float(getattr(h, 'h', 0.0) or 0.0)
    if hh > 0.0:
        # M82：地平线小噪点/远锥不因低 TTC 被“反转”成近锥（15:52 局 13 格远锥误杀安全道）
        if eff < M82_FALLBACK_MIN_Y:
            return None
        # M88：0.50~0.56 仍要求 6% 挡噪；0.56~0.60 真实锥样本 h≈0.052，门槛降为 4%
        if eff < 0.56 and hh < M82_FALLBACK_MIN_H_MID:
            return None
        if eff < M82_FALLBACK_NEAR_Y and hh < M88_FALLBACK_MIN_H_NEAR:
            return None
        if eff < M76_FALLBACK_Y and hh < M82_FALLBACK_MIN_H_FAR:
            return None
    if eff >= M76_FALLBACK_Y or hazard_ttc(h, y_rate, car_y) <= M76_FALLBACK_TTC:
        return M76_FALLBACK_DIST
    return None


# ---- M85 短失锚保命（纯函数，供 mach25.py 与单测共用）----
MACH25_BLIND_DODGE_MIN_MS = 120.0
MACH25_BLIND_DODGE_MAX_MS = 350.0
MACH25_BLIND_DODGE_MIN_CONF = 0.45
MACH25_BLIND_DODGE_MAX_RUNG = 12.0


def short_blind_dodge_window_ok(lost_ms: float, recover_streak: int = 0,
                                min_ms: float = MACH25_BLIND_DODGE_MIN_MS,
                                max_ms: float = MACH25_BLIND_DODGE_MAX_MS) -> bool:
    """M85：仅失锚 120~350ms 且不在 M75 重捕获待确认期才允许短失锚避让。"""
    if int(recover_streak or 0) > 0:
        return False
    return float(min_ms) <= float(lost_ms) <= float(max_ms)


def filter_real_rung_hazards(hazards: list[Hazard] | None,
                             max_rung: float = MACH25_BLIND_DODGE_MAX_RUNG) -> list[Hazard]:
    """M85：只保留真正由横格尺量过的锥；剔除 y/TTC 兜底假近锥。"""
    real: list[Hazard] = []
    for h in list(hazards or []):
        valid = bool(getattr(h, 'rung_valid', False))
        d = float(getattr(h, 'rung_dist', 0.0) or 0.0)
        far = bool(getattr(h, 'rung_far', False))
        if valid or (0.0 < d <= float(max_rung) and not far):
            real.append(h)
    return real


def short_blind_dodge_action(brain: 'Mach25Brain', state: 'Mach25State',
                             hazards: list[Hazard] | None, rung_ok: bool, rung_conf: float,
                             now: float, y_rate: float = 0.35,
                             max_rung: float = MACH25_BLIND_DODGE_MAX_RUNG):
    """M85：短失锚时按最后有效车道 + 真实横格余量做一次保命避让；无真实横格锥返回 None。"""
    if not rung_ok or float(rung_conf or 0.0) < MACH25_BLIND_DODGE_MIN_CONF:
        return None
    real_hz = filter_real_rung_hazards(hazards, max_rung=max_rung)
    if not real_hz:
        return None
    st = replace(state, hazards=real_hz, rung_ok=True, rung_conf=1.0)
    act = brain.rung_priority_action(st, now=now, y_rate=y_rate, rung_ok=True, rung_conf=1.0)
    if act is not None and str(act.reason).startswith('rung_dodge') and int(act.steer) != 0:
        return act
    return None


def lane_rung_clearance(lane: float, hazards: list[Hazard], y_rate: float = 0.35,
                        car_y: float = CAR_Y, rung_ok: bool = True, rung_conf: float = 1.0,
                        lane_half: float = M76_COLLISION_HALF) -> float:
    """M76：某条车道（连续车道坐标）前方最近的横格距离；无已知锥返回 CLEAR_INF。"""
    best = M76_CLEAR_INF
    lf = float(lane)
    for h in hazards:
        if abs(float(h.lane) - lf) >= float(lane_half):
            continue
        d = hazard_lane_rung_distance(h, y_rate, car_y, rung_ok, rung_conf, car_lane=lf)
        if d is not None and d < best:
            best = d
    return best


def predicted_sweep_blocked(lane: float, lane_vel: float, target: float | None,
                            hazards: list[Hazard], y_rate: float = 0.35,
                            car_y: float = CAR_Y, rung_ok: bool = True, rung_conf: float = 1.0,
                            horizon_s: float = M87_PRED_HORIZON_S,
                            lane_half: float = M76_COLLISION_HALF) -> bool:
    """M87：按当前横向速度做 0.25s 惯性预测，若滑行轨迹会更深进入某逼近锥碰撞带 → 禁止。

    只处理“当前已有明显横向速度”且预测位置比现在更靠近锥的情况；若车已在锥带内且正在远离，
    不阻拦（避免把合法逃生/制动误判成继续深入）。target 参数保留给调用方语义与单测可读性。
    """
    v = float(lane_vel or 0.0)
    if abs(v) < M87_SWEEP_MIN_VEL or not hazards:
        return False
    delta = max(-1.5, min(1.5, v * float(horizon_s)))
    p1 = float(lane) + delta
    for h in hazards:
        d = hazard_lane_rung_distance(h, y_rate, car_y, rung_ok, rung_conf, car_lane=float(lane))
        if d is None or d > M76_SAFE_RUNG:
            continue
        hl = float(h.lane)
        lo, hi = min(float(lane), p1), max(float(lane), p1)
        if hi < hl - lane_half or lo > hl + lane_half:
            continue
        cur_d = abs(float(lane) - hl)
        pred_d = abs(p1 - hl)
        if cur_d < lane_half:
            # 已在碰撞带内：只有预测更靠近（继续深入）才判阻挡，正在远离则放行
            if pred_d < cur_d - 0.05:
                return True
        else:
            return True
    return False


def rung_lane_threatened(lane: float, hazards: list[Hazard], y_rate: float = 0.35,
                         car_y: float = CAR_Y, rung_ok: bool = True, rung_conf: float = 1.0,
                         trigger: float = M76_TRIGGER_RUNG,
                         lane_half: float = M76_COLLISION_HALF) -> bool:
    """M76：当前连续车道是否被锥威胁（连续 car_lane，不用四舍五入，避免 -1.21 漏掉 -2.01 的锥）。"""
    return lane_rung_clearance(lane, hazards, y_rate, car_y, rung_ok, rung_conf,
                               lane_half) <= float(trigger)


def _m76_candidate_score(cand: int, lane: float, lane_vel: float = 0.0) -> tuple[float, float, int]:
    """M76/M84：相邻安全车道排序——按 0.12s 惯性预测位置距离、防贴边。"""
    pred = float(lane) + max(-0.5, min(0.5, float(lane_vel or 0.0) * 0.12))
    return (abs(float(cand) - pred) + 0.25 * abs(float(cand)), abs(float(cand)), int(cand))


def rung_adjacent_safe_lanes(lane: float, lane_count: int, hazards: list[Hazard],
                             y_rate: float = 0.35, car_y: float = CAR_Y,
                             rung_ok: bool = True, rung_conf: float = 1.0,
                             safe_rung: float = M76_SAFE_RUNG,
                             lane_vel: float = 0.0) -> list[int]:
    """M76：当前车道左右相邻整数车道中，≤safe_rung 横格无锥的安全候选（按偏好排序）。"""
    lo, hi = Mach25Brain.lane_bounds(lane_count)
    cur_int = max(lo, min(hi, int(round(float(lane)))))
    cands = [c for c in (cur_int - 1, cur_int + 1) if lo <= c <= hi]
    safe = [c for c in cands
            if lane_rung_clearance(c, hazards, y_rate, car_y, rung_ok, rung_conf) > float(safe_rung)
            and not predicted_sweep_blocked(lane, lane_vel, c, hazards, y_rate, car_y,
                                            rung_ok, rung_conf)]
    safe.sort(key=lambda c: _m76_candidate_score(c, float(lane), lane_vel))
    return safe


def rung_best_item_target(lane: float, lane_count: int, hazards: list[Hazard],
                          items: list[TrackItem], y_rate: float = 0.35, car_y: float = CAR_Y,
                          rung_ok: bool = True, rung_conf: float = 1.0,
                          safe_rung: float = M76_SAFE_RUNG) -> int | None:
    """M77④：只有当前车道安全时才为时钟/加速道具选目标车道（相邻或当前道，≤7 横格无锥）。"""
    lo, hi = Mach25Brain.lane_bounds(lane_count)
    cur_clear = lane_rung_clearance(lane, hazards, y_rate, car_y, rung_ok, rung_conf)
    if cur_clear <= float(safe_rung):
        return None
    cur_int = max(lo, min(hi, int(round(float(lane)))))
    best: tuple[float, int, int] | None = None
    for it in items:
        kind = str(getattr(it, 'kind', '') or '')
        if kind not in ('clock', 'boost'):
            continue
        y = float(getattr(it, 'y', 0.0) or 0.0)
        rd = float(getattr(it, 'rung_dist', 0.0) or 0.0)
        if rd <= 0.0 and y >= float(car_y):
            continue  # 已越过/在车后
        il = max(lo, min(hi, int(round(float(it.lane)))))
        if abs(il - cur_int) > 1:
            continue
        if abs(float(it.lane) - float(il)) >= M76_COLLISION_HALF:
            continue
        if lane_rung_clearance(il, hazards, y_rate, car_y, rung_ok, rung_conf) <= float(safe_rung):
            continue
        dist = rd if rd > 0.0 else max(0.0, (float(car_y) - y) * 100.0)
        score = (dist, abs(il - cur_int), 0 if kind == 'clock' else 1)
        if best is None or score < best[0:3]:
            best = (*score, il)
    return None if best is None else int(best[3])


def fit_rung_approach(history: list[tuple[float, float]]) -> tuple[float, float]:
    """M67：用逐锥横格距离序列 (t, R) 拟合逼近速度与 TTC。

    R 随物体接近车而减小；要求最近 4~5 帧 R 总体下降、单次不回升 >8%，线性拟合斜率 <0，
    返回 (ttc, rung_rate_per_s)；样本不足/不单调/残差大返回 (0, 0)。
    """
    if not history:
        return 0.0, 0.0
    tail = list(history)[-_CONE_TTC_TRACK_N:]
    pts = [(float(t), float(r)) for (t, r) in tail if float(r) > 0.03]
    if len(pts) < 4:
        return 0.0, 0.0
    if pts[-1][0] - pts[0][0] < 0.09:
        return 0.0, 0.0
    # 0.3.23 M74：5 点序列允许剔除 1 个「单帧跳增又立即回落」的横格峰链离群点（实测
    # 10.66→13.57→6.95 这种单帧反向跳增把旧判据整段拒掉，导致近锥 TTC 长时间退回 0）；
    # 4 点短序列仍保持旧严格单调判据，避免放宽历史回归。
    if len(pts) >= 5:
        kept: list[tuple[float, float]] = []
        for i, p in enumerate(pts):
            r = p[1]
            if i > 0 and r > pts[i - 1][1] * 1.08 and i < len(pts) - 1 and pts[i + 1][1] < pts[i - 1][1]:
                continue
            kept.append(p)
        if len(kept) >= 4:
            pts = kept
    rs = [p[1] for p in pts]
    if rs[-1] >= rs[0] * 0.94 or any(rs[i + 1] > rs[i] * 1.08 for i in range(len(rs) - 1)):
        return 0.0, 0.0
    t_last = pts[-1][0]
    xs = [t - t_last for (t, _r) in pts]
    n = float(len(pts))
    sx = sum(xs)
    sy = sum(rs)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * r for x, r in zip(xs, rs))
    den = n * sxx - sx * sx
    if abs(den) < 1e-9:
        return 0.0, 0.0
    slope = (n * sxy - sx * sy) / den
    intercept = (sy - slope * sx) / n
    if slope >= -0.05 or intercept <= 0.0:
        return 0.0, 0.0
    ttc = -intercept / slope
    if not (_CONE_TTC_MIN_S <= ttc <= _CONE_TTC_MAX_S - 0.05):
        return 0.0, 0.0
    mean_r = sum(rs) / n
    rms = math.sqrt(sum((r - (intercept + slope * x)) ** 2 for x, r in zip(xs, rs)) / n)
    if rms > 0.30 * max(mean_r, 1e-6):
        return 0.0, 0.0
    return float(ttc), float(-slope)


def fuse_cone_observation(y: float, h: float, y_prev: float | None, h_prev: float | None,
                          dt: float, y_rate: float, k_size: float | None = None,
                          car_y: float = 0.84, y0: float | None = None) -> tuple[float, float, float]:
    """M50/M54：由「锥底到车头的可见道路长度 (car_y-y)」+「锥像素高度」估距离/TTC。

    0.3.19 M54 双参数标定：h_norm = K*(y - Y0) → y_size = Y0 + h_norm/K（旧单参数 YH 偏移会随远景漂移）。
    h 的增长速率给相对 TTC：TTС ≈ h/(dh/dt)，仅作无轨迹回归时的兜底；有轨迹时改用 1/h 线性回归零点。
    返回 (y_est, ttc, y_size)；样本不可信时退回原 y / y_rate 口径。
    """
    k = float(k_size or _CONE_MODEL_K)
    if k <= 1e-6:
        k = _CONE_MODEL_K
    yh = float(_CONE_MODEL_Y0 if y0 is None else y0)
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


def fit_cone_shape(samples: list[tuple[float, float]], k_prev: float = _CONE_MODEL_K,
                   y0_prev: float = _CONE_MODEL_Y0) -> tuple[float, float]:
    """M54：用 (y,h) 样本最小二乘拟合 h=K*(y-Y0)，异常样本/样本不足时保持上次值。"""
    pts = [(float(y), float(h)) for (y, h) in samples
           if _CONE_SIZE_MIN_H <= float(h) <= 0.30 and 0.36 <= float(y) <= 0.86]
    if len(pts) < 8:
        return float(k_prev), float(y0_prev)
    n = float(len(pts))
    sy = sum(p[0] for p in pts)
    sh = sum(p[1] for p in pts)
    syy = sum(p[0] * p[0] for p in pts)
    syh = sum(p[0] * p[1] for p in pts)
    den = n * syy - sy * sy
    if abs(den) < 1e-9:
        return float(k_prev), float(y0_prev)
    k = (n * syh - sy * sh) / den
    b = (sh - k * sy) / n
    if k <= 1e-6:
        return float(k_prev), float(y0_prev)
    y0 = -b / k
    k_lo, k_hi = _CONE_MODEL_K_RANGE
    y0_lo, y0_hi = _CONE_MODEL_Y0_RANGE
    if not (k_lo <= k <= k_hi and y0_lo <= y0 <= y0_hi):
        return float(k_prev), float(y0_prev)
    # 残差中位数量级过大（说明不是同一线性模型/有遮挡）则不升级
    errs = sorted(abs(h - k * (y - y0)) for (y, h) in pts)
    if errs[len(errs) // 2] > 0.012:
        return float(k_prev), float(y0_prev)
    return k, y0


def estimate_cone_ttc_from_track(history: list[tuple[float, float, float]],
                                 k_size: float = _CONE_MODEL_K,
                                 y0: float = _CONE_MODEL_Y0) -> float:
    """M54：逐锥最近 4~5 帧用 1/h 对时间线性回归，零点即 TTC（h=K/(Z0-vt) → 1/h 线性）。

    history 为 (t, y, h) 按时间升序；样本不足、h 太小、h 未增长/回归残差大或零点越界返回 0（交给 t_y 兜底）。
    """
    if not history:
        return 0.0
    tail = list(history)[-_CONE_TTC_TRACK_N:]
    pts = [(float(t), float(h)) for (t, _y, h) in tail if float(h) >= _CONE_TTC_MIN_H]
    if len(pts) < _CONE_TTC_MIN_SAMPLES:
        return 0.0
    if pts[-1][0] - pts[0][0] < 0.09:
        return 0.0
    # h 必须总体增长且单调（允许极小噪声），否则不是迎面逼近
    hs = [p[1] for p in pts]
    if hs[-1] <= hs[0] * 1.06 or any(hs[i + 1] < hs[i] * 0.92 for i in range(len(hs) - 1)):
        return 0.0
    t_last = pts[-1][0]
    xs = [t - t_last for (t, _h) in pts]            # <= 0
    ys = [1.0 / h for (_t, h) in pts]
    n = float(len(pts))
    sx = sum(xs)
    sy = sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    den = n * sxx - sx * sx
    if abs(den) < 1e-9:
        return 0.0
    slope = (n * sxy - sx * sy) / den
    intercept = (sy - slope * sx) / n
    if slope >= -0.05 or intercept <= 0.0:
        return 0.0
    ttc = -intercept / slope                    # 相对 t_last 的零点时间
    if not (_CONE_TTC_MIN_S <= ttc <= _CONE_TTC_MAX_S - 0.05):
        return 0.0
    # 拟合残差过大 → 不可信
    mean_inv = sum(ys) / n
    rms = math.sqrt(sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys)) / n)
    if rms > 0.35 * max(mean_inv, 1e-6):
        return 0.0
    return ttc


@dataclass
class TrackItem:
    """路面道具。kind ∈ {'clock', 'boost', 'slow_sign', 'other'}；slow_sign 只记录不参与决策。"""

    kind: str
    lane: float
    y: float
    rung_dist: float = 0.0   # 0.3.22 M66：道具离车横格距离（诊断/测试用）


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
    target_lane: float | None = None  # 0.3.19 M52/M53：上一帧锁存目标（用于目标迟滞与轨迹连续性）
    rung_ok: bool = True              # 0.3.24 M76：本帧横格尺是否有效（无效时回退 y/ttc 兜底）
    rung_conf: float = 1.0            # 0.3.24 M76：横格尺置信度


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
        # 0.3.24 M78：横格优先控制器的目标锁存（0.35s 防抖，与旧 plan_lane 的 _lane_target 独立）
        self._rung_target: float | None = None
        self._rung_target_until: float = 0.0
        # 0.3.27 M90：密集多锥无严格安全车道时的方向提交（至少 0.35s 不左右翻）
        self._rung_dense_side: int = 0
        self._rung_dense_until: float = 0.0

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

    # ------------------------------------------------------------ 0.3.23 M71 目标承诺安全门
    @staticmethod
    def target_lane_clear_horizon(target: float, hazards: list[Hazard],
                                  y_rate: float = 0.35, horizon: float | None = None,
                                  car_y: float = 0.84) -> bool:
        """M71：锁存旧目标是否仍「未来 horizon 秒内无锥」。只有安全才允许覆盖新规划目标。"""
        hz = float(PLAN_TARGET_CLEAR_HORIZON_S if horizon is None else horizon)
        tgt = float(target)
        for h in list(hazards or []):
            try:
                if abs(float(h.lane) - tgt) < float(PLAN_LANE_HALF):
                    if hazard_ttc(h, float(y_rate or 0.35), float(car_y)) <= hz:
                        return False
            except Exception:
                continue
        return True

    # ------------------------------------------------------------ 0.3.10 M38-beta / 0.3.19 M53 时序轨迹防守选道
    def plan_lane(self, state: Mach25State, y_rate: float = 0.35) -> Mach25Action | None:
        """M53：先保命、再靠中/延续目标的时序轨迹选道（返回 None = 当前无威胁交给 decide）。

        与旧静态并集规划的区别：
        1. 不再把多个锥罚分累加；每个候选目标按实车横向加速/刹车模型生成未来 1.4s 轨迹，
           在每个锥自己的 TTC（或 y_rate 兜底）时刻取轨迹点判断是否进入 ±0.95 道；
        2. 排序严格字典序：① 是否被 ttc≤0.55s 近锥覆盖（避开）→ ② 最早碰撞 TTC 越晚越好
           （无碰撞最优）→ ③ 软成本（变道距离、靠中、上一帧锁存目标迟滞）；
        3. 走廊不再按终点距离跳过中间锥：轨迹会完整扫过中间位置，近锥自然暴露；
        4. 当前道无碰撞时保留旧约定返回 None，但若上一帧已锁存目标且目标轨迹安全，则继续给出
           lane_plan 保持换道连续性（M52）。
        """
        if self.profile == 'first_crash' or state.invincible:
            return None
        lo, hi = self.lane_bounds(state.lane_count)
        cur_raw = float(state.lane)
        cur = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, cur_raw))
        near_int_early = float(max(lo, min(hi, round(cur))))
        snap_early: Mach25Action | None = None
        if abs(near_int_early - cur) >= PLAN_CENTER_SNAP_MIN:
            snap_early = Mach25Action(1 if near_int_early > cur else -1, 'lane_plan', round(near_int_early, 2))
        if not state.hazards:
            # M61：无锥时不再返回 None 回落 decide 的价值 DP（那会为了道具左右摆）；半道则回正，
            # 已在整数道则显式 keep 居中。
            if snap_early is not None:
                return snap_early
            return Mach25Action(0, 'lane_plan_keep', round(near_int_early, 2))
        car_y = 0.84
        half = PLAN_LANE_HALF
        rate = max(0.14, min(1.2, float(y_rate or 0.35)))
        # M56：±2.1 是真实外侧车道锥，必须保留；只丢掉墙外 > ±(ROAD_LANE+0.55) 的鬼影
        hz_lo = ROAD_LANE_MIN - PLAN_HAZARD_LANE_MARGIN
        hz_hi = ROAD_LANE_MAX + PLAN_HAZARD_LANE_MARGIN
        hazards = [h for h in state.hazards
                   if 0.36 <= hazard_effective_y(h) <= car_y + 0.03
                   and hz_lo <= float(h.lane) <= hz_hi]
        if not hazards:
            if snap_early is not None:
                return snap_early
            return Mach25Action(0, 'lane_plan_keep', round(near_int_early, 2))
        horizon = PLAN_TIME_HORIZON_S
        dt = PLAN_TIME_DT
        max_t = (len(simulate_plan_trajectory(cur, 0.0, cur, horizon, dt)) - 1) * dt

        def sample_x(xs: list[float], t: float) -> float:
            f = max(0.0, min(float(t), max_t)) / dt
            i = max(0, min(len(xs) - 2, int(f)))
            frac = max(0.0, min(1.0, f - i))
            return float(xs[i]) * (1.0 - frac) + float(xs[i + 1]) * frac

        def evaluate(target: float) -> tuple[float, float]:
            """返回 (最早碰撞 TTC, 全程最小横向余量)；余量=abs(x-h.lane)-half，负=撞。

            M72：每个锥不只看 t_hit 单点，而是扫掠 t_hit±PLAN_SWEEP_HALF_S 三个采样点取最小余量，
            避免 TTC 跳变/帧间延迟导致「恰好在单点擦过」被误判为安全。
            """
            xs = simulate_plan_trajectory(cur, float(state.lane_vel), float(target), horizon, dt)
            earliest = float('inf')
            min_margin = float('inf')
            sweep = float(PLAN_SWEEP_HALF_S)
            for h in hazards:
                t_hit = hazard_ttc(h, rate, car_y)
                if t_hit > max_t + 1e-9:
                    continue
                for t_s in (max(0.0, t_hit - sweep), t_hit, min(max_t, t_hit + sweep)):
                    x_at = sample_x(xs, t_s)
                    margin = abs(x_at - float(h.lane)) - half
                    if margin < min_margin:
                        min_margin = margin
                    if margin < 0.0 and t_hit < earliest:
                        earliest = float(t_hit)
            if min_margin == float('inf'):
                min_margin = 10.0
            return earliest, min_margin

        # M59：主候选只放可达整数车道；空隙中点仅作为窄安全口袋应急候选（保留 M41 场景），
        # 不再把当前小数位置 cur 当长期目标。
        cand_set: set[float] = set()
        for c in range(lo, hi + 1):
            ef = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(c)))
            if abs(ef - cur) <= 3.05:
                cand_set.add(round(ef, 3))
        blocked: list[tuple[float, float]] = []
        for h in hazards:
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
            if a - pos >= PLAN_GAP_MIN_WIDTH:
                mid = round((pos + a) / 2.0, 3)
                if abs(mid - cur) <= 3.05:
                    cand_set.add(mid)
            pos = max(pos, b)
        prev_target = state.target_lane
        if prev_target is not None:
            pt = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(prev_target)))
            cand_set.add(round(pt, 3))
        # 当前小数位置不参与长期目标；若已整数中心，也不要“stay 当选”
        cands = sorted(c for c in cand_set if abs(c - cur) >= 0.15)

        stay_earliest, stay_margin = evaluate(cur)
        if stay_earliest == float('inf'):
            # 当前车道安全：若已锁存目标且安全则延续；否则无近锥时把半道车吸附回最近整数中心
            if prev_target is not None:
                pt = max(ROAD_CENTER_MIN, min(ROAD_CENTER_MAX, float(prev_target)))
                if abs(pt - cur) >= 0.15:
                    et, _mg = evaluate(pt)
                    if et == float('inf'):
                        return Mach25Action(1 if pt > cur else -1, 'lane_plan', round(pt, 2))
            near_int = float(max(lo, min(hi, round(cur))))
            if abs(near_int - cur) >= PLAN_CENTER_SNAP_MIN:
                et, _mg = evaluate(near_int)
                if et == float('inf'):
                    return Mach25Action(1 if near_int > cur else -1, 'lane_plan', round(near_int, 2))
            # M61：有锥但当前整数道全程安全 → keep，不回落 decide
            return Mach25Action(0, 'lane_plan_keep', round(near_int, 2))

        scored: list[tuple[tuple[float, ...], float, float, float]] = []
        for c in cands:
            earliest, margin = evaluate(c)
            safe = 0.0 if earliest == float('inf') else 1.0
            near_veto = 1.0 if earliest <= PLAN_HARD_VETO_S else 0.0
            dist = abs(c - cur)
            soft = 0.70 * dist + 0.20 * abs(c)
            # M72：目标在当前横向动力学下 1.4s 内是否真能到达；不可达只加软惩罚，不影响保命/安全优先
            try:
                end_x = simulate_plan_trajectory(cur, float(state.lane_vel), c, horizon, dt)[-1]
                if abs(float(end_x) - float(c)) > float(PLAN_REACH_TOL):
                    soft += float(PLAN_UNREACHABLE_PENALTY)
            except Exception:
                pass
            if prev_target is not None and abs(c - float(prev_target)) <= PLAN_TARGET_TOL:
                soft -= PLAN_TARGET_BONUS * 2.0
            if safe == 0.0:
                key = (0.0, 0.0, 0.0, 0.0, 0.0, soft, dist, abs(c))
            else:
                # M59 全碰撞兜底：不再 keep、也绝不主动把锥所在车道当目标；
                # 之后按最大横向余量→更晚撞→软成本排序，给出当下最不坏的方向。
                target_blocked = 1.0 if any(abs(c - float(h.lane)) < half for h in hazards) else 0.0
                key = (1.0, target_blocked, near_veto, -margin, -earliest, soft, dist, abs(c))
            scored.append((key, c, earliest, margin))
        if not scored:
            return Mach25Action(0, 'lane_plan_keep', round(cur_raw, 2))
        scored.sort(key=lambda item: item[0])
        _key, best, best_earliest, _best_margin = scored[0]
        if best_earliest == float('inf'):
            return Mach25Action(1 if best > cur else -1, 'lane_plan', round(best, 2))
        # 全碰撞：即使模型认为逃不出，也给出“余量最大/最晚撞”的方向，禁止原地 keep 等撞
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

    # ------------------------------------------------------------ 0.3.24 M76–M80 横格优先
    def rung_priority_action(self, state: Mach25State, now: float | None = None,
                             y_rate: float = 0.35, rung_ok: bool | None = None,
                             rung_conf: float | None = None) -> Mach25Action:
        """M76–M78：简化横格优先控制器（避让第一，安全才吃道具）。

        M77 优先级：① 当前车道（连续 car_lane）有横格威胁 → 左右相邻安全车道中选最近、不贴边；
        ② 两侧都不可用 → 回当前车道中心制动/保持（reason=rung_no_safe，主循环可交给 plan_lane 救援）；
        ③ 当前道无威胁但 ≤7 横格有锥（尚未到 5 格触发线）→ 提前换到相邻安全道；
        ④ 当前道及目标道都安全（≤7 横格无锥）→ 才考虑时钟/加速道具；
        ⑤ 其余 → 回正当前安全车道中心。
        M78 目标锁 0.35s：旧目标仍安全时，只有新候选安全余量多 ≥2.5 横格或旧目标 ≤3.5 横格危险区
        （或旧目标已不满足 7 格安全线而新目标安全）才允许翻转。
        """
        lo, hi = self.lane_bounds(state.lane_count)
        lane = float(state.lane)
        cur_int = max(lo, min(hi, int(round(lane))))
        if self.profile == 'first_crash':
            return Mach25Action(0, 'first_crash_no_steer', cur_int)
        if not self.m3_enabled:
            return Mach25Action(0, 'm3_disabled_keep', cur_int)
        rok = bool(state.rung_ok if rung_ok is None else rung_ok)
        rconf = float(state.rung_conf if rung_conf is None else rung_conf)
        hazards = list(state.hazards)
        now_f = float(now or 0.0)
        lane_vel_f = float(getattr(state, 'lane_vel', 0.0) or 0.0)
        threatened = rung_lane_threatened(lane, hazards, y_rate, CAR_Y, rok, rconf)
        cur_clear = lane_rung_clearance(lane, hazards, y_rate, CAR_Y, rok, rconf)
        safe_adj = rung_adjacent_safe_lanes(lane, state.lane_count, hazards, y_rate, CAR_Y,
                                            rok, rconf, lane_vel=lane_vel_f)
        target: float | None = None
        reason = 'rung_keep'
        if threatened:
            if safe_adj:
                target = float(safe_adj[0])
                reason = 'rung_dodge'
            else:
                # M83：两侧都无安全车道（≤7 格）→ 不再交旧 plan_lane 乱选目标；
                # 在相邻车道里挑横格余量最大的“最不坏”车道；若跟当前道余量相同则保持当前道中心。
                target, reason = self._rung_least_bad_target(
                    lane, state.lane_count, hazards, y_rate, CAR_Y, rok, rconf,
                    cur_clear, lane_vel_f)
        elif cur_clear <= M76_SAFE_RUNG:
            if safe_adj:
                target = float(safe_adj[0])
                reason = 'rung_preempt'
            else:
                target, reason = self._rung_least_bad_target(
                    lane, state.lane_count, hazards, y_rate, CAR_Y, rok, rconf,
                    cur_clear, lane_vel_f)
        else:
            item_target = rung_best_item_target(lane, state.lane_count, hazards, state.items,
                                                y_rate, CAR_Y, rok, rconf)
            if item_target is not None:
                target = float(item_target)
                reason = 'rung_item'
            else:
                target = float(cur_int)
                reason = 'rung_keep'
        tgt = float(target)
        old = self._rung_target
        if (old is not None and now_f > 0.0 and now_f < self._rung_target_until
                and abs(float(old) - tgt) > 0.15):
            old_clear = lane_rung_clearance(float(old), hazards, y_rate, CAR_Y, rok, rconf)
            new_clear = lane_rung_clearance(tgt, hazards, y_rate, CAR_Y, rok, rconf)
            # M87：目标道被逼近锥占用的未来路径/余量过小 → 立即解除目标锁（含反向锁例外），提前制动
            old_sweep = predicted_sweep_blocked(lane, lane_vel_f, float(old), hazards,
                                                y_rate, CAR_Y, rok, rconf)
            old_forced = bool(old_sweep or old_clear <= M87_OLD_ABORT_RUNG)
            allow_flip = (old_forced or old_clear <= M76_ABORT_RUNG
                          or (new_clear - old_clear) >= M76_FLIP_ADVANTAGE_RUNG
                          or (old_clear <= M76_SAFE_RUNG and new_clear > M76_SAFE_RUNG))
            # M84：反向解锁收紧——从「向右目标」改成「向左目标」（相对当前车道反向）时，
            # 只有旧目标余量≤3.5 格危险区才允许；避免 58.55→58.61 的 +2.0 → -1.91 剧烈翻转。
            reverse_flip = (float(old) - lane) * (tgt - lane) < -0.01
            if reverse_flip and old_clear > M76_ABORT_RUNG and not old_forced:
                allow_flip = False
            if not allow_flip:
                tgt = float(old)
                reason = reason + '_lock'
        # 0.3.27 M90：密集多锥、无严格安全车道时，按扫掠选一侧后至少提交 0.35s；
        # 仅新侧被 M87 扫掠判死且该侧有 TTC<0.30s 锥时才允许立刻翻边（保留 M83/M84 语义）。
        dense_case = bool(not safe_adj and (threatened or cur_clear <= M76_SAFE_RUNG))
        if now_f > 0.0:
            if dense_case:
                side = 1 if tgt > lane + 0.12 else (-1 if tgt < lane - 0.12 else 0)
                if side != 0:
                    if (self._rung_dense_until > now_f and self._rung_dense_side != 0
                            and side != self._rung_dense_side):
                        emergency = self._dense_flip_emergency(
                            lane, lane_vel_f, tgt, hazards, y_rate, CAR_Y, rok, rconf)
                        if not emergency:
                            if old is not None and (float(old) - lane) * self._rung_dense_side > 0.01:
                                tgt = float(old)
                            else:
                                tgt = float(max(lo, min(hi, int(round(lane)) + self._rung_dense_side)))
                            reason = reason + '_dense_commit'
                        else:
                            self._rung_dense_side = side
                            self._rung_dense_until = now_f + M90_DENSE_COMMIT_S
                    elif self._rung_dense_until <= now_f or self._rung_dense_side == 0:
                        self._rung_dense_side = side
                        self._rung_dense_until = now_f + M90_DENSE_COMMIT_S
            else:
                self._rung_dense_side = 0
                self._rung_dense_until = 0.0
        if (old is None or abs(float(old) - tgt) > 0.15 or now_f <= 0.0
                or now_f >= self._rung_target_until):
            self._rung_target = tgt
            self._rung_target_until = (now_f + M76_TARGET_LOCK_S) if now_f > 0.0 else 0.0
        steer = 0 if abs(tgt - lane) <= 0.12 else (1 if tgt > lane else -1)
        return Mach25Action(steer, reason, tgt)

    @staticmethod
    def _dense_flip_emergency(lane: float, lane_vel: float, target: float,
                              hazards: list[Hazard], y_rate: float, car_y: float,
                              rok: bool, rconf: float) -> bool:
        """M90：新侧被 M87 扫掠判死且该侧撞击带内存在 TTC<0.30s 锥 → 允许密集提交提前翻边。"""
        if not predicted_sweep_blocked(lane, lane_vel, target, hazards, y_rate, car_y, rok, rconf):
            return False
        for h in hazards:
            if abs(float(h.lane) - float(target)) > M76_COLLISION_HALF:
                continue
            ttc = hazard_ttc(h, y_rate, car_y)
            if 0.0 < ttc < M90_DENSE_EMERGENCY_TTC_S:
                return True
        return False

    def _rung_least_bad_target(self, lane: float, lane_count: int, hazards: list[Hazard],
                               y_rate: float, car_y: float, rok: bool, rconf: float,
                               cur_clear: float, lane_vel: float) -> tuple[float, str]:
        """M83：当前道与相邻道都不安全时，选横格余量最大的相邻道；没有明显更好就保持当前道。"""
        lo, hi = self.lane_bounds(lane_count)
        cur_int = max(lo, min(hi, int(round(float(lane)))))
        pred = float(lane) + max(-0.5, min(0.5, float(lane_vel or 0.0) * 0.12))
        cands = [c for c in (cur_int - 1, cur_int + 1) if lo <= c <= hi]
        scored: list[tuple[float, float, int]] = []
        for c in cands:
            # M87：当前横向惯性会滑入逼近锥带的候选道直接排除，不选“最不坏”送死
            if predicted_sweep_blocked(lane, lane_vel, c, hazards, y_rate, car_y, rok, rconf):
                continue
            clr = lane_rung_clearance(c, hazards, y_rate, car_y, rok, rconf)
            # 先比余量（大者优），余量相同再按惯性预测位置近、不贴边
            scored.append((-clr, abs(float(c) - pred) + 0.25 * abs(float(c)), c))
        if not scored:
            return float(cur_int), 'rung_no_safe_keep'
        scored.sort()
        best_clear = -scored[0][0]
        best_c = int(scored[0][2])
        if best_clear <= float(cur_clear) + 0.05:
            return float(cur_int), 'rung_no_safe_keep'
        return float(best_c), 'rung_no_safe_least_bad'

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


