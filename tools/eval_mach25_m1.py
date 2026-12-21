# -*- coding: utf-8 -*-
"""25 马赫 M1 车道模型留出验收脚本（M1 验收专用、非运行依赖；0.3.9 现行口径）。

定位：**M1 验收专用、非运行依赖** —— 插件运行时（`arcade_ace/`）不 import 本脚本，
打包/上机运行不需要它；保留在仓库只供人工对新素材重跑 M1 留出验收。
（换道门禁：M1 holdout tol0.30 达到门槛前 M3 保持默认关闭；达标判定前 holdout 带锥帧须 ≥30。）

口径（= docs/校准指南.md §5「现行口径」，确定性可复现）
--------------------------------------------------------
1. 单实例 `Mach25Vision(5)` 连贯跑全部帧（生产同款跨帧状态：车锚跳变 2 帧自洽、静止斑块过滤等）；
2. 假时钟：每帧把 `mach25_vision.time.monotonic()` 推进 `--dt`（默认 0.5s = 12-20 录屏帧间隔）。
   不能用真墙钟 —— 离线回放 0.5s/帧素材实际 ~0.1s/帧跑完，`_drop_static` 会把移动中的锥误当静止斑块丢掉，
   结果随机器负载漂移、不可复现；
3. 实测车锚闭环：仅当 `raw.anchor_ok=True` 时 `lane_used = clamp(lane_from_car_x(raw.car_x), -2, 2)`，
   否则沿用上次；`analyze(rgb, lane=lane_used)`；
4. 绝对车道 `hz.lane = lane_used + off`；相对偏移 `rel = hz.lane − lane_used`；
5. 锥落整数道：`d = |off − round(off)| ≤ tol` 记命中（tol = 0.30 / 0.35 道）；
6. 按时间切分：前 `--split` 帧（默认 158）练 / 其余留出（留出不参与任何拟合）。

统计与样本门槛
--------------
- 输出 train / holdout 的：非紫帧数、有锥帧数、锥数；tol0.30 / tol0.35 命中率（锥级 Wilson 95% CI +
  整帧簇 bootstrap 95% CI）；`d` 的中位 / P75 / P90（整帧簇 bootstrap 95% CI）；每帧命中率（tol0.30）的中位 / P75 / P90。
- **样本门槛（M1 达标判定前硬要求）**：holdout 带锥帧数 ≥ `--min-holdout-cone-frames`（默认 30）。
  不足时打印「样本不足 → 不得用于 M1 达标判定」并以退出码 3 结束；满足时打印 tol0.30 是否达 0.90 门槛。

用法（仓库根目录，任意装了 numpy + cv2 的 Python 3.11+；不需要 ZZZ-OD 运行环境）
--------------------------------------------------------------------------------
    python tools/eval_mach25_m1.py --frames-dir <抽帧目录，按文件名排序，如 f_001.jpg ...>
可选：
    --split 158                  训练/留出切分帧号（i < split 训练，i >= split 留出）
    --dt 0.5                     假时钟每帧推进秒数（= 素材真实帧间隔）
    --min-holdout-cone-frames 30 M1 达标判定所需 holdout 最小带锥帧数
    --boot 2000 --seed 42        bootstrap 次数与随机种子（固定种子 → 结果确定）
    --purple-json / --car-json   可选参考集：紫屏帧号列表 / 车锚 car_x 字典，做冒烟对照（不参与统计）
退出码：0 正常（样本达标）；3 样本不足（不得用于 M1 达标判定）；2 参数/素材错误。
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
PASS_TOL30 = 0.90


class _FakeClock:
    """假时钟：只提供 time.monotonic()，由主循环逐帧推进（替换 mach25_vision.time 用）。"""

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


def _rate_stats(ds: list[float], tol: float) -> tuple[int, int, float]:
    arr = np.asarray(ds, dtype=float)
    hits = int(np.count_nonzero(np.abs(arr - np.round(arr)) <= tol))
    return hits, int(arr.size), (hits / arr.size if arr.size else float('nan'))


def _summarize(ds: list[float]) -> str:
    a = np.asarray(ds, dtype=float)
    if a.size == 0:
        return 'n=0'
    d = np.abs(a - np.round(a))
    parts = ['n=%d' % a.size]
    for tol in TOLS:
        hits = int(np.count_nonzero(d <= tol))
        p = hits / a.size
        wlo, whi = wilson_ci(hits, a.size)
        parts.append('tol%.2f=%.3f (Wilson 95%% CI %s)' % (tol, p, _fmt_ci(wlo, whi)))
    parts.append('d 中位/P75/P90 = %.3f / %.3f / %.3f' % (_pct(d, 50), _pct(d, 75), _pct(d, 90)))
    return ' | '.join(parts)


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


def evaluate(frames_dir: Path, split: int, dt: float, boot: int, seed: int,
             purple_json: Path | None = None, car_json: Path | None = None) -> dict:
    """跑完整 198 帧式回放，返回 train/holdout 的绝对车道与相对偏移统计（确定性）。"""
    files = sorted([p for p in frames_dir.iterdir() if p.suffix.lower() in ('.jpg', '.jpeg', '.png')])
    if not files:
        raise FileNotFoundError('目录里没有图片: %s' % frames_dir)

    fake = _FakeClock()
    real_time = mv.time
    mv.time = fake
    frames_all = 0
    purple_n = 0
    anchor_ok_n = 0
    nonpurple_n = 0
    holdout_anchor_ok = 0
    holdout_nonpurple = 0
    buckets = {k: [] for k in ('train_abs', 'train_rel', 'hold_abs', 'hold_rel')}
    frame_d = {k: [] for k in ('train_abs', 'train_rel', 'hold_abs', 'hold_rel')}
    with_cones_frames = {'train': 0, 'hold': 0}
    nonpurple_frames = {'train': 0, 'hold': 0}
    purple_ids: list[int] = []
    rows_car: list[tuple[int, float]] = []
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
            frames_all += 1
            grp = 'hold' if i >= split else 'train'
            if raw.purple_screen:
                purple_n += 1
                purple_ids.append(i)
                continue
            nonpurple_n += 1
            nonpurple_frames[grp] += 1
            if raw.anchor_ok:
                anchor_ok_n += 1
                lane_used = _clamp(lane_from_car_x(float(raw.car_x)), LO, HI)
                if grp == 'hold':
                    holdout_anchor_ok += 1
            if grp == 'hold':
                holdout_nonpurple += 1
            abs_l = [float(hz.lane) for hz in raw.hazards]
            rel_l = [float(hz.lane) - lane_used for hz in raw.hazards]
            buckets[grp + '_abs'].extend(abs_l)
            buckets[grp + '_rel'].extend(rel_l)
            frame_d[grp + '_abs'].append([abs(x - round(x)) for x in abs_l])
            frame_d[grp + '_rel'].append([abs(x - round(x)) for x in rel_l])
            if abs_l:
                with_cones_frames[grp] += 1
            rows_car.append((i, float(raw.car_x)))
    finally:
        mv.time = real_time

    result: dict = dict(
        frames=frames_all, purple=purple_n, anchor_ok=anchor_ok_n, nonpurple=nonpurple_n,
        nonpurple_frames=nonpurple_frames, with_cones_frames=with_cones_frames,
        holdout_anchor_ok=holdout_anchor_ok, holdout_nonpurple=holdout_nonpurple,
        splits={},
    )
    for key in ('train_abs', 'train_rel', 'hold_abs', 'hold_rel'):
        ds = buckets[key]
        n = len(ds)
        hits30, _, p30 = _rate_stats(ds, 0.30)
        hits35, _, p35 = _rate_stats(ds, 0.35)
        d = np.abs(np.asarray(ds, dtype=float) - np.round(np.asarray(ds, dtype=float))) if n else np.asarray([])
        frame_lists = [x for x in frame_d[key] if x]
        if frame_lists:
            rates = _frame_hit_rates(frame_lists, 0.30)
            frame_hit30 = (_pct(rates, 50), _pct(rates, 75), _pct(rates, 90))
        else:
            frame_hit30 = (float('nan'),) * 3
        result['splits'][key] = dict(
            n=n, hits30=hits30, p30=p30, hits35=hits35, p35=p35,
            wilson30=wilson_ci(hits30, n), wilson35=wilson_ci(hits35, n),
            med=_pct(d, 50) if n else float('nan'), p75=_pct(d, 75) if n else float('nan'),
            p90=_pct(d, 90) if n else float('nan'),
            boot=_cluster_bootstrap(frame_lists, boot, seed),
            frame_hit30=frame_hit30,
        )

    # 参考集冒烟（可选，不参与统计）
    if purple_json and purple_json.exists():
        ref = set(json.loads(purple_json.read_text(encoding='utf-8')))
        result['purple_ref'] = len(ref)
        result['purple_both'] = len(set(purple_ids) & ref)
        result['purple_only_vision'] = len(set(purple_ids) - ref)
    if car_json and car_json.exists():
        ref_car = {int(k): float(v) for k, v in json.loads(car_json.read_text(encoding='utf-8')).items()}
        errs = [abs(cx - ref_car[i]) for i, cx in rows_car if i in ref_car and i not in set(purple_ids)]
        if errs:
            a = np.asarray(errs)
            result['car_err'] = (len(a), float(np.median(a)), float(np.percentile(a, 90)), float(a.max()))
    return result


def _print_split(name: str, splits: dict, prefix: str, n_frames_nonpurple: int, n_frames_with: int) -> None:
    print('=== %s：非紫帧=%d 有锥帧=%d 锥数=%d ===' % (name, n_frames_nonpurple, n_frames_with, splits[prefix + '_abs']['n']))
    for label, key in (('绝对车道', prefix + '_abs'), ('相对偏移', prefix + '_rel')):
        s = splits[key]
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
    ap = argparse.ArgumentParser(description='25 马赫 M1 车道模型留出验收（0.3.9 现行口径，确定性重跑）')
    ap.add_argument('--frames-dir', default='m25frames', help='抽帧目录（按文件名排序；f_001.jpg 起）')
    ap.add_argument('--split', type=int, default=158, help='训练/留出切分：i < split 训练，i >= split 留出')
    ap.add_argument('--dt', type=float, default=0.5, help='假时钟每帧推进秒数（= 素材真实帧间隔，默认 0.5）')
    ap.add_argument('--min-holdout-cone-frames', type=int, default=30, help='M1 达标判定所需 holdout 最小带锥帧数（默认 30）')
    ap.add_argument('--boot', type=int, default=2000, help='整帧簇 bootstrap 次数（默认 2000）')
    ap.add_argument('--seed', type=int, default=42, help='bootstrap 随机种子（默认 42，结果确定）')
    ap.add_argument('--purple-json', default=None, help='可选：紫屏帧号参考 JSON（冒烟对照）')
    ap.add_argument('--car-json', default=None, help='可选：车锚 car_x 参考 JSON（冒烟对照）')
    args = ap.parse_args(argv)

    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        print('[M1验收] 抽帧目录不存在: %s' % frames_dir)
        return 2
    res = evaluate(frames_dir, args.split, args.dt, args.boot, args.seed,
                   Path(args.purple_json) if args.purple_json else None,
                   Path(args.car_json) if args.car_json else None)

    print('[M1验收] 口径=单实例+假时钟 %.1fs/帧+实测车锚闭环+绝对车道（确定性重跑，dt=%.2f）' % (args.dt, args.dt))
    print('[M1验收] 帧数=%d 紫屏=%d 非紫帧=%d anchor_ok=%d/%d（%.1f%%）' % (
        res['frames'], res['purple'], res['nonpurple'], res['anchor_ok'], res['nonpurple'],
        100.0 * res['anchor_ok'] / max(1, res['nonpurple'])))
    _print_split('train（训练）', res['splits'], 'train', res['nonpurple_frames']['train'], res['with_cones_frames']['train'])
    _print_split('holdout（留出）', res['splits'], 'hold', res['nonpurple_frames']['hold'], res['with_cones_frames']['hold'])

    if 'purple_ref' in res:
        print('[冒烟] 紫屏：参考 %d 帧，交集 %d，仅 vision %d' % (res['purple_ref'], res['purple_both'], res['purple_only_vision']))
    if 'car_err' in res:
        n, m, p90, mx = res['car_err']
        print('[冒烟] 车锚 vs car-json：n=%d 中位误差=%.4f p90=%.4f max=%.4f' % (n, m, p90, mx))

    hf = res['with_cones_frames']['hold']
    hs = res['splits']['hold_abs']
    print('[M1 样本门槛] holdout 带锥帧=%d（门槛 ≥%d）' % (hf, args.min_holdout_cone_frames))
    if hf < args.min_holdout_cone_frames:
        print('[M1 判定] 样本不足（%d < %d）→ 不得用于 M1 达标判定；需扩采 ≥%d 帧带锥的留出素材后重跑'
              % (hf, args.min_holdout_cone_frames, args.min_holdout_cone_frames))
        return 3
    verdict = '达标' if hs['p30'] >= PASS_TOL30 else '未达标'
    print('[M1 判定] 样本达标；holdout tol0.30=%.3f（门槛 ≥%.2f）→ %s；M3 %s'
          % (hs['p30'], PASS_TOL30, verdict, '可评估打开（仍需先做 M7 单向到位判定）' if verdict == '达标' else '保持默认关闭'))
    return 0


if __name__ == '__main__':
    sys.exit(main())