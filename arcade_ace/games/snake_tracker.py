"""蛇对蛇视觉观测门控（纯 Python，可独立单测）。

0.3.5：视觉帧是唯一权威状态，门控只做连续性校验（同格 / 相邻 1 格 / 沿当前朝向 +2 格接受）。

0.3.6 真机复盘（12-19 21:11 局）修三个致命点：
1. **失步即失明**：加速档 94ms/格、帧间隔 ~50ms → 一帧跨 1~2 格，偶尔 3 格；旧门控只认
   「相邻 1 格 / 沿当前朝向 +2 格」，一旦某帧跨 3 格或视觉朝向误报成 DOWN（蛇实际在 UP），
   整帧被拒 → 蛇头继续前进差距越来越大 → **永远失步**；硬同步要求「同一个矛盾目标连续
   0.22s」，蛇在移动、目标每帧都变 → 永远不触发。日志证据：9.14s 后 4.8 秒 `视觉=门控拒绝`
   （同步 38%），期间没有任何转向决策，蛇沿第 0 行一路撞到右墙。
   修复：①允许沿朝向最多 `MAX_STEP_CELLS=3` 格的前进（也允许沿视觉朝向）；②**连续 2 帧
   互相连续**（间距 ≤3 格）的视觉观测 → 立即硬同步（≈100ms 恢复，不再等 0.22s 同一目标）。
2. **朝向被视觉误报带偏**：同格观测里旧版直接采信视觉 direction，视觉把 UP 读成 DOWN 时
   `tracker.dir` 翻成 DOWN → 下一格不可进入判定（紧急转向）、+2 格接受全部算错。
   修复：**朝向以位移为准**——接受新格时用「旧头→新头」的位移方向定朝向；同格观测不再改朝向。
3. 其余：`phase(now)` 只用来「格末不发非紧急转向键」；`set_speed` 保相位分数。

对外接口：
    tracker.update(head, direction, body, now, cell_dt)  # 每帧喂视觉观测（门控）
    tracker.head / body / dir / phase(now) / synced / ready / trustworthy
"""

from __future__ import annotations

DIR_VEC: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
DIR_NAMES: tuple[str, ...] = ('up', 'right', 'down', 'left')
OPPOSITE: tuple[int, ...] = (2, 3, 0, 1)

RESYNC_CONFIRM_S = 0.22        # （兼容保留）同一个矛盾目标持续这么久 → 硬同步
RESYNC_CONFIRM_FRAMES = 2      # 连续这么多帧「互相连续」的视觉观测与门控不一致 → 立即硬同步
RESYNC_GAP_S = 0.45            # 两帧矛盾观测之间允许的最大间隔（超过即重新计数）
MAX_STEP_CELLS = 3             # 单帧蛇头最多前进格数（加速档 94ms/格 × 帧间隔 50~110ms 可能跨 3 格）
PHASE_SEND_MAX = 0.60          # 非紧急转向键的最晚相位：再晚发会落到下一格才生效

# 格周期两档默认值（12-19 真机实测：常速 170~215ms/格，按住 J 加速 86~100ms/格）。
# 两档必须分开估计：0.3.3 把两档样本混进同一个中位数窗口 → 加速关掉后估计仍停在 125ms
# （真值 ~200ms）→ 模型比真蛇快 1.5 倍、同步率塌到 10%、转向错位撞墙。
CELL_DT_SLOW_DEFAULT = 0.19
CELL_DT_FAST_DEFAULT = 0.09
# 0.3.7 C9：单格样本下限分档（真机 10.0s 局出现「缓172/快47」——快档被 47ms 的假样本污染成 2 倍速）：
#   常速档 ~170–215ms/格 → 低于 110ms 必是假头跳格/跨格残差；加速档 ~86–100ms/格 → 低于 65ms 必是污染。
CELL_SAMPLE_MIN_SLOW_S = 0.11
CELL_SAMPLE_MIN_FAST_S = 0.065
CELL_SAMPLE_MIN_S = CELL_SAMPLE_MIN_SLOW_S   # （兼容旧名）
CELL_SAMPLE_MAX_S = 0.60       # 单格样本合理上限（含开局起步迟滞/暂停）
# 快档估计相对常速的限幅（0.3.7 C9：旧上限 0.85 会把「真实快档比 0.85×slow 更快」的场景低估）
CELL_FAST_MIN_RATIO = 0.55
CELL_FAST_MAX_RATIO = 0.95

