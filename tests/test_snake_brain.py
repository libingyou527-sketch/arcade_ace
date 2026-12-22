"""蛇对蛇策略算法单元测试（纯标准库 unittest）。"""

from __future__ import annotations

import unittest
from unittest import mock

from arcade_ace.games.snake_brain import (Cell, Dir, SnakeBrain, SnakeState, escape_dir, invincible_straight_turn,
                                          lookahead_blocked, next_cell_blocked, pick_safety_head,
                                          safety_cell_blocked, safety_turn, safety_turn_one, shift_state_one_cell,
                                          wall_blocked, wall_lookahead_blocked, wall_safety_turn)


def make_state(rows: int, cols: int, body: list[tuple[int, int]], direction: int,
               extra: dict[tuple[int, int], int] | None = None,
               invincible: bool = False) -> SnakeState:
    grid = [[int(Cell.EMPTY)] * cols for _ in range(rows)]
    for r, c in body:
        grid[r][c] = int(Cell.PLAYER)
    for (r, c), cell in (extra or {}).items():
        grid[r][c] = int(cell)
    return SnakeState(rows=rows, cols=cols, grid=grid, player_body=list(body),
                      direction=int(direction), invincible=invincible)


class TestSnakeBrain(unittest.TestCase):

    def test_no_reverse(self) -> None:
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT)
        action = SnakeBrain('balanced').decide(state)
        self.assertNotEqual(action.turn_to, int(Dir.LEFT))
        self.assertIn(action.turn_to, (None, int(Dir.UP), int(Dir.RIGHT), int(Dir.DOWN)))

    def test_tail_cell_enterable(self) -> None:
        # 2x2 棋盘蛇占满 4 格：头 (0,0) 朝左，唯一合法着法是进入即将腾出的尾格 (1,0)
        state = make_state(2, 2, [(0, 0), (0, 1), (1, 1), (1, 0)], Dir.LEFT)
        action = SnakeBrain('balanced').decide(state)
        self.assertEqual(action.turn_to, int(Dir.DOWN))

    def test_prefers_larger_space(self) -> None:
        # 向上是 1 格口袋（四周被墙封死），向下是 10 格开阔区 → 必须向下
        extra = {
            (2, 1): int(Cell.SOLID), (2, 0): int(Cell.SOLID),
            (0, 2): int(Cell.SOLID), (1, 1): int(Cell.SOLID), (1, 3): int(Cell.SOLID),
        }
        state = make_state(5, 5, [(2, 2), (2, 3), (2, 4)], Dir.LEFT, extra=extra)
        action = SnakeBrain('balanced').decide(state)
        self.assertEqual(action.turn_to, int(Dir.DOWN))

    def test_chases_adjacent_food(self) -> None:
        state = make_state(7, 7, [(3, 1), (4, 1), (5, 1)], Dir.UP,
                           extra={(3, 2): int(Cell.FOOD)})
        action = SnakeBrain('balanced').decide(state)
        self.assertEqual(action.turn_to, int(Dir.RIGHT))

    def test_short_life_heads_to_wall(self) -> None:
        state = make_state(9, 9, [(4, 4), (4, 3), (4, 2)], Dir.RIGHT)
        action = SnakeBrain('short_life').decide(state)
        self.assertIn(action.reason, ('wall_crash', 'wall_edge'))
        self.assertTrue(action.turn_to is None or action.turn_to in (0, 1, 2, 3))

    def test_boost_marathon_boosts_in_open_space(self) -> None:
        state = make_state(40, 30, [(20, 10), (20, 9), (20, 8)], Dir.RIGHT)
        action = SnakeBrain('boost_marathon').decide(state)
        self.assertTrue(action.boost)

    def test_invincible_still_never_rams_solid(self) -> None:
        # 0.3.5 硬护栏：哪怕视觉误判成「无敌彩虹态」，也绝不允许朝 SOLID（敌蛇身体/障碍）撞过去
        extra = {(3, 2): int(Cell.SOLID)}
        state = make_state(7, 7, [(3, 3), (4, 3), (5, 3)], Dir.UP, extra=extra, invincible=True)
        action = SnakeBrain('balanced').decide(state)
        self.assertNotEqual(action.turn_to, int(Dir.LEFT))

    def test_enters_wall_adjacent_food_when_side_exit_exists(self) -> None:
        # S36（12-22 14:29 局）：目标 (14,28) 是右墙边最后 1 列的金豆，蛇在 (14,27) 朝右。
        # 旧口径只给 POWER 豁免、对 FOOD 仍按 run<=1 -600 + 直行前瞻 -60 → 在墙边绕 15s 不敢吃。
        state = make_state(25, 29, [(14, 27), (14, 26), (14, 25), (15, 25), (15, 26), (15, 27)],
                           Dir.RIGHT, extra={(14, 28): int(Cell.FOOD)})
        action = SnakeBrain('balanced').decide(state)
        self.assertIn(action.turn_to, (None, int(Dir.RIGHT)))
        self.assertFalse(action.boost)

    def test_no_head_returns_none(self) -> None:
        action = SnakeBrain('balanced').decide(SnakeState(rows=5, cols=5, grid=[[0] * 5 for _ in range(5)]))
        self.assertIsNone(action.turn_to)
        self.assertEqual(action.reason, 'no_head')

    # ------------------------------------------------ 0.3.6 墙前 2 格预警 / 失步保命
    def test_lookahead_blocked_sees_wall_two_cells_ahead(self) -> None:
        # 头在 (0,20) 朝 RIGHT，墙在 col 28：前方 8 格才到墙 → 不预警
        state = make_state(25, 29, [(0, 20), (0, 19), (0, 18)], Dir.RIGHT)
        self.assertFalse(next_cell_blocked(state, int(Dir.RIGHT)))
        self.assertFalse(lookahead_blocked(state, int(Dir.RIGHT), 2))
        # 头在 (0,27)：下一格 (0,28) 空，但再下一格 (0,29) 出界 → 提前 2 格预警
        state = make_state(25, 29, [(0, 27), (0, 26), (0, 25)], Dir.RIGHT)
        self.assertFalse(next_cell_blocked(state, int(Dir.RIGHT)))
        self.assertTrue(lookahead_blocked(state, int(Dir.RIGHT), 2))
        self.assertFalse(lookahead_blocked(state, int(Dir.RIGHT), 1))

    def test_lookahead_blocked_body_and_tail(self) -> None:
        # 紧邻自己身体 → next_cell_blocked 为真
        state = make_state(10, 10, [(5, 5), (4, 5), (4, 6), (5, 6), (5, 7)], Dir.RIGHT)
        self.assertTrue(next_cell_blocked(state, int(Dir.RIGHT)))
        # 下一格空、2 格后是 SOLID → 1 格前瞻不报警、2 格前瞻报警
        state2 = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.DOWN, extra={(7, 5): int(Cell.SOLID)})
        self.assertFalse(next_cell_blocked(state2, int(Dir.DOWN)))
        self.assertTrue(lookahead_blocked(state2, int(Dir.DOWN), 2))
        self.assertFalse(lookahead_blocked(state2, int(Dir.DOWN), 1))
        # 前方紧邻的是即将腾出的尾巴 → 不算阻挡（k==1 尾格豁免）
        state3 = make_state(10, 10, [(5, 5), (5, 4), (6, 4), (6, 5)], Dir.DOWN)
        self.assertFalse(next_cell_blocked(state3, int(Dir.DOWN)))
        self.assertFalse(lookahead_blocked(state3, int(Dir.DOWN), 2))

    def test_escape_dir_never_reverses(self) -> None:
        # 下一格是墙（朝 UP，头在第 0 行），左右都可走 → 返回可走的非反向转向
        state = make_state(10, 10, [(0, 5), (1, 5), (2, 5)], Dir.UP)
        self.assertTrue(next_cell_blocked(state, int(Dir.UP)))
        esc = escape_dir(state, int(Dir.UP))
        self.assertIn(esc, (int(Dir.RIGHT), int(Dir.LEFT)))
        self.assertFalse(next_cell_blocked(state, int(esc)))

    def test_safety_turn_turns_when_blocked_and_none_when_safe(self) -> None:
        # 失步兜底：候选朝向里 LEFT 的前方 (5,4) 是自己身体 → 返回 (LEFT, 逃命方向 DOWN；UP 被 SOLID 挡住)
        extra = {(4, 5): int(Cell.SOLID)}
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT, extra=extra)
        res = safety_turn(state, [int(Dir.RIGHT), int(Dir.LEFT)])
        self.assertIsNotNone(res)
        blocked_dir, esc = res
        self.assertEqual(blocked_dir, int(Dir.LEFT))
        self.assertNotIn(esc, (int(Dir.LEFT), int(Dir.RIGHT)))
        self.assertEqual(esc, int(Dir.DOWN))
        self.assertFalse(next_cell_blocked(state, esc))
        # 候选朝向都安全 → None（不做多余转向）
        self.assertIsNone(safety_turn(state, [int(Dir.RIGHT), int(Dir.DOWN)]))
        # 被围死无处可逃 → None（不硬转）
        dead = make_state(3, 3, [(1, 1), (1, 0), (0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (2, 1), (2, 0)], Dir.UP)
        self.assertIsNone(safety_turn(dead, [int(Dir.UP)]))

    def test_predicts_enemy_head_and_avoids_head_on(self) -> None:
        state = make_state(7, 7, [(3, 3), (4, 3), (5, 3)], Dir.UP)
        state.enemy_heads = [(3, 4, int(Dir.LEFT))]  # 敌头在右侧且向左移动，预测会撞上来
        action = SnakeBrain('balanced').decide(state)
        self.assertNotEqual(action.turn_to, int(Dir.RIGHT))

    def test_high_score_boosts_only_when_safe_and_chasing(self) -> None:
        state = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT,
                           extra={(10, 12): int(Cell.FOOD)})
        action = SnakeBrain('high_score').decide(state)
        self.assertEqual(action.turn_to, None)
        self.assertTrue(action.boost)
        idle = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT)
        self.assertFalse(SnakeBrain('high_score').decide(idle).boost)

    def test_boost_requires_clear_ray_ahead(self) -> None:
        # 正前方 2 格有障碍：即使空间充足也要先减速准备转向，不得加速撞死
        state = make_state(30, 30, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT,
                           extra={(10, 8): int(Cell.SOLID)})
        self.assertFalse(SnakeBrain('balanced').decide(state).boost)
        self.assertFalse(SnakeBrain('boost_marathon').decide(state).boost)
        near_wall = make_state(30, 30, [(10, 26), (10, 25), (10, 24)], Dir.RIGHT)
        self.assertFalse(SnakeBrain('balanced').decide(near_wall).boost)

    def test_invincible_phase_disables_boost(self) -> None:
        state = make_state(40, 30, [(20, 10), (20, 9), (20, 8)], Dir.RIGHT, invincible=True)
        self.assertFalse(SnakeBrain('boost_marathon').decide(state).boost)
        self.assertFalse(SnakeBrain('balanced').decide(state).boost)

    def test_next_cell_blocked_wall_and_body(self) -> None:
        # 下一格就是墙 → 紧急（不能再等相位窗口）
        state = make_state(25, 29, [(24, 0), (23, 0), (22, 0)], Dir.DOWN)
        self.assertTrue(next_cell_blocked(state, int(Dir.DOWN)))
        self.assertTrue(next_cell_blocked(state, int(Dir.LEFT)))
        self.assertFalse(next_cell_blocked(state, int(Dir.RIGHT)))
        # 下一格是自己的身体（非尾格）→ 紧急
        body = [(5, 5), (5, 4), (4, 4), (4, 5), (4, 6)]
        state2 = make_state(10, 10, body, Dir.LEFT)
        self.assertTrue(next_cell_blocked(state2, int(Dir.LEFT)))
        # 下一格是尾巴（这一拍会腾出来）→ 不算堵
        state3 = make_state(10, 10, [(5, 5), (6, 5), (6, 4), (5, 4)], Dir.LEFT)
        self.assertFalse(next_cell_blocked(state3, int(Dir.LEFT)))
        # 0.3.5 硬护栏：即使视觉误判成无敌态，SOLID 也一律算堵（绝不朝敌蛇/障碍撞）
        state4 = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT,
                            extra={(5, 6): int(Cell.SOLID)}, invincible=True)
        self.assertTrue(next_cell_blocked(state4, int(Dir.RIGHT)))
        state5 = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT,
                            extra={(5, 6): int(Cell.SOLID)})
        self.assertTrue(next_cell_blocked(state5, int(Dir.RIGHT)))

    # ------------------------------------------------ 0.3.2 加速迟滞 / 目标防死盯
    def test_boost_requires_confirm_and_holds(self) -> None:
        # frame_dt=0.057（17fps）时：开需连续 2 帧确认，开后至少保持 8 帧（0.45s）
        def open_state() -> SnakeState:
            st = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT)
            st.frame_dt = 0.057
            st.cell_dt = 0.19
            return st

        def narrow_state() -> SnakeState:
            # 前方 5 格有障碍 → ray 6 格不净空 → want=False
            st = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT,
                            extra={(12, 10): int(Cell.SOLID)})
            st.frame_dt = 0.057
            st.cell_dt = 0.19
            return st

        brain = SnakeBrain('balanced')
        self.assertFalse(brain.decide(open_state()).boost)   # 第 1 帧：确认中
        self.assertTrue(brain.decide(open_state()).boost)    # 第 2 帧：开启
        out = [brain.decide(narrow_state()).boost for _ in range(10)]
        self.assertTrue(out[0])                              # 保持期内不因条件变差立刻关
        self.assertTrue(any(out[:7]))                        # 至少 hold_n-1 帧仍 ON
        self.assertFalse(out[-1])                            # 过了最短保持时间 → 关

    def test_boost_not_fooled_by_single_frame_jitter(self) -> None:
        # 隔帧抖动（开/关/开/关…）：永远凑不齐连续 2 帧 → 一次都不开（旧版 19 开/17 关碎片化）
        def open_state() -> SnakeState:
            st = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT)
            st.frame_dt = 0.057
            st.cell_dt = 0.19
            return st

        def narrow_state() -> SnakeState:
            st = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT,
                            extra={(12, 10): int(Cell.SOLID)})
            st.frame_dt = 0.057
            st.cell_dt = 0.19
            return st

        brain = SnakeBrain('balanced')
        res = []
        for _ in range(6):
            res.append(brain.decide(open_state()).boost)
            res.append(brain.decide(narrow_state()).boost)
        self.assertFalse(any(res))

    def test_target_stall_gives_up_eventually(self) -> None:
        # 同一目标连续 TARGET_STALL_CALLS 帧距离都没变小（够不着/被挡死）→ 冷却换目标
        state = make_state(8, 8, [(4, 4), (4, 3), (4, 2)], Dir.UP,
                           extra={(0, 0): int(Cell.FOOD)})
        brain = SnakeBrain('balanced')
        first = brain.decide(state)
        self.assertEqual(first.target, (0, 0))
        for _ in range(30):
            act = brain.decide(state)
        self.assertIsNone(act.target)   # 冷却期内不再死盯这颗球

    def test_turning_releases_boost_immediately(self) -> None:
        # 加速开着时决定转向：立刻松加速（safe_step 含「本帧要转」），不要靠最短保持 0.45s 继续高速转向
        def open_state() -> SnakeState:
            st = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT)
            st.frame_dt = 0.057
            st.cell_dt = 0.19
            return st

        brain = SnakeBrain('balanced')
        self.assertFalse(brain.decide(open_state()).boost)   # 第 1 帧：确认中
        self.assertTrue(brain.decide(open_state()).boost)    # 第 2 帧：开启
        # 正前方 1 格被堵：必须转向（best_dir != cur_dir），保持期内也要立刻松开加速
        turn = make_state(25, 29, [(12, 5), (12, 4), (12, 3)], Dir.RIGHT,
                          extra={(12, 6): int(Cell.SOLID)})
        turn.frame_dt = 0.057
        turn.cell_dt = 0.19
        act = brain.decide(turn)
        self.assertIsNotNone(act.turn_to)
        self.assertFalse(act.boost)

    # ------------------------------------------------ 0.3.7 C7/C8 视觉兜底 / 彩虹态
    def test_safety_cell_blocked_includes_tracked_body(self) -> None:
        # C7-1：下一格不在 vision grid（EMPTY）但属于 tracked body → 也算不可进入
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT)
        self.assertFalse(safety_cell_blocked(state, int(Dir.RIGHT)))
        self.assertTrue(safety_cell_blocked(state, int(Dir.RIGHT), {(5, 6)}))
        # 自己身体（grid 里的 PLAYER）也不放行
        self.assertTrue(safety_cell_blocked(state, int(Dir.LEFT)))
        # 越界 / SOLID 照旧
        edge = make_state(10, 10, [(0, 5), (1, 5)], Dir.UP)
        self.assertTrue(safety_cell_blocked(edge, int(Dir.UP)))
        solid = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT, extra={(5, 6): int(Cell.SOLID)})
        self.assertTrue(safety_cell_blocked(solid, int(Dir.RIGHT)))

    def test_safety_turn_triggers_on_tracked_body(self) -> None:
        # C7-1：视觉看右方是空的，但 tracked body 在 (5,6) → 必须触发逃命转向（不反向）
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT)
        res = safety_turn(state, [int(Dir.RIGHT)], {(5, 6)})
        self.assertIsNotNone(res)
        blocked, esc = res
        self.assertEqual(blocked, int(Dir.RIGHT))
        self.assertNotIn(esc, (int(Dir.RIGHT), int(Dir.LEFT)))
        self.assertFalse(safety_cell_blocked(state, esc, {(5, 6)}))

    def test_wall_safety_turn_ignores_untrusted_body_but_keeps_wall(self) -> None:
        # C7-2：彩虹态只看越界/墙（身体/格内容不可信）
        state = make_state(10, 10, [(0, 5), (0, 4), (0, 3)], Dir.UP)
        self.assertTrue(wall_blocked(state, int(Dir.UP)))
        self.assertFalse(wall_blocked(state, int(Dir.RIGHT)))
        res = wall_safety_turn(state, [int(Dir.UP)])
        self.assertIsNotNone(res)
        blocked, esc = res
        self.assertEqual(blocked, int(Dir.UP))
        self.assertIn(esc, (int(Dir.LEFT), int(Dir.RIGHT)))
        # 身体格挡住但没出界：彩虹态 wall 检查不触发
        self.assertIsNone(wall_safety_turn(state, [int(Dir.LEFT)]))

    def test_invincible_straight_turn(self) -> None:
        # C8：彩虹态只直行；下一格空 → None（不转向）
        free = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT, invincible=True)
        self.assertIsNone(invincible_straight_turn(free, int(Dir.RIGHT)))
        # 直行下一格是 SOLID → 转向
        solid = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT, extra={(5, 6): int(Cell.SOLID)}, invincible=True)
        turn = invincible_straight_turn(solid, int(Dir.RIGHT))
        self.assertIsNotNone(turn)
        self.assertNotIn(turn, (int(Dir.RIGHT), int(Dir.LEFT)))
        self.assertFalse(safety_cell_blocked(solid, turn))
        # 直行下一格是 tracked body（grid 里是 EMPTY）→ 也必须转
        turn2 = invincible_straight_turn(free, int(Dir.RIGHT), {(5, 6)})
        self.assertIsNotNone(turn2)
        # 越界 → 转向
        edge = make_state(10, 10, [(5, 9), (5, 8)], Dir.RIGHT, invincible=True)
        self.assertIsNotNone(invincible_straight_turn(edge, int(Dir.RIGHT)))

    def test_wall_lookahead_blocked_only_checks_bounds(self) -> None:
        # 0.3.8 S5：body_reliable=False（彩虹 trace 断链）时只看越界，不用不可信的格内容
        state = make_state(10, 10, [(5, 8), (5, 7)], Dir.RIGHT)
        self.assertFalse(wall_blocked(state, int(Dir.RIGHT)))            # 下一格 (5,9) 还在界内
        self.assertTrue(wall_lookahead_blocked(state, int(Dir.RIGHT), 2))  # 前方 2 格内贴墙
        state2 = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT)
        self.assertFalse(wall_lookahead_blocked(state2, int(Dir.RIGHT), 2))
        # 格内容（SOLID/敌身）不参与：有 SOLID 也不算墙
        solid = make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT, extra={(5, 6): int(Cell.SOLID)})
        self.assertFalse(wall_lookahead_blocked(solid, int(Dir.RIGHT), 2))
        # 默认 body_reliable=True / inv_uncertain=False
        self.assertTrue(solid.body_reliable)
        self.assertFalse(solid.inv_uncertain)


