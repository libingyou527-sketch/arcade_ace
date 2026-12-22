"""电玩店街机大师插件设置页：开关、键位、四款游戏 profile 与上限配置。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon

from one_dragon.base.config.config_item import ConfigItem
from one_dragon_qt.services.app_setting.app_setting_provider import GroupIdMixin
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import ComboBoxSettingCard
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import SpinBoxSettingCard
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface

from . import const
from .data.shop_priority import PROFILE_LABELS

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

SNAKE_PROFILE_OPTIONS: list[tuple[str, str]] = [
    ('balanced', '通用均衡（追道具 + 贴边环游）'),
    ('high_score', '高分保守（优先长局环游）'),
    ('boost_marathon', '加速马拉松（冲单次加速时长）'),
    ('short_life', '短小精悍（开局撞墙，长度 1 结束）'),
    ('crash_wall', '禁止通行（撞边界结束）'),
    ('crash_enemy', '冤家路窄（撞其他蛇结束）'),
]
HOUNDS_PROFILE_OPTIONS: list[tuple[str, str]] = [
    ('depth', '冲深度（向下挖，低能量才找石榴）'),
    ('pomegranate', '石榴收集（见石榴就吃）'),
    ('safe', '稳健推进（默认：提前找石榴保能量，受困不无限空等）'),
]
MACH25_PROFILE_OPTIONS: list[tuple[str, str]] = [
    ('high_score', '冲高分（避锥 + 吃时钟/加速）'),
    ('pacifist', '视若珍宝（不拾取任何道具）'),
    ('first_crash', '死水（不转向直撞第一排）'),
    ('invincible_hunt', '无敌猎手（优先吃加速凑无敌）'),
    ('survive', '保守生存'),
]


class ArcadeAceSettingInterface(VerticalScrollInterface, GroupIdMixin):
    """电玩店街机大师配置界面。"""

    def __init__(self, ctx: ZContext, parent: QWidget | None = None) -> None:
        super().__init__(
            content_widget=None,
            object_name='arcade_ace_setting_interface',
            nav_text_cn='电玩店街机大师',
            parent=parent,
        )
        self.ctx: ZContext = ctx
        self.config = None
        self._cards: list[tuple[object, str]] = []

    def _add(self, layout: QVBoxLayout, card: object, prop: str) -> None:
        layout.addWidget(card)  # type: ignore[arg-type]
        if prop:
            self._cards.append((card, prop))

    def get_content_widget(self) -> QWidget:
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        intro = CaptionLabel(
            '在六分街「金手指电玩店」自动游玩蛇对蛇 / 噬魂犬3 / 25马赫 / 怪奇旅伴，核心目标是拿高分与做成就。\n'
            '首次使用建议先在真机观察一局，必要时按下方的「保存调试帧」配合 docs/校准指南.md 调整阈值与键位。',
            widget,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # ---------------- 通用
        self._add(layout, CaptionLabel('通用', widget), '')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.GAME, title='启用 蛇对蛇', content='自动游玩蛇对蛇'), 'enable_snake_duel')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.GAME, title='启用 噬魂犬3', content='自动游玩噬魂犬3'), 'enable_soul_hounds')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.GAME, title='启用 25马赫（测试版）', content='自动游玩25马赫（测试版：最大帧率识别 + 防守提前选道 + 按键时长标定）'), 'enable_mach25')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.GAME, title='启用 怪奇旅伴', content='自动游玩怪奇旅伴'), 'enable_bizarre_brigade')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='每款游戏局数', content='按顺序每款游戏连续玩的局数（1-99）', step=1, minimum=1, maximum=99), 'rounds_per_game')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.CHECKBOX, title='今日已完成则跳过', content='默认关闭以支持反复刷成就；开启后当天成功后跳过'), 'skip_if_done_today')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='应用总时长上限（秒）', content='0 表示不限；到时后结束本次运行并正常退出'), 'max_total_seconds')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.SETTING, title='保存调试帧', content='每局开始保存一张截图到 plugin_data/arcade_ace/debug 便于校准'), 'debug_save_frames')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.SETTING, title='实时操控强制前台键盘', content='后台模式下自动临时切换前台键盘并在结束后恢复'), 'force_foreground_keyboard')

        # ---------------- 键位
        self._add(layout, CaptionLabel('键位（单字符或 space/esc/enter 等按键名）', widget), '')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='上', content='默认 w', input_placeholder='w'), 'key_up')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='下', content='默认 s', input_placeholder='s'), 'key_down')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='左', content='默认 a', input_placeholder='a'), 'key_left')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='右', content='默认 d', input_placeholder='d'), 'key_right')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='攻击/加速键', content='蛇对蛇加速、噬魂犬挖掘；默认 j', input_placeholder='j'), 'key_attack')
        self._add(layout, TextSettingCard(icon=FluentIcon.SETTING, title='跳跃键', content='噬魂犬跳跃；默认 k（可改 space）', input_placeholder='k'), 'key_jump')

        # ---------------- 蛇对蛇
        self._add(layout, CaptionLabel('蛇对蛇', widget), '')
        self._snake_profile = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='蛇策略 profile', content='不同 profile 对应不同成就路线')
        self._snake_profile.set_options_by_list([ConfigItem(label, value) for value, label in SNAKE_PROFILE_OPTIONS])
        self._add(layout, self._snake_profile, 'snake_profile')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='单局上限（秒）', content='超时自动结束本局', step=10, minimum=10, maximum=7200), 'snake_max_round_seconds')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='棋盘列数（0=自动）', content='自动识别失败时可手动指定', step=1, minimum=0, maximum=80), 'snake_cols')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='棋盘行数（0=自动）', content='自动识别失败时可手动指定', step=1, minimum=0, maximum=80), 'snake_rows')

        # ---------------- 噬魂犬3
        self._add(layout, CaptionLabel('噬魂犬3', widget), '')
        self._hounds_profile = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='噬魂犬策略 profile', content='冲深度 / 石榴 / 稳健')
        self._hounds_profile.set_options_by_list([ConfigItem(label, value) for value, label in HOUNDS_PROFILE_OPTIONS])
        self._add(layout, self._hounds_profile, 'hounds_profile')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='单局上限（秒）', content='超时自动结束本局', step=10, minimum=10, maximum=7200), 'hounds_max_round_seconds')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='能量告急阈值（秒）', content='剩余能量低于此值优先寻找艳色石榴', step=1, minimum=0, maximum=120), 'hounds_energy_warn_seconds')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.SETTING, title='深层激光规避', content='检测到激光列时下蹲等待'), 'hounds_avoid_laser')

        # ---------------- 25马赫
        self._add(layout, CaptionLabel('25马赫', widget), '')
        self._mach25_profile = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='25马赫策略 profile', content='不同 profile 对应不同成就路线')
        self._mach25_profile.set_options_by_list([ConfigItem(label, value) for value, label in MACH25_PROFILE_OPTIONS])
        self._add(layout, self._mach25_profile, 'mach25_profile')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='单局上限（秒）', content='超时自动结束本局', step=10, minimum=10, maximum=3600), 'mach25_max_round_seconds')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='车道数', content='默认 5', step=1, minimum=2, maximum=9), 'mach25_lane_count')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='选车切换次数', content='选择困难症成就设 10，其余 0', step=1, minimum=0, maximum=50), 'mach25_switch_times')

        # ---------------- 怪奇旅伴
        self._add(layout, CaptionLabel('怪奇旅伴', widget), '')
        self._brigade_profile = ComboBoxSettingCard(icon=FluentIcon.PLAY, title='旅伴流派 profile', content='商店购买优先级与核心羁绊')
        self._brigade_profile.set_options_by_list([ConfigItem(PROFILE_LABELS.get(k, k), k) for k in ('balanced', 'cabbage', 'treasure', 'king', 'purple', 'oldkid')])
        self._add(layout, self._brigade_profile, 'brigade_profile')
        self._add(layout, TextSettingCard(icon=FluentIcon.PEOPLE, title='目标探梦者', content='选人界面 OCR 匹配的角色名；留空则使用默认角色', input_placeholder='阿工'), 'brigade_character')
        self._add(layout, SwitchSettingCard(icon=FluentIcon.CHECKBOX, title='商店自动购买', content='关闭后每波结束直接离开商店'), 'brigade_auto_shop')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='每波最大刷新次数', content='仅在本轮无值得购买项时刷新', step=1, minimum=0, maximum=10), 'brigade_max_refresh')
        self._add(layout, SpinBoxSettingCard(icon=FluentIcon.HISTORY, title='单局上限（秒）', content='超时自动结束本局', step=10, minimum=10, maximum=14400), 'brigade_max_round_seconds')

        layout.addStretch(1)
        return widget

    def on_interface_shown(self) -> None:
        super().on_interface_shown()
        self.config = self.ctx.run_context.get_config(
            app_id=const.APP_ID,
            instance_idx=self.ctx.current_instance_idx,
            group_id=self.group_id,
        )
        for card, prop in self._cards:
            if not prop:
                continue
            try:
                card.init_with_adapter(get_prop_adapter(self.config, prop))  # type: ignore[attr-defined]
            except Exception:
                pass