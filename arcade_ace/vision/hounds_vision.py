"""噬魂犬3 视觉：棋盘网格定位 → 单元格分类（方块/石榴/犬/障碍）→ HoundsRawFrame。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from cv2.typing import MatLike

from ..data import palette
from ..games.hounds_brain import HoundCell
from .color_utils import find_blobs, hsv_matches, in_hsv_range, median_hsv_in_box, to_hsv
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


class HoundsVision:
    """噬魂犬画面解析器。"""

    def __init__(self, cols: int = palette.HOUNDS_DEFAULT_COLS, rows: int = palette.HOUNDS_DEFAULT_ROWS) -> None:
        self.cols: int = max(4, int(cols or palette.HOUNDS_DEFAULT_COLS))
        self.rows: int = max(4, int(rows or palette.HOUNDS_DEFAULT_ROWS))
        self._frame_counter: int = 0

    # ------------------------------------------------------------ 棋盘定位
    def _locate_board(self, rgb: MatLike, hsv: MatLike) -> GridBoard | None:
        h, w = rgb.shape[:2]
        # 1) 默认布局 ROI
        rx1 = int(w * palette.HOUNDS_BOARD_ROI[0])
        ry1 = int(h * palette.HOUNDS_BOARD_ROI[1])
        rx2 = int(w * palette.HOUNDS_BOARD_ROI[2])
        ry2 = int(h * palette.HOUNDS_BOARD_ROI[3])
        if rx2 - rx1 < 80 or ry2 - ry1 < 80:
            return None

        # 2) 用方块连通域细化格距（方块是亮且高饱和的方形斑块）
        blocks_mask = in_hsv_range(hsv, ((0, 70, 150), (179, 255, 255)))
        # 只取 ROI 内部
        sub = blocks_mask[ry1:ry2, rx1:rx2]
        blobs = find_blobs(sub, min_area=int(h * w * palette.HOUNDS_BLOB_MIN_AREA_RATIO))
        widths = [b.w for b in blobs if 0.6 <= (b.w / max(1, b.h)) <= 1.6]
        pitch: float | None = None
        if len(widths) >= 3:
            widths.sort()
            med = float(widths[len(widths) // 2])
            expected_w = (rx2 - rx1) / self.cols
            if expected_w > 0 and abs(med - expected_w) / expected_w <= palette.HOUNDS_PITCH_MAX_RATIO:
                pitch = med

        if pitch is None:
            return GridBoard(rx1, ry1, rx2, ry2, rows=self.rows, cols=self.cols)

        # 有可信格距：保持 ROI 的底部与水平中心不变，按方形格重建
        cx = (rx1 + rx2) / 2.0
        bw = pitch * self.cols
        x1 = int(round(cx - bw / 2.0))
        x2 = int(round(cx + bw / 2.0))
        bh = pitch * self.rows
        y1 = int(round(ry2 - bh))
        y2 = ry2
        # 越界修正
        y1 = max(0, y1)
        x1 = max(0, x1)
        x2 = min(w, x2)
        return GridBoard(x1, y1, x2, y2, rows=self.rows, cols=self.cols)

    # ------------------------------------------------------------ 采样
    def analyze(self, rgb: MatLike) -> HoundsRawFrame:
        self._frame_counter += 1
        hsv = to_hsv(rgb)
        board = self._locate_board(rgb, hsv)
        if board is None:
            return HoundsRawFrame(None, [], None, (), self._frame_counter)

        bg_mask = in_hsv_range(hsv, palette.HOUNDS_BG_HSV)
        white_mask = in_hsv_range(hsv, ((0, 0, 195), (179, 70, 255)))
        red_mask = in_hsv_range(hsv, ((0, 130, 150), (12, 255, 255)))
        purple_white_mask = in_hsv_range(hsv, palette.HOUNDS_LASER_HSV)

        grid: list[list[int]] = []
        dog_pos: tuple[int, int] | None = None
        dog_best = 0.0
        for r in range(board.rows):
            row: list[int] = []
            for c in range(board.cols):
                x1, y1, x2, y2 = board.cell_rect(r, c)
                cell_h, cell_w = y2 - y1, x2 - x1
                if cell_h <= 0 or cell_w <= 0:
                    row.append(int(HoundCell.EMPTY))
                    continue
                area = float(cell_h * cell_w)
                bg_frac = float(np.count_nonzero(bg_mask[y1:y2, x1:x2])) / area
                occ_frac = 1.0 - bg_frac
                if occ_frac < palette.HOUNDS_PARTIAL_MIN_FRACTION:
                    row.append(int(HoundCell.EMPTY))
                    continue
                white_frac = float(np.count_nonzero(white_mask[y1:y2, x1:x2])) / area
                red_frac = float(np.count_nonzero(red_mask[y1:y2, x1:x2])) / area

                # 噬魂犬：白色主体 + 红色耳/角，占满程度中等（不会填满整格）
                if white_frac >= palette.HOUNDS_DOG_WHITE_MIN and red_frac >= palette.HOUNDS_DOG_RED_MIN and occ_frac < 0.9:
                    row.append(int(HoundCell.DOG))
                    dog_score = white_frac + red_frac
                    if dog_score > dog_best:
                        dog_best = dog_score
                        dog_pos = (r, c)
                    continue

                hh, ss, vv = median_hsv_in_box(hsv, x1 + cell_w // 4, y1 + cell_h // 4,
                                               x2 - cell_w // 4, y2 - cell_h // 4)
                if occ_frac >= palette.HOUNDS_FULL_TILE_FRACTION:
                    row.append(self._classify_full_tile(hh, ss, vv))
                else:
                    # 非满格：红粉小斑块 → 石榴，其余 → 其他道具/未知
                    if hh <= 14 or hh >= 165:
                        row.append(int(HoundCell.POMEGRANATE))
                    else:
                        row.append(int(HoundCell.OTHER))
            grid.append(row)

        laser_cols = self._detect_laser_cols(board, purple_white_mask)
        return HoundsRawFrame(board, grid, dog_pos, laser_cols, self._frame_counter)

    @staticmethod
    def _classify_full_tile(h: int, s: int, v: int) -> int:
        """满格方块按 HSV 分类。"""
        rules = palette.HOUNDS_CELL_RULES
        # 白块：低饱和高亮
        if s <= 70 and v >= 195:
            return int(HoundCell.BLOCK_WHITE)
        for label, rng in rules:
            if hsv_matches((h, s, v), rng):
                if label == 'RED':
                    return int(HoundCell.BLOCK_RED)
                if label == 'BLUE':
                    return int(HoundCell.BLOCK_BLUE)
                if label == 'PURPLE':
                    return int(HoundCell.BLOCK_PURPLE)
                if label == 'WHITE':
                    return int(HoundCell.BLOCK_WHITE)
                if label == 'SPARTAN':
                    return int(HoundCell.SPARTAN)
        # 暗色低饱和 → 不可破坏硬块
        if v < 120 or s < 50:
            return int(HoundCell.HARD)
        return int(HoundCell.OTHER)

    @staticmethod
    def _detect_laser_cols(board: GridBoard, laser_mask: np.ndarray) -> tuple[int, ...]:
        """检测贯穿整个棋盘的竖直激光列（深层关卡机制）。"""
        cols: list[int] = []
        for c in range(board.cols):
            x1, _, x2, _ = board.cell_rect(0, c)
            col = laser_mask[board.y1:board.y2, x1:x2]
            if col.size == 0:
                continue
            frac = float(np.count_nonzero(col)) / float(col.size)
            if frac >= palette.HOUNDS_LASER_COL_FRACTION:
                cols.append(c)
        return tuple(cols)