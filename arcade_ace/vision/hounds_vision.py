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
    """把 OCR 词转成整数：只接受包含真实数字的词，避免 'Depth'/'Score' 被误映射成 0/50。

    能量格式如 '044/076' 取斜杠前的当前能量 44。
    """
    raw = text.strip()
    if not any(ch.isdigit() for ch in raw):
        return None
    tokens = raw.replace(':', ' ').replace('：', ' ').split()
    cand = ''
    for tok in tokens:
        if any(ch.isdigit() for ch in tok):
            cand = tok
            break
    if not cand:
        return None
    first_digit = next(i for i, ch in enumerate(cand) if ch.isdigit())
    cand = cand[first_digit:]
    if '/' in cand:
        cand = cand.split('/', 1)[0]
    digits = ''.join(ch if ch.isdigit() else _DIGIT_FIX.get(ch, '') for ch in cand)
    if not digits or len(digits) > 9:
        return None
    return int(digits)


def _to_lives_int(text: str) -> int | None:
    """0.3.18 H23：生命词专用数字解析：「×O」（字母 O 当 0）/「命O」/「× 0」也能读成 0。"""
    raw = text.strip()
    low = raw.lower()
    if not any(k in raw for k in ('命', '×', '✕', '✖')) and 'x' not in low:
        return None
    chars: list[str] = []
    for ch in raw:
        if ch.isdigit():
            chars.append(ch)
        elif ch in 'Oo':
            chars.append('0')
        elif ch in 'lI|':
            chars.append('1')
        elif ch in 'S':
            chars.append('5')
        elif ch in 'B':
            chars.append('8')
    if not chars or len(chars) > 2:
        return None
    val = int(''.join(chars))
    return val if 0 <= val <= 9 else None


