"""25马赫 操作：车锚视觉 + 紫屏/无敌判决 + 车道状态机 + 限频 HUD/结算 OCR。

0.3.8 M2/M3/M5 重写：
- 视觉 `analyze(screen, lane=self._lane)` 用「车尾蓝焰锚点」换算车道，车道坐标 = 绝对车道号；
- 无敌判决 = 紫屏（中心主色紫）+ 速度 OCR≈598 双条件，速度 OCR 失败时不判无敌；
- 结算：中心面板 ROI 每 0.8s OCR，连续 2 次命中 END_WORDS 才结束；`time_left ≤ 0` 也走结束；240s 兜底保留。

0.3.9 M7/M8/M9/M11：
- M7/M12 转向：`hold_dir` 按下（key_down）→ 按满 `MACH25_STEER_HOLD_S=0.20s` 即松手（2026-12-21 17:06 实机：闭环
  「到位」在按住期间读不到〔车松手后还惯性滑 ~0.5 道〕，等到位会吃满 MAX=0.30s→实际 0.33s→连换 2 条撞左墙；
  标定 200ms 4/4「换 1 条」→ 按够 0.20s 松手靠惯性滑到位，`MACH25_STEER_HOLD_MAX_S=0.24` 只做异常兜底）；
  松手后 `MACH25_STEER_COOLDOWN_S=0.45s` 内不再发（等惯性滑停再下一次，0.10→0.45）；`self._lane` 只由实测 car_x
  换算（锚点 fallback 时保持上次实测值）；`steer_arrived` 仅作松手原因（'到位'/'按时'）标注。
- M8：`vision.analyze(screen, lane=self._lane)` 只传实测车道；按住后车锚没动 → 告警「按键未生效」。
- M9：结算得分只取「本轮得分」（`extract_round_score_from_words`），不再取 max / 最高得分。
- M3 换道决策默认关闭（`mach25_enable_m3=False`）：配置打开即启用换道（离线固定车道评估已废弃：跑道不固定，M3 去留由实机验证决定）；默认关时只做门禁 + 结算。

0.3.9 M13（12-21 17:21 局：M3 开、2694 分 12.0s）：
- 实机日志：`松开 right（到位，按住 0.38s，实测车道 -0.02→1.29）` → 惯性滑到 2.00 顶死右墙 → 之后 left 4 次
  「告警 按键未生效（车锚 x 0.654 未动）」→ GAME OVER。根因：按住 0.20s 的松手只在主循环每帧 `_poll_steer`
  里检查，而主循环会被 HUD/结算 OCR 阻塞 0.1~0.2s → 0.20s 被拖成 0.38s → 160~180ms ≈ 1.5 条车道。
- 改为 **独立 `threading.Timer` 定时松手**（到 `MACH25_STEER_HOLD_S` 立刻 `release_dir`，主循环下一帧补日志）；
  `_poll_steer` 的按满/超时分支保留作兜底，两路都用 `_steer_token` 代次号防重复松手。
- 贴边保护：`steer_edge_blocked(lane, steer, lo, hi, margin)`（mach25_brain）—— 再往外打预计越过车道外沿
  就不发键（17:21 局 2.00 顶墙后 left 无响应、17:06 局贴左墙后 right 6 次无响应，都是先冲过外沿才失控）。

0.3.9 M14（12-21 17:45 局：实跑 8c63a55 没有 M13，3989 分 15.2s）：
- 实机日志：`松开 right（到位，按住 0.41s，实测车道 -0.48→0.23）` → 惯性滑到 1.56（+2.04 道）撞障碍 →
  之后 left/right 都「告警 按键未生效」→ GAME OVER。根因同 M13：0.20s 按住被主循环 HUD/结算 OCR 拖成 0.41s。
- 除了 M13 的 Timer 定时松手，再加一道：**打方向窗口（按住中 + 刚松手 0.12s）内跳过 HUD/结算 OCR**
  （`ocr_defer_for_steer`）：主循环只顾取帧+视觉+松手判定，不再有同步阻塞源；OCR 限频计时不前移，
  窗口过后下一帧照常补跑。日志带「代码戳=模块源文件 mtime」用于识别是否跑的是旧进程代码。

0.3.9 M17–M20（12-21 19:26 局：M3 开，3755 分 14.6s）：
- M17：紫锥第二段 HSV S 下限 110→150 + 新增 `MACH25_CONE_MIN_FILL=0.35`（用户附图实测假锥=蓝色怀表
  左下边缘/车底紫噪 fill 0.05–0.17）；M18：贴边保护重写（只在车已进入最外侧车道外半区时拦，margin 0.05→0.45；
  19:26 局 48.91s 实测 -1.20 被旧公式判贴边 → 唯一能躲 -1.1 尖锥的左打被锁死）；
- M19：松手改回定稿口径「闭环到位优先，0.20s 最小按住、MAX=0.30s 兜底超时」（250km/h 下按满 0.20s 只移
  0.3–0.6 道，旧版按满即松停在道间）；`_apply_steer` 用 `action.target_lane` 当目标；去掉按时松手后惯性段
  的「按键未生效」误报；
- M20：每帧环形缓冲（车道/车锚/全部锥/全部道具/动作/按住状态，最近 6s），开局/结算/超时落盘
  `debug/mach25_ring_*.json`；动作变化日志补打前 4 个近锥；代码戳纳入 brain/vision/palette 的 mtime。

0.3.9 M21–M25（12-21 20:30 局：M3 开，7611 分约 22s「闪避不及时」）：
- M21（brain）：事件按 y 降序（近→远）重建，`_solve_path` 首事件步长改用 `CAR_Y − ev.y`，修复「最近锥被最远道具挤掉、
  为远处时钟一次跨 2 道撞锥」；
- M22（操作）：闭环到位目标一律「最近整数车道 + 本步方向」（相邻车道），不再拿 action 的 ±2 远处收益目标做到位判据；
  急闪（safety_dodge / 贴脸锥 threat≥0.55）可覆盖 0.45s 松手冷却；
- M23（视觉/操作）：车锚跳变确认加「等速一致」（快速横移时不再整段失锚）；`analyze` 用旧车道号算出的锥/道具 raw lane
  在 `_update_lane_from_anchor` 后按 `delta = 新车道 − 旧车道` 整体平移，修复车锚恢复瞬间 safety 反向；
- M24（操作）：HUD/结算 OCR 改后台守护线程（`_submit_ocr/_drain_ocr_results/_finish` 收口），主循环不再被同步 OCR
  冻住 0.18~0.37s；`_timer_release` 轮询收紧到 0.008s，MAX=0.30 兜底更贴近阈值。

0.3.9 M26–M27（12-21 21:14 局：M3 开，3662 分约 16s「直接不躲」）：
- M26（视觉）：锥/道具绝对车道改 `lane_obj=(x-0.5)/pitch(y)`（不再叠加传入车道与车锚 car_x）；旧相对公式把
  车行高度车锚混进目标 y 的透视，车在 -2 时同车道锥被判到 -1.45、正前方锥被判到右侧 0.68 道 → 闪避反向；
  离车范围过滤同步改为 `abs(abs_lane) <= 2.8`；`play_loop` 移除 M23 的 analyze 后车道差平移；
- M27（操作）：`MACH25_STEER_REPRESS_GAP_S=0.08` —— 任意两次按键（含 urgent 急闪覆盖冷却）之间至少留 80ms
  空档，修复松手后 2ms 同方向重按被游戏丢键（连续「按住 left 0.31s 车锚未动」）。

0.3.9 M28–M29（12-21 21:42–21:43 两局 2526/2442，约 11s 撞锥；视频逐帧复核）：
- M28（视觉/车锚）：变道倾斜帧车尾蓝焰被车身遮住，只剩 14~20px 竖条；旧下限 30px 判「没测到」，
  按住 0.31s 全程车锚停在旧 x（日志「.570→.567 未动」），实际车已横移 1.6 道 → 闭环看不到到位、放到 MAX
  惯性冲到 -1.8 道。新增低像素倾斜帧兜底：≥8px 且质心距上次车锚 ≤0.09 即采信（远离车身的蓝色怀表仍拒绝）。
- M29（策略）：保命闪避候选邻道排序改为「窗口威胁 + 0.04×|候选车道|」并优先靠中间：21:43 局车在 -0.89 道
  两邻道窗口威胁并列 0 时旧排序按车道号取小往 -2 边道躲，正撞隐藏边锥；现在并列/接近（差 <0.04）时回 0 道。
  `_safety_steer` 逻辑抽成纯函数 `Mach25Brain.safety_dodge_steer` 便于单测。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import TYPE_CHECKING, Any

# 0.3.9 D1 代码戳：模块导入时相关源文件（入口 + 策略 + 视觉 + 调色板）里最新的 mtime
# 写进开局日志；日志里的时间若≠最新提交 = ZZZ-OD 没重启，跑的是内存旧码
def _source_stamp() -> str:
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        files = (os.path.abspath(__file__),
                 os.path.join(here, 'mach25_brain.py'),
                 os.path.join(here, '..', 'vision', 'mach25_vision.py'),
                 os.path.join(here, '..', 'data', 'palette.py'))
        return time.strftime('%m-%d %H:%M', time.localtime(max(os.path.getmtime(f) for f in files)))
    except Exception:
        return '?'


SOURCE_STAMP = _source_stamp()

import cv2
import numpy as np

from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from .. import const
from ..core.frame_reader import save_debug_frame
from ..core.timing import clamp
from ..data import palette
from ..vision.mach25_vision import Mach25Vision, car_anchor_px_bounds, lane_from_car_x
from .base import BaseArcadeGameOp, ocr_words_with_pos, parse_score_text
from .mach25_brain import (PLAN_LANE_HALF, PLAN_HARD_VETO_S, ROAD_CENTER_MAX, ROAD_CENTER_MIN, ROAD_LANE_MAX,
                           ROAD_LANE_MIN, Hazard, Mach25Action,
                           Mach25Brain, Mach25State,
                           anchor_lost_expired, anchor_recovery_required, brake_reverse_extend_allowed,
                           estimate_cone_ttc_from_track, fit_cone_shape,
                           fit_rung_approach, fuse_rung_ttc, fuse_cone_observation, fit_lane_velocity, fit_lane_velocity_adaptive,
                           hazard_effective_y, hazard_ttc, lateral_control_steer, rung_distance,
                           brake_side_cone_threat, brake_trajectory_cone_threat,
                           m101_redirect_side, m103_commit_target_clear, m104_early_trigger_hazards,
                           m91_reverse_extend_allowed, m92_impact_confirm_reason,
                           M92_IMPACT_CONFIRM_WINDOW_S,
                           m93_acceleration_phase, m93_control_coast_tau, m93_accel_hold_cap,
                           m94_dynamic_safe_bounds, m94_compact_dodge_target, m94_update_edge_bound,
                           m96_near_cone_escape_target, m97_impact_kind,
                           M93_ACCEL_RISE_WINDOW_S, M93_ACCEL_ARRIVE_TOL, M93_ACCEL_COAST_TAU_S,
                           M94_EDGE_MARGIN, M94_CONE_CLEAR,
                           M93_ACCEL_MAX_HOLD_S, M94_EDGE_STALL_HOLD_S, M94_EDGE_STALL_MOVE,
                           M94_EDGE_STALL_COUNT, M96_NEAR_CONE_MIN_MOVE, M96_LONG_BLIND_NEAR_Y,
                           M96_LONG_BLIND_HOLD_S, M96_NEAR_CONE_HALF,
                           M100_FLIP_LOCK_S, M100_SWEPT_Y, M100_SWEPT_HALF,
                           M102_TRAJ_MIN_TTC_S, M103_COMMIT_LOCK_S, M103_SPEED_LOCK_S,
                           M103_SPEED_MIN, M103_TARGET_TOL, M103_SWEPT_Y, M103_BOOST_KMH,
                           M103_BOOST_EXTEND_S, M104_EARLY_Y,
                           rung_approach_unreliable, rung_ttc_conflict,
                           ocr_defer_for_steer, steer_arrived_predictive, steer_progress_ready,
                           steer_edge_blocked, steer_motion_against, steer_release_reason, steer_should_extend,
                           steer_step_target, steer_wall_overshoot, tap_hold_bounds,
                           short_blind_dodge_action, short_blind_dodge_window_ok)
from .score_parse import extract_round_score_from_words

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

END_WORDS: tuple[str, ...] = tuple(palette.MACH25_END_WORDS)
_HUD_SPEED_ROI = palette.MACH25_HUD_SPEED_ROI
_HUD_TIME_ROI = palette.MACH25_HUD_TIME_ROI
_HUD_SCORE_ROI = palette.MACH25_HUD_SCORE_ROI
_END_PANEL_ROI = palette.MACH25_END_PANEL_ROI
_HUD_INTERVAL_S = float(palette.MACH25_HUD_OCR_INTERVAL_S)
_END_OCR_INTERVAL_S = float(palette.MACH25_END_OCR_INTERVAL_S)
_END_HITS_REQUIRED = int(palette.MACH25_END_HITS_REQUIRED)
_STATIC_DIFF_THRESHOLD = 1.6
_STATIC_HOLD_SECONDS = 1.1
_RING_SECONDS = 6.0            # 0.3.9 M20：诊断环形缓冲覆盖最近时长（秒）
_RING_MAX_RECORDS = 600        # 环形缓冲硬上限（防长时间对局内存膨胀）


class Mach25Op(BaseArcadeGameOp):
    """25马赫一局。"""

    def __init__(self, ctx: ZContext, config: Any) -> None:
        super().__init__(
            ctx=ctx,
            config=config,
            game_id=const.GAME_MACH25,
            op_name=f'{const.APP_NAME} 25马赫',
            tick_interval=const.TICK_MACH25,
            max_round_seconds=float(getattr(config, 'mach25_max_round_seconds', 240)),
        )
        self.lane_count: int = max(2, int(getattr(config, 'mach25_lane_count', 5) or 5))
        if self.lane_count > 5:
            # 游戏里是 5 车道。填大了会让「屏幕 x → 车道」换算整体偏移，躲锥时会跳到错误车道
            log.warning('25马赫：配置车道数=%d 超出游戏实际（5），按 5 处理；如需自定义请改回 5', self.lane_count)
            self.lane_count = 5
        self.vision: Mach25Vision = Mach25Vision(self.lane_count)
        # 0.3.9 M3 换道决策：默认关闭，配置 mach25_enable_m3=True 即启用换道（离线评估已废弃、跑道不固定，去留由实机验证决定）；默认关时只做门禁 + 结算（M4/M5）
        raw_m3_flag = getattr(config, 'mach25_enable_m3', False)
        self._m3_enabled: bool = bool(raw_m3_flag) if isinstance(raw_m3_flag, (bool, int)) else False
        self.brain: Mach25Brain = Mach25Brain(str(getattr(config, 'mach25_profile', 'high_score')),
                                              m3_enabled=self._m3_enabled)
        lo, hi = Mach25Brain.lane_bounds(self.lane_count)
        self._lo: int = lo
        self._hi: int = hi
        # 0.3.14 M42：转向执行器的真实安全中心范围（右侧扣掉车半宽 0.35；左侧沿用实测 -1.40）
        self._steer_lo: float = float(ROAD_CENTER_MIN)
        self._steer_hi: float = float(ROAD_CENTER_MAX)
        self._steer_extended: bool = False
        # 0.3.9 M7：self._lane = 由实测车锚 car_x 换算的车道号（不再按指令写死）
        # 0.3.10 M34：不再钳到 [-2,2]（真机惯性把车带到 true lane 2.8 时被记成 2.0，后续换道距离/到位判据全错）
        self._lane: float = 0.0 if lo <= 0 <= hi else float(lo)
        # 0.3.10 M35：横向速度估计（车道/秒，EMA），用于预测松手停点
        self._lane_vel: float = 0.0
        # 0.3.20 M57：短窗/最新段速度诊断（v_fast 单帧差分、v_slow 旧 LS、v_used 实际用于控制）
        self._lane_vel_fast: float = 0.0
        self._lane_vel_slow: float = 0.0
        self._lane_sample_lane: float | None = None
        self._lane_sample_mono: float = 0.0
        # 0.3.19 M51：最近 8 帧 (mono,lane) 最小二乘拟合横向速度（抗单帧车锚抖动）
        self._lane_samples: list[tuple[float, float]] = []
        # 0.3.19 M52：锁存目标与主动刹车
        self._lane_target: float | None = None
        self._lane_target_until: float = 0.0
        self._lane_target_set_mono: float = 0.0   # M64：目标设定时刻（大跨度翻转保护）
        # 0.3.21 M62：失锚重捕获需连续自洽帧；M65：长抓屏口径计数
        self._anchor_recover_streak: int = 0
        self._anchor_recover_last: float | None = None
        self._long_grab_count: int = 0
        self._max_grab_ms: float = 0.0
        self._last_long_grab_log_mono: float = -1e9
        self._ocr_defer_since: float = 0.0
        # 0.3.10 M38-beta：每次按压的时长护栏（由目标距离+速度比计算，定时器读这一对）
        self._steer_hold_s: float = float(palette.MACH25_STEER_HOLD_S)
        self._steer_max_s: float = float(palette.MACH25_STEER_HOLD_MAX_S)
        self._tap_speed_ratio: float = 1.0
        # M38-beta：锥逼近速度（y/秒，EMA）用于防守选道算「到撞击剩余时间」
        self._hazard_y_rate: float = 0.35
        self._haz_rate_prev: list[tuple[float, float]] = []
        self._haz_rate_prev_mono: float = 0.0
        # 0.3.22 M66–M70：近锥横格保护状态（当前车道最近锥最小 TTC；按住时是否处于近锥换道）
        self._near_cone_ttc: float = 99.0
        self._near_cone_offset: float = 0.0
        self._steer_near_cone_guard: bool = False
        self._steer_is_brake: bool = False
        self._rung_diag: dict = {}
        # 0.3.27 M92：疑似撞击改为单帧诊断事件；先记候选，后续 0.35s 内出现车锚丢失/x冻结/速度骤降才确认
        self._impact_this_frame: bool = False
        self._impact_pending: dict | None = None
        self._impact_log_mono: float = -1e9
        # 0.3.24 M79：短失锚一次性保命避让（≤0.35s 按最后有效车道做横格避让；长失锚仍盲态）
        self._steer_short_blind: bool = False
        self._blind_dodge_request: bool = False
        # 0.3.28 M93–M97：加速段/动态边界/近锥紧急/长盲态一次避让/压边诊断状态
        self._speed_hist: list[tuple[float, float]] = []
        self._accel_phase: bool = False
        self._dyn_edge_lo: float | None = None
        self._dyn_edge_hi: float | None = None
        self._edge_stall_side: int = 0
        self._edge_stall_count: int = 0
        self._post_purple_until: float = 0.0
        self._near_cone_emergency_y: float = 0.0
        self._blind_long_dodge_used: bool = False
        self._blind_long_dodge_active: bool = False
        self._steer_near_cone_min_move: float = 0.04
        self._steer_lost_limit_s: float = 0.12
        self._impact_kind: str = ''
        # 0.3.29 M100：rung dodge 反向翻转提交锁（0.35s 内旧目标未被扫掠判死则不反向刹车）
        self._rung_commit_dir: int = 0
        self._rung_commit_target: float = 0.0
        self._rung_commit_until: float = 0.0
        # 0.3.30 M103：横速指向提交方向时 0.5s 内不反向翻边；M104 记录本次按住起始横速
        self._rung_speed_until: float = 0.0
        self._steer_start_vel: float = 0.0
        # 0.3.19 M54：逐锥轨迹（dict: lane,y,h,w,t,hist,ttc）与双参数锥尺寸模型 h=K*(y-Y0)
        self._haz_tracks: list[dict] = []
        self._cone_size_k: float = float(palette.MACH25_CONE_MODEL_K)
        self._cone_y0: float = float(palette.MACH25_CONE_MODEL_Y0)
        self._cone_shape_samples: list[tuple[float, float]] = []
        # M38-beta：抓屏/视觉/帧率实测 + 按键时长↔位移标定记录（落盘 ring 供下局调参）
        self._frame_mono: float = 0.0
        self._last_grab_ms: float = 0.0
        self._last_vision_ms: float = 0.0
        self._fps_ema: float = 0.0
        self._steer_calib: list[dict] = []
        # 0.3.9 M7 闭环转向状态：按下(hold_dir) → 每帧读 car_x → 到位/超时 → 松开；松手 0.1s 内不再发
        self._steering: str | None = None          # 当前按住的方向（'left' / 'right'）
        self._steer_started_mono: float = 0.0
        self._steer_released_mono: float = -1e9
        self._steer_start_lane: float = 0.0
        self._steer_target_lane: float = 0.0
        self._steer_dir: int = 0                   # 当前转向符号：+1 右 / -1 左（M7 单向到位判定用）
        self._last_released_dir: int = 0           # 0.3.9 M31：最近一次松手时的转向符号（反向锁定用）
        self._steer_start_car_x: float = 0.0
        self._steer_warned: bool = False
        self._last_anchor_ok: bool = False        # 0.3.9 M19：最近一帧车锚是否有效（闭环松手定时器读）
        self._anchor_lost_since: float | None = None  # 0.3.17 M48：连续丢锚起点（主循环每帧更新）
        self._last_release_against: bool = False  # 0.3.17 M47：最近松手时是否处于反向滑行
        self._steer_against_logged: bool = False  # 0.3.17 M46：本次按住已记录「反向滑行不延长」
        self._m47_last_log_mono: float = -1e9
        self._m49_shadow: Mach25Action | None = None
        self._m49_last_key: tuple | None = None
        self._m49_last_log_mono: float = -1e9
        # 0.3.9 M20：本局诊断环形缓冲（每帧车道/车锚/全部锥/道具/动作），结束时落盘 mach25_ring_*.json
        self._ring: list[dict] = []
        self._ring_dumped: bool = False
        self._race_ready_at: float = 0.0
        # 0.3.9 M13：独立定时松手（主循环被 OCR 阻塞时也能按满 hold_s 就松手）+ 代次号防重复松手
        # 0.3.9 M19：定时器改为「按满 hold_s 后每 ~30ms 查实测车道到位，到位即松，max_s 兜底超时」
        self._steer_lock = threading.RLock()
        self._steer_token: int = 0
        self._steer_timer: threading.Timer | None = None
        self._timer_released: tuple[str, float, int, str] | None = None   # 定时器已松手待主线程补日志 (方向, 按住秒, 符号, 原因)
        self._last_edge_skip_at: float = -1e9
        self._anchor_fallback_frames: int = 0
        self._res_checked: bool = False
        # 0.3.9 M24：HUD/结算 OCR 后台线程 —— 旧版同步 OCR 每 0.8~1.0s 阻塞主循环 0.18~0.37s
        # （20:30 局 ring 实证 20.45→20.82 间隔 367ms，期间锥已贴脸却无帧可看/无决策）。主循环只提交
        # 截图与读取结果，期间照常做视觉/策略/松手判定；`_ocr_busy` 保证同类任务不重复排队。
        self._ocr_cond = threading.Condition()
        self._ocr_jobs: list[tuple[str, Any, float, int, int]] = []
        self._ocr_busy: set[str] = set()
        self._ocr_results: list[tuple[str, float, Any]] = []
        self._ocr_thread: threading.Thread | None = None
        self._ocr_stop: bool = True
        self._anchor_recover_streak: int = 0

        self._last_hud_at: float = -1e9
        self._time_left: float | None = None
        self._speed_kmh: int | None = None
        self._speed_kmh_at: float = -1e9      # 上一次成功读到速度的时刻（读数过期即视为 OCR 失败 → 不判无敌）
        self._score: int = 0
        # 从道具驶过车头（y 接近底部且同车道）粗略估计车速与时钟计数，供多步策略运营使用
        self._speed_est: float = 1.0
        self._speed_until: float = 0.0
        self._clocks_collected: int = 0
        self._last_pickup_at: dict[str, float] = {}
        self._invincible: bool = False

        self._prev_gray: np.ndarray | None = None
        self._static_since: float = 0.0
        self._last_end_ocr_at: float = -1e9
        self._end_hits: int = 0
        self._debug_saved: bool = False
        self._finished: bool = False
        # 诊断：旧版全程零日志，无法区分「没识别到锥」和「识别到但没发键」，真机表现为小车不动
        self._frames_total: int = 0
        self._last_diag_at: float = 0.0
        self._last_steer_reason: str = ''
        self._nohazard_since: float = 0.0
        self._nohazard_saved: bool = False
        # 开局门禁：只有确认「比赛已开始」（倒计时/KM/H HUD 出现）之后才允许发方向键。
        # 真机事故：还停在选车界面时就开始空转，左右键把车一辆辆换过去，日志里看到一堆假锥。
        self._race_ready: bool = False
        self._last_gate_ocr_at: float = -1e9
        self._last_confirm_at: float = -1e9

    # ------------------------------------------------------------ 主循环
    @operation_node(name='游玩中', is_start_node=True, mute=True, screenshot_before_round=False)
    def play_loop(self) -> OperationRoundResult:
        if self.round_started_at <= 0:
            self.start_clock()
        self.ensure_driver()

        loop_mono = time.monotonic()
        if self._frame_mono > 0.0:
            dt_loop = loop_mono - self._frame_mono
            if 0.004 <= dt_loop <= 0.5:
                fps = 1.0 / dt_loop
                self._fps_ema = fps if self._fps_ema <= 0 else (0.85 * self._fps_ema + 0.15 * fps)
        self._frame_mono = loop_mono

        t_grab = time.monotonic()
        screen = self.grab()
        self._last_grab_ms = (time.monotonic() - t_grab) * 1000.0
        if screen is None:
            if self.elapsed() > 3.0 and self.frame_reader.fail_count > 20:
                return self._finish(False, 'no_frame', score=self._score)
            return self.tick_wait()

        if not self._debug_saved and bool(getattr(self.config, 'debug_save_frames', False)):
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'mach25_start')

        now = time.time()
        # M65：长抓屏 = 游戏整帧卡住（12-23 09:28 ring 抓屏 797ms，期间锥几乎不动，恢复后锚点/速度全失真）
        long_grab = self._last_grab_ms > float(palette.MACH25_LONG_GRAB_MS)
        if long_grab:
            self._long_grab_count += 1
            self._max_grab_ms = max(self._max_grab_ms, self._last_grab_ms)
            self._reset_motion_samples_for_stall()
            mono_lg = time.monotonic()
            if mono_lg - self._last_long_grab_log_mono >= 0.5:
                self._last_long_grab_log_mono = mono_lg
                log.warning('25马赫：长抓屏 %.0fms（>%.0fms）——本帧跳过节流决策并清空速度/锥速样本，等待车锚重确认',
                            self._last_grab_ms, float(palette.MACH25_LONG_GRAB_MS))

        # 说明：25马赫的选车切换/未解锁车辆过滤已在进入流程（EnterArcadeGameOperation）
        # 的准备页处理；对局内绝不能再按方向键（否则会操控赛车乱变道）。
        if not self._race_ready:
            gate = self._gate(screen, now)
            if gate == 'abort':
                return self._finish(False, 'not_started', score=self._score)
            if gate == 'wait':
                return self.tick_wait()

        # 0.3.9 M24：先消费后台 OCR 结果（HUD 分数/速度/倒计时、结算面板两次命中）
        drained = self._drain_ocr_results(now, screen)
        if drained is not None:
            return drained

        # 0.3.9 M14/M24：打方向窗口（按住中 / 刚松手 0.12s 内）不提交新 OCR；OCR 本身在后台线程执行，
        # 主循环不再被同步 OCR 阻塞（旧版每 0.8~1.0s 卡 0.18~0.37s）。推迟不丢数据：`_last_hud_at` 不前移。
        defer_ocr = self._ocr_deferred()
        if ((not defer_ocr) and (now - self._last_hud_at >= _HUD_INTERVAL_S)
                and (not self._ocr_busy_kind('hud'))):
            self._last_hud_at = now
            self._submit_ocr('hud', screen, now)

        # 0.3.9 M26：视觉层已改为绝对车道（固定屏幕中心换算），不再在 analyze 后按车道差平移锥/道具
        t_vision = time.monotonic()
        raw = self.vision.analyze(screen, lane=self._lane)
        self._last_vision_ms = (time.monotonic() - t_vision) * 1000.0
        self._frames_total += 1
        if not self._res_checked:
            self._res_checked = True
            self._check_resolution(screen)
        if not raw.ok:
            if self._frames_total in (1, 30) or self._frames_total % 300 == 0:
                log.warning('25马赫：视觉解析失败（第 %d 帧，画面 %dx%d）', self._frames_total,
                            screen.shape[1], screen.shape[0])
        # 0.3.9 M7/M8：self._lane 只由本帧实测 car_x 换算；锚点 fallback → 保持上次实测值
        self._update_lane_from_anchor(raw)
        self._observe_pickups(raw, now)
        self._update_motion_estimates(raw, loop_mono)
        self._enrich_hazard_distances(raw, loop_mono)
        # 0.3.22 M70：记录当前车道近锥最小 TTC（有效 y≥0.50 且在车走廊半宽内），供转向按住保护使用
        try:
            near = [z for z in raw.hazards
                    if abs(float(z.lane) - float(self._lane)) <= float(palette.MACH25_SAFETY_LANE_HALF)
                    and max(float(z.y), float(getattr(z, 'y_est', 0.0) or 0.0)) >= 0.50]
            if near:
                nearest = min(near, key=lambda z: hazard_ttc(z, self._hazard_y_rate))
                self._near_cone_ttc = hazard_ttc(nearest, self._hazard_y_rate)
                self._near_cone_offset = float(nearest.lane) - float(self._lane)
            else:
                self._near_cone_ttc = 99.0
                self._near_cone_offset = 0.0
        except Exception:
            self._near_cone_ttc = 99.0
            self._near_cone_offset = 0.0
        # M96：记录贴脸近锥最大 y（车走廊内），供 _apply_steer 强制最小清锥位移
        self._near_cone_emergency_y = 0.0
        for _z in raw.hazards:
            _ey = hazard_effective_y(_z)
            if (abs(float(_z.lane) - float(self._lane)) <= float(M96_NEAR_CONE_HALF)
                    and float(M96_LONG_BLIND_NEAR_Y) <= _ey <= 0.96):
                self._near_cone_emergency_y = max(self._near_cone_emergency_y, float(_ey))

        # M2：无敌 = 紫屏（中心主色紫）+ 速度 OCR≈598 双条件；速度没读到（None）/ 读数已过期一律不判无敌
        speed_fresh = (self._speed_kmh is not None
                       and (now - self._speed_kmh_at) <= _HUD_INTERVAL_S * 2.6)
        invincible = bool(raw.purple_screen and speed_fresh
                          and abs(int(self._speed_kmh) - int(palette.MACH25_INV_SPEED_KMH))
                          <= int(palette.MACH25_INV_SPEED_TOL))
        if invincible != self._invincible:
            self._invincible = invincible
            if invincible:
                self._clocks_collected = 0
                self._speed_hist.clear()
                self._accel_phase = False
                self._blind_long_dodge_active = False
                self._blind_long_dodge_used = False
            else:
                # M96：紫屏退出后短窗口加速重捕获（长失锚用 2 帧一致，不必等满 3 帧）
                self._post_purple_until = loop_mono + 0.8
                self._blind_long_dodge_active = False
                self._blind_long_dodge_used = False
            log.info('25马赫：%s无敌（紫屏=%s 速度=%s KM/H，车锚=%.3f）',
                     '进入' if invincible else '退出', raw.purple_screen, self._speed_kmh, raw.car_x)
        self._update_accel_state(loop_mono, invincible)

        prev_target = (self._lane_target
                       if (self._lane_target is not None and loop_mono < self._lane_target_until) else None)
        state = Mach25State(
            lane=self._lane,
            hazards=raw.hazards,
            items=raw.items,
            invincible=invincible,
            time_left=self._time_left,
            score=self._score,
            lane_count=self.lane_count,
            frame_id=raw.frame_id,
            speed=self._speed_est,
            clocks_collected=self._clocks_collected,
            lane_vel=self._lane_vel,
            target_lane=prev_target,
            rung_ok=bool(self._rung_diag.get('ok', False)),
            rung_conf=float(self._rung_diag.get('conf', 0.0)),
        )
        # 0.3.24 M76–M78：横格优先简化控制器作为主决策（避让第一）。
        # 0.3.25 M83：简单规则「无安全车道」时也自己选最不坏邻道，不再交旧 plan_lane 写目标/控制按键；
        # plan_lane 仅保留 brain 侧函数与单测/诊断，不接入主循环控制。
        rung_action = (self.brain.rung_priority_action(
            state, now=loop_mono, y_rate=self._hazard_y_rate,
            rung_ok=state.rung_ok, rung_conf=state.rung_conf) if self._m3_enabled else None)
        plan = None
        if rung_action is not None:
            action = self._rung_action_to_control(rung_action, raw)
        else:
            plan = None
            action = self.brain.decide(state)
        plan_active = bool(plan is not None and plan.reason.startswith('lane_plan'))
        # 0.3.19 M52：目标锁存 0.22s（硬否决立即解锁）+ 位置/速度闭环 + 主动反打刹车
        try:
            latch_s = float(palette.MACH25_TARGET_LATCH_S)
        except Exception:
            latch_s = 0.22
        if plan_active and plan is not None and plan.target_lane is not None:
            proposed = clamp(float(plan.target_lane), self._steer_lo, self._steer_hi)
            # M64：目标刚设定 <0.45s 内禁止 ≥1.5 道大跨度翻转（除非旧目标被锥硬否决）
            flip_lock = float(getattr(palette, 'MACH25_TARGET_FLIP_LOCK_S', 0.45))
            if (self._lane_target is not None and abs(proposed - float(self._lane_target)) >= 1.5
                    and loop_mono - self._lane_target_set_mono < flip_lock
                    and not self._target_hard_vetoed(float(self._lane_target), raw.hazards)):
                proposed = float(self._lane_target)
            if prev_target is not None and abs(proposed - prev_target) > 0.12:
                # 0.3.23 M71：旧目标只在「未来 1.0s 无锥」且可达时才允许覆盖新规划；
                # 旧版只查 ttc≤0.55 的近锥，0.6~1.0s 的锥仍会强行回旧目标并漏掉新规划的安全出口。
                if (Mach25Brain.target_lane_clear_horizon(
                        prev_target, raw.hazards, self._hazard_y_rate,
                        horizon=float(getattr(palette, 'MACH25_TARGET_CLEAR_HORIZON_S', 1.0)))
                        and abs(prev_target - self._lane) >= 0.15):
                    proposed = float(prev_target)
                    plan = Mach25Action(1 if proposed > self._lane else -1, 'lane_plan', round(proposed, 2))
            if self._lane_target is None or loop_mono >= self._lane_target_until \
                    or abs(proposed - float(self._lane_target)) > 0.12:
                self._lane_target = float(proposed)
                self._lane_target_until = loop_mono + latch_s
                self._lane_target_set_mono = loop_mono
            else:
                self._lane_target = float(prev_target) if prev_target is not None else float(proposed)
            tgt = float(self._lane_target)
            ctrl = lateral_control_steer(
                self._lane, self._lane_vel, tgt, self._steer_lo, self._steer_hi,
                coast_tau=float(palette.MACH25_STEER_COAST_TAU_S),
                deadband=float(palette.MACH25_STEER_CONTROL_DEADBAND),
                overshoot_margin=float(palette.MACH25_STEER_BRAKE_OVERSHOOT))
            if ctrl == 0:
                action = Mach25Action(0, 'lane_plan_keep', round(tgt, 2))
            elif (tgt - self._lane) * ctrl < 0.0:
                # 反打刹车：到位目标取当前车道内侧 0.30 道（避免 steer_step_target 当前格直接 return）
                brake_t = clamp(self._lane + ctrl * 0.30, self._steer_lo, self._steer_hi)
                action = Mach25Action(ctrl, 'lane_plan_brake', round(brake_t, 2))
            else:
                action = Mach25Action(ctrl, 'lane_plan_ctrl', round(tgt, 2))
        else:
            if not plan_active:
                self._lane_target = None
                self._lane_target_until = 0.0
        plan_active = bool(action.reason.startswith('lane_plan'))
        rung_active = bool(action.reason.startswith('rung_'))
        anchor_blind = self._anchor_blind()
        self._blind_dodge_request = False
        if anchor_blind:
            # M79：短失锚（≤0.35s、且不在 M75 重捕获确认期）若最后有效车道仍被锥威胁，
            # 按最后有效车道做一次横格保命避让；长失锚/重捕获待确认仍盲态不动（M62/M75）。
            short_action = self._short_blind_dodge_action(raw) if self._m3_enabled else None
            long_action = None
            if (short_action is None and not self._blind_long_dodge_used
                    and self._steering is None and self._m3_enabled and not invincible):
                long_action = self._long_blind_near_cone_action(raw)
            if short_action is not None:
                self._blind_dodge_request = True
                action = self._rung_action_to_control(short_action, raw)
                rest = action.reason[5:] if action.reason.startswith('rung_') else action.reason
                action = Mach25Action(action.steer, 'rung_blind_' + rest, action.target_lane)
                rung_active = True
                plan_active = False
            elif long_action is not None and self._accel_phase:
                # M96/M98：仅加速段的限时盲避让（≤0.28s，见 _steer_lost_limit_s）；250 普通段保持原盲态不按键
                self._blind_dodge_request = True
                self._blind_long_dodge_active = True
                self._blind_long_dodge_used = True
                action = long_action
                rung_active = True
                plan_active = False
            else:
                # M62：失锚盲态不贴边回收、不按方向键（旧版拿冻结/假锚车道连续 right 到撞墙）
                action = Mach25Action(0, 'anchor_blind_keep', round(self._lane, 2))
                rung_active = False
                plan_active = False
        if action.reason.endswith('_brake_suppress') and self._steering is not None:
            # 主循环无 lane_plan 时也确保 M90 禁止朝锥侧刹车真正落到“松手滑行”，而不是继续保持旧刹车键
            self._release_steer('M90 禁朝锥侧刹车', raw)
        if action.reason.endswith('_brake_redirect') and self._steering is not None and action.steer != 0:
            # 0.3.30 M101：禁刹改为朝净空侧转向时，若正按着相反方向键，立即松手让下一帧按净空方向
            cur_dir = 1 if self._steering == 'right' else -1
            if cur_dir == -int(action.steer):
                self._release_steer('M101 禁刹重定向', raw)
        slo_rec, shi_rec = self._dynamic_safe_bounds()
        if (not plan_active) and (not rung_active) and (not anchor_blind) and (
                self._lane > shi_rec + 0.05
                or self._lane < slo_rec - 0.05):
            # 0.3.15 M45 / 0.3.28 M94：按动态可达范围回收（未压边时=原安全中心范围）
            recover_target = shi_rec if self._lane > shi_rec else slo_rec
            recover_dir = -1 if self._lane > shi_rec else 1
            action = Mach25Action(recover_dir, 'edge_recover', float(recover_target))
        elif action.steer != 0 and (not plan_active) and (not rung_active):
            # 0.3.9 M31：主动换道（brain 的 switch/dodge/为道具变道）安全闸：
            # ① 车必须已停稳在车道中心附近（避免惯性滑行中叠按跨 2~3 道）；② 横移走廊与目标车道
            # y≥0.35 无锥（22:48 局就是脑为道具把车切进 -1 道 y=.54 的锥）；不满足就原地保持。
            if not self._proactive_switch_allowed(raw, action):
                action = Mach25Action(0, 'hold_unsafe_switch', action.target_lane)
        # 0.3.28 M96 / 0.3.29 M98：重捕获/贴脸近锥（y≥0.65 且横向重叠）覆盖为最小清锥位移，至少让出 0.55 道；
        # M98：只在加速段启用，250/普通段完全交回 M76/M83/M90/M91 原逻辑（M96 曾破坏加速前基线）
        if (not anchor_blind and not invincible and self._m3_enabled and not long_grab
                and self._accel_phase):
            # 0.3.30 M104：加速段提前触发——y≥0.52 且预测 TTC 内横向重叠/横速正朝锥侧，仍走 M99 同侧清锥线；
            # 250 普通段不启用（M98 保持原基线）。
            early_hz = m104_early_trigger_hazards(
                self._lane, self._lane_vel, raw.hazards, y_rate=self._hazard_y_rate)
            esc = None
            if early_hz:
                esc = m96_near_cone_escape_target(
                    self._lane, early_hz, *self._dynamic_safe_bounds(),
                    clear=0.75, near_y=float(M104_EARLY_Y))
            if esc is None:
                esc = m96_near_cone_escape_target(
                    self._lane, raw.hazards, *self._dynamic_safe_bounds(), clear=0.75)
            if esc is not None:
                e_dir, e_tgt, e_y = esc
                action = Mach25Action(int(e_dir), 'rung_dodge_m96_near', float(e_tgt))
                rung_active = True
                plan_active = False
                if loop_mono - float(getattr(self, '_m96_last_log_mono', 0.0)) >= 0.5:
                    self._m96_last_log_mono = loop_mono
                    log.info('25马赫：M96 贴脸近锥紧急清锥 %s → 目标车道 %.2f（近锥 y=%.2f，实测车道 %.2f）',
                             'left' if e_dir < 0 else 'right', e_tgt, e_y, self._lane)
        # 0.3.9 M21/M38：防守规划/回正/贴脸锥允许覆盖松手冷却，避免冷却期看着车撞锥。
        urgent = (action.reason.startswith('lane_plan')
                  or action.reason.startswith('rung_dodge')
                  or action.reason.startswith('rung_no_safe')
                  or action.reason.startswith('rung_blind_dodge')
                  or action.reason == 'edge_recover'
                  or (action.steer != 0
                      and Mach25Brain.threat_at(int(round(clamp(self._lane, self._steer_lo, self._steer_hi))),
                                                raw.hazards) >= 0.55))
        if long_grab:
            # M65：长抓屏帧不决策；若正在按住则立即松开，避免恢复后继续压键过冲
            action = Mach25Action(0, 'long_grab_skip', round(self._lane, 2))
            urgent = False
            if self._steering is not None:
                self._release_steer('长抓屏', raw)
        self._poll_steer(raw)                 # 先看正在按住的方向是否到位/超时 → 松手
        if not long_grab:
            self._apply_steer(action.steer, raw, target_lane=action.target_lane, urgent=urgent,
                              brake=action.reason.endswith('_brake'),
                              commit_rung=action.reason.startswith(
                                  ('rung_dodge', 'rung_no_safe', 'rung_preempt')))
        # 0.3.17 M49：轨迹选道只做 shadow 日志/ring，不接入控制（先收集 1~2 局数据再决定）
        self._m49_shadow = (self.brain.trajectory_recommend(state, y_rate=self._hazard_y_rate)
                            if self._m3_enabled and not invincible and not long_grab and not anchor_blind else None)
        self._log_m49_shadow(action, self._m49_shadow, now)
        self._diagnose(screen, raw, action, now, invincible)
        self._record_ring(raw, action, now, invincible)

        # M5/M24：结算面板 OCR 也走后台线程（每 0.8s 提交一次，结果在 _drain_ocr_results 里消费，
        # 连续 2 次命中 END_WORDS 才判结束），不再同步阻塞主循环
        if ((not defer_ocr)
                and now - self._last_end_ocr_at >= _END_OCR_INTERVAL_S
                and (not self._ocr_busy_kind('end'))):
            self._last_end_ocr_at = now
            self._submit_ocr('end', screen, now)

        if self.timed_out():
            self._dump_ring(time.time())
            return self._finish(True, 'timeout', score=self._score)
        return self.tick_wait()

    # ------------------------------------------------------------ 结算面板
    def _apply_end_words(self, words: list[tuple[str, float, float]], screen: Any,
                         now: float | None = None) -> OperationRoundResult | None:
        """0.3.9 M9/M24：消费一次结算面板 OCR 词表（同步/后台线程结果共用）；连续 2 次命中才结束。"""
        hits = [t for t, _, _ in words if any(kw in t for kw in END_WORDS)]
        if not hits:
            self._end_hits = 0
            return None
        self._end_hits += 1
        if self._end_hits < _END_HITS_REQUIRED:
            return None
        # 0.3.9 M9：只取「本轮得分」（旧版取 max，把「最高得分 32160」当成本局得分）；取不到再回落 HUD 实时分
        picked = self._extract_score(words)
        score = picked if picked > 0 else self._score
        save_debug_frame(self.ctx, screen, 'mach25_end')
        log.info('25马赫：识别到结算画面（%s），本局结束；本轮得分 %d（HUD 实时分 %d）',
                 '／'.join(hits)[:60], score, self._score)
        self._dump_ring(time.time() if now is None else now)
        return self._finish(True, 'ended', score=score)

    def _check_end_panel(self, screen: Any) -> OperationRoundResult | None:
        """同步版结算面板检查（单测/兜底用；对局主循环走后台 OCR `_submit_ocr('end', ...)`）。"""
        h, w = screen.shape[:2]
        try:
            words = ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _END_PANEL_ROI))
        except Exception:
            return None
        return self._apply_end_words(words, screen, time.time())

    # ------------------------------------------------------------ 异步 OCR 后台线程（M24）
    def _finish(self, ok: bool, reason: str, score: int | None = None) -> OperationRoundResult:
        """统一收口：停掉 OCR 后台线程（最多等 1s 让在途 OCR 结束，避免与下一局门禁同步 OCR 并发）。"""
        self._stop_ocr_worker()
        return self.finish(ok, reason, score=self._score if score is None else score)

    def _ocr_busy_kind(self, kind: str) -> bool:
        with self._ocr_cond:
            return kind in self._ocr_busy

    def _submit_ocr(self, kind: str, screen: Any, now: float) -> None:
        with self._ocr_cond:
            if self._ocr_stop or self._ocr_thread is None or not self._ocr_thread.is_alive():
                self._ocr_stop = False
                self._ocr_thread = threading.Thread(
                    target=self._ocr_worker_loop, name='mach25-ocr', daemon=True)
                self._ocr_thread.start()
            if kind in self._ocr_busy:
                return
            self._ocr_busy.add(kind)
            self._ocr_jobs.append((kind, screen.copy(), now, int(screen.shape[1]), int(screen.shape[0])))
            self._ocr_cond.notify_all()

    def _ocr_worker_loop(self) -> None:
        while True:
            with self._ocr_cond:
                while not self._ocr_jobs and not self._ocr_stop:
                    self._ocr_cond.wait(0.2)
                if not self._ocr_jobs and self._ocr_stop:
                    return
                kind, snap, ts, w, h = self._ocr_jobs.pop(0)
            payload: Any = None
            try:
                if kind == 'hud':
                    payload = (
                        ocr_words_with_pos(self.ctx, snap, self._roi(w, h, _HUD_SCORE_ROI)),
                        ocr_words_with_pos(self.ctx, snap, self._roi(w, h, _HUD_SPEED_ROI)),
                        ocr_words_with_pos(self.ctx, snap, self._roi(w, h, _HUD_TIME_ROI)),
                    )
                else:
                    payload = ocr_words_with_pos(self.ctx, snap, self._roi(w, h, _END_PANEL_ROI))
            except Exception:
                log.error('25马赫：后台 OCR 失败', exc_info=True)
            with self._ocr_cond:
                self._ocr_busy.discard(kind)
                if payload is not None:
                    self._ocr_results.append((kind, ts, payload))
                self._ocr_cond.notify_all()

    def _stop_ocr_worker(self) -> None:
        with self._ocr_cond:
            self._ocr_stop = True
            self._ocr_jobs.clear()
            self._ocr_busy.clear()
            self._ocr_results.clear()
            self._ocr_cond.notify_all()
            thread = self._ocr_thread
            self._ocr_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _drain_ocr_results(self, now: float, screen: Any) -> OperationRoundResult | None:
        with self._ocr_cond:
            results = self._ocr_results[:]
            self._ocr_results.clear()
        for kind, ts, payload in results:
            if kind == 'hud':
                score_words, speed_words, time_words = payload
                self._apply_hud_words(score_words, speed_words, time_words, ts)
                if self._time_left is not None and self._time_left <= 0:
                    self._dump_ring(now)
                    return self._finish(True, 'time_up', score=self._score)
            elif kind == 'end':
                end = self._apply_end_words(payload, screen, now)
                if end is not None:
                    return end
        return None

    @staticmethod
    def _roi(w: int, h: int, rel: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        return int(w * rel[0]), int(h * rel[1]), int(w * rel[2]), int(h * rel[3])

    def _observe_pickups(self, raw: Any, now: float) -> None:
        """道具驶过车头（y≥0.86 且同车道）时估计拾取效果，仅用于策略调权。"""
        try:
            for it in raw.items:
                if float(it.y) < 0.86 or abs(float(it.lane) - self._lane) > 0.65:
                    continue
                last = self._last_pickup_at.get(it.kind, -1e9)
                if now - last < 0.8:
                    continue
                self._last_pickup_at[it.kind] = now
                if it.kind == 'boost':
                    self._speed_est = 1.25
                    self._speed_until = now + 5.0
                elif it.kind in ('slow', 'slow_sign'):
                    self._speed_est = 0.85
                    self._speed_until = now + 3.5
                elif it.kind == 'clock':
                    self._clocks_collected = (self._clocks_collected + 1) % 3
        except Exception:
            pass
        if now > self._speed_until:
            self._speed_est = 1.0

    # ------------------------------------------------------------ 开局门禁
    def _gate(self, screen: Any, now: float) -> str:
        """确认「真的在比赛里」；没确认前不发任何方向键，只在静止画面按确认键。

        返回 'ready'（已进入比赛）/ 'wait'（继续等）/ 'abort'（超时，结束本局）。
        判定依据：顶部中央出现「SS'CC」倒计时，或左上出现「KM/H <速度>」（选车界面这两块都没有数字）。
        """
        if now - self._last_gate_ocr_at >= 0.6:
            self._last_gate_ocr_at = now
            self._update_hud(screen)
        if self._time_left is not None or self._speed_kmh is not None:
            self._race_ready = True
            self._lane = 0.0 if self._lo <= 0 <= self._hi else float(self._lo)
            self._lane_vel = 0.0
            self._lane_vel_fast = 0.0
            self._lane_vel_slow = 0.0
            self._lane_sample_lane = self._lane
            self._lane_sample_mono = 0.0
            self._static_since = 0.0
            self._race_ready_at = now
            self._last_anchor_ok = False
            self._ring = []
            self._ring_dumped = False
            self._near_cone_ttc = 99.0
            self._near_cone_offset = 0.0
            self._steer_near_cone_guard = False
            self._rung_diag = {}
            self._haz_tracks = []
            log.info('25马赫：确认进入比赛（剩余时间 %s，速度 %s KM/H），车道重置为 %d；M3 换道决策=%s；代码戳=%s',
                     self._time_left, self._speed_kmh, round(self._lane),
                     '开' if self._m3_enabled else '关（配置关闭：本局只做门禁+结算）', SOURCE_STAMP)
            if bool(getattr(self.config, 'debug_save_frames', False)):
                save_debug_frame(self.ctx, screen, 'mach25_race')
            return 'ready'

        # 兜底：倒计时 OCR 没读到，但画面已经在滚动且能识别到尖锥 —— 这就是比赛画面。
        # （选车页是纯静止的，绝不会滚动；否则一旦本机 HUD 字体对不上就会白白 abort）
        if self.elapsed() >= 2.5 and not self._check_static(screen, now):
            probe = self.vision.analyze(screen, lane=self._lane)
            if probe.ok and len(probe.hazards) >= 1:
                self._race_ready = True
                self._lane = 0.0 if self._lo <= 0 <= self._hi else float(self._lo)
                self._lane_vel = 0.0
                self._lane_vel_fast = 0.0
                self._lane_vel_slow = 0.0
                self._lane_sample_lane = self._lane
                self._lane_sample_mono = 0.0
                self._static_since = 0.0
                self._race_ready_at = now
                self._last_anchor_ok = False
                self._ring = []
                self._ring_dumped = False
                self._near_cone_ttc = 99.0
                self._near_cone_offset = 0.0
                self._steer_near_cone_guard = False
                self._rung_diag = {}
                self._haz_tracks = []
                log.info('25马赫：未读到 HUD，但画面滚动且识别到 %d 个尖锥 → 判定已进入比赛（M3=%s）',
                         len(probe.hazards), '开' if self._m3_enabled else '关')
                if bool(getattr(self.config, 'debug_save_frames', False)):
                    save_debug_frame(self.ctx, screen, 'mach25_race')
                return 'ready'

        if self.elapsed() >= float(palette.MACH25_GATE_TIMEOUT_S):
            log.warning('25马赫：%.0fs 内没有确认到比赛画面（无倒计时/无 KM/H），退出本局。'
                        '常见原因：还停在选车界面、确认键不是 J，或分辨率变化导致 HUD 区域对不上',
                        self.elapsed())
            return 'abort'

        # 选车/准备画面是静止的：按确认键（J）推进。若已在比赛，画面一直在滚动，不会走到这里。
        if self._check_static(screen, now) and now - self._last_confirm_at >= 1.2:
            self._last_confirm_at = now
            key = str(getattr(self.config, 'key_attack', 'j') or 'j')
            try:
                self.driver.tap(key)
                log.info('25马赫：画面静止（疑似选车/准备页），按确认键 %s 推进', key)
            except Exception:
                log.error('25马赫：按确认键失败', exc_info=True)
        return 'wait'

    # ------------------------------------------------------------ 保命闪避
    def _safety_steer(self, raw: Any, invincible: bool = False) -> int:
        """0.3.9 M31：走廊感知保命闪避 + 反向锁定（防左右秋千/惯性叠加）。

        - 纯选方向逻辑在 Mach25Brain.safety_dodge_steer（检查横移走廊，不会往相邻锥道/穿锥方向打）；
        - 刚松手 MACH25_STEER_REVERSE_LOCK_S 内禁止朝反方向重按（除非当前车道真锥已 y≥0.78 马上撞）；
        - 正在按住方向键期间不发新方向（由 _poll_steer/定时器闭环松手）。
        """
        if invincible:
            return 0
        hazards = list(raw.hazards)
        steer = Mach25Brain.safety_dodge_steer(self._lane, hazards, self._lo, self._hi)
        if steer == 0:
            return 0
        if self._steering is not None:
            return 0
        now = time.monotonic()
        since_release = now - self._steer_released_mono
        if (self._last_released_dir != 0 and steer == -self._last_released_dir
                and since_release < float(palette.MACH25_STEER_REVERSE_LOCK_S)):
            cur_t = max((float(h.y) for h in hazards
                         if abs(float(h.lane) - self._lane) < float(palette.MACH25_SAFETY_LANE_HALF)),
                        default=0.0)
            if cur_t < float(palette.MACH25_SAFETY_REVERSE_OVERRIDE_Y):
                return 0
        return steer

    def _target_hard_vetoed(self, target: float, hazards: list[Any]) -> bool:
        """M52：锁存目标被 ttc≤0.55s 的近锥覆盖 → 立即解锁（不为了迟滞硬守危险目标）。"""
        tgt = float(target)
        for h in list(hazards or []):
            try:
                if abs(float(h.lane) - tgt) < float(PLAN_LANE_HALF):
                    if hazard_ttc(h, self._hazard_y_rate, 0.84) <= float(PLAN_HARD_VETO_S):
                        return True
            except Exception:
                continue
        return False

    def _proactive_switch_allowed(self, raw: Any, action: Any) -> bool:
        """0.3.9 M31：主动换道闸门——车已停稳 + 横移走廊与目标车道近处无锥。"""
        if self._steering is not None:
            return False
        lo, hi = float(self._lo), float(self._hi)
        # 0.3.10 M34：最近合法整数车道判停稳（true lane 2.8 时 round=3 非法，不能当作停稳在 3 道）
        nearest = clamp(float(round(self._lane)), lo, hi)
        if abs(self._lane - nearest) > 0.32:
            return False
        target = (float(action.target_lane) if action.target_lane is not None
                  else round(self._lane) + float(action.steer))
        target = clamp(target, lo, hi)
        if abs(target - self._lane) < 1e-6:
            return False
        return Mach25Brain.switch_path_safe(self._lane, target, list(raw.hazards))

    # ------------------------------------------------------------ 诊断
    def _log_m49_shadow(self, action: Mach25Action, shadow: Mach25Action | None, now: float) -> None:
        """0.3.17 M49：仅记录轨迹采样「建议」，不实际执行；推荐与当前计划不同才打日志（防刷屏）。"""
        if shadow is None:
            return
        a_t = None if action.target_lane is None else round(float(action.target_lane), 2)
        s_t = None if shadow.target_lane is None else round(float(shadow.target_lane), 2)
        diff = (int(shadow.steer) != int(action.steer)
                or str(shadow.reason) == 'm49_no_safe'
                or (str(shadow.reason) == 'm49_shadow' and s_t != a_t))
        key = (int(action.steer), a_t, int(shadow.steer), s_t, str(shadow.reason))
        if not diff:
            return
        if key == self._m49_last_key and now - self._m49_last_log_mono < 0.6:
            return
        self._m49_last_key = key
        self._m49_last_log_mono = now
        log.info('25马赫：M49_SHADOW 当前=%s(%+d→%s) 推荐=%s(%+d→%s) 车道=%.2f 横速=%+.2f 锥速=%.2f/s',
                 action.reason, int(action.steer), a_t,
                 shadow.reason, int(shadow.steer), s_t,
                 self._lane, self._lane_vel, self._hazard_y_rate)

    def _diagnose(self, screen: Any, raw: Any, action: Any, now: float, invincible: bool) -> None:
        """可观测性：首帧存图 + 每 2s 一条状态 + 动作变化即时打日志 + 长时间无锥告警。"""
        if not self._debug_saved:
            self._debug_saved = True
            save_debug_frame(self.ctx, screen, 'mach25_start')

        if action.steer != 0 and action.reason != self._last_steer_reason:
            # 0.3.9 M20：动作变化行补打「按 y 由近到远的前 4 个锥」，便于事后还原每次换道时的锥分布
            near_h = sorted(raw.hazards, key=lambda z: float(z.y), reverse=True)[:4]
            hs = ' '.join(f'(车道{float(z.lane):+.1f},y={float(z.y):.2f})' for z in near_h)
            tgt = (float(action.target_lane) if action.target_lane is not None
                   else self._lane + float(action.steer))
            log.info('25马赫：转向 %+d（%s）实测车道 %.2f→目标 %.1f，尖锥 %d 个%s',
                     action.steer, action.reason, self._lane, tgt, len(raw.hazards),
                     f' 近锥=[{hs}]' if hs else '')
        self._last_steer_reason = action.reason if action.steer != 0 else ''

        if not raw.hazards and not raw.purple_screen:
            if self._nohazard_since <= 0:
                self._nohazard_since = now
            elif not self._nohazard_saved and now - self._nohazard_since >= 4.0:
                self._nohazard_saved = True
                # 0.3.9 M20：19:26 局橙色隧道确实没有紫锥（用户附图 250KM/H 段无锥），
                # 不再用 warning 吓人（旧文案读起来像「颜色阈值不匹配」的故障告警）
                log.info('25马赫：连续 %.1fs 画面中无尖锥（可能确实是无锥路段；车道=%d，道具=%d），保存诊断帧 mach25_nohazard',
                         now - self._nohazard_since, round(self._lane), len(raw.items))
                save_debug_frame(self.ctx, screen, 'mach25_nohazard')
        else:
            self._nohazard_since = 0.0

        if now - self._last_diag_at >= 2.0:
            self._last_diag_at = now
            near = max(raw.hazards, key=lambda h: h.y) if raw.hazards else None
            extra = ''
            if near is not None:
                extra = (f' 最近锥=(车道{near.lane:.1f} y={near.y:.2f} '
                         f'横格{getattr(near, "rung_dist", 0.0):.1f} ttc={hazard_ttc(near, self._hazard_y_rate):.2f})')
            extra += (f' 横格尺={"ok" if self._rung_diag.get("ok") else "回退"}'
                      f'({self._rung_diag.get("n", 0)}/{self._rung_diag.get("conf", 0.0):.2f})')
            slow_signs = sum(1 for it in raw.items if getattr(it, 'kind', '') == 'slow_sign')
            log.info('25马赫：状态 车道=%.2f(实测) 尖锥=%d 道具=%d%s 动作=%s%s 车速×%.2f KM/H=%s 车锚=%.3f%s%s M3=%s 帧率=%.1ffps 抓屏=%.0fms 视觉=%.0fms 锥速=%.2f/s',
                     self._lane, len(raw.hazards), len(raw.items), extra,
                     action.reason, f'{action.steer:+d}' if action.steer else '',
                     self._speed_est, self._speed_kmh, raw.car_x,
                     f' 减速牌={slow_signs}' if slow_signs else '',
                     ' 无敌' if invincible else '',
                     '开' if self._m3_enabled else '关',
                     self._fps_ema, self._last_grab_ms, self._last_vision_ms, self._hazard_y_rate)
            # M65：状态行补盲态/推迟/长抓屏计数，便于事后区分“没按”与“按了没生效”
            lost_ms = (0.0 if self._anchor_lost_since is None
                       else max(0.0, time.monotonic() - self._anchor_lost_since) * 1000.0)
            defer_ms = (0.0 if self._ocr_defer_since <= 0
                        else max(0.0, time.monotonic() - self._ocr_defer_since) * 1000.0)
            log.info('25马赫：观测 盲态=%s 失锚=%.0fms OCR推迟=%.0fms 长抓屏=%d次/最大%.0fms 目标=%s',
                     self._anchor_blind(), lost_ms, defer_ms, self._long_grab_count, self._max_grab_ms,
                     '无' if self._lane_target is None else f'{self._lane_target:+.2f}')

    # ------------------------------------------------------------ 诊断环形缓冲（M20）
    def _record_ring(self, raw: Any, action: Any, now: float, invincible: bool) -> None:
        """0.3.9 M20：每帧记录车道/车锚/全部锥/全部道具/动作/按住状态（最近 6s，结束时落盘）。"""
        try:
            rec = {
                't': round(now - self._race_ready_at, 3) if self._race_ready_at > 0 else round(self.elapsed(), 3),
                'lane': round(self._lane, 3),
                'v': round(self._lane_vel, 2),
                'v_fast': round(self._lane_vel_fast, 2),
                'v_slow': round(self._lane_vel_slow, 2),
                'car_x': round(float(raw.car_x), 3),
                'car_y': round(float(getattr(raw, 'car_y', 0.0)), 3),
                'anchor_ok': bool(getattr(raw, 'anchor_ok', False)),
                'inv': bool(invincible),
                'speed': self._speed_kmh,
                'hazards': [[round(float(z.lane), 2), round(float(z.y), 3)] for z in raw.hazards],
                'hz_obs': [[round(float(z.lane), 2), round(float(z.y), 3), round(float(getattr(z, 'h', 0.0)), 3),
                            round(float(getattr(z, 'ttc', 0.0)), 2), round(float(getattr(z, 'y_est', 0.0)), 3),
                            round(float(getattr(z, 'rung_dist', 0.0) or 0.0), 2),
                            round(float(getattr(z, 'rung_ttc', 0.0) or 0.0), 2),
                            int(bool(getattr(z, 'rung_far', False))),
                            int(bool(getattr(z, 'rung_valid', False)))]
                           for z in raw.hazards],
                'rung': dict(self._rung_diag),
                'rung_far': [round(float(z.lane), 2) for z in raw.hazards
                             if getattr(z, 'rung_far', False)],
                'rung_unreliable': [round(float(z.lane), 2) for z in raw.hazards
                                    if getattr(z, 'rung_unreliable', False)],
                'rung_conflict': [round(float(z.lane), 2) for z in raw.hazards
                                  if rung_ttc_conflict(z, self._hazard_y_rate, car_lane=self._lane)],
                'impact': bool(self._impact_this_frame),
                'impact_pending': bool(self._impact_pending is not None
                                       and time.monotonic() <= float(self._impact_pending.get('until', 0.0))),
                'fallback_reason': str(self._rung_diag.get('fallback_reason', '') or ''),
                'steer_hold_ms': (round(max(0.0, time.monotonic() - self._steer_started_mono) * 1000.0, 0)
                                  if self._steering is not None else 0.0),
                'lane_delta': (round(self._lane - float(self._ring[-1].get('lane', self._lane)), 3)
                               if self._ring else 0.0),
                'rungs': [[round(float(it.lane), 2), round(float(it.y), 3),
                           round(float(getattr(it, 'rung_dist', 0.0) or 0.0), 2)] for it in raw.items],
                'k_size': round(self._cone_size_k, 3),
                'cone_y0': round(self._cone_y0, 3),
                'lane_n': len(self._lane_samples),
                'target': None if self._lane_target is None else round(float(self._lane_target), 2),
                'items': [[str(getattr(it, 'kind', '')), round(float(it.lane), 2), round(float(it.y), 3)]
                          for it in raw.items],
                'act': [int(action.steer), str(action.reason),
                        None if action.target_lane is None else round(float(action.target_lane), 2)],
                'steer': self._steering,
                'steer_dir': int(self._steer_dir),
                'steer_from': round(self._steer_start_lane, 2),
                'steer_to': round(self._steer_target_lane, 2),
                'steer_move': round(self._lane - self._steer_start_lane, 3),
                'progress': bool(steer_progress_ready(
                    self._lane, self._steer_start_lane, self._steer_target_lane,
                    self._steer_dir, float(palette.MACH25_STEER_ARRIVE_TOL))) if self._steering else None,
                'fps': round(self._fps_ema, 1),
                'grab_ms': round(self._last_grab_ms, 1),
                'vision_ms': round(self._last_vision_ms, 1),
                'y_rate': round(self._hazard_y_rate, 2),
                'long_grab': bool(self._last_grab_ms > float(palette.MACH25_LONG_GRAB_MS)),
                'blind': bool(self._anchor_blind()),
                'anchor_lost_ms': round((0.0 if self._anchor_lost_since is None
                                         else max(0.0, time.monotonic() - self._anchor_lost_since)) * 1000.0, 0),
                'ocr_defer_ms': round((0.0 if self._ocr_defer_since <= 0
                                       else max(0.0, time.monotonic() - self._ocr_defer_since)) * 1000.0, 0),
                'm49': (None if self._m49_shadow is None else
                        [int(self._m49_shadow.steer), str(self._m49_shadow.reason),
                         None if self._m49_shadow.target_lane is None
                         else round(float(self._m49_shadow.target_lane), 2)]),
            }
            self._ring.append(rec)
            cutoff = rec['t'] - _RING_SECONDS
            drop = 0
            for i, old in enumerate(self._ring):
                if old['t'] >= cutoff:
                    break
                drop = i + 1
            if drop > 0:
                del self._ring[:drop]
            if len(self._ring) > _RING_MAX_RECORDS:
                del self._ring[:len(self._ring) - _RING_MAX_RECORDS]
        except Exception:
            pass  # 诊断缓冲绝不能影响主循环

    def _dump_ring(self, now: float) -> None:
        """0.3.9 M20：结束/结算时把环形缓冲落盘一次（`debug/mach25_ring_*.json`）；同一局最多写一次。"""
        if self._ring_dumped or not self._ring:
            return
        self._ring_dumped = True
        try:
            data_dir = self.ctx.get_plugin_data_dir(const.APP_ID) / const.DEBUG_DIR_NAME
            data_dir.mkdir(parents=True, exist_ok=True)
            file_path = data_dir / f'mach25_ring_{int(time.time() * 1000)}.json'
            payload = {
                'saved_at': round(now - self._race_ready_at, 3) if self._race_ready_at > 0 else round(self.elapsed(), 3),
                'frames': len(self._ring),
                'seconds': _RING_SECONDS,
                'fps_ema': round(self._fps_ema, 1),
                'grab_ms': round(self._last_grab_ms, 1),
                'vision_ms': round(self._last_vision_ms, 1),
                'steer_calibration': list(self._steer_calib),
                'records': self._ring,
            }
            file_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            log.info('25马赫：诊断环形缓冲已落盘 %s（%d 帧 / 最近 %.1fs）', str(file_path), len(self._ring), _RING_SECONDS)
        except Exception:
            log.error('25马赫：诊断环形缓冲落盘失败', exc_info=True)

    # ------------------------------------------------------------ 转向（0.3.9 M7 闭环：按下 → 每帧读 car_x → 到位/超时 → 松手）
    def _check_resolution(self, screen: Any) -> None:
        """0.3.9 M11：车锚阈值基准 1920×1080（_REF_AREA）；非 1080p 时按面积缩放并记一条日志供核对。"""
        h, w = screen.shape[:2]
        lo, hi = car_anchor_px_bounds(w, h)
        if (w, h) == (1920, 1080):
            log.info('25马赫：画面 1920×1080（标定基准分辨率），车锚像素阈值 %d..%d', lo, hi)
            return
        log.info('25马赫：非 1080p 画面 %dx%d → 车锚像素阈值按面积 %dx%d 基准缩放 ×%.3f（%d..%d）',
                 w, h, 1920, 1080, (w * h) / (1920.0 * 1080.0), lo, hi)
        if abs((w / float(h)) - (16.0 / 9.0)) > 0.03:
            log.warning('25马赫：画面宽高比 %dx%d 非 16:9，按 1920×1080 标定的车道透视（K/YH）可能不适用',
                        w, h)

    def _reset_motion_samples_for_stall(self) -> None:
        """M65：长抓屏/整体卡顿后清空横移与锥速样本，避免用跨卡顿两帧算出的假速度。"""
        with self._steer_lock:
            self._lane_samples = []
            self._lane_vel = 0.0
            self._lane_vel_fast = 0.0
            self._lane_vel_slow = 0.0
            self._lane_sample_lane = None
            self._lane_sample_mono = 0.0
        self._haz_rate_prev = []
        self._haz_rate_prev_mono = 0.0
        self._haz_tracks = []

    def _update_motion_estimates(self, raw: Any, now_mono: float) -> None:
        """0.3.10 M38-beta：更新速度比与锥纵向逼近速度（每帧，纯观测，不改控制）。"""
        sr = 1.0
        if self._speed_kmh is not None and abs(int(self._speed_kmh) - int(palette.MACH25_INV_SPEED_KMH)) > 30:
            sr = max(0.75, min(1.45, float(self._speed_kmh) / 249.0))
        elif self._speed_est:
            sr = max(0.80, min(1.30, float(self._speed_est)))
        self._tap_speed_ratio = sr
        hs = [(float(z.lane), float(z.y)) for z in raw.hazards if 0.30 <= float(z.y) <= 0.84]
        dt = now_mono - self._haz_rate_prev_mono if self._haz_rate_prev_mono > 0 else 0.0
        if self._haz_rate_prev and hs and 0.015 <= dt <= 0.25:
            best_rate = 0.0
            for lane, y in hs:
                for pl, py in self._haz_rate_prev:
                    if abs(lane - pl) < 0.45:
                        dy = y - py
                        if 0.02 < dy < 0.25:
                            best_rate = max(best_rate, dy / dt)
            if best_rate > 0.0:
                best_rate = max(0.12, min(1.20, best_rate))
                self._hazard_y_rate = 0.35 * best_rate + 0.65 * self._hazard_y_rate
        self._haz_rate_prev = hs
        self._haz_rate_prev_mono = now_mono

    def _enrich_hazard_distances(self, raw: Any, now_mono: float) -> None:
        """0.3.18 M50 / 0.3.19 M54：给每个锥补 h/w/y_est/ttc（双参数锥尺寸模型 + 逐锥 1/h TTC 回归）。

        - M54：h=K*(y-Y0)（初始 K=0.3288,Y0=0.3605，在线用 (y,h) 样本最小二乘限幅更新）；
        - 逐锥保留最近 4~6 帧 (t,lane,y,h)，用 1/h 对时间线性回归零点得 ttc_size，与 t_y 偏差 ≤30% 才融合，
          否则回退 t_y；TTC 向上跳变每帧最多 +0.15s（向下紧急立即生效）；
        - 尺寸反推 y 与底部 y 偏差 ≤0.16 才融合，防近锥被裁切/粘连。
        """
        hazards = list(getattr(raw, 'hazards', []) or [])
        prev_tracks = list(self._haz_tracks)
        now = float(now_mono)
        new_tracks: list[dict] = []
        out: list[Hazard] = []
        min_h_shape = 0.03
        max_samples = int(getattr(palette, 'MACH25_CONE_SHAPE_SAMPLES_MAX', 120))
        track_n = int(getattr(palette, 'MACH25_CONE_TTC_TRACK_N', 5)) + 1
        rel_tol = float(getattr(palette, 'MACH25_CONE_TTC_REL_TOL', 0.30))
        jump_max = float(getattr(palette, 'MACH25_CONE_TTC_JUMP_MAX_S', 0.15))
        hazard_y_rate = max(0.14, min(1.2, float(self._hazard_y_rate or 0.35)))
        rung_ok = bool(getattr(raw, 'rung_ok', False))
        rung_peaks = list(getattr(raw, 'rung_peaks', []) or [])
        rung_conf = float(getattr(raw, 'rung_conf', 0.0) or 0.0)
        car_y = float(getattr(raw, 'car_y', 0.0) or palette.MACH25_CAR_ROW_Y)
        rung_min_conf = float(getattr(palette, 'MACH25_RUNG_MIN_CONF', 0.45))
        min_ttc = float(getattr(palette, 'MACH25_CONE_TTC_MIN_S', 0.05))
        max_rung = float(getattr(palette, 'MACH25_RUNG_MAX_DIST', 12.0))
        for hz in hazards:
            lane, y = float(hz.lane), float(hz.y)
            hh = float(getattr(hz, 'h', 0.0) or 0.0)
            ww = float(getattr(hz, 'w', 0.0) or 0.0)
            rung_dist = float(getattr(hz, 'rung_dist', 0.0) or 0.0)
            rung_valid = False
            rung_far = False
            if rung_ok and len(rung_peaks) >= 2:
                if rung_dist <= 0.0:
                    try:
                        rung_dist = rung_distance(rung_peaks, hazard_effective_y(hz), car_y)
                    except Exception:
                        rung_dist = 0.0
                if rung_dist >= 0.0:
                    rung_valid = True
            # 0.3.23 M74：>> 横格峰链跳变的异常上界；
            # 0.3.25 M81：横格尺有效时不再清零（清零会让 hazard_lane_rung_distance 回落 y/TTC 兜底，
            # 把 13.42 格远锥误判成 4 格近锥）→ clamp 到 RUNG_MAX_DIST 并标 rung_far，不喂 rung_hist 回归。
            if rung_dist > max_rung:
                if rung_ok and len(rung_peaks) >= 2 and rung_conf >= rung_min_conf:
                    rung_dist = max_rung
                    rung_far = True
                    rung_valid = True
                else:
                    rung_dist = 0.0
                    rung_valid = False
            # 在线双参数标定样本（只用中景、未裁切的锥；近车头/远景噪点剔除）
            if hh >= min_h_shape and 0.40 <= y <= 0.84:
                self._cone_shape_samples.append((y, hh))
                if len(self._cone_shape_samples) > max_samples:
                    del self._cone_shape_samples[:len(self._cone_shape_samples) - max_samples]
                if len(self._cone_shape_samples) >= 8:
                    k_fit, y0_fit = fit_cone_shape(self._cone_shape_samples, self._cone_size_k, self._cone_y0)
                    self._cone_size_k = 0.85 * self._cone_size_k + 0.15 * k_fit
                    self._cone_y0 = 0.85 * self._cone_y0 + 0.15 * y0_fit
            prev = None
            best_d = 1e18
            for tr in prev_tracks:
                dt = now - float(tr['t'])
                if not (0.015 <= dt <= 0.25):
                    continue
                pl = float(tr['lane'])
                py = float(tr['y'])
                if abs(lane - pl) > 0.48:
                    continue
                if py - 0.06 <= y <= py + 0.35:
                    d = abs(lane - pl) * 2.0 + abs(y - py)
                    if d < best_d:
                        best_d = d
                        prev = tr
            hist: list[tuple[float, float, float, float]] = []
            rung_hist: list[tuple[float, float]] = []
            if prev is not None:
                hist = list(prev.get('hist', []))
                rung_hist = list(prev.get('rung_hist', []))
            hist.append((now, lane, y, hh))
            hist = hist[-track_n:]
            # 0.3.26 M86：锥在靠近但横格反而变大/剧烈跳变 → 本帧横格不可信，不喂横格回归
            rung_unreliable = False
            if prev is not None and rung_ok and rung_dist > 0.02 and not rung_far:
                rung_unreliable = rung_approach_unreliable(
                    float(prev.get('rung_dist', 0.0) or 0.0), float(rung_dist),
                    float(prev.get('y', y)), float(y))
            if rung_ok and rung_dist > 0.02 and not rung_far and not rung_unreliable:
                rung_hist.append((now, float(rung_dist)))
                rung_hist = rung_hist[-int(getattr(palette, 'MACH25_RUNG_TRACK_N', 5)):]
            else:
                rung_hist = []
            ttc_rung, rung_rate = (fit_rung_approach(rung_hist)
                                   if not rung_far and not rung_unreliable else (0.0, 0.0))
            y_est = 0.0
            ttc = 0.0
            prev_ttc = float(prev.get('ttc', 0.0) or 0.0) if prev is not None else 0.0
            if prev is not None and hh > 0.0:
                py = float(prev['y'])
                ph = float(prev['h'])
                pt = float(prev['t'])
                dt = max(0.015, now - pt)
                # M54：TTC 用平滑后的全局纵向逼近速度（单帧 dy 噪声大，局部 rate 会把 0.3s 误估成 0.6s）
                rate_ttc = max(0.14, min(1.2, float(self._hazard_y_rate or 0.35)))
                y_est_f, ttc_f, y_size = fuse_cone_observation(
                    y, hh, py, ph if ph > 0 else None, dt, rate_ttc,
                    self._cone_size_k, 0.84, y0=self._cone_y0)
                if y_size > 0.0:
                    y_est = y_est_f
                    ttc = ttc_f
                    t_y = max(0.0, (0.84 - y_est) / rate_ttc)
                    ttc_size = estimate_cone_ttc_from_track(
                        [(h_t, h_y, h_h) for (h_t, _h_l, h_y, h_h) in hist],
                        self._cone_size_k, self._cone_y0)
                    if ttc_size > 0.0:
                        if abs(ttc_size - t_y) <= rel_tol * max(t_y, 0.10):
                            ttc = 0.5 * t_y + 0.5 * ttc_size
                        else:
                            ttc = t_y
                    if prev_ttc > 0.0 and ttc > prev_ttc + jump_max:
                        ttc = prev_ttc + jump_max
                    ttc = max(float(palette.MACH25_CONE_TTC_MIN_S),
                              min(float(palette.MACH25_CONE_TTC_MAX_S), ttc))
            # 0.3.22 M67：横格 TTC 融合——横格尺置信足够且横格序列拟合成功时，以横格几何为主；
            # 与尺寸/旧 TTC 偏差 ≤40% 做 0.65/0.35 加权，偏差大只保留横格结果（旧模型在弯道/近车会偏晚）。
            ttc_final = ttc
            if ttc_rung > 0.0 and rung_ok and rung_conf >= rung_min_conf:
                ttc_final = fuse_rung_ttc(ttc, ttc_rung, rung_dist, rung_ok, rung_conf, rung_min_conf)
                if prev_ttc > 0.0 and ttc_final > prev_ttc + jump_max:
                    ttc_final = prev_ttc + jump_max
                ttc_final = max(min_ttc, min(float(palette.MACH25_CONE_TTC_MAX_S), ttc_final))
            out.append(Hazard(lane=hz.lane, y=hz.y, kind=hz.kind, h=hh, w=ww, y_est=y_est,
                              ttc=ttc_final, rung_dist=rung_dist, rung_ttc=ttc_rung,
                              rung_valid=rung_valid, rung_far=rung_far,
                              rung_unreliable=rung_unreliable))
            new_tracks.append({'lane': lane, 'y': y, 'h': hh, 'w': ww, 't': now,
                               'hist': hist, 'ttc': ttc_final, 'rung_hist': rung_hist,
                               'rung_dist': rung_dist, 'rung_ttc': ttc_rung,
                               'rung_valid': rung_valid, 'rung_far': rung_far,
                               'rung_unreliable': rung_unreliable})
        self._haz_tracks = new_tracks
        self._rung_diag = {
            'ok': rung_ok, 'n': len(rung_peaks), 'conf': round(rung_conf, 2),
            'fallback': '' if rung_ok else ('no_peaks' if not rung_peaks else 'low_conf'),
            'far': sum(1 for z in out if getattr(z, 'rung_far', False)),
            'fallback_reason': ('' if rung_ok else ('no_peaks' if not rung_peaks else 'low_conf')),
            'car_y': round(car_y, 3),
            'peaks': [round(float(p), 3) for p in rung_peaks],
        }
        try:
            raw.hazards = out
        except Exception:
            pass

    def _update_lane_from_anchor(self, raw: Any) -> None:
        """0.3.9 M7/M8 / 0.3.19 M51 / 0.3.21 M62：self._lane 只由实测车锚 car_x 换算。

        M62：① abs(raw_measured) 超过护栏直接视作丢锚（旧版 clamp 到 ±3.2 产生 36.5 后假锚撞墙）；
        ② 连续丢锚 ≥0.12s 后重新捕获需连续 3 帧自洽（差 ≤0.30 道）才接受，并清空速度样本。
        """
        anchor_ok = bool(getattr(raw, 'anchor_ok', False))
        self._last_anchor_ok = anchor_ok
        now_mono = time.monotonic()
        self._impact_this_frame = False
        self._m92_check_impact_pending(raw, anchor_ok, now_mono)
        if not anchor_ok:
            if self._anchor_lost_since is None:
                self._anchor_lost_since = now_mono
            self._anchor_recover_streak = 0
            self._anchor_recover_last = None
            self._anchor_fallback_frames += 1
            return
        raw_measured = lane_from_car_x(float(raw.car_x), float(getattr(raw, 'car_y', 0.0)) or None)
        guard = float(getattr(palette, 'MACH25_LANE_ANCHOR_GUARD', 3.2))
        if abs(raw_measured) > guard + 0.05:
            self._last_anchor_ok = False
            if self._anchor_lost_since is None:
                self._anchor_lost_since = now_mono
            self._anchor_recover_streak = 0
            self._anchor_recover_last = None
            self._anchor_fallback_frames += 1
            return
        measured = clamp(raw_measured, -guard, guard)
        lost_since = self._anchor_lost_since
        need = anchor_recovery_required(
            lost_since, now_mono, float(palette.MACH25_ANCHOR_LOST_RELEASE_S),
            int(palette.MACH25_ANCHOR_RECOVER_STREAK) if now_mono >= self._post_purple_until else 2,
            int(getattr(palette, 'MACH25_ANCHOR_RECOVER_SHORT_STREAK', 2)))
        if need > 0:
            tol = float(palette.MACH25_ANCHOR_RECOVER_TOL)
            if self._anchor_recover_last is not None and abs(measured - self._anchor_recover_last) <= tol:
                self._anchor_recover_streak += 1
            else:
                self._anchor_recover_streak = 1
            self._anchor_recover_last = measured
            if self._anchor_recover_streak < need:
                self._last_anchor_ok = False
                self._anchor_fallback_frames += 1
                return
            # 重捕获成功：连续自洽已满足，清空旧速度样本重新起步
            self._anchor_recover_streak = 0
            self._anchor_recover_last = None
            with self._steer_lock:
                self._lane_samples = []
                self._lane_vel = 0.0
                self._lane_vel_fast = 0.0
                self._lane_vel_slow = 0.0
                self._lane_sample_lane = None
                self._lane_sample_mono = 0.0
        else:
            self._anchor_recover_streak = 0
            self._anchor_recover_last = None
        self._anchor_lost_since = None
        self._anchor_fallback_frames = 0
        self._blind_long_dodge_used = False
        self._blind_long_dodge_active = False
        with self._steer_lock:
            prev_lane = self._lane_sample_lane
            prev_mono = self._lane_sample_mono
            old_vel = float(self._lane_vel)
            # M51：保留最近 8 帧 / 0.36s 样本，最小二乘斜率抗单帧车锚噪声
            had_fresh = bool(self._lane_samples and now_mono - self._lane_samples[-1][0] <= 0.36)
            if not had_fresh:
                self._lane_samples = []
                self._lane_vel = 0.0
                self._lane_vel_fast = 0.0
                self._lane_vel_slow = 0.0
            self._lane_samples.append((now_mono, measured))
            self._lane_samples = [(t, x) for (t, x) in self._lane_samples
                                  if now_mono - t <= 0.36][-8:]
            if len(self._lane_samples) >= 2:
                self._lane_vel, self._lane_vel_fast, self._lane_vel_slow = fit_lane_velocity_adaptive(
                    self._lane_samples, self._lane_vel, 0.55)
            # 0.3.26 M88 / 0.3.27 M92：单帧车道猛跳且横向速度反号/突增 → 记疑似撞击候选；
            # 不立即报、不锁定 0.6s，后续 0.35s 内出现车锚丢失/x冻结/速度骤降才判 confirmed（仅诊断）。
            if prev_mono > 0.0 and prev_lane is not None and (now_mono - prev_mono) <= 0.12:
                dl = float(measured) - float(prev_lane)
                if abs(dl) >= 0.22 and (dl * old_vel < -0.01 or abs(self._lane_vel - old_vel) >= 2.8):
                    self._impact_pending = {
                        'since': now_mono,
                        'until': now_mono + float(M92_IMPACT_CONFIRM_WINDOW_S),
                        'car_x': float(getattr(raw, 'car_x', 0.0)),
                        'speed': self._speed_kmh,
                        'prev_lane': float(prev_lane),
                        'new_lane': float(measured),
                    }
            self._lane = measured
            self._lane_sample_lane = measured
            self._lane_sample_mono = now_mono

    def _m92_check_impact_pending(self, raw: Any, anchor_ok: bool, now_mono: float) -> None:
        """M92：疑似撞击候选窗口内核对后续证据，确认则置单帧 impact（诊断用，不改控制）。"""
        p = self._impact_pending
        if not p:
            return
        if now_mono > float(p.get('until', 0.0)):
            self._impact_pending = None
            return
        reason = m92_impact_confirm_reason(
            p, anchor_ok, float(getattr(raw, 'car_x', 0.0)), self._speed_kmh, now_mono)
        if not reason:
            return
        self._impact_this_frame = True
        self._impact_pending = None
        slo, shi = self._dynamic_safe_bounds()
        nl_chk = float(p.get('new_lane', self._lane))
        lane_chk = float(self._lane) if abs(float(self._lane)) > abs(nl_chk) else nl_chk
        kind = m97_impact_kind(reason, lane_chk, slo, shi)
        self._impact_kind = kind
        if kind == 'anchor_freeze_edge':
            nl = max(abs(nl_chk), abs(float(self._lane))) * (1.0 if lane_chk >= 0 else -1.0)
            if nl >= 0.0:
                self._dyn_edge_hi = min(self._dyn_edge_hi if self._dyn_edge_hi is not None else self._steer_hi, nl)
            else:
                self._dyn_edge_lo = max(self._dyn_edge_lo if self._dyn_edge_lo is not None else self._steer_lo, nl)
        if now_mono - self._impact_log_mono >= 1.0:
            self._impact_log_mono = now_mono
            if kind == 'anchor_freeze_edge':
                log.warning('25马赫：疑似压边冻结（%s；单帧车道 %.2f→%.2f 后 %.0fms，动态可达范围 %.2f~%.2f）',
                            reason, float(p.get('prev_lane', 0.0)), float(p.get('new_lane', 0.0)),
                            (now_mono - float(p.get('since', now_mono))) * 1000.0, slo, shi)
            else:
                log.warning('25马赫：疑似撞击确认（impact_cone/%s；单帧车道 %.2f→%.2f 后 %.0fms）',
                            reason, float(p.get('prev_lane', 0.0)), float(p.get('new_lane', 0.0)),
                            (now_mono - float(p.get('since', now_mono))) * 1000.0)

    def _anchor_blind(self) -> bool:
        """M62/M75：车锚连续丢失 ≥ ANCHOR_LOST_RELEASE_S 的盲态；短失锚的重捕获待确认帧（streak>0）也保持盲态不发键。"""
        ls = self._anchor_lost_since
        if ls is None:
            return False
        return ((time.monotonic() - ls) >= float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
                or int(getattr(self, '_anchor_recover_streak', 0)) > 0)

    def _short_anchor_dodge_ok(self) -> bool:
        """M79/M85：允许短失锚保命避让的条件——失锚 120~350ms 且不在 M75 重捕获待确认期。"""
        ls = self._anchor_lost_since
        if ls is None:
            return False
        lost_ms = (time.monotonic() - ls) * 1000.0
        min_ms = float(getattr(palette, 'MACH25_BLIND_DODGE_MIN_MS', 120.0))
        max_ms = float(getattr(palette, 'MACH25_BLIND_DODGE_MAX_S', 0.35)) * 1000.0
        return short_blind_dodge_window_ok(lost_ms, int(getattr(self, '_anchor_recover_streak', 0)),
                                           min_ms=min_ms, max_ms=max_ms)

    def _short_blind_dodge_action(self, raw: Any) -> Mach25Action | None:
        """M79/M85：短失锚时按最后有效车道 + 真实横格余量做一次保命避让（不走 y/TTC 兜底）。"""
        if not self._short_anchor_dodge_ok():
            return None
        rok = bool(self._rung_diag.get('ok', False))
        rconf = float(self._rung_diag.get('conf', 0.0))
        state = Mach25State(
            lane=self._lane,
            hazards=[],
            lane_count=self.lane_count,
            lane_vel=self._lane_vel,
            rung_ok=True,
            rung_conf=1.0,
        )
        return short_blind_dodge_action(
            self.brain, state, list(getattr(raw, 'hazards', []) or []), rok, rconf,
            now=time.monotonic(), y_rate=self._hazard_y_rate)

    def _long_blind_near_cone_action(self, raw: Any) -> Mach25Action | None:
        """M96：长失锚盲态仅一次：视野里仍有 y≥0.68 且横向重叠的近锥时，按最后有效车道让出清锥线。"""
        if not self._m3_enabled or self._blind_long_dodge_used:
            return None
        ls = self._anchor_lost_since
        if ls is None or (time.monotonic() - ls) < float(palette.MACH25_ANCHOR_LOST_RELEASE_S):
            return None
        esc = m96_near_cone_escape_target(
            self._lane, list(getattr(raw, 'hazards', []) or []), *self._dynamic_safe_bounds(),
            clear=0.75, half=float(M96_NEAR_CONE_HALF), near_y=float(M96_LONG_BLIND_NEAR_Y), car_y=0.86)
        if esc is None:
            return None
        d, tgt, y = esc
        return Mach25Action(int(d), 'rung_dodge_blind_long', float(tgt))

    def _dynamic_safe_bounds(self, margin: float | None = None) -> tuple[float, float]:
        """M94：返回当前可达车道边界；未学到压边前与原 _steer_lo/_steer_hi 完全一致。"""
        m = float(M94_EDGE_MARGIN) if margin is None else float(margin)
        return m94_dynamic_safe_bounds(self._steer_lo, self._steer_hi,
                                       self._dyn_edge_lo, self._dyn_edge_hi, margin=m)

    def _update_accel_state(self, loop_mono: float, invincible: bool) -> None:
        """M93：维护最近 1s 速度样本并判定加速段；无敌期不算加速。"""
        if invincible:
            self._speed_hist.clear()
            self._accel_phase = False
            return
        speed = self._speed_kmh
        fresh = (speed is not None and (time.time() - self._speed_kmh_at) <= _HUD_INTERVAL_S * 2.6)
        if fresh and speed is not None:
            cur = float(speed)
            if not self._speed_hist or abs(self._speed_hist[-1][1] - cur) >= 0.5:
                self._speed_hist.append((loop_mono, cur))
        cutoff = loop_mono - float(M93_ACCEL_RISE_WINDOW_S)
        self._speed_hist = [(t, v) for t, v in self._speed_hist if t >= cutoff]
        recent = [v for _, v in self._speed_hist]
        self._accel_phase = bool(m93_acceleration_phase(speed if fresh else None, recent))

    def _rung_action_to_control(self, act: Mach25Action, raw: Any) -> Mach25Action:
        """M76–M78：把横格目标转换成与旧 lane_plan 同口径的闭环横向控制动作。

        0.3.30 M101–M104：
          - M101：有碰撞锥且 brake_suppress 会让动作返回 0 时，绝不原地保持，立即朝净空侧给有效转向；
          - M102：rung dodge 禁刹改轨迹判定（TTC≤0.45s、预测重叠≤0.45 道；失锚退回 M90 窄口径）；
          - M103：提交方向锁 0.55s、目标变化≤0.25 道不重算；横速≥1.0 指向提交侧时 0.5s 不翻边；
          - M104：加速段提前触发由 m96 调用点处理，这里统一保持贴边护栏优先。
        """
        slo, shi = self._dynamic_safe_bounds()
        hazards = list(getattr(raw, 'hazards', []) or [])
        tgt = clamp(float(act.target_lane if act.target_lane is not None else self._lane), slo, shi)
        base = str(act.reason)
        rung_dodge = bool(base.startswith('rung_dodge') or base.startswith('rung_no_safe')
                          or base.startswith('rung_preempt'))
        if rung_dodge:
            tgt = m94_compact_dodge_target(
                self._lane, tgt, hazards, slo, shi,
                clear=float(M94_CONE_CLEAR))
        if self._lane > shi + 0.02:
            tgt = min(tgt, shi)
        elif self._lane < slo - 0.02:
            tgt = max(tgt, slo)
        now_flip = time.monotonic()
        commit_dir = int(self._rung_commit_dir)
        commit_tgt = float(self._rung_commit_target)
        # 0.3.30 M103：旧方向仍清锥且目标变化 ≤0.25 道 → 不重算方向，沿用提交目标
        if rung_dodge and commit_dir != 0:
            swept = self._rung_commit_swept_dead(raw)
            if swept:
                self._rung_commit_until = 0.0
                self._rung_speed_until = 0.0
            elif now_flip < float(self._rung_commit_until) \
                    and abs(float(tgt) - commit_tgt) <= float(M103_TARGET_TOL) \
                    and m103_commit_target_clear(commit_tgt, hazards):
                tgt = commit_tgt
            # M103：当前横速 |v|≥1.0 且指向提交方向 → 0.5s 内不反向翻边（除非新近锥扫掠判死）
            if (not swept and commit_dir != 0 and abs(float(self._lane_vel)) >= float(M103_SPEED_MIN)
                    and float(self._lane_vel) * commit_dir > 0.0):
                self._rung_speed_until = max(
                    float(self._rung_speed_until), now_flip + float(M103_SPEED_LOCK_S))
        high_speed = int(self._speed_kmh or 0) >= int(palette.MACH25_HIGH_SPEED_KMH)
        tau_ctrl = m93_control_coast_tau(
            self._accel_phase, high_speed,
            accel_tau=float(M93_ACCEL_COAST_TAU_S),
            normal_tau=float(palette.MACH25_STEER_COAST_TAU_S),
            high_tau=float(palette.MACH25_HIGH_SPEED_COAST_TAU_S))
        ctrl = lateral_control_steer(
            self._lane, self._lane_vel, tgt, slo, shi,
            coast_tau=tau_ctrl,
            deadband=float(palette.MACH25_STEER_CONTROL_DEADBAND),
            overshoot_margin=float(palette.MACH25_STEER_BRAKE_OVERSHOOT))
        # M103：速度感知锁——横速已指向提交侧，禁止被过冲预测反向翻边
        if (rung_dodge and commit_dir != 0 and ctrl == -commit_dir
                and now_flip < float(self._rung_speed_until)
                and abs(float(self._lane_vel)) >= float(M103_SPEED_MIN)
                and float(self._lane_vel) * commit_dir > 0.0
                and not self._rung_commit_swept_dead(raw)):
            if (commit_tgt - float(self._lane)) * commit_dir > 0.05:
                return Mach25Action(commit_dir, base + '_speed_lock', round(commit_tgt, 2))
            ctrl = 0
        # M100/M103：rung dodge 反向翻转提交锁——提交后 0.55s 内旧目标未被扫掠判死时不允许反向
        if (rung_dodge and ctrl != 0 and commit_dir != 0
                and ctrl == -commit_dir
                and now_flip < float(self._rung_commit_until)
                and (commit_tgt - float(self._lane)) * commit_dir > 0.10
                and abs(float(tgt) - commit_tgt) <= 0.50
                and not self._rung_commit_swept_dead(raw)):
            if (commit_tgt - float(self._lane)) * commit_dir > 0.05:
                return Mach25Action(commit_dir, base + '_flip_lock', round(commit_tgt, 2))
            return Mach25Action(0, base + '_flip_lock', round(commit_tgt, 2))
        if ctrl == 0:
            return Mach25Action(0, base + '_keep', round(tgt, 2))
        if (tgt - self._lane) * ctrl < 0.0:
            # M90 窄口径始终保留；M102：rung dodge + 车锚有效时宽口径改轨迹判定，失锚退回 M90 保守逻辑
            wall_guard = steer_wall_overshoot(
                self._lane, self._lane_vel, -int(ctrl), slo, shi, tau_ctrl, 0.04)
            anchor_ok = bool(getattr(raw, 'anchor_ok', False)) and not self._anchor_blind()
            narrow_block = brake_side_cone_threat(
                self._lane, int(ctrl), hazards, y_rate=self._hazard_y_rate, wide=False)
            traj_block = bool(
                rung_dodge and anchor_ok and not narrow_block
                and brake_trajectory_cone_threat(
                    self._lane, self._lane_vel, int(ctrl), hazards,
                    y_rate=self._hazard_y_rate))
            if (not wall_guard) and (narrow_block or traj_block):
                # 0.3.30 M101：禁止有碰撞锥却原地不动——立即朝净空侧给有效转向；墙与锥冲突选净空更大侧
                side = m101_redirect_side(self._lane, tgt, slo, shi, commit_dir)
                if steer_wall_overshoot(self._lane, self._lane_vel, side, slo, shi, tau_ctrl, 0.04) \
                        and not steer_wall_overshoot(self._lane, self._lane_vel, -side, slo, shi,
                                                     tau_ctrl, 0.04):
                    side = -side
                red_tgt = tgt if (tgt - self._lane) * side > 0.03 else clamp(
                    self._lane + side * 0.30, slo, shi)
                return Mach25Action(int(side), base + '_brake_redirect', round(float(red_tgt), 2))
            brake_t = clamp(self._lane + ctrl * 0.30, slo, shi)
            return Mach25Action(ctrl, base + '_brake', round(brake_t, 2))
        return Mach25Action(ctrl, base + '_ctrl', round(tgt, 2))

    def _rung_commit_swept_dead(self, raw: Any) -> bool:
        """0.3.30 M103：提交方向侧是否有近锥扫过/压在目标附近（y≥0.58 或预测压线才允许翻转）。"""
        d = int(self._rung_commit_dir)
        tgt = float(self._rung_commit_target)
        if d == 0:
            return True
        x = float(self._lane)
        for h in list(getattr(raw, 'hazards', []) or []):
            if hazard_effective_y(h) < float(M103_SWEPT_Y):
                continue
            hl = float(h.lane)
            if (hl - x) * d < -0.35:
                continue
            try:
                ttc = hazard_ttc(h, self._hazard_y_rate)
            except Exception:
                ttc = 0.0
            pred = x + float(self._lane_vel) * max(0.0, ttc)
            if (abs(hl - tgt) <= float(M100_SWEPT_HALF)
                    or abs(hl - x) <= 0.45
                    or abs(hl - pred) <= 0.45):
                return True
        return False

    def _near_cone_y(self, raw: Any, half: float | None = None) -> float:
        hz = list(getattr(raw, 'hazards', []) or [])
        h = float(palette.MACH25_SAFETY_LANE_HALF) if half is None else float(half)
        return max((float(z.y) for z in hz if abs(float(z.lane) - self._lane) < h), default=0.0)

    def _poll_steer(self, raw: Any) -> None:
        """0.3.9 M19：闭环松手（按满 0.20s 起看实测车锚，到位即松；MAX=0.30s 兜底超时）。

        正常路径由独立定时器 `_timer_release` 在按住期间每 ~30ms 判定并松手；本函数负责：
          ① 把定时器松手结果补成日志（带 why：到位/超时）；
          ② 兜底判定（定时器万一被拖慢/未跑）。
        已去掉 M8 在「按满 hold_s 车锚未动」时的「按键未生效」告警 —— 19:26 局 46.38/48.46 两次都是
        按时松手后的惯性滑行阶段误报（400ms 后车已在滑，不是没生效）。
        """
        pending = self._timer_released
        if pending is not None:
            with self._steer_lock:
                self._timer_released = None
            direction, held, steer_dir, why = pending
            self._log_steer_release(direction, held, steer_dir, raw, why=why)
            return
        if self._steering is None:
            return
        hold_s = float(getattr(self, '_steer_hold_s', palette.MACH25_STEER_HOLD_S))
        max_s = float(getattr(self, '_steer_max_s', palette.MACH25_STEER_HOLD_MAX_S))
        held = time.monotonic() - self._steer_started_mono
        anchor_ok = bool(getattr(raw, 'anchor_ok', False)) and not self._anchor_blind()
        lost_limit = float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
        if bool(getattr(self, '_steer_short_blind', False)) and self._short_anchor_dodge_ok():
            lost_limit = max(lost_limit, float(getattr(palette, 'MACH25_BLIND_DODGE_MAX_S', 0.35)))
        lost_limit = max(lost_limit, float(getattr(self, '_steer_lost_limit_s', 0.0)))
        if anchor_lost_expired(anchor_ok, self._anchor_lost_since, time.monotonic(), lost_limit):
            self._release_steer('车锚丢失', raw)
            return
        tol, tau = self._arrive_params()
        progress_ok = steer_progress_ready(
            self._lane, self._steer_start_lane, self._steer_target_lane,
            self._steer_dir, tol,
            min_progress=float(getattr(self, '_steer_near_cone_min_move', 0.04)))
        # 0.3.30 M104：最小位移还不够时，横向速度已从反向翻为指向按住方向（且≥0.30 道/秒）→ 允许按到位松手
        if (not progress_ok) and self._accel_phase and int(self._steer_dir or 0) != 0:
            start_against = (float(getattr(self, '_steer_start_vel', 0.0))
                             * int(self._steer_dir)) < -0.15
            now_toward = (float(self._lane_vel) * int(self._steer_dir)) >= 0.30
            if start_against and now_toward:
                progress_ok = True
        arrived = anchor_ok and progress_ok and self._predict_arrived(
            self._lane, self._lane_vel, self._steer_target_lane, self._steer_dir, tol, tau)
        slo, shi = self._dynamic_safe_bounds()
        wall_guard = anchor_ok and steer_wall_overshoot(
            self._lane, self._lane_vel, self._steer_dir, slo, shi, tau, 0.04)
        why = '贴边防过冲' if wall_guard else steer_release_reason(held, hold_s, max_s, arrived)
        if (why == '超时' and self._steer_should_extend(
                anchor_ok, arrived, held, max_s, self._lane, self._steer_target_lane, self._steer_dir)):
            why = None
        if why is not None:
            self._release_steer(why, raw)

    def _arrive_params(self) -> tuple[float, float]:
        """0.3.14 M44 / 0.3.28 M93：高速/加速段松手惯性小，用预测 tau；加速段 tau=0.12。"""
        if self._accel_phase:
            return (float(M93_ACCEL_ARRIVE_TOL), float(M93_ACCEL_COAST_TAU_S))
        if int(self._speed_kmh or 0) >= int(palette.MACH25_HIGH_SPEED_KMH):
            return (float(palette.MACH25_HIGH_SPEED_ARRIVE_TOL),
                    float(palette.MACH25_HIGH_SPEED_COAST_TAU_S))
        return (float(palette.MACH25_STEER_ARRIVE_TOL), float(palette.MACH25_STEER_COAST_TAU_S))

    def _predict_arrived(self, lane: float, lane_vel: float, target: float, steer_dir: int,
                         tol: float, tau: float) -> bool:
        """M52/M93：预测松手判定；加速段/高速段用纯 τ 口径，普通段带按键响应延迟/加速度惯性。"""
        if self._accel_phase or int(self._speed_kmh or 0) >= int(palette.MACH25_HIGH_SPEED_KMH):
            return steer_arrived_predictive(lane, lane_vel, target, steer_dir, tol, tau)
        return steer_arrived_predictive(
            lane, lane_vel, target, steer_dir, tol, tau,
            latency=float(palette.MACH25_STEER_RESPONSE_LATENCY_S),
            accel=float(palette.MACH25_STEER_MODEL_ACCEL))

    def _steer_should_extend(self, anchor_ok: bool, arrived: bool, held: float, max_s: float,
                             lane: float, target: float, steer_dir: int,
                             lane_vel: float | None = None) -> bool:
        """0.3.14 M43 / 0.3.17 M46：按满 MAX 但沿转向方向几乎没位移 → 延长；反向滑行绝不延长。

        15:59 局 398KM/H：lane1.5→1.6 之间连续 3 次右打 0.28~0.30s 位移 -0.08/-0.07/-0.10，
        松手冷却重按只会每次重新吃 80ms 死区；连续按到车恢复响应为止。总时长上限 max_s+EXTEND。
        """
        ext = float(palette.MACH25_STEER_STALL_EXTEND_S)
        vel = self._lane_vel if lane_vel is None else float(lane_vel)
        progress = float(palette.MACH25_STEER_STALL_PROGRESS)
        if getattr(self, '_steer_near_cone_guard', False):
            progress = max(float(getattr(palette, 'MACH25_RUNG_DODGE_PROGRESS', 0.30)),
                           float(getattr(self, '_steer_near_cone_min_move', 0.0)))
        # 0.3.28 M95：动态边界预测越墙时禁止继续向外延长（M73/M91 也不得把车顶在墙边）
        slo, shi = self._dynamic_safe_bounds()
        try:
            _, tau_ext = self._arrive_params()
        except Exception:
            tau_ext = float(palette.MACH25_STEER_COAST_TAU_S)
        if steer_wall_overshoot(lane, vel, steer_dir, slo, shi, tau_ext, 0.04):
            if not getattr(self, '_steer_edge_guard_logged', False):
                self._steer_edge_guard_logged = True
                log.info('25马赫：M95 预测越墙/已压动态边界，禁止向外延长 %s（车道 %.2f，横速 %+.2f，边界 %.2f~%.2f）',
                         'right' if steer_dir > 0 else 'left', lane, vel, slo, shi)
            return False
        if steer_motion_against(lane, vel, self._steer_start_lane, steer_dir):
            # 0.3.23 M73：制动/近锥保护下，反向惯性仍大时不能按 M46 直接松手，须延长到把反向速度刹住；
            # 仅当反向速度 > BRAKE_AGAINST_SPEED 且未超过 max_s+BRAKE_EXTEND_S 时延长，普通转向仍遵 M46。
            is_brake = bool(getattr(self, '_steer_is_brake', False))
            near_guard = bool(getattr(self, '_steer_near_cone_guard', False))
            brake_ext = float(getattr(palette, 'MACH25_BRAKE_EXTEND_S', 0.26))
            # 0.3.30 M104：boost 398 加速段反向延长上限 +0.20s（仍受上方贴边护栏约束）
            if self._accel_phase and int(self._speed_kmh or 0) >= int(M103_BOOST_KMH):
                brake_ext += float(M103_BOOST_EXTEND_S)
            if brake_reverse_extend_allowed(
                    lane, vel, self._steer_start_lane, steer_dir, held, max_s,
                    is_brake=is_brake, near_guard=near_guard, extend_s=brake_ext,
                    against_speed_min=float(getattr(palette, 'MACH25_BRAKE_AGAINST_SPEED', 0.8))):
                if not self._steer_extended:
                    self._steer_extended = True
                    log.info('25马赫：M73 制动/近锥反向滑行延长 %s（反向速度%.2f道/秒，已按%.2fs，上限%.2fs）',
                             'right' if steer_dir > 0 else 'left', -float(vel) * int(steer_dir),
                             held, max_s + brake_ext)
                return True
            # 0.3.27 M91：近锥保护/刹车保护下，反打方向真实位移尚未达到 0.30 道时，
            # 即使反向残留速度已衰减到 0.8 以下（实局 -0.42 道/秒）也不按 M46 提前松手；
            # 延长到车道开始朝按住方向移动或触达 max_s+extend 上限；普通转向仍严格走 M46。
            if m91_reverse_extend_allowed(
                    lane, vel, self._steer_start_lane, steer_dir, held, max_s,
                    is_near_guard=near_guard, is_brake=is_brake,
                    progress_needed=float(getattr(palette, 'MACH25_RUNG_DODGE_PROGRESS', 0.30)),
                    extend_s=brake_ext):
                if not self._steer_extended:
                    self._steer_extended = True
                    moved = (float(lane) - float(self._steer_start_lane)) * int(steer_dir)
                    log.info('25马赫：M91 近锥/制动反打衰减期继续延长 %s（位移%+.2f道，反向速度%+.2f道/秒，已按%.2fs，上限%.2fs）',
                             'right' if steer_dir > 0 else 'left', moved, vel,
                             held, max_s + brake_ext)
                return True
            if not self._steer_against_logged:
                self._steer_against_logged = True
                moved = (float(lane) - float(self._steer_start_lane)) * int(steer_dir)
                log.info('25马赫：M46 反向滑行不延长 %s（位移%+.2f道，横向速度%+.2f道/秒）',
                         'right' if steer_dir > 0 else 'left', moved, vel)
            return False
        ok = steer_should_extend(
            anchor_ok, arrived, held, max_s, lane, target, steer_dir,
            self._steer_start_lane, self._steer_extended,
            extend_s=ext, progress=progress,
            lane_vel=vel)
        if ok and not self._steer_extended:
            self._steer_extended = True
            moved = (float(lane) - float(self._steer_start_lane)) * int(steer_dir)
            log.info('25马赫：按住 %s 超时但横向位移仅 %.2f 道（%.2f→%.2f），延长按住至 %.2fs 上限 %.2fs',
                     'right' if steer_dir > 0 else 'left', moved, float(self._steer_start_lane),
                     float(lane), ext, max_s + ext)
        return ok

    def _release_steer(self, why: str, raw: Any) -> None:
        """主循环兜底松手（到位 / 超时）；正常路径由 M13/M19 定时器 `_timer_release` 先松手。"""
        with self._steer_lock:
            direction = self._steering
            if direction is None:
                return
            steer_dir = self._steer_dir
            against = steer_motion_against(self._lane, self._lane_vel,
                                           self._steer_start_lane, steer_dir)
            self._steer_token += 1          # 作废可能还在排队的定时器
            try:
                self.release_dir(direction)
            except Exception:
                log.error('25马赫：松开方向键失败', exc_info=True)
            self._steering = None
            self._steer_dir = 0
            self._last_released_dir = steer_dir
            self._last_release_against = bool(against)
            self._steer_near_cone_guard = False
            self._steer_is_brake = False
            self._steer_short_blind = False
            self._steer_near_cone_min_move = 0.04
            self._steer_lost_limit_s = float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
            self._blind_long_dodge_active = False
            self._steer_released_mono = time.monotonic()
            held = self._steer_released_mono - self._steer_started_mono
        self._log_steer_release(direction, held, steer_dir, raw, why=why)

    def _timer_release(self, token: int) -> None:
        """0.3.9 M19：独立定时器 —— 按满 HOLD_S 后每 ~30ms 查实测车道，到位即松；MAX_S 兜底超时。

        在锁外读 `self._lane / self._last_anchor_ok`（主循环每帧更新），在锁内做松手与状态切换；
        日志留主线程下一帧 `_poll_steer` 补（带 why）。
        """
        tol = float(palette.MACH25_STEER_ARRIVE_TOL)
        while True:
            with self._steer_lock:
                if token != self._steer_token or self._steering is None:
                    return
                held = time.monotonic() - self._steer_started_mono
                hold_s = float(getattr(self, '_steer_hold_s', palette.MACH25_STEER_HOLD_S))
                max_s = float(getattr(self, '_steer_max_s', palette.MACH25_STEER_HOLD_MAX_S))
                target = self._steer_target_lane
                steer_dir = self._steer_dir
                lane = self._lane
                lane_vel = self._lane_vel
                anchor_ok = self._last_anchor_ok
                start_lane = self._steer_start_lane
                lost_since = self._anchor_lost_since
            now_mono = time.monotonic()
            lost_limit = float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
            if bool(getattr(self, '_steer_short_blind', False)) and self._short_anchor_dodge_ok():
                lost_limit = max(lost_limit,
                                 float(getattr(palette, 'MACH25_BLIND_DODGE_MAX_S', 0.35)))
            lost_limit = max(lost_limit, float(getattr(self, '_steer_lost_limit_s', 0.0)))
            if anchor_lost_expired(bool(anchor_ok), lost_since, now_mono, lost_limit):
                why = '车锚丢失'
            else:
                tol, tau = self._arrive_params()
                progress_ok = steer_progress_ready(
                    lane, start_lane, target, steer_dir, tol,
                    min_progress=float(getattr(self, '_steer_near_cone_min_move', 0.04)))
                arrived = bool(anchor_ok) and progress_ok and self._predict_arrived(
                    lane, lane_vel, target, steer_dir, tol, tau)
                slo, shi = self._dynamic_safe_bounds()
                wall_guard = bool(anchor_ok) and steer_wall_overshoot(
                    lane, lane_vel, steer_dir, slo, shi, tau, 0.04)
                why = '贴边防过冲' if wall_guard else steer_release_reason(held, hold_s, max_s, arrived)
                if (why == '超时' and self._steer_should_extend(
                        bool(anchor_ok), arrived, held, max_s, lane, target, steer_dir,
                        lane_vel=lane_vel)):
                    why = None
            if why is not None:
                against = steer_motion_against(lane, lane_vel, start_lane, steer_dir)
                with self._steer_lock:
                    if token != self._steer_token or self._steering is None:
                        return
                    direction = self._steering
                    sdir = self._steer_dir
                    try:
                        self.release_dir(direction)
                    except Exception:
                        log.error('25马赫：定时松开方向键失败', exc_info=True)
                    now_mono = time.monotonic()
                    self._steering = None
                    self._steer_dir = 0
                    self._last_released_dir = sdir
                    self._last_release_against = bool(against)
                    self._steer_near_cone_guard = False
                    self._steer_is_brake = False
                    self._steer_short_blind = False
                    self._steer_near_cone_min_move = 0.04
                    self._steer_lost_limit_s = float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
                    self._blind_long_dodge_active = False
                    self._steer_released_mono = now_mono
                    self._timer_released = (direction, now_mono - self._steer_started_mono, sdir, why)
                return
            # 0.3.9 M24：松手时刻更贴近阈值（旧版 MAX 档睡 0.03s + 主循环帧粒度 → 实测 0.33~0.35s，
            # 比 MAX=0.30 多按 1~2 帧 ≈ 多滑 0.1~0.15 车道）
            time.sleep(0.004 if held < hold_s else 0.006)

    def _update_edge_from_release(self, steer_dir: int, held: float, moved: float, raw: Any,
                                  why: str | None) -> None:
        """M94/M95：向外按住 ≥0.18s 却几乎无位移 → 连续 2 次记为实测压边并收紧动态边界。"""
        if not steer_dir:
            return
        if why in ('急反打提前松手', '长抓屏'):
            return
        if not bool(getattr(raw, 'anchor_ok', False)) or self._anchor_blind():
            return
        d = 1 if steer_dir > 0 else -1
        if moved * d >= float(M94_EDGE_STALL_MOVE) or held < float(M94_EDGE_STALL_HOLD_S):
            if moved * d >= float(M94_EDGE_STALL_MOVE):
                self._edge_stall_count = 0
                self._edge_stall_side = 0
            return
        if d != self._edge_stall_side:
            self._edge_stall_side = d
            self._edge_stall_count = 1
        else:
            self._edge_stall_count += 1
        if self._edge_stall_count < int(M94_EDGE_STALL_COUNT):
            return
        self._edge_stall_count = 0
        lane = float(self._lane)
        old_lo, old_hi = self._dyn_edge_lo, self._dyn_edge_hi
        if d > 0:
            self._dyn_edge_hi = min(old_hi if old_hi is not None else self._steer_hi, lane)
        else:
            self._dyn_edge_lo = max(old_lo if old_lo is not None else self._steer_lo, lane)
        slo, shi = self._dynamic_safe_bounds()
        log.info('25马赫：M94 学习到实测压边（%s 侧，车道 %.2f 按住%.2fs位移%+.2f），动态可达边界 %.2f~%.2f',
                 'right' if d > 0 else 'left', lane, held, moved, slo, shi)

    def _log_steer_release(self, direction: str, held: float, steer_dir: int, raw: Any,
                           why: str | None = None) -> None:
        if why is None:
            anchor_ok = bool(getattr(raw, 'anchor_ok', False))
            arrived = anchor_ok and self._predict_arrived(
                self._lane, self._lane_vel, self._steer_target_lane, steer_dir,
                float(palette.MACH25_STEER_ARRIVE_TOL), float(palette.MACH25_STEER_COAST_TAU_S))
            why = steer_release_reason(held, float(getattr(self, '_steer_hold_s', palette.MACH25_STEER_HOLD_S)),
                                       float(getattr(self, '_steer_max_s', palette.MACH25_STEER_HOLD_MAX_S)), arrived) or '到位'
        moved = self._lane - self._steer_start_lane
        rate = abs(moved) / max(0.03, held)
        try:
            self._update_edge_from_release(steer_dir, held, moved, raw, why)
        except Exception:
            pass
        calib = {
            'dir': int(steer_dir), 'held_ms': int(round(held * 1000)), 'moved_lanes': round(moved, 2),
            'rate_lanes_s': round(rate, 2), 'speed_kmh': self._speed_kmh,
            'target': round(float(self._steer_target_lane), 2),
            'hold_bound': [round(float(getattr(self, '_steer_hold_s', 0.0)), 3),
                           round(float(getattr(self, '_steer_max_s', 0.0)), 3)],
        }
        self._steer_calib.append(calib)
        if len(self._steer_calib) > 40:
            del self._steer_calib[:len(self._steer_calib) - 40]
        log.info('25马赫：松开 %s（%s，按住 %.2fs/护栏%.2f~%.2fs，实测车道 %.2f→%.2f 位移%+.2f道 约%.1f道/秒，车锚 x %.3f→%.3f，车速=%s）',
                 direction, why, held,
                 float(getattr(self, '_steer_hold_s', 0.0)), float(getattr(self, '_steer_max_s', 0.0)),
                 self._steer_start_lane, self._lane, moved, rate,
                 self._steer_start_car_x, float(raw.car_x), self._speed_kmh)
        # 只在「按到上限超时且车锚几乎没动」时告警：按满 MAX 还完全没位移 = 可能按键没生效/已撞停
        if why == '超时' and abs(moved) < 0.05:
            log.warning('25马赫：告警 按住 %s 到上限 %.2fs 且车锚未动（实测车道仍 %.2f，车锚 x %.3f→%.3f）',
                        direction, held, self._lane, self._steer_start_car_x, float(raw.car_x))

    def _ocr_deferred(self) -> bool:
        """0.3.9 M14 / 0.3.21 M63：按住方向键中 / 刚松手 0.12s 内推迟 OCR；
        但连续推迟 ≥0.35s 或失锚 ≥0.25s 时强制放行，避免旧版 0.00s 空转使 OCR 永久饿死。"""
        raw_deferred = ocr_defer_for_steer(self._steering is not None,
                                           time.monotonic() - self._steer_released_mono,
                                           float(palette.MACH25_OCR_DEFER_AFTER_RELEASE_S))
        if not raw_deferred:
            self._ocr_defer_since = 0.0
            return False
        mono = time.monotonic()
        if self._ocr_defer_since <= 0.0:
            self._ocr_defer_since = mono
        if mono - self._ocr_defer_since >= float(palette.MACH25_OCR_DEFER_MAX_S):
            self._ocr_defer_since = 0.0
            return False
        ls = self._anchor_lost_since
        if ls is not None and mono - ls >= 0.25:
            self._ocr_defer_since = 0.0
            return False
        return True

    def _apply_steer(self, steer: int, raw: Any, target_lane: int | float | None = None,
                     urgent: bool = False, brake: bool = False,
                     commit_rung: bool = False) -> None:
        """0.3.9 M7/M19/M21/M22：发起一次闭环保持 —— hold_dir 按下 + 独立定时器（按满 HOLD_S 后闭环到位即松）。

        M22：闭环目标只取「最近整数车道 + 本步方向」= 相邻车道；brain 的 action.target_lane 可能是
        ±2 条车道外的收益目标（旧版拿它当到位目标 → 0.30s 内永远到不了，次次按到 MAX 超时并靠惯性滑 2 条道）。
        方向仍由 action.steer 决定，下一帧 brain 会根据新实测车道决定是否继续换第二条。
        M21：urgent=True（safety_dodge / 当前车道贴脸锥）时允许覆盖松手冷却，避免冷却期看着车撞锥。
        """
        if steer == 0:
            return
        if not self._race_ready:
            return  # 门禁没过：绝不发方向键（会变成在选车界面切车）
        if not self._m3_enabled:
            return  # M3 关闭：不发方向键（brain 已返回 keep，这里再兜一道）
        with self._steer_lock:
            mono = time.monotonic()
            if self._steering is not None:
                # M64：当前车道已有近锥（y≥0.55）且策略要求反向 → 不等定时器按满，立即松手并下一帧反打
                if (not brake and self._steer_dir != 0 and steer == -self._steer_dir
                        and self._near_cone_y(raw) >= float(palette.MACH25_EARLY_REVERSE_HAZARD_Y)):
                    log.info('25马赫：急反打提前松手 %s（实测车道 %.2f 近锥 y=%.2f）',
                             self._steering, self._lane, self._near_cone_y(raw))
                    self._release_steer('急反打提前松手', raw)
                return
            if self._anchor_blind():
                # M62/M75：盲态不按键；M79 放行短失锚一次性保命避让；
                # M96 另放行长失锚期间仅一次、有可见贴脸锥证据的限时盲避让。
                if not (bool(getattr(self, '_blind_dodge_request', False))
                        and (self._short_anchor_dodge_ok()
                             or bool(getattr(self, '_blind_long_dodge_active', False)))):
                    return  # M62：失锚盲态不按键（旧版每 100ms 按下+0.00s 松手空转并饿死 OCR）
            since_release = mono - self._steer_released_mono
            if ((not brake) and self._last_released_dir != 0 and steer == -self._last_released_dir
                    and self._last_release_against
                    and since_release < float(palette.MACH25_STEER_REVERSE_CANCEL_S)):
                # 0.3.17 M47 / 0.3.21 M64：反向滑行刚松手后不立刻反打；锥已贴脸 y≥0.78，或 M64 急反打场景
                # （紧急策略 + 当前车道近锥 y≥0.55）才放行。
                cur_t = self._near_cone_y(raw)
                override_y = float(palette.MACH25_SAFETY_REVERSE_OVERRIDE_Y)
                if urgent:
                    override_y = min(override_y, float(palette.MACH25_EARLY_REVERSE_HAZARD_Y))
                if cur_t < override_y:
                    if mono - self._m47_last_log_mono >= 0.30:
                        self._m47_last_log_mono = mono
                        log.info('25马赫：M47_SUPPRESS 反向滑行刚松手 %.0fms 内不立刻反打 %s（实测车道 %.2f 横速 %+.2f）',
                                 since_release * 1000.0, 'right' if steer > 0 else 'left',
                                 self._lane, self._lane_vel)
                    return
            if since_release < float(palette.MACH25_STEER_REPRESS_GAP_S):
                return  # 0.3.9 M27：松手后留 80ms 空档再按（急闪也一样）—— 同方向 2ms 重按会被游戏丢键
            if (not urgent) and since_release < float(palette.MACH25_STEER_COOLDOWN_S):
                return  # 松手后冷却期内（等惯性滑停）不再发；急闪（urgent）在空档过后例外
            slo, shi = self._dynamic_safe_bounds()
            if steer_edge_blocked(self._lane, int(steer), slo, shi, 0.05):
                # 0.3.15 M45 / 0.3.28 M94：外沿用动态可达边界（未学压边时=原安全中心范围），余量 0.05
                if mono - self._last_edge_skip_at >= 0.5:
                    self._last_edge_skip_at = mono
                    log.info('25马赫：跳过 %s（贴边保护：实测车道 %.2f，安全中心范围 %.2f~%.2f）',
                             'right' if steer > 0 else 'left', self._lane, slo, shi)
                return
            # 0.3.15 M45：真实道路右墙接触约 lane1.46（中心上限 1.28）；到边后不再向外发键
            if ((steer < 0 and self._lane <= slo + 0.02)
                    or (steer > 0 and self._lane >= shi - 0.02)):
                if mono - self._last_edge_skip_at >= 0.5:
                    self._last_edge_skip_at = mono
                    log.info('25马赫：跳过 %s（已贴动态边界：实测车道 %.2f，安全中心范围 %.2f~%.2f）',
                             'right' if steer > 0 else 'left', self._lane, slo, shi)
                return
            # 0.3.9 M22：到位判据一律针对相邻整数车道；远目标只给方向，不拿来做到位闭环。
            # 0.3.15 M45：范围改为真实安全中心范围，允许浮点目标（墙内空隙）真正被执行。
            target = steer_step_target(self._lane, int(steer), target_lane, slo, shi)
            if abs(target - self._lane) < 1e-6:
                return
            # 0.3.10 M38-beta：按目标距离与当前速度比计算本次按住时长护栏
            hb_min, hb_max = tap_hold_bounds(abs(float(target) - self._lane), self._tap_speed_ratio)
            # 0.3.11 M40：旧版把 hb_min（如 0.22s）当硬性最小按住，预测已到位也不让松，
            # 直接拖出 0.05~0.07s 额外按住（lane→1.79 再滑到 2.27 撞外墙）。最小按住只保留
            # 基础 0.10s 防抖，其余交给预测松手 + 贴边过冲护栏。
            hold_scale = float(getattr(palette, 'MACH25_STEER_HOLD_SCALE', 0.55))
            hb_min = max(hb_min * hold_scale, float(palette.MACH25_STEER_HOLD_S))
            hb_max = min(max(hb_max, hb_min + 0.03), float(palette.MACH25_STEER_HOLD_MAX_S))
            # 0.3.28 M93：加速段单次按住上限收紧到 0.22s，交给预测松手/下一拍闭环
            hb_min, hb_max = m93_accel_hold_cap(hb_min, hb_max, self._accel_phase,
                                                cap_s=float(M93_ACCEL_MAX_HOLD_S))
            self._steer_hold_s = hb_min
            self._steer_max_s = hb_max
            direction = 'left' if steer < 0 else 'right'
            if not self.hold_dir(direction):
                return
            self._steering = direction
            self._steer_started_mono = mono
            self._steer_start_lane = self._lane
            self._steer_start_vel = float(self._lane_vel)
            self._steer_target_lane = target
            self._steer_dir = 1 if steer > 0 else -1
            self._steer_start_car_x = float(raw.car_x)
            self._steer_warned = False
            self._steer_extended = False
            self._steer_edge_guard_logged = False
            self._steer_against_logged = False
            self._steer_is_brake = bool(brake)
            if commit_rung:
                # 0.3.30 M103：记录 rung dodge/no_safe/preempt 提交方向/目标，0.55s 内禁止被过冲刹车反向打断；
                # 横速已指向提交侧时另记 0.5s 速度锁（_rung_action_to_control 每帧续期）。
                self._rung_commit_dir = 1 if steer > 0 else -1
                self._rung_commit_target = float(target)
                self._rung_commit_until = mono + float(M103_COMMIT_LOCK_S)
                if abs(float(self._lane_vel)) >= float(M103_SPEED_MIN) \
                        and float(self._lane_vel) * self._rung_commit_dir > 0.0:
                    self._rung_speed_until = mono + float(M103_SPEED_LOCK_S)
            long_blind = bool(getattr(self, '_blind_dodge_request', False)
                              and getattr(self, '_blind_long_dodge_active', False)
                              and not self._short_anchor_dodge_ok())
            self._steer_short_blind = bool(long_blind or (
                getattr(self, '_blind_dodge_request', False) and self._short_anchor_dodge_ok()))
            self._steer_lost_limit_s = float(palette.MACH25_ANCHOR_LOST_RELEASE_S)
            if long_blind:
                _ls = self._anchor_lost_since if self._anchor_lost_since is not None else mono
                self._steer_lost_limit_s = max(
                    float(getattr(palette, 'MACH25_BLIND_DODGE_MAX_S', 0.35)),
                    (mono - float(_ls)) + float(M96_LONG_BLIND_HOLD_S))
            elif self._steer_short_blind:
                self._steer_lost_limit_s = max(
                    float(palette.MACH25_ANCHOR_LOST_RELEASE_S),
                    float(getattr(palette, 'MACH25_BLIND_DODGE_MAX_S', 0.35)))
            # 0.3.22 M70：近锥（TTC≤0.55）且本次确实朝远离锥的一侧打 → 到位判定需至少让出 0.30 道才允许松
            self._steer_near_cone_guard = bool(
                urgent and not brake
                and self._near_cone_ttc <= float(PLAN_HARD_VETO_S)
                and (self._near_cone_offset * float(steer)) <= 0.05
            )
            # 0.3.28 M96：贴脸近锥（或长失锚盲避让）必须真实让出 0.55 道才允许按“到位”松手
            self._steer_near_cone_min_move = 0.04
            if self._steer_near_cone_guard and (
                    self._near_cone_emergency_y >= float(M96_LONG_BLIND_NEAR_Y) or long_blind):
                self._steer_near_cone_min_move = float(M96_NEAR_CONE_MIN_MOVE)
            if long_blind:
                self._blind_long_dodge_active = False
            self._steer_token += 1
            token = self._steer_token
            timer = threading.Timer(0.0, self._timer_release, args=(token,))
            timer.daemon = True
            self._steer_timer = timer
            timer.start()
        log.info('25马赫：按下 %s（目标车道 %.2f，实测车道 %.2f，车锚 x=%.3f，护栏%.2f~%.2fs 速度比%.2f，目标来源=%s%s）',
                 direction, target, self._lane, float(raw.car_x),
                 self._steer_hold_s, self._steer_max_s, self._tap_speed_ratio,
                 'action' if target_lane is not None else 'safety_recent',
                 f'/原目标{float(target_lane):+.1f}' if (target_lane is not None
                                                       and abs(float(target_lane) - target) > 1e-6) else '')

    # ------------------------------------------------------------ HUD
    def _apply_hud_words(self, score_words: list[tuple[str, float, float]],
                         speed_words: list[tuple[str, float, float]],
                         time_words: list[tuple[str, float, float]],
                         ts: float | None = None) -> None:
        """0.3.9 M24：把一次 HUD OCR 的词表落到分数/速度/剩余时间（同步 `_update_hud` 与后台线程结果共用）。"""
        best_score = self._score
        for text, _, _ in score_words:
            val = parse_score_text(text)
            if val is not None and val > best_score:
                best_score = val
        self._score = best_score

        # 速度（左上 KM/H <速度>）：M2 无敌双条件之一
        for text, _, _ in speed_words:
            digits = ''.join(ch for ch in text if ch.isdigit())
            if 2 <= len(digits) <= 3:
                val = int(digits)
                if 100 <= val <= 700:
                    self._speed_kmh = val
                    self._speed_kmh_at = time.time() if ts is None else ts
                    break

        # 剩余时间（顶部中央「SS'CC」倒计时）
        for text, _, _ in time_words:
            val = self._parse_race_time(text)
            if val is not None:
                self._time_left = val
                break

    def _update_hud(self, screen: Any) -> None:
        """同步 HUD OCR（门禁/单测用；对局主循环走后台线程 `_submit_ocr('hud', ...)`，不再阻塞）。"""
        h, w = screen.shape[:2]
        self._apply_hud_words(
            ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_SCORE_ROI)),
            ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_SPEED_ROI)),
            ocr_words_with_pos(self.ctx, screen, self._roi(w, h, _HUD_TIME_ROI)),
        )

    @staticmethod
    def _parse_race_time(text: str) -> float | None:
        """顶部中央「SS'CC」倒计时 → 秒（如 52'25 → 52.25；吃了时钟会加时，所以不设上限阈值）。"""
        digits = ''.join(ch for ch in text if ch.isdigit())
        if len(digits) == 4:
            sec = int(digits[:2])
            cs = int(digits[2:])
            if 0 <= sec <= 99 and 0 <= cs <= 99:
                return sec + cs / 100.0
        if len(digits) in (2, 3):
            v = int(digits)
            if 0 <= v <= 99:
                return float(v)
        return None

    # ------------------------------------------------------------ 静止检测
    def _check_static(self, screen: Any, now: float) -> bool:
        try:
            small = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
            small = cv2.resize(small, (48, 27), interpolation=cv2.INTER_AREA)
        except Exception:
            return False
        if self._prev_gray is not None:
            diff = float(np.mean(np.abs(small.astype(np.float32) - self._prev_gray.astype(np.float32))))
            if diff < _STATIC_DIFF_THRESHOLD:
                if self._static_since <= 0:
                    self._static_since = now
            else:
                self._static_since = 0.0
        self._prev_gray = small
        return self._static_since > 0 and (now - self._static_since) >= _STATIC_HOLD_SECONDS

    @staticmethod
    def _extract_score(words: list[tuple[str, float, float]]) -> int:
        """0.3.9 M9：取「本轮得分 / 本轮成绩 / 本次成绩 / 本局得分」，不取 max、不取最高得分。"""
        return extract_round_score_from_words(words)