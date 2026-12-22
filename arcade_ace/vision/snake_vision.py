"""蛇对蛇视觉：棋盘定位 → 掩码占比分格 → 白眼定位蛇头与朝向 → SnakeState。"""

from __future__ import annotations

import math
import time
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

# 0.3.8 S3：彩虹无敌态硬超时（实测彩虹约 2.5s）。到点强制退出 invincible（转 inv_uncertain），
# 不能靠 inv_evidence 恒真无限续；「头在动」从进入彩虹后第 2 帧起判（进入瞬间同格是正常的）。
INV_MAX_S = 3.0
INV_STILL_MAX_FRAMES = 2
# 0.3.8 S2：连续这么多帧没有任何「外推 1 格/2 格」候选 → 允许一次重同步候选（单独计分，不与正常候选混排）
HEAD_RESYNC_AFTER = 3


@dataclass
class SnakeRawFrame:
    """一帧棋盘采样结果。"""

    board: GridBoard | None = None
    labels: list[list[str]] = field(default_factory=list)
    frame_id: int = 0
    # 蛇头格 (row, col)
    head_cell: tuple[int, int] | None = None
    # 连续蛇头坐标 (x=列, y=行)，格子中心为整数；眼睛定位时按领先偏移校正
    head_pos: tuple[float, float] | None = None
    # 蛇头朝向（0=上,1=右,2=下,3=左，与 snake_brain 一致）
    head_dir: int | None = None
    # 是否由白色眼睛定位到蛇头（否则可能是端点兜底）
    eyes_detected: bool = False
    # 本帧识别到的玩家蛇身格数（诊断日志用）
    player_cell_count: int = 0
    # 0.3.8 S2：本帧蛇头来自「重同步候选」（连续多帧无正常候选后单独开出，诊断/日志用）
    head_resync: bool = False
    # 0.3.9 S19：本帧识别到的刺球格（2×2 红球；已标 SOLID，这里额外留坐标给诊断环缓冲）
    spike_cells: list[tuple[int, int]] = field(default_factory=list)
    # 0.3.9 S11：纯 SOLID 格上的眼对（敌蛇头）归这里，不再「先当玩家头再被拒」
    enemy_heads: list[tuple[int, int, int]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.board is not None and bool(self.labels)


@dataclass(frozen=True)
class _HeadObs:
    """蛇头观测。"""

    row: int
    col: int
    x: float
    y: float
    direction: int
    by_eyes: bool = True


def _glow_near_mask(anchor: MatLike, cell_w: float, cell_h: float) -> MatLike:
    """光晕邻域掩码（0.3.9 S30 向下偏移椭圆）：锚点左右 ±CONTEXT 格、上 UP 格、下 DOWN 格。"""
    rx = max(1, int(round(float(palette.SNAKE_GLOW_CONTEXT_CELLS) * float(cell_w))))
    half_y = 0.5 * (float(palette.SNAKE_GLOW_UP_CELLS) + float(palette.SNAKE_GLOW_DOWN_CELLS))
    ry = max(1, int(round(half_y * float(cell_h))))
    shift = int(round(0.5 * (float(palette.SNAKE_GLOW_DOWN_CELLS) - float(palette.SNAKE_GLOW_UP_CELLS))
                      * float(cell_h)))
    h, w = anchor.shape[:2]
    # 0.3.9 S17b：大核膨胀（~101×101）在 962×844 棋盘上要 ~75ms，把整帧视觉拖到 ~90–110ms、帧率掉到 6.2fps，
    # 与格周期（快 141ms）混叠 → 门控失步、转向晚到。先在 ~240px 缩略图上膨胀再最近邻放大回原尺寸：
    # 性能 <1ms，语义仍是「锚点周围 ~radius 像素」；小图（合成单测/极小棋盘 scale=1）走原路径保持逐像素精确。
    scale = int(round(max(h, w) / 240.0))
    if scale <= 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rx + 1, 2 * ry + 1))
        near = cv2.dilate(anchor, kernel)
    else:
        sw, sh = max(1, w // scale), max(1, h // scale)
        small = cv2.resize(anchor, (sw, sh), interpolation=cv2.INTER_AREA)
        small = np.where(small > 0, np.uint8(255), np.uint8(0))
        rx_s = max(1, int(math.ceil(rx / float(scale))))
        ry_s = max(1, int(math.ceil(ry / float(scale))))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * rx_s + 1, 2 * ry_s + 1))
        near = cv2.dilate(small, kernel)
        near = cv2.resize(near, (w, h), interpolation=cv2.INTER_NEAREST)
    if 0 < shift < h:
        shifted = np.zeros_like(near)
        shifted[shift:] = near[:-shift]
        near = shifted
    return near


def glow_background_mask(hsv_crop: MatLike, food_mask: MatLike, power_mask: MatLike,
                         cell_w: float, cell_h: float) -> MatLike:
    """0.3.9 S17/S30：金豆/道具光晕掩码 —— 只保留紧邻食物/道具（向下偏移椭圆邻域）的低饱和高亮像素。

    S15 把全棋盘任意低饱和高亮都当「背景」，能消掉金豆正下方的假 SOLID；但离金豆很远的
    白色高光 / 淡色障碍 / 闪白特效也会被算成背景 → 可能出现假 EMPTY（把 SOLID 抹掉）。
    S17 把光晕限定在食物/道具（FOOD ∪ POWER）锚点附近；S30 改为向下偏移椭圆（金豆光晕主要在正下方），
    避免把锚点上方 1.5 格的淡色真障碍也抹成 EMPTY。
    """
    glow = cv2.inRange(hsv_crop, palette.SNAKE_GLOW_HSV[0], palette.SNAKE_GLOW_HSV[1])
    if cv2.countNonZero(glow) == 0:
        return glow
    anchor = cv2.bitwise_or(food_mask, power_mask)
    if cv2.countNonZero(anchor) == 0:
        return np.zeros_like(glow)
    near = _glow_near_mask(anchor, cell_w, cell_h)
    return cv2.bitwise_and(glow, near)


def _anchor_neighborhood(cells: set[tuple[int, int]], board: GridBoard) -> set[tuple[int, int]]:
    """食物/道具锚点及其 8 邻域（S30：靠近锚点的新 SOLID 需 2 帧确认）。"""
    out: set[tuple[int, int]] = set()
    for r, c in cells:
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = r + dr, c + dc
                if board.in_bounds(rr, cc):
                    out.add((rr, cc))
    return out