# 0.3.8 S1：同格观测冻结检测（真机 12-20 22:09 局：彩虹态白眼锁死在 (13,9) 1.93s，门控每帧都 synced，
# 导致「假头自锁」→ 一直在同格发补发转向）。同格同向持续超过 max(STALE_MIN_S, STALE_CELL_RATIO×cell_dt)
# 判 stale 并拒收；同格但方向变化给 1 帧转向宽限（不重置计时会把正常转向误判成冻结）。
STALE_MIN_S = 0.35
STALE_CELL_RATIO = 2.2

# 0.3.9 S9：头龄（距最近一次「蛇头换格被接受」的秒数）超过 max(STALL_MIN_S, STALL_CELL_RATIO×cell_dt)
# → 视为门控卡死/寻回（真机 12-21 09:09 局：最后 2.5s 门控停在 (6,3) 一个格都没推进，操作层却以为还同步）。
STALL_MIN_S = 0.6
STALL_CELL_RATIO = 3.0


def cell_period_sample(dist: int, dt: float, same_regime: bool, *,
                       synced: bool = True, fast: bool = False) -> float | None:
    """视觉蛇头变化 → 一个「格周期」样本；跳格 / 换档 / 门控未同步 / 异常时长一律不收（返回 None）。

    0.3.7 C9：只收 `dist==1` 且「前后帧门控都 synced」（调用方传入 synced）；下限分档：
    快档 dt≥65ms、常速档 dt≥110ms（快档 47ms 这种假样本直接拒收）。
    """
    if dist != 1 or not same_regime or not synced or dt <= 0:
        return None
    lo = CELL_SAMPLE_MIN_FAST_S if fast else CELL_SAMPLE_MIN_SLOW_S
    if not (lo <= dt <= CELL_SAMPLE_MAX_S):
        return None
    return dt


def select_cell_dt(slow: float, fast: float, boost_on: bool) -> float:
    """按当前加速档位取格周期估计：某档没有样本就用该档默认值，绝不拿另一档顶替。

    实测快档夹在 [0.55×slow, 0.95×slow]（默认值不受限幅影响）。
    """
    s = max(0.08, slow if slow > 0 else CELL_DT_SLOW_DEFAULT)
    if fast > 0:
        f = max(s * CELL_FAST_MIN_RATIO, min(fast, s * CELL_FAST_MAX_RATIO))
    else:
        f = CELL_DT_FAST_DEFAULT
    return f if boost_on else s


def _axis_dir(dr: int, dc: int) -> int | None:
    """位移的轴向方向（非零且只在一条轴上）；斜向/零位移返回 None。"""
    if dr == 0 and dc == 0:
        return None
    if dr == 0:
        return 1 if dc > 0 else 3
    if dc == 0:
        return 0 if dr < 0 else 2
    return None


