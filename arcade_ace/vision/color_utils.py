"""OpenCV 颜色 / 连通域基础工具。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from cv2.typing import MatLike

from ..data.palette import HSV


def to_hsv(rgb: MatLike) -> MatLike:
    """RGB → OpenCV HSV（H 0-179, S/V 0-255）。"""
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)


def in_hsv_range(hsv: MatLike, hsv_range: HSV) -> np.ndarray:
    lo, hi = hsv_range
    return cv2.inRange(hsv, np.array(lo, dtype=np.uint8), np.array(hi, dtype=np.uint8))


def make_mask(hsv: MatLike, ranges: tuple[HSV, ...] | HSV) -> np.ndarray:
    """对单个或多个 HSV 区间取并集掩码（uint8 0/255）。"""
    if ranges and isinstance(ranges[0][0], int):
        ranges = (ranges,)  # type: ignore[assignment]
    mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
    for r in ranges:  # type: ignore[union-attr]
        mask |= in_hsv_range(hsv, r)
    return mask


def morph_open(mask: np.ndarray, ksize: int = 3) -> np.ndarray:
    kernel = np.ones((ksize, ksize), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)


def morph_close(mask: np.ndarray, ksize: int = 5) -> np.ndarray:
    kernel = np.ones((ksize, ksize), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)


@dataclass(frozen=True)
class Blob:
    """连通域外接矩形。"""

    x: int
    y: int
    w: int
    h: int
    area: int

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def right(self) -> int:
        return self.x + self.w


def find_blobs(mask: np.ndarray, min_area: int = 30) -> list[Blob]:
    """返回所有面积 ≥ min_area 的连通域（按面积降序）。"""
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    blobs: list[Blob] = []
    for cnt in contours:
        area = int(cv2.contourArea(cnt))
        if area < min_area:
            continue
        x, y, w, h = cv2.boundingRect(cnt)
        blobs.append(Blob(int(x), int(y), int(w), int(h), area))
    blobs.sort(key=lambda b: b.area, reverse=True)
    return blobs


def largest_blob(mask: np.ndarray, min_area: int = 200) -> Blob | None:
    blobs = find_blobs(mask, min_area=min_area)
    return blobs[0] if blobs else None


def mask_ratio(mask: np.ndarray, x1: int, y1: int, x2: int, y2: int) -> float:
    """矩形区域内非零像素占比。"""
    h, w = mask.shape[:2]
    x1, y1 = max(0, min(w, x1)), max(0, min(h, y1))
    x2, y2 = max(0, min(w, x2)), max(0, min(h, y2))
    area = (x2 - x1) * (y2 - y1)
    if area <= 0:
        return 0.0
    return float(np.count_nonzero(mask[y1:y2, x1:x2])) / float(area)


def median_hsv_in_box(hsv: MatLike, x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, int]:
    """区域 HSV 中位数（区域为空时返回 (0,0,0)）。"""
    h, w = hsv.shape[:2]
    x1, y1 = max(0, min(w, int(x1))), max(0, min(h, int(y1)))
    x2, y2 = max(0, min(w, int(x2))), max(0, min(h, int(y2)))
    if x2 <= x1 or y2 <= y1:
        return (0, 0, 0)
    part = hsv[y1:y2, x1:x2].reshape(-1, 3)
    med = np.median(part, axis=0)
    return int(med[0]), int(med[1]), int(med[2])


def hsv_matches(hsv_val: tuple[int, int, int], hsv_range: HSV) -> bool:
    """单个 HSV 点是否落在区间内。"""
    h, s, v = hsv_val
    lo, hi = hsv_range
    return lo[0] <= h <= hi[0] and lo[1] <= s <= hi[1] and lo[2] <= v <= hi[2]


def hsv_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """HSV 加权距离（H 按环形处理，权重放大）。"""
    dh = abs(a[0] - b[0])
    dh = min(dh, 180 - dh)
    ds = a[1] - b[1]
    dv = a[2] - b[2]
    return float((dh * 2.0) ** 2 + (ds * 0.25) ** 2 + (dv * 0.25) ** 2) ** 0.5