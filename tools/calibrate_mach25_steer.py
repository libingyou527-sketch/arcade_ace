# -*- coding: utf-8 -*-
"""25 马赫换道「按住时长」人工标定脚本（0.3.9 M10，只测数据，不改任何阈值）。

定位：**手动标定专用、非运行依赖** —— 插件运行时（`arcade_ace/`）不 import 本脚本，打包/上机运行不需要它；
保留在仓库仅供人工复标 `MACH25_STEER_HOLD_S` / `MACH25_STEER_HOLD_MAX_S`（`--mode inject/probe/manual` 诊断同理）。

用途
----
真机现象：25 马赫小车移动必须**长按** a/d，单点几乎不动；0.3.8 的 `tap_dir` 单点导致换道空操作。
本脚本由**人工**在赛道上跑若干次「按住 N 毫秒 → 松手 → 等 0.8s → 读车锚 car_x」，
量出每一档按住时长实际把车横向推了多少条车道（Δ车道），用来回填
`palette.MACH25_STEER_HOLD_S`（M10 已按 2026-12-21 标定回填 0.20s；**本脚本不会自动改任何文件**）。

口径（与 0.3.9 M7 一致）
------------------------
- 只读 `raw.car_x`（车尾蓝焰质心，归一化 x），`vision.analyze(rgb)` **不传 lane**（不依赖 self._lane）；
- 锚点 `anchor_ok=False`（fallback / 紫屏 / 跳变待确认）的那一帧数据作废；起始/结束采样里出现即本次作废重测；
- 计时用 `time.monotonic()` 包住 `key_down → 保持 → key_up`；
- 松手后等 `--settle`（默认 0.8s）再读结束 car_x（取 3 帧中位数，要求 3 帧都 anchor_ok 且抖动 ≤0.01）；
- Δ车道 = `(结束 car_x − 起始 car_x) / lane_pitch(MACH25_CAR_ROW_Y)`，`lane_pitch(y)=K·(y−Y_H)` 来自 palette；
- 判定：|Δ| < 0.5 → 未换道；0.5 ≤ |Δ| < 1.5 → 换 1 条；|Δ| ≥ 1.5 → 连换 2 条（或更多）。

运行（仓库根目录下，任意一个装了 numpy+cv2 的 Python 3.11+ 都行）
------------------------------------------------------------------
    python tools\\calibrate_mach25_steer.py

**不需要启动 ZZZ-OD 界面、不需要开插件、也不需要 ZZZ-OD 自己的 Python**
（本机 ZZZ-OD 是 `OneDragon-RuntimeLauncher.exe` 打包版，`.venv` 是空的、里面没有 python.exe）。
脚本有两种输入后端，自动选择：
  - `zzz_od` 后端：环境里能 `import zzz_od` 时走 `ZContext().init().controller`（截图/发键/切前台）；
  - **独立后端（默认，推荐）**：只用 ctypes（user32：EnumWindows 找绝区零窗口 + SetForegroundWindow 切前台 +
    keybd_event 发 a/d 按下/松开）+ PIL.ImageGrab 截屏；只需要一个带 numpy + cv2 + Pillow 的 Python。
    本机可用 doubao 自带运行时：
    `& "C:\\Users\\lby16\\AppData\\Local\\Doubao\\User Data\\sandbox_runtime\\bases\\443d029cf52a32ab98529bf54f395ce1\\python\\python.exe" tools\\calibrate_mach25_steer.py`
只要**绝区零已打开（建议无边框窗口/窗口化；独占全屏下 GDI 截图可能是黑屏）、人已在 25 马赫比赛直道**即可；
不要和 ZZZ-OD 的自动任务同时跑（会抢键盘）。脚本每次发键前都会把游戏窗口切到前台（在终端按回车后前台是终端，
不切会打空），所以**回车之后不要再去点终端窗口**。
**权限**：绝区零是管理员进程（High 完整性），普通权限的终端发键会被 Windows UIPI 拦截（SendInput 返回成功但游戏收不到）。
脚本默认在非管理员时自动弹 UAC 重开自己（新开「管理员: cmd」窗口跑同一条命令）；`--no-elevate` 可关闭。

可选参数：`--hold-ms 300,600,1000,1500,2000 --trials 3 --settle 0.8 --left-key a --right-key d`。
跑完把打印出来的表格整段贴回给助手，由助手定最终 `MACH25_STEER_HOLD_S` 并写进 docs/校准指南.md。

0.3.9 第二轮（第一轮 50–300ms 全部「未换道」，见 docs/校准指南.md §10.3）追加三种诊断模式：
  - `--mode steer`（默认）：按住时长扫描（默认档位 300,600,1000,1500,2000ms），并在松手后 0.8s 内连续采样车锚轨迹；
  - `--mode probe`：按住 `--probe-ms`（默认 2000）一个方向，**按住期间**每 ~0.1s 打印一行 car_x（看车到底动不动、动多快）；
  - `--mode manual`：脚本**不发任何键**，只采样 `--manual-s`（默认 12）秒；由人切回游戏手动「按住 d 约 2s → 按住 a 约 2s」，
    用来区分「车锚测量看不到换道」还是「脚本发键没被游戏接收」。
  - `--mode inject`：诊断第二轮实测「manual 有响应、脚本发键无效」→ 独立后端依次用 4 种 ctypes 注入方式
    （sendinput_scan → sendinput_vk → keybd_event → postmessage）各按住 `--inject-ms`（默认 1200）并逐帧采样 car_x，
    看哪种方式能让车动；`--inject <方式>` 可指定 steer/probe 用哪种方式发键（默认 auto=sendinput_scan）。
"""

