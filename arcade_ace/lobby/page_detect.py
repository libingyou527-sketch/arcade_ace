"""电玩店页面识别与车辆锁定判定（纯标准库，可脱离主程序单测）。

电玩店菜单层级（由外到内）::

    大世界
      └─ 电玩店入口（单人模式 / 联机模式 两张卡片）
           └─ 模式列表（街机模式 / 活动模式 ...）
                └─ 游戏选择轮播页（显示当前游戏名 + 「选择」按钮 + 左右切换箭头）
                     └─ 游戏准备页 / 详情页（显示游戏名 + 「开始游戏」按钮）
                          ├─ 25马赫：选车界面（未解锁车辆显示「…后解锁」等文字）
                          └─ 其他小游戏：直接开始

退出对局后游戏会回到「游戏准备页」（仍显示上一款游戏名），而不是轮播页；旧逻辑只要
OCR 到游戏名就误判为轮播页并反复点「下一个游戏」，导致切换游戏失败。本模块用统一的
文本判定把上述页面区分开，供进入/离开流程做最短路径导航。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..data import games as game_data

PAGE_WORLD = 'world'
PAGE_ARCADE_ENTRANCE = 'arcade_entrance'
PAGE_MODE_LIST = 'mode_list'
PAGE_GAME_SELECT = 'game_select'
PAGE_GAME_DETAIL = 'game_detail'
PAGE_UNKNOWN = 'unknown'

PAGE_NAMES: dict[str, str] = {
    PAGE_WORLD: '大世界',
    PAGE_ARCADE_ENTRANCE: '电玩店入口',
    PAGE_MODE_LIST: '模式列表',
    PAGE_GAME_SELECT: '游戏选择页',
    PAGE_GAME_DETAIL: '游戏准备页',
    PAGE_UNKNOWN: '未知页面',
}

# 只要处于这些页面之一，就说明已经在电玩店菜单体系内，无需再传送/重进电玩店
ARCADE_MENU_PAGES = frozenset({
    PAGE_ARCADE_ENTRANCE,
    PAGE_MODE_LIST,
    PAGE_GAME_SELECT,
    PAGE_GAME_DETAIL,
})

# 25 马赫车辆名 / 选车界面关键词（OCR 容错写法尽量放宽）
MACH25_VEHICLE_KEYWORDS: tuple[str, ...] = (
    '速滑鸭', '微缩飞碟', '异星兽', '魔壶',
    '漩涡出租', '出租车', '座驾', '载具', '选择车辆', '切换车辆',
)
LOCK_KEYWORDS: tuple[str, ...] = (
    '未解锁', '解锁条件', '后解锁', '解锁车辆', '解锁座驾', '尚未解锁',
)


@dataclass
class PageInfo:
    """页面识别结果。"""

    page: str
    game_id: str | None = None
    game_name: str = ''
    has_start_button: bool = False
    has_select_button: bool = False
    locked_vehicle: bool = False
    vehicle_screen: bool = False
    reason: str = ''


def is_page_change(before: PageInfo, after: PageInfo) -> bool:
    """0.3.9 修复：点击后是否已经切到「不同页面 / 不同游戏」。

    用 (page, game_id) 组合判定：点「选择」后从轮播页→准备页、点「下一个游戏」后
    轮播页换了一款游戏都算变化；只是重复读到同一页（过渡动画/加载中的中间帧）不算。
    """
    return (after.page, after.game_id) != (before.page, before.game_id)


def is_locked_vehicle_texts(texts: list[str] | tuple[str, ...]) -> bool:
    """选车界面文字是否表明当前车辆未解锁。

    真机锁定车辆会显示「分数达到 6000 且未得到过任何道具后解锁」等说明；已解锁车辆不出现
    「解锁」说明。已出现「已解锁」时不判锁定。
    """
    joined = '|'.join(t for t in texts if t)
    if not joined:
        return False
    if any(k in joined for k in LOCK_KEYWORDS):
        return True
    return '解锁' in joined and '已解锁' not in joined


def is_vehicle_select_texts(texts: list[str] | tuple[str, ...]) -> bool:
    """文字是否像 25 马赫选车界面（车辆名 / 座驾 / 解锁说明）。"""
    joined = '|'.join(t for t in texts if t)
    if not joined:
        return False
    return any(k in joined for k in MACH25_VEHICLE_KEYWORDS) or is_locked_vehicle_texts(texts)


def classify_arcade_page(
    full_texts: list[str] | tuple[str, ...],
    game_name_text: str = '',
    mode_list_text: str = '',
    bottom_button_text: str = '',
    target_game_id: str | None = None,
) -> PageInfo:
    """根据 OCR 文本判断当前页面。

    参数:
        full_texts: 全屏 OCR 文本列表。
        game_name_text: 游戏名区域 OCR 文本。
        mode_list_text: 模式列表区域 OCR 文本。
        bottom_button_text: 右下主按钮区域 OCR 文本（「选择」/「开始游戏」）。
        target_game_id: 当前目标游戏；仅用于 25 马赫准备页识别选车界面。
    """
    joined = '|'.join(t for t in full_texts if t)
    name_text = (game_name_text or '').strip()
    mode_text = (mode_list_text or '').strip()
    button_text = (bottom_button_text or '').strip()

    game_id = game_data.identify_game(name_text) if name_text else None
    if game_id is None and joined:
        # 全屏文本兜底识别，但只采信别名完全匹配
        game_id = game_data.identify_game(joined)
    game_name = game_data.game_meta(game_id).name if game_id else name_text

    has_start = ('开始游戏' in button_text or '开始' in button_text
                 or ('开始游戏' in joined and game_id is not None))
    # 某些版本「开始游戏」按钮显示为「出发/继续」；只在没有开始按钮且按钮区没有「开始」时
    # 才不算开始，避免把轮播页的「选择」误判。
    has_select = ('选择' in button_text) and not has_start
    if not has_select and not has_start and '选择' in joined and '开始游戏' not in joined:
        has_select = '选项' not in joined and '探梦者' not in joined and '选择角色' not in joined

    locked_vehicle = is_locked_vehicle_texts(full_texts)
    vehicle_screen = is_vehicle_select_texts(full_texts)
    if target_game_id == 'mach25' and game_id == 'mach25' and has_start:
        # 25 马赫点击「选择」后就是选车/准备页，按钮区出现开始即按选车页处理
        vehicle_screen = True

    # 1) 准备页：识别到开始按钮（且不是轮播页）
    if has_start and not has_select:
        return PageInfo(
            page=PAGE_GAME_DETAIL,
            game_id=game_id,
            game_name=game_name,
            has_start_button=True,
            has_select_button=False,
            locked_vehicle=locked_vehicle,
            vehicle_screen=vehicle_screen,
            reason='start_button',
        )

    # 2) 模式列表：包含「街机模式」等模式按钮
    if '街机模式' in mode_text or '街机模式' in joined:
        return PageInfo(
            page=PAGE_MODE_LIST,
            reason='mode_list_text',
        )

    # 3) 电玩店入口：单人模式 / 联机模式卡片
    if '单人模式' in joined or '联机模式' in joined:
        return PageInfo(
            page=PAGE_ARCADE_ENTRANCE,
            reason='entrance_cards',
        )

    # 4) 游戏选择轮播页：识别到游戏名或「选择」按钮（但没有开始按钮）
    if game_id is not None or has_select:
        return PageInfo(
            page=PAGE_GAME_SELECT,
            game_id=game_id,
            game_name=game_name,
            has_select_button=has_select,
            reason='select_button' if has_select else 'game_name_only',
        )

    return PageInfo(page=PAGE_UNKNOWN, reason='no_match')