"""OCR 分数解析（纯标准库，无第三方/主程序依赖，可独立单测）。"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

_DIGIT_FIX_TABLE = str.maketrans({
    'O': '0', 'o': '0', 'D': '0', 'Q': '0',
    'l': '1', 'I': '1', '|': '1', '!': '1',
    'S': '5', 's': '5',
    'B': '8',
    'Z': '2', 'z': '2',
    'g': '9', 'q': '9',
})

# 结算/成绩栏常见标签（按优先级）
SCORE_LABELS: tuple[str, ...] = (
    '本次成绩', '本次分数', '本局成绩', '本局分数', '最终成绩', '最终分数',
    '最好成绩', '最佳成绩', '历史最佳', '本局得分', '得分', '成绩',
)
# 明显不是分数的数字前缀（击杀数、关数等）
_NON_SCORE_PREFIXES: tuple[str, ...] = ('x', 'X', '×', '*', '第')


# 数字之间的千位分隔符（逗号/空格）先去掉再取数字串
_THOUSANDS_SEP_RE = re.compile(r'(?<=\d)[,，\s　]+(?=\d)')
_DIGIT_RUN_RE = re.compile(r'\d+')


def parse_score_text(text: str) -> int | None:
    """把 OCR 文本尽可能解析为非负整数；无数字返回 None。

    优先取文本里的连续数字串（如 "SCORE: 0000000000005203" → 5203、
    "本次成绩: 52,218,600" → 52218600）；只有在完全没有数字时，才对
    纯数字形近字符（O/l/S/B 等）做修复还原，且跳过含多个英文字母的单词，
    避免把英文 "SCORE" 误当成 500。
    """
    if not text:
        return None
    compact = _THOUSANDS_SEP_RE.sub('', text)
    runs = _DIGIT_RUN_RE.findall(compact)
    if runs:
        best = max(runs, key=lambda r: (len(r), r))
        try:
            return int(best)
        except ValueError:
            return None
    fixed = text.translate(_DIGIT_FIX_TABLE)
    # 含两个及以上连续英文字母的文本（如 SCORE / 单词）不当作数字
    if re.search(r'[A-Za-z]{2,}', fixed):
        return None
    digits = ''.join(ch for ch in fixed if ch.isdigit())
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _extract_after_label(text: str, label: str) -> int | None:
    idx = text.find(label)
    if idx < 0:
        return None
    rest = text[idx + len(label):]
    return parse_score_text(rest)


def extract_score_from_words(words: Iterable[tuple[str, float, float]]) -> int:
    """从 OCR 词表（text, cx, cy）中解析「本次/本局成绩」。

    优先取成绩标签后的数字；其次取标签同一行右侧最近数字；再次取含 SCORE/分数 的词；
    最后回退到全屏最大合法数字（跳过 x249 这类数量标记）。找不到返回 0。
    """
    items: list[tuple[str, float, float]] = [
        (str(t), float(cx), float(cy)) for t, cx, cy in words if str(t).strip()
    ]
    if not items:
        return 0

    # 1) 同一个 OCR 词里同时包含标签和数字
    for label in SCORE_LABELS:
        for text, _, _ in items:
            val = _extract_after_label(text, label)
            if val is not None:
                return val

    # 2) 标签词与数字词同一行，且数字在其右侧
    for label in SCORE_LABELS:
        for text, cx, cy in items:
            if label not in text:
                continue
            candidates: list[tuple[float, int]] = []
            for text2, cx2, cy2 in items:
                if text2 == text and cx2 == cx and cy2 == cy:
                    continue
                if abs(cy2 - cy) > 45 or cx2 < cx - 8:
                    continue
                stripped = text2.strip()
                if stripped[:1] in _NON_SCORE_PREFIXES:
                    continue
                val = parse_score_text(stripped)
                if val is not None and val > 0:
                    candidates.append((cx2 - cx, val))
            if candidates:
                candidates.sort()
                return candidates[0][1]

    # 3) SCORE / 分数 关键字词
    for text, _, _ in items:
        if 'SCORE' in text.upper() or '分数' in text:
            val = parse_score_text(text)
            if val is not None:
                return val

    # 4) 兜底：最大合法数字（排除 x249 一类）
    best = 0
    for text, _, _ in items:
        stripped = text.strip()
        if stripped[:1] in _NON_SCORE_PREFIXES:
            continue
        val = parse_score_text(stripped)
        if val is not None and 0 < val <= 99_999_999 and val > best:
            best = val
    return best


def has_any_keyword(texts: Sequence[str], keywords: Iterable[str]) -> bool:
    """文本列表中是否包含任一关键字。"""
    return any(kw in t for kw in keywords for t in texts)