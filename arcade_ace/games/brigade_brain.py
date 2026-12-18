"""怪奇旅伴策略算法（纯 Python，无第三方/主程序依赖，可独立单测）。

包含两部分：
1. BrigadeBrain —— 战斗阶段走位风筝（势场法 + 切向绕行 + 方向迟滞）；
2. ShopPlanner  —— 商店阶段 Planner（按流派关键词优先级购买，带刷新次数/代价约束）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..data.shop_priority import score_item_name

# 商店购买：命中关键词的最低权重（低于此值不自动购买）
MIN_BUY_WEIGHT = 5.0
# 刷新代价不得超过当前金币的比例
MAX_REFRESH_COST_RATIO = 0.6


# ============================================================ 战斗走位
@dataclass
class Threat:
    """相对玩家的威胁向量（归一化屏幕坐标，dx 右正，dy 下正）。"""

    dx: float
    dy: float
    weight: float = 1.0


@dataclass
class Pickup:
    """相对玩家的拾取物向量。"""

    dx: float
    dy: float
    weight: float = 1.0


@dataclass
class BrigadeBattleState:
    threats: list[Threat] = field(default_factory=list)
    pickups: list[Pickup] = field(default_factory=list)
    wave: int = 0
    frame_id: int = 0


@dataclass
class BrigadeMove:
    dx: int = 0
    dy: int = 0
    score: float = 0.0
    reason: str = ''


DIRS_8: tuple[tuple[int, int], ...] = (
    (0, -1), (1, -1), (1, 0), (1, 1),
    (0, 1), (-1, 1), (-1, 0), (-1, -1),
)

THREAT_RADIUS = 0.42
PICKUP_RADIUS = 0.45
HYSTERESIS = 0.15
ORBIT_WEIGHT = 0.30
SAME_DIR_BONUS = 0.25


class BrigadeBrain:
    """势场走位：背离敌群、靠近拾取物、绕最近敌群切向游走。"""

    def __init__(self, orbit_sign: int = 1) -> None:
        self._last_dir: tuple[int, int] = (0, 0)
        self._orbit_sign: int = 1 if orbit_sign >= 0 else -1

    def flip_orbit(self) -> None:
        """切换绕行方向（长时间绕圈后调用，避免被逼入角落）。"""
        self._orbit_sign = -self._orbit_sign

    def decide(self, state: BrigadeBattleState) -> BrigadeMove:
        # 最近威胁：决定切向方向
        nearest: Threat | None = None
        nearest_d = 1e9
        for t in state.threats:
            d = math.hypot(t.dx, t.dy)
            if d < nearest_d:
                nearest_d = d
                nearest = t

        # 无威胁且无拾取物：保持不动（避免瞎跑）
        if nearest is None and not state.pickups:
            return BrigadeMove(0, 0, 0.0, 'idle')

        best = BrigadeMove(reason='none')
        best_score = -1e18
        last = self._last_dir

        for dx, dy in DIRS_8:
            norm = math.hypot(dx, dy)
            ux, uy = dx / norm, dy / norm
            score = 0.0

            # 1) 威胁排斥
            for t in state.threats:
                d = math.hypot(t.dx, t.dy) + 1e-6
                if d > THREAT_RADIUS:
                    continue
                align = (t.dx * ux + t.dy * uy) / d  # >0 表示朝威胁走
                w = max(0.05, t.weight)
                score -= w * (0.9 / (d + 0.14))
                if align > 0:
                    score -= w * align * 2.2 / (d + 0.12)

            # 2) 拾取物吸引
            for p in state.pickups:
                d = math.hypot(p.dx, p.dy) + 1e-6
                if d > PICKUP_RADIUS:
                    continue
                align = (p.dx * ux + p.dy * uy) / d
                if align > 0:
                    score += p.weight * align * 1.1 / (d + 0.22)

            # 3) 切向绕行（绕最近威胁的切线方向）
            if nearest is not None and nearest_d <= THREAT_RADIUS + 0.1:
                tx, ty = -nearest.dy / (nearest_d + 1e-6), nearest.dx / (nearest_d + 1e-6)
                tangent_align = (tx * ux + ty * uy) * self._orbit_sign
                score += ORBIT_WEIGHT * tangent_align

            # 4) 方向迟滞 / 同向惯性
            if (dx, dy) == last:
                score += SAME_DIR_BONUS

            if score > best_score:
                best_score = score
                best = BrigadeMove(dx, dy, score, 'kite')

        # 迟滞：新方向必须明显优于旧方向
        if last != (0, 0) and (best.dx, best.dy) != last:
            last_score = self._score_dir(last, state, nearest, nearest_d)
            if best_score < last_score + HYSTERESIS:
                best = BrigadeMove(last[0], last[1], last_score, 'hold')

        self._last_dir = (best.dx, best.dy)
        return best

    def _score_dir(
        self,
        d: tuple[int, int],
        state: BrigadeBattleState,
        nearest: Threat | None,
        nearest_d: float,
    ) -> float:
        dx, dy = d
        if dx == 0 and dy == 0:
            return -1e18
        norm = math.hypot(dx, dy)
        ux, uy = dx / norm, dy / norm
        score = 0.0
        for t in state.threats:
            dd = math.hypot(t.dx, t.dy) + 1e-6
            if dd > THREAT_RADIUS:
                continue
            align = (t.dx * ux + t.dy * uy) / dd
            w = max(0.05, t.weight)
            score -= w * (0.9 / (dd + 0.14))
            if align > 0:
                score -= w * align * 2.2 / (dd + 0.12)
        for p in state.pickups:
            dd = math.hypot(p.dx, p.dy) + 1e-6
            if dd > PICKUP_RADIUS:
                continue
            align = (p.dx * ux + p.dy * uy) / dd
            if align > 0:
                score += p.weight * align * 1.1 / (dd + 0.22)
        if nearest is not None and nearest_d <= THREAT_RADIUS + 0.1:
            tx, ty = -nearest.dy / (nearest_d + 1e-6), nearest.dx / (nearest_d + 1e-6)
            score += ORBIT_WEIGHT * (tx * ux + ty * uy) * self._orbit_sign
        if d == self._last_dir:
            score += SAME_DIR_BONUS
        return score


# ============================================================ 商店 Planner
@dataclass
class ShopItem:
    name: str
    price: int
    index: int = 0
    tier: str = ''


@dataclass
class ShopState:
    coins: int
    items: list[ShopItem] = field(default_factory=list)
    refresh_cost: int = 2
    refresh_count: int = 0
    altar: bool = False


@dataclass
class ShopPlan:
    buy_indices: list[int] = field(default_factory=list)
    refresh: bool = False
    leave: bool = False
    reasons: list[str] = field(default_factory=list)


class ShopPlanner:
    """商店购买/刷新/离开决策。"""

    def __init__(self, profile: str = 'balanced', auto_shop: bool = True, max_refresh: int = 2) -> None:
        self.profile: str = profile
        self.auto_shop: bool = bool(auto_shop)
        self.max_refresh: int = max(0, int(max_refresh))

    def plan(self, state: ShopState) -> ShopPlan:
        result = ShopPlan()
        if not self.auto_shop:
            result.leave = True
            result.reasons.append('auto_shop_off')
            return result

        # 1) 打分并过滤买不起 / 权重不够的商品
        scored: list[tuple[float, int, int]] = []  # (weight, price, index)
        for item in state.items:
            if item.price < 0 or item.price > state.coins:
                continue
            w, key = score_item_name(self.profile, item.name)
            if w < MIN_BUY_WEIGHT:
                continue
            scored.append((w, item.price, item.index))
        # 权重高优先；同权重便宜的优先
        scored.sort(key=lambda x: (-x[0], x[1]))

        # 2) 模拟花费，买得起就买
        remaining = state.coins
        for w, price, idx in scored:
            if price <= remaining:
                result.buy_indices.append(idx)
                remaining -= price
                result.reasons.append(f'buy#{idx}(w={w:.1f},price={price})')

        # 3) 刷新：本轮没买到任何东西，且刷新次数与代价都在约束内
        can_refresh = (
            len(result.buy_indices) == 0
            and state.refresh_count < self.max_refresh
            and remaining >= state.refresh_cost
            and state.refresh_cost <= max(1, int(state.coins * MAX_REFRESH_COST_RATIO))
        )
        if can_refresh:
            result.refresh = True
            result.reasons.append(f'refresh(cost={state.refresh_cost},count={state.refresh_count})')
        else:
            result.leave = True
            result.reasons.append('leave')
        return result