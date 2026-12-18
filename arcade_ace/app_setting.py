"""电玩店街机大师插件的设置入口。"""

from __future__ import annotations

from one_dragon_qt.services.app_setting.app_setting_provider import (
    AppSettingProvider,
    SettingType,
)

from . import const


class ArcadeAceAppSetting(AppSettingProvider):
    """电玩店街机大师应用的设置提供者。"""

    app_id = const.APP_ID
    setting_type = SettingType.INTERFACE

    @staticmethod
    def get_setting_cls() -> type:
        from .setting_interface import ArcadeAceSettingInterface

        return ArcadeAceSettingInterface