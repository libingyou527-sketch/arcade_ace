"""噬魂犬3 视觉：7×9 固定网格 → 颜色占比快速分类（方块/石榴/犬/障碍）→ HoundsRawFrame。

真机实测（1920×1080）棋盘为 7 列 × 9 行、每格约 116px，格区位于 x≈454..1266、y≈20..1070。
旧版本误用 9×9 网格且 ROI 纵向下移，狗永远落不到正确格子里，导致脑模块一直返回 wait(no_dog)。
本实现按实测网格直接切格，并对整块棋盘只做一次 HSV 转换 + 各颜色 inRange + 积分图 O(1) 占比。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from cv2.typing import MatLike

from ..data import palette
from ..games.hounds_brain import HoundCell
from .color_utils import in_hsv_range, to_hsv
from .grid_board import GridBoard


@dataclass
class HoundsHud:
    """右侧 HUD 的 OCR 解析结果（缺失字段保持 None，沿用旧值）。"""

    energy: float | None = None
    lives: int | None = None
    depth: int | None = None
    score: int | None = None


_DIGIT_FIX = {'O': '0', 'o': '0', 'l': '1', 'I': '1', '|': '1', 'S': '5', 'B': '8', 'Z': '2', 'D': '0'}


def _to_int(text: str) -> int | None:
    digits = ''.join(ch if ch.isdigit() else _DIGIT_FIX.get(ch, '') for ch in text)
    if not digits or len(digits) > 9:
        return None
    return int(digits)


def parse_hounds_hud(words: list[tuple[str, float, float]]) -> HoundsHud:
    """把 HUD 区域 OCR 词表解析成能量/生命/深度/分数。

    words: [(text, cx, cy)]；不依赖第三方库，便于单测。
    """
    hud = HoundsHud()
    for text, _cx, _cy in words:
        t = text.strip()
        if not t:
            continue
        val = _to_int(t)
        if val is None:
            continue
        low = t.lower()
        if 'depth' in low or '深度' in t:
            hud.depth = val
        elif 'score' in low or '分数' in t or '得分' in t:
            hud.score = val
        elif '能量' in t or 'energy' in low:
            if 0 <= val <= 150:
                hud.energy = float(val)
        elif ('命' in t or '×' in t or 'x' in low) and 1 <= val <= 9:
            hud.lives = val
        elif val >= 1000:
            if hud.score is None:
                hud.score = val
        elif 0 < val <= 120 and hud.energy is None:
            hud.energy = float(val)
    return hud


@dataclass
class HoundsRawFrame:
    """一帧噬魂犬棋盘采样结果。"""

    board: GridBoard | None = None
    grid: list[list[int]] = field(default_factory=list)
    dog_pos: tuple[int, int] | None = None
    laser_cols: tuple[int, ...] = ()
    frame_id: int = 0

    @property
    def ok(self) -> bool:
        return self.board is not None and bool(self.grid)


@dataclass(frozen=True)
class _HoundsGeom:
    board: GridBoard
    boxes: tuple[tuple[int, int, int, int], ...]


class HoundsVision:
    """噬魂犬画面解析器（固定 7×9 网格，单帧只处理棋盘裁剪区）。"""

    def __init__(self, cols: int = palette.HOUNDS_DEFAULT_COLS, rows: int = palette.HOUNDS_DEFAULT_ROWS) -> None:
        self.cols: int = max(4, int(cols or palette.HOUNDS_DEFAULT_COLS))
        self.rows: int = max(4, int(rows or palette.HOUNDS_DEFAULT_ROWS))
        self._frame_counter: int = 0
        self._geom_key: tuple[int, int] | None = None
        self._geom: _HoundsGeom | None = None

    # ------------------------------------------------------------ 网格
    def _geom_for(self, frame_w: int, frame_h: int) -> _HoundsGeom | None:
        key = (frame_w, frame_h)
        if self._geom_key == key and self._geom is not None:
            return self._geom
        rx1r, ry1r, rx2r, ry2r = palette.HOUNDS_BOARD_ROI
        x1 = max(0, min(frame_w, int(round(frame_w * rx1r))))
        y1 = max(0, min(frame_h, int(round(frame_h * ry1r))))
        x2 = max(0, min(frame_w, int(round(frame_w * rx2r))))
        y2 = max(0, min(frame_h, int(round(frame_h * ry2r))))
        if x2 - x1 < 60 or y2 - y1 < 60:
            return None
        board = GridBoard(x1, y1, x2, y2, rows=self.rows, cols=self.cols)
        boxes: list[tuple[int, int, int, int]] = []
        bw, bh = x2 - x1, y2 - y1
        for r in range(self.rows):
            for c in range(self.cols):
                ax1, ay1, ax2, ay2 = board.cell_rect(r, c, margin=0.05)
                ax1 = max(0, min(bw, ax1 - x1))
                ax2 = max(0, min(bw, ax2 - x1))
                ay1 = max(0, min(bh, ay1 - y1))
                ay2 = max(0, min(bh, ay2 - y1))
                boxes.append((ax1, ay1, ax2, ay2))
        geom = _HoundsGeom(board=board, boxes=tuple(boxes))
        self._geom_key = key
        self._geom = geom
        return geom

    # ------------------------------------------------------------ 采样
    def analyze(self, rgb: MatLike) -> HoundsRawFrame:
        self._frame_counter += 1
        if rgb is None or getattr(rgb, 'ndim', 0) != 3 or rgb.shape[2] < 3:
            return HoundsRawFrame(None, [], None, (), self._frame_counter)
        frame_h, frame_w = rgb.shape[:2]
        geom = self._geom_for(frame_w, frame_h)
        if geom is None:
            return HoundsRawFrame(None, [], None, (), self._frame_counter)
        board = geom.board
        crop = rgb[board.y1:board.y2, board.x1:board.x2]
        hsv = to_hsv(crop)

        white = in_hsv_range(hsv, palette.HOUNDS_WHITE_HSV)
        red_lo = in_hsv_range(hsv, palette.HOUNDS_RED_HSV[0])
        red_hi = in_hsv_range(hsv, palette.HOUNDS_RED_HSV[1])
        red = cv2.bitwise_or(red_lo, red_hi)
        blue = in_hsv_range(hsv, palette.HOUNDS_BLUE_HSV)
        purple = in_hsv_range(hsv, palette.HOUNDS_PURPLE_HSV)
        bg = in_hsv_range(hsv, palette.HOUNDS_BG_HSV)
        laser = in_hsv_range(hsv, palette.HOUNDS_LASER_HSV)

        ii_white = cv2.integral(white)
        ii_red = cv2.integral(red)
        ii_blue = cv2.integral(blue)
        ii_purple = cv2.integral(purple)
        ii_bg = cv2.integral(bg)

        flat = [int(HoundCell.EMPTY)] * (self.rows * self.cols)
        dog_idx = -1
        dog_score = 0.0
        for idx, (x1, y1, x2, y2) in enumerate(geom.boxes):
            if x2 <= x1 or y2 <= y1:
                continue
            area = float((x2 - x1) * (y2 - y1))
            wf = _integral_frac(ii_white, x1, y1, x2, y2, area)
            rf = _integral_frac(ii_red, x1, y1, x2, y2, area)
            bf = _integral_frac(ii_blue, x1, y1, x2, y2, area)
            pf = _integral_frac(ii_purple, x1, y1, x2, y2, area)
            bgf = _integral_frac(ii_bg, x1, y1, x2, y2, area)

            # 噬魂犬：白色主体 + 红色耳/角，白色明显多于红色（区别于白块/红块/石榴/斯巴达）
            strict = (wf >= palette.HOUNDS_DOG_WHITE_MIN
                      and rf >= palette.HOUNDS_DOG_RED_MIN
                      and wf >= rf * 1.1)
            relax = (wf >= palette.HOUNDS_DOG_RELAX_WHITE_MIN
                     and rf >= palette.HOUNDS_DOG_RELAX_RED_MIN
                     and wf >= rf * 0.9)
            if strict or relax:
                score = wf + rf * 2.0 + (0.5 if strict else 0.0)
                if score > dog_score:
                    dog_score = score
                    dog_idx = idx
                # 仍做常规分类作为非狗格兜底；最终只把最高分候选格标为 DOG

            if wf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_WHITE)
            elif rf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_RED)
            elif bf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_BLUE)
            elif pf >= palette.HOUNDS_PURPLE_MIN:
                flat[idx] = int(HoundCell.BLOCK_PURPLE)
            elif (rf >= palette.HOUNDS_SPARTAN_RED_MIN
                  and pf >= palette.HOUNDS_SPARTAN_PURPLE_MIN
                  and wf < 0.14 and rf < 0.35):
                flat[idx] = int(HoundCell.SPARTAN)
            elif (rf >= palette.HOUNDS_POMEGRANATE_RED_MIN
                  and wf >= palette.HOUNDS_POMEGRANATE_WHITE_MIN
                  and pf < 0.07 and wf < 0.15):
                flat[idx] = int(HoundCell.POMEGRANATE)
            elif bgf >= palette.HOUNDS_EMPTY_BG_MIN:
                flat[idx] = int(HoundCell.EMPTY)
            else:
                # 未知占格按硬块处理，避免策略误判为可落入的空格
                flat[idx] = int(HoundCell.HARD)

        dog_pos: tuple[int, int] | None = None
        if dog_idx >= 0:
            flat[dog_idx] = int(HoundCell.DOG)
            dog_pos = (dog_idx // self.cols, dog_idx % self.cols)

        grid = [flat[r * self.cols:(r + 1) * self.cols] for r in range(self.rows)]
        laser_cols = self._detect_laser_cols(board, laser)
        return HoundsRawFrame(board, grid, dog_pos, laser_cols, self._frame_counter)

    @staticmethod
    def _detect_laser_cols(board: GridBoard, laser_mask: np.ndarray) -> tuple[int, ...]:
        """检测贯穿整个棋盘的竖直激光列（深层关卡机制）。"""
        cols: list[int] = []
        bh = laser_mask.shape[0]
        bw = laser_mask.shape[1]
        for c in range(board.cols):
            x1, _, x2, _ = board.cell_rect(0, c, margin=0.25)
            lx1 = max(0, min(bw, x1 - board.x1))
            lx2 = max(0, min(bw, x2 - board.x1))
            if lx2 <= lx1:
                continue
            col = laser_mask[0:bh, lx1:lx2]
            if col.size == 0:
                continue
            frac = float(np.count_nonzero(col)) / float(col.size)
            if frac >= palette.HOUNDS_LASER_COL_FRACTION:
                cols.append(c)
        return tuple(cols)


def _integral_frac(ii: MatLike, x1: int, y1: int, x2: int, y2: int, area: float) -> float:
    """由 0/255 掩码的积分图 O(1) 求矩形前景占比。"""
    if area <= 0:
        return 0.0
    total = (int(ii[y2, x2]) - int(ii[y1, x2]) - int(ii[y2, x1]) + int(ii[y1, x1]))
    return total / (255.0 * area)