def parse_hounds_hud(words: list[tuple[str, float, float]]) -> HoundsHud:
    """把 HUD 区域 OCR 词表解析成能量/生命/深度/分数。

    words: [(text, cx, cy)]；不依赖第三方库，便于单测。
    游戏 HUD 常把标签与数值拆成上下两个词（如 'Depth' 下一行 '00156'），
    因此标签词自身没数字时按「同列、正下方最近数字词」配对。
    """
    hud = HoundsHud()
    entries: list[tuple[str, float, float, int | None]] = []
    for text, cx, cy in words:
        t = text.strip()
        if not t:
            continue
        entries.append((t, float(cx), float(cy), _to_int(t)))
    used: set[int] = set()

    def _assign_label(idx: int, field_name: str, fn) -> None:
        t, _cx, _cy, val = entries[idx]
        if val is not None:
            fn(val)
            used.add(idx)
            return
        # 找同列正下方最近且尚未使用的数字词
        best_j = -1
        best_d = 1e18
        for j, (t2, cx2, cy2, val2) in enumerate(entries):
            if j == idx or j in used or val2 is None:
                continue
            dx = abs(cx2 - _cx)
            dy = cy2 - _cy
            if dx <= 150 and -25 <= dy <= 160:
                d = dx * 0.6 + abs(dy)
                if d < best_d:
                    best_d = d
                    best_j = j
        if best_j >= 0:
            fn(entries[best_j][3])  # type: ignore[arg-type]
            used.add(best_j)
            used.add(idx)

    # 先处理带标签的词（Depth/Score/Energy/生命/能量）
    for i, (t, _cx, _cy, val) in enumerate(entries):
        if i in used:
            continue
        low = t.lower()
        if 'depth' in low or '深度' in t:
            _assign_label(i, 'depth', lambda v: setattr(hud, 'depth', v))
        elif 'score' in low or '分数' in t or '得分' in t:
            _assign_label(i, 'score', lambda v: setattr(hud, 'score', v))
        elif '能量' in t or 'energy' in low:
            _assign_label(i, 'energy', lambda v: setattr(hud, 'energy', float(v)) if 0 <= v <= 150 else None)

    # 0.3.18 H23：生命词即使不含数字（×O / 命O）也要先解析，不能等在 val is None 过滤之后
    for i, (t, _cx, _cy, _val) in enumerate(entries):
        if i in used or hud.lives is not None:
            continue
        lv = _to_lives_int(t)
        if lv is not None:
            hud.lives = lv
            used.add(i)

    # 再处理自包含数字词
    for i, (t, _cx, _cy, val) in enumerate(entries):
        if i in used or val is None:
            continue
        low = t.lower()
        if 'depth' in low or '深度' in t:
            hud.depth = val
            used.add(i)
        elif 'score' in low or '分数' in t or '得分' in t:
            hud.score = val
            used.add(i)
        elif '能量' in t or 'energy' in low:
            if 0 <= val <= 150:
                hud.energy = float(val)
            used.add(i)
        elif ('命' in t or '×' in t or 'x' in low or '✕' in t or '✖' in t):
            lv = _to_lives_int(t)
            if lv is not None:
                hud.lives = lv
                used.add(i)
            elif val is not None and 0 <= val <= 9:
                # 0.3.9 H7：生命允许 0（×0）—— 第三次掉命 HUD 显示 ×0 时才能落盘 ring 并进结算
                hud.lives = val
                used.add(i)

    # 0.3.18 H23：OCR 把「×」和「0」拆成两个词时，按同行/右下方最近数字配对生命
    if hud.lives is None:
        for i, (t, cx, cy, _val) in enumerate(entries):
            if i in used or not any(k in t for k in ('命', '×', '✕', '✖', 'x', 'X')):
                continue
            best_j = -1
            best_d = 1e18
            for j, (_t2, cx2, cy2, val2) in enumerate(entries):
                if j == i or j in used or val2 is None or not (0 <= val2 <= 9):
                    continue
                dx = cx2 - cx
                dy = cy2 - cy
                if -40 <= dx <= 150 and -35 <= dy <= 90:
                    d = abs(dx) + abs(dy)
                    if d < best_d:
                        best_d = d
                        best_j = j
            if best_j >= 0:
                hud.lives = int(entries[best_j][3])  # type: ignore[arg-type]
                used.add(best_j)
                used.add(i)
                break

    # 兜底：按右侧 HUD 自上而下顺序为 能量 -> 生命 -> 深度 -> 分数
    for i in sorted(range(len(entries)), key=lambda idx: entries[idx][2]):
        if i in used or entries[i][3] is None:
            continue
        val = entries[i][3]
        if hud.energy is None and val is not None and 0 <= val <= 150:
            hud.energy = float(val)
            used.add(i)
            break
    remaining = [entries[i] for i in range(len(entries)) if i not in used and entries[i][3] is not None]
    remaining.sort(key=lambda e: e[2])
    for i in range(len(entries)):
        if i in used or entries[i][3] is None:
            continue
        val = entries[i][3]
        tok = entries[i][0]
        lives_like = ('命' in tok or '×' in tok or '✕' in tok or '✖' in tok or 'x' in tok.lower())
        # 0.3.9 H7：1..9 任意数字词仍可兜底成命数；0 只认带「命 / × / x」符号的词（防止把能量 0 当命数）
        if hud.lives is None and val is not None and (1 <= val <= 9 or (val == 0 and lives_like)):
            hud.lives = val
            used.add(i)
            break
    remaining = [entries[i] for i in range(len(entries)) if i not in used and entries[i][3] is not None]
    remaining.sort(key=lambda e: e[2])
    if remaining:
        last_val = remaining[-1][3]
        if hud.score is None and last_val is not None and last_val >= 1000:
            hud.score = int(last_val)
            remaining = remaining[:-1]
        if hud.depth is None and remaining:
            cands = [e[3] for e in remaining if e[3] is not None and 0 <= e[3] <= 5000]
            if cands:
                hud.depth = int(max(cands))
    return hud


