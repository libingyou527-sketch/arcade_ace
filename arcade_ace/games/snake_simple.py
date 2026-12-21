"""蛇对蛇「极简策略」对照版（0.3.9 S13；独立模块，默认不接入运行，仅供对比/回退）。

对照对象：`snake_brain.SnakeBrain`（1066 行：目标粘滞 / 洪泛空间 / 边界特判 / 敌头预判 /
加速确认与保持 / 防死盯 / 多 profile / 追踪器耦合）。本模块把「一帧该往哪走」压到一条闭环（~110 行）：

  1. 合法方向 = 当前朝向 / 左转 / 右转（蛇不能反向）；
  2. 淘汰「下一格会死」的方向：越界、SOLID、自己身体（grid 的 PLAYER）；敌蛇头及其正前方 1 格
     降权（不硬禁，走投无路时仍可穿）；
  3. 目标 = 最近的金豆/道具（一次 BFS 距离图）；下一格就能吃到 → 大加分；
  4. 其余按「走一步后能到达的空格数（洪泛，封顶 60 格）」选，分高者胜，同分直行优先；
  5. 加速 = 直行方向已胜出且正前方 4 格净空。

**没有任何持久状态**：不依赖 tracker / 相位 / 门控 / 兜底 / 历史帧。时序（何时按键）由操作层负责。
"""

from __future__ import annotations

from collections import deque

from .snake_brain import (CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, DIR_VEC, OPPOSITE,
                          SnakeAction, SnakeState)

STRAIGHT_BONUS = 0.30     # 同分直行优先
FOOD_BONUS = 6.0          # 下一格是 FOOD
POWER_BONUS = 8.0         # 下一格是 POWER
GOAL_WEIGHT = 0.70        # 离最近金豆每远 1 格的扣分
ENEMY_PENALTY = 12.0      # 下一格在敌头威胁区（敌头所在格 / 敌头前方 2 格）
LOOKAHEAD_PENALTY = 1.20  # 直行时前方第 2 格是障碍 / 敌头威胁区
SPACE_WEIGHT = 0.05       # 每 1 格可达空间
SPACE_CAP = 60
BOOST_RAY = 4             # 直行净空 ≥ 4 格才按住加速
TURN_COST = 0.05
ENEMY_AHEAD = 2           # 敌头前方 2 格算威胁


def _in(rows: int, cols: int, r: int, c: int) -> bool:
    return 0 <= r < rows and 0 <= c < cols


def _blocked(state: SnakeState, r: int, c: int) -> bool:
    cell = int(state.grid[r][c])
    return cell == CELL_SOLID or cell == CELL_PLAYER


def _flood(state: SnakeState, sr: int, sc: int) -> int:
    """从 (sr, sc) 出发只走可通行格能到达的格数（不含起点，封顶 SPACE_CAP）。"""
    rows, cols = state.rows, state.cols
    seen = {(sr, sc)}
    dq = deque([(sr, sc)])
    n = 0
    while dq and n < SPACE_CAP:
        r, c = dq.popleft()
        for dr, dc in DIR_VEC:
            nr, nc = r + dr, c + dc
            if not _in(rows, cols, nr, nc) or (nr, nc) in seen:
                continue
            if _blocked(state, nr, nc):
                continue
            seen.add((nr, nc))
            dq.append((nr, nc))
            n += 1
    return n


def _dist_from_goal(state: SnakeState) -> dict[tuple[int, int], int]:
    """多源 BFS：从所有 FOOD/POWER 出发，到每个可通行格的步数（不可达格不出现）。"""
    rows, cols = state.rows, state.cols
    dist: dict[tuple[int, int], int] = {}
    dq: deque[tuple[int, int]] = deque()
    for r in range(rows):
        for c in range(cols):
            cell = int(state.grid[r][c])
            if cell in (CELL_FOOD, CELL_POWER):
                dist[(r, c)] = 0
                dq.append((r, c))
    while dq:
        r, c = dq.popleft()
        for dr, dc in DIR_VEC:
            nr, nc = r + dr, c + dc
            if not _in(rows, cols, nr, nc):
                continue
            if (nr, nc) in dist or _blocked(state, nr, nc):
                continue
            dist[(nr, nc)] = dist[(r, c)] + 1
            dq.append((nr, nc))
    return dist


