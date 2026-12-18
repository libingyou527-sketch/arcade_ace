"""蛇对蛇运动模型跟踪器（纯 Python，可独立单测）。

为什么需要它：
- 16~20fps 取帧 + 每格约 100ms，意味着每格只有 1~2 帧；蛇头格稍有误识别（食物/敌蛇/彩虹身体
  被当成蛇头）就会让「转向决策」作用在错误的格子上，轻则吃不到球，重则把蛇转进自己身体。
- 但小游戏的移动是确定的：每个格周期沿当前朝向前进 1 格，转向在下一个格边界生效。
  所以用「时间驱动的运动模型」做真值，视觉只用于校正，比逐帧信任视觉稳得多。

对外接口：
    tracker.update(head, direction, body, now, cell_dt)  # 每帧喂视觉观测
    tracker.head / body / dir / phase(now)              # 读模型状态
    tracker.can_turn(now) / tracker.commit_turn(dir)    # 转向节流与记账
"""

from __future__ import annotations

DIR_VEC: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
DIR_NAMES: tuple[str, ...] = ('up', 'right', 'down', 'left')
OPPOSITE: tuple[int, ...] = (2, 3, 0, 1)

PHASE_TURN_MIN = 0.30          # 允许发转向的相位下限（0=刚进格，1=即将出格）
# 上限：太晚发的键会被算到下一格（真机 15.38s 相位 0.87 才发 RIGHT，撞底墙）。提前到 0.82：
# 视觉 t0 一般滞后半帧，模型相位偏小；再晚就只剩几十毫秒，50ms 按住发键根本来不及在边界前落地。
PHASE_TURN_MAX = 0.82
RESYNC_MISMATCH_FRAMES = 4     # 视觉连续对不上这么多帧才硬同步（防食物/敌蛇误识别带偏）
MAX_ADVANCE_PER_UPDATE = 3     # 单次更新最多推进的格数（防卡顿后跳一大截）
TRAIL_LEN = 12                 # 记住模型最近走过的格：视觉滞后在这些格上时绝不回滚


