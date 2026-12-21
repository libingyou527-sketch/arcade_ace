# -*- coding: utf-8 -*-
"""25 马赫 M1 车道模型留出验收脚本（M1 验收专用、非运行依赖；0.3.9 现行离线口径）。

定位：**M1 验收专用、非运行依赖** —— 插件运行时（`arcade_ace/`）不 import 本脚本，
打包/上机运行不需要它；保留在仓库只供人工对新素材重跑 M1 留出验收。
（换道门禁：M1 达标前 M3 保持默认关闭；M1 达标标准见下，已写死。）

口径（= docs/校准指南.md §5「现行口径」，确定性可复现）
--------------------------------------------------------
1. 单实例 `Mach25Vision(5)` 连贯跑全部帧（生产同款跨帧状态：车锚跳变 2 帧自洽、静止斑块过滤等）；
2. 假时钟：每帧把 `mach25_vision.time.monotonic()` 推进 `--dt`。**`--dt` 必须等于抽帧间隔**（默认 0.5s = 12-20 录屏
   帧间隔）。不能用真墙钟 —— 离线回放 0.5s/帧素材实际 ~0.1s/帧跑完，`_drop_static` 会把移动中的锥误当静止斑块丢掉，
   结果随机器负载漂移、不可复现；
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
  12-20 素材（198 帧）的旧切分数值 0.719 / 0.812（该切分留出仅 13 帧带锥 → 样本不足）。

M1 达标标准（写死；输出里每次都会打印）
--------------------------------------
1. holdout 带锥帧 ≥ 30（不足 → 打印「样本不足」并 **exit 3**，不得用于 M1 达标判定）；
2. 绝对车道 **tol0.30 点估计 ≥ 0.90 且 Wilson 95% 下界 ≥ 0.85**；
3. 同时报 tol0.35 与 `d` 的中位 / P75 / P90（+整帧簇 bootstrap 95% CI）、每帧命中率中位/P75/P90；
4. **达标才允许开 M3（且开前先做 M7 单向到位判定）；不达标继续挂账、M3 保持默认关闭**。
退出码：0 = 样本达标、已完成判定（是否达标看输出）；3 = 样本不足（不得判定）；2 = 参数/素材错误。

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
    --min-holdout-cone-frames 30  holdout 最小带锥帧数（M1 达标门槛之一）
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

from arcade_ace.vision import mach25_vision as mv  # noqa: E402
from arcade_ace.vision.mach25_vision import Mach25Vision, lane_from_car_x  # noqa: E402

LO, HI = -2.0, 2.0
TOLS = (0.30, 0.35)
# ---- M1 达标标准（写死，勿随意改；改须同步 docs/校准指南.md §5） ----
MIN_HOLDOUT_CONE_FRAMES = 30       # holdout 带锥帧下限（不足 exit 3）
PASS_TOL30_POINT = 0.90            # 绝对车道 tol0.30 点估计下限
PASS_TOL30_WILSON_LO = 0.85        # 绝对车道 tol0.30 的 Wilson 95% 下界下限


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
            raw = v.analyze(rgb, lane=lane_used)
            if raw.purple_screen:
                rows.append(dict(i=i, purple=True, anchor_ok=False, abs=[], rel=[], car_x=float(raw.car_x)))
                continue
            if raw.anchor_ok:
                lane_used = _clamp(lane_from_car_x(float(raw.car_x)), LO, HI)
            abs_l = [float(hz.lane) for hz in raw.hazards]
            rel_l = [float(hz.lane) - lane_used for hz in raw.hazards]
            rows.append(dict(i=i, purple=False, anchor_ok=bool(raw.anchor_ok), abs=abs_l, rel=rel_l,
                             car_x=float(raw.car_x)))
    finally:
        mv.time = real_time
    return rows


def choose_split(rows: list[dict], mode: str, split_index: int, min_holdout_cone_frames: int) -> int | None:
    """返回 holdout 起始帧号（holdout = i >= split；train = i < split，不混）。

    mode == 'tail'（扩样口径）：按时间顺序从末尾往前数到第 min_holdout_cone_frames 个带锥（非紫且有锥）帧，
    该帧即 holdout 起点；带锥帧总数不足 → 返回 None（样本不足）。
    mode == 'index'：固定按帧号切（复现 12-20 素材旧切分）。
    """
    if mode == 'index':
        return int(split_index)
    cone_frames = [r['i'] for r in rows if not r['purple'] and r['abs']]
    if len(cone_frames) < min_holdout_cone_frames:
        return None
    return int(cone_frames[-min_holdout_cone_frames])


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description='25 马赫 M1 车道模型留出验收（离线口径，确定性重跑；M1 验收专用、非运行依赖）')
    ap.add_argument('--frames-dir', default='m25frames', help='抽帧目录（按文件名排序；f_001.jpg 起）')
    ap.add_argument('--split-mode', choices=('tail', 'index'), default='tail',
                    help='tail（默认，扩样口径）=按时间顺序最后 ≥30 帧带锥作 holdout、前面 train；index=固定帧号切（复现 198 帧旧切分）')
    ap.add_argument('--split-index', '--split', dest='split_index', type=int, default=158,
                    help='仅 --split-mode index 时生效：i < split 训练，i >= split 留出（默认 158）')
    ap.add_argument('--dt', type=float, default=0.5,
                    help='假时钟每帧推进秒数，必须与抽帧间隔一致（默认 0.5s = 12-20 录屏帧间隔）')
    ap.add_argument('--min-holdout-cone-frames', type=int, default=MIN_HOLDOUT_CONE_FRAMES,
                    help='M1 达标判定所需 holdout 最小带锥帧数（默认 %d）' % MIN_HOLDOUT_CONE_FRAMES)
    ap.add_argument('--boot', type=int, default=2000, help='整帧簇 bootstrap 次数（默认 2000）')
    ap.add_argument('--seed', type=int, default=42, help='bootstrap 随机种子（默认 42，结果确定）')
    ap.add_argument('--purple-json', default=None, help='可选：紫屏帧号参考 JSON（冒烟对照，不参与统计）')
    ap.add_argument('--car-json', default=None, help='可选：车锚 car_x 参考 JSON（冒烟对照，不参与统计）')
    args = ap.parse_args(argv)

    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        print('[M1验收] 抽帧目录不存在: %s' % frames_dir)
        return 2
    try:
        rows = collect_rows(frames_dir, args.dt)
    except FileNotFoundError as exc:
        print('[M1验收] %s' % exc)
        return 2

    n_frames = len(rows)
    purple_ids = [r['i'] for r in rows if r['purple']]
    nonpurple_rows = [r for r in rows if not r['purple']]
    nonpurple_n = len(nonpurple_rows)
    anchor_ok_n = sum(1 for r in nonpurple_rows if r['anchor_ok'])

    split_idx = choose_split(rows, args.split_mode, args.split_index, args.min_holdout_cone_frames)

    print('[M1验收] 口径=单实例 + 假时钟 dt=%.2fs/帧(=抽帧间隔) + 实测车锚闭环 + 绝对车道（离线口径；确定性重跑）' % args.dt)
    print('[M1验收] 假时钟边界：仅本脚本临时替换 mach25_vision.time（finally 还原）；arcade_ace/ 无测试钩子/环境变量分支')
    print('[M1验收] 只评视觉层（车锚 raw.car_x + 车道换算 lane_from_car_x + 锥落整数道）；不 import/调用 Mach25Brain、不读 mach25_enable_m3')
    print('[M1 达标标准] ① holdout 带锥帧 ≥%d（不足 exit 3）；② 绝对车道 tol0.30 点估计 ≥%.2f 且 Wilson 95%% 下界 ≥%.2f；'
          '同时报 tol0.35 与 d 中位/P75/P90；达标才允许开 M3，不达标继续挂账' % (
              args.min_holdout_cone_frames, PASS_TOL30_POINT, PASS_TOL30_WILSON_LO))
    print('[M1验收] 帧数=%d 紫屏=%d 非紫帧=%d anchor_ok=%d/%d（%.1f%%）' % (
        n_frames, len(purple_ids), nonpurple_n, anchor_ok_n, nonpurple_n, 100.0 * anchor_ok_n / max(1, nonpurple_n)))

    if args.split_mode == 'tail':
        total_cone_frames = sum(1 for r in nonpurple_rows if r['abs'])
        if split_idx is None:
            print('[M1验收] 切分=tail：全片带锥帧=%d < %d → 无法切出 ≥%d 帧带锥的 holdout'
                  % (total_cone_frames, args.min_holdout_cone_frames, args.min_holdout_cone_frames))
            print('[M1 判定] 样本不足（带锥帧 %d < %d）→ 不得用于 M1 达标判定；需扩采后重跑（exit 3）'
                  % (total_cone_frames, args.min_holdout_cone_frames))
            return 3
        print('[M1验收] 切分=tail（扩样口径）：按时间顺序最后 %d 帧带锥作 holdout、前面全部 train（不混）；split_idx=%d（i≥%d 为 holdout）'
              % (args.min_holdout_cone_frames, split_idx, split_idx))
    else:
        print('[M1验收] 切分=index（12-20 素材旧切分复现）：i<%d train / i≥%d holdout' % (split_idx, split_idx))

    train_rows = [r for r in nonpurple_rows if r['i'] < split_idx]
    hold_rows = [r for r in nonpurple_rows if r['i'] >= split_idx]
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

    hf = hold_g['abs']['frames_with_cones']
    hs = hold_g['abs']
    print('[M1 样本门槛] holdout 带锥帧=%d（门槛 ≥%d）' % (hf, args.min_holdout_cone_frames))
    if hf < args.min_holdout_cone_frames:
        print('[M1 判定] 样本不足（%d < %d）→ 不得用于 M1 达标判定；需扩采 ≥%d 帧带锥的留出素材后重跑（exit 3）'
              % (hf, args.min_holdout_cone_frames, args.min_holdout_cone_frames))
        return 3
    wlo = hs['wilson30'][0]
    ok_point = hs['p30'] >= PASS_TOL30_POINT
    ok_lo = wlo >= PASS_TOL30_WILSON_LO
    if ok_point and ok_lo:
        print('[M1 判定] exit 0；holdout 带锥帧=%d（≥%d）；tol0.30=%.3f（≥%.2f ✓；Wilson 下界=%.3f ≥%.2f ✓）→ 达标；'
              '可评估打开 M3（开前先做 M7 单向到位判定）；tol0.35=%.3f；d 中位=%.3f/P75=%.3f/P90=%.3f'
              % (hf, args.min_holdout_cone_frames, hs['p30'], PASS_TOL30_POINT, wlo, PASS_TOL30_WILSON_LO,
                 hs['p35'], hs['med'], hs['p75'], hs['p90']))
    else:
        print('[M1 判定] exit 0；holdout 带锥帧=%d（≥%d）；tol0.30=%.3f（点估计 %s%.2f）；Wilson 下界=%.3f（%s%.2f）→ 未达标 → '
              'M3 继续保持默认关闭（挂账）；tol0.35=%.3f；d 中位=%.3f/P75=%.3f/P90=%.3f'
              % (hf, args.min_holdout_cone_frames, hs['p30'], '≥' if ok_point else '<', PASS_TOL30_POINT,
                 wlo, '≥' if ok_lo else '<', PASS_TOL30_WILSON_LO,
                 hs['p35'], hs['med'], hs['p75'], hs['p90']))
    return 0


if __name__ == '__main__':
    sys.exit(main())