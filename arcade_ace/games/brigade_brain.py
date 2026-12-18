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
    """相对玩家的威胁向量（归一化屏幕坐标，dx 右正，dy 下正）。

    vdx/vdy 为归一化速度（每秒屏幕比例），可选；有速度时按 0.18s 提前量预判落点。
    """

    dx: float
    dy: float
    weight: float = 1.0
    vdx: float = 0.0
    vdy: float = 0.0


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
            px, py = self._predict(t)
            d = math.hypot(px, py)
            if d < nearest_d:
                nearest_d = d
                nearest = t

        # 无威胁且无拾取物：保持不动（避免瞎跑）
        if nearest is None and not state.pickups:
            return BrigadeMove(0, 0, 0.0, 'idle')

        # 被两只以上敌群夹击时，评估是否翻转绕行方向，避免被逼进角落
        if nearest is not None and nearest_d <= 0.24 and len(state.threats) >= 2:
            cur_best = max(self._score_dir(d, state, nearest, nearest_d, self._orbit_sign)
                           for d in DIRS_8)
            alt_best = max(self._score_dir(d, state, nearest, nearest_d, -self._orbit_sign)
                           for d in DIRS_8)
            if alt_best > cur_best + 0.18:
                self._orbit_sign = -self._orbit_sign

        best = BrigadeMove(reason='none')
        best_score = -1e18
        last = self._last_dir

        for dx, dy in DIRS_8:
            score = self._score_dir((dx, dy), state, nearest, nearest_d, self._orbit_sign)
            if score > best_score:
                best_score = score
                best = BrigadeMove(dx, dy, score, 'kite')

        # 迟滞：新方向必须明显优于旧方向
        if last != (0, 0) and (best.dx, best.dy) != last:
            last_score = self._score_dir(last, state, nearest, nearest_d, self._orbit_sign)
            if best_score < last_score + HYSTERESIS:
                best = BrigadeMove(last[0], last[1], last_score, 'hold')

        self._last_dir = (best.dx, best.dy)
        return best

    @staticmethod
    def _predict(t: Threat, lead: float = 0.18) -> tuple[float, float]:
        """按速度前推的威胁相对位置（无速度时就是当前位置）。"""
        return t.dx + t.vdx * lead, t.dy + t.vdy * lead

    def _score_dir(
        self,
        d: tuple[int, int],
        state: BrigadeBattleState,
        nearest: Threat | None,
        nearest_d: float,
        orbit_sign: int | None = None,
    ) -> float:
        dx, dy = d
        if dx == 0 and dy == 0:
            return -1e18
        sign = self._orbit_sign if orbit_sign is None else orbit_sign
        norm = math.hypot(dx, dy)
        ux, uy = dx / norm, dy / norm
        score = 0.0
        predicted: list[tuple[float, float, float]] = []

        for t in state.threats:
            px, py = self._predict(t)
            dd = math.hypot(px, py) + 1e-6
            w = max(0.05, t.weight)
            predicted.append((px, py, w))
            if dd > THREAT_RADIUS:
                continue
            align = (px * ux + py * uy) / dd  # >0 表示朝威胁走
            score -= w * (0.9 / (dd + 0.14))
            if align > 0:
                score -= w * align * 2.2 / (dd + 0.12)
            # 走一步后的新距离：靠近威胁额外惩罚，远离给予少量奖励（鼓励拉开空间）
            nx, ny = px - ux * 0.06, py - uy * 0.06
            nd = math.hypot(nx, ny) + 1e-6
            closing = dd - nd
            if closing > 0:
                score -= w * closing * 5.0 / (dd + 0.10)
            else:
                score += w * min(-closing, 0.06) * 0.8 / (dd + 0.18)

        # 拾取物吸引：高危险区的掉落不贪，先保命
        for p in state.pickups:
            dd = math.hypot(p.dx, p.dy) + 1e-6
            if dd > PICKUP_RADIUS:
                continue
            risk = 0.0
            for px, py, w in predicted:
                if abs(px) <= 0.16 and abs(py) <= 0.16 and math.hypot(px - p.dx, py - p.dy) < 0.16:
                    risk += 0.55 * w
            gain = max(0.15, 1.0 - min(0.85, risk))
            align = (p.dx * ux + p.dy * uy) / dd
            if align > 0:
                score += p.weight * gain * align * 1.1 / (dd + 0.22)

        # 切向绕行（绕最近威胁的切线方向）
        if nearest is not None and nearest_d <= THREAT_RADIUS + 0.1:
            npx, npy = self._predict(nearest)
            nd = math.hypot(npx, npy) + 1e-6
            tx, ty = -npy / nd, npx / nd
            score += ORBIT_WEIGHT * (tx * ux + ty * uy) * sign

        # 同向惯性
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
    owned_names: list[str] = field(default_factory=list)
    wave: int = 0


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

        # 1) 打分并过滤买不起 / 权重不够的商品（含流派羁绊、已有道具联动与波次时机）
        scored: list[tuple[float, int, int]] = []  # (weight, price, index)
        for item in state.items:
            if item.price < 0 or item.price > state.coins:
                continue
            w = self._score_item(item, state)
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

        # 3) 刷新：本轮没买到任何东西时按约束刷新；拥有羽毛笔（刷新费递减引擎）时
        #    即使本轮买到核心，也允许在金币充裕的情况下额外刷新找联动件。
        bought_any = len(result.buy_indices) > 0
        owned = list(state.owned_names or [])
        feather = any('羽毛笔' in n for n in owned)
        cost_ratio = MAX_REFRESH_COST_RATIO if not bought_any else 0.5
        can_refresh = (
            state.refresh_count < self.max_refresh
            and remaining >= state.refresh_cost
            and state.refresh_cost <= max(1, int(state.coins * cost_ratio))
        )
        if bought_any:
            can_refresh = can_refresh and feather and state.refresh_count < self.max_refresh + 1
        if can_refresh:
            result.refresh = True
            result.reasons.append(f'refresh(cost={state.refresh_cost},count={state.refresh_count})')
        else:
            result.leave = True
            result.reasons.append('leave')
        return result

    def _score_item(self, item: ShopItem, state: ShopState) -> float:
        """基础关键词权重 + 联动/波次时机修正。"""
        w, _key = score_item_name(self.profile, item.name)
        if w <= 0.0:
            return 0.0
        name = item.name or ''
        owned = list(state.owned_names or [])
        wave = max(0, int(state.wave or 0))
        has = lambda kw: any(kw in o for o in owned)

        # 羽毛笔 + 眯眼狐：刷新费越低伤害越高，是通吃的经济/输出联动
        if '眯眼狐' in name and has('羽毛笔'):
            w += 2.5
        # 便当盒：越早买复利次数越多
        if '便当盒' in name:
            if 0 <= wave <= 2:
                w += 1.5
            elif wave >= 6:
                w -= 1.0
        # 希望/噩梦：后期大件，前期不急着买
        if '希望' in name or '噩梦' in name:
            if wave >= 5:
                w += 1.5
            elif 0 < wave <= 2:
                w -= 0.8
        # 小白菜：第 3 棵合成二级、第 5 棵触发折扣，卡在关键节点前加价
        if '小白菜' in name:
            cnt = sum(1 for o in owned if '小白菜' in o)
            if cnt in (2, 4):
                w += 1.6
            elif cnt >= 5:
                w -= 1.0
        if '橙悦' in name and has('小白菜'):
            w += 0.8
        # 前期防御装提高容错；后期补胆怯等残局生存件
        if '护颈环' in name and 0 <= wave <= 2:
            w += 0.6
        if '胆怯' in name and wave >= 5:
            w += 1.2
        if '贪婪' in name and wave >= 4:
            w -= 0.8
        return w