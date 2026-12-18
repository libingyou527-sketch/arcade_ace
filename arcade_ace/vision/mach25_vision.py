"""25马赫视觉：透视线车道坐标换算 + 尖锥/道具检测 → Mach25RawFrame。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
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

    def analyze(self, rgb: MatLike) -> Mach25RawFrame:
        self._frame_counter += 1
        h, w = rgb.shape[:2]
        if h < 100 or w < 100:
            return Mach25RawFrame(frame_id=self._frame_counter)
        hsv = to_hsv(rgb)

        y_top = int(h * palette.MACH25_SCAN_Y_TOP)
        y_bottom = int(h * palette.MACH25_SCAN_Y_BOTTOM)
        min_area = max(12, int(palette.MACH25_MIN_BLOB_AREA * (h * w) / _REF_AREA))

        hazards = self._detect_hazards(hsv, h, w, y_top, y_bottom, min_area)
        items = self._detect_items(hsv, h, w, y_top, y_bottom, min_area)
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

    def _blobs_in_band(self, mask_u8: np.ndarray, band: np.ndarray, min_area: int, close_ksize: int = 5) -> list[Blob]:
        m = mask_u8.copy()
        m[~band] = 0
        m = morph_close(m, close_ksize)
        m = morph_open(m, 3)
        return find_blobs(m, min_area=min_area)

    # ------------------------------------------------------------ 尖锥
    def _detect_hazards(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int, min_area: int) -> list[Hazard]:
        band = self._road_band_mask(h, w, y_top, y_bottom)
        cone_mask = make_mask(hsv, palette.MACH25_CONE_HSV)
        blobs = self._blobs_in_band(cone_mask, band, min_area)
        hazards: list[Hazard] = []
        for b in blobs:
            x_ratio = b.cx / float(w)
            y_ratio = min(0.99, b.bottom / float(h))  # 用锥底（更靠近车）
            lane = x_ratio_to_lane(x_ratio, y_ratio, self.lane_count)
            hazards.append(Hazard(lane=lane, y=y_ratio, kind='cone'))
        # 同车道近距离合并（保留更近的一个）
        hazards.sort(key=lambda z: -z.y)
        merged: list[Hazard] = []
        for hz in hazards:
            if any(abs(hz.lane - m.lane) < palette.MACH25_HAZARD_LANE_TOLERANCE and abs(hz.y - m.y) < 0.06 for m in merged):
                continue
            merged.append(hz)
        return merged

    # ------------------------------------------------------------ 道具
    def _detect_items(self, hsv: MatLike, h: int, w: int, y_top: int, y_bottom: int, min_area: int) -> list[TrackItem]:
        band = self._road_band_mask(h, w, y_top, y_bottom, margin=1.1)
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
                y_ratio = min(0.99, b.bottom / float(h))
                lane = x_ratio_to_lane(b.cx / float(w), y_ratio, self.lane_count)
                items.append(TrackItem(kind=kind, lane=lane, y=y_ratio))
        return items