class TestPickSafetyHead(unittest.TestCase):
    """0.3.9 修复3：失步兜底蛇头选择（盲帧不再拿滞后的门控头乱转）。"""

    def test_vision_head_wins(self) -> None:
        # 本帧眼睛确认到头：优先用它，不管 stalled
        head, src = pick_safety_head((5, 6), (4, 6), (3, 6), stalled=False)
        self.assertEqual(head, (5, 6))
        self.assertEqual(src, 'vision')
        head2, src2 = pick_safety_head((5, 6), None, None, stalled=True)
        self.assertEqual((head2, src2), ((5, 6), 'vision'))

    def test_blind_frame_not_stalled_returns_none(self) -> None:
        # 盲帧（眼睛没给头）且门控头龄没过阈值 → 不出手（保持当前朝向）
        self.assertEqual(pick_safety_head(None, (4, 6), (3, 6), stalled=False), (None, ''))

    def test_blind_frame_stalled_falls_back(self) -> None:
        # 头龄真的超时：先用本帧视觉状态头，没有才用门控头
        self.assertEqual(pick_safety_head(None, (4, 6), (3, 6), stalled=True), ((4, 6), 'state'))
        self.assertEqual(pick_safety_head(None, None, (3, 6), stalled=True), ((3, 6), 'tracker'))
        self.assertEqual(pick_safety_head(None, None, None, stalled=True), (None, ''))


