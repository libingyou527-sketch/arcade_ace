"""怪奇旅伴视觉：俯视角战场前景分割 → 相对玩家坐标的威胁/拾取物列表。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from cv2.typing import MatLike

from ..data import palette
from ..games.brigade_brain import Pickup, Threat
from .color_utils import find_blobs, morph_close, morph_open, to_hsv, median_hsv_in_box

_REF_AREA = 1920.0 * 1080.0
_PLAYER_EXCLUDE_RADIUS = 0.055  # 归一化屏幕距离内视为玩家本体


@dataclass
class BrigadeRawFrame:
    threats: list[Threat] = field(default_factory=list)
    pickups: list[Pickup] = field(default_factory=list)
    frame_id: int = 0
    ok: bool = False


class BrigadeVision:
    """怪奇旅伴战斗画面解析器（近似方案：所有非背景前景斑块按位置/颜色归类）。"""

    def __init__(self, player_center: tuple[float, float] = palette.BRIGADE_PLAYER_CENTER) -> None:
        self.player_center: tuple[float, float] = (float(player_center[0]), float(player_center[1]))
        self._frame_counter: int = 0

    def analyze(self, rgb: MatLike) -> BrigadeRawFrame:
        self._frame_counter += 1
        h, w = rgb.shape[:2]
        if h < 120 or w < 120:
            return BrigadeRawFrame(frame_id=self._frame_counter)

        x1 = int(w * palette.BRIGADE_ARENA_ROI[0])
        y1 = int(h * palette.BRIGADE_ARENA_ROI[1])
        x2 = int(w * palette.BRIGADE_ARENA_ROI[2])
        y2 = int(h * palette.BRIGADE_ARENA_ROI[3])
        roi = rgb[y1:y2, x1:x2]
        if roi.size == 0:
            return BrigadeRawFrame(frame_id=self._frame_counter)
        rh, rw = roi.shape[:2]

        # 1) 背景色：取 ROI 四条边带的逐通道中位数（地面占比最大的颜色）
        border = np.concatenate([
            roi[0:max(1, rh // 12), :, :].reshape(-1, 3),
            roi[:, 0:max(1, rw // 12), :].reshape(-1, 3),
        ], axis=0)
        bg = np.median(border, axis=0)

        # 2) 前景掩码：与背景色欧氏距离超过阈值
        diff = roi.astype(np.int32) - bg.astype(np.int32)[None, None, :]
        dist = np.sqrt((diff * diff).sum(axis=2))
        fg = (dist > palette.BRIGADE_BG_DISTANCE).astype(np.uint8) * 255
        fg = morph_open(fg, 3)
        fg = morph_close(fg, 5)

        scale = (h * w) / _REF_AREA
        min_area = max(10, int(palette.BRIGADE_BLOB_MIN_AREA * scale))
        max_area = int(palette.BRIGADE_BLOB_MAX_AREA * scale)
        blobs = find_blobs(fg, min_area=min_area)

        hsv_roi = to_hsv(roi)
        threats: list[Threat] = []
        pickups: list[Pickup] = []
        pcx, pcy = self.player_center
        # 纵横比校正，使归一化 dx/dy 在屏幕上近似等比
        aspect = float(w) / float(h)
        arena_area = float(rh * rw)

        for b in blobs:
            if b.area > max_area:
                continue
            # ROI 内归一化坐标 → 全屏归一化坐标
            cx = (x1 + b.cx) / float(w)
            cy = (y1 + b.cy) / float(h)
            dx = cx - pcx
            dy = cy - pcy

            # 3) 剔除玩家本体：位于玩家中心附近的大斑块
            if math.hypot(dx, dy * aspect) < _PLAYER_EXCLUDE_RADIUS * max(1.0, aspect * 0.6):
                continue
            # 与玩家中心距离（纵横比校正后，单位为屏幕宽度）
            d = math.hypot(dx, dy * aspect)
            if d > max(palette.BRIGADE_THREAT_RADIUS, palette.BRIGADE_PICKUP_RADIUS):
                continue

            # 4) 颜色判定：金黄色小斑块 → 拾取物（金币/糖果/蛋），其余 → 威胁
            hh, ss, vv = median_hsv_in_box(hsv_roi, b.x + b.w // 4, b.y + b.h // 4, b.x + (b.w * 3) // 4, b.y + (b.h * 3) // 4)
            is_gold = 12 <= hh <= 40 and ss >= 80 and vv >= 140
            area_frac = b.area / max(1.0, arena_area)
            if is_gold and area_frac <= 0.02:
                if d <= palette.BRIGADE_PICKUP_RADIUS:
                    pickups.append(Pickup(dx, dy * aspect, weight=1.0))
                continue

            if d <= palette.BRIGADE_THREAT_RADIUS:
                # 越近 / 越大 → 权重越高
                weight = 0.6 + 1.6 * (1.0 - d / palette.BRIGADE_THREAT_RADIUS) + min(1.0, area_frac * 40.0)
                threats.append(Threat(dx, dy * aspect, weight=weight))

        return BrigadeRawFrame(threats, pickups, self._frame_counter, True)