class SnakeTracker:
    """时间驱动的蛇身模型：按格周期推进，用视觉观测做校正。"""

    def __init__(self) -> None:
        self._head: tuple[int, int] | None = None
        self._dir: int = 0
        self._body: list[tuple[int, int]] = []
        self._t0: float = 0.0            # 进入当前格的时刻
        self._cell_dt: float = 0.10
        self._pending: int | None = None  # 已发但尚未在格边界生效的转向
        self._mismatch: int = 0
        self._synced: bool = True
        self._rows: int = 0               # 棋盘行数（0=未知，不做边界拦截）
        self._cols: int = 0
        # 最近走过的蛇头格（含当前格，新→旧）：视觉帧滞后时蛇头还停在这些格上，
        # 旧版 _resync 会把它当「真相」把模型倒回上一格并清掉 pending，
        # 真机 14.81s 就是这样倒回 (23,0) 朝 LEFT 后又发 UP，实际蛇已朝 DOWN 于 15s 撞底墙。
        self._trail: list[tuple[int, int]] = []
        self._blocked_frames: int = 0     # 模型顶在盘边（下一格出界）后累计的帧数

    # ------------------------------------------------------------ 状态
    def reset(self) -> None:
        self._head = None
        self._dir = 0
        self._body = []
        self._t0 = 0.0
        self._pending = None
        self._mismatch = 0
        self._synced = True
        self._trail = []
        self._blocked_frames = 0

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
        return list(self._body)

    @property
    def synced(self) -> bool:
        return self._synced

    @property
    def pending(self) -> int | None:
        return self._pending

    def set_bounds(self, rows: int, cols: int) -> None:
        """告诉模型棋盘尺寸：模型绝不允许走到盘外（否则蛇头会出现在 (-1,c)，决策带着负索引乱跑）。"""
        self._rows = int(rows or 0)
        self._cols = int(cols or 0)

    def phase(self, now: float) -> float:
        """当前格内的前进相位：0 刚进格，1 即将出格。"""
        if self._cell_dt <= 0:
            return 0.0
        return max(0.0, min(1.0, (now - self._t0) / self._cell_dt))

    # ------------------------------------------------------------ 观测更新
    def update(self, head: tuple[int, int] | None, direction: int,
               body: list[tuple[int, int]] | None, now: float, cell_dt: float) -> None:
        if head is None:
            return
        dt = float(cell_dt) if cell_dt else 0.10
        self._cell_dt = max(0.055, min(0.30, dt))
        if self._head is None:
            self._init(head, direction, body, now)
            return

        # 1) 时间推进：每过一个格周期前进 1 格，pending 转向在格边界生效
        guard = 0
        blocked = False
        while (now - self._t0) >= self._cell_dt and guard < MAX_ADVANCE_PER_UPDATE:
            if not self._advance_one():
                # 已经顶到盘边：不再推进，时钟对齐到当前，交给紧急转向/视觉纠正
                self._t0 = now
                self._mismatch += 1
                blocked = True
                break
            self._t0 += self._cell_dt
            guard += 1
        if (now - self._t0) > self._cell_dt * 3:
            # 明显卡顿/暂停：把时钟拉回当前，避免下一帧连跳多格
            self._t0 = now
        if blocked:
            self._synced = False
            self._blocked_frames += 1
            # 模型说自己顶在墙边，但视觉给出了另一个（不在身后轨迹里的）蛇头：
            # 说明模型多走了一格 / 没跟上转向，连续几帧都是这样才硬同步
            if (head != self._head and head not in self._trail and self._steps_ahead(head) is None
                    and self._blocked_frames >= RESYNC_MISMATCH_FRAMES):
                self._resync(head, direction, body, now)
            return
        self._blocked_frames = 0

        # 2) 视觉校正
        if head == self._head:
            self._mismatch = 0
            self._synced = True
            return
        if head in self._trail:
            # 视觉滞后：蛇头还停在模型刚走过的格子上（模型已前进 1 格以上）。
            # 绝不能回滚——回滚会把刚发的 pending 一起清掉，下一帧就会对着旧朝向发反向键。
            self._mismatch = 0
            self._synced = False
            return
        steps = self._steps_ahead(head)
        if steps is not None and 1 <= steps <= 2:
            if self._pending is not None and self._pending != self._dir:
                # 视觉显示蛇还沿「旧方向」多走了一格：说明这次转向在游戏里还没生效（发键偏晚）。
                # 这一格按旧方向补上，pending 继续保留到下一次格边界生效，别把转向吞掉。
                for _ in range(steps):
                    if not self._advance_one(apply_pending=False):
                        break
            else:
                for _ in range(steps):
                    if not self._advance_one():
                        break
            self._t0 = now
            self._mismatch = 0
            self._synced = True
            return

        # 3) 视觉与模型矛盾（多半是蛇头识别跑到食物/敌蛇上）：不采纳，继续按模型推进
        self._mismatch += 1
        self._synced = False
        if self._mismatch >= RESYNC_MISMATCH_FRAMES:
            self._resync(head, direction, body, now)

    def _init(self, head: tuple[int, int], direction: int,
              body: list[tuple[int, int]] | None, now: float) -> None:
        self._head = head
        self._dir = int(direction) % 4
        self._body = list(body) if body else [head]
        self._t0 = now
        self._pending = None
        self._mismatch = 0
        self._synced = True
        self._trail = [head]
        self._blocked_frames = 0

    def _resync(self, head: tuple[int, int], direction: int,
                body: list[tuple[int, int]] | None, now: float) -> None:
        self._head = head
        self._dir = int(direction) % 4
        if body:
            # 只收盘内、且长度不超过「上一帧 +1」的身体（视觉把敌蛇/彩块吞进来时能兜住）
            clean = [(r, c) for (r, c) in body
                     if self._rows <= 0 or self._cols <= 0
                     or (0 <= r < self._rows and 0 <= c < self._cols)]
            limit = len(self._body) + 1 if self._body else len(clean)
            self._body = clean[:max(1, limit)]
        else:
            self._body = [head]
        self._t0 = now
        self._pending = None
        self._mismatch = 0
        self._synced = True
        self._trail = [head]
        self._blocked_frames = 0

    def _steps_ahead(self, head: tuple[int, int]) -> int | None:
        """视觉蛇头是否正好在模型朝向的前 1~2 格。"""
        if self._head is None:
            return None
        dr, dc = DIR_VEC[self._dir]
        for k in (1, 2):
            if head == (self._head[0] + dr * k, self._head[1] + dc * k):
                return k
        return None

    def _advance_one(self, apply_pending: bool = True) -> bool:
        if self._head is None:
            return False
        if apply_pending and self._pending is not None:
            self._dir = self._pending
            self._pending = None
        dr, dc = DIR_VEC[self._dir]
        new_head = (self._head[0] + dr, self._head[1] + dc)
        if self._rows > 0 and self._cols > 0:
            if not (0 <= new_head[0] < self._rows and 0 <= new_head[1] < self._cols):
                # 撞墙：真机里这一下就是「蛇头顶到最上面那行还在 UP」的原因，直接拒绝推演
                if apply_pending:
                    self._pending = None
                return False
        self._head = new_head
        self._trail.insert(0, new_head)
        if len(self._trail) > TRAIL_LEN:
            del self._trail[TRAIL_LEN:]
        if self._body:
            self._body = [new_head] + self._body[:-1]
        else:
            self._body = [new_head]
        return True

    # ------------------------------------------------------------ 转向
    def can_turn(self, now: float) -> bool:
        """本格是否允许再发一次转向：pending 未生效前一律不重复发。"""
        if self._head is None or self._pending is not None:
            return False
        phase = self.phase(now)
        return PHASE_TURN_MIN <= phase <= PHASE_TURN_MAX

    def commit_turn(self, direction: int) -> None:
        """记账：转向会在下一个格边界生效（一个格只允许一次）。"""
        self._pending = int(direction) % 4

    def projected_dir(self) -> int:
        """下一格生效后的朝向（用于日志/预测）。"""
        return self._pending if self._pending is not None else self._dir