class TestLateTurnTrapGuard(unittest.TestCase):
    """0.3.9 S18：晚一格转向陷阱保护（复刻 12-21 17:44 局 40.45s 的 3×3 自陷死环）。"""

    ROWS, COLS = 25, 29
    # 17:44 局 40.453s ring 的 tracker body（头在前）：头 (7,25) 朝下，金豆在中心洞 (7,24)。
    # 旧版 decide 选 LEFT（3）→ 按键晚一格在 (8,25) 才生效 → 进 (8,24) 口袋（洪泛 2 格）→ 钻中心洞自撞。
    COIL_BODY = [(7, 25), (6, 25), (6, 24), (6, 23), (7, 23), (9, 22), (8, 23), (9, 24), (9, 23),
                 (10, 24), (11, 24)]

    def _coil_state(self) -> SnakeState:
        state = make_state(self.ROWS, self.COLS, self.COIL_BODY, Dir.DOWN,
                           extra={(7, 24): int(Cell.FOOD)})
        self.assertEqual(state.length, 11)
        return state

    def test_pocket_bean_not_chased_by_late_turn(self) -> None:
        brain = SnakeBrain('high_score')
        action = brain.decide(self._coil_state())
        self.assertNotEqual(action.turn_to, int(Dir.LEFT))   # 旧版在这里选 LEFT 钻进死口袋
        self.assertIsNone(action.turn_to)                    # 直行 DOWN（惯性 +0.45）
        self.assertEqual(action.target, (7, 24))             # 目标本身仍被正确识别

    def test_rollout_survives_and_eats_from_outside(self) -> None:
        # 从 40.45 状态按 S18 策略贪心走 12 步：先直行逃出口袋，再绕外圈从 (7,23) 进中心洞吃到金豆，全程不自撞
        brain = SnakeBrain('high_score')
        body = list(self.COIL_BODY)
        direction = int(Dir.DOWN)
        food: tuple[int, int] | None = (7, 24)
        ate_at: int | None = None
        vec = {int(Dir.UP): (-1, 0), int(Dir.RIGHT): (0, 1), int(Dir.DOWN): (1, 0), int(Dir.LEFT): (0, -1)}
        for step in range(12):
            extra: dict[tuple[int, int], int] = {}
            if food is not None:
                extra[food] = int(Cell.FOOD)
            state = make_state(self.ROWS, self.COLS, body, direction, extra=extra)
            action = brain.decide(state)
            nd = direction if action.turn_to is None else int(action.turn_to)
            if nd == (direction + 2) % 4:
                self.fail(f'step {step}: 反向非法 {direction}->{nd}')
            dr, dc = vec[nd]
            nh = (body[0][0] + dr, body[0][1] + dc)
            cell = state.grid[nh[0]][nh[1]]
            if cell == int(Cell.SOLID):
                self.fail(f'step {step}: 撞 SOLID {nh}')
            if cell == int(Cell.PLAYER) and nh != body[-1]:
                self.fail(f'step {step}: 撞自身 {nh}')
            if nh == food:
                ate_at = step
                body = [nh] + body            # 吃到：长 1 节
                food = None
            else:
                body = [nh] + body[:-1]
            direction = nd
            if ate_at is not None:
                break
        self.assertIsNotNone(ate_at, '12 步内应绕外圈吃到中心洞金豆')
        self.assertEqual(body[0], (7, 24))

    def test_s25_lead_dead_corridor_not_chosen(self) -> None:
        # 0.3.9 S25 回归：20:31 局 26.95s lead 态（观察头 (19,20) 朝左，提前一格头 (19,19) 朝左，魔豆在 (18,20)）：
        # 旧版选 UP 进 (18,19)（再直行 (17,19) 是己身），实际键在观察头生效吃豆后撞 (17,20)；现在不得选 UP。
        body = [(19, 19), (19, 20), (19, 21), (18, 21), (17, 21), (17, 20), (17, 19), (16, 19), (16, 20),
                (15, 20), (14, 20)]
        state = make_state(25, 25, body, Dir.LEFT, extra={(18, 20): int(Cell.FOOD)})
        action = SnakeBrain('high_score').decide(state)
        self.assertNotEqual(action.turn_to, int(Dir.UP))

    def test_s25_wall_trapped_food_not_chosen(self) -> None:
        # 0.3.9 S25 回归（0.3.11 S36 修正场景）：头 (8,1) 朝上，魔豆贴左墙 (8,0)，且其上下都是 SOLID
        # → 进去后三条出路全封死（真陷阱），必须直行，不得选 LEFT。若上下有出口则 S36 改为允许进入吃。
        body = [(8, 1), (9, 1), (9, 2), (10, 2), (10, 1), (10, 0)]
        state = make_state(25, 25, body, Dir.UP,
                           extra={(8, 0): int(Cell.FOOD), (7, 0): int(Cell.SOLID), (9, 0): int(Cell.SOLID)})
        action = SnakeBrain('high_score').decide(state)
        self.assertNotEqual(action.turn_to, int(Dir.LEFT))

    def test_urgent_turn_when_straight_blocked_still_allowed(self) -> None:
        # 直行下一格就是 SOLID（本格必须转）：S18 不启用，必须给出非直行转向
        state = make_state(10, 10, [(5, 8), (5, 7), (5, 6)], Dir.RIGHT,
                           extra={(5, 9): int(Cell.SOLID)})
        action = SnakeBrain('balanced').decide(state)
        self.assertIn(action.turn_to, (int(Dir.UP), int(Dir.DOWN)))

    def test_turn_before_wall_retained(self) -> None:
        # 直行 1 格还空、第 2 格是 SOLID：仍应提前转向（lookahead -60），S18 不能把正常预警转向罚掉
        state = make_state(10, 10, [(5, 7), (5, 6), (5, 5)], Dir.RIGHT,
                           extra={(5, 9): int(Cell.SOLID)})
        action = SnakeBrain('balanced').decide(state)
        self.assertIn(action.turn_to, (int(Dir.UP), int(Dir.DOWN)))

    def test_helper_zero_for_safe_late_turn_and_positive_for_pocket(self) -> None:
        # 白盒：直行格后转向进入开阔区 → 0；转向进入被身体围死的口袋 → >0
        brain = SnakeBrain('high_score')
        state = self._coil_state()
        rows, cols = state.rows, state.cols
        flat = brain._flat_grid(state.grid, rows, cols)
        nbrs = brain._neighbors(rows, cols)
        head = state.player_body[0]
        tail = state.player_body[-1]
        tail_idx = tail[0] * cols + tail[1]
        straight_idx = (head[0] + 1) * cols + head[1]
        s_freed = None if flat[straight_idx] in (int(Cell.FOOD), int(Cell.POWER)) else tail_idx
        straight_space = brain._flood_flat(flat, rows, cols, nbrs, head[0] + 1, head[1], s_freed)
        pen_left = brain._late_turn_trap_penalty(flat, rows, cols, nbrs, head, int(Dir.DOWN), int(Dir.LEFT),
                                                 state.length, tail_idx, tail, straight_space)
        pen_right = brain._late_turn_trap_penalty(flat, rows, cols, nbrs, head, int(Dir.DOWN), int(Dir.RIGHT),
                                                  state.length, tail_idx, tail, straight_space)
        self.assertGreaterEqual(pen_left, 140.0)
        self.assertEqual(pen_right, 0.0)
        # 直行本身不安全（straight_space < length）时返回 0：必须允许本格转向
        self.assertEqual(brain._late_turn_trap_penalty(flat, rows, cols, nbrs, head, int(Dir.DOWN),
                                                       int(Dir.LEFT), state.length, tail_idx, tail, 3), 0.0)


