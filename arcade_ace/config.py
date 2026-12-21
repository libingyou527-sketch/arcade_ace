"""电玩店街机大师配置（ApplicationConfig 子类，每个属性对应一项持久化配置）。"""

from __future__ import annotations

from one_dragon.base.operation.application.application_config import ApplicationConfig

from . import const


class ArcadeAceConfig(ApplicationConfig):
    """电玩店街机大师配置。"""

    def __init__(self, instance_idx: int, group_id: str) -> None:
        super().__init__(app_id=const.APP_ID, instance_idx=instance_idx, group_id=group_id)

    # ------------------------------------------------------------ 通用
    @property
    def enable_snake_duel(self) -> bool:
        return bool(self.get('enable_snake_duel', True))

    @enable_snake_duel.setter
    def enable_snake_duel(self, value: bool) -> None:
        self.update('enable_snake_duel', bool(value))

    @property
    def enable_soul_hounds(self) -> bool:
        return bool(self.get('enable_soul_hounds', True))

    @enable_soul_hounds.setter
    def enable_soul_hounds(self, value: bool) -> None:
        self.update('enable_soul_hounds', bool(value))

    @property
    def enable_mach25(self) -> bool:
        return bool(self.get('enable_mach25', True))

    @enable_mach25.setter
    def enable_mach25(self, value: bool) -> None:
        self.update('enable_mach25', bool(value))

    @property
    def enable_bizarre_brigade(self) -> bool:
        return bool(self.get('enable_bizarre_brigade', True))

    @enable_bizarre_brigade.setter
    def enable_bizarre_brigade(self, value: bool) -> None:
        self.update('enable_bizarre_brigade', bool(value))

    @property
    def rounds_per_game(self) -> int:
        return int(self.get('rounds_per_game', 1))

    @rounds_per_game.setter
    def rounds_per_game(self, value: int) -> None:
        self.update('rounds_per_game', max(1, int(value)))

    @property
    def skip_if_done_today(self) -> bool:
        return bool(self.get('skip_if_done_today', False))

    @skip_if_done_today.setter
    def skip_if_done_today(self, value: bool) -> None:
        self.update('skip_if_done_today', bool(value))

    @property
    def max_total_seconds(self) -> int:
        return int(self.get('max_total_seconds', 1800))

    @max_total_seconds.setter
    def max_total_seconds(self, value: int) -> None:
        self.update('max_total_seconds', int(value))

    @property
    def debug_save_frames(self) -> bool:
        return bool(self.get('debug_save_frames', False))

    @debug_save_frames.setter
    def debug_save_frames(self, value: bool) -> None:
        self.update('debug_save_frames', bool(value))

    @property
    def force_foreground_keyboard(self) -> bool:
        return bool(self.get('force_foreground_keyboard', True))

    @force_foreground_keyboard.setter
    def force_foreground_keyboard(self, value: bool) -> None:
        self.update('force_foreground_keyboard', bool(value))

    # ------------------------------------------------------------ 键位
    @property
    def key_up(self) -> str:
        return str(self.get('key_up', 'w'))

    @key_up.setter
    def key_up(self, value: str) -> None:
        self.update('key_up', str(value).strip() or 'w')

    @property
    def key_down(self) -> str:
        return str(self.get('key_down', 's'))

    @key_down.setter
    def key_down(self, value: str) -> None:
        self.update('key_down', str(value).strip() or 's')

    @property
    def key_left(self) -> str:
        return str(self.get('key_left', 'a'))

    @key_left.setter
    def key_left(self, value: str) -> None:
        self.update('key_left', str(value).strip() or 'a')

    @property
    def key_right(self) -> str:
        return str(self.get('key_right', 'd'))

    @key_right.setter
    def key_right(self, value: str) -> None:
        self.update('key_right', str(value).strip() or 'd')

    @property
    def key_attack(self) -> str:
        return str(self.get('key_attack', 'j'))

    @key_attack.setter
    def key_attack(self, value: str) -> None:
        self.update('key_attack', str(value).strip() or 'j')

    @property
    def key_jump(self) -> str:
        return str(self.get('key_jump', 'k'))

    @key_jump.setter
    def key_jump(self, value: str) -> None:
        self.update('key_jump', str(value).strip() or 'k')

    # ------------------------------------------------------------ 蛇对蛇
    @property
    def snake_profile(self) -> str:
        return str(self.get('snake_profile', 'balanced'))

    @snake_profile.setter
    def snake_profile(self, value: str) -> None:
        self.update('snake_profile', str(value))

    @property
    def snake_max_round_seconds(self) -> int:
        return int(self.get('snake_max_round_seconds', 600))

    @snake_max_round_seconds.setter
    def snake_max_round_seconds(self, value: int) -> None:
        self.update('snake_max_round_seconds', max(10, int(value)))

    @property
    def snake_cols(self) -> int:
        return int(self.get('snake_cols', 0))

    @snake_cols.setter
    def snake_cols(self, value: int) -> None:
        self.update('snake_cols', max(0, int(value)))

    @property
    def snake_rows(self) -> int:
        return int(self.get('snake_rows', 0))

    @snake_rows.setter
    def snake_rows(self, value: int) -> None:
        self.update('snake_rows', max(0, int(value)))

    # ------------------------------------------------------------ 噬魂犬3
    @property
    def hounds_profile(self) -> str:
        return str(self.get('hounds_profile', 'depth'))

    @hounds_profile.setter
    def hounds_profile(self, value: str) -> None:
        self.update('hounds_profile', str(value))

    @property
    def hounds_max_round_seconds(self) -> int:
        return int(self.get('hounds_max_round_seconds', 900))

    @hounds_max_round_seconds.setter
    def hounds_max_round_seconds(self, value: int) -> None:
        self.update('hounds_max_round_seconds', max(10, int(value)))

    @property
    def hounds_energy_warn_seconds(self) -> int:
        return int(self.get('hounds_energy_warn_seconds', 18))

    @hounds_energy_warn_seconds.setter
    def hounds_energy_warn_seconds(self, value: int) -> None:
        self.update('hounds_energy_warn_seconds', max(0, int(value)))

    @property
    def hounds_avoid_laser(self) -> bool:
        return bool(self.get('hounds_avoid_laser', True))

    @hounds_avoid_laser.setter
    def hounds_avoid_laser(self, value: bool) -> None:
        self.update('hounds_avoid_laser', bool(value))

    # ------------------------------------------------------------ 25马赫
    @property
    def mach25_profile(self) -> str:
        return str(self.get('mach25_profile', 'high_score'))

    @mach25_profile.setter
    def mach25_profile(self, value: str) -> None:
        self.update('mach25_profile', str(value))

    @property
    def mach25_max_round_seconds(self) -> int:
        return int(self.get('mach25_max_round_seconds', 240))

    @mach25_max_round_seconds.setter
    def mach25_max_round_seconds(self, value: int) -> None:
        self.update('mach25_max_round_seconds', max(10, int(value)))

    @property
    def mach25_lane_count(self) -> int:
        return int(self.get('mach25_lane_count', 5))

    @mach25_lane_count.setter
    def mach25_lane_count(self, value: int) -> None:
        self.update('mach25_lane_count', max(2, min(9, int(value))))

    @property
    def mach25_switch_times(self) -> int:
        return int(self.get('mach25_switch_times', 0))

    @mach25_switch_times.setter
    def mach25_switch_times(self, value: int) -> None:
        self.update('mach25_switch_times', max(0, int(value)))

    @property
    def mach25_enable_m3(self) -> bool:
        """0.3.9 M3 换道决策开关：默认 False（验证期保持默认关、配置可开；实机验证通过后再单独提交翻默认 True）。
        M1 离线指标（tools/eval_mach25_m1.py）仅作视觉层诊断参考、不再是门禁；M3 去留由实机验证决定。"""
        return bool(self.get('mach25_enable_m3', False))

    @mach25_enable_m3.setter
    def mach25_enable_m3(self, value: bool) -> None:
        self.update('mach25_enable_m3', bool(value))

    # ------------------------------------------------------------ 怪奇旅伴
    @property
    def brigade_profile(self) -> str:
        return str(self.get('brigade_profile', 'balanced'))

    @brigade_profile.setter
    def brigade_profile(self, value: str) -> None:
        self.update('brigade_profile', str(value))

    @property
    def brigade_character(self) -> str:
        return str(self.get('brigade_character', '阿工'))

    @brigade_character.setter
    def brigade_character(self, value: str) -> None:
        self.update('brigade_character', str(value).strip())

    @property
    def brigade_auto_shop(self) -> bool:
        return bool(self.get('brigade_auto_shop', True))

    @brigade_auto_shop.setter
    def brigade_auto_shop(self, value: bool) -> None:
        self.update('brigade_auto_shop', bool(value))

    @property
    def brigade_max_refresh(self) -> int:
        return int(self.get('brigade_max_refresh', 2))

    @brigade_max_refresh.setter
    def brigade_max_refresh(self, value: int) -> None:
        self.update('brigade_max_refresh', max(0, int(value)))

    @property
    def brigade_max_round_seconds(self) -> int:
        return int(self.get('brigade_max_round_seconds', 1800))

    @brigade_max_round_seconds.setter
    def brigade_max_round_seconds(self, value: int) -> None:
        self.update('brigade_max_round_seconds', max(10, int(value)))