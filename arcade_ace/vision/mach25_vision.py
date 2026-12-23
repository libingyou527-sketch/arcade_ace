"""25马赫视觉：车锚透视车道换算（pitch(y)=K·(y−Y_H)）+ 尖锥/道具/减速牌/紫屏检测 → Mach25RawFrame。

0.3.8 M1/M2 重写（依据 12-20 录屏 198 帧标定）：
- 相机**不横向跟车**（车屏幕 x 在 0.26–0.75 之间变），旧的「以 0.5 为屏幕中心」的车道模型是错的：
  车道换算改为**以车尾蓝焰质心为锚点**：lane_off = (x − car_x) / pitch(y)，pitch(y) = K·(y − Y_H)，
  再叠加操作层传入的「当前绝对车道号 lane」→ 绝对车道坐标（0 = 中央车道，负左正右）。
- 紫屏无敌帧（整屏紫）：锥/道具颜色全被紫罩住，检出全是噪声 → 只返回 purple_screen=True 并沿用上一车锚，
  无敌判决交给操作层做「紫屏 + 速度 OCR≈598」双条件。
- 道具重标：闹钟（蓝灰圆盘）、加速（绿油桶）；删掉旧版假「减速瓶」；减速牌（红棕三角框）单独记录为 slow_sign，
  只进日志不参与换道决策。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import cv2
import time
from cv2.typing import MatLike

from ..data import palette
from ..games.mach25_brain import Hazard, TrackItem, hazard_effective_y, rung_distance
from .color_utils import Blob, find_blobs, in_hsv_range, make_mask, morph_close, morph_open, to_hsv

# 基准分辨率（用于按画面面积缩放最小斑块阈值）
_REF_AREA = 1920.0 * 1080.0


# ------------------------------------------------------------ M66 横格透视尺
def _chain_rung_candidates(cands: list[tuple[float, float]]) -> list[float]:
    """从候选峰里选一条间距向车方向单调变宽的横格链（远→近升序）。

    12-23 真机帧验证：绿色/橙色赛道从 y≈.52 到 .84 有 8~11 条横格，间距从 .010 递增到 .085；
    理想 u=1/(y-yh) 等距假设在近车段偏差较大，所以直接按序数计数，但用「间距不能逆序」剔除外墙/尾焰假峰。
    从每个候选当最近端向上回溯，取最长链；平局取显著度和更大的。
    """
    if not cands:
        return []
    ys = [float(y) for y, _p in cands]
    proms = [float(p) for _y, p in cands]
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    ys = [ys[i] for i in order]
    proms = [proms[i] for i in order]
    best: tuple[float, list[int]] | None = None
    for si in range(len(ys)):
        cur = si
        chain_idx = [si]
        gap: float | None = None
        while True:
            lo = ys[cur] - 0.16
            hi = ys[cur] - 0.004
            if gap is not None:
                hi = ys[cur] - 0.35 * gap
                lo = ys[cur] - 1.18 * gap
            cand = [j for j in range(len(ys)) if lo <= ys[j] <= hi and j not in chain_idx]
            if not cand:
                break
            j = max(cand, key=lambda j: ys[j])
            gap = ys[cur] - ys[j]
            chain_idx.append(j)
            cur = j
        chain_idx.sort(key=lambda i: ys[i])
        score = len(chain_idx) + 0.02 * sum(proms[i] for i in chain_idx)
        if best is None or score > best[0]:
            best = (score, chain_idx)
    return [ys[i] for i in best[1]] if best else []


def detect_rung_peaks(rgb: MatLike) -> tuple[list[float], float]:
    """M66：检测跑道横格 → (远到近升序归一化 y 列表, 置信度 0~1)。

    取车两侧竖带（避开中央车体/尾焰）平均灰度，对纵向剖面做高通（原剖面 - 平滑基线，暗线成峰），
    找局部峰后串成单调格距链。无 numpy 依赖之外的库；异常返回空。
    """
    try:
        if not getattr(palette, 'MACH25_RUNG_ENABLED', True):
            return [], 0.0
        h, w = rgb.shape[:2]
        if h < 100 or w < 100:
            return [], 0.0
        gray = rgb if rgb.ndim == 2 else cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        g = gray.astype(np.float32) / 255.0
        profs = []
        for a, b in palette.MACH25_RUNG_STRIPS:
            x1 = max(0, min(w - 1, int(w * float(a))))
            x2 = max(x1 + 1, min(w, int(w * float(b))))
            profs.append(g[:, x1:x2].mean(axis=1))
        prof = np.mean(profs, axis=0)
        y0 = max(1, int(h * float(palette.MACH25_RUNG_Y_MIN)))
        y1 = min(h - 1, int(h * float(palette.MACH25_RUNG_Y_MAX)))
        if y1 - y0 < 24:
            return [], 0.0
        p = prof[y0:y1]
        k = max(5, int(h * 0.030) | 1)
        kernel = np.ones(k, dtype=np.float32) / float(k)
        pad = k // 2
        padded = np.pad(p, (pad, pad), mode='edge')
        base = np.convolve(padded, kernel, mode='valid')
        hp = base - p  # 暗线 → 正峰
        min_prom = float(getattr(palette, 'MACH25_RUNG_MIN_PROMINENCE', 0.010))
        min_dist = max(3, int(h * 0.004))
        raw: list[tuple[int, float]] = []
        for i in range(1, len(hp) - 1):
            v = float(hp[i])
            if v < min_prom or v < float(hp[i - 1]) or v < float(hp[i + 1]):
                continue
            left = float(np.min(hp[max(0, i - pad):i + 1]))
            right = float(np.min(hp[i:min(len(hp), i + pad + 1)]))
            prom = v - max(left, right)
            if prom >= min_prom:
                raw.append((i, prom))
        # 近邻去重：同一格线宽峰保留最高
        raw.sort(key=lambda t: -t[1])
        kept: list[tuple[int, float]] = []
        for i, prom in raw:
            if any(abs(i - j) < min_dist for j, _ in kept):
                continue
            kept.append((i, prom))
        kept.sort(key=lambda t: t[0])
        cands = [((y0 + i) / float(h), prom) for i, prom in kept]
        peaks = _chain_rung_candidates(cands)
        n = len(peaks)
        min_peaks = int(getattr(palette, 'MACH25_RUNG_MIN_PEAKS', 4))
        conf = min(1.0, n / 8.0) if n >= min_peaks else 0.0
        return peaks, conf
    except Exception:
        return [], 0.0


# ------------------------------------------------------------ 车锚透视投影工具
def lane_pitch(y_ratio: float) -> float:
    """0.3.8 M1：车锚透视下该 y 处「一条车道的屏幕宽度」占画面宽的比例：pitch(y) = K·(y − Y_H)。"""
    p = palette.MACH25_LANE_PITCH_K * (y_ratio - palette.MACH25_LANE_PITCH_YH)
    return max(palette.MACH25_LANE_PITCH_MIN, p)


def x_ratio_to_lane_offset(x_ratio: float, y_ratio: float, car_x: float) -> float:
    """车锚车道偏移：0 = 与车同车道，负左正右（单位：车道宽）。"""
    return (x_ratio - car_x) / lane_pitch(y_ratio)


def lane_offset_to_x_ratio(offset: float, y_ratio: float, car_x: float) -> float:
    """车道偏移 → 归一化屏幕 x（视觉层/调试叠加/测试使用）。"""
    return car_x + offset * lane_pitch(y_ratio)


def lane_from_car_x(car_x: float, y_ratio: float | None = None) -> float:
    """0.3.9 M7：实测车锚 x → 实测车道号（车道 k 中心 x = CENTER + k·pitch(y)，相机不横向跟车）。

    与 x_ratio_to_lane_offset 互逆：把 (x=car_x, y=y_car) 代入偏移公式，车道 k 落回整数 k。
    """
    y = palette.MACH25_CAR_ROW_Y if y_ratio is None else float(y_ratio)
    return (float(car_x) - float(palette.MACH25_LANE_CENTER_X)) / lane_pitch(y)


def car_anchor_px_bounds(width: int, height: int) -> tuple[int, int]:
    """0.3.9 M11：车锚蓝焰像素上下限 —— 基准 1920×1080 的 _REF_AREA，其它分辨率按画面面积等比缩放。"""
    scale = float(width) * float(height) / _REF_AREA
    lo = max(1, int(round(float(palette.MACH25_CAR_ANCHOR_MIN_PX) * scale)))
    hi = max(lo + 1, int(round(float(palette.MACH25_CAR_ANCHOR_MAX_PX) * scale)))
    return lo, hi


@dataclass
class Mach25RawFrame:
    hazards: list[Hazard] = field(default_factory=list)
    items: list[TrackItem] = field(default_factory=list)
    frame_id: int = 0
    ok: bool = False
    car_x: float = float(palette.MACH25_CAR_ANCHOR_FALLBACK_X)   # 本帧车锚（蓝焰质心 x）
    car_y: float = float(palette.MACH25_CAR_ROW_Y)               # M33 本帧车锚 y（蓝焰质心；缺省用标定兜底）
    purple_screen: bool = False                                  # 整屏紫（无敌态）
    anchor_ok: bool = False                                      # 0.3.9 M7：本帧蓝焰是否实测到（False=沿用旧锚/fallback）
    rung_peaks: list[float] = field(default_factory=list)        # 0.3.22 M66：本帧横格峰 y（远→近升序）
    rung_conf: float = 0.0                                       # 0.3.22 M66：横格尺置信度 0~1
    rung_ok: bool = False                                        # 0.3.22 M66：峰数≥4 且 conf≥0.45


class Mach25Vision:
    """25马赫画面解析器。"""

    def __init__(self, lane_count: int = 5) -> None:
        self.lane_count: int = max(2, int(lane_count))
        self._frame_counter: int = 0
        # 静止假锥过滤：记录每个屏幕位置第一次出现的时间与出现次数（key 用屏幕归一化坐标，不再用车道德）
        self._static_seen: dict[tuple[float, float], tuple[float, int]] = {}
        self._static_blocked: dict[tuple[float, float], float] = {}
        # 0.3.9 M16：道具的静止假斑过滤单独一套字典（key=(kind, x, y)，kind 是字符串 → 不与锥的 key 混）
        self._item_static_seen: dict[tuple, tuple[float, int]] = {}
        self._item_static_blocked: dict[tuple, float] = {}
        self._band_cache: dict[tuple[int, int, int, int, float], np.ndarray] = {}
        # 车锚（车尾蓝焰质心 x）；跳变 > MACH25_CAR_ANCHOR_MAX_STEP 需要连续 2 帧自洽才切换
        self._car_x: float = float(palette.MACH25_CAR_ANCHOR_FALLBACK_X)
        self._car_y: float = float(palette.MACH25_CAR_ROW_Y)
        self._car_cand: float | None = None
        self._car_cand_n: int = 0
        # 0.3.10 M37：上一帧锥列表（单帧丢检保持，桥接 1 帧漏检；新局 reset 清空）
        self._hazard_carry: list[tuple[Hazard, float]] = []

    @property
    def car_x(self) -> float:
        return self._car_x

    @property
    def car_y(self) -> float:
        return self._car_y

    def reset_play_state(self) -> None:
        """新一局开始：清掉车锚/静止假锥缓存。"""
        self._static_seen.clear()
        self._static_blocked.clear()
        self._item_static_seen.clear()
        self._item_static_blocked.clear()
        self._car_x = float(palette.MACH25_CAR_ANCHOR_FALLBACK_X)
        self._car_y = float(palette.MACH25_CAR_ROW_Y)
        self._car_cand = None
        self._car_cand_n = 0
        self._hazard_carry = []

    def analyze(self, rgb: MatLike, lane: float = 0.0) -> Mach25RawFrame:
        """解析一帧。

        lane：操作层认为「玩家当前所在车道（绝对车道号）」——车锚给出的偏移是相对车的，
        叠加上这个绝对车道号后，锥/道具的 lane 与 brain 的绝对车道坐标系一致。
        """
        self._frame_counter += 1
        h, w = rgb.shape[:2]
        if h < 100 or w < 100:
            return Mach25RawFrame(frame_id=self._frame_counter, car_x=self._car_x, car_y=self._car_y)

        purple = self._detect_purple_screen(rgb)
        anchor_ok = False
        if not purple:
            anchor_ok = self._update_car_anchor(rgb)
        if purple:
            # 整屏紫：锥/道具颜色全被紫罩住（检出全是噪声）→ 不再检测；无敌判决在操作层用「紫屏 + 速度 598」双条件
            return Mach25RawFrame(frame_id=self._frame_counter, ok=True,
                                  car_x=self._car_x, car_y=self._car_y, purple_screen=True, anchor_ok=False)

        y_top = int(h * palette.MACH25_SCAN_Y_TOP)
        y_bottom = int(h * palette.MACH25_SCAN_Y_BOTTOM)
        min_area = max(12, int(palette.MACH25_MIN_BLOB_AREA * (h * w) / _REF_AREA))
        # 只对扫描带做 HSV：整帧 cvtColor 是这里最贵的一步，裁掉上下 45% 直接省一半
        oy = max(0, y_top - 24)
        oy_end = min(h, y_bottom + 12)
        hsv = to_hsv(rgb[oy:oy_end])

        # 0.3.10 M38：先识别道具，再识别尖锥，并剔除落在道具本体上的「假锥」。
        # 12-22 13:49 局实锤：绿色加速油桶上的紫色闪电图标被当成了本车道锥（y=.494→.582 一路跟着油桶走），
        # 触发 safety_dodge 把本来从两锥中间安全通过的車打向左侧撞毁。
        items = self._detect_items(hsv, h, w, y_top, y_bottom, min_area, oy, float(lane))
        hazards = self._detect_hazards(hsv, h, w, y_top, y_bottom, min_area, oy, float(lane))
        hazards = self._reject_hazards_on_items(hazards, items)
        hazards = self._carry_missed_hazards(hazards)
        hazards = self._reject_hazards_on_items(hazards, items)
        # 0.3.22 M66：横格透视尺——把每个锥/道具的屏幕 y 换算为离车横格距离（保留原始 y/h/w 不变）
        rung_peaks, rung_conf = detect_rung_peaks(rgb)
        rung_ok = (len(rung_peaks) >= int(getattr(palette, 'MACH25_RUNG_MIN_PEAKS', 4))
                   and rung_conf >= float(getattr(palette, 'MACH25_RUNG_MIN_CONF', 0.45)))
        if rung_ok:
            for hz in hazards:
                try:
                    hz.rung_dist = rung_distance(rung_peaks, hazard_effective_y(hz), self._car_y)
                except Exception:
                    hz.rung_dist = 0.0
            for it in items:
                try:
                    it.rung_dist = rung_distance(rung_peaks, it.y, self._car_y)
                except Exception:
                    it.rung_dist = 0.0
        # rung_ok=False 但仍有峰/低置信度时保留原值进 raw/rung 诊断，供区分「无横格」与「识别置信不足」
        return Mach25RawFrame(hazards, items, self._frame_counter, True,
                              car_x=self._car_x, car_y=self._car_y, purple_screen=False, anchor_ok=anchor_ok,
                              rung_peaks=rung_peaks, rung_conf=rung_conf, rung_ok=rung_ok)

    # ------------------------------------------------------------ 紫屏 / 车锚
    @staticmethod
    def _detect_purple_screen(rgb: MatLike) -> bool:
        """M2：中心区主色紫（实测紫态像素占比 0.605，非紫帧 ≤0.41 → 阈值 0.48）。"""
        try:
            h, w = rgb.shape[:2]
            rx1, ry1, rx2, ry2 = palette.MACH25_PURPLE_ROI
            crop = rgb[int(ry1 * h):int(ry2 * h), int(rx1 * w):int(rx2 * w)]
            if crop.size == 0:
                return False
            hsv = to_hsv(crop)
            mask = in_hsv_range(hsv, palette.MACH25_PURPLE_HSV)
            return float(np.count_nonzero(mask)) / float(mask.size) >= palette.MACH25_PURPLE_MIN_FRACTION
        except Exception:
            return False

    def _update_car_anchor(self, rgb: MatLike) -> bool:
        """M1：车尾蓝焰质心作为车锚；像素数上下限（M11 按 1920×1080 基准缩放）+ y 带 + 跳变确认。

        返回 True = 本帧蓝焰实测并已采纳（或已进入 2 帧自洽候选）；False = 没测到/噪声/跳变待确认
        —— 操作层据此决定「保持上次实测车道」（0.3.9 M7）。
        """
        try:
            h, w = rgb.shape[:2]
            rx1, ry1, rx2, ry2 = palette.MACH25_CAR_ANCHOR_ROI
            x1 = max(0, int(w * rx1))
            x2 = min(w, int(w * rx2))
            y1 = max(0, int(h * ry1))
            y2 = min(h, int(h * ry2))
            if x2 - x1 < 10 or y2 - y1 < 10:
                return False
            hsv = to_hsv(rgb[y1:y2, x1:x2])
            mask = in_hsv_range(hsv, palette.MACH25_CAR_FLAME_HSV)
            n = int(np.count_nonzero(mask))
            lo, hi = car_anchor_px_bounds(w, h)
            if n < lo:
                # 0.3.9 M28：变道倾斜帧蓝焰只剩细竖条（实测 14~20px）。只在上次车锚附近 ±0.09 内采信，
                # 远离车身的蓝色怀表/装饰不满足连续性，仍会被拒。
                scale = float(w * h) / float(_REF_AREA)
                tilt_lo = max(4, int(round(palette.MACH25_CAR_ANCHOR_MIN_PX_TILT * scale)))
                if n < tilt_lo:
                    return False
                ys, xs = np.nonzero(mask)
                cx = (float(xs.mean()) + x1) / float(w)
                cy = (float(ys.mean()) + y1) / float(h)
                ylo, yhi = palette.MACH25_CAR_ANCHOR_Y_RANGE
                if not (ylo <= cy <= yhi):
                    return False
                if abs(cx - self._car_x) > palette.MACH25_CAR_ANCHOR_TILT_STEP:
                    return False
                self._car_x = cx
                self._car_y = cy
                self._car_cand = cx
                self._car_cand_n = 1
                return True
            if n > hi:
                return False
            ys, xs = np.nonzero(mask)
            cx = (float(xs.mean()) + x1) / float(w)
            cy = (float(ys.mean()) + y1) / float(h)
            ylo, yhi = palette.MACH25_CAR_ANCHOR_Y_RANGE
            if not (ylo <= cy <= yhi):
                return False
            if abs(cx - self._car_x) <= palette.MACH25_CAR_ANCHOR_MAX_STEP:
                self._car_x = cx
                self._car_y = cy
                self._car_cand = cx
                self._car_cand_n = 1
                return True
            # 跳变过大：连续 2 帧候选 x 自洽才切换锚点
            # 0.3.9 M23：除了「两帧位置接近」，也接受「两帧等速」（第二帧位移 ≈ 第一帧位移）——
            # 转向时车锚每帧横移 0.10~0.15（> AGREE=0.08），旧口径在连续快速横移期间永远凑不出「自洽」，
            # 20:30 局 20.82~21.16s 整整 0.35s anchor_ok=False，闭环看不到车已在动、次次按到 MAX。
            if self._car_cand is not None:
                agree = abs(cx - self._car_cand) <= palette.MACH25_CAR_ANCHOR_AGREE
                velocity_ok = abs((cx - self._car_cand) - (self._car_cand - self._car_x)) <= palette.MACH25_CAR_ANCHOR_AGREE
                if agree or velocity_ok:
                    self._car_cand_n += 1
                else:
                    self._car_cand_n = 1
            else:
                self._car_cand_n = 1
            self._car_cand = cx
            if self._car_cand_n >= 2:
                self._car_x = cx
                self._car_y = cy
                self._car_cand_n = 0
                self._car_cand = None
                return True
            return False
        except Exception:
            return False

    # ------------------------------------------------------------ 区域掩码
    @staticmethod
    def _road_band_mask(h: int, w: int, y_top: int, y_bottom: int, margin: float = 1.25) -> np.ndarray:
        """扫描带 ∩ 道路梯形（略放宽）的布尔掩码。"""
        mask = np.zeros((h, w), dtype=bool)
        ys = np.arange(y_top, y_bottom)
        ratios = ys / float(h)
        road = palette.MACH25_ROAD
        y_horizon = road['y_horizon']
        y_bot = road['y_bottom']
        t = np.clip((ratios - y_horizon) / max(1e-6, (y_bot - y_horizon)), 0.0, 1.0)
        half = (road['top_half'] + (road['bottom_half'] - road['top_half']) * t) * margin
        xs = np.arange(w)[None, :] / float(w)
        mask[y_top:y_bottom, :] = np.abs(xs - 0.5) <= half[:, None]
        return mask

    def _band_cached(self, h: int, w: int, y_top: int, y_bottom: int, margin: float) -> np.ndarray:
        """道路梯形掩码每帧都一样：缓存最近两档（锥 1.25 / 道具 1.1），避免每帧重算 arange+比较。"""
        key = (h, w, y_top, y_bottom, float(margin))
        cached = self._band_cache.get(key)
        if cached is not None:
            return cached
        mask = self._road_band_mask(h, w, y_top, y_bottom, margin)
        if len(self._band_cache) >= 2:
            self._band_cache.clear()
        self._band_cache[key] = mask
        return mask

    def _blobs_in_band(self, mask_u8: np.ndarray, band: np.ndarray, min_area: int, close_ksize: int = 5) -> list[Blob]:
        # 只处理梯形外接矩形内的像素：整帧 bitwise_and + 形态学是 25 马赫的主要耗时，
        # 裁完只剩约 40% 面积，10fps 下每帧能省 20~30ms。
        rows_any = np.flatnonzero(band.any(axis=1))
        cols_any = np.flatnonzero(band.any(axis=0))
        if rows_any.size == 0 or cols_any.size == 0:
            return []
        y0, y1 = int(rows_any[0]), int(rows_any[-1]) + 1
        x0, x1 = int(cols_any[0]), int(cols_any[-1]) + 1
        sub = mask_u8[y0:y1, x0:x1].copy()
        sub[~band[y0:y1, x0:x1]] = 0
        sub = morph_close(sub, close_ksize)
        sub = morph_open(sub, 3)
        return [replace(b, x=b.x + x0, y=b.y + y0) for b in find_blobs(sub, min_area=min_area)]

    @staticmethod
    def _reject_hazards_on_items(hazards: list[Hazard], items: list[TrackItem]) -> list[Hazard]:
        """0.3.10 M38：落在道具（油桶/怀表/减速牌）图标上的紫块不是尖锥。

        判定：与任一已识别道具中心横向 <0.45 道且纵向 <0.065（同一物体高度）→ 丢弃。
        真锥与道具不会叠在同一格；保留独立尖锥，只在空间重合时按假锥处理。
        """
        if not hazards or not items:
            return hazards
        kept: list[Hazard] = []
        for h in hazards:
            on_item = False
            for it in items:
                if abs(float(h.lane) - float(it.lane)) < 0.45 and abs(float(h.y) - float(it.y)) < 0.065:
                    on_item = True
                    break
            if not on_item:
                kept.append(h)
        return kept

    def _carry_missed_hazards(self, current: list[Hazard]) -> list[Hazard]:
        """0.3.10 M37：单帧丢检保持。

        12-22 13:12 局 ring t8.82 有 2 锥、t8.89 锥列表整帧清空、t8.96 三锥复现且已贴到 y=.78/.60/.45
        —— 1 帧漏检把闪避决策推迟 ~0.08s，随后三车道同时贴脸。这里把上一帧匹配不上的锥最多保留
        MACH25_HAZARD_CARRY_S（默认 100ms），不镜像/不预测，只补洞；临近车头 y≥0.88 或已过去的旧锥不再保留。
        """
        now = time.monotonic()
        prev = getattr(self, '_hazard_carry', [])
        carry_s = float(getattr(palette, 'MACH25_HAZARD_CARRY_S', 0.10))
        out = list(current)
        carried: list[tuple[Hazard, float]] = []
        for h, seen_at in prev:
            if now - seen_at > carry_s or float(h.y) >= 0.88:
                continue
            matched = any(abs(float(h.lane) - float(c.lane)) < 0.40 and abs(float(h.y) - float(c.y)) < 0.10
                          for c in current)
            if matched:
                continue
            # 不与本帧新锥构成重复
            if any(abs(float(h.lane) - float(c.lane)) < 0.30 and abs(float(h.y) - float(c.y)) < 0.04 for c in out):
                continue
            out.append(h)
            carried.append((h, seen_at))  # 保留原始 seen_at：最多续到 carry_s，不会无限续命
        self._hazard_carry = [(h, now) for h in current] + carried
        return out

    # ------------------------------------------------------------ 尖锥
    def _detect_hazards(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int,
                        min_area: int, oy: int = 0, lane: float = 0.0) -> list[Hazard]:
        band = self._band_cached(h, w, y_top, y_bottom, 1.25)[oy:oy + hsv.shape[0]]
        cone_mask = make_mask(hsv, palette.MACH25_CONE_HSV)
        blobs = self._blobs_in_band(cone_mask, band, min_area)
        entries: list[tuple[tuple[float, float], Hazard]] = []
        aspect_lo, aspect_hi = palette.MACH25_CONE_ASPECT
        near_y = float(palette.MACH25_NEAR_Y_MAX)
        scale = float(h * w) / _REF_AREA
        # 0.3.9 M31：旧代码错把 MACH25_CAR_ZONE[1]/[2] 当半宽/ y（实际是旧三元组）→ 近场真锥被全吞。
        # 新口径 (half_w_ratio, y_min)：只丢贴近车轴、很低、且面积很小的车体紫焰碎片。
        car_half, car_y = float(palette.MACH25_CAR_ZONE[0]), float(palette.MACH25_CAR_ZONE[1])
        near_gate_y = float(getattr(palette, 'MACH25_CONE_NEAR_Y_GATE', 0.60))
        near_min_area = float(getattr(palette, 'MACH25_CONE_NEAR_MIN_AREA', 500)) * scale
        max_area = float(palette.MACH25_CONE_MAX_AREA) * scale
        off_max = float(getattr(palette, 'MACH25_LANE_OFFSET_MAX', 2.8))
        min_fill = float(getattr(palette, 'MACH25_CONE_MIN_FILL', 0.0))
        for b in blobs:
            if b.area > max_area:
                continue
            # 0.3.9 M17：填充率过滤（面积 / 外接矩形）。19:26 局用户附图实测真紫锥 fill 0.45–0.56，
            # 假锥（近处蓝色怀表左下边缘、车底紫噪）fill 仅 0.05–0.17（被 M15 拓宽的紫色上段收进来）
            if b.w > 0 and b.h > 0 and b.area < min_fill * float(b.w) * float(b.h):
                continue
            x_ratio = b.cx / float(w)
            y_ratio = min(0.99, (b.bottom + oy) / float(h))  # 用锥底（更靠近车）
            # 近场整段丢弃：车头/尾焰/车灯都在这里，既躲不掉又最容易误判成锥（真机出现过恒定 y≈0.88 的假锥）
            if y_ratio >= near_y:
                continue
            # 0.3.9 M31：近场按透视尺寸过滤假锥（车尾紫焰/边角碎片只有 ~200px，真锥在 y=.73 有 5000+px）
            if y_ratio >= near_gate_y and float(b.area) < near_min_area:
                continue
            # 车体遮挡区：只丢「贴车轴 + 很低 + 小块」的尾焰碎片；大块真锥即使贴车也保留
            if (abs(x_ratio - self._car_x) < car_half and y_ratio >= car_y
                    and float(b.area) < near_min_area):
                continue
            # 形状过滤：锥是竖直的三角，过扁（速度线/条纹）或过细（扫描线）都不是
            if b.h <= 0 or b.w <= 0:
                continue
            aspect = float(b.h) / float(b.w)
            if aspect < aspect_lo or aspect > aspect_hi:
                continue
            # 0.3.9 M26：绝对车道号必须用「固定屏幕中心 + 该 y 处透视车道宽」换算：
            # lane_obj = (x - CENTER) / pitch(y)。旧式 `传入车道 + (x - car_x)/pitch(y)` 把车在车行高度
            # 的车锚 x 混进了目标的 y 透视里，车不在 0 道时系统偏差可达 0.5~0.6 道：
            # 21:14 局车在 -2.00 时真锥在 -2.07 被判成 -1.45（以为在右邻道），车在 -1.24 时真锥在
            # -1.23（正前方）被判成 -0.68 → 保命闪避反向/来回抽，最后「按了没反应」撞死。
            # 离车范围过滤也改用绝对车道（旧相对公式在车靠边时会把同车道远锥算成 >2.8 道直接丢掉）。
            abs_lane = lane_from_car_x(x_ratio, y_ratio)
            if abs(abs_lane) > off_max:
                continue   # 超出 ±2.8 条车道：墙上的紫色装饰/噪声
            key = (round(x_ratio * 50) / 50.0, round(y_ratio * 50) / 50.0)
            entries.append((key, Hazard(lane=abs_lane, y=y_ratio, kind='cone',
                                        h=float(b.h) / float(h), w=float(b.w) / float(w))))
        hazards = self._drop_static(entries)
        # 0.3.9 M32：同车道近距离合并（保留更近的一个）。旧版沿用 0.75 车道容差，把并排两锥合并成
# 中间假车道，导致本车道锥消失；改用独立 0.32 容差，只合并同一锥的重复斑块。
        hazards.sort(key=lambda z: -z.y)
        merge_lane = float(getattr(palette, 'MACH25_HAZARD_MERGE_LANE_TOL', 0.32))
        merge_y = float(getattr(palette, 'MACH25_HAZARD_MERGE_Y_TOL', 0.04))
        merged: list[Hazard] = []
        for hz in hazards:
            if any(abs(hz.lane - m.lane) < merge_lane and abs(hz.y - m.y) < merge_y for m in merged):
                continue
            merged.append(hz)
        return merged

    def _drop_static(self, entries: list[tuple[tuple, object]],
                     seen: dict | None = None, blocked: dict | None = None) -> list:
        """丢掉「钉在屏幕上不动」的斑块：路在滚动，真锥/真道具会往下走；恒定的都是背景花纹/UI。

        0.3.9 M16：锥与道具各用一套 seen/blocked 字典（默认锥；道具调用时传 _item_static_*）。
        """
        seen_map = self._static_seen if seen is None else seen
        blocked_map = self._static_blocked if blocked is None else blocked
        now = time.monotonic()
        kept: list[tuple[tuple, object]] = []
        for key, obj in entries:
            first, seen_count = seen_map.get(key, (now, 0))
            seen_count += 1
            seen_map[key] = (first, seen_count)
            if now - first >= palette.MACH25_STATIC_HAZARD_S and seen_count >= 4:
                blocked_map[key] = now + 3.0
                continue
            kept.append((key, obj))
        for key in list(seen_map):
            if now - seen_map[key][0] > 4.0:
                seen_map.pop(key, None)
        for key in list(blocked_map):
            if blocked_map[key] <= now:
                blocked_map.pop(key, None)
        return [obj for key, obj in kept if key not in blocked_map]

    # ------------------------------------------------------------ 道具
    def _detect_items(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int,
                      min_area: int, oy: int = 0, lane: float = 0.0) -> list[TrackItem]:
        band = self._band_cached(h, w, y_top, y_bottom, 1.1)[oy:oy + hsv.shape[0]]
        entries: list[tuple[tuple, TrackItem]] = []
        off_max = float(getattr(palette, 'MACH25_LANE_OFFSET_MAX', 2.8))
        near_y = float(palette.MACH25_NEAR_Y_MAX)
        car_half, car_y = float(palette.MACH25_CAR_ZONE[0]), float(palette.MACH25_CAR_ZONE[1])
        item_car_half, item_car_y = palette.MACH25_ITEM_CAR_EXCLUDE
        item_min_area = int(min_area) * 4   # 17×12~17×24 的引擎盖/路面色阶碎片一律不算真道具（真油桶/时钟远景 ≥ 20×30）
        # 0.3.10 M38 性能：道具都是远景大色块，半分辨率足够（3 套色域 inRange+形态学 13ms→约 4ms），
        # 尖锥仍保持全分辨率不漏小锥。低分辨率测试帧不降采样。
        ds = 2 if w >= 960 else 1
        if ds == 2:
            hsv_use = cv2.resize(hsv, (max(1, w // 2), max(1, hsv.shape[0] // 2)), interpolation=cv2.INTER_AREA)
            band_use = band[::2, ::2]
            area_use = max(2, item_min_area // 4)
        else:
            hsv_use, band_use, area_use = hsv, band, item_min_area
        for kind, hsv_range in (
            ('clock', palette.MACH25_CLOCK_HSV),
            ('boost', palette.MACH25_BOOST_HSV),
            ('slow_sign', palette.MACH25_SLOW_SIGN_HSV),   # M2：只记录，不进换道决策（brain 里价值 0）
        ):
            m = make_mask(hsv_use, hsv_range)
            for b in self._blobs_in_band(m, band_use, area_use, close_ksize=3):
                if b.w * ds > w * 0.18 or b.h * ds > h * 0.22:
                    continue  # 过大斑块多为界面/特效
                x_ratio = (b.cx * ds) / float(w)
                y_ratio = min(0.99, (b.bottom * ds + oy) / float(h))
                # 0.3.9 M16：与尖锥同一套近场/车体过滤 + 车头遮挡区。12-21 18:50 局绿隧道把路面色阶/引擎盖
                # 认成 boost×6/clock×2、把车尾灯认成 slow_sign×4（道具=8/12），无锥时把假道具当真目标诱导乱变道。
                if y_ratio >= near_y:
                    continue
                if abs(x_ratio - self._car_x) < car_half and y_ratio >= car_y:
                    continue
                if abs(x_ratio - self._car_x) < item_car_half and y_ratio >= item_car_y:
                    continue
                # 0.3.9 M26：道具同样用绝对车道换算（与锥同口径，不再叠加传入车道；离车范围也按绝对车道）
                abs_lane = lane_from_car_x(x_ratio, y_ratio)
                if abs(abs_lane) > off_max:
                    continue
                key = (kind, round(x_ratio * 50) / 50.0, round(y_ratio * 50) / 50.0)
                entries.append((key, TrackItem(kind=kind, lane=abs_lane, y=y_ratio)))
        # 钉在屏幕上不动的色块（路面花纹/UI）= 假道具，按种类分命名空间做静止过滤
        return self._drop_static(entries, self._item_static_seen, self._item_static_blocked)