class TestSnakeS21ShiftAndS22Safety(unittest.TestCase):
    """0.3.9 S21 提前一格决策 + S22 视觉兜底只判首个可信朝向（19:25 局 3500 分绕豆转圈/自堵）。"""

    def test_shift_moves_head_and_frees_tail(self) -> None:
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT)
        nxt = shift_state_one_cell(state, int(Dir.RIGHT))
        self.assertIsNotNone(nxt)
        assert nxt is not None
        self.assertEqual(nxt.player_body, [(5, 6), (5, 5), (5, 4)])
        self.assertEqual(nxt.direction, int(Dir.RIGHT))
        self.assertEqual(nxt.grid[5][6], int(Cell.PLAYER))
        self.assertEqual(nxt.grid[5][3], int(Cell.EMPTY))
        self.assertEqual(state.player_body[0], (5, 5))          # 原状态不被修改

    def test_shift_grows_when_food_and_keeps_tail(self) -> None:
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT,
                           extra={(5, 6): int(Cell.FOOD)})
        nxt = shift_state_one_cell(state)
        assert nxt is not None
        self.assertEqual(nxt.player_body, [(5, 6), (5, 5), (5, 4), (5, 3)])
        self.assertEqual(nxt.length, 4)
        self.assertEqual(nxt.grid[5][3], int(Cell.PLAYER))

    def test_shift_none_on_wall_solid_or_non_tail_body(self) -> None:
        self.assertIsNone(shift_state_one_cell(make_state(10, 10, [(5, 9), (5, 8)], Dir.RIGHT)))
        self.assertIsNone(shift_state_one_cell(make_state(10, 10, [(5, 5), (5, 4)], Dir.RIGHT,
                                                         extra={(5, 6): int(Cell.SOLID)})))
        loop = make_state(10, 10, [(5, 5), (5, 6), (6, 6), (6, 5)], Dir.RIGHT)
        self.assertIsNone(shift_state_one_cell(loop))           # 下一格是颈（非尾）→ 不可进入

    def test_shift_allows_tail_cell(self) -> None:
        # 头 (5,5) 朝 DOWN，下一格 (6,5) 正好是尾格 → 这一拍尾会腾出，可进入
        state = make_state(10, 10, [(5, 5), (5, 4), (6, 4), (6, 5)], Dir.DOWN)
        nxt = shift_state_one_cell(state)
        assert nxt is not None
        self.assertEqual(nxt.player_body, [(6, 5), (5, 5), (5, 4), (6, 4)])

    def test_lead_state_turns_into_food_next_cell(self) -> None:
        # 19:25 局核心场景：观察头 (21,20) 朝右、魔豆在 (22,21)。
        # 不 lead 时 brain 在 (21,20) 只看平路；lead 到 (21,21) 后魔豆正下方一格 → 必须选 DOWN。
        extra = {(22, 21): int(Cell.FOOD), (22, 20): int(Cell.SOLID),
                 (21, 22): int(Cell.SOLID), (22, 22): int(Cell.SOLID)}
        # 魔豆正下方/下方一格留空：吃豆后仍有活路，brain 必须为吃豆在 (21,21) 选 DOWN
        state = make_state(25, 29, [(21, 20), (20, 20), (19, 20), (18, 20)], Dir.RIGHT, extra=extra)
        lead = shift_state_one_cell(state, int(Dir.RIGHT))
        assert lead is not None
        self.assertEqual(lead.player_body[0], (21, 21))
        action = SnakeBrain('balanced').decide(lead)
        self.assertEqual(action.turn_to, int(Dir.DOWN))

    def test_safety_turn_one_only_checks_primary_direction(self) -> None:
        # 眼睛误读 UP 被堵，但主朝向 RIGHT 前方是空的 → 不得触发保命转向（旧 safety_turn 多候选任一被堵就发）
        state = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT,
                           extra={(4, 5): int(Cell.SOLID)})
        self.assertIsNone(safety_turn_one(state, int(Dir.RIGHT)))
        # 主朝向 RIGHT 前方 SOLID → 触发，返回 (RIGHT, 逃命方向)，逃命方向是能走的侧向
        blocked = make_state(10, 10, [(5, 5), (5, 4), (5, 3)], Dir.RIGHT,
                             extra={(5, 6): int(Cell.SOLID)})
        res = safety_turn_one(blocked, int(Dir.RIGHT))
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res[0], int(Dir.RIGHT))
        self.assertIn(res[1], (int(Dir.UP), int(Dir.DOWN)))

    def test_safety_cell_blocked_allows_tail_like_next_cell_blocked(self) -> None:
        # 2×2 占满：头 (0,0) 朝 DOWN，下一格 (1,0) 是尾格（len>2 会腾出）→ 不再当堵死（19:25 局 47.36 根因）
        state = make_state(2, 2, [(0, 0), (0, 1), (1, 1), (1, 0)], Dir.DOWN)
        self.assertFalse(safety_cell_blocked(state, int(Dir.DOWN)))
        # 非尾的己身仍算堵：头 (5,5) 朝 LEFT，下一格 (5,4) 是颈（不是尾格）
        state2 = make_state(10, 10, [(5, 5), (5, 4), (4, 4), (4, 5)], Dir.LEFT)
        self.assertTrue(safety_cell_blocked(state2, int(Dir.LEFT)))

    def test_high_score_boost_stops_near_target(self) -> None:
        # S24：目标 ≤6 格不加速（避免高速档贴着魔豆每弯多走一格绕圈）；远处照常加速
        near = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT,
                          extra={(10, 11): int(Cell.FOOD)})    # 距离 6
        far = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT,
                         extra={(10, 12): int(Cell.FOOD)})     # 距离 7
        for st in (near, far):
            st.frame_dt, st.cell_dt = 0.057, 0.19
        brain = SnakeBrain('high_score')
        self.assertFalse(brain.decide(near).boost)
        brain2 = SnakeBrain('high_score')
        self.assertFalse(brain2.decide(far).boost)             # 第 1 帧确认
        self.assertTrue(brain2.decide(far).boost)              # 第 2 帧开启


