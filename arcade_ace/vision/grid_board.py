"""网格棋盘定位与网格尺寸估计。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from cv2.typing import MatLike

from .color_utils import median_hsv_in_box


@dataclass(frozen=True)
class GridBoard:
    """矩形棋盘 + 行列数。坐标系为实际截图像素。"""

    x1: int
    y1: int
    x2: int
    y2: int
    rows: int
    cols: int

    @property
    def width(self) -> int:
        return max(1, self.x2 - self.x1)

    @property
    def height(self) -> int:
        return max(1, self.y2 - self.y1)

    @property
    def cell_w(self) -> float:
        return self.width / float(self.cols)

    @property
    def cell_h(self) -> float:
        return self.height / float(self.rows)

    def in_bounds(self, r: int, c: int) -> bool:
        return 0 <= r < self.rows and 0 <= c < self.cols

    def cell_rect(self, r: int, c: int, margin: float = 0.0) -> tuple[int, int, int, int]:
        """单元格像素矩形 (x1, y1, x2, y2)；margin 为相对格宽/格高的内缩比例。"""
        cx1 = self.x1 + c * self.cell_w
        cy1 = self.y1 + r * self.cell_h
        mx = self.cell_w * margin
        my = self.cell_h * margin
        return (int(round(cx1 + mx)), int(round(cy1 + my)),
                int(round(cx1 + self.cell_w - mx)), int(round(cy1 + self.cell_h - my)))

    def cell_center(self, r: int, c: int) -> tuple[int, int]:
        x1, y1, x2, y2 = self.cell_rect(r, c)
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def sample_hsv(self, hsv: MatLike, r: int, c: int, inner_margin: float = 0.25) -> tuple[int, int, int]:
        x1, y1, x2, y2 = self.cell_rect(r, c, margin=inner_margin)
        return median_hsv_in_box(hsv, x1, y1, x2, y2)


def estimate_pitch(profile: np.ndarray, min_pitch: int = 8, max_pitch: int = 110) -> int | None:
    """从一维梯度投影（周期性尖峰）用自相关估计格距。"""
    n = int(profile.shape[0])
    if n < min_pitch * 3:
        return None
    p = profile.astype(np.float64)
    p = p - p.mean()
    if float(np.dot(p, p)) <= 1e-9:
        return None
    upper = min(max_pitch, n // 3)
    best_p: int | None = None
    best_val = 0.0
    for pitch in range(max(2, min_pitch), upper + 1):
        a = p[:-pitch]
        b = p[pitch:]
        val = float(np.dot(a, b) / max(1, len(a)))
        if val > best_val:
            best_val = val
            best_p = pitch
    if best_p is None:
        return None
    return int(best_p)


def estimate_grid_counts(gray: MatLike, x1: int, y1: int, x2: int, y2: int,
                         min_pitch: int = 8, max_pitch: int = 110) -> tuple[int, int] | None:
    """根据棋盘区域灰度图估计 (rows, cols)。失败返回 None。"""
    part = gray[y1:y2, x1:x2]
    if part.size == 0:
        return None
    f = part.astype(np.float32)
    # 列方向梯度投影 → 竖直网格线周期
    gx = np.mean(np.abs(np.diff(f, axis=1)), axis=0)
    gy = np.mean(np.abs(np.diff(f, axis=0)), axis=1)
    pitch_x = estimate_pitch(gx, min_pitch=min_pitch, max_pitch=max_pitch)
    pitch_y = estimate_pitch(gy, min_pitch=min_pitch, max_pitch=max_pitch)
    if pitch_x is None or pitch_y is None:
        return None
    cols = int(round((x2 - x1) / pitch_x))
    rows = int(round((y2 - y1) / pitch_y))
    if not (6 <= cols <= 80 and 5 <= rows <= 80):
        return None
    return rows, cols


def build_board(rect: tuple[int, int, int, int], gray: MatLike,
                cols_hint: int = 0, rows_hint: int = 0) -> GridBoard | None:
    """由棋盘矩形构建 GridBoard：优先使用配置的行列数，否则自动估计。"""
    x1, y1, x2, y2 = rect
    if x2 - x1 < 40 or y2 - y1 < 40:
        return None
    if cols_hint > 0 and rows_hint > 0:
        return GridBoard(x1, y1, x2, y2, rows=int(rows_hint), cols=int(cols_hint))
    est = estimate_grid_counts(gray, x1, y1, x2, y2)
    if est is not None:
        rows, cols = est
        if rows_hint > 0:
            rows = int(rows_hint)
        if cols_hint > 0:
            cols = int(cols_hint)
        return GridBoard(x1, y1, x2, y2, rows=rows, cols=cols)
    # 估计失败：使用常见默认值（蛇 30x25 / 由调用方提示覆盖）
    return None