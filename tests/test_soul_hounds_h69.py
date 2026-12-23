"""噬魂犬 0.3.31 H69–H70：H67 进度判定修正与安全跳闸（操作层状态机）。

只在缺少主程序包的纯单测环境注入最小 stub；真实插件运行不受影响。
"""

from __future__ import annotations

import sys
import types
import unittest
from unittest import mock


def _install_minimal_stubs() -> None:
    if 'one_dragon.base.operation.operation_node' in sys.modules:
        return

    def _mod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        sys.modules.setdefault(name, m)
        return sys.modules[name]

    for name in ('one_dragon', 'one_dragon.base', 'one_dragon.base.operation',
                 'one_dragon.base.operation.operation_node',
                 'one_dragon.base.operation.operation_round_result',
                 'one_dragon.utils', 'one_dragon.utils.log_utils',
                 'zzz_od', 'zzz_od.operation', 'zzz_od.operation.zzz_operation',
                 'zzz_od.context', 'zzz_od.context.zzz_context'):
        _mod(name)
    sys.modules['one_dragon.base.operation.operation_node'].operation_node = (
        lambda *a, **k: (lambda f: f))

    class _RoundResult:
        pass

    class _Log:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    class _ZOperation:
        pass

    sys.modules['one_dragon.base.operation.operation_round_result'].OperationRoundResult = _RoundResult
    sys.modules['one_dragon.utils.log_utils'].log = _Log()
    sys.modules['zzz_od.operation.zzz_operation'].ZOperation = _ZOperation


_install_minimal_stubs()

from arcade_ace.games.hounds_brain import HoundCell, HoundsAction, HoundsBrain, HoundsState  # noqa: E402
from arcade_ace.games.soul_hounds import SoulHoundsOp  # noqa: E402


def _grid() -> list[list[int]]:
    g = [[int(HoundCell.EMPTY) for _ in range(7)] for _ in range(7)]
    # 狗 (3,3)；左右 (3,2)/(3,4) 可走且下方 (4,2)/(4,4) 有支撑
    for col in (2, 4):
        g[4][col] = int(HoundCell.HARD)
    g[3][3] = int(HoundCell.DOG)
    return g


def _state(grid: list[list[int]] | None = None, depth: int = 10) -> HoundsState:
    return HoundsState(rows=7, cols=7, grid=grid if grid is not None else _grid(),
                       dog_pos=(3, 3), stable=True, depth=depth)


def _op() -> SoulHoundsOp:
    op = object.__new__(SoulHoundsOp)
    op.brain = HoundsBrain('safe')
    op._no_move_prog = None
    op._no_move_pos = None
    op._no_move_since = 0.0
    op._no_move_sends = 0
    op._no_move_escalated_until = 0.0
    op._exec_recovery_until = 0.0
    op._h57_ctx = None
    op._h57_retry_used = False
    return op