class TestSnakeS31Shadow(unittest.TestCase):
    """0.3.9 S31 shadow：加速建议迟滞（6b）与长度 20+ 尾部可达性（6a）只记录不决策。"""

    def test_boost_shadow_hysteresis_min_hold_and_off(self) -> None:
        brain = SnakeBrain('balanced')
        open_st = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT)
        blocked_st = make_state(20, 20, [(10, 5), (10, 4), (10, 3)], Dir.RIGHT,
                                extra={(10, 6): int(Cell.SOLID), (10, 7): int(Cell.SOLID),
                                       (10, 8): int(Cell.SOLID)})
        with mock.patch('arcade_ace.games.snake_brain.time.monotonic', return_value=100.0):
            self.assertTrue(brain.decide(open_st).boost_shadow)
        # 条件消失 0.1s（< 最小保持 0.20s）仍保持建议加速
        with mock.patch('arcade_ace.games.snake_brain.time.monotonic', return_value=100.1):
            self.assertTrue(brain.decide(blocked_st).boost_shadow)
        # 超过最小保持 0.20s → 关闭
        with mock.patch('arcade_ace.games.snake_brain.time.monotonic', return_value=100.3):
            self.assertFalse(brain.decide(blocked_st).boost_shadow)
        # 条件恢复 0.1s（< 最小关闭 0.15s）仍不开启
        with mock.patch('arcade_ace.games.snake_brain.time.monotonic', return_value=100.4):
            self.assertFalse(brain.decide(open_st).boost_shadow)
        # 超过最小关闭 0.15s → 重新开启
        with mock.patch('arcade_ace.games.snake_brain.time.monotonic', return_value=100.6):
            self.assertTrue(brain.decide(open_st).boost_shadow)

    def test_tail_shadow_only_for_length_20_plus(self) -> None:
        body19 = [(15, c) for c in range(24, 5, -1)]     # 19 格
        self.assertEqual(len(body19), 19)
        st19 = make_state(30, 30, body19, Dir.RIGHT)
        act19 = SnakeBrain('balanced').decide(st19)
        self.assertIsNone(act19.tail_shadow_risk)
        body20 = [(15, c) for c in range(25, 5, -1)]     # 20 格
        self.assertEqual(len(body20), 20)
        st20 = make_state(30, 30, body20, Dir.RIGHT)
        act20 = SnakeBrain('balanced').decide(st20)
        self.assertIsInstance(act20.tail_shadow_risk, bool)
        self.assertFalse(act20.tail_shadow_risk)          # 开阔地尾部可达且空间充足

    def test_reach_tail_helper_detects_unreachable_and_small_area(self) -> None:
        rows = cols = 5
        flat = [int(Cell.EMPTY)] * (rows * cols)
        for r in range(5):
            for c in range(5):
                if r in (0, 4) or c in (0, 4):
                    flat[r * cols + c] = int(Cell.SOLID)
        flat[2 * cols + 1] = int(Cell.SOLID)
        nbrs = SnakeBrain()._neighbors(rows, cols)
        reach, area = SnakeBrain._reach_tail_after_move(flat, rows, cols, nbrs, 2, 2, 0, None)
        self.assertFalse(reach)
        self.assertEqual(area, 8)