class SnakeVision:
    """蛇对蛇画面解析器（每个实例保存上一次棋盘以便特效遮挡时短暂复用）。"""

    def __init__(self, cols_hint: int = 0, rows_hint: int = 0) -> None:
        self.cols_hint: int = int(cols_hint or 0)
        self.rows_hint: int = int(rows_hint or 0)
        self._last_board: GridBoard | None = None
        self._frame_counter: int = 0
        # 缓存当前棋盘对应的局部采样框（相对裁剪区），每帧只做积分图 O(1) 查表
        self._cell_boxes: list[tuple[int, int, int, int]] = []
        self._cell_boxes_key: tuple[int, ...] | None = None
        self._eye_boxes: list[tuple[int, int, int, int]] = []
        self._eye_boxes_key: tuple[int, ...] | None = None
        # 0.3.9 S30：光晕 near 缓存（食物/道具锚点不动就复用）；刺球静态记忆；SOLID 时域确认
        self._glow_near_key: tuple | None = None
        self._glow_near: MatLike | None = None
        self._spike_pending: dict[frozenset, int] = {}
        self._spike_memory: set[tuple[int, int]] = set()
        self._solid_cells: set[tuple[int, int]] = set()
        self._solid_seen: dict[tuple[int, int], int] = {}
        self._solid_miss: dict[tuple[int, int], int] = {}
        self.last_stage_ms: dict[str, float] = {}
        self.last_work_scale: float = 1.0
        # 无敌（彩色蛇身）态带迟滞：彩虹配色逐帧在橙/紫/蓝/金绿之间循环，逐帧判定会抖动
        self._inv_on: bool = False
        self._inv_enter: int = 0
        self._inv_exit: int = 0
        # 食物/道具确认票：同一格连续 N 帧都有食物色才采纳（彩虹蛇身、眼睛高光、浮字只闪一帧）
        self._food_seen: dict[tuple[int, int], int] = {}
        # 0.3.8 S2：蛇头连续未命中计数 + 重同步次数（诊断）
        self._head_miss_streak: int = 0
        self.head_resyncs: int = 0
        # 0.3.8 S3：彩虹无敌态计时（硬超时 / 蛇头不动 → inv_uncertain）
        self._inv_since: float = 0.0
        self._inv_frames: int = 0
        self._inv_still: int = 0
        self._inv_uncertain: bool = False
        self._inv_locked: bool = False
        # 0.3.9 S11：本帧被归为「敌蛇头」的纯 SOLID 眼对候选 [(row, col, dir)]
        self._enemy_eye_heads: list[tuple[int, int, int]] = []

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
            # 青色掩码外接框包含棋盘外圈圆角描边/辉光，按格距向内收缩，对齐真实网格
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

    @staticmethod
    def hud_playing(rgb: MatLike) -> bool:
        """顶部计分板（深色底 + 青色数字）是否存在，用于区分对局进行中与结算/切出画面。"""
        if rgb is None or getattr(rgb, 'ndim', 0) != 3 or rgb.shape[2] < 3:
            return True
        h, w = rgb.shape[:2]
        x1r, y1r, x2r, y2r = palette.SNAKE_HUD_ROI
        x1 = max(0, min(w, int(x1r * w / 1920.0)))
        x2 = max(0, min(w, int(x2r * w / 1920.0)))
        y1 = max(0, min(h, int(y1r * h / 1080.0)))
        y2 = max(0, min(h, int(y2r * h / 1080.0)))
        if x2 <= x1 or y2 <= y1:
            return True
        roi = rgb[y1:y2, x1:x2]
        ink_lo, ink_hi = palette.SNAKE_HUD_INK_RGB
        dark_lo, dark_hi = palette.SNAKE_HUD_DARK_RGB
        ink = cv2.inRange(roi, ink_lo, ink_hi)
        dark = cv2.inRange(roi, dark_lo, dark_hi)
        total = float(roi.shape[0] * roi.shape[1])
        if total <= 0:
            return True
        ink_ratio = float(np.count_nonzero(ink)) / total
        dark_ratio = float(np.count_nonzero(dark)) / total
        return (ink_ratio >= palette.SNAKE_HUD_INK_MIN_RATIO
                and dark_ratio >= palette.SNAKE_HUD_DARK_MIN_RATIO)

    # ------------------------------------------------------------ 掩码
    @staticmethod
    def _player_mask(rgb: MatLike, hsv: MatLike) -> np.ndarray:
        """橙色玩家蛇掩码：HSV 橙区间（实测已能区分红/黄/粉敌蛇与金豆，省去整幅 RGB 转换）。"""
        return in_hsv_range(hsv, palette.SNAKE_PLAYER_HSV)

    def _work_boxes_for(self, board: GridBoard, bx1: int, by1: int,
                        crop_w: int, crop_h: int, work_w: int, work_h: int) -> list[tuple[int, int, int, int]]:
        """S30：工作图（0.5× 或原图）坐标下的格子采样框（内缩 SNAKE_CELL_MARGIN）。"""
        key = (board.x1, board.y1, board.x2, board.y2, bx1, by1, crop_w, crop_h, work_w, work_h)
        if self._cell_boxes_key == key and self._cell_boxes:
            return self._cell_boxes
        sx = work_w / float(max(1, crop_w))
        sy = work_h / float(max(1, crop_h))
        boxes: list[tuple[int, int, int, int]] = []
        for r in range(board.rows):
            for c in range(board.cols):
                x1, y1, x2, y2 = board.cell_rect(r, c, margin=palette.SNAKE_CELL_MARGIN)
                x1 = max(0, min(work_w, int(round((x1 - bx1) * sx))))
                x2 = max(0, min(work_w, int(round((x2 - bx1) * sx))))
                y1 = max(0, min(work_h, int(round((y1 - by1) * sy))))
                y2 = max(0, min(work_h, int(round((y2 - by1) * sy))))
                boxes.append((x1, y1, x2, y2))
        self._cell_boxes = boxes
        self._cell_boxes_key = key
        return boxes

    def _eye_boxes_for(self, board: GridBoard, bx1: int, by1: int,
                       crop_w: int, crop_h: int) -> list[tuple[int, int, int, int]]:
        """S30：眼白连通域 ROI 候选格（全分辨率；向外扩 12% 格边，保证跨格的双眼不被裁掉）。"""
        key = (board.x1, board.y1, board.x2, board.y2, bx1, by1, crop_w, crop_h)
        if self._eye_boxes_key == key and self._eye_boxes:
            return self._eye_boxes
        boxes: list[tuple[int, int, int, int]] = []
        for r in range(board.rows):
            for c in range(board.cols):
                x1, y1, x2, y2 = board.cell_rect(r, c, margin=-0.12)
                x1, x2 = max(0, min(crop_w, x1 - bx1)), max(0, min(crop_w, x2 - bx1))
                y1, y2 = max(0, min(crop_h, y1 - by1)), max(0, min(crop_h, y2 - by1))
                boxes.append((x1, y1, x2, y2))
        self._eye_boxes = boxes
        self._eye_boxes_key = key
        return boxes

    def _glow_background_cached(self, hsv: MatLike, food_mask: MatLike, power_mask: MatLike,
                                cell_w: float, cell_h: float) -> MatLike:
        """S30：光晕掩码 + near 邻域缓存；0.3.9 S31-2a：无食物/道具锚点直接返回空掩码（当前帧无新锚点，不会漏新食物）。"""
        anchor = cv2.bitwise_or(food_mask, power_mask)
        if cv2.countNonZero(anchor) == 0:
            return np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = cv2.inRange(hsv, palette.SNAKE_GLOW_HSV[0], palette.SNAKE_GLOW_HSV[1])
        if cv2.countNonZero(glow) == 0:
            return glow
        tiny = cv2.resize(anchor, (32, 32), interpolation=cv2.INTER_AREA)
        key = (hsv.shape[0], hsv.shape[1], int(round(cell_w * 100)), int(round(cell_h * 100)),
               tiny.tobytes())
        if key != self._glow_near_key or self._glow_near is None or self._glow_near.shape != glow.shape:
            self._glow_near_key = key
            self._glow_near = _glow_near_mask(anchor, cell_w, cell_h)
        return cv2.bitwise_and(glow, self._glow_near)

    def _update_spike_memory(self, spike_fracs: dict[tuple[int, int], float],
                             board: GridBoard) -> set[tuple[int, int]]:
        """S19b/S30：刺球 2×2 整块判定 + 连续 2 帧确认后写入本局静态障碍记忆。"""
        blocks: set[frozenset] = set()
        for (r, c) in spike_fracs:
            block = ((r, c), (r, c + 1), (r + 1, c), (r + 1, c + 1))
            if not all(board.in_bounds(*p) and p in spike_fracs for p in block):
                continue
            mean = sum(spike_fracs[p] for p in block) / 4.0
            if mean >= palette.SNAKE_SPIKE_BLOCK_MEAN_MIN:
                blocks.add(frozenset(block))
        pending: dict[frozenset, int] = {}
        for block in blocks:
            cnt = self._spike_pending.get(block, 0) + 1
            if cnt >= palette.SNAKE_SPIKE_CONFIRM_FRAMES:
                self._spike_memory.update(block)
            else:
                pending[block] = cnt
        self._spike_pending = pending
        return {p for p in self._spike_memory if board.in_bounds(p[0], p[1])}

    def _clear_solid(self, r: int, c: int) -> None:
        key = (r, c)
        self._solid_cells.discard(key)
        self._solid_seen.pop(key, None)
        self._solid_miss.pop(key, None)

    def _solid_occupied(self, r: int, c: int, occ_clean: float, occ_raw: float,
                        near_anchor: bool) -> bool:
        """S30：占格 SOLID 时域确认。

        - 扣掉光晕后仍占格：靠近食物/道具的新 SOLID 需连续 2 帧确认（防残留光晕单帧造墙），其余立即 SOLID；
        - 只有不扣光晕才占格（光晕把淡色障碍吃掉了）：已确认的 SOLID 保持，绝不凭光晕新造墙；
        - 真正空了：连续 2 帧才释放 SOLID 记忆（防单帧遮挡/高光闪断）。
        """
        key = (r, c)
        if occ_clean >= palette.OCCUPIED_FRACTION:
            self._solid_miss.pop(key, None)
            cnt = self._solid_seen.get(key, 0) + 1
            self._solid_seen[key] = cnt
            if (cnt >= palette.SNAKE_SOLID_CONFIRM_FRAMES or not near_anchor
                    or key in self._solid_cells
                    or occ_clean >= palette.SNAKE_SOLID_STRONG_FRACTION):
                self._solid_cells.add(key)
                return True
            return False
        self._solid_seen.pop(key, None)
        if occ_raw >= palette.OCCUPIED_FRACTION:
            self._solid_miss.pop(key, None)
            return key in self._solid_cells
        if key in self._solid_cells:
            miss = self._solid_miss.get(key, 0) + 1
            self._solid_miss[key] = miss
            if miss >= palette.SNAKE_SOLID_CONFIRM_FRAMES:
                self._solid_cells.discard(key)
                self._solid_miss.pop(key, None)
                return False
            return True
        self._solid_miss.pop(key, None)
        return False

    def _eye_blobs_for_labels(self, rgb_crop: MatLike, board: GridBoard, labels: list[list[str]],
                              bx1: int, by1: int, crop_w: int, crop_h: int) -> list[tuple[float, float, int]]:
        """S30：眼白只在 PLAYER/SOLID 候选格做连通域（ROI 限制），避免全棋盘大图 CC 开销。"""
        white = cv2.inRange(rgb_crop, palette.SNAKE_EYE_RGB_LO, (255, 255, 255))
        if cv2.countNonZero(white) == 0:
            return []
        boxes = self._eye_boxes_for(board, bx1, by1, crop_w, crop_h)
        roi = np.zeros_like(white)
        rows = min(board.rows, len(labels))
        for r in range(rows):
            row = labels[r]
            cols = min(board.cols, len(row))
            base = r * board.cols
            for c in range(cols):
                if row[c] not in ('PLAYER', 'SOLID'):
                    continue
                x1, y1, x2, y2 = boxes[base + c]
                if x2 > x1 and y2 > y1:
                    roi[y1:y2, x1:x2] = white[y1:y2, x1:x2]
        if cv2.countNonZero(roi) == 0:
            return []
        return self._eye_blobs_from_mask(roi, board)

    # ------------------------------------------------------------ 食物确认
    def _food_vote(self, r: int, c: int) -> bool:
        """同一格连续多帧都有食物/道具色才认：单帧闪过的彩虹蛇身、眼睛高光、浮字一律不算。"""
        key = (r, c)
        cnt = self._food_seen.get(key, 0) + 1
        self._food_seen[key] = cnt
        return cnt >= palette.SNAKE_FOOD_CONFIRM_FRAMES

    # ------------------------------------------------------------ 采样
    def analyze(self, rgb: MatLike, prev_state: SnakeState | None = None,
                move_only: bool = False) -> SnakeRawFrame:
        """0.3.8 S1/S2：`move_only=True`（门控失步/stale 后的兜底帧）时只接受「移动候选」——
        直接排除与 prev 蛇头同格的候选，外推一致（前 1~2 格 / 90° 转向 1 格）优先；连续
        HEAD_RESYNC_AFTER 帧都没有正常候选时，才单独开一次「重同步候选」兜底（不与正常候选混排）。

        0.3.9 S30 性能：棋盘裁剪区 ≥ SNAKE_WORK_MIN_* 时，彩色掩码/积分/光晕/食物道具连通域在
        SNAKE_WORK_SCALE(0.5×) 工作图上做（面积 1/4）；白眼与蛇头检测仍在全分辨率。各阶段耗时写
        `self.last_stage_ms`（prep/masks/blobs/cells/eyes/head），由操作层状态行输出。
        """
        self._frame_counter += 1
        t_start = time.perf_counter()
        stage: dict[str, float] = {'prep': 0.0, 'masks': 0.0, 'blobs': 0.0,
                                   'cells': 0.0, 'eyes': 0.0, 'head': 0.0}
        self.last_stage_ms = stage

        def _mark(key: str, t_prev: float) -> float:
            t_now = time.perf_counter()
            stage[key] += (t_now - t_prev) * 1000.0
            return t_now

        if rgb is None or getattr(rgb, 'ndim', 0) != 3 or rgb.shape[2] < 3:
            return SnakeRawFrame(None, [], self._frame_counter)
        frame_h, frame_w = rgb.shape[:2]
        if self._last_board is None:
            # 棋盘在整个回合中固定不变：只在进入/新回合首帧做一次全屏定位，
            # 之后每帧跳过全屏 HSV / 灰度 / 形态学 / 连通域，直接按缓存棋盘裁剪采样。
            hsv_full = to_hsv(rgb)
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            detected = self._detect_board(hsv_full, gray, frame_w, frame_h)
            if detected is None:
                return SnakeRawFrame(None, [], self._frame_counter)
            self._last_board = detected
        board = self._last_board

        bx1 = max(0, min(frame_w, board.x1))
        by1 = max(0, min(frame_h, board.y1))
        bx2 = max(0, min(frame_w, board.x2))
        by2 = max(0, min(frame_h, board.y2))
        if bx2 <= bx1 or by2 <= by1:
            return SnakeRawFrame(None, [], self._frame_counter)
        rgb_crop = rgb[by1:by2, bx1:bx2]
        crop_h, crop_w = rgb_crop.shape[:2]
        if crop_h <= 0 or crop_w <= 0:
            return SnakeRawFrame(None, [], self._frame_counter)

        work_scale = 1.0
        if (float(palette.SNAKE_WORK_SCALE) < 0.999
                and crop_w >= int(palette.SNAKE_WORK_MIN_W)
                and crop_h >= int(palette.SNAKE_WORK_MIN_H)):
            work_scale = float(palette.SNAKE_WORK_SCALE)
        self.last_work_scale = work_scale
        if work_scale < 0.999:
            work_w = max(1, int(round(crop_w * work_scale)))
            work_h = max(1, int(round(crop_h * work_scale)))
            work = cv2.resize(rgb_crop, (work_w, work_h), interpolation=cv2.INTER_AREA)
        else:
            work = rgb_crop
            work_w, work_h = crop_w, crop_h
        hsv_work = to_hsv(work)
        t = _mark('prep', t_start)

        board_mask = in_hsv_range(hsv_work, palette.SNAKE_BOARD_HSV)
        player_mask = in_hsv_range(hsv_work, palette.SNAKE_PLAYER_HSV)
        food_mask = in_hsv_range(hsv_work, palette.SNAKE_FOOD_HSV[0])
        power_mask = in_hsv_range(hsv_work, palette.SNAKE_POWER_HSV[0])
        enemy_mask = in_hsv_range(hsv_work, palette.SNAKE_ENEMY_HSV[0])
        # 0.3.9 S19：刺球（红球）单独取掩码 → 逐格占比 ≥ SNAKE_SPIKE_MIN_FRACTION 即标 SOLID 并记入 spike_cells
        spike_mask = make_mask(hsv_work, palette.SNAKE_SPIKE_HSV)
        cw_work = board.cell_w * (work_w / float(crop_w))
        ch_work = board.cell_h * (work_h / float(crop_h))
        # 0.3.9 S15/S17/S30：金豆/道具的高亮光晕在锚点向下偏移椭圆内才算背景（S17 缓存 near 掩码）
        glow_mask = self._glow_background_cached(hsv_work, food_mask, power_mask, cw_work, ch_work)
        t = _mark('masks', t)

        # 「背景」= 棋盘底色 ∪ 高亮光晕；占用占比只用剩下真正有颜色的像素算；另留一份不含光晕的积分图做时域判别
        ii_board_raw = cv2.integral(board_mask)
        ii_board = cv2.integral(cv2.bitwise_or(board_mask, glow_mask))
        ii_player = cv2.integral(player_mask)
        ii_enemy = cv2.integral(enemy_mask)
        ii_spike = cv2.integral(spike_mask)
        # 0.3.9 S20：食物/道具改用「连通域质心落格」（每颗只占质心所在 1 格），修压线/移动时位置漂移
        food_cells = self._item_blob_cells(food_mask, board, palette.SNAKE_FOOD_MIN_FRACTION,
                                           cell_w=cw_work, cell_h=ch_work)
        power_cells = self._item_blob_cells(power_mask, board, palette.SNAKE_POWER_MIN_FRACTION,
                                            cell_w=cw_work, cell_h=ch_work)
        t = _mark('blobs', t)

        # 彩虹无敌态下玩家蛇身会落进敌蛇紫/洋红色域：这一帧不做敌蛇加固，免得把自己标成墙
        invincible_ref = bool(prev_state is not None and prev_state.invincible)
        food_votes: dict[tuple[int, int], int] = {}
        boxes = self._work_boxes_for(board, bx1, by1, crop_w, crop_h, work_w, work_h)
        # 0.3.9 S19b：刺球按「2×2 整块」判定（四格都过单格门槛 + 四格均值 ≥ 块门槛）；
        # S30：连续 2 帧确认后写入本局静态障碍记忆，被蛇身/特效遮挡单帧也保持 SOLID
        spike_fracs: dict[tuple[int, int], float] = {}
        for r in range(board.rows):
            base = r * board.cols
            for c in range(board.cols):
                x1, y1, x2, y2 = boxes[base + c]
                if x2 <= x1 or y2 <= y1:
                    continue
                frac = _rect_frac(ii_spike, x1, y1, x2, y2)
                if frac >= palette.SNAKE_SPIKE_MIN_FRACTION:
                    spike_fracs[(r, c)] = frac
        spike_mem = self._update_spike_memory(spike_fracs, board)
        near_anchor = _anchor_neighborhood(food_cells | power_cells, board)
        labels: list[list[str]] = []
        player_count = 0
        for r in range(board.rows):
            row_labels: list[str] = []
            base = r * board.cols
            for c in range(board.cols):
                x1, y1, x2, y2 = boxes[base + c]
                if x2 <= x1 or y2 <= y1:
                    row_labels.append('EMPTY')
                    continue
                if (r, c) in spike_mem:
                    # 刺球 2×2 格：撞到立刻失败，显式标 SOLID（硬护栏禁入）
                    self._clear_solid(r, c)
                    row_labels.append('SOLID')
                elif _rect_frac(ii_player, x1, y1, x2, y2) >= palette.SNAKE_PLAYER_MIN_FRACTION:
                    self._clear_solid(r, c)
                    row_labels.append('PLAYER')
                    player_count += 1
                elif (not invincible_ref
                      and _rect_frac(ii_enemy, x1, y1, x2, y2) >= palette.SNAKE_ENEMY_MIN_FRACTION):
                    # 敌蛇身体：按紫色单独判一次，比「非棋盘底色占比」更稳（细蛇身容易漏判成空格）
                    self._clear_solid(r, c)
                    row_labels.append('SOLID')
                elif (r, c) in food_cells:
                    self._clear_solid(r, c)
                    food_votes[(r, c)] = 1
                    row_labels.append('FOOD' if self._food_vote(r, c) else 'EMPTY')
                elif (r, c) in power_cells:
                    self._clear_solid(r, c)
                    food_votes[(r, c)] = 1
                    row_labels.append('POWER' if self._food_vote(r, c) else 'EMPTY')
                else:
                    occ_clean = 1.0 - _rect_frac(ii_board, x1, y1, x2, y2)
                    occ_raw = 1.0 - _rect_frac(ii_board_raw, x1, y1, x2, y2)
                    if self._solid_occupied(r, c, occ_clean, occ_raw, (r, c) in near_anchor):
                        row_labels.append('SOLID')
                    else:
                        row_labels.append('EMPTY')
            labels.append(row_labels)
        spike_cells: list[tuple[int, int]] = sorted(spike_mem)
        t = _mark('cells', t)

        # 这一帧没再出现的格子票数清零：真食物不动会持续被看到，假食物（彩虹/高光/浮字）只闪一帧
        for key in list(self._food_seen):
            if key not in food_votes:
                self._food_seen.pop(key, None)

        # 定位蛇头：双眼/单眼共用同一份白色掩码连通域（只扫 PLAYER/SOLID 候选格 ROI，保留全分辨率眼睛）
        eyes = self._eye_blobs_for_labels(rgb_crop, board, labels, bx1, by1, crop_w, crop_h)
        t = _mark('eyes', t)
        # 0.3.9 S11：SOLID 格上的眼对只有在「可能是彩虹/无敌态」或「与橙色蛇身相邻」时才算玩家头候选；
        # 其余纯 SOLID 格（敌蛇白眼+紫身）归敌蛇列表 —— 真机 12-21 09:09 局就是敌蛇头 (13,18)/(13,9)
        # 被当成玩家头（len=1）每帧闪现，门控拒头 45 次后整段哑火。
        solid_count = sum(1 for row in labels for v in row if v == 'SOLID')
        rainbow_hint = bool(invincible_ref or self._inv_on or self._inv_locked)
        allow_solid = bool(rainbow_hint
                           or (prev_state is not None and prev_state.length >= 3
                               and player_count <= 1 and solid_count >= 2))
        self._enemy_eye_heads = []
        obs = self._detect_head_by_eyes(rgb_crop, board, labels, prev_state, eyes=eyes, move_only=move_only,
                                        allow_solid=allow_solid, rainbow_hint=rainbow_hint)
        if obs is None:
            obs = self._detect_head_by_single_eye(rgb_crop, board, labels, prev_state, eyes=eyes,
                                                  move_only=move_only, allow_solid=allow_solid,
                                                  rainbow_hint=rainbow_hint)
        resync = False
        if obs is None and prev_state is not None:
            # 0.3.8 S2：连续 HEAD_RESYNC_AFTER 帧无任何正常候选 → 允许一次重同步候选（单独计分）
            self._head_miss_streak += 1
            if self._head_miss_streak >= HEAD_RESYNC_AFTER:
                obs = self._detect_head_by_eyes(rgb_crop, board, labels, prev_state, eyes=eyes,
                                                move_only=False, resync=True, allow_solid=allow_solid,
                                                rainbow_hint=rainbow_hint)
                if obs is not None:
                    resync = True
                    self.head_resyncs += 1
                    self._head_miss_streak = 0
        elif obs is not None:
            self._head_miss_streak = 0
        if obs is None and prev_state is None:
            # 开局兜底极少走：只有这里才临时算全分辨率 HSV/玩家掩码
            hsv_full_crop = to_hsv(rgb_crop)
            player_full = self._player_mask(rgb_crop, hsv_full_crop)
            obs = self._fallback_initial_head(hsv_full_crop, player_full, board, labels, bx1, by1)
        _mark('head', t)

        return SnakeRawFrame(
            board=board,
            labels=labels,
            frame_id=self._frame_counter,
            head_cell=(obs.row, obs.col) if obs is not None else None,
            head_pos=(obs.x, obs.y) if obs is not None else None,
            head_dir=obs.direction if obs is not None else None,
            eyes_detected=bool(obs is not None and obs.by_eyes),
            player_cell_count=player_count,
            head_resync=resync,
            spike_cells=spike_cells,
            enemy_heads=list(self._enemy_eye_heads),
        )

    @staticmethod
    def _item_blob_cells(mask: MatLike, board: GridBoard, min_fraction: float,
                         cell_w: float | None = None,
                         cell_h: float | None = None) -> set[tuple[int, int]]:
        """0.3.9 S20：食物/道具按连通域质心落格（一颗道具只算它质心所在的 1 格）。

        旧口径逐格判占比：菱形的黄白双色块/绿色方块压在两格交界时，两格都可能过阈值（同一颗算成 2 格）
        或两格都不过阈值（闪一帧消失）——看起来就是位置漂移/偏半格。连通域面积门槛 = 该阈值 × 半格面积：
        吃掉半格以上才算一颗，碎片和噪点不算。仍走 _food_vote 两帧确认。
        S30：`cell_w/cell_h` 可传工作图（0.5×）格尺寸，掩码/面积门槛同比例缩放。
        """
        if mask is None or getattr(mask, 'size', 0) == 0:
            return set()
        cell_w = float(cell_w if cell_w is not None else board.cell_w)
        cell_h = float(cell_h if cell_h is not None else board.cell_h)
        if cell_w <= 0 or cell_h <= 0:
            return set()
        min_area = max(4.0, float(min_fraction) * cell_w * cell_h * 0.5)
        num, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        cells: set[tuple[int, int]] = set()
        for i in range(1, num):
            if float(stats[i, cv2.CC_STAT_AREA]) < min_area:
                continue
            cx, cy = centroids[i]
            c = int(cx // cell_w)
            r = int(cy // cell_h)
            if 0 <= r < board.rows and 0 <= c < board.cols:
                cells.add((r, c))
        return cells

    # ------------------------------------------------------------ 眼睛/蛇头检测
    def _eye_blobs(self, rgb: MatLike, board: GridBoard) -> list[tuple[float, float, int]]:
        """返回棋盘区域内的白色小连通域 [(cx, cy, area)]，坐标为棋盘裁剪区域局部像素。"""
        frame_h, frame_w = rgb.shape[:2]
        x1 = max(0, min(frame_w, board.x1))
        y1 = max(0, min(frame_h, board.y1))
        x2 = max(0, min(frame_w, board.x2))
        y2 = max(0, min(frame_h, board.y2))
        if x2 <= x1 or y2 <= y1:
            return []
        crop = rgb[y1:y2, x1:x2]
        if crop.ndim != 3 or crop.shape[2] < 3:
            return []
        white = cv2.inRange(crop, palette.SNAKE_EYE_RGB_LO, (255, 255, 255))
        return self._eye_blobs_from_mask(white, board)

    def _eye_blobs_from_mask(self, white: MatLike, board: GridBoard) -> list[tuple[float, float, int]]:
        """从已裁剪好的白色掩码提取眼睛大小的小连通域。"""
        if white is None or getattr(white, 'size', 0) == 0:
            return []
        num, _, stats, centroids = cv2.connectedComponentsWithStats(white, connectivity=8)
        cell_area = max(1.0, board.cell_w * board.cell_h)
        min_area = max(3, int(round(palette.SNAKE_EYE_AREA_MIN_RATIO * cell_area)))
        max_area = max(min_area + 2, int(round(palette.SNAKE_EYE_AREA_MAX_RATIO * cell_area)))
        max_dim = max(4.0, palette.SNAKE_EYE_MAX_DIM_RATIO * min(board.cell_w, board.cell_h))
        out: list[tuple[float, float, int]] = []
        for i in range(1, num):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < min_area or area > max_area:
                continue
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            if w > max_dim or h > max_dim:
                continue
            cx, cy = centroids[i]
            out.append((float(cx), float(cy), area))
        return out

    def _detect_head_by_eyes(self, rgb: MatLike, board: GridBoard, labels: list[list[str]],
                             prev_state: SnakeState | None,
                             eyes: list[tuple[float, float, int]] | None = None,
                             move_only: bool = False, resync: bool = False,
                             allow_solid: bool = True, rainbow_hint: bool = False) -> _HeadObs | None:
        if eyes is None:
            eyes = self._eye_blobs(rgb, board)
        if len(eyes) < 2:
            return None
        cell_w, cell_h = board.cell_w, board.cell_h
        gap_min = palette.SNAKE_EYE_GAP_MIN_RATIO
        gap_max = palette.SNAKE_EYE_GAP_MAX_RATIO
        prev_cell = prev_state.player_body[0] if (prev_state is not None and prev_state.player_body) else None
        # 0.3.8 S2：罚分改「距预期格」（沿旧朝向 1~2 格 + 90° 转向 1 格）；move_only 时排除同格假头
        expected = _expected_cells(prev_state) if prev_state is not None else []
        resync_max_dist = max(3, len(prev_state.player_body)) if (resync and prev_state is not None) else 0
        best_score = -1e18
        best: _HeadObs | None = None
        for i in range(len(eyes)):
            ax, ay, a_area = eyes[i]
            for j in range(i + 1, len(eyes)):
                bx, by, b_area = eyes[j]
                ux = abs(ax - bx) / cell_w
                uy = abs(ay - by) / cell_h
                minor = min(ux, uy)
                major = max(ux, uy)
                if minor > palette.SNAKE_EYE_ALIGN_RATIO:
                    continue
                if major < gap_min or major > gap_max:
                    continue
                mx = (ax + bx) / 2.0
                my = (ay + by) / 2.0
                gx = mx / cell_w - 0.5
                gy = my / cell_h - 0.5
                col = _round_half_up(gx)
                row = _round_half_up(gy)
                if not board.in_bounds(row, col):
                    continue
                if move_only and prev_cell is not None and (row, col) == prev_cell:
                    continue  # 0.3.8 S1/S2：失步兜底只接受移动候选，绝不落回同格假头
                if resync and prev_cell is not None:
                    if abs(row - prev_cell[0]) + abs(col - prev_cell[1]) > resync_max_dist:
                        continue  # 重同步候选：离 tracked 蛇头太远的不要（长度合理约束）
                if labels[row][col] not in ('PLAYER', 'SOLID'):
                    continue
                head_label = labels[row][col]
                include_solid = head_label == 'SOLID'
                if include_solid and not (rainbow_hint and allow_solid):
                    # 0.3.9 S11/S12 + 0.3.10 S34：只有「非彩虹态下纯 SOLID 格（四邻没有 PLAYER 橙身）」才归敌蛇；
                    # 头格 SOLID 但脖子是 PLAYER 的过渡帧仍可当玩家头。但后续 body_nbrs/方向只准数 PLAYER，
                    # 绝不再把 SOLID 敌蛇身体当脖子（12-22 13:09 局 allow_solid=True 时 raw [2,9] 与
                    # solid_near 同含 [2,9]，假头冻结半秒后撞墙）。
                    if _player_neighbor_count(labels, row, col) == 0:
                        allowed_e = (0, 2) if ux > uy else (1, 3)
                        ed = _direction_from_neck(labels, row, col, allowed_e, None, include_solid=True)
                        self._record_enemy_eye_head(row, col, ed)
                        continue
                    if prev_cell is not None and (
                            abs(row - prev_cell[0]) + abs(col - prev_cell[1])
                            > palette.SNAKE_SOLID_HEAD_MAX_STEP):
                        # 0.3.9 S15：SOLID 格上的白眼离上次蛇头太远（蛇每步只走 1 格）→ 金豆/障碍高光
                        continue
                    if not _solid_head_step_plausible(prev_state, row, col):
                        # 0.3.16 S41：SOLID 头只能落在上帧蛇头 1 格内或正前方 2 格（顺向过渡），
                        # 侧后方 2 格是敌蛇头/假头（17:04 局 (6,3)→(6,5) 跨 2 格把 DOWN 带进死路）。
                        continue
                    include_solid = False  # 后续 body_nbrs / direction 只数 PLAYER，不数 SOLID 敌蛇身
                body_nbrs = _body_neighbor_count(labels, row, col, include_solid)
                if resync:
                    if body_nbrs < 1:
                        continue  # 重同步候选：必须与蛇身连通
                elif include_solid:
                    if body_nbrs < 1:
                        continue
                elif body_nbrs != 1:
                    continue
                # 双眼水平排列→朝上/下；垂直排列→朝左/右
                allowed = (0, 2) if ux > uy else (1, 3)
                direction = _direction_from_neck(labels, row, col, allowed, prev_state, include_solid)
                if direction is None:
                    continue
                dr, dc = DIR_VEC[direction]
                px = gx - palette.SNAKE_EYE_FORWARD_BIAS * dc
                py = gy - palette.SNAKE_EYE_FORWARD_BIAS * dr
                if (_round_half_up(py), _round_half_up(px)) != (row, col):
                    px, py = gx, gy

                score = min(a_area, b_area) * 0.01 - minor * 8.0
                if expected:
                    d_exp = min(abs(row - er) + abs(col - ec) for er, ec in expected)
                    score -= d_exp * 1.5
                elif prev_cell is not None:
                    score -= (abs(row - prev_cell[0]) + abs(col - prev_cell[1])) * 1.5
                if prev_state is not None and prev_state.direction == direction:
                    score += 0.35
                if score > best_score:
                    best_score = score
                    best = _HeadObs(row, col, px, py, direction, by_eyes=True)
        return best

    def _detect_head_by_single_eye(self, rgb: MatLike, board: GridBoard, labels: list[list[str]],
                                   prev_state: SnakeState | None,
                                   eyes: list[tuple[float, float, int]] | None = None,
                                   move_only: bool = False,
                                   allow_solid: bool = True,
                                   rainbow_hint: bool = False) -> _HeadObs | None:
        """一帧只识别到一只眼睛（另一只被描边/特效遮挡）时的兜底。"""
        if eyes is None:
            eyes = self._eye_blobs(rgb, board)
        if not eyes:
            return None
        cell_w, cell_h = board.cell_w, board.cell_h
        prev_cell = prev_state.player_body[0] if (prev_state is not None and prev_state.player_body) else None
        expected = _expected_cells(prev_state) if prev_state is not None else []
        best_score = -1e18
        best: _HeadObs | None = None
        for ex, ey, area in eyes:
            gx = ex / cell_w - 0.5
            gy = ey / cell_h - 0.5
            col = _round_half_up(gx)
            row = _round_half_up(gy)
            if not board.in_bounds(row, col):
                continue
            if move_only and prev_cell is not None and (row, col) == prev_cell:
                continue
            if labels[row][col] not in ('PLAYER', 'SOLID'):
                continue
            head_label = labels[row][col]
            include_solid = head_label == 'SOLID'
            if include_solid and not (rainbow_hint and allow_solid):
                # 0.3.9 S11/S12 + 0.3.10 S34：单眼同双眼——纯 SOLID 归敌蛇；紧邻 PLAYER 橙身的过渡帧
                # 可当玩家头，但后续只认 PLAYER 脖子。
                if _player_neighbor_count(labels, row, col) == 0:
                    ed = _direction_from_neck(labels, row, col, (0, 1, 2, 3), None, include_solid=True)
                    self._record_enemy_eye_head(row, col, ed)
                    continue
                if prev_cell is not None and (
                        abs(row - prev_cell[0]) + abs(col - prev_cell[1])
                        > palette.SNAKE_SOLID_HEAD_MAX_STEP):
                    continue
                if not _solid_head_step_plausible(prev_state, row, col):
                    continue
                include_solid = False
            body_nbrs = _body_neighbor_count(labels, row, col, include_solid)
            if include_solid:
                if body_nbrs < 1:
                    continue
            elif body_nbrs != 1:
                continue
            direction = _direction_from_neck(labels, row, col, (0, 1, 2, 3), prev_state, include_solid)
            if direction is None:
                continue
            score = area * 0.01
            if expected:
                score -= min(abs(row - er) + abs(col - ec) for er, ec in expected) * 1.5
            elif prev_cell is not None:
                score -= (abs(row - prev_cell[0]) + abs(col - prev_cell[1])) * 1.5
            if prev_state is not None and prev_state.direction == direction:
                score += 0.35
            if score > best_score:
                best_score = score
                # 单眼无法精确估算领先偏移，连续坐标退回格中心
                best = _HeadObs(row, col, float(col), float(row), direction, by_eyes=True)
        return best

    def _fallback_initial_head(self, hsv_crop: MatLike, player_mask: np.ndarray, board: GridBoard,
                               labels: list[list[str]], offset_x: int, offset_y: int) -> _HeadObs | None:
        """开局没有任何眼睛可见时的最后兜底：取色相最偏红的蛇身端点作蛇头。"""
        cells = [(r, c) for r in range(board.rows) for c in range(board.cols) if labels[r][c] == 'PLAYER']
        endpoints = [p for p in cells if _player_neighbor_count(labels, p[0], p[1]) <= 1]
        if not endpoints:
            return None
        crop_h, crop_w = hsv_crop.shape[:2]
        best: tuple[float, tuple[int, int], int] | None = None
        for r, c in endpoints:
            x1, y1, x2, y2 = board.cell_rect(r, c, margin=0.10)
            x1, y1 = max(0, min(crop_w, x1 - offset_x)), max(0, min(crop_h, y1 - offset_y))
            x2, y2 = max(0, min(crop_w, x2 - offset_x)), max(0, min(crop_h, y2 - offset_y))
            if x2 <= x1 or y2 <= y1:
                continue
            sub_mask = player_mask[y1:y2, x1:x2] > 0
            if not np.any(sub_mask):
                continue
            sub_h = hsv_crop[y1:y2, x1:x2, 0][sub_mask].astype(np.float32)
            # 蛇头更偏红（H 更小）；橙黄身体 H 更大
            mean_h = float(np.mean(sub_h))
            direction = _direction_from_neck(labels, r, c, (0, 1, 2, 3), None)
            if direction is None:
                continue
            if best is None or mean_h < best[0]:
                best = (mean_h, (r, c), direction)
        if best is None:
            return None
        (r, c) = best[1]
        return _HeadObs(r, c, float(c), float(r), best[2], by_eyes=False)

    def _record_enemy_eye_head(self, row: int, col: int, direction: int | None) -> None:
        """0.3.9 S11：纯 SOLID 格上的眼对候选记为敌蛇头（同格去重；朝向未知记 -1）。"""
        d = int(direction) if direction is not None and 0 <= int(direction) < 4 else -1
        for i, old in enumerate(self._enemy_eye_heads):
            if old[0] == row and old[1] == col:
                if old[2] < 0 and d >= 0:
                    self._enemy_eye_heads[i] = (int(row), int(col), d)
                return
        self._enemy_eye_heads.append((int(row), int(col), d))

    def reset_play_state(self) -> None:
        """新一局开始时清掉跨局缓存（棋盘框、无敌迟滞），避免把上一局的状态带进来。"""
        self._cell_boxes_key = None
        self._cell_boxes = []
        self._eye_boxes_key = None
        self._eye_boxes = []
        self._glow_near_key = None
        self._glow_near = None
        self._spike_pending.clear()
        self._spike_memory.clear()
        self._solid_cells.clear()
        self._solid_seen.clear()
        self._solid_miss.clear()
        self._inv_on = False
        self._inv_enter = 0
        self._inv_exit = 0
        self._food_seen.clear()
        self._head_miss_streak = 0
        self.head_resyncs = 0
        self._inv_since = 0.0
        self._inv_frames = 0
        self._inv_still = 0
        self._inv_uncertain = False
        self._inv_locked = False
        self._enemy_eye_heads = []

    # ------------------------------------------------------------ 状态构建
    def build_state(self, raw: SnakeRawFrame, prev_state: SnakeState | None = None,
                    now: float | None = None) -> SnakeState | None:
        """把采样帧转成策略层需要的 SnakeState；玩家蛇不可识别时返回 None。"""
        if not raw.ok or raw.board is None:
            return None
        board = raw.board
        prev_head = prev_state.player_body[0] if (prev_state is not None and prev_state.player_body) else None

        solid_nbrs = ((0, 1), (0, -1), (1, 0), (-1, 0))
        inv_evidence = False
        # 先全盘统计橙色格：无敌（彩虹）态最硬的判据就是「全身几乎没有橙色格了」，
        # 只看蛇头格颜色会被敌蛇/食物误判带偏（真机日志出现过逐帧进出无敌态、身体被吞到 35 格）。
        player_cells_all: set[tuple[int, int]] = {
            (r, c) for r in range(board.rows) for c in range(board.cols)
            if raw.labels[r][c] == 'PLAYER'
        }
        player_cells: set[tuple[int, int]] = set()
        if raw.head_cell is not None and board.in_bounds(raw.head_cell[0], raw.head_cell[1]):
            head = raw.head_cell
            head_label = raw.labels[head[0]][head[1]]
            if head_label == 'PLAYER':
                player_cells = set(player_cells_all)
                player_cells.add(head)
                # 无敌期间全身变彩虹色：橙色格会骤减而身体仍在（彩色块被归为 SOLID/FOOD/POWER）
                if (prev_state is not None and prev_state.length >= 3
                        and len(player_cells_all) <= 1
                        and len(player_cells) <= max(1, prev_state.length // 2 + 1)):
                    inv_evidence = True
            elif raw.eyes_detected or raw.head_dir is not None:
                # 无敌彩色蛇身：蛇头格已不是橙色，且全盘橙色格基本清零，但白眼仍能唯一确认蛇头
                if prev_state is not None and prev_state.length >= 3 and len(player_cells_all) <= 1:
                    inv_evidence = True
                else:
                    player_cells = set(player_cells_all)
            else:
                player_cells = set()
        else:
            player_cells = set(player_cells_all)
            if not player_cells:
                return None
            if prev_head is None:
                return None  # 无历史可参考时，必须由眼睛确认蛇头，避免把尾巴当蛇头反向撞死
            # 0.3.9 S23：盲帧不再只信「邻居数≤1 的端点」——自贴 U 形时真头有 2 个邻居、唯一端点是尾巴
            head = self._guess_blind_head(player_cells, prev_state)

        # 无敌态判定带迟滞：彩虹身体会在橙色/SOLID/金绿之间循环，逐帧判定会疯狂抖动
        if inv_evidence:
            self._inv_enter += 1
            self._inv_exit = 0
        else:
            self._inv_exit += 1
            self._inv_enter = 0
        if not self._inv_on and self._inv_enter >= 2:
            self._inv_on = True
        elif self._inv_on and self._inv_exit >= 3:
            self._inv_on = False
        generic_mode = self._inv_on or inv_evidence

        # 0.3.8 S3：彩虹硬超时（实测 ~2.5s，上限 3.0s）+「头在动」判据（从进入彩虹后第 2 帧起判）。
        # 超时或连续 INV_STILL_MAX_FRAMES 帧蛇头同格 → inv_uncertain=True：不再当无敌态处理（操作层也不发转向）。
        now_f = float(now) if now is not None else time.monotonic()
        if generic_mode:
            if self._inv_since <= 0:
                self._inv_since = now_f
                self._inv_frames = 0
                self._inv_still = 0
            self._inv_frames += 1
            if self._inv_frames >= 2 and prev_head is not None and head == prev_head:
                self._inv_still += 1
            else:
                self._inv_still = 0
            if self._inv_still >= INV_STILL_MAX_FRAMES:
                self._inv_uncertain = True
            if (now_f - self._inv_since) >= INV_MAX_S:
                self._inv_uncertain = True
                self._inv_on = False
                self._inv_locked = True
        else:
            self._inv_still = 0
            if self._inv_exit >= 3:
                self._inv_locked = False
                self._inv_uncertain = False
                self._inv_since = 0.0
                self._inv_frames = 0
        invincible = bool(generic_mode and not self._inv_uncertain)

        # 朝向：S41 位移优先。白眼方向只做「没有位移/同格」时的兜底——
        # 12-22 17:04 局 69.45s 蛇头 (6,4)→(6,3) 真实位移 LEFT，但脖子格 (6,4) 被闪效读成 SOLID，
        # 眼睛从旧身格 (6,2) 反推成 RIGHT，门控拒绝真头后又被 SOLID 假头 (6,5) 劫持。位移是硬几何，优先。
        direction: int | None = None
        if prev_state is not None and prev_head is not None and head == prev_head:
            direction = int(prev_state.direction)
        if direction is None and prev_state is not None and prev_head is not None and head != prev_head:
            delta = (head[0] - prev_head[0], head[1] - prev_head[1])
            if delta in DIR_VEC:
                direction = DIR_VEC.index(delta)
        if direction is None:
            direction = raw.head_dir
        if direction is None:
            if prev_state is not None:
                direction = int(prev_state.direction)
            if direction is None:
                nbrs = self._player_neighbors(head, player_cells)
                if len(nbrs) == 1:
                    delta = (head[0] - nbrs[0][0], head[1] - nbrs[0][1])
                    if delta in DIR_VEC:
                        direction = DIR_VEC.index(delta)
            if direction is None:
                direction = 0

        # 0.3.9 S23：盲帧猜头（raw.head_cell=None）标记 —— 身体串联首步改按「离上帧蛇头最近」选邻格
        blind = raw.head_cell is None
        # 蛇身顺序：从蛇头沿相邻蛇身格串下去（优先历史/直行，避免相邻自贴时走岔）
        body: list[tuple[int, int]] = [head]
        visited: set[tuple[int, int]] = {head}
        cur = head
        prev = None
        if generic_mode:
            # 0.3.7 C8：彩虹态 trace **只走 PLAYER 标签**（旧版取全盘非空格 → 食物/敌蛇/彩色块全被串进
            # 蛇身：真机 9.05s 进彩虹 (20,19)→9.14s (20,22) 一帧「跳 3 格」、身体/朝向失真，随后视觉兜底
            # 连发 DOWN 撞自己）。橙色段少 → 链很短 → 由下面的 `_dead_reckon(上帧蛇身+新头)` 接管补齐。
            trace_cells: set[tuple[int, int]] = set(player_cells)
            trace_cells.add(head)
            prev_len_g = len(prev_state.player_body) if prev_state is not None else 0
            # 彩虹态不信任颜色增量：长度只允许持平（旧版允许 +1 → 长度 5→8→13→20→27→35，整盘算身体）。
            max_len = max(6, prev_len_g) if prev_len_g > 0 else 8
        else:
            trace_cells = set(player_cells)
            prev_len_g = len(prev_state.player_body) if prev_state is not None else 0
            max_len = (prev_len_g + 1) if prev_len_g > 0 else board.rows * board.cols
        step_idx = 0
        while len(body) < max_len:
            candidates: list[tuple[int, int]] = []
            for d in range(4):
                dr, dc = DIR_VEC[d]
                nb = (cur[0] + dr, cur[1] + dc)
                if nb in trace_cells and nb not in visited:
                    candidates.append(nb)
            if not candidates:
                break
            pick: tuple[int, int] | None = None
            if generic_mode and prev_state is not None and step_idx + 1 < len(prev_state.player_body):
                prev_body_cell = prev_state.player_body[step_idx + 1]
                if prev_body_cell in candidates:
                    pick = prev_body_cell
            if pick is None and len(candidates) > 1 and prev is None:
                if blind and prev_head is not None:
                    # 0.3.9 S23：盲帧首步（头-颈）优先取离上帧蛇头最近的邻格（即真颈所在），
                    # 不再依赖可能来自误判方向的反向 neck 格
                    pick = min(candidates,
                               key=lambda q: abs(q[0] - prev_head[0]) + abs(q[1] - prev_head[1]))
                else:
                    # 蛇头第一步必须沿「头-颈」方向走
                    dr, dc = DIR_VEC[int(direction)]
                    neck = (cur[0] - dr, cur[1] - dc)
                    pick = neck if neck in candidates else candidates[0]
            elif pick is None and len(candidates) > 1 and prev is not None:
                straight = (cur[0] - prev[0], cur[1] - prev[1])
                pick = candidates[0]
                for nb in candidates:
                    if (nb[0] - cur[0], nb[1] - cur[1]) == straight:
                        pick = nb
                        break
            elif pick is None:
                pick = candidates[0]
            body.append(pick)
            visited.add(pick)
            prev = cur
            cur = pick
            step_idx += 1

        if not generic_mode and len(body) < 2 and not raw.eyes_detected and prev_state is None:
            return None
        # 断链兜底：追踪出的蛇身短于上一帧时，用「上帧蛇身 + 新蛇头」推算，
        # 保证长度/占格不被低估（低估会让策略以为空间很宽裕，从而撞上自己身体）。
        # 0.3.6：阈值从「短 2 格以上」收紧为「只要变短就推算」——真机日志长度 5→6→5→6→3→4→6→7→6→4
        # 逐帧 −1 抖动会一路缩水（每帧都差 1 格，永远触发不了旧阈值），网格里身体格缺一块 → 撞自己。
        # 0.3.8 S5：彩虹态（generic_mode）trace 断了就断，绝不再 `_dead_reckon` 拼散点蛇身 → body_reliable=False。
        body_reliable = True
        if prev_state is not None and prev_state.player_body:
            prev_body = prev_state.player_body
            if len(body) < len(prev_body):
                if generic_mode:
                    body_reliable = False
                else:
                    body = _dead_reckon(prev_body, head)
            elif len(body) > len(prev_body) + 1:
                body = body[:len(prev_body) + 1]
        player_cells = set(body)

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
                elif label in ('OCC', 'SOLID', 'PLAYER'):
                    # 非玩家蛇身的橙色段（可能来自橙色敌蛇）也按障碍处理
                    grid[r][c] = CELL_SOLID
                else:
                    grid[r][c] = CELL_EMPTY

        head_pos = raw.head_pos
        if head_pos is None:
            head_pos = (float(head[1]), float(head[0]))
        return SnakeState(
            rows=board.rows,
            cols=board.cols,
            grid=grid,
            player_body=body,
            direction=int(direction),
            invincible=invincible,
            length=max(1, len(body)),
            frame_id=raw.frame_id,
            head_pos=(float(head_pos[0]), float(head_pos[1])),
            body_reliable=body_reliable,
            inv_uncertain=bool(self._inv_uncertain),
            enemy_heads=list(raw.enemy_heads or ()),
        )

    @staticmethod
    def _player_neighbors(pos: tuple[int, int], cells: set[tuple[int, int]]) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        for dr, dc in DIR_VEC:
            nb = (pos[0] + dr, pos[1] + dc)
            if nb in cells:
                out.append(nb)
        return out

    @staticmethod
    def _neighbor_count(pos: tuple[int, int], cells: set[tuple[int, int]]) -> int:
        cnt = 0
        for dr, dc in DIR_VEC:
            if (pos[0] + dr, pos[1] + dc) in cells:
                cnt += 1
        return cnt

    @staticmethod
    def _trace_chain_len(start: tuple[int, int], cells: set[tuple[int, int]],
                         prev_head: tuple[int, int], budget: int = 4000) -> int:
        """0.3.9 S23：从候选格在相邻橙格图上找「最长简单链」长度（盲帧猜头用）。

        旧贪心在自贴分叉处会贪进死胡同（尾链反而更长）；蛇身格通常 ≤ 几十且分叉少，
        这里用带预算的 DFS 求最长简单路径，超预算退化为当前最优，绝不卡主循环。
        """
        cell_list = cells
        total = len(cell_list)
        best = 1
        stack: list[tuple[tuple[int, int], frozenset[tuple[int, int]], int]] = [
            (start, frozenset((start,)), 1)]
        visits = 0
        while stack:
            cur, visited, length = stack.pop()
            if length > best:
                best = length
                if best >= total:
                    return best
            visits += 1
            if visits > budget:
                return best
            cands: list[tuple[int, int]] = []
            for dr, dc in DIR_VEC:
                nb = (cur[0] + dr, cur[1] + dc)
                if nb in cell_list and nb not in visited:
                    cands.append(nb)
            if len(cands) > 1:
                cands.sort(key=lambda q: (abs(q[0] - prev_head[0]) + abs(q[1] - prev_head[1]),
                                          -q[0], -q[1]), reverse=True)
            for nb in cands:
                stack.append((nb, visited | {nb}, length + 1))
        return best

    def _guess_blind_head(self, player_cells: set[tuple[int, int]],
                          prev_state: SnakeState) -> tuple[int, int]:
        """0.3.9 S23/S27：盲帧猜头 —— 只在上帧蛇头附近（≤ SNAKE_BLIND_HEAD_MAX_STEP 格）的橙格中猜。

        0.3.9 S27：候选必须排除「上帧身体格（尾巴除外）」—— 蛇往前走一格后，新头格不可能是旧身体；
        旧版按「最长链」选，20:31 局 27.19s 橙身部分缺失时把旧身体格 (17,21) 当新头，
        `_dead_reckon` 拼出 [(17,21),(19,20),...] 这种断链蛇身，随后兜底拿假头乱发键。
        现在：优先离上帧蛇头最近的新橙格（距离 1 即真实一步）；一个都没有（真头被特效遮住）→
        返回上帧蛇头保持不变，绝不把旧身体格当新头。
        """
        prev_head = prev_state.player_body[0]
        prev_body_excl_tail = set(prev_state.player_body[:-1]) if len(prev_state.player_body) > 2 else set()
        max_step = int(getattr(palette, 'SNAKE_BLIND_HEAD_MAX_STEP', 3))
        near = [p for p in player_cells
                if p not in prev_body_excl_tail
                and abs(p[0] - prev_head[0]) + abs(p[1] - prev_head[1]) <= max_step]
        if not near:
            return prev_head
        best: tuple[int, int] | None = None
        best_key: tuple[int, int, int] | None = None
        for p in near:
            chain_len = self._trace_chain_len(p, player_cells, prev_head)
            dist = abs(p[0] - prev_head[0]) + abs(p[1] - prev_head[1])
            key = (dist, 0 if p not in set(prev_state.player_body) else 1, -chain_len)
            if best_key is None or key < best_key:
                best_key = key
                best = p
        assert best is not None
        return best


def _round_half_up(v: float) -> int:
    return int(math.floor(v + 0.5))


def _expected_cells(prev_state: SnakeState | None) -> list[tuple[int, int]]:
    """0.3.8 S2：按上一帧蛇头/朝向外推的「预期格」：沿朝向 1~2 格 + 左右 90° 转向 1 格。"""
    if prev_state is None or not prev_state.player_body:
        return []
    hr, hc = prev_state.player_body[0]
    d = int(prev_state.direction)
    out: list[tuple[int, int]] = []
    dr, dc = DIR_VEC[d]
    out.append((hr + dr, hc + dc))
    out.append((hr + dr * 2, hc + dc * 2))
    for nd in ((d + 1) % 4, (d + 3) % 4):
        dr, dc = DIR_VEC[nd]
        out.append((hr + dr, hc + dc))
    return out


def _dead_reckon(prev_body: list[tuple[int, int]], head: tuple[int, int]) -> list[tuple[int, int]]:
    """蛇身推算：新头 + 上帧蛇身（去掉与新头重复的格），长度保持不变。"""
    seq = [head]
    seen = {head}
    for cell in prev_body:
        if cell in seen:
            continue
        seq.append(cell)
        seen.add(cell)
    return seq[:len(prev_body)] if len(seq) > len(prev_body) else seq


def _player_neighbor_count(labels: list[list[str]], r: int, c: int) -> int:
    rows = len(labels)
    cols = len(labels[0]) if rows else 0
    cnt = 0
    for dr, dc in DIR_VEC:
        nr, nc = r + dr, c + dc
        if 0 <= nr < rows and 0 <= nc < cols and labels[nr][nc] == 'PLAYER':
            cnt += 1
    return cnt


def head_reject_reason(labels: list[list[str]] | None, row: int, col: int,
                       invincible: bool, prev_head: tuple[int, int] | None = None) -> str | None:
    """0.3.9 修复（S12）：蛇头格是否应被「假蛇头过滤」拒掉，返回 'food'/'power'/'solid' 或 None。

    旧逻辑：蛇头格标 SOLID 且非无敌 → 一律拒（当成敌蛇头）。真机 12-21 14:13 局蛇头刚滑进
    过渡帧/彩色边缘格时该格临时被标 SOLID，真头被拒 → 门控失步 → 视觉兜底拿错位蛇头乱发键。
    新口径与 vision 的 allow_solid 一致：SOLID 格四邻还有 PLAYER 橙身（蛇头接着自己的身体）→
    视为真头过渡帧，不拒；只有孤立的纯 SOLID 格（敌蛇白眼+紫身）才拒。

    0.3.9 S15：即使四邻有橙身，若该 SOLID 格离上次蛇头 > SNAKE_SOLID_HEAD_MAX_STEP（蛇每步只走 1 格）
    → 仍按 'solid' 拒（例：12-21 17:20 局 37.05s 的 (11,13) 金豆高光，脖子 (10,13) 是橙身绕过了 S11）。
    """
    if not labels or not (0 <= row < len(labels)) or not (0 <= col < len(labels[row])):
        return None
    lab = labels[row][col]
    if lab == 'FOOD':
        return 'food'
    if lab == 'POWER':
        return 'power'
    if lab == 'SOLID' and not invincible:
        if _player_neighbor_count(labels, row, col) == 0:
            return 'solid'
        if prev_head is not None and (
                abs(row - prev_head[0]) + abs(col - prev_head[1])
                > palette.SNAKE_SOLID_HEAD_MAX_STEP):
            return 'solid'
    return None


def _solid_head_step_plausible(prev_state: SnakeState | None, row: int, col: int) -> bool:
    """S41：SOLID 过渡头只允许在上一帧蛇头 1 格内，或沿当前朝向正前方 2 格（一步过渡迟滞）。"""
    if prev_state is None or not prev_state.player_body:
        return True
    pr, pc = prev_state.player_body[0]
    dr, dc = row - pr, col - pc
    dist = abs(dr) + abs(dc)
    if dist <= 1:
        return True
    if dist > palette.SNAKE_SOLID_HEAD_MAX_STEP:
        return False
    d = int(prev_state.direction)
    if not (0 <= d < len(DIR_VEC)):
        return False
    vr, vc = DIR_VEC[d]
    return dr == 2 * vr and dc == 2 * vc


def _body_neighbor_count(labels: list[list[str]], r: int, c: int, include_solid: bool = True) -> int:
    """蛇头邻接的蛇身格数：普通头只数 PLAYER，无敌/彩色头额外计入 SOLID 彩色蛇身格。"""
    rows = len(labels)
    cols = len(labels[0]) if rows else 0
    kinds = ('PLAYER', 'SOLID') if include_solid else ('PLAYER',)
    cnt = 0
    for dr, dc in DIR_VEC:
        nr, nc = r + dr, c + dc
        if 0 <= nr < rows and 0 <= nc < cols and labels[nr][nc] in kinds:
            cnt += 1
    return cnt


def _direction_from_neck(labels: list[list[str]], r: int, c: int, allowed: tuple[int, ...],
                         prev_state: SnakeState | None, include_solid: bool = True) -> int | None:
    """由「邻接蛇身格（脖子）在蛇头反方向」推出蛇头朝向。"""
    rows = len(labels)
    cols = len(labels[0]) if rows else 0
    kinds = ('PLAYER', 'SOLID') if include_solid else ('PLAYER',)
    cands: list[int] = []
    for d in allowed:
        dr, dc = DIR_VEC[d]
        nr, nc = r - dr, c - dc
        if 0 <= nr < rows and 0 <= nc < cols and labels[nr][nc] in kinds:
            cands.append(d)
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    if prev_state is not None:
        if prev_state.player_body:
            ph = prev_state.player_body[0]
            for d in cands:
                dr, dc = DIR_VEC[d]
                if (r - dr, c - dc) == ph:
                    return d
        if prev_state.direction in cands:
            return int(prev_state.direction)
    return cands[0]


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