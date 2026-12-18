"""节拍、限频、冷却等纯标准库时间工具。"""

from __future__ import annotations

import time


def mono() -> float:
    """单调时钟（秒）。"""
    return time.monotonic()


def clamp(value: float, lo: float, hi: float) -> float:
    """把数值夹在 [lo, hi]。"""
    return max(lo, min(hi, value))


class RateLimiter:
    """限频器：每隔 interval 秒只允许一次 ``ready()`` 返回 True。"""

    def __init__(self, interval: float) -> None:
        self.interval: float = max(0.0, float(interval))
        self._last: float = -1e18

    def ready(self) -> bool:
        now = mono()
        if now - self._last >= self.interval:
            self._last = now
            return True
        return False

    def reset(self) -> None:
        self._last = -1e18


class Cooldown:
    """冷却器：``trigger()`` 后 interval 秒内 ``ready()`` 为 False。"""

    def __init__(self, interval: float) -> None:
        self.interval: float = max(0.0, float(interval))
        self._until: float = 0.0

    def ready(self) -> bool:
        return mono() >= self._until

    def trigger(self) -> None:
        self._until = mono() + self.interval

    def reset(self) -> None:
        self._until = 0.0