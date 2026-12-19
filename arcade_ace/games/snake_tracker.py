"""蛇对蛇视觉观测门控（纯 Python，可独立单测）。

0.3.5 重写（12-19 19:43 / 19:55 两局真机复盘）：
- 旧版把「按格周期推进的运动模型」当真值、视觉只做校正。格周期一旦估错（缓档样本被污染成
  63ms、加速档与常速档混采），模型蛇头就会比真蛇超前/滞后 2~4 格；之后所有「紧急转向」都被
  trustworthy 门禁挡掉 → 蛇头朝墙直走 → 撞墙（两局都是这样死的）。
- 新版：**视觉帧是唯一权威状态**，门控只做连续性校验：
    * 同格 / 相邻 1 格 / 沿当前朝向 +2 格（丢了一帧）→ 接受（synced=True）
    * 其它（食物/敌蛇白眼误认成假头造成的跳格）→ 拒绝（synced=False），不参与转向决策
    * 同一个矛盾目标连续出现 RESYNC_CONFIRM_S 秒 → 认定视觉是对的，硬同步
- phase(now) 只用来「格末不发非紧急转向键」（发晚了会落到下一格才生效，可能转进障碍），
  不再用它推进行走位置。

对外接口：
    tracker.update(head, direction, body, now, cell_dt)  # 每帧喂视觉观测（门控）
    tracker.head / body / dir / phase(now) / synced / ready / trustworthy
"""

from __future__ import annotations

DIR_VEC: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
DIR_NAMES: tuple[str, ...] = ('up', 'right', 'down', 'left')
OPPOSITE: tuple[int, ...] = (2, 3, 0, 1)

RESYNC_CONFIRM_S = 0.22        # 矛盾目标连续出现这么久 → 硬同步到视觉（与帧率无关）
PHASE_SEND_MAX = 0.60          # 非紧急转向键的最晚相位：再晚发会落到下一格才生效

# 格周期两档默认值（12-19 真机实测：常速 170~215ms/格，按住 J 加速 86~100ms/格）。
# 两档必须分开估计：0.3.3 把两档样本混进同一个中位数窗口 → 加速关掉后估计仍停在 125ms
# （真值 ~200ms）→ 模型比真蛇快 1.5 倍、同步率塌到 10%、转向错位撞墙。
CELL_DT_SLOW_DEFAULT = 0.19
CELL_DT_FAST_DEFAULT = 0.09
CELL_SAMPLE_MIN_S = 0.04       # 单格样本合理下限（帧间隔 55ms，再小必是假头跳格）
CELL_SAMPLE_MAX_S = 0.60       # 单格样本合理上限（含开局起步迟滞/暂停）


def cell_period_sample(dist: int, dt: float, same_regime: bool) -> float | None:
    """视觉蛇头变化 → 一个「格周期」样本；跳格 / 换档 / 异常时长一律不收（返回 None）。"""
    if dist != 1 or not same_regime or dt <= 0:
        return None
    if not (CELL_SAMPLE_MIN_S <= dt <= CELL_SAMPLE_MAX_S):
        return None
    return dt


def select_cell_dt(slow: float, fast: float, boost_on: bool) -> float:
    """按当前加速档位取格周期估计：某档没有样本就用该档默认值，绝不拿另一档顶替。"""
    s = max(0.08, slow if slow > 0 else CELL_DT_SLOW_DEFAULT)
    f = fast if fast > 0 else CELL_DT_FAST_DEFAULT
    f = max(0.05, min(f, s * 0.85))
    return f if boost_on else s


class SnakeTracker:
    """视觉观测门控：只接受与当前蛇头连续一致的观测，拒绝跳格假头。"""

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
        self._last_update_had_head: bool = False
        self.steps: int = 0                # 接受过的格推进次数
        self.resyncs: int = 0              # 硬同步次数（诊断）
        self.rejects: int = 0              # 被拒绝的跳格观测次数（诊断）

    # ------------------------------------------------------------ 状态
    def reset(self) -> None:
        self._head = None
        self._dir = 0
        self._body = []
        self._t0 = 0.0
        self._synced = False
        self._mismatch_target = None
        self._mismatch_since = 0.0
        self._last_update_had_head = False
        self.steps = 0
        self.resyncs = 0
        self.rejects = 0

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
    def update(self, head: tuple[int, int] | None, direction: int | None,
               body: list[tuple[int, int]] | None, now: float, cell_dt: float) -> bool:
        """喂一帧视觉观测；返回本帧观测是否与门控状态一致（synced）。"""
        self._cell_dt = max(0.04, float(cell_dt or 0.10))
        if head is None:
            self._last_update_had_head = False
            self._synced = False
            return False
        self._last_update_had_head = True
        if not self.in_bounds(head):
            self._synced = False
            self.rejects += 1
            return False
        if self._head is None:
            self._accept(head, direction, body, now)
            return True
        dh = abs(head[0] - self._head[0]) + abs(head[1] - self._head[1])
        if dh == 0:
            # 同格：一致（朝向以视觉为准，例如刚转完向的一帧眼睛已经朝新方向）
            self._synced = True
            self._mismatch_target = None
            if direction is not None and 0 <= int(direction) < 4:
                self._dir = int(direction)
            if body:
                self._body = list(body)
            return True
        ok = False
        if dh == 1:
            ok = True
        elif dh == 2:
            dr, dc = DIR_VEC[self._dir]
            ok = (self._head[0] + 2 * dr, self._head[1] + 2 * dc) == head
        if ok:
            self._accept(head, direction, body, now)
            self.steps += 1
            self._synced = True
            self._mismatch_target = None
            return True
        # 矛盾（跳格假头）：拒绝；同一目标连续出现 RESYNC_CONFIRM_S 才硬同步
        if self._mismatch_target == head:
            if now - self._mismatch_since >= RESYNC_CONFIRM_S:
                self._accept(head, direction, body, now)
                self.resyncs += 1
                self._synced = True
                self._mismatch_target = None
                return True
        else:
            self._mismatch_target = head
            self._mismatch_since = now
        self._synced = False
        self.rejects += 1
        return False

    def _accept(self, head: tuple[int, int], direction: int | None,
                body: list[tuple[int, int]] | None, now: float) -> None:
        if direction is not None and 0 <= int(direction) < 4:
            self._dir = int(direction)
        elif self._head is not None:
            delta = (head[0] - self._head[0], head[1] - self._head[1])
            if delta in DIR_VEC:
                self._dir = DIR_VEC.index(delta)
        self._head = head
        self._body = list(body) if body else [head]
        self._t0 = now
        self._synced = True