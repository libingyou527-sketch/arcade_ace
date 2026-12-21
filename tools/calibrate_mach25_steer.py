# -*- coding: utf-8 -*-
"""25 马赫换道「按住时长」人工标定脚本（0.3.9 M10，只测数据，不改任何阈值）。

用途
----
真机现象：25 马赫小车移动必须**长按** a/d，单点几乎不动；0.3.8 的 `tap_dir` 单点导致换道空操作。
本脚本由**人工**在赛道上跑若干次「按住 N 毫秒 → 松手 → 等 0.8s → 读车锚 car_x」，
量出每一档按住时长实际把车横向推了多少条车道（Δ车道），用来回填
`palette.MACH25_STEER_HOLD_S`（当前 0.18 只是临时值，**本脚本不会自动改任何文件**）。

口径（与 0.3.9 M7 一致）
------------------------
- 只读 `raw.car_x`（车尾蓝焰质心，归一化 x），`vision.analyze(rgb)` **不传 lane**（不依赖 self._lane）；
- 锚点 `anchor_ok=False`（fallback / 紫屏 / 跳变待确认）的那一帧数据作废；起始/结束采样里出现即本次作废重测；
- 计时用 `time.monotonic()` 包住 `key_down → 保持 → key_up`；
- 松手后等 `--settle`（默认 0.8s）再读结束 car_x（取 3 帧中位数，要求 3 帧都 anchor_ok 且抖动 ≤0.01）；
- Δ车道 = `(结束 car_x − 起始 car_x) / lane_pitch(MACH25_CAR_ROW_Y)`，`lane_pitch(y)=K·(y−Y_H)` 来自 palette；
- 判定：|Δ| < 0.5 → 未换道；0.5 ≤ |Δ| < 1.5 → 换 1 条；|Δ| ≥ 1.5 → 连换 2 条（或更多）。

运行（在 ZZZ-OD 的虚拟环境里，仓库根目录下）
--------------------------------------------
    D:\\tools\\ZZZ-OD\\.venv\\Scripts\\python.exe tools\\calibrate_mach25_steer.py

**不需要先启动 ZZZ-OD 界面、也不需要开插件**（脚本自己 `ZContext().init()` 取控制器；但 ZZZ-OD 配置需已初始化过，
即平时能正常用）。**只要绝区零游戏已打开、人在 25 马赫比赛里**即可；不要和 ZZZ-OD 的自动任务同时跑（会抢键盘）。
脚本在每次发键前会调用 `ctrl.active_window()` 把游戏窗口切到前台（在终端按回车后前台是终端，不切会打空），
所以**回车之后不要再去点终端窗口**；要看进度就隔着窗口看，别点。

可选参数：`--hold-ms 50,100,150,200,300 --trials 3 --settle 0.8 --left-key a --right-key d`。
跑完把打印出来的表格整段贴回给助手，由助手定最终 `MACH25_STEER_HOLD_S` 并写进 docs/校准指南.md。
"""

from __future__ import annotations

import argparse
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