class TestSnakeS34WallEntryAndDeadEnd(unittest.TestCase):

    def test_wall_power_with_side_exit_is_not_vetoed(self) -> None:
        # 12-22 13:09 局：蛇在 (1,8) 朝上，贴顶墙 POWER 在 (0,8)，左右都有出口。
        # 旧 S33 对 run<=1 且“吃+下一格非己身”一律 -600 → 放弃吃贴墙 POWER 绕圈；
        # S34 允许“吃后还有侧向出口”的贴墙/悬空食物，只重罚无出口墙角。
        st = make_state(11, 11, [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)], int(Dir.UP),
                        extra={(0, 5): int(Cell.POWER)})
        act = SnakeBrain(profile='high_score').decide(st)
        self.assertIn(act.turn_to, (None, int(Dir.UP)))

    def test_brain_does_not_choose_one_cell_spike_dead_end_over_open_up(self) -> None:
        st = make_state(9, 9, [(4, 4), (5, 4), (6, 4), (6, 5)], int(Dir.UP),
                        extra={(4, 2): int(Cell.SOLID), (3, 6): int(Cell.FOOD)})
        act = SnakeBrain(profile='high_score').decide(st)
        self.assertNotEqual(act.turn_to, int(Dir.LEFT))


class TestSnakeBlindSafety(unittest.TestCase):
    """0.3.11 S37：盲帧外推硬护栏（12-22 14:58 局 (10,3) 丢头后保持 LEFT 撞墙的回归）。"""

    def _grid(self, rows: int = 20, cols: int = 20, extra: dict[tuple[int, int], int] | None = None):
        grid = [[int(Cell.EMPTY)] * cols for _ in range(rows)]
        for (r, c), cell in (extra or {}).items():
            grid[r][c] = int(cell)
        return grid

    def test_blind_head_extrapolated_to_wall_turns_perpendicular(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan

        # 12-22 14:58 局复现：头最后在 (10,3) 朝左，身体在 (10,4..12)；0.45s / 0.18s≈2 格外推到 (10,1)，
        # 前方 (10,0) 退一格即越界 → 必须转 UP/DOWN，不能继续 LEFT 撞墙。
        body = [(10, c) for c in range(3, 13)]
        plan = blind_safety_plan(20, 20, self._grid(), (10, 3), int(Dir.LEFT), age=0.45, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        br, bc, esc, kind, steps = plan
        self.assertEqual((br, bc, steps), (10, 1, 2))
        self.assertIn(esc, (int(Dir.UP), int(Dir.DOWN)))
        self.assertIn('墙', kind)

    def test_blind_head_no_imminent_block_keeps_direction(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan

        # 头龄 0：头仍在 (10,3)，前方还有 (10,2)(10,1)(10,0) 三格空间 → 不提前乱转
        body = [(10, c) for c in range(3, 13)]
        plan = blind_safety_plan(20, 20, self._grid(), (10, 3), int(Dir.LEFT), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNone(plan)

    def test_blind_head_avoids_enemy_solid(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan

        # 朝上，头龄 0，正前方 (9,3) 是 SOLID（敌蛇/障碍）→ 必须转左右
        body = [(10, 3), (11, 3), (12, 3)]
        plan = blind_safety_plan(20, 20, self._grid(extra={(9, 3): int(Cell.SOLID)}), (10, 3),
                                 int(Dir.UP), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        br, bc, esc, kind, _steps = plan
        self.assertEqual((br, bc), (10, 3))
        self.assertIn(esc, (int(Dir.LEFT), int(Dir.RIGHT)))
        self.assertIn('敌蛇', kind)

    def test_blind_head_avoids_own_body_tracker(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan

        # 朝下，正前方 (11,3) 是己身（tracker body，不一定写进 grid）→ 转左右
        body = [(10, 3), (11, 3), (12, 3)]
        plan = blind_safety_plan(20, 20, self._grid(), (10, 3), int(Dir.DOWN), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        self.assertIn(plan[2], (int(Dir.LEFT), int(Dir.RIGHT)))
        self.assertIn('己身', plan[3])

    def test_blind_scan_catches_obstacle_skipped_by_projection(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan

        # 12-22 15:29 局复现：头最后 (24,7) 朝 RIGHT，头龄 0.5s/0.18 ≈ 投影到 (24,9)；
        # 但 (24,8) 已是敌蛇 SOLID。旧版只查投影点前方 → 返回 None；新版必须扫走廊并立刻转。
        body = [(24, 7), (24, 6), (24, 5)]
        grid = self._grid(29, 25, extra={(24, 8): int(Cell.SOLID)})
        plan = blind_safety_plan(29, 25, grid, (24, 7), int(Dir.RIGHT), age=0.5, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        br, bc, esc, kind, steps = plan
        self.assertEqual((br, bc, steps), (24, 7, 0))
        self.assertIn(esc, (int(Dir.UP), int(Dir.DOWN)))
        self.assertIn('敌蛇', kind)

    def test_blind_wall_item_does_not_turn_before_entering(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan
        # 0.3.14 S39：最右列贴墙球 (5,7)，墙在列 8 越界；头 (5,5) 朝右，头龄 0 还没到球格 → 保持直行不提前转
        grid = self._grid(10, 8, extra={(5, 7): int(Cell.FOOD)})
        body = [(5, 5), (5, 4), (5, 3)]
        plan = blind_safety_plan(10, 8, grid, (5, 5), int(Dir.RIGHT), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNone(plan)
        # 头龄 0.36s≈2 格已到球格 → 从球格垂直脱离，而不是在 (5,6) 提前转走
        plan = blind_safety_plan(10, 8, grid, (5, 5), int(Dir.RIGHT), age=0.36, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        br, bc, esc, kind, steps = plan
        self.assertEqual((br, bc, steps), (5, 7, 2))
        self.assertIn(esc, (int(Dir.UP), int(Dir.DOWN)))
        self.assertIn('墙', kind)

    def test_blind_enemy_right_behind_item_still_turns_early(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan
        # 敌蛇/障碍不享受贴墙球豁免：球右侧是 SOLID，头还在 (5,5) 也要立刻转
        grid = self._grid(10, 10, extra={(5, 7): int(Cell.FOOD), (5, 8): int(Cell.SOLID)})
        body = [(5, 5), (5, 4), (5, 3)]
        plan = blind_safety_plan(10, 10, grid, (5, 5), int(Dir.RIGHT), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNotNone(plan)
        self.assertEqual((plan[0], plan[1]), (5, 5))
        self.assertIn('敌蛇', plan[3])

    def test_blind_top_row_all_perp_blocked_returns_none_not_body(self) -> None:
        from arcade_ace.games.snake_brain import blind_safety_plan
        # 0.3.15 S40：12-22 16:40 局复现——顶行 (0,5) 朝 RIGHT，正前方 (0,6) SOLID，
        # 下方 (1,5) 是己身、上方越界；旧版 fallback `cands=perp` 强制选 DOWN 撞己身。
        # 新口径：两侧都无安全出口 → 返回 None（保持直行/等下一帧），绝不主动发撞身体或墙的转向。
        body = [(0, 5), (0, 4), (0, 3), (1, 5), (1, 4), (1, 3)]
        grid = self._grid(6, 8, extra={(0, 6): int(Cell.SOLID)})
        plan = blind_safety_plan(6, 8, grid, (0, 5), int(Dir.RIGHT), age=0.0, cell_dt=0.18, body=body)
        self.assertIsNone(plan)


def replace_state_cell(st: SnakeState, pos: tuple[int, int], cell: int) -> SnakeState:
    grid = [row[:] for row in st.grid]
    grid[pos[0]][pos[1]] = cell
    return SnakeState(rows=st.rows, cols=st.cols, grid=grid, player_body=list(st.player_body),
                      direction=st.direction, invincible=st.invincible)


if __name__ == '__main__':
    unittest.main()