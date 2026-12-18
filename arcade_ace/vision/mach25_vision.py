"""25马赫视觉：透视线车道坐标换算 + 尖锥/道具检测 → Mach25RawFrame。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import time
from cv2.typing import MatLike

from ..data import palette
from ..games.mach25_brain import Hazard, TrackItem
from .color_utils import Blob, find_blobs, make_mask, morph_close, morph_open, to_hsv

# 基准分辨率（用于按画面面积缩放最小斑块阈值）
_REF_AREA = 1920.0 * 1080.0


# ------------------------------------------------------------ 透视投影工具
def half_width_ratio(y_ratio: float) -> float:
    """给定归一化 y，返回该处道路半宽占画面宽度的比例（线性透视近似）。"""
    road = palette.MACH25_ROAD
    y_horizon = road['y_horizon']
    y_bottom = road['y_bottom']
    t = (y_ratio - y_horizon) / max(1e-6, (y_bottom - y_horizon))
    t = max(0.0, min(1.0, t))
    return road['top_half'] + (road['bottom_half'] - road['top_half']) * t


def x_ratio_to_lane(x_ratio: float, y_ratio: float, lane_count: int) -> float:
    """把归一化屏幕 x 映射到车道坐标（0 为中央车道，负左正右）。"""
    lane_count = max(1, int(lane_count))
    half = max(1e-4, half_width_ratio(y_ratio))
    pos = (x_ratio - 0.5) / half
    pos = max(-1.35, min(1.35, pos))
    i_float = (pos + 1.0) * 0.5 * lane_count - 0.5
    return i_float - (lane_count // 2)


def lane_to_x_ratio(lane: float, y_ratio: float, lane_count: int) -> float:
    """车道坐标 → 归一化屏幕 x（视觉层/调试叠加使用）。"""
    lane_count = max(1, int(lane_count))
    i_float = lane + (lane_count // 2)
    pos = (i_float + 0.5) / lane_count * 2.0 - 1.0
    return 0.5 + pos * half_width_ratio(y_ratio)


@dataclass
class Mach25RawFrame:
    hazards: list[Hazard] = field(default_factory=list)
    items: list[TrackItem] = field(default_factory=list)
    frame_id: int = 0
    ok: bool = False


class Mach25Vision:
    """25马赫画面解析器。"""

    def __init__(self, lane_count: int = 5) -> None:
        self.lane_count: int = max(2, int(lane_count))
        self._frame_counter: int = 0
        # 静止假锥过滤：记录每个屏幕位置第一次出现的时间与出现次数
        self._static_seen: dict[tuple[float, float], tuple[float, int]] = {}
        self._static_blocked: dict[tuple[float, float], float] = {}
        self._band_cache: dict[tuple[int, int, int, int, float], np.ndarray] = {}

    def analyze(self, rgb: MatLike) -> Mach25RawFrame:
        self._frame_counter += 1
        h, w = rgb.shape[:2]
        if h < 100 or w < 100:
            return Mach25RawFrame(frame_id=self._frame_counter)

        y_top = int(h * palette.MACH25_SCAN_Y_TOP)
        y_bottom = int(h * palette.MACH25_SCAN_Y_BOTTOM)
        min_area = max(12, int(palette.MACH25_MIN_BLOB_AREA * (h * w) / _REF_AREA))
        # 只对扫描带做 HSV：整帧 cvtColor 是这里最贵的一步，裁掉上下 45% 直接省一半
        oy = max(0, y_top - 24)
        oy_end = min(h, y_bottom + 12)
        hsv = to_hsv(rgb[oy:oy_end])

        hazards = self._detect_hazards(hsv, h, w, y_top, y_bottom, min_area, oy)
        items = self._detect_items(hsv, h, w, y_top, y_bottom, min_area, oy)
        return Mach25RawFrame(hazards, items, self._frame_counter, True)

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

    # ------------------------------------------------------------ 尖锥
    def _detect_hazards(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int,
                        min_area: int, oy: int = 0) -> list[Hazard]:
        band = self._band_cached(h, w, y_top, y_bottom, 1.25)[oy:oy + hsv.shape[0]]
        cone_mask = make_mask(hsv, palette.MACH25_CONE_HSV)
        blobs = self._blobs_in_band(cone_mask, band, min_area)
        hazards: list[Hazard] = []
        aspect_lo, aspect_hi = palette.MACH25_CONE_ASPECT
        near_y = float(palette.MACH25_NEAR_Y_MAX)
        car_x, car_half, car_y = palette.MACH25_CAR_ZONE
        for b in blobs:
            x_ratio = b.cx / float(w)
            y_ratio = min(0.99, (b.bottom + oy) / float(h))  # 用锥底（更靠近车）
            # 近场整段丢弃：车头/尾焰/车灯都在这里，既躲不掉又最容易误判成锥（真机出现过恒定 y≈0.88 的假锥）
            if y_ratio >= near_y:
                continue
            if abs(x_ratio - car_x) < car_half and y_ratio >= car_y:
                continue
            # 形状过滤：锥是竖直的三角，过扁（速度线/条纹）或过细（扫描线）都不是
            if b.h <= 0 or b.w <= 0:
                continue
            aspect = float(b.h) / float(b.w)
            if aspect < aspect_lo or aspect > aspect_hi:
                continue
            lane = x_ratio_to_lane(x_ratio, y_ratio, self.lane_count)
            hazards.append(Hazard(lane=lane, y=y_ratio, kind='cone'))
        hazards = self._drop_static(hazards)
        # 同车道近距离合并（保留更近的一个）
        hazards.sort(key=lambda z: -z.y)
        merged: list[Hazard] = []
        for hz in hazards:
            if any(abs(hz.lane - m.lane) < palette.MACH25_HAZARD_LANE_TOLERANCE and abs(hz.y - m.y) < 0.06 for m in merged):
                continue
            merged.append(hz)
        return merged

    def _drop_static(self, hazards: list[Hazard]) -> list[Hazard]:
        """丢掉「钉在屏幕上不动」的斑块：路在滚动，真锥会往下走；恒定的都是背景花纹/UI。"""
        now = time.monotonic()
        kept: list[Hazard] = []
        for hz in hazards:
            key = (round(hz.lane * 2) / 2.0, round(hz.y * 20) / 20.0)
            first, seen_count = self._static_seen.get(key, (now, 0))
            seen_count += 1
            self._static_seen[key] = (first, seen_count)
            if now - first >= palette.MACH25_STATIC_HAZARD_S and seen_count >= 4:
                self._static_blocked[key] = now + 3.0
                continue
            kept.append(hz)
        for key in list(self._static_seen):
            if now - self._static_seen[key][0] > 4.0:
                self._static_seen.pop(key, None)
        for key in list(self._static_blocked):
            if self._static_blocked[key] <= now:
                self._static_blocked.pop(key, None)
        self._static_blocked = {k: v for k, v in self._static_blocked.items() if v > now}
        return [hz for hz in kept
                if (round(hz.lane * 2) / 2.0, round(hz.y * 20) / 20.0) not in self._static_blocked]

    # ------------------------------------------------------------ 道具
    def _detect_items(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int,
                      min_area: int, oy: int = 0) -> list[TrackItem]:
        band = self._band_cached(h, w, y_top, y_bottom, 1.1)[oy:oy + hsv.shape[0]]
        items: list[TrackItem] = []
        for kind, hsv_range in (
            ('clock', palette.MACH25_CLOCK_HSV),
            ('boost', palette.MACH25_BOOST_HSV),
            ('slow', palette.MACH25_SLOW_HSV),
        ):
            m = make_mask(hsv, hsv_range)
            for b in self._blobs_in_band(m, band, min_area, close_ksize=3):
                if b.w > w * 0.18 or b.h > h * 0.22:
                    continue  # 过大斑块多为界面/特效
                y_ratio = min(0.99, (b.bottom + oy) / float(h))
                lane = x_ratio_to_lane(b.cx / float(w), y_ratio, self.lane_count)
                items.append(TrackItem(kind=kind, lane=lane, y=y_ratio))
        return items