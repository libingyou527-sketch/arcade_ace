"""蛇对蛇策略算法（纯 Python，无任何第三方/主程序依赖，可独立单测）。

输入为视觉层给出的 SnakeState（网格 + 玩家蛇身 + 方向），输出 SnakeAction（转向指令 + 是否按住加速）。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import IntEnum
import time


class Cell(IntEnum):
    """棋盘单元格类别。"""

    EMPTY = 0
    PLAYER = 1
    SOLID = 2   # 其他蛇 / 刺球 / 砖块 / 石头 等一切不可进入的占据
    FOOD = 3    # 魔豆 / 钻石（得分 & 增长）
    POWER = 4   # 加速方块 / 无敌 / 炸弹 / 减速等道具


class Dir(IntEnum):
    """方向（行、列增量）。"""

    UP = 0
    RIGHT = 1
    DOWN = 2
    LEFT = 3


DIR_VEC: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
OPPOSITE: tuple[int, ...] = (Dir.DOWN, Dir.LEFT, Dir.UP, Dir.RIGHT)  # type: ignore[assignment]
DIR_NAMES: tuple[str, ...] = ('up', 'right', 'down', 'left')

# 便捷整数常量（供视觉层与测试直接使用）
CELL_EMPTY: int = int(Cell.EMPTY)
CELL_PLAYER: int = int(Cell.PLAYER)
CELL_SOLID: int = int(Cell.SOLID)
CELL_FOOD: int = int(Cell.FOOD)
CELL_POWER: int = int(Cell.POWER)

PROFILES: tuple[str, ...] = (
    'balanced',
    'high_score',
    'boost_marathon',
    'short_life',
    'crash_wall',
    'crash_enemy',
)

# 加速策略（0.3.2 真机复盘：10s 内 19 次 ON/17 次 OFF，最短只开 49ms；加速时每格 86ms，
# 而一帧就要 57ms → 每格 1.5 帧，转向窗口装不下 → 漏转/提前转/吃不到球）。
BOOST_RAY_STEPS = 6            # 加速前要求前方净空 6 格：只在长直道加速，弯道保持慢速
BOOST_ON_CONFIRM_S = 0.10      # 连续满足这么久（≈2 帧）才开启，消灭 1 帧抖动
BOOST_MIN_HOLD_S = 0.45        # 开启后至少保持这么久（≈8 帧@17fps），不做 50ms 碎片开关

# 追球防死盯：同一目标连续这么多帧（≈1.4s@17fps）蛇头到它的最短路距离都没变小 → 放弃冷却
TARGET_STALL_CALLS = 24
TARGET_AVOID_CALLS = 50

# 0.3.9 S18「晚一格转向」陷阱罚分：本格发出的转向可能晚 1 格才生效（真机 12-21 17:44 局 40.45s：
# 在 (7,25) 朝下时发 LEFT 想拐向 (7,24) 金豆，按键晚了一格 → 实际在 (8,25) 才左转进 (8,24)，
# 该格洪泛只剩 2 格（< 身长 11）→ 唯一合法走法钻中心洞 → 四邻皆自身 → 约 1s 后自撞 59000 分收场）。
# 直行这一格本身安全（不撞/不憋死）时，若「直行 1 格后再转向」会拐进 space < length 的口袋，
# 就给该转向扣上与直接进死口袋同量级的罚分，逼它先直行、下一格再重新决策。
LATE_TURN_TRAP_BASE_PENALTY = 140.0
LATE_TURN_TRAP_PER_CELL = 10.0
# 0.3.9 S31 shadow（只记录不决策）：6a 长度≥20 尾部可达性；6b 加速建议状态迟滞
TAIL_SHADOW_MIN_LEN = 20
TAIL_SHADOW_SPACE_FACTOR = 1.5
SHADOW_BOOST_MIN_ON_S = 0.20
SHADOW_BOOST_MIN_OFF_S = 0.15
# 0.3.10 S35（12-22 13:46 局撞敌蛇复盘）：存活优先于吃豆。
# 根因：食物 (4,15) 紧贴敌蛇（solid_near 4,16/4,17），目标分把蛇头一路拉过去；UP 格 (4,18)
# 与敌蛇身体对角相邻只扣 0.75，压不住追豆分 → 主动拐进敌蛇身体。改为：
# ① 任何 SOLID（含数帧前见过的 SOLID 记忆，防敌蛇移动/漏检瞬间）视为危险源，目标在危险源 2 格内直接弃目标；
# ② 候选格邻接 SOLID 重罚（对角也算），离 SOLID 1~2 格再扣；敌蛇头预测格重罚；
# ③ 3 格内有 SOLID / 4 格内有敌蛇头 → 进入 survival 模式：关闭加速、不追目标、优先开阔且远离危险。
ENEMY_RISK_RADIUS = 3
SOLID_MEMORY_S = 0.20
TARGET_SOLID_AVOID = 2
TARGET_HEAD_AVOID = 1
SOLID_ADJ_PENALTY = 160.0
SOLID_NEAR2_PENALTY = 10.0
ENEMY_CELL_PENALTY = 620.0
ENEMY_NEAR_PENALTY = 90.0


@dataclass
class SnakeState:
    """一帧蛇对蛇棋盘的抽象状态。"""

    rows: int
    cols: int
    grid: list[list[int]]
    player_body: list[tuple[int, int]] = field(default_factory=list)  # 蛇头在前
    direction: int = int(Dir.RIGHT)
    invincible: bool = False
    length: int = 0
    frame_id: int = 0
    # 连续蛇头坐标（x=列, y=行，格子中心为整数）；视觉层由白色眼睛还原，供操作层判断转向时机
    head_pos: tuple[float, float] | None = None
    # 可选：敌方蛇头 (row, col, dir[-1 表示未知])；视觉/上层能提供时用于预判拦截与撞头危险
    enemy_heads: list[tuple[int, int, int]] = field(default_factory=list)
    # 速度信息（秒；0=未知，离线单测/首帧）：格周期估计与实时帧间隔 EMA，加速门禁/迟滞用
    cell_dt: float = 0.0
    frame_dt: float = 0.0
    # 0.3.8 S5：蛇身链是否可信（彩虹态 trace 断链时置 False，不再用 _dead_reckon 拼散点）；
    # 0.3.8 S3：彩虹无敌态时限不确定（硬超时 / 蛇头同格不动）→ True，操作层此时不发转向。
    body_reliable: bool = True
    inv_uncertain: bool = False

    def __post_init__(self) -> None:
        if self.length <= 0:
            self.length = max(1, len(self.player_body))


@dataclass
class SnakeAction:
    """策略输出：turn_to 为 None 表示保持当前方向；boost 表示是否按住加速键。"""

    turn_to: int | None = None
    boost: bool = False
    target: tuple[int, int] | None = None
    reason: str = ''
    # 0.3.9 S31 shadow：仅记录，不参与决策
    boost_shadow: bool | None = None
    tail_shadow_risk: bool | None = None


def _in_bounds(rows: int, cols: int, r: int, c: int) -> bool:
    return 0 <= r < rows and 0 <= c < cols


def _passable(cell: int) -> bool:
    return cell in (int(Cell.EMPTY), int(Cell.FOOD), int(Cell.POWER))


def next_cell_blocked(state: SnakeState, direction: int) -> bool:
    """沿 direction 的下一格是否「不可进入」：出界 / 障碍 / 自己身体（尾巴即将腾出的格除外）。

    操作层用它判定「紧急转向」：下一格就是墙或身子时不能再等相位窗口，必须立刻发键并重复发直到生效。
    """
    if not state.player_body:
        return False
    rows, cols = state.rows, state.cols
    hr, hc = state.player_body[0]
    dr, dc = DIR_VEC[int(direction)]
    nr, nc = hr + dr, hc + dc
    if not (0 <= nr < rows and 0 <= nc < cols):
        return True
    # 硬护栏（0.3.5）：出界 / 障碍（敌蛇身体等 SOLID）/ 自己身体 一律不可进入——
    # 哪怕视觉误判成「无敌彩虹态」也不放行：真机 19:55 局 9.79s 误进无敌态后冲着 SOLID 去就是死因之一
    cell = int(state.grid[nr][nc])
    if cell == int(Cell.SOLID):
        return True
    if cell == int(Cell.PLAYER):
        if len(state.player_body) > 2 and (nr, nc) == state.player_body[-1]:
            return False      # 尾巴这一拍会腾出来
        return True
    return False


def lookahead_blocked(state: SnakeState, direction: int, steps: int = 2) -> bool:
    """沿 direction 前方 1..steps 格内是否会出现「不可进入」格（出界 / 障碍 / 自己身体，尾格除外）。

    0.3.6：撞墙反应慢的根因之一是「只看下一格」——贴到最后一格才急转，按键延迟 1 格就撞墙。
    提前 2 格预警（还没贴墙就把转向发出去），给按键生效留出 1~2 格缓冲。
    """
    if not state.player_body:
        return False
    rows, cols = state.rows, state.cols
    body = state.player_body
    hr, hc = body[0]
    dr, dc = DIR_VEC[int(direction)]
    tail = body[-1]
    n = len(body)
    for k in range(1, max(1, int(steps)) + 1):
        r, c = hr + dr * k, hc + dc * k
        if not (0 <= r < rows and 0 <= c < cols):
            return True
        cell = int(state.grid[r][c])
        if cell == int(Cell.SOLID):
            return True
        if cell == int(Cell.PLAYER):
            if n > 2 and k == 1 and (r, c) == tail:
                continue      # 尾巴这一拍会腾出来
            return True
    return False


def safety_cell_blocked(state: SnakeState, direction: int,
                        extra_blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] | None = None) -> bool:
    """失步兜底用的硬判定（0.3.7 C7）：下一格是 越界/墙 / SOLID / 己身 / `extra_blocked`（如 tracked body）。

    与 next_cell_blocked 同口径：**尾格在 len(body)>2（这一拍会腾出）时放行**（0.3.9 S22）；
    并且可把「门控 tracked body ∪ 本帧 vision body」都算作不可进入 —— 0.3.6 撞自己就是因为
    只看 grid（vision body）时，撞上的身体格在 grid 里是 EMPTY。
    """
    if not state.player_body:
        return False
    rows, cols = state.rows, state.cols
    hr, hc = state.player_body[0]
    dr, dc = DIR_VEC[int(direction)]
    nr, nc = hr + dr, hc + dc
    if not (0 <= nr < rows and 0 <= nc < cols):
        return True
    if extra_blocked and (nr, nc) in extra_blocked:
        return True
    cell = int(state.grid[nr][nc])
    if cell == int(Cell.PLAYER):
        # 0.3.9 S22：与 next_cell_blocked / lookahead_blocked 同口径 —— 尾巴这一拍会腾出的格放行。
        # 12-21 19:25 局 47.36s：前方 RIGHT 是尾格 (17,23)，旧版一刀切当堵死 → 强发 UP 离开魔豆 (18,22) 旁。
        body = state.player_body
        if len(body) > 2 and (nr, nc) == body[-1]:
            return False
        return True
    return cell == int(Cell.SOLID)


def safety_escape_dir(state: SnakeState, cur_dir: int,
                      extra_blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] | None = None) -> int | None:
    """失步兜底的逃命方向：不反向，且按 safety_cell_blocked 判定可走。"""
    for d in range(4):
        if d == cur_dir or d == OPPOSITE[cur_dir]:
            continue
        if not safety_cell_blocked(state, d, extra_blocked):
            return d
    return None


def wall_blocked(state: SnakeState, direction: int, head: tuple[int, int] | None = None) -> bool:
    """只判「越界/墙」：下一格是否出了棋盘（彩虹无敌态硬检查：格内容不可信，只信边界）。"""
    if head is None:
        if not state.player_body:
            return False
        head = state.player_body[0]
    dr, dc = DIR_VEC[int(direction)]
    return not _in_bounds(state.rows, state.cols, head[0] + dr, head[1] + dc)


def wall_escape_dir(state: SnakeState, cur_dir: int, head: tuple[int, int] | None = None) -> int | None:
    """只按越界挑逃命方向（不反向、不越界）。"""
    for d in range(4):
        if d == cur_dir or d == OPPOSITE[cur_dir]:
            continue
        if not wall_blocked(state, d, head):
            return d
    return None


def wall_lookahead_blocked(state: SnakeState, direction: int, steps: int = 2,
                           head: tuple[int, int] | None = None) -> bool:
    """0.3.8 S5：只按「越界」判前方 1..steps 格内是否贴墙（body_reliable=False 时不用格内容）。"""
    if head is None:
        if not state.player_body:
            return False
        head = state.player_body[0]
    dr, dc = DIR_VEC[int(direction)]
    for k in range(1, max(1, int(steps)) + 1):
        if not _in_bounds(state.rows, state.cols, head[0] + dr * k, head[1] + dc * k):
            return True
    return False


def wall_safety_turn(state: SnakeState, candidate_dirs: list[int],
                     head: tuple[int, int] | None = None) -> tuple[int, int] | None:
    """彩虹无敌态的失步保命（C7-2）：只做越界/墙硬检查（不看身体/格内容 —— 彩虹态这些都不可信）。"""
    for d in candidate_dirs:
        d = int(d)
        if 0 <= d < 4 and wall_blocked(state, d, head):
            esc = wall_escape_dir(state, d, head)
            if esc is not None:
                return d, esc
    return None


def invincible_straight_turn(state: SnakeState, cur_dir: int,
                             extra_blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] | None = None) -> int | None:
    """彩虹无敌态（0.3.7 C8）的保守决策：只「直行」。

    直行下一格若 越界 / SOLID / 己身（含 tracked body）→ 返回逃命转向；否则返回 None（保持直行）。
    彩虹态身体/颜色都不可信：不再跑完整策略（旧版全盘非空 trace 把整盘当蛇身，转向乱飞后撞自己）。
    """
    if safety_cell_blocked(state, cur_dir, extra_blocked):
        return safety_escape_dir(state, cur_dir, extra_blocked)
    return None


def escape_dir(state: SnakeState, cur_dir: int) -> int | None:
    """当前朝向下一格不可进入时，挑一个能走的转向（不反向）。"""
    for d in range(4):
        if d == cur_dir or d == OPPOSITE[cur_dir]:
            continue
        if not next_cell_blocked(state, d):
            return d
    return None


def blind_safety_plan(rows: int, cols: int, grid: list[list[int]], head: tuple[int, int] | None,
                      cur_dir: int, age: float, cell_dt: float, body: Iterable[tuple[int, int]] = (),
                      ahead_cells: int = 3) -> tuple[int, int, int, str, int] | None:
    """0.3.11 S37：盲帧/门控冻结时的纯函数外推保命规划。

    12-22 14:58 局：蛇头在 (10,3) 吃完贴墙豆后视觉看丢（raw.head_cell=None），旧版直接保持
    LEFT 直行，实际按 ~0.2s/格 前进，0.9s 后越界撞墙。这里按头龄把最后确认头沿当前朝向
    外推 steps=floor(age/cell_dt) 格，**从最后确认头起逐格扫描整条外推走廊**
    （1..steps+ahead_cells，含投影落点本身；越界/SOLID/PLAYER/body）。旧版只查「投影点前方
    1..ahead_cells」，cell_dt 偏小/头龄大时投影直接跳过障碍（12-22 15:29 局 (24,7) 投影到
    (24,9) 正好落在敌蛇身上、前方 (24,10) 还是空 → 返回 None，等 (24,10) 变 SOLID 才转，已晚）。
    命中后把基准点收回到障碍前一格（且不超过原投影步数），再从基准格挑垂直方向：优先 runway
    最长，并列按 (cur+1, cur+3) 顺序。返回 (base_r, base_c, escape_dir, blocked_kind, base_steps)。
    S40：两个垂直方向都不安全（如顶行 UP 越界 + DOWN 己身）时返回 None，绝不强行转向撞墙/身体。
    """
    if head is None or rows <= 0 or cols <= 0:
        return None
    hr, hc = int(head[0]), int(head[1])
    if not _in_bounds(rows, cols, hr, hc):
        return None
    cur = int(cur_dir) % 4
    steps = int(max(0.0, float(age)) / max(0.06, float(cell_dt)))
    steps = max(0, min(steps, 12))
    vr, vc = DIR_VEC[cur]
    body_set = set(body or ())
    body_set.discard((hr, hc))  # 旧身体列表可能还含头本身，不把自己算障

    def _blocked(r: int, c: int) -> str | None:
        if not _in_bounds(rows, cols, r, c):
            return '墙/越界'
        if (r, c) in body_set:
            return '己身'
        if 0 <= r < len(grid) and 0 <= c < len(grid[r]):
            val = int(grid[r][c])
            if val == CELL_SOLID:
                return '敌蛇/障碍'
            if val == CELL_PLAYER:
                return '己身'
        return None

    # 从最后确认头开始扫整条走廊（不只是投影点之后）；第一个不可进入格就是真正的第一撞点。
    ahead_n = max(1, int(ahead_cells))
    hit_k = 0
    blocked_kind: str | None = None
    for k in range(1, steps + ahead_n + 1):
        blocked_kind = _blocked(hr + vr * k, hc + vc * k)
        if blocked_kind is not None:
            hit_k = k
            break
    if blocked_kind is None:
        return None

    base_steps = max(0, min(steps, hit_k - 1))
    # S39：贴墙 FOOD/POWER 豁免（与 S36 wall_item_entry 经验对齐）。若第一处障碍是墙且紧邻
    # 前一格就是贴墙球，旧 S38 会把「球后面的墙」当成第一撞点并在进「球的前一格」就强制转走，
    # 蛇永远不敢踏入最墙列吃球。这里允许把球格当终止安全格：头龄投影还没走到球格时保持直行
    # （返回 None，绝不提前转）；投影到达/越过球格后才从球格垂直脱离。仅对墙/越界豁免，
    # 敌蛇/己身紧随其后时不豁免（保命优先）。
    if blocked_kind == '墙/越界' and hit_k >= 2:
        item_k = hit_k - 1
        ir, ic = hr + vr * item_k, hc + vc * item_k
        item_val = None
        if 0 <= ir < len(grid) and 0 <= ic < len(grid[ir]):
            item_val = int(grid[ir][ic])
        if item_val in (CELL_FOOD, CELL_POWER):
            if steps < item_k:
                return None
            base_steps = item_k
    br, bc = hr + vr * base_steps, hc + vc * base_steps

    probe_positions = [(br, bc)]
    if _in_bounds(rows, cols, br + vr, bc + vc) and _blocked(br + vr, bc + vc) is None:
        probe_positions.append((br + vr, bc + vc))
    perp = [d for d in range(4) if d not in (cur, OPPOSITE[cur])]

    def _safe(d: int) -> bool:
        dr, dc = DIR_VEC[d]
        for er, ec in probe_positions:
            if _blocked(er + dr, ec + dc) is not None:
                return False
        return True

    def _runway(d: int) -> int:
        dr, dc = DIR_VEC[d]
        n = 0
        for k in range(1, 7):
            if _blocked(br + dr * k, bc + dc * k) is not None:
                break
            n += 1
        return n

    # 0.3.15 S40：两侧都没有「真正安全」的垂直出口时必须返回 None，绝不能回退到候选列表硬转。
    # 12-22 16:40 局：顶行 (0,23) 朝 RIGHT，前方 (0,24) 被判 SOLID，UP 越界、DOWN=(1,23) 是己身；
    # 旧版 `if not cands: cands = perp` 仍按顺序选 DOWN，主动把蛇转向自己身体撞死。
    # 视觉误判 SOLID 时保持直行还有机会等到下一帧真标签；即使前方真是死路，也不能主动发撞身体/墙的键。
    cands = [d for d in perp if _safe(d)]
    if not cands:
        return None
    order = [(cur + 1) % 4, (cur + 3) % 4]
    esc = sorted(cands, key=lambda d: (-_runway(d), order.index(d) if d in order else 9))[0]
    return int(br), int(bc), int(esc), str(blocked_kind), int(base_steps)


def safety_turn(state: SnakeState, candidate_dirs: list[int],
                extra_blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] | None = None) -> tuple[int, int] | None:
    """失步保命：候选朝向里只要有一个「下一格不可进入」→ 返回 (该朝向, 逃命转向)。

    操作层在门控失步（不做常规决策）时用它兜底：哪怕跟踪器没对上，只要本帧视觉看到
    前方是墙 / 障碍 / 自己身体（含 extra_blocked 给的 tracked body）也要马上转向。
    """
    for d in candidate_dirs:
        d = int(d)
        if 0 <= d < 4 and safety_cell_blocked(state, d, extra_blocked):
            esc = safety_escape_dir(state, d, extra_blocked)
            if esc is not None:
                return d, esc
    return None


def safety_turn_one(state: SnakeState, direction: int,
                    extra_blocked: set[tuple[int, int]] | frozenset[tuple[int, int]] | None = None
                    ) -> tuple[int, int] | None:
    """0.3.9 S22：只判「一个可信朝向」的失步保命（替代多候选任一被堵就触发）。

    12-21 19:25 局两次致命误触发都是候选列表混进了眼睛误读的朝向：
      · 45.89s 蛇实际向右 (21,21)，眼睛读成 LEFT；LEFT 前方是自己身体 → 发 UP 把蛇从魔豆 (22,21) 旁赶走；
      · 47.36s 蛇头 (17,22) 正下方就是魔豆 (18,22)，同样被眼睛误读带偏。
    新口径：调用方按「体颈位移方向 → 门控朝向 → 眼睛朝向」选出一个主朝向传进来；
    主朝向前方可走就返回 None（不因别的候选被堵而转向），被堵才找一个不反向的可走方向逃命。
    """
    direction = int(direction)
    if not (0 <= direction < 4):
        return None
    if not safety_cell_blocked(state, direction, extra_blocked):
        return None
    esc = safety_escape_dir(state, direction, extra_blocked)
    if esc is None:
        return None
    return direction, esc


def shift_state_one_cell(state: SnakeState, direction: int | None = None) -> SnakeState | None:
    """0.3.9 S21：把状态沿 direction（默认 state.direction）向前推进一格，模拟「下一格到达后的盘面」。

    真机 19:25 局日志逐条证明转向键天然晚一格生效（在格 X 发键，蛇先沿原方向走到 X+cur，
    再在 X+cur 拐弯）：要吃到 (22,21) 的魔豆，必须在 (21,20) 朝右时就发 DOWN。把决策放在
    「下一格会到达的盘面」上做（lead 一格），发出的方向正好在下一格生效 → 不再每弯多走一格绕豆转圈。
    返回 None 表示下一格直行不可进入（已提交的这一步会撞）或参数非法，调用方退回原格按硬护栏处理。
    """
    body = state.player_body
    if not body:
        return None
    rows, cols = state.rows, state.cols
    hr, hc = body[0]
    d = int(state.direction if direction is None else direction)
    if not (0 <= d < 4):
        return None
    dr, dc = DIR_VEC[d]
    nr, nc = hr + dr, hc + dc
    if not _in_bounds(rows, cols, nr, nc):
        return None
    cell = int(state.grid[nr][nc])
    if cell == int(Cell.SOLID):
        return None
    tail = body[-1]
    if cell == int(Cell.PLAYER):
        if not (len(body) > 2 and (nr, nc) == tail):
            return None
        eat = False
    else:
        eat = cell in (int(Cell.FOOD), int(Cell.POWER))
    if len(body) <= 1:
        new_body = [(nr, nc)]
        eat = False
    elif eat:
        new_body = [(nr, nc)] + list(body)          # 吃到食物/道具：身长 +1，尾巴不动
    else:
        new_body = [(nr, nc)] + list(body[:-1])     # 普通一步：头前移、尾格腾出
    grid = [row[:] for row in state.grid]
    if not eat and len(body) > 1:
        tr, tc = tail
        grid[tr][tc] = int(Cell.EMPTY)
    grid[nr][nc] = int(Cell.PLAYER)
    return SnakeState(
        rows=rows, cols=cols, grid=grid, player_body=new_body, direction=d,
        invincible=bool(state.invincible), length=max(1, len(new_body)),
        frame_id=state.frame_id, head_pos=state.head_pos, enemy_heads=list(state.enemy_heads or ()),
        cell_dt=float(state.cell_dt or 0.0), frame_dt=float(state.frame_dt or 0.0),
        body_reliable=bool(state.body_reliable), inv_uncertain=bool(state.inv_uncertain),
    )


def pick_safety_head(vision_head: tuple[int, int] | None,
                     body_head: tuple[int, int] | None,
                     tracker_head: tuple[int, int] | None,
                     stalled: bool) -> tuple[tuple[int, int] | None, str]:
    """失步保命兜底「用哪个蛇头做判定」（0.3.9 修复3：12-21 14:44 局空地里疯狂换方向）。

    - 本帧眼睛确认到的蛇头（vision_head = raw.head_cell 过假头过滤后）优先 → 'vision'；
    - 盲帧（本帧眼睛没给出头）不立刻反应：失步时门控头/视觉状态头都滞后 1~3 格，拿它们判
      「前方不可进入」几乎必然误报（头已前移，它「前方」那格其实是自己的身子）→ 一路发作就是
      每帧乱转；盲帧返回 (None, '') 让蛇保持当前朝向，等下一帧眼睛回来再判；
    - 只有门控头龄真正超时（stalled：> max(STALL_MIN_S, 3×cell_dt) 没换格）才退回本帧视觉状态头
      → 'state'，再不行用门控头 → 'tracker'。
    """
    if vision_head is not None:
        return (int(vision_head[0]), int(vision_head[1])), 'vision'
    if not stalled:
        return None, ''
    if body_head is not None:
        return (int(body_head[0]), int(body_head[1])), 'state'
    if tracker_head is not None:
        return (int(tracker_head[0]), int(tracker_head[1])), 'tracker'
    return None, ''


class SnakeBrain:
    """基于「可达空间 + 道具寻路 + 危险邻接 + 贴边环游」的贪吃蛇策略。"""

    def __init__(self, profile: str = 'balanced') -> None:
        self.profile: str = profile if profile in PROFILES else 'balanced'
        # 性能优化缓存：只与行列数相关；seen/stamp 复用避免每帧多次分配 25×29 visited
        self._nbr_cache: dict[tuple[int, int], tuple[tuple[int, ...], ...]] = {}
        self._seen: list[int] = []
        self._seen_stamp: int = 0
        self._last_target: tuple[int, int] | None = None
        # 加速迟滞状态
        self._boost_on: bool = False
        self._boost_want_streak: int = 0
        self._boost_hold_frames: int = 0
        # 0.3.9 S31-6b shadow 加速建议状态（只记录，不切换实际加速）
        self._boost_shadow_on: bool = False
        self._boost_shadow_changed_at: float = -1e9
        # 追球防死盯
        self._decide_calls: int = 0
        self._target_best_dist: int = 10 ** 6
        self._target_stall: int = 0
        self._avoid_targets: dict[int, int] = {}
        # S35：近期「敌蛇类 SOLID」（4 连通 ≥3 格的蛇身链，或紧邻敌蛇头）占格记忆 {(r,c): 最后见到时刻}
        self._enemy_memory: dict[tuple[int, int], float] = {}

    def reset(self) -> None:
        """新一局开始：清掉跨局的目标粘滞（避免追上一局的位置）。"""
        self._last_target = None
        self._boost_on = False
        self._boost_want_streak = 0
        self._boost_hold_frames = 0
        self._boost_shadow_on = False
        self._boost_shadow_changed_at = -1e9
        self._decide_calls = 0
        self._target_best_dist = 10 ** 6
        self._target_stall = 0
        self._avoid_targets = {}
        self._enemy_memory = {}

    def _neighbors(self, rows: int, cols: int) -> tuple[tuple[int, ...], ...]:
        key = (rows, cols)
        cached = self._nbr_cache.get(key)
        if cached is not None:
            return cached
        table: list[tuple[int, ...]] = []
        for r in range(rows):
            for c in range(cols):
                arr: list[int] = []
                if r > 0:
                    arr.append((r - 1) * cols + c)
                if c + 1 < cols:
                    arr.append(r * cols + c + 1)
                if r + 1 < rows:
                    arr.append((r + 1) * cols + c)
                if c > 0:
                    arr.append(r * cols + c - 1)
                table.append(tuple(arr))
        result = tuple(table)
        self._nbr_cache[key] = result
        return result

    @staticmethod
    def _flat_grid(grid: list[list[int]], rows: int, cols: int) -> list[int]:
        return [int(grid[r][c]) for r in range(rows) for c in range(cols)]

    def _flood_flat(self, flat: list[int], rows: int, cols: int,
                    nbrs: tuple[tuple[int, ...], ...], sr: int, sc: int,
                    tail_idx: int | None) -> int:
        """扁平数组 + 复用 seen 标记的洪泛（等价于 _flood_fill_after_move）。"""
        if not _in_bounds(rows, cols, sr, sc):
            return 0
        n = rows * cols
        if len(self._seen) != n:
            self._seen = [0] * n
            self._seen_stamp = 0
        self._seen_stamp += 1
        stamp = self._seen_stamp
        seen = self._seen
        start = sr * cols + sc
        seen[start] = stamp
        q = [start]
        qi = 0
        cnt = 0
        solid = int(Cell.SOLID)
        player = int(Cell.PLAYER)
        while qi < len(q):
            idx = q[qi]
            qi += 1
            cnt += 1
            for nb in nbrs[idx]:
                if seen[nb] == stamp:
                    continue
                cell = flat[nb]
                if cell == solid:
                    continue
                if cell == player and nb != tail_idx:
                    continue
                seen[nb] = stamp
                q.append(nb)
        return cnt

    @staticmethod
    def _reach_tail_after_move(flat: list[int], rows: int, cols: int,
                               nbrs: tuple[tuple[int, ...], ...], sr: int, sc: int,
                               tail_idx: int, tail_freed: int | None) -> tuple[bool, int]:
        """0.3.9 S31-6a shadow：从下一格洪泛，返回 (是否能到达蛇尾格, 可达格数)。"""
        if not _in_bounds(rows, cols, sr, sc):
            return False, 0
        start = sr * cols + sc
        seen = {start}
        q = [start]
        qi = 0
        solid = int(Cell.SOLID)
        player = int(Cell.PLAYER)
        while qi < len(q):
            idx = q[qi]
            qi += 1
            for nb in nbrs[idx]:
                if nb in seen:
                    continue
                cell = flat[nb]
                if cell == solid:
                    continue
                if cell == player and nb != tail_freed:
                    continue
                seen.add(nb)
                q.append(nb)
        return tail_idx in seen, len(seen)

    def _late_turn_trap_penalty(self, flat: list[int], rows: int, cols: int,
                                nbrs: tuple[tuple[int, ...], ...],
                                head: tuple[int, int], cur_dir: int, turn_dir: int,
                                length: int, tail_idx: int, tail: tuple[int, int],
                                straight_space: int) -> float:
        """0.3.9 S18：候选转向 turn_dir 若「晚 1 格才生效」会不会拐进死口袋 → 返回罚分（0=无风险）。

        只在直行格（head + cur_dir）本身合法且洪泛空间 ≥ 身长时启用（直行不安全说明本格必须转，不能罚）。
        模拟：先直行 1 格（该格变成脖子，从决策平面里算 PLAYER）→ 再从那一格朝 turn_dir 进入 p2 →
        以 p2 为起点洪泛（尾格按是否吃到 p2 决定是否腾出）；若 space(p2) < length 视为晚转陷阱，
        罚分与「直接进死口袋」同式：140 + (length - space2) * 10。
        """
        dr, dc = DIR_VEC[cur_dir]
        s_r, s_c = head[0] + dr, head[1] + dc
        if straight_space < length:
            return 0.0
        tr, tc = DIR_VEC[turn_dir]
        r2, c2 = s_r + tr, s_c + tc
        if not _in_bounds(rows, cols, r2, c2):
            return 0.0
        p1_idx = s_r * cols + s_c
        p2_idx = r2 * cols + c2
        cell2 = flat[p2_idx]
        if cell2 == int(Cell.SOLID):
            return 0.0
        if cell2 == int(Cell.PLAYER) and not ((r2, c2) == tail and length > 2):
            return 0.0   # 晚转时 p2 不可入：下一格会重新决策直行，不是口袋陷阱
        eat2 = cell2 in (int(Cell.FOOD), int(Cell.POWER))
        old = flat[p1_idx]
        flat[p1_idx] = int(Cell.PLAYER)   # 直行 1 格后，原直行格成为脖子/身体
        try:
            space2 = self._flood_flat(flat, rows, cols, nbrs, r2, c2,
                                      None if eat2 else tail_idx)
        finally:
            flat[p1_idx] = old
        if space2 >= length:
            return 0.0
        return LATE_TURN_TRAP_BASE_PENALTY + (length - space2) * LATE_TURN_TRAP_PER_CELL

    @staticmethod
    def _bfs_dist_map_flat(flat: list[int], rows: int, cols: int,
                           nbrs: tuple[tuple[int, ...], ...],
                           goal: tuple[int, int]) -> list[int]:
        """从目标出发的反向 BFS 距离（扁平数组；不可达 -1，仅 SOLID 阻挡）。"""
        dist = [-1] * (rows * cols)
        gr, gc = goal
        if not _in_bounds(rows, cols, gr, gc):
            return dist
        gi = gr * cols + gc
        dist[gi] = 0
        q = [gi]
        qi = 0
        solid = int(Cell.SOLID)
        while qi < len(q):
            idx = q[qi]
            qi += 1
            nd = dist[idx] + 1
            for nb in nbrs[idx]:
                if dist[nb] != -1:
                    continue
                if flat[nb] == solid:
                    continue
                dist[nb] = nd
                q.append(nb)
        return dist

    # ------------------------------------------------------------ 公共入口
    def decide(self, state: SnakeState) -> SnakeAction:
        """根据当前棋盘状态给出下一步动作。"""
        self._decide_calls += 1
        if not state.player_body:
            return SnakeAction(reason='no_head')
        if self.profile in ('short_life', 'crash_wall'):
            return self._decide_wall_crash(state, avoid_food=(self.profile == 'short_life'))
        if self.profile == 'crash_enemy':
            return self._decide_enemy_crash(state)

        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        tail = state.player_body[-1]
        length = max(1, state.length)
        cur_dir = int(state.direction)
        flat = self._flat_grid(grid, rows, cols)
        nbrs = self._neighbors(rows, cols)
        tail_idx = tail[0] * cols + tail[1]
        head_idx = head[0] * cols + head[1]

        # 每帧一次统计/洪泛（复用 seen 缓冲），替代多目标逐个 BFS/洪泛
        passable = (int(Cell.EMPTY), int(Cell.FOOD), int(Cell.POWER))
        free_total = max(1, sum(1 for v in flat if v in passable))
        head_space = self._flood_flat(flat, rows, cols, nbrs, head[0], head[1], None)
        target, target_weight = self._pick_target_flat(state, flat, free_total, head_space, nbrs)
        dist_map_to_target = (self._bfs_dist_map_flat(flat, rows, cols, nbrs, target)
                              if target is not None else None)
        base_dist = None
        if target is not None and dist_map_to_target is not None:
            base_dist = dist_map_to_target[head_idx]

        # S35：更新「敌蛇类 SOLID」记忆（只保留最近 SOLID_MEMORY_S 秒；长条形连通块 = 敌蛇身体，单点/两点 = 刺球/砖块等静态障碍）
        now_mem = time.monotonic()
        self._enemy_memory = {
            pos: ts for pos, ts in self._enemy_memory.items() if now_mem - ts <= SOLID_MEMORY_S
        }
        enemy_like = self._enemy_solid_cells(flat, rows, cols)
        for pos in enemy_like:
            self._enemy_memory[pos] = now_mem
        for item in state.enemy_heads or []:
            if len(item) >= 2:
                er, ec = int(item[0]), int(item[1])
                if _in_bounds(rows, cols, er, ec) and flat[er * cols + ec] == int(Cell.SOLID):
                    self._enemy_memory[(er, ec)] = now_mem
        recent_solid = set(self._enemy_memory)

        enemy_danger = self._enemy_danger_cells(state) if not state.invincible else set()
        # S35：目标在 SOLID/敌蛇头附近 → 这口豆是诱饵，直接放弃目标（存活优先）
        risky_spot: tuple[int, int] | None = None
        if target is not None and not state.invincible and self._target_risky(
                target, recent_solid, enemy_danger, rows, cols):
            risky_spot = target
            self._avoid_targets[target[0] * cols + target[1]] = self._decide_calls + TARGET_AVOID_CALLS
            target = None
            target_weight = 0.0
            dist_map_to_target = None
            base_dist = None
        # S35：蛇头附近有敌人/障碍 → survival 模式：关加速、不追目标、优先开阔与远离危险
        enemy_near_head = False
        if not state.invincible:
            for (sr, sc) in recent_solid:
                if max(abs(sr - head[0]), abs(sc - head[1])) <= ENEMY_RISK_RADIUS:
                    enemy_near_head = True
                    break
            if not enemy_near_head:
                for item in state.enemy_heads or []:
                    if item and abs(int(item[0]) - head[0]) + abs(int(item[1]) - head[1]) <= ENEMY_RISK_RADIUS + 1:
                        enemy_near_head = True
                        break
        if enemy_near_head:
            target_weight = 0.0
            dist_map_to_target = None
            base_dist = None

        # 0.3.9 S18：预计算「直行 1 格」是否合法且洪泛空间 ≥ 身长；只有直行安全时才对「晚一格转向」罚分
        cur_dr, cur_dc = DIR_VEC[cur_dir]
        straight_space = -1
        s_r, s_c = head[0] + cur_dr, head[1] + cur_dc
        if _in_bounds(rows, cols, s_r, s_c):
            s_cell = flat[s_r * cols + s_c]
            s_tail_ok = (s_cell == int(Cell.PLAYER) and (s_r, s_c) == tail and length > 2)
            if s_cell != int(Cell.SOLID) and (s_cell != int(Cell.PLAYER) or s_tail_ok):
                s_freed = None if s_cell in (int(Cell.FOOD), int(Cell.POWER)) else tail_idx
                straight_space = self._flood_flat(flat, rows, cols, nbrs, s_r, s_c, s_freed)

        best_dir: int | None = None
        best_score: float = -1e18
        best_space: int = 0

        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue  # 不可反向
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                continue
            nidx = nr * cols + nc
            cell = flat[nidx]

            # 硬护栏（0.3.5 写死）：出界 / SOLID（敌蛇身体·障碍）/ 自己身体（尾巴即将腾出的格除外）
            # 一律是不可入格 —— 即使视觉误判为无敌彩虹态也不放行（真机 9.79s 误进无敌态后冲 SOLID 而死）
            if cell == int(Cell.SOLID):
                continue
            if cell == int(Cell.PLAYER):
                is_tail = (nr, nc) == tail and length > 2
                if not is_tail:
                    continue
            # S35：这一格当前帧读成空地、但最近 0.20s 内是敌蛇身体（移动/漏检）→ 不可进入
            if cell != int(Cell.SOLID) and (nr, nc) in recent_solid and not state.invincible:
                continue
            eat = cell in (int(Cell.FOOD), int(Cell.POWER))

            # 1) 可达空间（洪泛，扣除本步将腾出的尾格）
            tail_freed = None if eat else tail_idx
            space = self._flood_flat(flat, rows, cols, nbrs, nr, nc, tail_freed)

            score = 0.0
            # 2) 空间惩罚：比身体还小几乎必死；不够 2~3 倍身长有风险；开阔区给小额奖励
            if space < length:
                score -= 140.0 + (length - space) * 10.0
            elif space < 2 * length:
                score -= 18.0 * (2 * length - space) / max(1, length)
            elif space < 3 * length:
                score -= 3.0 * (3 * length - space) / max(1, length)
            else:
                score += min(space, 4 * length) * 0.15 / max(1, length)
            score += min(space, 400) * 0.004

            # 2.5) 下一格可选出口数量（避免钻进细长死角后没有转身空间）
            open_exits = self._open_exit_count(grid, rows, cols, nr, nc, OPPOSITE[d], tail)
            if open_exits == 0 and space <= length + 1:
                score -= 25.0
            elif open_exits <= 1 and space < 2 * length:
                score -= 4.0

            # 2.6) 提前转向：进入下一格后「继续直行」的余量太短 → 扣分，让蛇在最后一格之前就拐弯，
            #      不要把生死压在「已经贴到墙边那一格才发紧急转向」（0.3.5 两局撞墙都是贴到最后一格才急转）
            run = self._run_len(flat, rows, cols, nr, nc, d)
            if run <= 1:
                # 0.3.9 S25：下一格本身可进、但再直行一格就撞（墙/障碍/己身；吃豆后尾巴不腾更甚）=
                # 「只能赌下一拍立刻再转向」的格子。旧罚 -1.8 压不住 +8 的吃豆奖励：20:31 局 26.95s
                # 在 (19,20) 朝左选了 UP（lead 格 (19,19) 向上看是空地，实际键立刻生效走进 (18,20) 的
                # 魔豆，下一拍 (17,20) 是己身 → 撞自己死）；20:29 局 19.95s 同理拐进贴墙魔豆 (8,0)。
                # 重罚 -60（与 2.7 直行 2 格内必撞同级）：只有所有候选都是死格时才选它。
                # 例外：候选格是魔豆/道具且再直行一格是「自己身体」（吃豆后尾巴不腾，但下一格常可侧转）—
                # S18 回归用例（中心洞金豆）要求仍能进洞吃；贴墙/出界/障碍（20:29 局 19.95s 的 (8,0)）
                # 或非食物格（20:31 局 26.95s 的 lead 态 (18,19)）一律重罚。
                dr2, dc2 = nr + DIR_VEC[d][0], nc + DIR_VEC[d][1]
                next_is_body = (_in_bounds(rows, cols, dr2, dc2)
                                and flat[dr2 * cols + dc2] == int(Cell.PLAYER))
                # S33：非食物一格死胡同从软罚 -60 提到 -600（=一票否决级）。
                # S34：贴墙/悬空的金豆/道具如果「到格后还有侧向出口」(open_exits>=1)，吃它并不会立刻死
                # （12-22 13:09 局 (1,8) 朝上吃贴顶墙 POWER (0,8)，旧口径 run=1 且 next 出界→-600，
                # 目标又被该 POWER 拉住 → 在顶墙附近绕圈 10s 后被敌蛇逼死）。只有吃后无出口的墙角
                # 或下一格是己身（吃后尾不腾）才保持重罚。
                # S36：把 S34 的「贴墙道具可吃」从只认 POWER 推广到所有可吃格（FOOD/POWER）：
                # 候选格本身可吃、且到达后至少有一个侧向出口 → 吃它不会立刻死；顶部/右侧贴墙
                # 金豆以前因 cell!=POWER 仍被 -600 一票否决，目标 (14,28) 在墙边被吊了 15s。
                if eat and (open_exits >= 1 or next_is_body):
                    score -= 3.0
                else:
                    score -= 600.0
            elif run == 2:
                # 0.3.9 S28：拐进去只剩 1 格可直行就撞墙/障碍（21:13 局 11.77s 追 (12,27) 贴右边墙角，
                # 下一格就到边界/刺球撞死）——旧罚 -0.5 被吃豆/目标分轻松压过；重罚 -12 让它在有别的路时
                # 不贴边追目标（直行方向 run==2 另有 2.7 的 lookahead -60 兜底）。
                score -= 12.0 if d != cur_dir else 0.5
            # 2.7) 0.3.6：继续沿 d 直行「2 格内就会撞墙/障碍/身体」→ 重罚，提前把转向发出去。
            #      12-19 21:11 局：蛇沿第 0 行一路吃金钻，每格都只扣了 1.8，brain 一直选直行 →
            #      贴到最后一格才急转，按键晚到 1 格就撞右墙。这里直接一票否决式扣分。
            if d == cur_dir and lookahead_blocked(state, d, 2):
                # S34/S36：贴墙可吃格（FOOD 或 POWER，如顶墙/右墙金豆）再直行 1 格是墙、但吃后
                # 左右有出口时，不按「2 格内撞墙」-60 罚；否则目标会被 -60 逼着在墙边绕圈。
                wall_item_entry = (eat and run <= 1 and open_exits >= 1)
                if not wall_item_entry:
                    score -= 60.0

            # 2.9) 0.3.9 S18：晚一格转向陷阱 —— 直行安全时，若「直行 1 格后再转」会拐进 space < 身长的口袋，
            #      扣重分（等价于直接进死口袋），逼它先直行、下一格再重新决策（真机 17:44 局自陷 3×3 死环）
            if d != cur_dir and straight_space > 0:
                score -= self._late_turn_trap_penalty(
                    flat, rows, cols, nbrs, head, cur_dir, d, length, tail_idx, tail, straight_space)

            # 2.8) 精确吃球：下一格本身就是食物/道具时给强奖励，避免贴着球擦肩而过
            if eat:
                score += 8.0 if cell == int(Cell.FOOD) else 11.0

            # 3) 追道具：用目标反向距离图评估接近/背离，避免死胡同目标
            if target is not None and dist_map_to_target is not None:
                d_target = dist_map_to_target[nidx]
                if d_target >= 0 and base_dist is not None and base_dist > 0:
                    if d_target < base_dist:
                        progress = (base_dist - d_target) / max(1, base_dist)
                        score += target_weight * (0.55 + 0.45 * progress)
                    elif d_target > base_dist:
                        score -= 0.35 * target_weight / 3.0

            # 4) S35 危险邻接 + 敌方蛇头预判（无敌态也不进当前 SOLID；存活优先）
            adj_static = 0
            adj_enemy = 0
            near2_enemy = 0
            nearest_enemy = 99
            for ddr in range(-2, 3):
                for ddc in range(-2, 3):
                    ar, ac = nr + ddr, nc + ddc
                    if not _in_bounds(rows, cols, ar, ac):
                        continue
                    is_solid = int(grid[ar][ac]) == int(Cell.SOLID)
                    is_enemy = ((ar, ac) in recent_solid) or (is_solid and (ar, ac) in enemy_like)
                    if not is_solid and not is_enemy:
                        continue
                    dist = max(abs(ddr), abs(ddc))
                    if is_enemy:
                        # S35：敌蛇威胁按曼哈顿距离——正邻 1 格重罚；对角 2 格也扣，但比正邻轻
                        md = abs(ddr) + abs(ddc)
                        nearest_enemy = min(nearest_enemy, md)
                        if md == 1:
                            adj_enemy += 1
                        elif md <= 3:
                            near2_enemy += 1
                    elif dist == 1:
                        adj_static += 1
            if not state.invincible:
                score -= 0.75 * adj_static
                score -= SOLID_ADJ_PENALTY * adj_enemy
                score -= SOLID_NEAR2_PENALTY * near2_enemy
                if (nr, nc) in enemy_danger:
                    score -= ENEMY_CELL_PENALTY
                elif any(abs(nr - er) + abs(nc - ec) == 1 for er, ec in enemy_danger):
                    score -= ENEMY_NEAR_PENALTY
                if enemy_near_head and nearest_enemy < 99:
                    score += 4.0 * min(nearest_enemy, 6)
                # S35：刚被判定为「诱饵」的目标就在敌蛇头旁，survival 下不许朝它靠近
                if enemy_near_head and risky_spot is not None:
                    cur_d = abs(head[0] - risky_spot[0]) + abs(head[1] - risky_spot[1])
                    new_d = abs(nr - risky_spot[0]) + abs(nc - risky_spot[1])
                    if new_d < cur_d:
                        score -= 35.0

            # 5) 惯性 + 贴边环游（无目标时更倾向沿外圈巡航，留出中央回旋空间）
            if d == cur_dir:
                score += 0.45
            if nr in (0, rows - 1) or nc in (0, cols - 1):
                score += 0.45 if target is None else 0.20

            if score > best_score:
                best_score = score
                best_dir = d
                best_space = space

        if best_dir is None:
            return SnakeAction(reason='no_legal_move', boost=False)

        # 加速策略：直行 + 本步安全 + 前方射线净空且远离边界；无敌彩色蛇身阶段关闭常规加速，
        # 避免高倍速 + 彩虹识别抖动导致转向窗口被压缩而撞墙。
        boost = False
        # 「转向的那一帧」也算 unsafe：加速档（≈90ms/格）里转向键落点只有一帧宽，必须立刻松键降回常速档
        safe_step = (best_dir == cur_dir)
        if best_dir == cur_dir:
            if enemy_near_head:
                boost = False
            elif self.profile == 'boost_marathon':
                boost = (safe_step and not state.invincible
                         and best_space >= max(length + 4, 8)
                         and self._boost_ray_clear(state, head, cur_dir, 4))
            elif self.profile == 'high_score':
                # 0.3.9 S24：目标 ≤6 格时不再加速 —— 高速档 125ms/格 + 转向键晚一格生效，
                # 贴着魔豆还全速只会每弯多走一格、绕着豆转圈（19:25 局 45-48s 实测 90 次加速开合助长绕圈）。
                boost = (safe_step and not state.invincible and target is not None
                         and base_dist is not None and base_dist > 6
                         and best_space >= max(int(2.5 * length) + 6, 12)
                         and self._boost_ray_clear(state, head, cur_dir, 5))
            elif self.profile == 'balanced':
                boost = (safe_step and not state.invincible
                         and best_space >= max(3 * length + 8, 16)
                         and self._boost_ray_clear(state, head, cur_dir, BOOST_RAY_STEPS))
        boost = self._boost_gate(bool(boost), safe_step, state)

        # 0.3.9 S31 shadow（只记录，不参与决策）：
        # 6b 加速建议状态机：直行安全距离≥3格 且 连续同向≥2格 才建议加速；最小保持 0.20s / 最小关闭 0.15s 防抖。
        same_dir_run = 1
        dir_vec = DIR_VEC[cur_dir]
        body = state.player_body
        for i in range(len(body) - 1):
            if (body[i][0] - body[i + 1][0], body[i][1] - body[i + 1][1]) == dir_vec:
                same_dir_run += 1
            else:
                break
        s_r, s_c = head[0] + dir_vec[0], head[1] + dir_vec[1]
        run_ahead = self._run_len(flat, rows, cols, s_r, s_c, cur_dir) if _in_bounds(rows, cols, s_r, s_c) else 0
        shadow_want = (best_dir == cur_dir and not state.invincible
                       and run_ahead >= 3 and same_dir_run >= 2)
        now_mono = time.monotonic()
        if self._boost_shadow_on:
            if not shadow_want and (now_mono - self._boost_shadow_changed_at) >= SHADOW_BOOST_MIN_ON_S:
                self._boost_shadow_on = False
                self._boost_shadow_changed_at = now_mono
        else:
            if shadow_want and (now_mono - self._boost_shadow_changed_at) >= SHADOW_BOOST_MIN_OFF_S:
                self._boost_shadow_on = True
                self._boost_shadow_changed_at = now_mono

        # 6a 长度≥20 尾部可达性 shadow：候选下一步可达区域是否包含蛇尾、是否 ≥ 长度×1.5；只记录不降权。
        tail_shadow_risk: bool | None = None
        if length >= TAIL_SHADOW_MIN_LEN:
            bd = DIR_VEC[best_dir]
            br, bc = head[0] + bd[0], head[1] + bd[1]
            bcell = flat[br * cols + bc] if _in_bounds(rows, cols, br, bc) else int(Cell.SOLID)
            freed = None if bcell in (int(Cell.FOOD), int(Cell.POWER)) else tail_idx
            tail_reach, reach_area = self._reach_tail_after_move(
                flat, rows, cols, nbrs, br, bc, tail_idx, freed)
            tail_shadow_risk = (not tail_reach) or (reach_area < length * TAIL_SHADOW_SPACE_FACTOR)

        return SnakeAction(
            turn_to=None if best_dir == cur_dir else best_dir,
            boost=boost,
            target=target,
            reason='ok',
            boost_shadow=self._boost_shadow_on,
            tail_shadow_risk=tail_shadow_risk,
        )

    def _boost_gate(self, want: bool, safe_step: bool, state: SnakeState) -> bool:
        """加速迟滞门禁（帧间隔未知时直通，离线单测行为与旧版一致）。

        - 开启：连续 `BOOST_ON_CONFIRM_S` 秒都满足（逐帧抖动看不出一帧就开）；
        - 保持：开启后至少 `BOOST_MIN_HOLD_S` 秒（除非 unsafe：吃/撞类动作、刚贪吃/撞自己）；
        - 关闭：条件不满足且已过最短保持时间 → 立即关。
        """
        frame_dt = float(getattr(state, 'frame_dt', 0.0) or 0.0)
        if frame_dt <= 0:
            self._boost_on = bool(want)
            self._boost_want_streak = 0
            self._boost_hold_frames = 0
            return self._boost_on
        confirm_n = max(1, int(round(BOOST_ON_CONFIRM_S / frame_dt)))
        hold_n = max(1, int(round(BOOST_MIN_HOLD_S / frame_dt)))
        if self._boost_on:
            self._boost_hold_frames += 1
            if not safe_step:
                self._boost_on = False
                self._boost_want_streak = 0
                self._boost_hold_frames = 0
                return False
            if want:
                self._boost_want_streak = confirm_n
                return True
            if self._boost_hold_frames >= hold_n:
                self._boost_on = False
                self._boost_want_streak = 0
                self._boost_hold_frames = 0
                return False
            return True
        if want:
            self._boost_want_streak += 1
            if self._boost_want_streak >= confirm_n:
                self._boost_on = True
                self._boost_hold_frames = 0
                self._boost_want_streak = 0
        else:
            self._boost_want_streak = 0
        return self._boost_on

    # ------------------------------------------------------------ 危险预判 / 目标选择
    @staticmethod
    def _boost_ray_clear(state: SnakeState, head: tuple[int, int], direction: int, steps: int) -> bool:
        """加速前检查前方射线：指定步数内不得有障碍/自身，且留出 1 格边界缓冲。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        dr, dc = DIR_VEC[int(direction)]
        r, c = head
        for _ in range(steps):
            r += dr
            c += dc
            if not (1 <= r < rows - 1 and 1 <= c < cols - 1):
                return False
            if int(grid[r][c]) in (int(Cell.SOLID), int(Cell.PLAYER)):
                return False
        return True

    @staticmethod
    def _enemy_solid_cells(flat: list[int], rows: int, cols: int) -> set[tuple[int, int]]:
        """S35：4 连通 SOLID 块中长度 ≥3 的格子集合（敌蛇身体；静态刺球/砖块一般为 0~2 格孤点/对）。"""
        solid_val = int(Cell.SOLID)
        seen: set[int] = set()
        result: set[tuple[int, int]] = set()
        for r in range(rows):
            for c in range(cols):
                idx = r * cols + c
                if flat[idx] != solid_val or idx in seen:
                    continue
                comp: list[tuple[int, int]] = []
                stack = [(r, c)]
                seen.add(idx)
                while stack:
                    cr, cc = stack.pop()
                    comp.append((cr, cc))
                    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        nr, nc = cr + dr, cc + dc
                        if 0 <= nr < rows and 0 <= nc < cols:
                            ni = nr * cols + nc
                            if ni not in seen and flat[ni] == solid_val:
                                seen.add(ni)
                                stack.append((nr, nc))
                if len(comp) >= 3:
                    result.update(comp)
                    # S35：蛇身链两端沿轴向各外推 1 格（敌蛇头常被漏检，尤其正在移动的前端；
                    # 12-22 13:46 局 32.45s 只看到 (5,17)(6,17)(7,17)，前端 (4,17) 漏检 → 外推补上）
                    comp_set = set(comp)
                    for cr, cc in comp:
                        nb = [(cr + dr, cc + dc) for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1))
                              if (cr + dr, cc + dc) in comp_set]
                        if len(nb) == 1:
                            er, ec = cr + (cr - nb[0][0]), cc + (cc - nb[0][1])
                            if 0 <= er < rows and 0 <= ec < cols and flat[er * cols + ec] != int(Cell.SOLID):
                                result.add((er, ec))
        return result

    @staticmethod
    def _target_risky(target: tuple[int, int], recent_solid: set[tuple[int, int]],
                      enemy_danger: set[tuple[int, int]], rows: int, cols: int) -> bool:
        """S35：目标格是否贴着敌蛇身体/敌蛇头预测区（静态孤立障碍不算，避免误弃正常豆）。"""
        tr, tc = target
        for (sr, sc) in recent_solid:
            if max(abs(sr - tr), abs(sc - tc)) <= TARGET_SOLID_AVOID:
                return True
        for (er, ec) in enemy_danger:
            if max(abs(er - tr), abs(ec - tc)) <= TARGET_HEAD_AVOID:
                return True
        return False

    @staticmethod
    def _enemy_danger_cells(state: SnakeState) -> set[tuple[int, int]]:
        """敌方蛇头本体 + 沿其朝向 1~2 格预测位置。"""
        danger: set[tuple[int, int]] = set()
        rows, cols = state.rows, state.cols
        for item in state.enemy_heads or []:
            if len(item) < 2:
                continue
            er, ec = int(item[0]), int(item[1])
            direction = int(item[2]) if len(item) >= 3 else -1
            if _in_bounds(rows, cols, er, ec):
                danger.add((er, ec))
            if 0 <= direction < 4:
                dr, dc = DIR_VEC[direction]
                for step in (1, 2):
                    rr, cc = er + dr * step, ec + dc * step
                    if _in_bounds(rows, cols, rr, cc):
                        danger.add((rr, cc))
                    else:
                        break
        return danger

    def _pick_target_flat(self, state: SnakeState, flat: list[int], free_total: int,
                          head_space: int, nbrs: tuple[tuple[int, ...], ...],
                          ) -> tuple[tuple[int, int] | None, float]:
        """单次 BFS 距离图 + 按价值降序做目标安全洪泛（与旧版逐目标搜索等价但更快）。"""
        rows, cols = state.rows, state.cols
        head = state.player_body[0]
        length = max(1, state.length)
        items: list[tuple[int, float]] = []
        food_v = int(Cell.FOOD)
        power_v = int(Cell.POWER)
        for idx, cell in enumerate(flat):
            if cell == food_v:
                items.append((idx, 1.0))
            elif cell == power_v:
                items.append((idx, 1.6))
        if not items:
            return None, 0.0

        max_dist = int(free_total * 0.45)
        if self.profile == 'high_score':
            if head_space < int(2.5 * length):
                return None, 0.0
            max_dist = max(2, int(free_total * 0.35))
        room_factor = 1.0
        if head_space < 2 * length:
            room_factor = 0.55
        elif head_space < 3 * length:
            room_factor = 0.8

        # 一次 BFS 得到蛇头到全图所有格子的距离（不可穿越 SOLID 与当前蛇身）
        n = rows * cols
        dist = [-1] * n
        start = head[0] * cols + head[1]
        dist[start] = 0
        q = [start]
        qi = 0
        solid = int(Cell.SOLID)
        player = int(Cell.PLAYER)
        while qi < len(q):
            idx = q[qi]
            qi += 1
            nd = dist[idx] + 1
            for nb in nbrs[idx]:
                if dist[nb] != -1:
                    continue
                cell = flat[nb]
                if cell == solid or cell == player:
                    continue
                dist[nb] = nd
                q.append(nb)

        candidates: list[tuple[float, int, float]] = []
        player_v = int(Cell.PLAYER)
        # 冷却中的目标（追了 1.4s 距离都没变小）先跳过
        avoid = {k for k, until in self._avoid_targets.items() if until > self._decide_calls}
        if len(avoid) != len(self._avoid_targets):
            self._avoid_targets = {k: v for k, v in self._avoid_targets.items() if v > self._decide_calls}
        for idx, weight in items:
            d = dist[idx]
            if d < 0 or d > max_dist:
                continue
            if idx in avoid:
                continue
            if state.invincible:
                # 无敌时自己的身体是彩虹色，金/绿段会被误判成 FOOD/POWER：
                # 紧贴蛇身的「食物」一律不当作目标，否则会绕着追自己的尾巴
                r0, c0 = divmod(idx, cols)
                if any(flat[nb] == player_v for nb in nbrs[idx]):
                    continue
            value = weight * 10.0 / (1.0 + d)
            candidates.append((value, idx, weight))
        candidates.sort(key=lambda z: z[0], reverse=True)
        # 目标粘滞：等距食物之间反复切换会让蛇头左右摇摆、吃球过冲；
        # 只要旧目标仍在且未明显更差（新目标价值 >= 旧目标 1.35 倍 + 0.5），沿用旧目标
        sticky_idx = -1
        if self._last_target is not None:
            lr, lc = self._last_target
            if _in_bounds(rows, cols, lr, lc):
                lidx = lr * cols + lc
                if flat[lidx] in (food_v, power_v):
                    for value, idx, _w in candidates:
                        if idx == lidx:
                            sticky_idx = lidx
                            sticky_val = value
                            break
                    else:
                        sticky_val = -1.0
                    if sticky_idx >= 0 and candidates and candidates[0][1] != sticky_idx:
                        if candidates[0][0] < sticky_val * 1.35 + 0.5:
                            candidates.sort(key=lambda z: (z[1] != sticky_idx, -z[0]))
        need_space = min(max(4, length + 1), 6)
        chosen: tuple[tuple[int, int] | None, float] = (None, 0.0)
        chosen_idx = -1
        for _value, idx, weight in candidates:
            r, c = divmod(idx, cols)
            target_space = self._flood_flat(flat, rows, cols, nbrs, r, c, None)
            if target_space < need_space:
                continue
            chosen = ((r, c), min(6.0, weight * 3.6) * room_factor)
            chosen_idx = idx
            break
        # 防死盯：同一目标连续 TARGET_STALL_CALLS 帧最短路距离都没变小 → 冷却一段时间换目标
        if chosen[0] is not None and chosen_idx >= 0:
            d_now = dist[chosen_idx]
            if self._last_target == chosen[0]:
                if d_now < self._target_best_dist:
                    self._target_best_dist = d_now
                    self._target_stall = 0
                else:
                    self._target_stall += 1
                    if self._target_stall >= TARGET_STALL_CALLS:
                        self._avoid_targets[chosen_idx] = self._decide_calls + TARGET_AVOID_CALLS
                        self._target_stall = 0
                        self._target_best_dist = 10 ** 6
            else:
                self._target_best_dist = d_now
                self._target_stall = 0
        self._last_target = chosen[0]
        return chosen

    def _pick_target(self, state: SnakeState, free_total: int,
                     head_space: int | None = None) -> tuple[tuple[int, int] | None, float]:
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        length = max(1, state.length)
        if head_space is None:
            head_space = self._flood_fill(grid, rows, cols, head[0], head[1])

        items: list[tuple[tuple[int, int], float]] = []
        for r in range(rows):
            for c in range(cols):
                cell = int(grid[r][c])
                if cell == int(Cell.FOOD):
                    items.append(((r, c), 1.0))
                elif cell == int(Cell.POWER):
                    items.append(((r, c), 1.6))
        if not items:
            return None, 0.0

        max_dist = int(free_total * 0.45)
        if self.profile == 'high_score':
            # 高分保守流：空间不够宽裕时宁可环游保命，不冒险绕远吃道具
            if head_space < int(2.5 * length):
                return None, 0.0
            max_dist = max(2, int(free_total * 0.35))

        # 空间越紧张，追道具权重越低；开阔时优先得分/成长
        room_factor = 1.0
        if head_space < 2 * length:
            room_factor = 0.55
        elif head_space < 3 * length:
            room_factor = 0.8

        best: tuple[tuple[int, int] | None, float] = (None, 0.0)
        best_value = 0.0
        for pos, weight in items:
            d = self._bfs_distance(grid, rows, cols, head, pos)
            if d is None or d > max_dist:
                continue
            # 目标点必须有足够回旋空间，避免追到口袋里的道具后无路可走
            target_space = self._flood_fill(grid, rows, cols, pos[0], pos[1])
            if target_space < min(max(4, length + 1), 6):
                continue
            value = weight * 10.0 / (1.0 + d)
            if value > best_value:
                best_value = value
                best = (pos, min(6.0, weight * 3.6) * room_factor)
        return best

    def _flood_fill_after_move(self, grid: list[list[int]], rows: int, cols: int,
                               sr: int, sc: int, tail_freed: tuple[int, int] | None) -> int:
        """模拟走一步后的可达空间：起点视为新蛇头，本步腾出的尾格按空格处理。"""
        if not _in_bounds(rows, cols, sr, sc):
            return 0
        visited = [[False] * cols for _ in range(rows)]
        dq: deque[tuple[int, int]] = deque([(sr, sc)])
        visited[sr][sc] = True
        cnt = 0
        while dq:
            r, c = dq.popleft()
            cnt += 1
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or visited[nr][nc]:
                    continue
                cell = int(grid[nr][nc])
                if cell == int(Cell.SOLID):
                    continue
                if cell == int(Cell.PLAYER) and (nr, nc) != tail_freed:
                    continue
                visited[nr][nc] = True
                dq.append((nr, nc))
        return cnt

    @staticmethod
    def _run_len(flat: list[int], rows: int, cols: int, r: int, c: int, d: int) -> int:
        """从 (r,c) 沿方向 d 连续可通行格数（含 (r,c) 本身；遇 SOLID / 蛇身 / 出界即停）。"""
        dr, dc = DIR_VEC[int(d)]
        n = 0
        while _in_bounds(rows, cols, r, c):
            cell = flat[r * cols + c]
            if cell not in (int(Cell.EMPTY), int(Cell.FOOD), int(Cell.POWER)):
                break
            n += 1
            r += dr
            c += dc
        return n

    @staticmethod
    def _open_exit_count(grid: list[list[int]], rows: int, cols: int,
                         sr: int, sc: int, forbid_dir: int,
                         tail: tuple[int, int]) -> int:
        """站在 (sr, sc)、不能再往 forbid_dir 反向走时，下一步还有几个可走方向。"""
        cnt = 0
        for d in range(4):
            if d == forbid_dir:
                continue
            dr, dc = DIR_VEC[d]
            nr, nc = sr + dr, sc + dc
            if not _in_bounds(rows, cols, nr, nc):
                continue
            cell = int(grid[nr][nc])
            if cell == int(Cell.SOLID):
                continue
            if cell == int(Cell.PLAYER) and (nr, nc) != tail:
                continue
            cnt += 1
        return cnt

    # ------------------------------------------------------------ 特殊 profile
    def _decide_wall_crash(self, state: SnakeState, avoid_food: bool) -> SnakeAction:
        """朝最近的边界直线前进（不回头），用于「短小精悍 / 禁止通行」。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        cur_dir = int(state.direction)
        best_dir: int | None = None
        best_val = 1e18
        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                # 直接撞边界：最优（一步结束）
                return SnakeAction(turn_to=None if d == cur_dir else d, reason='wall_edge')
            if int(grid[nr][nc]) == int(Cell.PLAYER) and (nr, nc) != state.player_body[-1]:
                continue
            if int(grid[nr][nc]) == int(Cell.SOLID):
                continue
            val = float(self._steps_to_wall(state, (nr, nc), d))
            if avoid_food and int(grid[nr][nc]) in (int(Cell.FOOD), int(Cell.POWER)):
                val += 5.0
            if val < best_val:
                best_val = val
                best_dir = d
        if best_dir is None:
            return SnakeAction(reason='no_legal_move')
        return SnakeAction(turn_to=None if best_dir == cur_dir else best_dir, reason='wall_crash')

    def _steps_to_wall(self, state: SnakeState, pos: tuple[int, int], d: int) -> int:
        """沿方向 d 距最近边界（走出棋盘）的步数。"""
        r, c = pos
        if d == Dir.UP:
            return r + 1
        if d == Dir.DOWN:
            return state.rows - r
        if d == Dir.LEFT:
            return c + 1
        return state.cols - c

    def _decide_enemy_crash(self, state: SnakeState) -> SnakeAction:
        """朝最近的 SOLID 目标前进（不回头、不避障），用于「冤家路窄」。"""
        rows, cols, grid = state.rows, state.cols, state.grid
        head = state.player_body[0]
        cur_dir = int(state.direction)
        best_dir: int | None = None
        best_d = 10 ** 9
        for d in range(4):
            if d == OPPOSITE[cur_dir]:
                continue
            dr, dc = DIR_VEC[d]
            nr, nc = head[0] + dr, head[1] + dc
            if not _in_bounds(rows, cols, nr, nc):
                continue
            cell = int(grid[nr][nc])
            if cell == int(Cell.SOLID):
                return SnakeAction(turn_to=None if d == cur_dir else d, reason='enemy_adjacent')
            if cell == int(Cell.PLAYER) and (nr, nc) != state.player_body[-1]:
                continue
            dist = self._bfs_distance(grid, rows, cols, (nr, nc), None, target_cell=int(Cell.SOLID))
            if dist is not None and dist < best_d:
                best_d = dist
                best_dir = d
        if best_dir is None:
            return SnakeAction(reason='no_enemy')
        return SnakeAction(turn_to=None if best_dir == cur_dir else best_dir, reason='enemy_hunt')

    # ------------------------------------------------------------ 图搜索工具
    @staticmethod
    def _count_free(grid: list[list[int]], rows: int, cols: int) -> int:
        cnt = 0
        for r in range(rows):
            row = grid[r]
            for c in range(cols):
                if _passable(int(row[c])):
                    cnt += 1
        return max(1, cnt)

    def _flood_fill(self, grid: list[list[int]], rows: int, cols: int, sr: int, sc: int) -> int:
        """从 (sr, sc) 出发可达的「可通行格」数量（起点本身可通行才算）。"""
        if not _in_bounds(rows, cols, sr, sc):
            return 0
        start_cell = int(grid[sr][sc])
        if start_cell == int(Cell.SOLID):
            return 0
        visited = [[False] * cols for _ in range(rows)]
        dq: deque[tuple[int, int]] = deque()
        visited[sr][sc] = True
        dq.append((sr, sc))
        cnt = 0
        while dq:
            r, c = dq.popleft()
            cnt += 1
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or visited[nr][nc]:
                    continue
                cell = int(grid[nr][nc])
                if cell == int(Cell.SOLID):
                    continue
                if cell == int(Cell.PLAYER) and not (nr == sr and nc == sc):
                    # 己身（包括起点之外的蛇身）视为障碍
                    continue
                visited[nr][nc] = True
                dq.append((nr, nc))
        return cnt

    def _bfs_distance(
        self,
        grid: list[list[int]],
        rows: int,
        cols: int,
        start: tuple[int, int],
        goal: tuple[int, int] | None,
        target_cell: int | None = None,
    ) -> int | None:
        """BFS 最短路长度（可走 EMPTY/FOOD/POWER，其余视为障碍）。"""
        if goal is not None and start == goal:
            return 0
        sr, sc = start
        if not _in_bounds(rows, cols, sr, sc):
            return None
        visited = [[False] * cols for _ in range(rows)]
        dq: deque[tuple[int, int, int]] = deque()
        visited[sr][sc] = True
        dq.append((sr, sc, 0))
        while dq:
            r, c, d = dq.popleft()
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or visited[nr][nc]:
                    continue
                cell = int(grid[nr][nc])
                if goal is not None and (nr, nc) == goal:
                    return d + 1
                if target_cell is not None and cell == target_cell:
                    return d + 1
                if cell == int(Cell.SOLID) or cell == int(Cell.PLAYER):
                    # 允许穿过（蛇身会移动），不推广
                    continue
                visited[nr][nc] = True
                dq.append((nr, nc, d + 1))
        return None

    def _bfs_dist_map(
        self,
        grid: list[list[int]],
        rows: int,
        cols: int,
        goal: tuple[int, int],
    ) -> list[list[int]]:
        """从目标出发的反向 BFS 距离图（不可达为 -1）。"""
        dist = [[-1] * cols for _ in range(rows)]
        gr, gc = goal
        if not _in_bounds(rows, cols, gr, gc):
            return dist
        dist[gr][gc] = 0
        dq: deque[tuple[int, int]] = deque([(gr, gc)])
        while dq:
            r, c = dq.popleft()
            for dr, dc in DIR_VEC:
                nr, nc = r + dr, c + dc
                if not _in_bounds(rows, cols, nr, nc) or dist[nr][nc] != -1:
                    continue
                cell = int(grid[nr][nc])
                if cell == int(Cell.SOLID):
                    continue
                dist[nr][nc] = dist[r][c] + 1
                dq.append((nr, nc))
        return dist