def _enemy_danger(state: SnakeState) -> set[tuple[int, int]]:
    """敌蛇头所在格 + 它正前方 1~2 格（方向未知就不算前方）。"""
    rows, cols = state.rows, state.cols
    out: set[tuple[int, int]] = set()
    for head in getattr(state, 'enemy_heads', ()) or ():
        er, ec, ed = int(head[0]), int(head[1]), int(head[2])
        if not _in(rows, cols, er, ec):
            continue
        out.add((er, ec))
        if 0 <= ed < 4:
            dr, dc = DIR_VEC[ed]
            for k in range(1, ENEMY_AHEAD + 1):
                if _in(rows, cols, er + dr * k, ec + dc * k):
                    out.add((er + dr * k, ec + dc * k))
    return out


def simple_decide(state: SnakeState) -> SnakeAction:
    """一帧决策（无状态）：返回转向/加速。turn_to=None 表示保持当前朝向。"""
    if not state.player_body:
        return SnakeAction(None, False, None, 'simple_no_body')
    rows, cols = state.rows, state.cols
    hr, hc = state.player_body[0]
    if not _in(rows, cols, hr, hc):
        return SnakeAction(None, False, None, 'simple_head_oob')
    cur = int(state.direction)
    if not 0 <= cur < 4:
        cur = 0
    danger = _enemy_danger(state)
    goal_dist = _dist_from_goal(state)
    best_d: int | None = None
    best_score = -1e9
    for d in (cur, (cur + 1) % 4, (cur + 3) % 4):
        if d == OPPOSITE[cur]:
            continue
        dr, dc = DIR_VEC[d]
        nr, nc = hr + dr, hc + dc
        if not _in(rows, cols, nr, nc) or _blocked(state, nr, nc):
            continue
        cell = int(state.grid[nr][nc])
        score = 0.0
        if cell == CELL_FOOD:
            score += FOOD_BONUS
        elif cell == CELL_POWER:
            score += POWER_BONUS
        gd = goal_dist.get((nr, nc))
        if gd is not None:
            score -= GOAL_WEIGHT * gd     # 离最近金豆越远越扣分
        score += SPACE_WEIGHT * _flood(state, nr, nc)
        if (nr, nc) in danger and not state.invincible:
            score -= ENEMY_PENALTY
        if d == cur:
            score += STRAIGHT_BONUS
            # 直行但前面第 2 格撞墙/撞身/进敌头威胁区 → 现在就该转，别等快撞了再转
            rr2, cc2 = hr + dr * 2, hc + dc * 2
            if not _in(rows, cols, rr2, cc2) or _blocked(state, rr2, cc2) \
                    or ((rr2, cc2) in danger and not state.invincible):
                score -= LOOKAHEAD_PENALTY
        else:
            score -= TURN_COST
        if score > best_score:
            best_score = score
            best_d = d
    if best_d is None:
        return SnakeAction(None, False, None, 'simple_no_safe_dir')
    # 加速：直行已是最优方向，且正前方 BOOST_RAY 格全净空
    boost = False
    if best_d == cur:
        boost = True
        for k in range(1, BOOST_RAY + 1):
            rr, cc = hr + DIR_VEC[cur][0] * k, hc + DIR_VEC[cur][1] * k
            if not _in(rows, cols, rr, cc) or _blocked(state, rr, cc) or (rr, cc) in danger:
                boost = False
                break
    return SnakeAction(turn_to=best_d if best_d != cur else None, boost=boost, target=None, reason='simple')