# -*- coding: utf-8 -*-
"""25 马赫 M1 车道模型留出验收脚本（M1 验收专用、非运行依赖；0.3.9 现行离线口径）。

定位：**M1 验收专用、非运行依赖** —— 插件运行时（`arcade_ace/`）不 import 本脚本，
打包/上机运行不需要它；保留在仓库只供人工对新素材重跑 M1 留出验收。
（定位：视觉层离线诊断参照；2026-12-21 起 M1 离线指标**不再是 M3 开关门禁**，M3 去留由实机验证决定；达标标准见下。）

口径（= docs/校准指南.md §5「现行口径」，确定性可复现）
--------------------------------------------------------
1. 单实例 `Mach25Vision(5)` 连贯跑全部帧（生产同款跨帧状态：车锚跳变 2 帧自洽、静止斑块过滤等）；
2. 假时钟：每帧把 `mach25_vision.time.monotonic()` 推进 `--dt`。**`--dt` 必须等于抽帧间隔**（0.5s = 12-20 录屏
   原抽帧 `fps=2`；0.2s = 同录屏按 `fps=5` 重抽）。不能用真墙钟 —— 离线回放 0.5s/帧素材实际 ~0.1s/帧跑完，
   `_drop_static` 会把移动中的锥误当静止斑块丢掉，结果随机器负载漂移、不可复现；
   **patch 边界**：`mach25_vision.time` 的临时替换只在本脚本内做（`finally` 还原）；`arcade_ace/` 产品代码里
   **没有任何测试钩子 / 环境变量分支**。**离线 0.5s/帧假时钟 ≠ 线上真墙钟，M1 是离线口径**；
3. 实测车锚闭环：仅当 `raw.anchor_ok=True` 时 `lane_used = clamp(lane_from_car_x(raw.car_x), -2, 2)`，
   否则沿用上次；`analyze(rgb, lane=lane_used)`；
4. 绝对车道 `hz.lane = lane_used + off`；相对偏移 `rel = hz.lane − lane_used`；
5. 锥落整数道：`d = |off − round(off)| ≤ tol` 记命中（tol = 0.30 / 0.35 道）；
6. **只评视觉层**（车锚 `raw.car_x` + 车道换算 `lane_from_car_x` + 锥落整数道），不构造/不调用
   `Mach25Brain`、不读 `mach25_enable_m3`、不依赖 M3/决策层。

切分（train / holdout，不混）
-----------------------------
- 默认 `--split-mode tail`（**扩样口径**）：按时间顺序**最后 ≥ `--min-holdout-cone-frames`（默认 30）帧带锥作 holdout，
  前面全部作 train**，同一帧不会同时进两边；从末尾往前数到第 30 个带锥帧，该帧即 holdout 起点。
- `--split-mode index --split-index 158`：固定按帧号切（i < 158 训练 / i ≥ 158 留出）——只用来复现
  12-20 素材（198 帧）的旧切分（该切分留出仅 13 帧带锥 → 带锥帧 <30 → exit 3，不出参考数字）。

M1 达标标准（**方案 A，从严，写死**；输出首部每次都会打印全文）
--------------------------------------------------------------
1. **出参考数字下限**：holdout 带锥帧 ≥ `MIN_HOLDOUT_CONE_FRAMES`（30，`--min-holdout-cone-frames`）——
   不足 → 不出参考数字并 **exit 3**；
2. **达标判定门槛**：holdout 带锥数 ≥ `PASS_MIN_HOLDOUT_CONES`（200）——带锥帧够 30 但锥数 < 200 时，
   可出参考数字但**不得做 M1 达标判定**：打印「样本不足 200 锥，不得判定达标」并 **exit 4**；
3. **达标条件**：holdout 绝对车道 **tol0.30 点估计 ≥ `PASS_TOL30_POINT`（0.90）且 Wilson 95% 下界 ≥
   `PASS_TOL30_WILSON_LO`（0.85）**；
4. 同时报 tol0.35 与 `d` 的中位 / P75 / P90（+整帧簇 bootstrap 95% CI）、每帧命中率中位/P75/P90；
5. **仅作视觉层诊断参考**：2026-12-21 起 M1 离线指标**不再作为 M3 开关门禁**；M3 去留由实机验证（换道到位率、撞锥、得分）决定。

退出码（写死）
--------------
0 = holdout ≥200 锥且已判定（是否达标看点估计 + Wilson 下界输出）；
3 = 样本不足（holdout 带锥帧 <30；**不出参考数字**）；
4 = 可出参考数字但 holdout 带锥数 <200 锥（**不做达标判定**，打印「样本不足 200 锥，不得判定达标」）；
2 = 参数 / 素材错误。

分桶诊断（只读；不改判定逻辑、不自动调阈值、不参与达标判定）
------------------------------------------------------------
在 holdout（判定对象）与 train 上分别按以下维度报锥数、帧数与 tol0.30 / tol0.35 命中率：
1. **车锚**：本帧 `anchor_ok=True`（实测车锚）/ `False`（没测到 → fallback 或沿用旧锚）；
2. **半格摆放**：`|off − round(off)|` 落在 [0.30, 0.50] / 不落在（`off` = 锥相对车锚的偏移，即
   `_detect_hazards` 里的 `off = hz.lane − 传入的 lane`）；
3. **MACH25_LANE_OFFSET_MAX 远侧丢弃**：按 `mach25_vision._detect_hazards` 同一套过滤链**只读复扫**候选斑块，
   只统计「面积/近场/车区/形状都通过、仅因 `|off| > MACH25_LANE_OFFSET_MAX` 被丢弃」的候选数量与分布帧数
   （这些候选本来就不进统计锥，判定口径不变；另给「假设保留时」的落道率，仅供诊断）；
4. **非紫帧（色域/遮挡）**：紫屏帧（`purple_screen=True`，按口径跳过、不产锥）/ 非紫帧；另把中心区紫色占比
   落在 [0.35, MACH25_PURPLE_MIN_FRACTION) 的近阈值非紫帧单列，供排查色域/遮挡误判（该下限 0.35 仅诊断用）。

统计方法
--------
- 命中率：锥级点估计 + Wilson 95% CI；另给整帧簇 bootstrap 95% CI（对「有锥帧」整帧有放回重采样 `--boot` 次、
  `--seed` 固定 → 结果确定，同帧内多个锥一起进出，不把同帧相关锥当独立样本）。
- `d` 分位数与每帧命中率分布：中位 / P75 / P90。

用法（仓库根目录，任意装了 numpy + cv2 的 Python 3.11+；不需要 ZZZ-OD 运行环境）
--------------------------------------------------------------------------------
    python tools/eval_mach25_m1.py --frames-dir <抽帧目录，按文件名排序，如 f_001.jpg ...> --dt <抽帧间隔秒>
可选：
    --split-mode tail|index       默认 tail（扩样口径：最后 ≥30 帧带锥作 holdout）
    --split-index 158             仅 --split-mode index 时生效（i < 158 训练 / i >= 158 留出）
    --min-holdout-cone-frames 30  holdout 最小带锥帧数（仅「能否出参考数字」的下限，不足 exit 3）
    --boot 2000 --seed 42         bootstrap 次数与随机种子
    --purple-json / --car-json    可选参考集：紫屏帧号列表 / 车锚 car_x 字典，做冒烟对照（不参与统计）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import cv2
    import numpy as np
except Exception as exc:  # pragma: no cover - 环境缺依赖
    print('[M1验收] 缺少依赖：%s（需要 numpy + opencv-python(cv2) 的 Python 3.11+）' % exc)
    sys.exit(2)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arcade_ace.data import palette  # noqa: E402
from arcade_ace.vision import mach25_vision as mv  # noqa: E402
from arcade_ace.vision.mach25_vision import Mach25Vision, lane_from_car_x  # noqa: E402

LO, HI = -2.0, 2.0
TOLS = (0.30, 0.35)
# ---- M1 达标标准（方案 A，从严，写死，勿随意改；改须同步 docs/校准指南.md §5） ----
MIN_HOLDOUT_CONE_FRAMES = 30       # 出参考数字下限：holdout 带锥帧（不足 exit 3，不出参考数字）
PASS_MIN_HOLDOUT_CONES = 200       # 达标判定门槛：holdout 带锥数（<200 → 可出参考数字但不得判定达标，exit 4）
PASS_TOL30_POINT = 0.90            # 绝对车道 tol0.30 点估计下限
PASS_TOL30_WILSON_LO = 0.85        # 绝对车道 tol0.30 的 Wilson 95% 下界下限
# 分桶诊断常量（只读诊断用，不参与任何判定）
PURPLE_NEAR_LO = 0.35              # 「近阈值非紫帧」下界（仅诊断用；上界 = palette.MACH25_PURPLE_MIN_FRACTION）
HALF_CELL_LO = 0.30                # 「半格摆放」|off − round(off)| 下界（上界 0.50）

EXIT_OK = 0            # holdout ≥200 锥且已判定
EXIT_BAD_INPUT = 2     # 参数 / 素材错误
EXIT_TOO_FEW_FRAMES = 3  # holdout 带锥帧 <30（不出参考数字）
EXIT_TOO_FEW_CONES = 4   # 可出参考数字但 holdout 带锥数 <200（不做达标判定）


class _FakeClock:
    """假时钟：只提供 time.monotonic()，由主循环逐帧推进（仅本脚本内替换 mach25_vision.time 用）。"""

    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """二项比例的 Wilson 95% 置信区间；n == 0 返回 (nan, nan)。"""
    if n <= 0:
        return float('nan'), float('nan')
    p = k / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / den
    return max(0.0, center - half), min(1.0, center + half)


def _pct(vals, q: float) -> float:
    return float(np.percentile(np.asarray(vals, dtype=float), q))


def _fmt_ci(lo: float, hi: float) -> str:
    if lo != lo or hi != hi:  # nan
        return '—'
    return '[%.3f, %.3f]' % (lo, hi)


def _rate_stats(ds: list[float], tol: float) -> tuple[int, int]:
    arr = np.asarray(ds, dtype=float)
    hits = int(np.count_nonzero(np.abs(arr - np.round(arr)) <= tol))
    return hits, int(arr.size)


def _cluster_bootstrap(frame_ds: list[list[float]], boot: int, seed: int) -> dict:
    """整帧簇 bootstrap：对「有锥帧」整帧有放回重采样 → 命中率与 d 分位数的 95% 区间。

    frame_ds: 每个有锥帧的 d 值列表（= 该帧所有锥的 |off − round(off)|）。
    同一帧内的多个锥一起被抽中/丢弃，避免把同帧相关的锥当独立样本而低估区间宽度。
    """
    out: dict = {'n_frames': len(frame_ds)}
    if len(frame_ds) == 0:
        return out
    rng = np.random.default_rng(seed)
    m = len(frame_ds)
    arrs = [np.asarray(x, dtype=float) for x in frame_ds]
    acc30, acc35, med, p75, p90 = [], [], [], [], []
    for _ in range(boot):
        idx = rng.integers(0, m, size=m)
        vals = np.concatenate([arrs[j] for j in idx])
        acc30.append(float(np.count_nonzero(vals <= 0.30)) / vals.size)
        acc35.append(float(np.count_nonzero(vals <= 0.35)) / vals.size)
        med.append(float(np.percentile(vals, 50)))
        p75.append(float(np.percentile(vals, 75)))
        p90.append(float(np.percentile(vals, 90)))
    for name, arr in (('acc30', acc30), ('acc35', acc35), ('med', med), ('p75', p75), ('p90', p90)):
        out[name] = (_pct(arr, 2.5), _pct(arr, 97.5))
    return out


def _frame_hit_rates(frame_ds: list[list[float]], tol: float) -> list[float]:
    return [float(np.count_nonzero(np.asarray(x) <= tol)) / len(x) for x in frame_ds if len(x) > 0]


def _purple_fraction(rgb) -> float:
    """只读诊断：中心区紫色像素占比（与 Mach25Vision._detect_purple_screen 同 ROI / 色域，仅用于分桶）。"""
    try:
        h, w = rgb.shape[:2]
        rx1, ry1, rx2, ry2 = palette.MACH25_PURPLE_ROI
        crop = rgb[int(ry1 * h):int(ry2 * h), int(rx1 * w):int(rx2 * w)]
        if crop.size == 0:
            return 0.0
        mask = mv.in_hsv_range(mv.to_hsv(crop), palette.MACH25_PURPLE_HSV)
        return float(np.count_nonzero(mask)) / float(mask.size)
    except Exception:
        return 0.0


def _far_side_dropped(v: Mach25Vision, rgb, lane_arg: float) -> list[dict]:
    """只读诊断复扫：统计「其他过滤全过、仅因 |off| > MACH25_LANE_OFFSET_MAX 被丢弃」的锥候选。

    镜像 `Mach25Vision._detect_hazards` 在 `_drop_static` 之前的过滤链（面积 / 近场 / 车区 / 形状 / 远侧），
    只调用 `v._band_cached` / `v._blobs_in_band` 等只读辅助（不改 v 状态、不改阈值、不产出 Hazard，
    对通关判定与统计零影响）。**若未来改 `_detect_hazards` 的过滤链，须同步这里**，否则远侧桶只作参考。
    """
    h, w = rgb.shape[:2]
    if h < 100 or w < 100:
        return []
    y_top = int(h * palette.MACH25_SCAN_Y_TOP)
    y_bottom = int(h * palette.MACH25_SCAN_Y_BOTTOM)
    min_area = max(12, int(palette.MACH25_MIN_BLOB_AREA * (h * w) / mv._REF_AREA))
    oy = max(0, y_top - 24)
    oy_end = min(h, y_bottom + 12)
    hsv = mv.to_hsv(rgb[oy:oy_end])
    band = v._band_cached(h, w, y_top, y_bottom, 1.25)[oy:oy + hsv.shape[0]]
    cone_mask = mv.make_mask(hsv, palette.MACH25_CONE_HSV)
    blobs = v._blobs_in_band(cone_mask, band, min_area)
    off_max = float(getattr(palette, 'MACH25_LANE_OFFSET_MAX', 2.8))
    aspect_lo, aspect_hi = palette.MACH25_CONE_ASPECT
    near_y = float(palette.MACH25_NEAR_Y_MAX)
    car_half, car_y = palette.MACH25_CAR_ZONE[1], palette.MACH25_CAR_ZONE[2]
    max_area = float(palette.MACH25_CONE_MAX_AREA) * float(h * w) / mv._REF_AREA
    out: list[dict] = []
    for b in blobs:
        if b.area > max_area:
            continue
        x_ratio = b.cx / float(w)
        y_ratio = min(0.99, (b.bottom + oy) / float(h))
        if y_ratio >= near_y:
            continue
        if abs(x_ratio - v._car_x) < car_half and y_ratio >= car_y:
            continue
        if b.h <= 0 or b.w <= 0:
            continue
        aspect = float(b.h) / float(b.w)
        if aspect < aspect_lo or aspect > aspect_hi:
            continue
        # 0.3.9 M26：与运行时同口径的绝对车道（固定屏幕中心 + 目标 y 处透视宽度）；旧 `lane_arg + (x-car_x)/pitch(y)` 偏差 0.5 道
        abs_l = float(lane_from_car_x(x_ratio, y_ratio))
        off = float(abs_l - lane_arg)
        if abs(abs_l) <= off_max:
            out.append(dict(rel=off, d_off=abs(off - round(off)), abs=abs_l, d_abs=abs(abs_l - round(abs_l))))
    return out


def collect_rows(frames_dir: Path, dt: float) -> list[dict]:
    """单实例 + 假时钟跑完所有帧（只调视觉层），返回逐帧行；不改产品代码、不改任何阈值。"""
    files = sorted([p for p in frames_dir.iterdir() if p.suffix.lower() in ('.jpg', '.jpeg', '.png')])
    if not files:
        raise FileNotFoundError('目录里没有图片: %s' % frames_dir)

    rows: list[dict] = []
    fake = _FakeClock()
    real_time = mv.time
    mv.time = fake
    try:
        v = Mach25Vision(5)
        lane_used = 0.0
        for i, fp in enumerate(files):
            fake.t = i * dt
            img = cv2.imread(str(fp))
            if img is None:
                raise FileNotFoundError('读图失败: %s' % fp)
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            lane_arg = lane_used
            raw = v.analyze(rgb, lane=lane_arg)
            if raw.purple_screen:
                rows.append(dict(i=i, purple=True, anchor_ok=False, abs=[], rel=[], cones=[], far_dropped=[],
                                 car_x=float(raw.car_x), purple_frac=_purple_fraction(rgb)))
                continue
            if raw.anchor_ok:
                lane_used = _clamp(lane_from_car_x(float(raw.car_x)), LO, HI)
            abs_l = [float(hz.lane) for hz in raw.hazards]
            rel_l = [float(hz.lane) - lane_used for hz in raw.hazards]
            # 分桶诊断用：off = hz.lane − 传入 analyze 的 lane（= _detect_hazards 里的原始偏移，判半格摆放用）
            cones = []
            for a, hz in zip(abs_l, raw.hazards):
                off = float(hz.lane) - lane_arg
                cones.append(dict(abs=a, rel=off, d_off=abs(off - round(off)), d_abs=abs(a - round(a))))
            rows.append(dict(i=i, purple=False, anchor_ok=bool(raw.anchor_ok), abs=abs_l, rel=rel_l, cones=cones,
                             far_dropped=_far_side_dropped(v, rgb, lane_arg), car_x=float(raw.car_x),
                             purple_frac=_purple_fraction(rgb)))
    finally:
        mv.time = real_time
    return rows


def choose_split(rows: list[dict], mode: str, split_index: int, min_holdout_cone_frames: int) -> int | None:
    """返回 holdout 起始帧号（holdout = i >= split；train = i < split，不混）。

    mode == 'tail'（扩样口径）：按时间顺序从末尾往前数到第 min_holdout_cone_frames 个带锥（非紫且有锥）帧，
    该帧即 holdout 起点；带锥帧总数不足 → 返回 None（样本不足）。
    mode == 'index'：固定按帧号切（复现 12-20 素材旧切分；该切分带锥帧 <30 → 不出参考数字 exit 3）。
    """
    if mode == 'index':
        return int(split_index)
    cone_frames = [r['i'] for r in rows if not r['purple'] and r['abs']]
    if len(cone_frames) < min_holdout_cone_frames:
        return None
    return int(cone_frames[-min_holdout_cone_frames])


def judge_exit(holdout_cone_frames: int, holdout_cones: int,
               min_cone_frames: int = MIN_HOLDOUT_CONE_FRAMES,
               min_cones: int = PASS_MIN_HOLDOUT_CONES) -> int:
    """M1 门禁退出码（方案 A，纯函数，便于单测）：

    - 带锥帧 < min_cone_frames → 3（不出参考数字，不得判定）；
    - 带锥帧够但带锥数 < min_cones → 4（可出参考数字，但不得判定达标）；
    - 两者都够 → 0（已可判定：是否达标看点估计 + Wilson 下界）。
    """
    if holdout_cone_frames < min_cone_frames:
        return EXIT_TOO_FEW_FRAMES
    if holdout_cones < min_cones:
        return EXIT_TOO_FEW_CONES
    return EXIT_OK


def summarize_group(rows: list[dict], key: str, boot: int, seed: int) -> dict:
    ds = [x for r in rows for x in r[key]]
    n = len(ds)
    hits30, _ = _rate_stats(ds, 0.30)
    hits35, _ = _rate_stats(ds, 0.35)
    d = np.abs(np.asarray(ds, dtype=float) - np.round(np.asarray(ds, dtype=float))) if n else np.asarray([])
    frame_lists = [[abs(x - round(x)) for x in r[key]] for r in rows if r[key]]
    if frame_lists:
        rates = _frame_hit_rates(frame_lists, 0.30)
        frame_hit30 = (_pct(rates, 50), _pct(rates, 75), _pct(rates, 90))
    else:
        frame_hit30 = (float('nan'),) * 3
    return dict(
        n=n, hits30=hits30, p30=(hits30 / n if n else float('nan')),
        hits35=hits35, p35=(hits35 / n if n else float('nan')),
        wilson30=wilson_ci(hits30, n), wilson35=wilson_ci(hits35, n),
        med=_pct(d, 50) if n else float('nan'), p75=_pct(d, 75) if n else float('nan'),
        p90=_pct(d, 90) if n else float('nan'),
        boot=_cluster_bootstrap(frame_lists, boot, seed),
        frame_hit30=frame_hit30,
        frames_with_cones=len(frame_lists),
    )


def _print_split(name: str, g: dict, n_nonpurple: int, anchor_ok: int) -> None:
    print('=== %s：非紫帧=%d 有锥帧=%d 锥数=%d anchor_ok=%d/%d ===' % (
        name, n_nonpurple, g['abs']['frames_with_cones'], g['abs']['n'], anchor_ok, n_nonpurple))
    for label, key in (('绝对车道', 'abs'), ('相对偏移', 'rel')):
        s = g[key]
        if s['n'] == 0:
            print('  %s: n=0' % label)
            continue
        print('  %s: tol0.30=%.3f (Wilson 95%% CI %s；帧簇 bootstrap 95%% CI %s) | tol0.35=%.3f (Wilson %s；bootstrap %s)' % (
            label, s['p30'], _fmt_ci(*s['wilson30']), _fmt_ci(*s['boot'].get('acc30', (float('nan'),) * 2)),
            s['p35'], _fmt_ci(*s['wilson35']), _fmt_ci(*s['boot'].get('acc35', (float('nan'),) * 2))))
        print('      d=|off−round(off)|：中位=%.3f %s | P75=%.3f %s | P90=%.3f %s' % (
            s['med'], _fmt_ci(*s['boot'].get('med', (float('nan'),) * 2)),
            s['p75'], _fmt_ci(*s['boot'].get('p75', (float('nan'),) * 2)),
            s['p90'], _fmt_ci(*s['boot'].get('p90', (float('nan'),) * 2))))
        print('      每帧命中率(tol0.30)：中位=%.3f / P75=%.3f / P90=%.3f' % s['frame_hit30'])


def _bucket_line(name: str, cones: list[dict]) -> str:
    n = len(cones)
    if n == 0:
        return '    %-24s 锥数=0  tol0.30=—  tol0.35=—' % name
    ds = np.asarray([c['d_abs'] for c in cones], dtype=float)
    h30 = int(np.count_nonzero(ds <= 0.30))
    h35 = int(np.count_nonzero(ds <= 0.35))
    return '    %-24s 锥数=%-4d tol0.30=%.3f (%d/%d)  tol0.35=%.3f (%d/%d)' % (
        name, n, h30 / n, h30, n, h35 / n, h35, n)


def bucket_diagnostics(rows: list[dict], label: str, purple_frames: int) -> None:
    """分桶诊断（只读）：在给定切分上按 4 个维度分别报锥数与命中率；不参与判定、不自动调阈值。

    命中率一律按绝对车道 d = |abs − round(abs)| 计（与主判定口径一致）；半格摆放分类用锥相对车锚的
    off（= _detect_hazards 里的原始偏移）。`rows` 只含非紫帧。
    """
    cones = [(r, c) for r in rows for c in r['cones']]
    all_c = [c for _, c in cones]
    thr = float(palette.MACH25_PURPLE_MIN_FRACTION)
    print('--- 分桶诊断[%s]（只读：不改判定逻辑、不自动调阈值、不参与达标判定）---' % label)

    # 1) 车锚是否 fallback
    frames_ok = sum(1 for r in rows if r['anchor_ok'])
    ok_c = [c for r, c in cones if r['anchor_ok']]
    fb_c = [c for r, c in cones if not r['anchor_ok']]
    print('  [车锚] 帧：anchor_ok=True %d / False %d（共 %d 非紫帧）' % (frames_ok, len(rows) - frames_ok, len(rows)))
    print(_bucket_line('anchor_ok=True', ok_c))
    print(_bucket_line('anchor_ok=False(沿用/fallback)', fb_c))

    # 2) 半格摆放（|off − round(off)| ∈ [0.30, 0.50]）
    half = [c for c in all_c if HALF_CELL_LO <= c['d_off'] <= 0.50]
    nonhalf = [c for c in all_c if c['d_off'] < HALF_CELL_LO]
    print('  [半格摆放] |off−round(off)|∈[%.2f,0.50]（off=锥相对车锚偏移）：半格 %d 锥（%.1f%%）/ 非半格 %d 锥' % (
        HALF_CELL_LO, len(half), 100.0 * len(half) / max(1, len(all_c)), len(nonhalf)))
    print(_bucket_line('半格(0.30–0.50)', half))
    print(_bucket_line('非半格(<0.30)', nonhalf))

    # 3) OFFSET_MAX 远侧丢弃（只读复扫；不进统计锥）
    far_frames = [r for r in rows if r.get('far_dropped')]
    far_c = [c for r in rows for c in r['far_dropped']]
    if far_c:
        ds = np.asarray([c['d_abs'] for c in far_c], dtype=float)
        h30 = int(np.count_nonzero(ds <= 0.30))
        h35 = int(np.count_nonzero(ds <= 0.35))
        far_txt = '假设保留 tol0.30=%.3f (%d/%d)  tol0.35=%.3f (%d/%d)' % (
            h30 / len(far_c), h30, len(far_c), h35 / len(far_c), h35, len(far_c))
    else:
        far_txt = '假设保留 tol0.30=—  tol0.35=—'
    print('  [OFFSET_MAX 远侧丢弃] |off|>%.1f 被丢候选：%d 个 / 分布在 %d 帧（不进统计锥，判定口径不变）；%s' % (
        float(getattr(palette, 'MACH25_LANE_OFFSET_MAX', 2.8)), len(far_c), len(far_frames), far_txt))

    # 4) 非紫帧（色域/遮挡）
    near = [c for r, c in cones if PURPLE_NEAR_LO <= r['purple_frac'] < thr]
    rest = [c for r, c in cones if r['purple_frac'] < PURPLE_NEAR_LO]
    print('  [非紫帧/色域遮挡] 全片紫屏帧=%d（按口径跳过、0 锥）| 本切分非紫帧=%d 锥=%d；紫色占比阈值=%.2f' % (
        purple_frames, len(rows), len(all_c), thr))
    print(_bucket_line('近阈值非紫[%.2f,%.2f)' % (PURPLE_NEAR_LO, thr), near))
    print(_bucket_line('其余非紫(<%.2f)' % PURPLE_NEAR_LO, rest))


def _print_standard(min_cone_frames: int) -> None:
    """输出首部固定打印 M1 达标标准全文（方案 A，从严，写死）。"""
    print('[M1 达标标准] 方案 A（从严，写死）：')
    print('  ① 出参考数字下限：holdout 带锥帧 ≥%d（--min-holdout-cone-frames，默认 %d；不足 → 不出参考数字，exit %d）'
          % (min_cone_frames, MIN_HOLDOUT_CONE_FRAMES, EXIT_TOO_FEW_FRAMES))
    print('  ② 达标判定门槛：holdout 带锥数 ≥%d（PASS_MIN_HOLDOUT_CONES；不足 → 可出参考数字但不得做达标判定：'
          '打印「样本不足 200 锥，不得判定达标」，exit %d）' % (PASS_MIN_HOLDOUT_CONES, EXIT_TOO_FEW_CONES))
    print('  ③ 达标条件：holdout 绝对车道 tol0.30 点估计 ≥%.2f 且 Wilson 95%% 下界 ≥%.2f；'
          '同时报 tol0.35 与 d 中位/P75/P90' % (PASS_TOL30_POINT, PASS_TOL30_WILSON_LO))
    print('  ④ 仅作视觉层诊断参考：M1 离线指标不再是 M3 开关门禁（2026-12-21 解除；M3 去留由实机验证决定）')
    print('[M1 退出码] %d=holdout ≥%d 锥且已判定（看点估计+Wilson 下界）；%d=带锥帧 <%d（不出参考数字）；'
          '%d=可出参考数字但 <%d 锥（不做达标判定）；%d=参数/素材错误' % (
              EXIT_OK, PASS_MIN_HOLDOUT_CONES, EXIT_TOO_FEW_FRAMES, MIN_HOLDOUT_CONE_FRAMES,
              EXIT_TOO_FEW_CONES, PASS_MIN_HOLDOUT_CONES, EXIT_BAD_INPUT))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description='25 马赫 M1 车道模型留出验收（离线口径，确定性重跑；M1 验收专用、非运行依赖）')
    ap.add_argument('--frames-dir', default='m25frames', help='抽帧目录（按文件名排序；f_001.jpg 起）')
    ap.add_argument('--split-mode', choices=('tail', 'index'), default='tail',
                    help='tail（默认，扩样口径）=按时间顺序最后 ≥30 帧带锥作 holdout、前面 train；index=固定帧号切（复现 198 帧旧切分）')
    ap.add_argument('--split-index', '--split', dest='split_index', type=int, default=158,
                    help='仅 --split-mode index 时生效：i < split 训练，i >= split 留出（默认 158）')
    ap.add_argument('--dt', type=float, default=0.5,
                    help='假时钟每帧推进秒数，必须与抽帧间隔一致（默认 0.5s = 12-20 录屏原抽帧 fps=2；按 0.2s/帧 fps=5 重抽则传 0.2）')
    ap.add_argument('--min-holdout-cone-frames', type=int, default=MIN_HOLDOUT_CONE_FRAMES,
                    help='holdout 最小带锥帧数（仅「能否出参考数字」下限，默认 %d；不足 exit 3）' % MIN_HOLDOUT_CONE_FRAMES)
    ap.add_argument('--boot', type=int, default=2000, help='整帧簇 bootstrap 次数（默认 2000）')
    ap.add_argument('--seed', type=int, default=42, help='bootstrap 随机种子（默认 42，结果确定）')
    ap.add_argument('--purple-json', default=None, help='可选：紫屏帧号参考 JSON（冒烟对照，不参与统计）')
    ap.add_argument('--car-json', default=None, help='可选：车锚 car_x 参考 JSON（冒烟对照，不参与统计）')
    args = ap.parse_args(argv)
    if args.dt <= 0 or args.min_holdout_cone_frames <= 0 or args.boot <= 0:
        print('[M1验收] 参数错误：--dt / --min-holdout-cone-frames / --boot 必须 > 0')
        return EXIT_BAD_INPUT

    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        print('[M1验收] 抽帧目录不存在: %s' % frames_dir)
        return EXIT_BAD_INPUT
    try:
        rows = collect_rows(frames_dir, args.dt)
    except FileNotFoundError as exc:
        print('[M1验收] %s' % exc)
        return EXIT_BAD_INPUT

    n_frames = len(rows)
    purple_ids = [r['i'] for r in rows if r['purple']]
    nonpurple_rows = [r for r in rows if not r['purple']]
    nonpurple_n = len(nonpurple_rows)
    anchor_ok_n = sum(1 for r in nonpurple_rows if r['anchor_ok'])

    split_idx = choose_split(rows, args.split_mode, args.split_index, args.min_holdout_cone_frames)

    print('[M1验收] 口径=单实例 + 假时钟 dt=%.2fs/帧(=抽帧间隔) + 实测车锚闭环 + 绝对车道（离线口径；确定性重跑）' % args.dt)
    print('[M1验收] 假时钟边界：仅本脚本临时替换 mach25_vision.time（finally 还原）；arcade_ace/ 无测试钩子/环境变量分支')
    print('[M1验收] 只评视觉层（车锚 raw.car_x + 车道换算 lane_from_car_x + 锥落整数道）；不 import/调用 Mach25Brain、不读 mach25_enable_m3')
    _print_standard(args.min_holdout_cone_frames)
    print('[M1验收] 帧数=%d 紫屏=%d 非紫帧=%d anchor_ok=%d/%d（%.1f%%）' % (
        n_frames, len(purple_ids), nonpurple_n, anchor_ok_n, nonpurple_n, 100.0 * anchor_ok_n / max(1, nonpurple_n)))

    if args.split_mode == 'tail':
        total_cone_frames = sum(1 for r in nonpurple_rows if r['abs'])
        if split_idx is None:
            print('[M1验收] 切分=tail：全片带锥帧=%d < %d → 无法切出 ≥%d 帧带锥的 holdout'
                  % (total_cone_frames, args.min_holdout_cone_frames, args.min_holdout_cone_frames))
            print('[M1 判定] 样本不足（带锥帧 %d < %d）→ 不出参考数字、不得用于 M1 达标判定；需扩采后重跑（exit %d）'
                  % (total_cone_frames, args.min_holdout_cone_frames, EXIT_TOO_FEW_FRAMES))
            return EXIT_TOO_FEW_FRAMES
        print('[M1验收] 切分=tail（扩样口径）：按时间顺序最后 %d 帧带锥作 holdout、前面全部 train（不混）；split_idx=%d（i≥%d 为 holdout）'
              % (args.min_holdout_cone_frames, split_idx, split_idx))
    else:
        print('[M1验收] 切分=index（12-20 素材旧切分复现）：i<%d train / i≥%d holdout' % (split_idx, split_idx))

    train_rows = [r for r in nonpurple_rows if r['i'] < split_idx]
    hold_rows = [r for r in nonpurple_rows if r['i'] >= split_idx]
    hf = sum(1 for r in hold_rows if r['abs'])
    hn = sum(len(r['abs']) for r in hold_rows)

    gate = judge_exit(hf, hn, args.min_holdout_cone_frames)
    if gate == EXIT_TOO_FEW_FRAMES:
        print('[M1 样本门槛] holdout 带锥帧=%d（出参考数字下限 ≥%d）' % (hf, args.min_holdout_cone_frames))
        print('[M1 判定] 样本不足（holdout 带锥帧 %d < %d）→ 不出参考数字、不得用于 M1 达标判定；'
              '需扩采后重跑（exit %d）' % (hf, args.min_holdout_cone_frames, EXIT_TOO_FEW_FRAMES))
        return EXIT_TOO_FEW_FRAMES

    train_g = {'abs': summarize_group(train_rows, 'abs', args.boot, args.seed),
               'rel': summarize_group(train_rows, 'rel', args.boot, args.seed)}
    hold_g = {'abs': summarize_group(hold_rows, 'abs', args.boot, args.seed),
              'rel': summarize_group(hold_rows, 'rel', args.boot, args.seed)}
    _print_split('train（训练）', train_g, len(train_rows), sum(1 for r in train_rows if r['anchor_ok']))
    _print_split('holdout（留出）', hold_g, len(hold_rows), sum(1 for r in hold_rows if r['anchor_ok']))

    if args.purple_json and Path(args.purple_json).exists():
        ref = set(json.loads(Path(args.purple_json).read_text(encoding='utf-8')))
        print('[冒烟] 紫屏：参考 %d 帧，交集 %d，仅 vision %d'
              % (len(ref), len(set(purple_ids) & ref), len(set(purple_ids) - ref)))
    if args.car_json and Path(args.car_json).exists():
        ref_car = {int(k): float(v) for k, v in json.loads(Path(args.car_json).read_text(encoding='utf-8')).items()}
        purple_set = set(purple_ids)
        errs = [abs(r['car_x'] - ref_car[r['i']]) for r in rows if r['i'] in ref_car and r['i'] not in purple_set]
        if errs:
            a = np.asarray(errs)
            print('[冒烟] 车锚 vs car-json：n=%d 中位误差=%.4f p90=%.4f max=%.4f'
                  % (len(a), float(np.median(a)), float(np.percentile(a, 90)), float(a.max())))

    bucket_diagnostics(hold_rows, 'holdout', len(purple_ids))
    bucket_diagnostics(train_rows, 'train', len(purple_ids))

    hs = hold_g['abs']
    print('[M1 样本门槛] holdout 带锥帧=%d（出参考数字下限 ≥%d）；holdout 带锥数=%d（达标判定门槛 ≥%d）' % (
        hf, args.min_holdout_cone_frames, hs['n'], PASS_MIN_HOLDOUT_CONES))
    if gate == EXIT_TOO_FEW_CONES:
        print('[M1 判定] 样本不足 200 锥，不得判定达标（holdout 带锥数 %d < %d；带锥帧 %d ≥ %d，以上参考数字已出）→ '
              '仅作诊断参考、不阻断实机验证（exit %d）' % (
                  hs['n'], PASS_MIN_HOLDOUT_CONES, hf, args.min_holdout_cone_frames, EXIT_TOO_FEW_CONES))
        return EXIT_TOO_FEW_CONES

    wlo = hs['wilson30'][0]
    ok_point = hs['p30'] >= PASS_TOL30_POINT
    ok_lo = wlo >= PASS_TOL30_WILSON_LO
    if ok_point and ok_lo:
        print('[M1 判定] exit 0；holdout 带锥帧=%d（≥%d）；带锥数=%d（≥%d）；tol0.30=%.3f（≥%.2f ✓；Wilson 下界=%.3f ≥%.2f ✓）→ 达标；'
              '可评估打开 M3（开前先做 M7 单向到位判定；离线指标仅参考，实机验证为准）；tol0.35=%.3f；d 中位=%.3f/P75=%.3f/P90=%.3f'
              % (hf, args.min_holdout_cone_frames, hs['n'], PASS_MIN_HOLDOUT_CONES, hs['p30'], PASS_TOL30_POINT,
                 wlo, PASS_TOL30_WILSON_LO, hs['p35'], hs['med'], hs['p75'], hs['p90']))
    else:
        print('[M1 判定] exit 0；holdout 带锥帧=%d（≥%d）；带锥数=%d（≥%d）；tol0.30=%.3f（点估计 %s%.2f）；Wilson 下界=%.3f（%s%.2f）→ 未达标 → '
              '仅作诊断参考、不阻断实机验证；tol0.35=%.3f；d 中位=%.3f/P75=%.3f/P90=%.3f'
              % (hf, args.min_holdout_cone_frames, hs['n'], PASS_MIN_HOLDOUT_CONES, hs['p30'],
                 '≥' if ok_point else '<', PASS_TOL30_POINT, wlo, '≥' if ok_lo else '<', PASS_TOL30_WILSON_LO,
                 hs['p35'], hs['med'], hs['p75'], hs['p90']))
    return EXIT_OK


if __name__ == '__main__':
    sys.exit(main())