class SnakeTracker:
    """视觉观测门控：只接受与当前蛇头连续一致的观测，拒绝跳格假头；连续不一致则快速硬同步。"""

    def __init__(self) -> None:
        self._head: tuple[int, int] | None = None
        self._dir: int = 0
        self._body: list[tuple[int, int]] = []
        self._t0: float = 0.0              # 接受「进入当前格」观测的时刻
        self._cell_dt: float = 0.10
        self._synced: bool = False
        self._rows: int = 0                # 棋盘行数（0=未知，不做边界拦截）
        self._cols: int = 0
        self._mismatch_target: tuple[int, int] | None = None
        self._mismatch_since: float = 0.0
        self._pending_head: tuple[int, int] | None = None   # 连续矛盾观测的最后一个位置
        self._pending_n: int = 0
        self._pending_at: float = 0.0
        self._last_update_had_head: bool = False
        self.steps: int = 0                # 接受过的格推进次数
        self.resyncs: int = 0              # 硬同步次数（诊断）
        self.rejects: int = 0              # 被拒绝的跳格观测次数（诊断）
        # 0.3.8 S1：同格冻结检测
        self._same_cell_since: float = 0.0  # 最近一次「接受新格」的时刻（同格计时起点）
        self._last_obs_dir: int | None = None
        self._stale: bool = False
        self.stale_rejects: int = 0        # 同格冻结拒收次数（诊断）
        self.stale_dir_grace: int = 0      # 方向变化宽限次数（诊断）
        # 0.3.9 S8：被 FOOD/POWER/SOLID 过滤掉的头（rejected_head）走同一 pending 机制
        self._rej_pending_head: tuple[int, int] | None = None
        self._rej_pending_n: int = 0
        self._rej_pending_at: float = 0.0
        self.rejected_resyncs: int = 0     # 被拒头连续 2 帧互相连续 → 硬同步次数（诊断）
        # 0.3.9 S9：头龄（最近一次蛇头换格被接受的时刻）
        self.last_step_at: float = 0.0

    # ------------------------------------------------------------ 状态
    def reset(self) -> None:
        self._head = None
        self._dir = 0
        self._body = []
        self._t0 = 0.0
        self._synced = False
        self._mismatch_target = None
        self._mismatch_since = 0.0
        self._pending_head = None
        self._pending_n = 0
        self._pending_at = 0.0
        self._last_update_had_head = False
        self.steps = 0
        self.resyncs = 0
        self.rejects = 0
        self._same_cell_since = 0.0
        self._last_obs_dir = None
        self._stale = False
        self.stale_rejects = 0
        self.stale_dir_grace = 0
        self._rej_pending_head = None
        self._rej_pending_n = 0
        self._rej_pending_at = 0.0
        self.rejected_resyncs = 0
        self.last_step_at = 0.0

    def set_bounds(self, rows: int, cols: int) -> None:
        self._rows = int(rows)
        self._cols = int(cols)

    def in_bounds(self, pos: tuple[int, int]) -> bool:
        if self._rows > 0 and not (0 <= pos[0] < self._rows):
            return False
        if self._cols > 0 and not (0 <= pos[1] < self._cols):
            return False
        return True

    @property
    def ready(self) -> bool:
        return self._head is not None

    @property
    def head(self) -> tuple[int, int] | None:
        return self._head

    @property
    def dir(self) -> int:
        return self._dir

    @property
    def body(self) -> list[tuple[int, int]]:
        return self._body

    @property
    def synced(self) -> bool:
        return self._synced

    @property
    def trustworthy(self) -> bool:
        """本帧观测与门控状态一致（synced）且本帧确实看到了蛇头。"""
        return self._synced and self._last_update_had_head

    @property
    def stale(self) -> bool:
        """0.3.8 S1：本帧是否因「同格同向冻结超时」被拒收（stale）。"""
        return self._stale

    def head_age(self, now: float) -> float:
        """0.3.9 S9：头龄 = 距最近一次「蛇头换格被接受」的秒数（未同步/尚无换格 → 0）。"""
        if self._head is None or self.last_step_at <= 0:
            return 0.0
        return max(0.0, float(now) - self.last_step_at)

    def stalled(self, now: float) -> bool:
        """0.3.9 S9：头龄 > max(STALL_MIN_S, STALL_CELL_RATIO×cell_dt) → 强制进寻回模式。"""
        if self._head is None or self.last_step_at <= 0:
            return False
        return (float(now) - self.last_step_at) > max(STALL_MIN_S, STALL_CELL_RATIO * self._cell_dt)

    @property
    def mismatch_target(self) -> tuple[int, int] | None:
        return self._mismatch_target

    def phase(self, now: float) -> float:
        """距「接受进入当前格」过去了多少格（0=刚进格，1=即将到边界）。仅用于格末发键护栏。"""
        if self._head is None:
            return 0.0
        return max(0.0, min(1.0, (now - self._t0) / max(0.04, self._cell_dt)))

    def set_speed(self, cell_dt: float, now: float) -> None:
        """加速开/关时换算相位时钟：保持当前相位比例（只影响 phase() 护栏，不推进行走）。"""
        frac = self.phase(now)
        self._cell_dt = max(0.04, float(cell_dt))
        self._t0 = now - frac * self._cell_dt

    # ------------------------------------------------------------ 观测门控
    def _is_forward(self, dr: int, dc: int, direction: int | None) -> bool:
        """位移是否等于「沿当前朝向或沿视觉朝向 1..MAX_STEP_CELLS 格」。"""
        dirs: list[int] = [self._dir]
        if direction is not None and 0 <= int(direction) < 4 and int(direction) != self._dir:
            dirs.append(int(direction))
        for d in dirs:
            vr, vc = DIR_VEC[d]
            for k in range(1, MAX_STEP_CELLS + 1):
                if (dr, dc) == (vr * k, vc * k):
                    return True
        return False

    def _clear_pending(self) -> None:
        self._pending_head = None
        self._pending_n = 0
        self._pending_at = 0.0

    def _clear_rej_pending(self) -> None:
        self._rej_pending_head = None
        self._rej_pending_n = 0
        self._rej_pending_at = 0.0

    def _update_rejected(self, rhead: tuple[int, int], direction: int | None,
                         body: list[tuple[int, int]] | None, now: float) -> bool:
        """0.3.9 S8：被 FOOD/POWER/SOLID 过滤掉的「被拒头」也走 pending 机制。

        与正常矛盾观测同一判据：连续 RESYNC_CONFIRM_FRAMES 帧互相连续（曼哈顿 ≤MAX_STEP_CELLS、
        间隔 ≤RESYNC_GAP_S）→ 硬同步。单帧闪现（食物高光/敌蛇白眼）凑不出连续两帧 → 不会误同步；
        同格自锁（被拒头 == 门控当前格）直接清零，避免 FOOD 格假头把自己锁死。
        """
        if not self.in_bounds(rhead):
            self._clear_rej_pending()
            return False
        if self._head is not None and rhead == self._head:
            self._clear_rej_pending()
            return False
        step = (abs(rhead[0] - self._rej_pending_head[0]) + abs(rhead[1] - self._rej_pending_head[1])
                if self._rej_pending_head is not None else 0)
        # 「互相连续」必须是真的在走（1..MAX_STEP_CELLS 格）：原地重复的静态假头（食物高光/定格敌蛇）不算
        consecutive = (self._rej_pending_head is not None
                       and 1 <= step <= MAX_STEP_CELLS
                       and (now - self._rej_pending_at) <= RESYNC_GAP_S)
        self._rej_pending_n = (self._rej_pending_n + 1) if consecutive else 1
        prev_pending = self._rej_pending_head if consecutive else None
        self._rej_pending_head = rhead
        self._rej_pending_at = now
        if self._rej_pending_n >= RESYNC_CONFIRM_FRAMES:
            # 被拒头的视觉蛇身多半只有 [头]（头格不是橙色）→ 用旧蛇身把新头接上去，别把长度塌成 1
            use_body = body
            if (not use_body or len(use_body) < 2) and self._body:
                use_body = [rhead] + [c for c in self._body if c != rhead][: max(0, len(self._body) - 1)]
            self._accept(rhead, direction, use_body, now, prefer_vision=True, pending_prev=prev_pending)
            self.resyncs += 1
            self.rejected_resyncs += 1
            self._last_update_had_head = True
            self._synced = True
            self._mismatch_target = None
            self._clear_pending()
            self._clear_rej_pending()
            return True
        self.rejects += 1
        return False

    def update(self, head: tuple[int, int] | None, direction: int | None,
               body: list[tuple[int, int]] | None, now: float, cell_dt: float,
               in_play: bool = True, rejected_head: tuple[int, int] | None = None) -> bool:
        """喂一帧视觉观测；返回本帧观测是否与门控状态一致（synced）。

        0.3.8 S1：新增 `in_play`（只在比赛进行中才累计 stale；暂停/倒计时/结算帧不计）与
        「同格同向持续超阈值 → stale 拒收」；同格但方向变化给 1 帧宽限。
        0.3.9 S8：新增 `rejected_head`——被 FOOD/POWER/SOLID 标签过滤掉的原始视觉头；head 为 None 时
        也走同一 pending 机制（连续 2 帧互相连续 → 硬同步）。
        """
        self._cell_dt = max(0.04, float(cell_dt or 0.10))
        self._stale = False
        if head is None:
            self._last_update_had_head = False
            self._synced = False
            if rejected_head is not None and in_play:
                return self._update_rejected(rejected_head, direction, body, now)
            self._clear_rej_pending()
            return False
        self._clear_rej_pending()
        self._last_update_had_head = True
        if not self.in_bounds(head):
            self._synced = False
            self.rejects += 1
            return False
        if self._head is None:
            self._accept(head, direction, body, now, prefer_vision=True)
            return True
        dr = head[0] - self._head[0]
        dc = head[1] - self._head[1]
        if dr == 0 and dc == 0:
            # 同格：一致。朝向**不**跟视觉改（0.3.6：朝向以位移为准，防视觉把 UP 读成 DOWN）
            if in_play:
                obs_dir = int(direction) if direction is not None and 0 <= int(direction) < 4 else None
                if (obs_dir is not None and self._last_obs_dir is not None
                        and obs_dir != self._last_obs_dir):
                    # 0.3.8 S1：同格但方向变了 → 给 1 帧转向宽限（重置同格计时，不算冻结）
                    self._same_cell_since = now
                    self.stale_dir_grace += 1
                if obs_dir is not None:
                    self._last_obs_dir = obs_dir
                limit = max(STALE_MIN_S, STALE_CELL_RATIO * self._cell_dt)
                if self._same_cell_since > 0 and (now - self._same_cell_since) > limit:
                    # 0.3.8 S1：同格同向冻结超时（真机 1.93s 假头自锁）→ 拒收，交给视觉兜底/重同步
                    self._synced = False
                    self._stale = True
                    self.rejects += 1
                    self.stale_rejects += 1
                    return False
            else:
                # 0.3.8 S1：暂停/倒计时/结算帧（in_play=False）不累计冻结计时——计时起点随帧顺延，
                # 否则暂停 1s 回来第一帧就会因「墙钟超时」被误判 stale。
                self._same_cell_since = now
            self._synced = True
            self._mismatch_target = None
            self._clear_pending()
            if body:
                self._body = list(body)
            return True
        if self._is_forward(dr, dc, direction):
            self._accept(head, direction, body, now)
            self.steps += 1
            self._synced = True
            self._mismatch_target = None
            self._clear_pending()
            return True
        # ---- 与门控不一致：可能是假头，也可能是门控自己过时（一帧跨 3 格 / 朝向误报）----
        # 1) 兼容旧规则：同一个矛盾目标连续出现 RESYNC_CONFIRM_S → 硬同步
        if self._mismatch_target == head:
            timed = (now - self._mismatch_since) >= RESYNC_CONFIRM_S
        else:
            self._mismatch_target = head
            self._mismatch_since = now
            timed = False
        # 2) 0.3.6：连续 RESYNC_CONFIRM_FRAMES 帧「互相连续」的视觉观测 → 立即硬同步
        #    （假头通常是单帧闪现；蛇在移动时若门控真的落后了，两帧视觉是连贯前进的）
        consecutive = (self._pending_head is not None
                       and abs(head[0] - self._pending_head[0]) + abs(head[1] - self._pending_head[1])
                       <= MAX_STEP_CELLS
                       and (now - self._pending_at) <= RESYNC_GAP_S)
        self._pending_n = (self._pending_n + 1) if consecutive else 1
        prev_pending = self._pending_head if consecutive else None
        self._pending_head = head
        self._pending_at = now
        if timed or self._pending_n >= RESYNC_CONFIRM_FRAMES:
            self._accept(head, direction, body, now, prefer_vision=True, pending_prev=prev_pending)
            self.resyncs += 1
            self._synced = True
            self._mismatch_target = None
            self._clear_pending()
            return True
        self._synced = False
        self.rejects += 1
        return False

    def _accept(self, head: tuple[int, int], direction: int | None,
                body: list[tuple[int, int]] | None, now: float,
                prefer_vision: bool = False,
                pending_prev: tuple[int, int] | None = None) -> None:
        """接受新蛇头。朝向**以位移为准**：正常接受用「旧头→新头」位移方向；硬同步时依次用
        「上一帧被拒目标→本帧」位移、视觉朝向、旧头位移兜底（视觉朝向只作最后的兜底）。"""
        vis_dir: int | None = (int(direction) if direction is not None and 0 <= int(direction) < 4 else None)
        motion_prev: int | None = None
        if self._head is not None:
            motion_prev = _axis_dir(head[0] - self._head[0], head[1] - self._head[1])
        pending_motion: int | None = None
        if pending_prev is not None and pending_prev != head:
            pending_motion = _axis_dir(head[0] - pending_prev[0], head[1] - pending_prev[1])
        if prefer_vision:
            if pending_motion is not None:
                self._dir = pending_motion
            elif vis_dir is not None:
                self._dir = vis_dir
            elif motion_prev is not None:
                self._dir = motion_prev
        elif motion_prev is not None:
            self._dir = motion_prev
        elif vis_dir is not None:
            self._dir = vis_dir
        self._head = head
        self._body = list(body) if body else [head]
        self._t0 = now
        self._same_cell_since = now
        self._last_obs_dir = vis_dir
        self._stale = False
        self._synced = True
        self.last_step_at = now        # 0.3.9 S9：头龄计时起点（同格接受不刷新）