from __future__ import annotations

import argparse
import ctypes
import os
import statistics
import sys
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

DEFAULT_ZZZ_SRC = r'D:\tools\ZZZ-OD\src'


def _ensure_zzz_src(zzz_src: str) -> None:
    """把 ZZZ-OD 的 src 目录加入 sys.path（可用环境变量 ZZZ_OD_SRC 覆盖）。"""
    src = os.environ.get('ZZZ_OD_SRC') or zzz_src or DEFAULT_ZZZ_SRC
    if src and src not in sys.path:
        sys.path.insert(0, src)


# ============================================================ 独立后端（ctypes + PIL，不依赖 zzz_od）
_GAME_TITLE_HINTS = ('绝区零', 'Zenless')
_GAME_PROC_HINT = 'zenlesszonezero'

# ---- SendInput 结构（x64 下 INPUT=40 字节；KEYBDINPUT 的 dwExtraInfo 必须用指针宽度）
from ctypes import wintypes  # noqa: E402


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('mouseData', wintypes.DWORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_void_p)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD), ('dwFlags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_void_p)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [('mi', _MOUSEINPUT), ('ki', _KEYBDINPUT), ('hi', _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('u', _INPUTUNION)]


_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008
_INPUT_KEYBOARD = 1
# 注入方式（inject-test 按此顺序逐个试）：
#   sendinput_scan = SendInput 只发扫描码（KEYEVENTF_SCANCODE，DirectInput/游戏常用）
#   sendinput_vk   = SendInput 同时发 VK+扫描码
#   keybd_event    = 旧 API（第一轮用的就是这个，实测未被游戏接收）
#   postmessage    = PostMessage WM_KEYDOWN/WM_KEYUP 到游戏窗口（不依赖系统键态，最后兜底）
_INJECT_METHODS = ('sendinput_scan', 'sendinput_vk', 'keybd_event', 'postmessage')


# ============================================================ 权限（UIPI）：游戏是管理员进程 → 脚本也必须提权
def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _win_quote(s: str) -> str:
    if not s or any(ch in s for ch in ' \t"'):
        return '"' + s.replace('"', '\\"') + '"'
    return s


def _relaunch_elevated() -> bool:
    """用 UAC 提权重开自己（新窗口 cmd /k 保持不关，便于复制输出）。返回是否成功发起。"""
    try:
        exe = os.path.abspath(sys.executable)
        script = os.path.abspath(__file__)
        cmd = f'"{exe}" "{script}"'
        for a in sys.argv[1:]:
            cmd += ' ' + _win_quote(a)
        params = f'/k ""{cmd}""'
        rc = ctypes.windll.shell32.ShellExecuteW(None, 'runas', 'cmd.exe', params, None, 1)
        return int(rc) > 32
    except Exception:  # noqa: BLE001
        return False


def _find_game_hwnd() -> int | None:
    """EnumWindows 找绝区零窗口：先按标题，再按进程映像名（ZenlessZoneZero*.exe）。"""
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    title_hits: list[int] = []
    proc_hits: list[int] = []

    def _proc_name(hwnd: int) -> str:
        try:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return ''
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            ok = kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(size))
            kernel32.CloseHandle(wintypes.HANDLE(h))
            return buf.value if ok else ''
        except Exception:  # noqa: BLE001
            return ''

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if any(h in buf.value for h in _GAME_TITLE_HINTS):
                    title_hits.append(int(hwnd))
                    return False
            path = _proc_name(hwnd)
            if path and _GAME_PROC_HINT in os.path.basename(path).lower():
                proc_hits.append(int(hwnd))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if title_hits:
        return title_hits[0]
    if proc_hits:
        return proc_hits[0]
    return None


def _activate_hwnd(hwnd: int) -> bool:
    """把窗口切到前台（SetForegroundWindow 常被系统拒绝 → AttachThreadInput 兜底）。"""
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        user32.ShowWindow(wintypes.HWND(hwnd), 9)   # SW_RESTORE
    except Exception:  # noqa: BLE001
        pass
    if int(user32.GetForegroundWindow() or 0) == int(hwnd):
        return True
    user32.SetForegroundWindow(wintypes.HWND(hwnd))
    time.sleep(0.05)
    if int(user32.GetForegroundWindow() or 0) == int(hwnd):
        return True
    try:
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        if fg_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, True)
        user32.BringWindowToTop(wintypes.HWND(hwnd))
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        user32.SetFocus(wintypes.HWND(hwnd))
        if fg_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.08)
    return int(user32.GetForegroundWindow() or 0) == int(hwnd)