def main() -> int:
    ap = argparse.ArgumentParser(description='25马赫换道按住时长标定（只读 car_x，不改任何阈值）')
    ap.add_argument('--hold-ms', default='50,100,150,200,300', help='要测的按住时长（毫秒，逗号分隔）')
    ap.add_argument('--trials', type=int, default=3, help='每档重复次数（默认 3）')
    ap.add_argument('--settle', type=float, default=0.8, help='松手后等待秒数（默认 0.8）')
    ap.add_argument('--left-key', default='a')
    ap.add_argument('--right-key', default='d')
    ap.add_argument('--zzz-src', default=DEFAULT_ZZZ_SRC)
    ap.add_argument('--max-retry', type=int, default=3, help='单次采样作废后的最大重测次数')
    args = ap.parse_args()

    _ensure_zzz_src(args.zzz_src)
    from arcade_ace.data import palette
    from arcade_ace.vision.mach25_vision import Mach25Vision, lane_pitch

    hold_list = [int(x) for x in str(args.hold_ms).split(',') if x.strip()]
    pitch = lane_pitch(float(palette.MACH25_CAR_ROW_Y))
    print(f'[标定] 车道宽 pitch(y={palette.MACH25_CAR_ROW_Y}) = {pitch:.4f}（画面宽比例）; '
          f'档位={hold_list}ms × {args.trials} 次; 松手等待 {args.settle}s')

    from zzz_od.context.zzz_context import ZContext
    ctx = ZContext()
    ctx.init()
    ctrl = ctx.controller
    if ctrl is None:
        print('[标定] 取不到控制器（ZContext.init() 失败）——请确认 ZZZ-OD 能正常截图')
        return 2
    if not getattr(ctrl, 'is_game_window_ready', False):
        print('[标定] 游戏窗口未就绪：请先打开绝区零并进入电玩店 25 马赫')
        return 2

    switched_fg = False
    if getattr(ctrl, 'background_mode', False):
        ctrl.enable_foreground_mode()
        switched_fg = True
        print('[标定] 已临时切到前台键盘模式（结束后会恢复）')

    def grab():
        try:
            return ctrl.get_screenshot()
        except Exception as exc:  # noqa: BLE001
            print(f'[标定] 截图失败：{exc}')
            return None

    def activate_game() -> None:
        """把游戏窗口切到前台：pynput 前台键盘只发给当前前台窗口（在终端按回车后前台是终端）。"""
        try:
            ctrl.active_window()
            time.sleep(0.15)
        except Exception as exc:  # noqa: BLE001
            print(f'[标定] 激活游戏窗口失败（请手动点一下游戏窗口再继续）：{exc}')

    vision = Mach25Vision(5)
    rows: list[dict] = []
    held_key: str | None = None
    lane_est = 0.0
    last_dir = 'right'
    try:
        input('[标定] 请人工进入 25 马赫比赛、跑到一段直道（尽量没锥），然后按回车开始…')
        activate_game()
        for hold_ms in hold_list:
            for trial in range(1, args.trials + 1):
                result = None
                for attempt in range(1, args.max_retry + 1):
                    activate_game()   # 每次采样前都确保前台是游戏窗口（期间你 Alt-Tab 过也不会打空）
                    base = _median_car_x(vision, grab)
                    if base is None:
                        print(f'[标定] {hold_ms}ms #{trial} 起始车锚无效（fallback/抖动）→ 作废重测 {attempt}/{args.max_retry}')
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
                    ctrl.btn_press(key)
                    while time.monotonic() - t0 < hold_s:
                        time.sleep(0.002)
                    t1 = time.monotonic()
                    ctrl.btn_release(key)
                    held_key = None
                    time.sleep(max(0.0, float(args.settle)))
                    end = _median_car_x(vision, grab)
                    if end is None:
                        print(f'[标定] {hold_ms}ms #{trial} 结束车锚无效（fallback/抖动）→ 作废重测 {attempt}/{args.max_retry}')
                        continue
                    end_x = end[0]
                    delta = (end_x - start_x) / pitch
                    result = {
                        'hold_ms': hold_ms,
                        'actual_ms': round((t1 - t0) * 1000.0),
                        'dir': direction,
                        'start_x': start_x,
                        'end_x': end_x,
                        'delta': delta,
                        'verdict': _classify(delta),
                        'note': '',
                    }
                    last_dir = direction
                    break
                if result is None:
                    result = {
                        'hold_ms': hold_ms, 'actual_ms': 0, 'dir': '-', 'start_x': 0.0, 'end_x': 0.0,
                        'delta': 0.0, 'verdict': '作废', 'note': '车锚一直无效（fallback/抖动）',
                    }
                rows.append(result)
                print(f"[标定] {hold_ms}ms #{trial} 方向={result['dir']} 实际按住={result['actual_ms']}ms "
                      f"car_x {result['start_x']:.3f}→{result['end_x']:.3f} Δ={result['delta']:+.2f}道 → {result['verdict']}")
    finally:
        for k in (args.left_key, args.right_key):
            try:
                ctrl.btn_release(k)
            except Exception:  # noqa: BLE001
                pass
        if held_key is not None:
            try:
                ctrl.btn_release(held_key)
            except Exception:  # noqa: BLE001
                pass
        if switched_fg:
            try:
                ctrl.enable_background_mode()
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