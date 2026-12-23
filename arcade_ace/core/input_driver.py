"""低延迟输入驱动。

职责：
- 封装主程序 ``ctx.controller`` 的键盘按下/松开/点按，维护「当前按下集合」账本；
- 点按采用带按住时长的真实按键（``keyboard_controller.press(key, press_time=…)``）：
  主程序 ``btn_tap`` 底层是 pynput ``tap``（按下与松开几乎零间隔），游戏按帧轮询键盘时
  会直接漏掉，表现为蛇不动、ESC 无反应；按住 50ms 可稳定跨过至少 1~2 帧；
- 只发送边沿变化（按住不重复发），切换方向时先释放旧键再按新键；
- 进入实时游玩前，如果主程序处于后台模式（虚拟手柄），临时切到前台键盘模式，
  并在 ``close()`` 时恢复，避免后台模式下 WASD 键名不被识别；
- ``close()`` 可重复调用且不会抛异常（用于 after_operation_done / finally 兜底）。
"""

from __future__ import annotations

import itertools
import queue
import threading
from typing import TYPE_CHECKING, Any, Iterable

from one_dragon.utils.log_utils import log

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

DEFAULT_TAP_PRESS_TIME = 0.05   # 方向/确认键单次按住时长（秒），用于跨过游戏帧轮询
DEFAULT_ESC_PRESS_TIME = 0.15   # ESC 菜单键按住时长（秒）


def press_key_sustained(controller: Any, key: str | None,
                        press_time: float = DEFAULT_TAP_PRESS_TIME) -> None:
    """发送带按住时长的按键。

    前台模式下直接使用主程序键盘控制器的 ``press(key, press_time)``（按下→保持→松开），
    这是主程序内置电玩店操作验证过的发键方式；仅在后台模式/无键盘控制器时退回 ``btn_tap``。
    """
    if not key:
        return
    hold = max(0.02, float(press_time))
    if not bool(getattr(controller, 'background_mode', False)):
        kb = getattr(controller, 'keyboard_controller', None)
        if kb is not None and hasattr(kb, 'press'):
            kb.press(key, press_time=hold)
            return
    controller.btn_tap(key)


