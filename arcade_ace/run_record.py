"""电玩店街机大师运行记录：历史最佳分 + 每日统计 + 最近退出原因。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.operation.application_run_record import AppRunRecord

from . import const

if TYPE_CHECKING:
    from .config import ArcadeAceConfig

_MAX_STATS_DAYS = 14


class ArcadeAceRunRecord(AppRunRecord):
    """自定义运行记录。

    - 默认不阻断重复刷分：``skip_if_done_today=False`` 时 ``is_done`` 恒为 False；
    - 开启 ``skip_if_done_today`` 后，当天成功过才返回 True（一条龙/重复运行可跳过）；
    - 每次一局结束后调用 ``record_result`` 原子写入历史最高分、当日累计与最近退出原因。
    """

    def __init__(self, config: ArcadeAceConfig | None = None,
                 instance_idx: int | None = None,
                 game_refresh_hour_offset: int = 0) -> None:
        self.config: ArcadeAceConfig | None = config
        super().__init__(
            app_id=const.APP_ID,
            instance_idx=instance_idx,
            game_refresh_hour_offset=game_refresh_hour_offset,
        )

    @property
    def is_done(self) -> bool:
        if self.config is not None and not bool(self.config.skip_if_done_today):
            return False
        if self.run_status != AppRunRecord.STATUS_SUCCESS:
            return False
        return self.dt == self.get_current_dt()

    @property
    def run_status_under_now(self) -> int:
        if self._should_reset_by_dt():
            return AppRunRecord.STATUS_WAIT
        return self.run_status

    # ------------------------------------------------------------ 数据访问
    @property
    def best_scores(self) -> dict[str, int]:
        raw: Any = self.get('best_scores', {})
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for k, v in raw.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[str(k)] = int(v)
        return out

    def best_score(self, game_id: str) -> int:
        return int(self.best_scores.get(game_id, 0))

    @property
    def today_stats(self) -> dict[str, dict[str, int]]:
        dt = self.get_current_dt()
        stats: Any = self.get('stats', {})
        if not isinstance(stats, dict):
            return {}
        day = stats.get(dt, {})
        return day if isinstance(day, dict) else {}

    def record_result(self, game_id: str, score: int = 0, rounds: int = 1,
                      stop_reason: str = '') -> int:
        """记录一局结果，返回该游戏新的历史最高分。"""
        score = max(0, int(score or 0))
        rounds = max(0, int(rounds))
        dt = self.get_current_dt()

        # 1) 历史最佳
        best = dict(self.best_scores)
        new_best = max(int(best.get(game_id, 0)), score)
        best[game_id] = new_best

        # 2) 当日统计（最多保留最近 _MAX_STATS_DAYS 天）
        stats_raw: Any = self.get('stats', {})
        stats: dict[str, Any] = dict(stats_raw) if isinstance(stats_raw, dict) else {}
        day: dict[str, Any] = dict(stats.get(dt, {})) if isinstance(stats.get(dt), dict) else {}
        entry: dict[str, Any] = dict(day.get(game_id, {})) if isinstance(day.get(game_id), dict) else {}
        entry['rounds'] = int(entry.get('rounds', 0)) + rounds
        entry['best_score'] = max(int(entry.get('best_score', 0)), score)
        entry['total_score'] = int(entry.get('total_score', 0)) + score
        day[game_id] = entry
        stats[dt] = day
        if len(stats) > _MAX_STATS_DAYS:
            for old_key in sorted(stats.keys())[:-_MAX_STATS_DAYS]:
                stats.pop(old_key, None)

        # 3) 最近一次退出原因
        records_raw: Any = self.get('records', {})
        records: dict[str, Any] = dict(records_raw) if isinstance(records_raw, dict) else {}
        records[game_id] = {
            'stop_reason': str(stop_reason or ''),
            'score': score,
            'at': int(time.time()),
        }

        self.update('best_scores', best, False)
        self.update('stats', stats, False)
        self.update('records', records, False)
        self.save()
        return new_best

    def reset_record(self) -> None:
        super().reset_record()
        self.update('best_scores', {}, False)
        self.update('stats', {}, False)
        self.update('records', {}, False)
        self.save()