class StandaloneBackend:
    """独立后端：PIL.ImageGrab 截全屏（主屏） + ctypes 发键（默认 SendInput 扫描码；--inject 可换）。"""

    name = '独立后端(ctypes+PIL.ImageGrab)'

    def __init__(self) -> None:
        import numpy as np
        from PIL import ImageGrab
        self._np = np
        self._grab = ImageGrab.grab
        self.user32 = ctypes.windll.user32
        self._hwnd: int | None = None
        self.inject: str = 'sendinput_scan'     # 默认：扫描码 SendInput（第一轮 keybd_event 实测无效）
        self._send_input = self.user32.SendInput
        self._send_input.argtypes = (wintypes.UINT, ctypes.c_void_p, ctypes.c_int)
        self._send_input.restype = wintypes.UINT

    def set_inject(self, method: str) -> None:
        if method not in _INJECT_METHODS:
            raise ValueError(f'未知注入方式: {method!r}')
        self.inject = method

    def foreground_matches(self) -> bool | None:
        """当前前台窗口是否就是游戏窗口（找不到窗口时返回 None）。"""
        if self._hwnd is None:
            return None
        return int(self.user32.GetForegroundWindow() or 0) == int(self._hwnd)

    # -- 窗口
    def find_window(self) -> bool:
        self._hwnd = _find_game_hwnd()
        return self._hwnd is not None

    def active_window(self) -> bool:
        if self._hwnd is None:
            self.find_window()
        if self._hwnd is None:
            return False
        ok = _activate_hwnd(self._hwnd)
        time.sleep(0.12)
        return ok

    # -- 截图
    def grab_rgb(self):
        img = self._grab().convert('RGB')
        return self._np.ascontiguousarray(self._np.asarray(img))

    # -- 键盘
    @staticmethod
    def _vk(key: str) -> int:
        k = str(key or '').strip().lower()
        table = {'space': 0x20, 'enter': 0x0D, 'esc': 0x1B, 'j': 0x4A}
        if k in table:
            return table[k]
        if len(k) == 1:
            return ord(k.upper())
        return 0

    def _send(self, key: str, down: bool) -> None:
        vk = self._vk(key)
        if vk <= 0:
            if down:
                raise ValueError(f'不支持的键名: {key!r}')
            return
        scan = int(self.user32.MapVirtualKeyW(vk, 0))
        if self.inject == 'postmessage':
            if self._hwnd is None:
                self.find_window()
            lparam = 1 | (scan << 16)
            if not down:
                lparam |= (1 << 30) | (1 << 31)
            self.user32.PostMessageW(wintypes.HWND(int(self._hwnd or 0)), 0x0100 if down else 0x0101,
                                     wintypes.WPARAM(vk), wintypes.LPARAM(lparam))
            return
        if self.inject == 'keybd_event':
            self.user32.keybd_event(vk, scan, 0 if down else _KEYEVENTF_KEYUP, 0)
            return
        flags = 0 if down else _KEYEVENTF_KEYUP
        if self.inject == 'sendinput_scan':
            ki = _KEYBDINPUT(0, scan, flags | _KEYEVENTF_SCANCODE, 0, None)
        else:  # sendinput_vk
            ki = _KEYBDINPUT(vk, scan, flags, 0, None)
        inp = _INPUT(type=_INPUT_KEYBOARD, u=_INPUTUNION(ki=ki))
        self._send_input(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def press(self, key: str) -> None:
        self._send(key, True)

    def release(self, key: str) -> None:
        self._send(key, False)

    # 生命周期（与 zzz_od 后端对齐；独立后端无模式切换）
    def enable_foreground(self) -> bool:
        return False

    def restore_mode(self, switched: bool) -> None:
        return None


class ZzzOdBackend:
    """zzz_od 后端：能 import zzz_od 时走主程序控制器（与插件实际发键路径完全一致）。"""

    name = 'zzz_od 后端(ZContext.controller)'

    def __init__(self) -> None:
        from zzz_od.context.zzz_context import ZContext
        self.ctx = ZContext()
        self.ctx.init()
        self.ctrl = self.ctx.controller
        if self.ctrl is None:
            raise RuntimeError('ZContext.init() 没拿到 controller')
        if not getattr(self.ctrl, 'is_game_window_ready', False):
            raise RuntimeError('游戏窗口未就绪（请先打开绝区零）')

    def find_window(self) -> bool:
        return bool(getattr(self.ctrl, 'is_game_window_ready', False))

    def active_window(self) -> bool:
        self.ctrl.active_window()
        time.sleep(0.15)
        return True

    def grab_rgb(self):
        return self.ctrl.get_screenshot()

    def press(self, key: str) -> None:
        self.ctrl.btn_press(key)

    def release(self, key: str) -> None:
        self.ctrl.btn_release(key)

    def enable_foreground(self) -> bool:
        if getattr(self.ctrl, 'background_mode', False):
            self.ctrl.enable_foreground_mode()
            return True
        return False

    def restore_mode(self, switched: bool) -> None:
        if switched:
            try:
                self.ctrl.enable_background_mode()
            except Exception:  # noqa: BLE001
                pass


def _make_backend(zzz_src: str, prefer: str) -> object:
    """选后端：默认先试 zzz_od（若 import 不了 → 独立后端）；`--backend standalone` 可强制独立。"""
    if prefer != 'standalone':
        try:
            return ZzzOdBackend()
        except Exception as exc:  # noqa: BLE001
            print(f'[标定] zzz_od 后端不可用（{type(exc).__name__}: {exc}）→ 改用独立后端')
    return StandaloneBackend()


def _median_car_x(vision, grab, tries: int = 8, spread_max: float = 0.01):
    """连取 3 帧车锚：全部 anchor_ok、非紫屏、抖动 ≤ spread_max → 返回 (中位 car_x, 原值列表)；否则 None。"""
    for _ in range(tries):
        vals: list[float] = []
        ok = True
        for _ in range(3):
            screen = grab()
            if screen is None:
                ok = False
                break
            raw = vision.analyze(screen)          # ← 不传 lane：只读 raw.car_x
            if raw.purple_screen or not bool(getattr(raw, 'anchor_ok', False)):
                ok = False
                break
            vals.append(float(raw.car_x))
            time.sleep(0.03)
        if ok and vals and (max(vals) - min(vals)) <= spread_max:
            return statistics.median(vals), vals
        time.sleep(0.08)
    return None


def _classify(delta: float) -> str:
    a = abs(delta)
    if a < 0.5:
        return '未换道'
    if a < 1.5:
        return '换1条'
    return '连换2条+'


def _read_car_x(vision, grab):
    """读一帧：返回 (car_x, anchor_ok, purple_screen) 或 None（截图失败）。不传 lane。"""
    screen = grab()
    if screen is None:
        return None
    raw = vision.analyze(screen)
    return float(raw.car_x), bool(getattr(raw, 'anchor_ok', False)), bool(getattr(raw, 'purple_screen', False))


def _sample_after(vision, grab, duration_s: float) -> list[tuple[float, float, bool]]:
    """连采 duration_s 秒（每帧约 0.08–0.1s）：返回 [(相对秒, car_x, anchor_ok)]。"""
    out: list[tuple[float, float, bool]] = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < duration_s:
        r = _read_car_x(vision, grab)
        if r is None:
            break
        out.append((time.monotonic() - t0, r[0], r[1]))
    return out


def _tail_median(trace, n: int = 3, spread_max: float = 0.01):
    """轨迹最后 n 帧都 anchor_ok 且抖动 ≤ spread_max → 中位 car_x；否则 None。"""
    if len(trace) < n:
        return None
    tail = trace[-n:]
    if not all(bool(ok) for _, _, ok in tail):
        return None
    vals = [float(x) for _, x, _ in tail]
    if max(vals) - min(vals) > spread_max:
        return None
    return statistics.median(vals)


def _run_probe(args, backend, vision, grab, activate_game, pitch: float) -> int:
    """诊断：长按 `--probe-ms` 一个方向，按住期间每 ~0.1s 采一行 car_x 看车到底动没动。"""
    key = str(args.probe_key).strip().lower() or 'd'
    hold_s = float(args.probe_ms) / 1000.0
    input(f'[诊断] 请人工进入 25 马赫比赛、跑到一段直道，然后按回车：脚本将按住「{key}」{args.probe_ms}ms，'
          f'并按住期间每 ~0.1s 采样 car_x…')
    activate_game()
    base = _median_car_x(vision, grab)
    if base is None:
        print('[诊断] 起始车锚无效（fallback/抖动）→ 请换一段直道重跑', flush=True)
        return 2
    start_x = base[0]
    print(f'[诊断] 起始 car_x={start_x:.3f}；按住 {key} {args.probe_ms}ms（按住期间逐帧采样）…', flush=True)
    trace: list[tuple[float, float, bool, bool]] = []
    t0 = time.monotonic()
    backend.press(key)
    actual_ms = 0
    try:
        while time.monotonic() - t0 < hold_s:
            r = _read_car_x(vision, grab)
            if r is not None:
                trace.append((time.monotonic() - t0, r[0], r[1], r[2]))
    finally:
        t1 = time.monotonic()
        actual_ms = round((t1 - t0) * 1000.0)
        backend.release(key)
    post = _sample_after(vision, grab, float(args.settle))
    print(f'[诊断] 实际按住 {actual_ms}ms（按住期间采到 {len(trace)} 帧，松手后采到 {len(post)} 帧）', flush=True)
    for t, x, ok, purple in trace:
        print(f'[诊断-按住] t={t:5.2f}s car_x={x:.3f} anchor_ok={ok}' + (' 紫屏' if purple else ''), flush=True)
    for t, x, ok in post:
        print(f'[诊断-松手] t=+{t:4.2f}s car_x={x:.3f} anchor_ok={ok}', flush=True)
    ok_hold = [x for _, x, ok, _ in trace if ok]
    ok_post = [x for _, x, ok in post if ok]
    print('=== 诊断汇总（长按轨迹） ===')
    print(f'按住键={key} 请求={args.probe_ms}ms 实际={actual_ms}ms 起始car_x={start_x:.3f}')
    if ok_hold:
        span = (max(ok_hold) - min(ok_hold)) / pitch
        print(f'按住期间 anchor_ok 样本 n={len(ok_hold)}/{len(trace)} min={min(ok_hold):.3f} max={max(ok_hold):.3f} '
              f'峰峰={span:+.2f}道')
    else:
        print(f'按住期间没有 anchor_ok 样本（n=0/{len(trace)}）')
    end_x = _tail_median(post)
    if end_x is not None:
        print(f'松手后尾值 car_x={end_x:.3f} Δ={(end_x - start_x) / pitch:+.2f}道 → {_classify((end_x - start_x) / pitch)}')
    elif ok_post:
        print(f'松手后 car_x 区间 {min(ok_post):.3f}~{max(ok_post):.3f}')
    print('判读：按住期间 car_x 明显偏移（峰峰 ≥0.5 道）→ 发键有效，看偏移随时间怎么长；'
          '一直 ≈0 → 发键没被游戏接收 或 车锚看不到横向位移')
    return 0


def _run_inject_test(args, backend, vision, grab, activate_game, pitch: float) -> int:
    """诊断：4 种发键方式各按住一次 `--inject-ms`，看哪种能让车动（按住期间逐帧采样 car_x）。"""
    if not hasattr(backend, 'set_inject'):
        print('[注入测试] 当前后端不是独立后端，不支持切换注入方式（请用 --backend standalone）', flush=True)
        return 2
    hold_s = float(args.inject_ms) / 1000.0
    total_s = len(_INJECT_METHODS) * (hold_s + 2.0)
    input(f'[注入测试] 请人工进入 25 马赫比赛、跑到一段直道，然后按回车：脚本会用 {len(_INJECT_METHODS)} 种发键方式'
          f'各按住 {args.inject_ms}ms（共约 {total_s:.0f}s）…')
    results: list[tuple[str, bool | None]] = []
    for method in _INJECT_METHODS:
        activate_game()
        backend.set_inject(method)
        fg_ok = backend.foreground_matches() if hasattr(backend, 'foreground_matches') else None
        base = _median_car_x(vision, grab)
        if base is None:
            print(f'[注入测试] {method}: 起始车锚无效（fallback/抖动/紫屏）→ 跳过', flush=True)
            results.append((method, None))
            continue
        start_x = base[0]
        lane_est = (start_x - 0.5) / pitch          # 0.5 = palette.MACH25_LANE_CENTER_X
        if lane_est > 0.35:
            direction, key = 'left', args.left_key      # 偏右 → 往左回正
        else:
            direction, key = 'right', args.right_key
        trace: list[tuple[float, float, bool]] = []
        t0 = time.monotonic()
        backend.press(key)
        try:
            while time.monotonic() - t0 < hold_s:
                r = _read_car_x(vision, grab)
                if r is not None:
                    trace.append((time.monotonic() - t0, r[0], r[1]))
        finally:
            t1 = time.monotonic()
            backend.release(key)
        post = _sample_after(vision, grab, max(float(args.settle), 0.8))
        ok_hold = [x for _, x, ok in trace if ok]
        ok_post = [x for _, x, ok in post if ok]
        span = (max(ok_hold) - min(ok_hold)) / pitch if ok_hold else 0.0
        end_x = _tail_median(post)
        if end_x is None and ok_post:
            end_x = ok_post[-1]
        delta = ((end_x if end_x is not None else start_x) - start_x) / pitch
        moved = (span >= 0.5) or (abs(delta) >= 0.5)
        tr_s = ','.join(f'{x:.3f}' for x in ok_hold)
        print(f'[注入测试] {method}: 前台=游戏?{fg_ok} 键={key}({direction}) 实际按住={round((t1 - t0) * 1000)}ms '
              f'起始={start_x:.3f} 按住期间峰峰={span:.2f}道 松手后Δ={delta:+.2f}道 → '
              f'{"有效(车动了)" if moved else "无响应"}', flush=True)
        print(f'[注入测试-轨迹] {method}: 按住期间 car_x: {tr_s}', flush=True)
        results.append((method, moved))
    print('=== 注入测试汇总（哪种发键方式能让车动） ===')
    for method, moved in results:
        print(f'{method}: ' + ('有响应' if moved else ('无响应' if moved is not None else '跳过(车锚无效)')))
    good = [m for m, mv in results if mv]
    if good:
        print('有效方式: ' + ', '.join(good) + f' → 之后跑 steer/probe 时加 --inject {good[0]}')
    else:
        print('无 → 4 种 ctypes 注入都未被游戏接收：下一步改用管理员权限跑 / 或走 ZZZ-OD 插件自己的发键路径')
    return 0


def _run_manual(args, vision, grab, activate_game, pitch: float) -> int:
    """诊断：脚本不发任何键，只采样；由人手动按住 d/a，验证「车锚能不能看到换道」。"""
    dur = float(args.manual_s)
    input(f'[人工] 接下来 {dur:.0f}s 只采样、不发任何按键。按回车后：立刻用鼠标点一下游戏窗口 → '
          f'在采样窗口内【按住 d 约 2s 松开，再按住 a 约 2s 松开】…')
    t0 = time.monotonic()
    trace: list[tuple[float, float, bool]] = []
    while time.monotonic() - t0 < dur:
        r = _read_car_x(vision, grab)
        t = time.monotonic() - t0
        if r is None:
            continue
        trace.append((t, r[0], r[1]))
        print(f'[人工] t={t:5.2f}s car_x={r[0]:.3f} anchor_ok={r[1]}' + (' 紫屏' if r[2] else ''), flush=True)
    valid = [x for _, x, ok in trace if ok]
    print('=== 诊断汇总（人工按键，只采样） ===')
    if not valid:
        print(f'全程没有 anchor_ok 样本（0/{len(trace)}）→ 车锚测不到：确认在比赛中、不是紫屏/结算画面')
        return 0
    span = (max(valid) - min(valid)) / pitch
    print(f'有效样本 {len(valid)}/{len(trace)}；car_x min={min(valid):.3f} max={max(valid):.3f} 峰峰={span:.2f}道')
    if span >= 0.5:
        print('结论：人工按住 a/d 时车锚明显变化（≥0.5 道）→ car_x 测量有效；问题在「脚本发键未生效」或「按住时长不够」')
    elif span >= 0.15:
        print('结论：人工按住 a/d 时车锚只有轻微变化（<0.5 道）→ 可能按得不够久，或车锚有噪声')
    else:
        print('结论：人工按住 a/d 时车锚几乎不动 → car_x 不能反映换道（或人工按键也没被游戏识别）')
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description='25马赫换道按住时长标定（只读 car_x，不改任何阈值）')
    ap.add_argument('--mode', choices=('steer', 'probe', 'manual', 'inject'), default='steer',
                    help='steer=按住时长扫描（默认）；probe=长按一个方向并逐帧采样；manual=不发键、只采样（人工按）；'
                         'inject=4 种发键方式各试一次（找哪种能让车动）')
    ap.add_argument('--inject', choices=('auto',) + _INJECT_METHODS, default='auto',
                    help='独立后端的发键方式（默认 auto=sendinput_scan）；inject 模式会忽略此项、逐个试')
    ap.add_argument('--inject-ms', type=int, default=1200, help='inject 模式每种方式按住时长（毫秒，默认 1200）')
    ap.add_argument('--hold-ms', default='50,100,150,200,300',
                    help='steer 模式要测的按住时长（毫秒，逗号分隔；注入修通后回到 M10 原口径 50–300）')
    ap.add_argument('--trials', type=int, default=3, help='每档重复次数（默认 3）')
    ap.add_argument('--settle', type=float, default=0.8, help='松手后采样/等待秒数（默认 0.8）')
    ap.add_argument('--probe-ms', type=int, default=2000, help='probe 模式按住时长（毫秒，默认 2000）')
    ap.add_argument('--probe-key', default='d', help='probe 模式按住的键（默认 d）')
    ap.add_argument('--manual-s', type=float, default=12.0, help='manual 模式采样秒数（默认 12）')
    ap.add_argument('--left-key', default='a')
    ap.add_argument('--right-key', default='d')
    ap.add_argument('--zzz-src', default=DEFAULT_ZZZ_SRC)
    ap.add_argument('--max-retry', type=int, default=3, help='单次采样作废后的最大重测次数')
    ap.add_argument('--backend', choices=('auto', 'standalone', 'zzz_od'), default='auto',
                    help='auto=能 import zzz_od 就用它，否则独立后端（默认）')
    ap.add_argument('--no-elevate', action='store_true',
                    help='不自动请求管理员权限（默认：非管理员时弹 UAC 以管理员重开，否则对管理员权限的游戏发键会被 UIPI 拦截）')
    args = ap.parse_args()

    if os.name == 'nt' and not args.no_elevate:
        if _is_admin():
            print('[标定] 当前权限：管理员 ✓', flush=True)
        else:
            print('[标定] 当前终端不是管理员权限；绝区零以管理员身份运行，普通权限进程往它注入按键会被 '
                  'Windows(UIPI) 拦截（SendInput/keybd_event 返回成功但游戏收不到）→ 正在请求以管理员身份重开…',
                  flush=True)
            if _relaunch_elevated():
                print('[标定] 已弹出 UAC 提权窗口：请点“是”，在新开的「管理员: cmd」窗口里继续（它会自动跑同一条命令）；'
                      '本窗口可关闭。', flush=True)
                return 0
            print('[标定] 提权失败/被拒绝 → 继续用当前权限跑（发键可能仍无效）。'
                  '也可手动：开始菜单搜 cmd → 右键「以管理员身份运行」→ 再跑同一条命令', flush=True)

    _ensure_zzz_src(args.zzz_src)
    try:
        from arcade_ace.data import palette
        from arcade_ace.vision.mach25_vision import Mach25Vision, lane_pitch
    except Exception as exc:  # noqa: BLE001
        print(f'[标定] 当前 Python 缺依赖：{type(exc).__name__}: {exc}', flush=True)
        print('[标定] 需要装有 numpy + opencv(cv2) + Pillow 的 Python 3.11+；'
              '本机可用：& "C:\\Users\\lby16\\AppData\\Local\\Doubao\\User Data\\sandbox_runtime\\bases\\'
              '443d029cf52a32ab98529bf54f395ce1\\python\\python.exe" tools\\calibrate_mach25_steer.py', flush=True)
        return 2

    hold_list = [int(x) for x in str(args.hold_ms).split(',') if x.strip()]
    pitch = lane_pitch(float(palette.MACH25_CAR_ROW_Y))
    if args.mode == 'steer':
        print(f'[标定] 车道宽 pitch(y={palette.MACH25_CAR_ROW_Y}) = {pitch:.4f}（画面宽比例）; '
              f'档位={hold_list}ms × {args.trials} 次; 松手等待 {args.settle}s', flush=True)
    else:
        print(f'[标定] 车道宽 pitch(y={palette.MACH25_CAR_ROW_Y}) = {pitch:.4f}（画面宽比例）; '
              f'模式={args.mode}（诊断；不覆盖阈值）', flush=True)

    backend = _make_backend(args.zzz_src, args.backend)
    print(f'[标定] 输入/截图后端 = {backend.name}', flush=True)
    if args.inject != 'auto' and hasattr(backend, 'set_inject'):
        backend.set_inject(args.inject)
        print(f'[标定] 发键方式 = {args.inject}', flush=True)
    if not backend.find_window():
        print('[标定] 没找到绝区零窗口：请先打开游戏（窗口化/无边框，别最小化）再重跑', flush=True)
        return 2

    switched_fg = bool(backend.enable_foreground())
    if switched_fg:
        print('[标定] 已临时切到前台键盘模式（结束后会恢复）', flush=True)

    def grab():
        try:
            return backend.grab_rgb()
        except Exception as exc:  # noqa: BLE001
            print(f'[标定] 截图失败：{exc}', flush=True)
            return None

    def activate_game() -> None:
        """把游戏窗口切到前台：键盘事件只发给当前前台窗口（在终端按回车后前台是终端）。"""
        try:
            ok = backend.active_window()
            if not ok:
                print('[标定] 激活游戏窗口失败（请手动点一下游戏任务栏图标再继续）', flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f'[标定] 激活游戏窗口失败（请手动点一下游戏窗口再继续）：{exc}', flush=True)

    vision = Mach25Vision(5)
    if args.mode in ('manual', 'probe', 'inject'):
        try:
            if args.mode == 'manual':
                return _run_manual(args, vision, grab, activate_game, pitch)
            if args.mode == 'inject':
                return _run_inject_test(args, backend, vision, grab, activate_game, pitch)
            return _run_probe(args, backend, vision, grab, activate_game, pitch)
        finally:
            try:
                backend.restore_mode(switched_fg)
            except Exception:  # noqa: BLE001
                pass
    rows: list[dict] = []
    held_key: str | None = None
    last_dir = 'right'
    try:
        input('[标定] 请人工进入 25 马赫比赛、跑到一段直道（尽量没锥），然后按回车开始…')
        activate_game()
        probe = grab()
        if probe is not None:
            try:
                import numpy as _np
                mean_v = float(_np.asarray(probe).mean())
                print(f'[标定] 首帧 {probe.shape[1]}x{probe.shape[0]} 平均亮度={mean_v:.1f}', flush=True)
                if mean_v < 1.5:
                    print('[标定] ⚠ 截图几乎全黑：游戏可能是「独占全屏」，GDI 截不到；'
                          '请改成无边框窗口/窗口化后重跑', flush=True)
            except Exception:  # noqa: BLE001
                pass
        for hold_ms in hold_list:
            for trial in range(1, args.trials + 1):
                result = None
                for attempt in range(1, args.max_retry + 1):
                    activate_game()   # 每次采样前都确保前台是游戏窗口（期间你 Alt-Tab 过也不会打空）
                    base = _median_car_x(vision, grab)
                    if base is None:
                        print(f'[标定] {hold_ms}ms #{trial} 起始车锚无效（fallback/抖动）→ 作废重测 {attempt}/{args.max_retry}', flush=True)
                        continue
                    start_x = base[0]
                    lane_est = (start_x - float(palette.MACH25_LANE_CENTER_X)) / pitch
                    # 选方向：偏右就往左回正、偏左就往右回正（尽量别把车推出边界）；在中央附近则左右交替
                    if lane_est > 0.35:
                        direction = 'left'
                    elif lane_est < -0.35:
                        direction = 'right'
                    else:
                        direction = 'left' if last_dir == 'right' else 'right'
                    key = args.left_key if direction == 'left' else args.right_key
                    hold_s = hold_ms / 1000.0
                    held_key = key
                    t0 = time.monotonic()
                    backend.press(key)
                    while time.monotonic() - t0 < hold_s:
                        time.sleep(0.002)
                    t1 = time.monotonic()
                    backend.release(key)
                    held_key = None
                    # 0.3.9 第二轮：松手后 settle 秒内连续采样（不仅是等 0.8s 再取 3 帧），记录松手后轨迹
                    post = _sample_after(vision, grab, max(0.0, float(args.settle)))
                    end_x = _tail_median(post)
                    if end_x is None:
                        print(f'[标定] {hold_ms}ms #{trial} 结束车锚无效（fallback/抖动）→ 作废重测 {attempt}/{args.max_retry}',
                              flush=True)
                        continue
                    delta = (end_x - start_x) / pitch
                    ok_post = [x for _, x, ok in post if ok]
                    max_dev = max((abs(x - start_x) for x in ok_post), default=0.0) / pitch
                    note = f'松手后max|Δ|={max_dev:.2f}道'
                    result = {
                        'hold_ms': hold_ms,
                        'actual_ms': round((t1 - t0) * 1000.0),
                        'dir': direction,
                        'start_x': start_x,
                        'end_x': end_x,
                        'delta': delta,
                        'verdict': _classify(delta),
                        'note': note,
                    }
                    tr_s = ','.join(f'{x:.3f}' for x in ok_post)
                    print(f'[轨迹] {hold_ms}ms #{trial} 松手后 {args.settle}s 内 car_x: {tr_s}', flush=True)
                    last_dir = direction
                    break
                if result is None:
                    result = {
                        'hold_ms': hold_ms, 'actual_ms': 0, 'dir': '-', 'start_x': 0.0, 'end_x': 0.0,
                        'delta': 0.0, 'verdict': '作废', 'note': '车锚一直无效（fallback/抖动）',
                    }
                rows.append(result)
                print(f"[标定] {hold_ms}ms #{trial} 方向={result['dir']} 实际按住={result['actual_ms']}ms "
                      f"car_x {result['start_x']:.3f}→{result['end_x']:.3f} Δ={result['delta']:+.2f}道 → {result['verdict']}", flush=True)
    except KeyboardInterrupt:
        print('\n[标定] 已手动中断（Ctrl+C），打印已测到的数据。', flush=True)
    finally:
        for k in (args.left_key, args.right_key):
            try:
                backend.release(k)
            except Exception:  # noqa: BLE001
                pass
        if held_key is not None:
            try:
                backend.release(held_key)
            except Exception:  # noqa: BLE001
                pass
        try:
            backend.restore_mode(switched_fg)
        except Exception:  # noqa: BLE001
            pass

    print()
    print('=== 25 马赫换道标定结果（请整段复制贴回给助手） ===')
    print('| 按住(ms) | 实际(ms) | 方向 | 起始car_x | 结束car_x | Δ车道 | 判定 | 备注 |')
    print('|---:|---:|:---:|---:|---:|---:|:---:|---|')
    for r in rows:
        print(f"| {r['hold_ms']} | {r['actual_ms']} | {r['dir']} | {r['start_x']:.3f} | {r['end_x']:.3f} | "
              f"{r['delta']:+.2f} | {r['verdict']} | {r['note']} |")
    print()
    print('=== 每档汇总（|Δ车道| 中位数 / 判定分布） ===')
    for hold_ms in hold_list:
        vals = [abs(r['delta']) for r in rows if r['hold_ms'] == hold_ms and r['verdict'] != '作废']
        verdicts = [r['verdict'] for r in rows if r['hold_ms'] == hold_ms]
        if vals:
            print(f'{hold_ms}ms: n={len(vals)} 中位|Δ|={statistics.median(vals):.2f}道 判定={verdicts}')
        else:
            print(f'{hold_ms}ms: 全部作废')
    print(f'pitch({palette.MACH25_CAR_ROW_Y})={pitch:.4f}；判定口径：|Δ|<0.5 未换道，0.5≤|Δ|<1.5 换1条，|Δ|≥1.5 连换2条+')
    print('（脚本结束，未修改任何文件。把上面两段贴回即可。）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())