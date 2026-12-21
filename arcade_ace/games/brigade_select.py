"""怪奇旅伴选人阶段纯逻辑（0.3.9 B1/B2/B4）：角色名坐标 → 选人网格 → WASD 走位计划。

真机口径（用户确认）：
- 选人用 **WASD 短按**移动光标（不是鼠标点击），**J** 确认「使用角色」；
- 选好角色后还需要再按一次 **J** 才开始战斗（两段式确认：第一次 J=使用角色，第二次 J=开始战斗）；
- 设置里指定 `brigade_character` 时：OCR 角色名坐标 → 换算到选人网格格 (row, col) → 从第一格 (0,0)
  按 `右×col`、`下×row` 走过去再 J；角色名 OCR 找不到 → 不移动、默认第一格直接 J，不卡死。

本模块不依赖 one_dragon / cv2，可被单测直接导入。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..data import palette


@dataclass
class SelectPlan:
    """一次选人阶段的走位计划。"""
    row: int = 0
    col: int = 0
    moves: tuple[str, ...] = ()          # 方向名序列：'right' / 'down'（由 (0,0) 出发）
    label: str = ''                      # 日志用：目标角色 / 默认第一格
    found: bool = False                  # 是否在 OCR 词表里找到了指定角色名


def cell_from_name_pos(cx: float, cy: float, w: int, h: int,
                       roi: tuple[float, float, float, float] | None = None,
                       rows: int | None = None,
                       cols: int | None = None) -> tuple[int, int]:
    """把 OCR 到的角色名中心像素坐标 (cx, cy) 换算成选人网格格 (row, col)，越界钳制到 [0, n-1]。"""
    rows = int(palette.BRIGADE_SELECT_ROWS if rows is None else rows)
    cols = int(palette.BRIGADE_SELECT_COLS if cols is None else cols)
    if rows <= 0 or cols <= 0 or w <= 0 or h <= 0:
        return 0, 0
    x1, y1, x2, y2 = palette.BRIGADE_SELECT_ROI if roi is None else roi
    fx = (float(cx) / float(w) - x1) / max(1e-6, float(x2) - float(x1))
    fy = (float(cy) / float(h) - y1) / max(1e-6, float(y2) - float(y1))
    fx = min(max(fx, 0.0), 0.999999)
    fy = min(max(fy, 0.0), 0.999999)
    col = int(fx * cols)
    row = int(fy * rows)
    return row, col


def moves_from_origin(row: int, col: int) -> tuple[str, ...]:
    """光标默认停在第 1 格 (0,0)：先右 col 步、再下 row 步（网格导航不换行，先横后竖最稳）。"""
    row = max(0, int(row))
    col = max(0, int(col))
    return tuple(['right'] * col + ['down'] * row)


def plan_select(char: str, words: list[tuple[str, float, float]], w: int, h: int,
                roi: tuple[float, float, float, float] | None = None,
                rows: int | None = None,
                cols: int | None = None) -> SelectPlan:
    """根据设置里的目标角色名 + 整屏 OCR 词表生成选人计划。

    words: [(text, cx, cy)]，cx/cy 为整屏像素坐标。
    """
    char = str(char or '').strip()
    if not char:
        return SelectPlan(label='未指定角色 → 默认第一格直接按 J', found=False)
    hit: tuple[str, float, float] | None = None
    for text, cx, cy in words:
        if char in text:
            hit = (text, cx, cy)
            break
    if hit is None:
        return SelectPlan(label=f'未找到角色『{char}』→ 默认第一格直接按 J', found=False)
    text, cx, cy = hit
    row, col = cell_from_name_pos(cx, cy, w, h, roi=roi, rows=rows, cols=cols)
    moves = moves_from_origin(row, col)
    label = f"角色『{text}』格=({row},{col}) 走位={'→'.join(moves) if moves else '原地'}"
    return SelectPlan(row=row, col=col, moves=moves, label=label, found=True)


def classify_select_words(words: list[tuple[str, float, float]]) -> str | None:
    """0.3.9 B3：阶段归类（收紧 shop 口径；「按[J]键继续」不算 shop）。

    返回 'result' / 'shop' / 'select' / 'battle' / None。
    - shop 必须看到「购买 / 买入」，或「金币」且画面没有战斗波次字样「波」；
    - select 关键词含「探梦者 / 选择角色 / 选择探梦 / 使用角色 / 准备出发」；
    - battle 只认含「波」的词。
    """
    joined = '|'.join(t for t, _, _ in words)
    if any(k in joined for k in ('挑战失败', '通关', '结算', '本局结束', '游戏结束')):
        return 'result'
    has_buy = any(k in joined for k in ('购买', '买入'))
    has_coin = '金币' in joined
    has_wave = '波' in joined
    if has_buy or (has_coin and not has_wave):
        return 'shop'
    if any(k in joined for k in ('探梦者', '选择角色', '选择探梦', '使用角色', '准备出发')):
        return 'select'
    if has_wave:
        return 'battle'
    return None


_LEAVE_WORDS: tuple[str, ...] = ('下一波', '开始下一波', '出发', '跳过', '离开', '继续')
_LEAVE_DENY: tuple[str, ...] = ('键', '[', ']', '按')   # 形如「按[J]键继续」的提示词


def find_leave_pos(words: list[tuple[str, float, float]]) -> tuple[str, float, float] | None:
    """在商店/结算词表里找「离开商店进入下一波」按钮。

    0.3.9 B3：显式排除含「键 / [ / ] / 按」的提示词 —— 「按[J]键继续」是结算提示，不能当商店离开按钮。
    """
    for kw in _LEAVE_WORDS:
        for text, cx, cy in words:
            if kw not in text:
                continue
            if any(d in text for d in _LEAVE_DENY):
                continue
            return text, cx, cy
    return None