@dataclass
class HoundsRawFrame:
    """一帧噬魂犬棋盘采样结果。"""

    board: GridBoard | None = None
    grid: list[list[int]] = field(default_factory=list)
    dog_pos: tuple[int, int] | None = None
    laser_cols: tuple[int, ...] = ()
    frame_id: int = 0
    # 0.3.20 H27：狗头上方 4 行、左右 ±2 列的可落块前景横向质心（归一化到本格宽 0..1），
    # 供 ShakeTracker 判定“下落前抖动”；只作观测/预警，不直接改视觉阈值。
    shake_x: dict[tuple[int, int], float] = field(default_factory=dict)
    # 0.3.23 H40：双蓝火刺砖机关 [(row, col, dir_mask, ext_mask)]；dir_mask=0/15 表示方向未知/四向全危险。
    spike_traps: list[tuple[int, int, int, int]] = field(default_factory=list)
    # 0.3.25 H49：透明保护格（金羊毛护盾化方块）状态及本帧坐标
    dog_sheltered: bool = False
    shelter_cells: tuple[tuple[int, int], ...] = field(default_factory=tuple)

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
        self._last_dog_pos: tuple[int, int] | None = None
        self._dog_miss_frames: int = 0
        # 狗位跳格确认（防动画帧假狗抢位）：候选新格 + 连续帧计数
        self._jump_cand: tuple[int, int] | None = None
        self._jump_cand_n: int = 0
        self._last_dog_sheltered: bool = False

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
        # 0.3.7：深蓝螺旋花纹块 = 永远不可挖的无敌块（HARD）；灰蓝钻石石板 = 百层块（LAYER，可挖）
        hard_pattern = in_hsv_range(hsv, palette.HOUNDS_HARD_PATTERN_HSV)
        layer_stone = in_hsv_range(hsv, palette.HOUNDS_LAYER_STONE_HSV)
        bg = in_hsv_range(hsv, palette.HOUNDS_BG_HSV)
        laser = in_hsv_range(hsv, palette.HOUNDS_LASER_HSV)
        # 0.3.18 H23：紫格底上的灰/金问号币（此前被判 EMPTY/SPIKE，策略层永远看不到道具）
        item_gold = in_hsv_range(hsv, palette.HOUNDS_ITEM_GOLD_HSV)
        item_silver = in_hsv_range(hsv, palette.HOUNDS_ITEM_SILVER_HSV)
        trap_cyan = in_hsv_range(hsv, palette.HOUNDS_TRAP_CYAN_HSV)
        trap_dark = in_hsv_range(hsv, palette.HOUNDS_TRAP_DARK_HSV)

        ii_white = cv2.integral(white)
        ii_red = cv2.integral(red)
        ii_blue = cv2.integral(blue)
        ii_purple = cv2.integral(purple)
        ii_hardp = cv2.integral(hard_pattern)
        ii_stone = cv2.integral(layer_stone)
        ii_bg = cv2.integral(bg)
        ii_gold = cv2.integral(item_gold)
        ii_silver = cv2.integral(item_silver)
        ii_cyan = cv2.integral(trap_cyan)
        ii_tdark = cv2.integral(trap_dark)

        flat = [int(HoundCell.EMPTY)] * (self.rows * self.cols)
        metrics: list[tuple[float, float]] = [(0.0, 0.0)] * (self.rows * self.cols)
        dog_cands: list[tuple[float, int]] = []
        spike_traps: list[tuple[int, int, int, int]] = []
        shelter_border: list[bool] = [False] * (self.rows * self.cols)
        shelter_full: list[bool] = [False] * (self.rows * self.cols)
        shelter_debug: list[tuple[int, float, float, float, float]] = []
        for idx, (x1, y1, x2, y2) in enumerate(geom.boxes):
            if x2 <= x1 or y2 <= y1:
                continue
            area = float((x2 - x1) * (y2 - y1))
            wf = _integral_frac(ii_white, x1, y1, x2, y2, area)
            rf = _integral_frac(ii_red, x1, y1, x2, y2, area)
            bf = _integral_frac(ii_blue, x1, y1, x2, y2, area)
            pf = _integral_frac(ii_purple, x1, y1, x2, y2, area)
            hpf = _integral_frac(ii_hardp, x1, y1, x2, y2, area)
            sf = _integral_frac(ii_stone, x1, y1, x2, y2, area)
            bgf = _integral_frac(ii_bg, x1, y1, x2, y2, area)
            gf = _integral_frac(ii_gold, x1, y1, x2, y2, area)
            sfv = _integral_frac(ii_silver, x1, y1, x2, y2, area)
            metrics[idx] = (wf, rf)

            # 0.3.25 H49：透明保护格几何采样（四条边亮白描边 + 内部低白/可见背景）
            cw_box = (x2 - x1)
            ch_box = (y2 - y1)
            sw_x = max(2, int(round(cw_box * 0.12)))
            sw_y = max(2, int(round(ch_box * 0.12)))
            e_top = _integral_frac(ii_white, x1, y1, x2, min(y2, y1 + sw_y), float(cw_box * max(1, min(sw_y, ch_box))))
            e_bot = _integral_frac(ii_white, x1, max(y1, y2 - sw_y), x2, y2, float(cw_box * max(1, min(sw_y, ch_box))))
            e_left = _integral_frac(ii_white, x1, y1, min(x2, x1 + sw_x), y2, float(max(1, min(sw_x, cw_box)) * ch_box))
            e_right = _integral_frac(ii_white, max(x1, x2 - sw_x), y1, x2, y2, float(max(1, min(sw_x, cw_box)) * ch_box))
            e_min = min(e_top, e_bot, e_left, e_right)
            e_avg = 0.25 * (e_top + e_bot + e_left + e_right)
            border_ok = (e_min >= float(palette.HOUNDS_SHELTER_EDGE_MIN)
                         and e_avg >= float(palette.HOUNDS_SHELTER_EDGE_AVG_MIN))
            shelter_border[idx] = bool(border_ok)
            mx_s = max(2, int(round(cw_box * float(palette.HOUNDS_SHELTER_CENTER_MARGIN))))
            my_s = max(2, int(round(ch_box * float(palette.HOUNDS_SHELTER_CENTER_MARGIN))))
            cx1s, cy1s, cx2s, cy2s = x1 + mx_s, y1 + my_s, x2 - mx_s, y2 - my_s
            if cx2s - cx1s >= 4 and cy2s - cy1s >= 4:
                carea = float((cx2s - cx1s) * (cy2s - cy1s))
                c_wf = _integral_frac(ii_white, cx1s, cy1s, cx2s, cy2s, carea)
                c_bg = _integral_frac(ii_bg, cx1s, cy1s, cx2s, cy2s, carea)
                c_hp = _integral_frac(ii_hardp, cx1s, cy1s, cx2s, cy2s, carea)
                c_pf = _integral_frac(ii_purple, cx1s, cy1s, cx2s, cy2s, carea)
                c_gf = _integral_frac(ii_gold, cx1s, cy1s, cx2s, cy2s, carea)
                c_sf = _integral_frac(ii_silver, cx1s, cy1s, cx2s, cy2s, carea)
            else:
                c_wf, c_bg = wf, bgf
                c_hp, c_pf, c_gf, c_sf = hpf, pf, gf, sfv
            # 注意：银币掩码与亮白几乎重叠（V≥120 vs 185），亮白描边必然触发 sfv；
            # 所以杂质上限必须只看内芯，不能看整格，否则任何透明格描边都会被 sfv 一票否决。
            is_shelter_shape = bool(
                border_ok
                and c_wf <= float(palette.HOUNDS_SHELTER_CENTER_WHITE_MAX)
                and c_bg >= float(palette.HOUNDS_SHELTER_CENTER_BG_MIN)
                and c_hp < 0.12 and c_pf < 0.15 and c_gf < 0.06 and c_sf < 0.06)
            shelter_full[idx] = is_shelter_shape
            if border_ok or is_shelter_shape:
                shelter_debug.append((idx, e_min, e_avg, c_wf, c_bg))

            # 噬魂犬：白色主体 + 红色耳/角，白色明显多于红色（区别于白块/红块/石榴/斯巴达）
            strict = (wf >= palette.HOUNDS_DOG_WHITE_MIN
                      and rf >= palette.HOUNDS_DOG_RED_MIN
                      and wf >= rf * 1.1)
            relax = (wf >= palette.HOUNDS_DOG_RELAX_WHITE_MIN
                     and rf >= palette.HOUNDS_DOG_RELAX_RED_MIN
                     and wf >= rf * 0.9)
            if strict or relax:
                dog_cands.append((wf + rf * 2.0 + (0.5 if strict else 0.0), idx))
                # 仍做常规分类作为非狗格兜底；最终只把最高分候选格标为 DOG

            # 0.3.18 H23 / 0.3.21 H30：问号币（灰色/金色）独立为 COIN，必须排在方块/空格/地刺之前；
            # 未知 OTHER 仍只作未知占格，不再被当道具吸过去
            is_gold_item = (gf >= palette.HOUNDS_ITEM_GOLD_MIN_FRACTION
                            and wf < palette.HOUNDS_ITEM_MAX_WHITE
                            and rf < 0.08)
            is_silver_item = (sfv >= palette.HOUNDS_ITEM_SILVER_MIN_FRACTION
                              and wf < palette.HOUNDS_ITEM_MAX_WHITE
                              and rf < 0.05 and bf < 0.15 and gf < 0.08
                              and pf < 0.25 and hpf < palette.HOUNDS_HARD_PATTERN_MIN_FRACTION)
            # 0.3.23 H40：双蓝火刺砖机关必须先于金/银币、普通方块、斯巴达与旧 SPIKE 判定。
            # 只看格内中央区域（避开伸到邻格的长刺），要求亮青占比 + 左右双半区 + ≥2 个青色连通火核 + 暗体占比，
            # 并设红/紫/金/银/硬纹上限；任何一项不满足都回落原分类，避免误吃普通蓝/白/紫块。
            is_trap = False
            if (bf >= 0.08 and wf < palette.HOUNDS_TRAP_WHITE_MAX
                    and rf < palette.HOUNDS_TRAP_RED_MAX
                    and pf < palette.HOUNDS_TRAP_PURPLE_MAX
                    and gf < palette.HOUNDS_TRAP_GOLD_MAX
                    and sfv < palette.HOUNDS_TRAP_SILVER_MAX
                    and hpf < palette.HOUNDS_TRAP_HARD_MAX):
                margin = float(palette.HOUNDS_TRAP_INNER_MARGIN)
                mx = int(round((x2 - x1) * margin))
                my = int(round((y2 - y1) * margin))
                sx1, sy1 = x1 + mx, y1 + my
                sx2, sy2 = x2 - mx, y2 - my
                if sx2 - sx1 >= 6 and sy2 - sy1 >= 6:
                    sarea = float((sx2 - sx1) * (sy2 - sy1))
                    cf = _integral_frac(ii_cyan, sx1, sy1, sx2, sy2, sarea)
                    df = _integral_frac(ii_tdark, sx1, sy1, sx2, sy2, sarea)
                    if (cf >= palette.HOUNDS_TRAP_CYAN_MIN
                            and df >= palette.HOUNDS_TRAP_DARK_MIN):
                        sub = trap_cyan[sy1:sy2, sx1:sx2]
                        half = (sx2 - sx1) // 2
                        if half >= 3:
                            lf = float(np.count_nonzero(sub[:, :half])) / float(sub[:, :half].size)
                            rf2 = float(np.count_nonzero(sub[:, half:])) / float(sub[:, half:].size)
                            if (lf >= palette.HOUNDS_TRAP_CYAN_HALF_MIN
                                    and rf2 >= palette.HOUNDS_TRAP_CYAN_HALF_MIN):
                                n_lab, _labels, stats, _cent = cv2.connectedComponentsWithStats(
                                    (sub > 0).astype(np.uint8), connectivity=8)
                                min_area = max(2.0, float(palette.HOUNDS_TRAP_COMP_MIN_AREA) * float(sub.size))
                                n_cores = sum(1 for k in range(1, n_lab)
                                              if float(stats[k, cv2.CC_STAT_AREA]) >= min_area)
                                if n_cores >= int(palette.HOUNDS_TRAP_COMP_MIN_COUNT):
                                    is_trap = True
            if is_trap:
                flat[idx] = int(HoundCell.SPIKE_TRAP)
                # 方向/伸出态暂不冒险猜：mask=0 → 策略层按四向全危险；ext=0（延时由策略层自触发状态机兜底）
                spike_traps.append((idx // self.cols, idx % self.cols, 0, 0))
            elif is_gold_item or is_silver_item:
                flat[idx] = int(HoundCell.COIN)
            elif is_shelter_shape:
                # H49：透明保护格优先于白块/EMPTY/SPIKE/HARD（内部低白 + 背景可见 + 四边描边）
                flat[idx] = int(HoundCell.SHELTER)
            elif wf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_WHITE)
            elif rf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_RED)
            elif bf >= palette.HOUNDS_BLOCK_COLOR_MIN:
                flat[idx] = int(HoundCell.BLOCK_BLUE)
            elif pf >= palette.HOUNDS_PURPLE_MIN:
                flat[idx] = int(HoundCell.BLOCK_PURPLE)
            elif (rf >= palette.HOUNDS_POMEGRANATE_RED_MIN
                  and rf <= palette.HOUNDS_POMEGRANATE_RED_MAX
                  and wf >= palette.HOUNDS_POMEGRANATE_WHITE_MIN
                  and wf < palette.HOUNDS_POMEGRANATE_WHITE_MAX
                  and pf < palette.HOUNDS_POMEGRANATE_PURPLE_MAX
                  and bgf >= palette.HOUNDS_POMEGRANATE_BG_MIN
                  and rf >= wf * 1.1):
                # 0.3.14 H18：石榴判据必须在 SPARTAN 之前。旧顺序下石榴脉动 p≈0.07 会被
                # SPARTAN(r≥0.04,p≥0.07) 抢走、wf≥0.15 掉进 SPIKE → 狗身边石榴时有时无。
                # 实测真果 w0.08~0.15/r0.16~0.28/p0.02~0.07/bg0.36~0.59；背景切半块 w0.04/r0.34+。
                flat[idx] = int(HoundCell.POMEGRANATE)
            elif (rf >= palette.HOUNDS_SPARTAN_RED_MIN
                  and pf >= palette.HOUNDS_SPARTAN_PURPLE_MIN
                  and wf < 0.14 and rf < 0.35
                  and bgf < palette.HOUNDS_SPARTAN_BG_MAX):
                # 完整斯巴达：棕木框 + 明亮紫色火心（p 0.18~0.25）；与红色石榴明确区分
                flat[idx] = int(HoundCell.SPARTAN)
            elif (rf >= palette.HOUNDS_CRACKED_SPARTAN_RED_MIN
                  and rf < palette.HOUNDS_CRACKED_SPARTAN_RED_MAX
                  and pf < palette.HOUNDS_CRACKED_SPARTAN_PURPLE_MAX
                  and wf < palette.HOUNDS_CRACKED_SPARTAN_WHITE_MAX
                  and hpf < palette.HOUNDS_HARD_PATTERN_MIN_FRACTION
                  and bgf < palette.HOUNDS_CRACKED_SPARTAN_BG_MAX):
                # 0.3.14 H18：斯巴达受击后的裂纹/碎木态（火心熄灭）：既覆盖打4下后的整格木框
                # (r0.17~0.22,p0~0.02,bg0)，也覆盖第5下前狗正在吸的碎木屑(r0.12,w0.04,bg0.48)。
                flat[idx] = int(HoundCell.SPARTAN_CRACKED)
            elif sf >= palette.HOUNDS_LAYER_STONE_MIN_FRACTION:
                # 百层石块（灰蓝钻石石板，仅百层整出现）：可挖开一次解锁；必须在空格/地刺判定之前
                flat[idx] = int(HoundCell.LAYER)
            elif hpf >= palette.HOUNDS_HARD_PATTERN_MIN_FRACTION:
                # 深蓝螺旋花纹块：永远打不动的无敌块（旧版误当距离层，已经拉黑不再参与寻路）
                flat[idx] = int(HoundCell.HARD)
            elif bgf >= palette.HOUNDS_EMPTY_BG_MIN:
                flat[idx] = int(HoundCell.EMPTY)
            elif bgf >= palette.HOUNDS_TRAP_BG_MIN:
                # 地刺/陷阱：格子大部分还是背景，但明显有东西挡着（细刺、花纹）。不可落入、不可挖。
                flat[idx] = int(HoundCell.SPIKE)
            else:
                # 未知占格按硬块（花纹/砖块/尖刺）处理，避免策略误判为可落入的空格
                flat[idx] = int(HoundCell.HARD)

        # ---- 狗位：候选打分 + 时间连续性门控 ----
        # 转身/受击闪白/下落的动画帧里会冒出假狗候选（真机日志里狗位 (4,3)/(2,3)/(8,5) 乱跳）。
        # 狗一帧最多横移 1 格：与上一帧狗位同格/相邻的候选加分；离上一帧 >1 格的候选
        # 必须连续 HOUNDS_DOG_JUMP_CONFIRM_FRAMES 帧都指向同一新格才认（否则先沿用上一帧位置兜底）。
        dog_idx = -1
        if dog_cands:
            last = self._last_dog_pos
            best_sc = -1.0
            best_idx = -1
            for sc, idx in dog_cands:
                c_row, c_col = idx // self.cols, idx % self.cols
                if last is None:
                    adj = 9
                else:
                    adj = abs(c_row - last[0]) + abs(c_col - last[1])
                sc2 = sc + (palette.HOUNDS_DOG_JUMP_BONUS if adj <= 1 else 0.0)
                # 0.3.11 H15：同列粘滞。狗转头/下挖动画时白身+红耳会跨到相邻列，旧评分只看
                # wf+2*rf 让狗位在 (4,3)/(4,4) 间逐帧跳；策略于是 drop/dig_down 交替，既不落也不挖。
                # 贴边/悬空站在两列边界时尤其致命（一列下方空、邻列下方是块）。
                if last is not None and c_col == last[1] and abs(c_row - last[0]) <= 1:
                    sc2 += 0.18
                if sc2 > best_sc:
                    best_sc, best_idx = sc2, idx
            cand_pos = (best_idx // self.cols, best_idx % self.cols)
            is_jump = last is not None and (
                abs(cand_pos[0] - last[0]) + abs(cand_pos[1] - last[1]) > 1)
            if is_jump:
                if self._jump_cand == cand_pos:
                    self._jump_cand_n += 1
                else:
                    self._jump_cand = cand_pos
                    self._jump_cand_n = 1
                if self._jump_cand_n >= palette.HOUNDS_DOG_JUMP_CONFIRM_FRAMES:
                    dog_idx = best_idx
                    self._jump_cand = None
                    self._jump_cand_n = 0
            else:
                dog_idx = best_idx
                self._jump_cand = None
                self._jump_cand_n = 0

        # 狗在转头/下落动画中单帧占比会短暂跌破阈值：沿用上一帧狗格并做低阈值校验，抑制 no_dog 抖动
        if dog_idx < 0 and self._last_dog_pos is not None:
            lr, lc = self._last_dog_pos
            if 0 <= lr < self.rows and 0 <= lc < self.cols:
                lidx = lr * self.cols + lc
                wf, rf = metrics[lidx]
                if (wf >= palette.HOUNDS_DOG_FALLBACK_WHITE_MIN
                        and rf >= palette.HOUNDS_DOG_FALLBACK_RED_MIN
                        and wf >= rf * 0.8):
                    dog_idx = lidx
                    self._dog_miss_frames = 0
                elif self._last_dog_sheltered and shelter_border[lidx]:
                    # H49：狗在透明保护格内被描边/护盾动画遮住时，保留上一帧狗位不判 no_dog
                    dog_idx = lidx
                    self._dog_miss_frames = 0
                else:
                    self._dog_miss_frames += 1
        if dog_idx >= 0:
            self._last_dog_pos = (dog_idx // self.cols, dog_idx % self.cols)
            self._dog_miss_frames = 0
        elif self._dog_miss_frames >= 3:
            self._last_dog_pos = None

        dog_pos: tuple[int, int] | None = None
        dog_sheltered = False
        if dog_idx >= 0:
            # H49：狗格写 DOG；若该格四条边满足透明保护格描边（内部被狗身体占据也算）则标 dog_sheltered
            dog_sheltered = bool(shelter_border[dog_idx] or shelter_full[dog_idx])
            flat[dog_idx] = int(HoundCell.DOG)
            dog_pos = (dog_idx // self.cols, dog_idx % self.cols)
            self._last_dog_sheltered = dog_sheltered
        else:
            self._last_dog_sheltered = False
        shelter_cells = tuple((idx // self.cols, idx % self.cols)
                              for idx, ok in enumerate(shelter_full) if ok)
        if shelter_debug:
            # 首帧/变化时记录原始几何指标，供后续真机样本校准阈值（纯诊断，不影响判定）
            try:
                self.last_shelter_metrics = shelter_debug[:8]
            except Exception:
                pass
        else:
            try:
                self.last_shelter_metrics = []
            except Exception:
                pass

        grid = [flat[r * self.cols:(r + 1) * self.cols] for r in range(self.rows)]
        laser_cols = self._detect_laser_cols(board, laser)
        # 0.3.20 H27：下落前抖动的视觉观测（仅狗头上方 4 行 × ±2 列、可落块、排除狗格/激光列）。
        # 直接复用已算好的颜色布尔 mask，对少量候选格求前景质心 x；漂移/下落时 x 基本不变，抖动才有横向位移。
        shake_x: dict[tuple[int, int], float] = {}
        if dog_pos is not None:
            dr, dc = int(dog_pos[0]), int(dog_pos[1])
            fg = cv2.bitwise_or(cv2.bitwise_or(white, red), cv2.bitwise_or(blue, purple))
            laser_set = set(int(v) for v in laser_cols)
            for rr in range(max(0, dr - 4), dr):
                for cc in range(max(0, dc - 2), min(self.cols, dc + 3)):
                    if cc in laser_set:
                        continue
                    cell = int(grid[rr][cc])
                    if cell not in (int(HoundCell.BLOCK_RED), int(HoundCell.BLOCK_BLUE),
                                    int(HoundCell.BLOCK_PURPLE), int(HoundCell.BLOCK_WHITE),
                                    int(HoundCell.SPARTAN), int(HoundCell.SPARTAN_CRACKED)):
                        continue
                    x1, y1, x2, y2 = geom.boxes[rr * self.cols + cc]
                    if x2 <= x1 or y2 <= y1:
                        continue
                    sub = fg[y1:y2, x1:x2]
                    m = cv2.moments(sub.astype(np.uint8), binaryImage=True)
                    if m['m00'] <= 0:
                        continue
                    frac = float(m['m00']) / float((x2 - x1) * (y2 - y1))
                    if frac < 0.02:
                        continue
                    shake_x[(rr, cc)] = float(m['m10'] / m['m00']) / float(x2 - x1)
        return HoundsRawFrame(board, grid, dog_pos, laser_cols, self._frame_counter, shake_x,
                              spike_traps=spike_traps, dog_sheltered=dog_sheltered,
                              shelter_cells=shelter_cells)

    def sample_layer_stone(self, rgb: MatLike, grid: list[list[int]] | None = None) -> dict:
        """0.3.8 H3：只读诊断——用 `HOUNDS_LAYER_STONE_HSV` 复算每格灰蓝「百层石板」占格率并汇总。

        不修改任何阈值、不修改视觉状态；仅在 depth≥100 且 L=0 且 H 满格时由操作层调用一次并记日志，
        用于判断「百层块被看成 HARD」是否因为阈值（S 下限等）没命中。
        """
        out: dict = {'ok': False}
        try:
            if rgb is None or getattr(rgb, 'ndim', 0) != 3 or rgb.shape[2] < 3:
                return out
            frame_h, frame_w = rgb.shape[:2]
            geom = self._geom_for(frame_w, frame_h)
            if geom is None:
                return out
            board = geom.board
            crop = rgb[board.y1:board.y2, board.x1:board.x2]
            hsv = to_hsv(crop)
            stone = in_hsv_range(hsv, palette.HOUNDS_LAYER_STONE_HSV)
            ii_stone = cv2.integral(stone)
            thr = float(palette.HOUNDS_LAYER_STONE_MIN_FRACTION)
            sfs: list[float] = []
            hard_sfs: list[float] = []
            for idx, (x1, y1, x2, y2) in enumerate(geom.boxes):
                if x2 <= x1 or y2 <= y1:
                    continue
                sf = _integral_frac(ii_stone, x1, y1, x2, y2, float((x2 - x1) * (y2 - y1)))
                sfs.append(sf)
                if grid is not None:
                    r, c = divmod(idx, self.cols)
                    if 0 <= r < len(grid) and 0 <= c < len(grid[r]) and int(grid[r][c]) == int(HoundCell.HARD):
                        hard_sfs.append(sf)
            if sfs:
                ordered = sorted(sfs)
                n = len(ordered)
                out = {
                    'ok': True,
                    'threshold': thr,
                    'n_cells': n,
                    'max_sf': round(ordered[-1], 3),
                    'mean_sf': round(sum(ordered) / n, 3),
                    'p90_sf': round(ordered[int(0.9 * (n - 1))], 3),
                    'n_ge_thr': sum(1 for v in sfs if v >= thr),
                    'n_hard': len(hard_sfs),
                    'hard_max_sf': round(max(hard_sfs), 3) if hard_sfs else 0.0,
                    'hard_mean_sf': round(sum(hard_sfs) / len(hard_sfs), 3) if hard_sfs else 0.0,
                    'hard_n_ge_thr': sum(1 for v in hard_sfs if v >= thr),
                }
        except Exception:
            out = {'ok': False}
        return out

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