class InputDriver:
    """面向实时小游戏的键盘输入驱动。"""

    def __init__(self, ctx: ZContext, force_foreground: bool = True) -> None:
        self.ctx: ZContext = ctx
        self.force_foreground: bool = bool(force_foreground)
        self._pressed: set[str] = set()
        self._opened: bool = False
        self._closed: bool = False
        self._switched_to_foreground: bool = False
        # 异步点按队列：实时对局中方向键按住 50ms 若同步 sleep 会阻塞取帧循环，改由后台线程顺序发送。
        # 0.3.21 H31：改为优先级队列（priority 0 = 逃生/急用，紧邻同优先级保持 FIFO），
        # 紧急横移不再排在旧挖掘 combo 后面。
        self._tap_queue: queue.PriorityQueue[tuple[int, int, Any]] = queue.PriorityQueue()
        self._tap_seq = itertools.count()
        self._tap_thread: threading.Thread | None = None
        self._tap_stop: threading.Event = threading.Event()

    # ------------------------------------------------------------ 生命周期
    def open(self) -> None:
        """进入实时游玩前调用：按需切换到前台键盘模式。"""
        if self._opened:
            return
        self._opened = True
        self._closed = False
        self._tap_stop.clear()
        ctrl = self.ctx.controller
        if getattr(ctrl, 'background_mode', False):
            if self.force_foreground:
                try:
                    ctrl.enable_foreground_mode()
                    self._switched_to_foreground = True
                    log.info('电玩店街机大师：检测到后台模式，已临时切换到前台键盘模式用于实时操控')
                except Exception:
                    log.error('切换前台键盘模式失败，实时操控可能无效', exc_info=True)
            else:
                log.warning('电玩店街机大师：当前为主程序后台模式（虚拟手柄），实时小游戏需要前台键盘模式；'
                            '请开启 force_foreground_keyboard 配置或手动切换前台模式')

    def close(self) -> None:
        """退出时调用：释放全部按键并恢复原输入模式（可重复调用）。"""
        if self._closed:
            return
        self._closed = True
        self._tap_stop.set()
        try:
            self._tap_queue.put_nowait((0, next(self._tap_seq), None))
        except Exception:
            pass
        th = self._tap_thread
        if th is not None and th.is_alive():
            th.join(timeout=0.4)
        self._tap_thread = None
        try:
            self.release_all()
        except Exception:
            log.error('释放按键失败', exc_info=True)
        if self._switched_to_foreground:
            try:
                self.ctx.controller.enable_background_mode()
                log.info('电玩店街机大师：已恢复后台输入模式')
            except Exception:
                log.warning('恢复后台输入模式失败，可稍后手动切换', exc_info=True)
            self._switched_to_foreground = False

    # ------------------------------------------------------------ 按键操作
    def is_down(self, key: str) -> bool:
        return key in self._pressed

    def key_down(self, key: str | None) -> None:
        if not key or key in self._pressed:
            return
        try:
            self.ctx.controller.btn_press(key)
            self._pressed.add(key)
        except Exception:
            log.error('按下按键 %r 失败', key, exc_info=True)

    def key_up(self, key: str | None) -> None:
        if not key:
            return
        try:
            self.ctx.controller.btn_release(key)
        except Exception:
            log.error('松开按键 %r 失败', key, exc_info=True)
        self._pressed.discard(key)

    def tap(self, key: str | None, press_time: float = DEFAULT_TAP_PRESS_TIME) -> None:
        """点按一次：按住 ``press_time`` 秒再松开（默认 50ms，避免零间隔 tap 被游戏漏读）。"""
        if not key:
            return
        try:
            press_key_sustained(self.ctx.controller, key, press_time)
        except Exception:
            log.error('点按按键 %r 失败', key, exc_info=True)

    def _tap_worker(self) -> None:
        """后台顺序执行带按住时长的点按，避免 50ms sleep 拖慢实时循环。"""
        while not self._tap_stop.is_set():
            try:
                _priority, _seq, item = self._tap_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None or self._tap_stop.is_set():
                break
            # 0.3.11：组合键（先按住方向键，再在按住期间点按攻击键）——噬魂犬向下挖必须
            # Down+J 同时按住；旧 FIFO 顺序「Down 40ms 松开后再 J」会变成朝原面向横挖/空挥。
            if isinstance(item, tuple) and len(item) == 4 and item[0] == 'combo':
                _, hold_key, tap_key, press_time = item
                self._combo_blocking(str(hold_key), str(tap_key), float(press_time))
                continue
            key, press_time = item
            try:
                press_key_sustained(self.ctx.controller, key, press_time)
            except Exception:
                log.error('异步点按按键 %r 失败', key, exc_info=True)

    def _combo_blocking(self, hold_key: str, tap_key: str, press_time: float) -> None:
        ctrl = self.ctx.controller
        hold = max(0.03, float(press_time))
        held_ok = False
        try:
            ctrl.btn_press(hold_key)
            held_ok = True
            press_key_sustained(ctrl, tap_key, hold)
        except Exception:
            log.error('异步组合键 %r+%r 失败', hold_key, tap_key, exc_info=True)
        finally:
            if held_ok:
                try:
                    ctrl.btn_release(hold_key)
                except Exception:
                    log.error('松开组合键 %r 失败', hold_key, exc_info=True)

    def tap_combo_async(self, hold_key: str | None, tap_key: str | None,
                        press_time: float = 0.06, priority: int = 1) -> None:
        """异步组合键：后台线程先按住 hold_key，再按住并点按 tap_key，最后松开 hold_key。"""
        if not hold_key or not tap_key or self._closed:
            return
        self._tap_queue.put((int(priority), next(self._tap_seq), ('combo', hold_key, tap_key, float(press_time))))
        self._ensure_tap_worker()

    def _ensure_tap_worker(self) -> None:
        th = self._tap_thread
        if th is None or not th.is_alive():
            self._tap_stop.clear()
            th = threading.Thread(target=self._tap_worker, name='arcade-ace-tap', daemon=True)
            self._tap_thread = th
            th.start()

    def tap_async(self, key: str | None, press_time: float = DEFAULT_TAP_PRESS_TIME,
                  priority: int = 1) -> None:
        """异步点按：立即返回，由后台线程按 FIFO 顺序按住 press_time 后松开（用于高频转向）。

        priority=0 用于噬魂犬紧急逃生横移，优先于普通挖掘/点按发送。
        """
        if not key or self._closed:
            return
        self._tap_queue.put((int(priority), next(self._tap_seq), (key, float(press_time))))
        self._ensure_tap_worker()

    def hold_keys(self, keys: Iterable[str]) -> None:
        """只按住给定集合中的键，其余已按下的键全部松开（用于八向移动）。"""
        target = {k for k in keys if k}
        for k in list(self._pressed):
            if k not in target:
                self.key_up(k)
        for k in target:
            if k not in self._pressed:
                self.key_down(k)

    def release_all(self) -> None:
        """松开所有由本驱动按下的键。"""
        for k in list(self._pressed):
            try:
                self.ctx.controller.btn_release(k)
            except Exception:
                log.error('松开按键 %r 失败', k, exc_info=True)
            self._pressed.discard(k)
        # 再让主程序按键控制器重置一次，兜底清理异常路径残留
        try:
            btn = getattr(self.ctx.controller, 'btn_controller', None)
            if btn is not None:
                btn.reset()
        except Exception:
            pass