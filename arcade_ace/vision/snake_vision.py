"""蛇对蛇视觉：棋盘定位 → 掩码占比分格 → 玩家橙色蛇识别 → SnakeState。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from cv2.typing import MatLike

from ..data import palette
from ..games.snake_brain import (
    CELL_EMPTY,
    CELL_FOOD,
    CELL_PLAYER,
    CELL_POWER,
    CELL_SOLID,
    DIR_VEC,
    SnakeState,
)
from .color_utils import find_blobs, in_hsv_range, make_mask, morph_open, to_hsv
from .grid_board import GridBoard


@dataclass
class SnakeRawFrame:
    """一帧棋盘采样结果。"""

    board: GridBoard | None = None
    labels: list[list[str]] = field(default_factory=list)
    frame_id: int = 0

    @property
    def ok(self) -> bool:
        return self.board is not None and bool(self.labels)


class SnakeVision:
    """蛇对蛇画面解析器（每个实例保存上一次棋盘以便闪烁时复用）。"""

    def __init__(self, cols_hint: int = 0, rows_hint: int = 0) -> None:
        self.cols_hint: int = int(cols_hint or 0)
        self.rows_hint: int = int(rows_hint or 0)
        self._last_board: GridBoard | None = None
        self._board_miss: int = 0
        self._frame_counter: int = 0

    # ------------------------------------------------------------ 棋盘定位
    @staticmethod
    def valid_board_rect(x: int, y: int, x2: int, y2: int, frame_w: int, frame_h: int) -> bool:
        """校验候选棋盘外接框是否符合真机棋盘的位置/大小/宽高比。"""
        bw = x2 - x
        bh = y2 - y
        if bw <= 0 or bh <= 0 or frame_w <= 0 or frame_h <= 0:
            return False
        wr_lo, wr_hi = palette.SNAKE_BOARD_WIDTH_RATIO
        hr_lo, hr_hi = palette.SNAKE_BOARD_HEIGHT_RATIO
        ar_lo, ar_hi = palette.SNAKE_BOARD_ASPECT_RATIO
        cx_lo, cx_hi = palette.SNAKE_BOARD_CX_RATIO
        cy_lo, cy_hi = palette.SNAKE_BOARD_CY_RATIO
        ratio_w = bw / float(frame_w)
        ratio_h = bh / float(frame_h)
        if not (wr_lo <= ratio_w <= wr_hi and hr_lo <= ratio_h <= hr_hi):
            return False
        if not (ar_lo <= bw / float(bh) <= ar_hi):
            return False
        cx = (x + x2) / 2.0 / float(frame_w)
        cy = (y + y2) / 2.0 / float(frame_h)
        return cx_lo <= cx <= cx_hi and cy_lo <= cy <= cy_hi

    def _detect_board(self, hsv: MatLike, gray: MatLike, frame_w: int, frame_h: int) -> GridBoard | None:
        mask = in_hsv_range(hsv, palette.SNAKE_BOARD_HSV)
        mask = morph_open(mask, 5)
        min_area = int(frame_w * frame_h * palette.SNAKE_BOARD_MIN_AREA_RATIO)
        for blob in find_blobs(mask, min_area=min_area):
            if blob.area < min_area:
                break
            if not self.valid_board_rect(blob.x, blob.y, blob.right, blob.bottom, frame_w, frame_h):
                continue
            cols = self.cols_hint if self.cols_hint > 0 else palette.SNAKE_DEFAULT_COLS
            rows = self.rows_hint if self.rows_hint > 0 else palette.SNAKE_DEFAULT_ROWS
            # 青色掩码外接框包含棋盘外圈圆角描边/辉光，按格距向內收缩，对齐真实网格
            icx = blob.w / float(cols) * palette.SNAKE_BOARD_CELL_INSET
            icy = blob.h / float(rows) * palette.SNAKE_BOARD_CELL_INSET
            ix = int(round(icx))
            iy = int(round(icy))
            rx1, ry1 = blob.x + ix, blob.y + iy
            rx2, ry2 = blob.right - ix, blob.bottom - iy
            if rx2 - rx1 < 40 or ry2 - ry1 < 40:
                continue
            # 真棋盘有周期性网格线；结算面板是平滑青色底，无网格周期 → 排除误检
            if not self._has_grid_lines(gray, rx1, ry1, rx2, ry2, cols, rows):
                continue
            return GridBoard(rx1, ry1, rx2, ry2, rows=rows, cols=cols)
        return None

    @staticmethod
    def _has_grid_lines(gray: MatLike, x1: int, y1: int, x2: int, y2: int,
                        cols: int, rows: int) -> bool:
        """检查区域内是否存在与格距一致的纵横网格线周期（排除结算面板等平滑背景）。"""
        part = gray[y1:y2, x1:x2]
        if part.size == 0:
            return False
        f = part.astype(np.float32)
        col_profile = np.mean(f, axis=0)
        row_profile = np.mean(f, axis=1)
        col_corr = _grid_periodicity(col_profile, (x2 - x1) / float(cols))
        row_corr = _grid_periodicity(row_profile, (y2 - y1) / float(rows))
        return col_corr >= 0.30 and row_corr >= 0.30

    # ------------------------------------------------------------ 采样
    def analyze(self, rgb: MatLike) -> SnakeRawFrame:
        self._frame_counter += 1
        hsv = to_hsv(rgb)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        frame_h, frame_w = hsv.shape[:2]
        detected = self._detect_board(hsv, gray, frame_w, frame_h)
        if detected is None:
            # 棋盘短暂被特效遮挡时沿用上一帧棋盘；连续多帧都检测不到则作废（可能已进结算）
            self._board_miss += 1
            if self._last_board is None or self._board_miss >= 12:
                self._last_board = None
                return SnakeRawFrame(None, [], self._frame_counter)
            board = self._last_board
        else:
            self._board_miss = 0
            self._last_board = detected
            board = detected

        board_mask = in_hsv_range(hsv, palette.SNAKE_BOARD_HSV)
        player_mask = in_hsv_range(hsv, palette.SNAKE_PLAYER_HSV)
        food_mask = make_mask(hsv, palette.SNAKE_FOOD_HSV)
        power_mask = make_mask(hsv, palette.SNAKE_POWER_HSV)

        ii_board = cv2.integral(board_mask)
        ii_player = cv2.integral(player_mask)
        ii_food = cv2.integral(food_mask)
        ii_power = cv2.integral(power_mask)

        labels: list[list[str]] = []
        for r in range(board.rows):
            row_labels: list[str] = []
            for c in range(board.cols):
                x1, y1, x2, y2 = board.cell_rect(r, c, margin=palette.SNAKE_CELL_MARGIN)
                x1, x2 = max(0, min(frame_w, x1)), max(0, min(frame_w, x2))
                y1, y2 = max(0, min(frame_h, y1)), max(0, min(frame_h, y2))
                if x2 <= x1 or y2 <= y1:
                    row_labels.append('EMPTY')
                    continue
                if _rect_frac(ii_player, x1, y1, x2, y2) >= palette.SNAKE_PLAYER_MIN_FRACTION:
                    row_labels.append('PLAYER')
                elif _rect_frac(ii_food, x1, y1, x2, y2) >= palette.SNAKE_FOOD_MIN_FRACTION:
                    row_labels.append('FOOD')
                elif _rect_frac(ii_power, x1, y1, x2, y2) >= palette.SNAKE_POWER_MIN_FRACTION:
                    row_labels.append('POWER')
                elif 1.0 - _rect_frac(ii_board, x1, y1, x2, y2) >= palette.OCCUPIED_FRACTION:
                    row_labels.append('SOLID')
                else:
                    row_labels.append('EMPTY')
            labels.append(row_labels)
        return SnakeRawFrame(board, labels, self._frame_counter)

    # ------------------------------------------------------------ 状态构建
    def build_state(self, raw: SnakeRawFrame, prev_state: SnakeState | None = None) -> SnakeState | None:
        """把采样帧转成策略层需要的 SnakeState；玩家蛇不可识别时返回 None。"""
        if not raw.ok or raw.board is None:
            return None
        board = raw.board
        player_cells: set[tuple[int, int]] = set()
        for r in range(board.rows):
            for c in range(board.cols):
                if raw.labels[r][c] == 'PLAYER':
                    player_cells.add((r, c))
        if len(player_cells) < 2:
            return None

        # 头选择：结合上一帧蛇头连续性
        prev_head = prev_state.player_body[0] if (prev_state is not None and prev_state.player_body) else None
        endpoints = [p for p in player_cells if self._neighbor_count(p, player_cells) <= 1]
        pool = endpoints if endpoints else list(player_cells)
        if prev_head is not None:
            head = min(pool, key=lambda p: abs(p[0] - prev_head[0]) + abs(p[1] - prev_head[1]))
        else:
            # 单机开局：玩家蛇位于底部中央、朝上，蛇头是纵向端点中最靠上的那个
            head = min(pool, key=lambda p: (p[0], p[1]))

        # 蛇身顺序：从蛇头在玩家格内沿四邻接一路串下去
        body: list[tuple[int, int]] = [head]
        visited = {head}
        cur = head
        while True:
            nxt = None
            for dr, dc in DIR_VEC:
                nb = (cur[0] + dr, cur[1] + dc)
                if nb in player_cells and nb not in visited:
                    nxt = nb
                    break
            if nxt is None:
                break
            visited.add(nxt)
            body.append(nxt)
            cur = nxt

        # 方向：优先用相邻两帧蛇头位移判断；蛇头未移动（同格）时用身体朝向
        direction = int(DIR_VEC.index((-1, 0)))  # 默认朝上（开局朝向）
        if prev_state is not None:
            direction = int(prev_state.direction)
            if prev_head is not None:
                delta = (head[0] - prev_head[0], head[1] - prev_head[1])
                if delta in DIR_VEC:
                    direction = DIR_VEC.index(delta)
        if len(body) >= 2 and (prev_head is None or head == prev_head):
            delta = (body[0][0] - body[1][0], body[0][1] - body[1][1])
            if delta in DIR_VEC:
                direction = DIR_VEC.index(delta)

        grid = [[CELL_EMPTY] * board.cols for _ in range(board.rows)]
        for r in range(board.rows):
            for c in range(board.cols):
                label = raw.labels[r][c]
                if (r, c) in player_cells:
                    grid[r][c] = CELL_PLAYER
                elif label == 'FOOD':
                    grid[r][c] = CELL_FOOD
                elif label == 'POWER':
                    grid[r][c] = CELL_POWER
                elif label in ('OCC', 'SOLID'):
                    grid[r][c] = CELL_SOLID
                else:
                    grid[r][c] = CELL_EMPTY

        return SnakeState(
            rows=board.rows,
            cols=board.cols,
            grid=grid,
            player_body=body,
            direction=int(direction),
            invincible=False,  # 无敌状态由操作层按画面特征处理；这里保守按非无敌规划
            length=max(1, len(player_cells)),
            frame_id=raw.frame_id,
        )

    @staticmethod
    def _neighbor_count(pos: tuple[int, int], cells: set[tuple[int, int]]) -> int:
        cnt = 0
        for dr, dc in DIR_VEC:
            if (pos[0] + dr, pos[1] + dc) in cells:
                cnt += 1
        return cnt


def _grid_periodicity(profile: np.ndarray, pitch: float) -> float:
    """一维亮度曲线在格距附近滞后处的最大自相关系数（网格线周期性越强越接近 1）。"""
    n = int(profile.shape[0])
    if pitch <= 2 or n < int(pitch * 3):
        return 0.0
    k = 7
    kernel = np.ones(k, dtype=np.float32) / float(k)
    padded = np.pad(profile.astype(np.float32), k // 2, mode='edge')
    smooth = np.convolve(padded, kernel, mode='valid')
    p = profile.astype(np.float32) - smooth
    lo = max(4, int(pitch * 0.80))
    hi = min(n - 4, int(pitch * 1.25) + 1)
    best = 0.0
    for lag in range(lo, hi + 1):
        a = p[:-lag]
        b = p[lag:]
        denom = float(np.sqrt(np.dot(a, a) * np.dot(b, b)))
        if denom <= 1e-6:
            continue
        corr = float(np.dot(a, b)) / denom
        if corr > best:
            best = corr
    return best


def _rect_frac(integral: MatLike, x1: int, y1: int, x2: int, y2: int) -> float:
    """由积分图 O(1) 求矩形区域内掩码前景占比（掩码取值 0/255）。"""
    area = (x2 - x1) * (y2 - y1)
    if area <= 0:
        return 0.0
    total = (
        int(integral[y2, x2]) - int(integral[y1, x2])
        - int(integral[y2, x1]) + int(integral[y1, x1])
    )
    return total / (255.0 * area)