class TestSoulHoundsH69H70(unittest.TestCase):
    def test_h69_ignores_dig_down_drop_wait_and_jump(self) -> None:
        op = _op()
        st = _state()
        for t, kind in ((1.0, 'dig_down'), (1.1, 'drop'), (1.2, 'wait'), (1.3, 'jump_right')):
            op._record_sent_no_move(st, HoundsAction(kind, 'x'), t)
        self.assertIsNone(op._no_move_prog)
        self.assertEqual(op._no_move_sends, 0)
        # 没有横移/横挖记录时 wait(stuck_wait) 不会被 H67 抢成跳
        a = HoundsAction('wait', 'stuck_wait')
        self.assertIs(op._h67_maybe_escalate(a, st, st.grid, 2.0), a)

    def test_h69_horizontal_needs_070s_and_090s_cooldown(self) -> None:
        op = _op()
        st = _state()
        act = HoundsAction('move_right', 'switch_col_4')
        op._record_sent_no_move(st, act, 1.0)
        op._record_sent_no_move(st, act, 1.2)
        self.assertEqual(op._no_move_sends, 2)
        self.assertIs(op._h67_maybe_escalate(act, st, st.grid, 1.69), act)
        esc = op._h67_maybe_escalate(act, st, st.grid, 1.71)
        self.assertEqual((esc.kind, esc.reason), ('jump_right', 'sent_no_move_escape'))
        self.assertAlmostEqual(op._no_move_escalated_until, 1.71 + 0.90)
        # 冷却内即使再次满足 2 次/0.70s 也不连续升级
        op._record_sent_no_move(st, act, 1.80)
        op._record_sent_no_move(st, act, 1.95)
        self.assertIs(op._h67_maybe_escalate(act, st, st.grid, 2.50), act)
        self.assertEqual(op._h67_maybe_escalate(act, st, st.grid, 2.62).kind, 'jump_right')
        # 深度前进 = 有进展，清零重新计时
        st_deep = _state(depth=11)
        self.assertIs(op._h67_maybe_escalate(act, st_deep, st_deep.grid, 2.70), act)
        self.assertEqual(op._no_move_sends, 0)
        op._record_sent_no_move(st_deep, act, 2.80)
        self.assertEqual(op._no_move_sends, 1)

    def test_h69_dig_target_open_resets_progress(self) -> None:
        op = _op()
        g = _grid()
        g[3][4] = int(HoundCell.HARD)
        st_block = _state(g)
        act = HoundsAction('dig_right', 'dig_soft')
        op._record_sent_no_move(st_block, act, 1.0)
        op._record_sent_no_move(st_block, act, 1.3)
        self.assertEqual(op._no_move_sends, 2)
        g[3][4] = int(HoundCell.EMPTY)  # 目标已从实体变可走
        st_open = _state(g)
        self.assertIs(op._h67_maybe_escalate(act, st_open, st_open.grid, 1.5), act)
        self.assertEqual(op._no_move_sends, 0)
        # 目标格在 R/W/B 间闪烁仍保持可走 → 不算新进展
        op._record_sent_no_move(st_open, act, 1.6)
        g[3][4] = int(HoundCell.BLOCK_BLUE)
        # 变实体则目标可走标志 False，属于新进度签名（换目标状态）→ 不立即沿用旧计时
        st_else = _state(g)
        self.assertIs(op._h67_maybe_escalate(act, st_else, st_else.grid, 1.7), act)
        self.assertEqual(op._no_move_sends, 0)

    def test_h69_spartan_layer_dig_still_excluded(self) -> None:
        op = _op()
        g = _grid()
        g[3][4] = int(HoundCell.SPARTAN)
        st = _state(g)
        op._record_sent_no_move(st, HoundsAction('dig_right', 'hit_spartan'), 1.0)
        op._record_sent_no_move(st, HoundsAction('dig_right', 'hit_spartan'), 1.3)
        self.assertIsNone(op._no_move_prog)
        self.assertEqual(op._no_move_sends, 0)

    def test_h70_side_selection_and_both_unsafe_no_jump(self) -> None:
        # 右列头顶 gap=0 有落块，左列安全 → 原 move_right 升级为 jump_left
        op = _op()
        g = _grid()
        g[2][4] = int(HoundCell.BLOCK_RED)
        st = _state(g)
        act = HoundsAction('move_right', 'switch_col_4')
        op._record_sent_no_move(st, act, 1.0)
        op._record_sent_no_move(st, act, 1.3)
        esc = op._h67_maybe_escalate(act, st, st.grid, 2.1)
        self.assertEqual((esc.kind, esc.reason), ('jump_left', 'sent_no_move_escape'))
        # 两侧都不安全 → 不升级跳（防从原地跳进更危险列）
        op2 = _op()
        g2 = _grid()
        g2[2][2] = int(HoundCell.BLOCK_RED)
        g2[2][4] = int(HoundCell.BLOCK_RED)
        st2 = _state(g2)
        op2._record_sent_no_move(st2, act, 1.0)
        op2._record_sent_no_move(st2, act, 1.3)
        self.assertIs(op2._h67_maybe_escalate(act, st2, st2.grid, 2.1), act)
        self.assertEqual(op2._no_move_escalated_until, 0.0)

    def test_h69_wait_stuck_wait_escalates_but_overhead_cornered_not(self) -> None:
        op = _op()
        st = _state()
        move = HoundsAction('move_right', 'switch_col_4')
        op._record_sent_no_move(st, move, 1.0)
        op._record_sent_no_move(st, move, 1.2)
        cornered = HoundsAction('wait', 'overhead_cornered')
        self.assertIs(op._h67_maybe_escalate(cornered, st, st.grid, 2.0), cornered)
        hold = HoundsAction('wait', 'spartan_confirm_hold')
        self.assertIs(op._h67_maybe_escalate(hold, st, st.grid, 2.0), hold)
        stuck = HoundsAction('wait', 'stuck_wait')
        esc = op._h67_maybe_escalate(stuck, st, st.grid, 2.0)
        self.assertEqual(esc.kind, 'jump_right')

    def test_h69_h57_pending_keeps_priority(self) -> None:
        op = _op()
        st = _state()
        op.brain._last_overhead_gap = 0
        act = HoundsAction('move_right', 'dodge_drop')
        op._h57_ctx = ((3, 3), 'move_right', 3)
        op._h57_retry_used = False
        op._record_sent_no_move(st, act, 1.0)
        op._record_sent_no_move(st, act, 1.2)
        self.assertIs(op._h67_maybe_escalate(act, st, st.grid, 2.0), act)
        # H57 长按机会已用过仍失败 → H67 才接手
        op._h57_retry_used = True
        self.assertEqual(op._h67_maybe_escalate(act, st, st.grid, 2.1).kind, 'jump_right')

    def test_h70_death_scenarios_rejected(self) -> None:
        brain = HoundsBrain('safe')
        # 死亡1：目标列 (4,6) 头顶 gap=0 有落块 → 拒绝向右跳
        g = [[int(HoundCell.EMPTY) for _ in range(7)] for _ in range(7)]
        g[4][5] = int(HoundCell.DOG)
        g[3][6] = int(HoundCell.BLOCK_RED)
        g[5][6] = int(HoundCell.HARD)
        st1 = HoundsState(rows=7, cols=7, grid=g, dog_pos=(4, 5), stable=True, depth=12)
        self.assertFalse(brain.h67_jump_side_safe(st1, 4, 5, 1))
        # 死亡2：目标列 (5) 下方无支撑 → 拒绝向左跳
        g2 = [[int(HoundCell.EMPTY) for _ in range(7)] for _ in range(7)]
        g2[4][6] = int(HoundCell.DOG)
        st2 = HoundsState(rows=7, cols=7, grid=g2, dog_pos=(4, 6), stable=True, depth=19)
        self.assertFalse(brain.h67_jump_side_safe(st2, 4, 6, -1))


if __name__ == '__main__':
    unittest.main()