"""四款电玩店小游戏的元数据与名称匹配工具（纯 Python，无第三方依赖）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..const import (
    ALL_GAME_IDS,
    GAME_BIZARRE_BRIGADE,
    GAME_MACH25,
    GAME_SNAKE_DUEL,
    GAME_SOUL_HOUNDS,
)


@dataclass(frozen=True)
class GameMeta:
    """一款电玩店小游戏的元数据。"""

    game_id: str
    name: str                    # 电玩店「游戏名称」区域里显示的名称
    aliases: tuple[str, ...]     # OCR 可能出现的写法/别名
    enable_prop: str             # 对应 ArcadeAceConfig 的开关属性名
    order: int = 0               # 默认执行顺序


GAME_META: dict[str, GameMeta] = {
    GAME_SNAKE_DUEL: GameMeta(
        game_id=GAME_SNAKE_DUEL,
        name='蛇对蛇',
        aliases=('蛇对蛇', '蛇对蛇决斗', 'snake duel', 'snakeduel'),
        enable_prop='enable_snake_duel',
        order=1,
    ),
    GAME_SOUL_HOUNDS: GameMeta(
        game_id=GAME_SOUL_HOUNDS,
        name='噬魂犬3',
        aliases=('噬魂犬3', '噬魂犬', '噬魂犬Ⅲ'),
        enable_prop='enable_soul_hounds',
        order=2,
    ),
    GAME_MACH25: GameMeta(
        game_id=GAME_MACH25,
        name='25马赫',
        aliases=('25马赫', '25 马赫', '25马赫mach25', 'mach25', 'mach 25'),
        enable_prop='enable_mach25',
        order=3,
    ),
    GAME_BIZARRE_BRIGADE: GameMeta(
        game_id=GAME_BIZARRE_BRIGADE,
        name='怪奇旅伴',
        aliases=('怪奇旅伴', '怪奇伴侣', 'bizarre brigade', 'bizarrebrigade'),
        enable_prop='enable_bizarre_brigade',
        order=4,
    ),
}

_PUNCT_RE = re.compile(r'[\s\-_:：.,，。·「」『』()（）\[\]【】]+')


def normalize_name(text: str) -> str:
    """归一化名称：去空白与标点、转小写。"""
    if not text:
        return ''
    return _PUNCT_RE.sub('', text).strip().lower()


def game_meta(game_id: str) -> GameMeta:
    """按 id 取游戏元数据。"""
    if game_id not in GAME_META:
        raise KeyError(f'未知的小游戏 id: {game_id}')
    return GAME_META[game_id]


def ordered_game_ids() -> list[str]:
    """按默认执行顺序返回全部游戏 id。"""
    return sorted(ALL_GAME_IDS, key=lambda gid: GAME_META[gid].order)


def match_game_text(text: str, game_id: str) -> bool:
    """判断电玩店「游戏名称」区域 OCR 文本是否匹配指定游戏（容忍 OCR 漏字/错字）。

    规则：归一化后任一别名被包含 / 包含文本 / 相似度 >= 0.6。
    """
    norm = normalize_name(text)
    if not norm:
        return False
    meta = game_meta(game_id)
    candidates = (meta.name, *meta.aliases)
    for cand in candidates:
        c = normalize_name(cand)
        if not c:
            continue
        if c in norm or norm in c:
            return True
        if SequenceMatcher(None, c, norm).ratio() >= 0.6:
            return True
    return False


def identify_game(text: str) -> str | None:
    """从 OCR 文本反查是哪一款游戏，识别不了返回 None。"""
    for gid in ALL_GAME_IDS:
        if match_game_text(text, gid):
            return gid
    return None