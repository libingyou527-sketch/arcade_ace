"""噬魂犬3 策略算法单元测试（0.3.9 H10 重写后语义）。

覆盖：
- 12-21 22:48 录屏复盘复现：狗 (4,5) 左格悬空软块 / 右格悬空斯巴达 → 必须向下打斯巴达，不再选左移；
- 头顶落块躲避：横移优先安全空格 > 安全软块，目标列也不许有悬块；横移全堵向下闪/跳；
- 斯巴达 5 连击、1 帧误读不清零、打满 5 下仍亮 2 帧拉黑、绝不发第 6 下；
- 百层石块 1 下、2 次不消失拉黑；普通块 6 次不消失拉黑；硬块/地刺永不挖；
- 相邻列白色悬块罚分（白色落块爆裂波及邻列）；
- 不稳定帧只等稳定（除紧急躲避/连击/激光/地刺）；
- 同格同方向连续 3 次未换格 → 拉黑 0.8s 让寻路换路。
"""

from __future__ import annotations

import unittest
from unittest import mock

from arcade_ace.games.hounds_brain import (
    Facing,
    HoundCell,
    HoundsAction,
    HoundsBrain,
    HoundsState,
    INVINCIBLE_DIG_LIMIT,
    LAYER_MAX_ATTEMPTS,
    MOVE_BLOCK_S,
    MOVE_FAIL_LIMIT,
    SPARTAN_HITS_TO_BREAK,
    board_looks_ended,
    board_looks_invalid,
    grid_hard_ratio,
    is_spartan,
    is_walkable,
)

_CHAR = {
    '.': HoundCell.EMPTY,
    'R': HoundCell.BLOCK_RED,
    'B': HoundCell.BLOCK_BLUE,
    'P': HoundCell.BLOCK_PURPLE,
    'W': HoundCell.BLOCK_WHITE,
    'S': HoundCell.SPARTAN,
    'C': HoundCell.SPARTAN_CRACKED,
    'H': HoundCell.HARD,
    'G': HoundCell.POMEGRANATE,
    'D': HoundCell.DOG,
    'O': HoundCell.OTHER,
    'I': HoundCell.COIN,
    'L': HoundCell.LAYER,
    '!': HoundCell.SPIKE,
    'X': HoundCell.SPIKE_TRAP,
    'T': HoundCell.SHELTER,
}
_CHAR_INV = {int(v): k for k, v in _CHAR.items()}


def make_state(rows: list[str], dog: tuple[int, int] | None = None,
               stable: bool = True, **kwargs) -> HoundsState:
    grid = [[_CHAR[ch] for ch in row] for row in rows]
    if dog is None:
        for r, row in enumerate(rows):
            if 'D' in row:
                dog = (r, row.index('D'))
                break
    if dog is not None:
        r, c = dog
        if grid[r][c] == HoundCell.EMPTY:
            grid[r][c] = HoundCell.DOG
    return HoundsState(rows=len(grid), cols=len(grid[0]), grid=grid, dog_pos=dog,
                       dog_facing=int(Facing.NONE), stable=stable, **kwargs)


def blank(rows: int = 7, cols: int = 7, fill: str = '.') -> list[list[str]]:
    return [[fill] * cols for _ in range(rows)]


def to_rows(g: list[list[str]]) -> list[str]:
    return [''.join(r) for r in g]


# 12-21 22:48 局第一命卡死帧（ring t=68.5 附近）：狗 (4,5)
STUCK_ROWS = [
    'SRP...R',
    'PBPP..P',
    'SBRW..R',
    'PBRBB.S',
    'PRRS.DR',
    'PBBBBSR',
    '.......',
]


class TestHoundsM31StuckRepro(unittest.TestCase):

    def test_stuck_frame_digs_down_spartan_not_unsafe_left(self) -> None:
        st = make_state(STUCK_ROWS, dog=(4, 5))
        brain = HoundsBrain('depth')
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'hit_spartan')

    def test_unsafe_left_cell_has_penalty_unsafe_right_too(self) -> None:
        st = make_state(STUCK_ROWS, dog=(4, 5))
        brain = HoundsBrain('depth')
        # 左格 (4,4) 正上方 (3,4)=B 直接压顶；右格 (4,6) 正上方 (3,6)=S 直接压顶
        self.assertEqual(brain._gap_above(st.grid, 4, 4), (0, int(HoundCell.BLOCK_BLUE)))
        self.assertEqual(brain._gap_above(st.grid, 4, 6), (0, int(HoundCell.SPARTAN)))
        self.assertGreaterEqual(brain._cell_penalty(st, 4, 4), 140.0)
        # 狗下面斯巴达列头顶全空 → 无落块罚分
        self.assertEqual(brain._overhead_threat(st, 4, 5), None)
        self.assertEqual(brain._cell_penalty(st, 5, 5), 0.0)


class TestHoundsM31OverheadEscape(unittest.TestCase):

    def test_escape_moves_away_from_hanging_block(self) -> None:
        g = blank()
        g[3][3] = 'B'; g[2][3] = '.'      # 狗正上方头顶紧贴软块
        g[3][2] = 'B'                     # 左列也有悬块 → 不能往左
        g[4][3] = 'D'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'move_right')
        self.assertEqual(act.reason, 'dodge_drop')

    def test_escape_prefers_walkable_over_dig(self) -> None:
        g = blank()
        g[3][3] = 'R'; g[4][2] = '.'; g[4][4] = 'P'; g[4][3] = 'D'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'move_left')
        self.assertEqual(act.reason, 'dodge_drop')

    def test_gap_zero_does_not_waste_time_digging_spartan(self) -> None:
        g = blank(fill='H')
        g[4][2] = '.'; g[4][3] = 'D'; g[4][4] = 'S'
        g[3][3] = 'B'                     # 头顶紧贴软块
        g[3][2] = '.'; g[2][2] = '.'; g[1][2] = '.'; g[0][2] = '.'
        g[3][4] = '.'; g[2][4] = '.'; g[1][4] = '.'; g[0][4] = '.'
        g[5][3] = '.'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        # 左空格可走；右列要挖 5 下斯巴达来不及；向下是空 → 左就够好
        self.assertEqual(act.kind, 'move_left')

    def test_escape_down_when_both_sides_blocked(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[3][3] = 'B'; g[5][3] = '.'   # 头顶紧贴、左右 HARD、下方空
        g[3][2] = 'H'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'drop')
        self.assertEqual(act.reason, 'flash_down')

    def test_escape_dig_soft_down_when_cornered(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[3][3] = 'B'; g[5][3] = 'R'
        g[3][2] = 'H'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'flash_down')

    def test_escape_jump_rate_limited_when_completely_cornered(self) -> None:
        g = blank(fill='H')
        # 头顶是斯巴达（可落但非普通软块）：不走上击块，仍按跳/等待兜底
        g[4][3] = 'D'; g[3][3] = 'S'; g[5][3] = 'S'
        g[3][2] = 'H'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        a1 = brain.decide(st)
        self.assertEqual(a1.kind, 'jump')
        brain.note_action(a1)
        a2 = brain.decide(st)
        self.assertEqual(a2.kind, 'wait')
        self.assertEqual(a2.reason, 'overhead_cornered')

    def test_overhead_break_up_when_triple_condition(self) -> None:
        # 0.3.21 H33：静态悬块（未确认下落）不再原地抬头上击；左右/下方全堵时只跳/等待
        g = blank(fill='H')
        g[4][3] = 'D'; g[3][3] = 'B'; g[5][3] = 'S'
        g[3][2] = 'H'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'jump')

    def test_overhead_break_up_when_unknown_drop_confirmed(self) -> None:
        # 0.3.26 H52 反向修正：头顶 ?（OTHER）可能是下落块占位格，稳定帧也绝不抬头挖；只允许跳/等
        g = blank(fill='H')
        g[4][3] = 'D'; g[3][3] = 'O'; g[5][3] = 'S'
        g[3][2] = 'H'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertNotEqual(act.kind, 'dig_up')
        self.assertEqual(act.kind, 'jump')


class TestHoundsM31WhiteNeighbor(unittest.TestCase):
    """0.3.20 H26：白块=普通灵魂块，不再有「相邻白块会爆裂」的特殊惩罚。"""

    def test_white_neighbor_no_longer_special_penalty(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[4][2] = '.'; g[4][4] = '.'
        g[5][2] = '.'; g[5][4] = '.'
        g[3][4] = 'W'                    # 右列正上方紧贴一块白块：H26 视为普通可落块，不波及邻列
        g[2][4] = '.'; g[1][4] = '.'; g[0][4] = '.'
        g[3][3] = 'H'                    # 狗上方=硬顶（不触发头顶逃跑）
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        self.assertFalse(hasattr(brain, '_white_neighbor_above'))
        self.assertEqual(brain._cell_penalty(st, 4, 3), 0.0)
        act = brain.decide(st)
        self.assertIn(act.kind, ('move_left', 'move_right'))

    def test_white_neighbor_penalty_removed(self) -> None:
        g = blank()
        g[4][3] = 'D'; g[3][4] = 'W'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        self.assertEqual(brain._cell_penalty(st, 4, 3), 0.0)


class TestHoundsM31Planner(unittest.TestCase):

    def test_drops_when_below_empty(self) -> None:
        g = blank(); g[4][3] = 'D'
        act = HoundsBrain('depth').decide(make_state(to_rows(g), dog=(4, 3)))
        self.assertEqual(act.kind, 'drop')
        self.assertEqual(act.reason, 'falling')

    def test_unstable_drop_when_below_empty_else_wait(self) -> None:
        # 0.3.10 H14：不稳定帧下方可走 → 继续按「下」加速下落；下方有块才等待
        g = blank(); g[5][3] = 'D'; g[6][3] = '.'
        act = HoundsBrain('depth').decide(make_state(to_rows(g), dog=(5, 3), stable=False))
        self.assertEqual(act.kind, 'drop')
        self.assertEqual(act.reason, 'falling_unstable')
        g2 = blank(); g2[5][3] = 'D'; g2[6][3] = 'B'
        act2 = HoundsBrain('depth').decide(make_state(to_rows(g2), dog=(5, 3), stable=False))
        self.assertEqual(act2.kind, 'wait')
        self.assertEqual(act2.reason, 'unstable')

    def test_unstable_still_dodges_immediate_overhead(self) -> None:
        g = blank(); g[4][3] = 'D'; g[3][3] = 'B'
        st = make_state(to_rows(g), dog=(4, 3), stable=False)
        act = HoundsBrain('depth').decide(st)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertEqual(act.reason, 'dodge_drop')

    def test_hard_and_spike_never_targeted(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[4][2] = '!'; g[4][4] = '!'; g[5][3] = '!'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        act = brain.decide(st)
        self.assertNotIn(act.kind, ('move_left', 'move_right', 'dig_down', 'dig_left', 'dig_right'))
        self.assertEqual(brain._dig_cost(st, (4, 2), int(HoundCell.SPIKE)), 0.0)
        self.assertEqual(brain._dig_cost(st, (5, 3), int(HoundCell.SPIKE)), 0.0)

    def test_current_spike_escapes(self) -> None:
        g = blank(fill='H')
        g[4][3] = '!'; g[4][2] = '.'; g[3][3] = '.'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'move_left')
        self.assertEqual(act.reason, 'spike_escape')

    def test_laser_crouch(self) -> None:
        g = blank(); g[4][3] = 'D'
        st = make_state(to_rows(g), dog=(4, 3), laser_cols=(3,))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'crouch')
        self.assertEqual(act.reason, 'laser')

    def test_pomegranate_when_energy_low(self) -> None:
        g = blank(fill='H')
        g[2][2] = 'D'; g[2][3] = 'B'; g[2][4] = 'G'
        g[2][1] = '.'; g[1][1] = '.'; g[1][2] = '.'; g[1][3] = '.'; g[1][4] = '.'
        g[0][1] = '.'; g[0][2] = '.'; g[0][3] = '.'; g[0][4] = '.'
        st = make_state(to_rows(g), dog=(2, 2), energy=2.0)
        act = HoundsBrain('depth', energy_warn_seconds=18.0).decide(st)
        # 目标石榴在右边、中间隔着软块：第一步挖右侧软块
        self.assertEqual(act.kind, 'dig_right')

    def test_chooses_deeper_path_not_side_shallow(self) -> None:
        g = blank(fill='H')
        g[2][3] = 'D'; g[2][2] = '.'; g[2][4] = '.'
        g[3][2] = 'H'; g[3][4] = 'H'
        g[3][3] = 'B'; g[4][3] = '.'; g[5][3] = '.'
        st = make_state(to_rows(g), dog=(2, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual(act.kind, 'dig_down')

    def test_hard_ratio(self) -> None:
        g1 = [[HoundCell.EMPTY, HoundCell.HARD], [HoundCell.HARD, HoundCell.HARD]]
        self.assertAlmostEqual(grid_hard_ratio(g1), 0.75)
        self.assertEqual(grid_hard_ratio([[HoundCell.EMPTY]]), 0.0)
        # 0.3.11 H16：15:00 局 Depth166 活局硬格 68% 且单帧丢狗，旧阈值 0.55 误判 ended；新判据绝不触发
        self.assertFalse(board_looks_ended(0.68, dog_found=False))
        self.assertFalse(board_looks_ended(0.91, dog_found=False))
        # 真正结算/遮罩：几乎全盘 HARD（≥0.92）且找不到狗才会触发
        self.assertTrue(board_looks_ended(0.92, dog_found=False))
        self.assertTrue(board_looks_ended(1.0, dog_found=False))
        # 找到狗就说明盘面还在（哪怕 HARD 很多）永不触发
        self.assertFalse(board_looks_ended(1.0, dog_found=True))


class TestHoundsM31Spartan(unittest.TestCase):

    def _setup(self) -> tuple[HoundsBrain, HoundsState]:
        g = blank(fill='H')
        g[4][3] = 'D'; g[5][3] = 'S'; g[6][3] = 'H'
        return HoundsBrain('depth'), make_state(to_rows(g), dog=(4, 3))

    def test_spartan_takes_five_hits_and_combo_is_uninterrupted(self) -> None:
        brain, st = self._setup()
        act = brain.decide(st)
        self.assertEqual((act.kind, act.reason), ('dig_down', 'hit_spartan'))
        for i in range(1, SPARTAN_HITS_TO_BREAK):
            brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
            act = brain.decide(st)
            expected = 'break_spartan' if i == SPARTAN_HITS_TO_BREAK - 1 else 'hit_spartan'
            self.assertEqual(act.kind, 'dig_down')
            self.assertEqual(act.reason, expected)

    def test_combo_continues_through_unstable_frames(self) -> None:
        brain, st = self._setup()
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_down')
        brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
        rows = to_rows([[_CHAR_INV[int(cell)] for cell in row] for row in st.grid])
        st_unstable = make_state(rows, dog=(4, 3), stable=False)
        act = brain.decide(st_unstable)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'hit_spartan')

    def test_single_empty_frame_does_not_reset_combo(self) -> None:
        brain, st = self._setup()
        brain.decide(st)
        brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
        # 视觉把裂纹斯巴达误读成空格 1 帧：连击不清零
        g = [[int(cell) for cell in row] for row in st.grid]
        g[5][3] = int(HoundCell.EMPTY)
        st_empty = HoundsState(rows=st.rows, cols=st.cols, grid=g, dog_pos=(4, 3),
                               stable=True, dog_facing=int(Facing.NONE))
        act = brain.decide(st_empty)
        self.assertEqual(act.kind, 'dig_down')
        # 下一帧恢复成斯巴达，继续连击（仍是第 1 下后的状态）
        act2 = brain.decide(st)
        self.assertEqual(act2.reason, 'hit_spartan')
        self.assertEqual(brain._spartan_hits, 1)

    def test_two_empty_frames_clear_combo(self) -> None:
        brain, st = self._setup()
        brain.decide(st)
        brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
        g = [[int(cell) for cell in row] for row in st.grid]
        g[5][3] = int(HoundCell.EMPTY)
        st_empty = HoundsState(rows=st.rows, cols=st.cols, grid=g, dog_pos=(4, 3),
                               stable=True, dog_facing=int(Facing.NONE))
        brain.decide(st_empty)
        brain.decide(st_empty)
        self.assertIsNone(brain._spartan_pos)

    def test_after_five_hits_still_visible_retries_not_blacklists(self) -> None:
        # 0.3.16 H22（推翻 M31 永久拉黑）：发满 5 次但画面仍显示斯巴达 → 第 2 帧确认后重置到 4 续打
        brain, st = self._setup()
        brain.decide(st)
        for _ in range(SPARTAN_HITS_TO_BREAK):
            brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
        act1 = brain.decide(st)
        self.assertNotEqual(act1.kind, 'dig_down')
        act2 = brain.decide(st)
        self.assertEqual(act2.kind, 'dig_down')
        self.assertEqual(act2.reason, 'break_spartan')
        self.assertNotIn((5, 3), brain._exhausted)
        self.assertGreater(brain._dig_cost(st, (5, 3), int(HoundCell.SPARTAN)), 0.0)

    def test_cracked_spartan_reclassified_as_other_block_still_counts(self) -> None:
        brain, st = self._setup()
        brain.decide(st)
        brain.note_dig_executed(5, 3, int(HoundCell.SPARTAN))
        # 第 2 下视觉可能改判成硬块/普通块：仍续击，不从头数
        brain.note_dig_executed(5, 3, int(HoundCell.HARD))
        self.assertEqual(brain._spartan_hits, 2)


class TestHoundsM31LayerAndInvincible(unittest.TestCase):

    def test_layer_dig_once_then_blacklist_after_two_attempts(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[5][3] = 'L'; g[6][3] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        act = brain.decide(st)
        self.assertEqual((act.kind, act.reason), ('dig_down', 'unlock_layer'))
        brain.note_dig_executed(5, 3, int(HoundCell.LAYER))
        act2 = brain.decide(st)
        self.assertEqual(act2.kind, 'dig_down')   # 允许第 2 次补挖（视觉延迟）
        brain.note_dig_executed(5, 3, int(HoundCell.LAYER))
        act3 = brain.decide(st)
        self.assertIn((5, 3), brain._blocked_layers)
        self.assertNotEqual(act3.kind, 'dig_down')
        self.assertEqual(LAYER_MAX_ATTEMPTS, 2)

    def test_generic_invincible_after_six_failed_digs(self) -> None:
        brain = HoundsBrain('depth')
        g = blank(); g[4][3] = 'D'; g[4][4] = 'B'
        st = make_state(to_rows(g), dog=(4, 3))
        for _ in range(INVINCIBLE_DIG_LIMIT):
            brain.note_dig_executed(4, 4, int(HoundCell.BLOCK_BLUE))
        brain.decide(st)   # 下一帧同步跟踪时把 6 次不消失的块加入无敌黑名单
        self.assertIn((4, 4), brain._invincible)
        self.assertEqual(brain._dig_cost(st, (4, 4), int(HoundCell.BLOCK_BLUE)), 0.0)


class TestHoundsM31MoveFailure(unittest.TestCase):

    def test_same_move_fails_three_times_blacklists_direction(self) -> None:
        # 左移 1 步 + 下落到更深行(代价2) 比挖斯巴达(代价5) 便宜 → 首选左移
        g = blank(fill='H')
        g[4][3] = 'D'; g[4][2] = '.'; g[5][2] = '.'; g[4][4] = 'H'
        g[3][3] = 'H'; g[3][2] = 'H'; g[3][4] = 'H'
        g[5][3] = 'S'; g[6][2] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        act = brain.decide(st)
        self.assertEqual(act.kind, 'move_left')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            for _ in range(MOVE_FAIL_LIMIT):
                brain.note_action(act)
            self.assertIn(((4, 3), 'move_left'), brain._move_block_until)
            nxt = brain.decide(st)
            self.assertNotEqual(nxt.kind, 'move_left')
            self.assertEqual(nxt.kind, 'dig_down')   # 换路去打下方斯巴达
            # H53：0.8s 短拉黑过期后，2.5s 假可走格仍拦着同一格左移（不自动反向，改走别的动作）
            with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0 + MOVE_BLOCK_S + 0.1):
                again = brain.decide(st)
                self.assertNotEqual(again.kind, 'move_left')
                self.assertNotEqual(again.kind, 'move_right')   # 保 M31：不自动反向
            # 2.5s 假可走格过期后，左移恢复可选
            with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0 + 2.5 + 0.1):
                again2 = brain.decide(st)
                self.assertEqual(again2.kind, 'move_left')

    def test_different_dog_cell_resets_send_counter(self) -> None:
        g = blank(); g[4][3] = 'D'; g[4][2] = '.'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        brain.decide(st)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=10.0):
            brain.note_action(HoundsAction('move_left', 'switch_col_2'))
            brain.note_action(HoundsAction('move_left', 'switch_col_2'))
            brain._last_dog_cell = (4, 2)   # 狗换格了
            brain.note_action(HoundsAction('move_left', 'switch_col_1'))
            self.assertEqual(brain._same_send_count, 1)
            self.assertNotIn(((4, 2), 'move_left'), brain._move_block_until)


class TestHoundsM31Misc(unittest.TestCase):

    def test_no_dog_waits(self) -> None:
        st = HoundsState(rows=7, cols=7, grid=[[0] * 7 for _ in range(7)], dog_pos=None, stable=True)
        self.assertEqual(HoundsBrain('depth').decide(st).kind, 'wait')

    def test_out_of_grid_dog_waits(self) -> None:
        st = HoundsState(rows=7, cols=7, grid=[[0] * 7 for _ in range(7)], dog_pos=(9, 3),
                         dog_facing=int(Facing.NONE), stable=True)
        self.assertEqual(HoundsBrain('depth').decide(st).kind, 'wait')

    def test_profile_fallback_and_walkable_helper(self) -> None:
        self.assertEqual(HoundsBrain('unknown').profile, 'safe')   # H12 默认/兜底改为稳健推进
        self.assertTrue(is_walkable(HoundCell.POMEGRANATE))
        self.assertFalse(is_walkable(HoundCell.SPIKE))

    def test_fallback_jump_rate_limited(self) -> None:
        g = blank(fill='H'); g[4][3] = 'D'; g[3][3] = 'H'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('depth')
        a1 = brain.decide(st)
        self.assertEqual(a1.kind, 'jump')
        brain.note_action(a1)
        a2 = brain.decide(st)
        self.assertEqual(a2.kind, 'wait')


class TestHoundsH11ScrollSupportExplore(unittest.TestCase):
    """0.3.9 H11：滚屏清缓存 / 破支撑让石榴掉落 / 低能量主动挖路。"""

    def test_scroll_resets_exhausted_and_move_blocks(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            'SD.....',
            'GHHHHHH',
            'PPPBBBP',
            'PBPSPBB',
            'BBPPHBB',
        ]
        brain = HoundsBrain('depth')
        brain.decide(make_state(rows, dog=(4, 1)))
        brain.note_dig_executed(4, 0, int(HoundCell.SPARTAN))
        brain._exhausted.add((4, 0))
        brain._move_block_until[(4, 1, 'move_left')] = 1e18
        # 滚屏后多格变化（新盘面与旧盘面差异 ≥4 格）→ 旧屏坐标拉黑全部作废
        scrolled = [
            '.......',
            '.......',
            '.......',
            '.......',
            'SD.....',
            'PSHHHHB',
            'PBBPR.R',
            'WPBWP.S',
            'RSSSRRR',
        ]
        brain.decide(make_state(scrolled, dog=(4, 1)))
        self.assertEqual(brain._exhausted, set())
        self.assertEqual(brain._move_block_until, {})

    def test_break_support_block_under_fruit_drops_fruit(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '...G...',
            '..DB...',
            '..HH...',
            '.......',
            '.......',
            '.......',
        ]
        brain = HoundsBrain('depth')
        act = brain.decide(make_state(rows, dog=(4, 2), energy=10.0))
        self.assertEqual((act.kind, act.reason), ('dig_right', 'break_fruit_support'))

    def test_low_energy_no_path_digs_soft_block_below(self) -> None:
        rows = [
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HH.DHHH',
            'HHHBHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
        ]
        brain = HoundsBrain('depth')
        act = brain.decide(make_state(rows, dog=(3, 3), energy=5.0))
        self.assertEqual(act.kind, 'dig_down')
        self.assertIn(act.reason, ('energy_dig', 'explore_dig_down'))

    def test_walk_in_unsafe_fruit_not_chased_under_hanging_block(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '...P...',
            '...G...',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        brain = HoundsBrain('depth')
        # 石榴格 (4,3) 正上方有悬块 P → 不允许直接走进去
        st = make_state(rows, dog=(4, 2), energy=10.0)
        self.assertFalse(brain._walk_in_safe(st, 4, 3))
        act = brain.decide(st)
        self.assertNotEqual(act.kind, 'move_right')


class TestHoundsH12SafeSpartanEscape(unittest.TestCase):

    def test_default_profile_is_safe(self) -> None:
        self.assertEqual(HoundsBrain().profile, 'safe')

    def test_depth26_overhead_cornered_digs_clear_column_spartan(self) -> None:
        # 12-22 局 Depth26 截图盘面：狗 (4,2) 头顶 B；左侧 (4,1)=P 但上方 (3,1)=B 不安全；
        # 右侧 (4,3)=S 且右列上方全空 → 必须连挖斯巴达打通，而不是 jump→wait(overhead_cornered) 死等
        rows = [
            'PRP...B',
            'SSP.S.B',
            'R.P.SPP',
            'BBB.RRB',
            'PPDSS.B',
            'WBSRW.W',
            'WBBRWSR',
            'SSBPSBW',
            'BWWRBRR',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 2), energy=78.0)
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_right')
        self.assertEqual(act.reason, 'dodge_drop')
        for _ in range(5):
            act = brain.decide(st)
            self.assertEqual(act.kind, 'dig_right')
            brain.note_action(act)
            brain.note_dig_executed(4, 3, int(HoundCell.SPARTAN))
        self.assertEqual(brain._spartan_hits, 5)


class TestHoundsH13ScrollResetAndRiskCommit(unittest.TestCase):

    def test_scroll_resets_stale_spartan_combo(self) -> None:
        # Depth42→45 滚屏：旧盘 (5,3) 斯巴达刚打满 5 下；新盘同屏坐标 (5,3) 又是新斯巴达。
        # H13：diff>=4 时清 _spartan_pos/_spartan_hits/_exhausted 等，不能把新斯巴达当已挖空。
        old_rows = [
            'RRRRRRR',
            'RRRRRRR',
            'RRRRRRR',
            'RRRRRRR',
            'RRRDRRR',
            'RRRSRRR',
            'RRRRRRR',
            'RRRRRRR',
            'RRRRRRR',
        ]
        new_rows = [
            'PPP.PPP',
            'PPP.PPP',
            'PPP.PPP',
            'PPP.PPP',
            'PPPD...',
            'PPPS...',
            'PPPPPPP',
            'PPPPPPP',
            'PPPPPPP',
        ]
        brain = HoundsBrain('safe')
        st_old = make_state(old_rows, dog=(4, 3), energy=60.0)
        brain.decide(st_old)
        brain._spartan_pos = (5, 3)
        brain._spartan_hits = SPARTAN_HITS_TO_BREAK
        st_new = make_state(new_rows, dog=(4, 3), energy=60.0)
        act = brain.decide(st_new)
        self.assertIsNone(brain._spartan_pos)
        self.assertNotIn((5, 3), brain._exhausted)
        self.assertEqual(act.kind, 'dig_down')

    def test_depth116_strict_deadlock_enters_risk_commit_and_digs(self) -> None:
        # 12-22 13:11:35 Depth116 原盘：严格安全 reach 只有起点；H13 放宽悬块下方后应 move_left 进 (4,4)，
        # commit 抑制 escape_overhead 后下一帧 dig_left 挖 (4,3) W，而不是 wait(stuck_wait) 到能量耗尽。
        rows = [
            'PRHW...',
            'PHHHP..',
            'PRHRP..',
            'PRSRR..',
            'WPRW.D.',
            'IHHHHHH',
            'PRRWPWW',
            'RRPHHWP',
            'WRHHHHP',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 5), energy=57.83)
        act = brain.decide(st)
        self.assertEqual(act.kind, 'move_left')
        self.assertEqual(brain._commit_pos, (4, 4))
        st2 = make_state(rows, dog=(4, 4), energy=57.0)
        act2 = brain.decide(st2)
        self.assertEqual(act2.kind, 'dig_left')
        self.assertNotEqual(act2.reason, 'dodge_drop')

    def test_gap2_overhead_does_not_trigger_immediate_escape(self) -> None:
        # 统一 gap 语义：头顶隔 2 格可落块只计罚分，不触发 dodge_drop 弹回（Depth45 乒乓根因）
        rows = [
            '...R...',
            '...R...',
            '...R...',
            '.......',
            '.......',
            '...D...',
            '.......',
            '.......',
            '.......',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(5, 3), energy=60.0)
        act = brain.decide(st)
        self.assertNotEqual(act.reason, 'dodge_drop')



class TestHoundsH14InvincibleTTL(unittest.TestCase):

    def test_invincible_block_expires(self) -> None:
        g = blank(); g[4][3] = 'D'; g[5][3] = 'B'
        st = make_state(to_rows(g), dog=(4, 3))
        b = HoundsBrain('safe')
        b._mark_invincible((5, 3))
        self.assertTrue(b._is_invincible((5, 3)))
        self.assertEqual(b._dig_cost(st, (5, 3), int(__import__('arcade_ace.games.hounds_brain', fromlist=['HoundCell']).HoundCell.BLOCK_BLUE)), 0.0)
        b._invincible_at[(5, 3)] = 0.0
        self.assertFalse(b._is_invincible((5, 3)))
        self.assertGreater(b._dig_cost(st, (5, 3), int(__import__('arcade_ace.games.hounds_brain', fromlist=['HoundCell']).HoundCell.BLOCK_BLUE)), 0.0)


class TestHoundsH15SameColorGroup(unittest.TestCase):

    def test_same_color_component_discount(self) -> None:
        from arcade_ace.games.hounds_brain import HoundCell
        g = blank()
        g[4][3] = 'D'
        # 5 个连通蓝块：中心 (5,3)，右 (5,4)、下 (6,3)、左 (5,2)、上 (4,3) 是狗不算块
        g[5][3] = 'B'; g[5][4] = 'B'; g[5][2] = 'B'; g[6][3] = 'B'; g[6][4] = 'B'
        st = make_state(to_rows(g), dog=(4, 3))
        b = HoundsBrain('safe')
        blue = int(HoundCell.BLOCK_BLUE)
        self.assertEqual(b._same_color_group_size(st, 5, 3, blue), 5)
        self.assertLess(b._dig_cost(st, (5, 3), blue), 0.5)
        g2 = blank(); g2[4][3] = 'D'; g2[5][3] = 'B'
        st2 = make_state(to_rows(g2), dog=(4, 3))
        self.assertEqual(b._same_color_group_size(st2, 5, 3, blue), 1)
        self.assertAlmostEqual(b._dig_cost(st2, (5, 3), blue), 1.0)


class TestHoundsH17MoveFailPersist(unittest.TestCase):

    def test_jump_between_failed_moves_does_not_reset_counter(self) -> None:
        # 0.3.13 H17：Depth67 局 move_left 与 stuck_jump 交替 → 旧版每次 jump 清零失败计数
        g = blank(); g[4][3] = 'D'; g[4][2] = '.'
        st = make_state(to_rows(g), dog=(4, 3))
        brain = HoundsBrain('safe')
        brain.decide(st)   # 记录 _last_dog_cell=(4,3)
        mv = HoundsAction('move_left', 'switch_col_2')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=200.0):
            brain.note_action(mv)
            brain.note_action(mv)
            brain.note_action(HoundsAction('jump', 'stuck_jump'))
            brain.note_action(mv)
            self.assertIn(((4, 3), 'move_left'), brain._move_block_until)


class TestHoundsH18H19H20Pomegranate(unittest.TestCase):

    def test_cracked_spartan_is_spartan_block(self) -> None:
        # 0.3.14 H18：火心熄灭后的龟裂/碎木斯巴达仍按斯巴达块处理（可挖、参与 5 连击）
        self.assertTrue(is_spartan(int(HoundCell.SPARTAN)))
        self.assertTrue(is_spartan(int(HoundCell.SPARTAN_CRACKED)))

    def test_adjacent_pomegranate_prioritized_over_drop(self) -> None:
        # 0.3.14 H19：狗 (4,3)，左侧紧邻石榴 (4,2)，脚下是空格；旧版先 drop 离开 → 永远不捡
        g = blank(); g[4][3] = 'D'; g[4][2] = 'G'
        st = make_state(to_rows(g), dog=(4, 3), energy=80.0)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual(act.kind, 'move_left')
        self.assertEqual(act.reason, 'adjacent_pomegranate_left')

    def test_adjacent_pomegranate_under_overhead_stack_not_taken(self) -> None:
        # 15:57 Depth46 实局：石榴正上方压着 4 块（S/S/W/P），钻进去吃会被落块砸 → 不走
        # 0.3.18 H23：该保守规则现在只约束 100 层后（第一关 100 层前改为允许吃一口就撤，见新单测）
        rows = ['PBP..SB', 'WSW.PWW', 'PBS.PSP', 'RPS.WRP', 'SSGDPSW',
                'WPSWRRP', 'RPBWRPW', 'RRRRWRR', 'RPWBWBR']
        st = make_state(rows, dog=(4, 3), energy=46.0, depth=120)
        act = HoundsBrain('safe').decide(st)
        self.assertNotEqual(act.reason, 'adjacent_pomegranate_left')

    def test_safe_profile_seeks_pomegranate_at_46_energy(self) -> None:
        # 0.3.14 H20：safe 阈值 18*3=54；46% 能量就必须开始找石榴（旧 27 不找）
        rows = ['PBP..SB', 'WSW.PWW', 'PBS.PSP', 'RPS.WRP', 'SSGDPSW',
                'WPSWRRP', 'RPBWRPW', 'RRRRWRR', 'RPWBWBR']
        st = make_state(rows, dog=(4, 3), energy=46.0)
        brain = HoundsBrain('safe')
        step = brain._plan_to_pomegranate(st)
        drop_sup = brain._plan_drop_support(st)
        self.assertIsNotNone(step if step is not None else drop_sup)
        # depth profile 不受影响：27 以下才找
        self.assertEqual(HoundsBrain('depth').energy_warn_seconds, 18.0)


class TestHoundsH21EdgeSpartanNotSpike(unittest.TestCase):
    """0.3.15 H21：边缘列(0/6)带 20~23% 棋盘紫边的斯巴达被判成 SPIKE，导致 Depth116 狗堵在 (4,2) 60s+。"""

    def test_edge_spartan_bg_threshold_allows_board_border(self) -> None:
        from arcade_ace.data import palette
        # 实帧取色：(4,0)/(1,6) 斯巴达 bg=0.200/0.231，旧上限 0.18 全部落到 SPIKE '!'；正常格 (8,4) bg=0.037
        self.assertGreaterEqual(float(palette.HOUNDS_SPARTAN_BG_MAX), 0.24)
        self.assertLess(float(palette.HOUNDS_SPARTAN_BG_MAX), 0.35)

    def test_depth116_left_edge_spartan_is_planned_and_dug(self) -> None:
        # 12-22 16:43 局原网格（边缘 S 被旧视觉读成 ! 时全程 wait(stuck_wait)）
        rows = ['....RPP', 'R...RWS', 'R.HHHPW', 'P....PP', 'S.D..RW',
                'IHHHHHH', 'RPRWWRP', 'WRWRWHW', 'WRHRSWP']
        b = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 2), energy=19.0, depth=116)
        act = b.decide(st)
        self.assertEqual(act.kind, 'move_left')
        # 走到 (4,1) 后应向左挖斯巴达（而非等待/绕圈）
        st2 = make_state(rows, dog=(4, 1), energy=19.0, depth=116)
        st2.dog_facing = int(Facing.LEFT)
        act2 = HoundsBrain('safe').decide(st2)
        self.assertEqual(act2.kind, 'dig_left')
        self.assertEqual(act2.reason, 'dig_spartan_0')


class TestHoundsH22SpartanNotExhausted(unittest.TestCase):
    """0.3.16 H22：5 次发包后画面仍是 SPARTAN/CRACKED，不得永久拉黑（17:06 局卡 68s 掉两命）。"""

    ROWS = [
        '.......',
        'S......',
        'B......',
        'BPC....',
        'RBPHHHD',
        'RBBSPPC',
        'PPPPPPP',
        'BHHHBBB',
        'PBPBBBB',
    ]

    def test_full_hits_still_cracked_resets_combo_and_continues(self) -> None:
        b = HoundsBrain('safe')
        st = make_state(self.ROWS, dog=(4, 6), energy=40.0, depth=104)
        b._spartan_pos = (5, 6)
        b._spartan_hits = 5
        # 连续两帧确认仍为 C：旧版在此 _exhausted.add((5,6)) 永久无路；新版重置到 4 续打
        b._sync_tracking(st, 4, 6)
        b._sync_tracking(st, 4, 6)
        self.assertNotIn((5, 6), b._exhausted)
        self.assertEqual(b._spartan_pos, (5, 6))
        self.assertEqual(b._spartan_hits, 4)
        act = b.decide(st)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'break_spartan')
        self.assertGreater(b._dig_cost(st, (5, 6), int(HoundCell.SPARTAN_CRACKED)), 0.0)

    def test_still_spartan_never_added_to_exhausted(self) -> None:
        b = HoundsBrain('safe')
        st = make_state(self.ROWS, dog=(4, 6), energy=40.0, depth=104)
        # 反复模拟「5 次发满但没碎」的循环，5 轮都不能黑名单
        for _ in range(5):
            b._spartan_pos = (5, 6)
            b._spartan_hits = 5
            b._sync_tracking(st, 4, 6)
            b._sync_tracking(st, 4, 6)
            self.assertNotIn((5, 6), b._exhausted)
            # 0.3.25 H47：第 1 个失败周期重置到 need-1=4 续打；连续 2 周期仍失败 → 短冷却释放（绝不永久拉黑）
            if b._spartan_pos is not None:
                self.assertEqual(b._spartan_hits, 4)
            else:
                self.assertTrue(b._spartan_cooling((5, 6)))


class TestHoundsH23EarlyHarvestAndWhiteFall(unittest.TestCase):
    """0.3.18 H23：100 层前吃左右石榴/问号币；白块掉落躲避；标题页/商店页结束判定。"""

    def test_early_adjacent_pomegranate_under_gap0_stack_is_not_eaten_before_100(self) -> None:
        # 20:25:55 实局：狗 (4,3)、石榴 (4,4) 紧邻但目标格正上方 gap0 压 W；
        # 0.3.29 H63 安全闸：100 层前也不允许在 gap0 悬块正下方横移贪吃（旧 H23 允许，已收紧）
        rows = ['PBP..SB', 'WSW.PWW', 'PBS.PSP', 'RPS.WRP', 'SSGDPSW',
                'WPSWRRP', 'RPBWRPW', 'RRRRWRR', 'RPWBWBR']
        st = make_state(rows, dog=(4, 3), energy=46.0, depth=46)
        act = HoundsBrain('safe').decide(st)
        self.assertNotEqual(act.reason, 'adjacent_pomegranate_left')

    def test_early_adjacent_pomegranate_under_gap2_static_stack_is_eaten(self) -> None:
        # 0.3.29 H63：仅上方 gap≥2 的静态悬块允许 100 层前“吃一口就撤”
        g = blank(7, 7)
        g[1][4] = 'R'     # 与狗行相隔 2 个空格（gap=2）
        g[4][3] = 'D'
        g[4][4] = 'G'
        st = make_state(to_rows(g), dog=(4, 3), energy=46.0, depth=46)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual((act.kind, act.reason), ('move_right', 'adjacent_pomegranate_right'))

    def test_early_adjacent_item_is_eaten(self) -> None:
        g = blank(); g[4][3] = 'D'; g[4][4] = 'I'
        st = make_state(to_rows(g), dog=(4, 3), energy=85.0, depth=26)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual((act.kind, act.reason), ('move_right', 'adjacent_item_right'))

    def test_early_routes_sideways_to_item_instead_of_drop(self) -> None:
        # 20:24:57 同类：能量高（>54）旧版直接下挖；100 层前应横移去吃右侧道具
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '..D.I..',
            '.......',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(4, 2), energy=86.0, depth=12)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual(act.kind, 'move_right')
        self.assertEqual(act.reason, 'item_path')

    def test_after_100_high_energy_item_not_detoured(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '..D.I..',
            '.......',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(4, 2), energy=86.0, depth=120)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual(act.kind, 'drop')

    def test_gap2_white_overhead_no_longer_special_dodge(self) -> None:
        # 0.3.20 H26：删除「白块 gap2 特判」；普通悬块 gap=2 仍按 H13 走路径/下落，不弹回乒乓
        rows = [
            '.......',
            '.......',
            '...W...',
            '.......',
            '.......',
            '...D...',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(5, 3), energy=60.0, depth=80)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual(act.kind, 'drop')
        self.assertEqual(act.reason, 'falling')

    def test_shop_title_grid_counts_as_invalid_even_with_fake_dog(self) -> None:
        self.assertTrue(board_looks_invalid(0.857, dog_found=True))
        self.assertFalse(board_looks_invalid(0.68, dog_found=False))
        self.assertTrue(board_looks_invalid(0.95, dog_found=False))


if __name__ == '__main__':
    unittest.main()
class TestHoundsH24H25WhiteBombAndFallingTracker(unittest.TestCase):
    """0.3.19 H24 白块硬避让 → 0.3.20 H26 删除（白块=普通灵魂块）；H25 下落跟踪保留。"""

    def test_h26_dig_down_into_white_below_now_allowed(self) -> None:
        # 21:06:53 同结构：旧 H24 一刀切禁 dig_down 白块 → 唯一向下路封死困死；H26 恢复普通软块处理
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '......D',
            'HHHHHSW',
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 6), energy=83.0)
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_down')
        self.assertGreater(brain._dig_cost(st, (5, 6), int(HoundCell.BLOCK_WHITE)), 0.0)

    def test_h26_spartan_above_white_can_still_be_broken(self) -> None:
        # 21:08:32 同结构：白块下方不再禁止打斯巴达，5 连击正常继续
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '...S.D.',
            'HHH.HSH',
            'HHH.HWH',
            'HHHHHHH',
            'HHHHHHH',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 5), energy=66.0)
        self.assertGreater(brain._dig_cost(st, (5, 5), int(HoundCell.SPARTAN)), 0.0)
        brain._spartan_pos = (5, 5)
        brain._spartan_hits = 2
        self.assertIsNotNone(brain._spartan_combo_action(st, 4, 5))
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_down')

    def test_h26_drop_into_shaft_ending_on_white_now_allowed(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '...D...',
            'HHH.HHH',
            'HHHWHHH',
            'HHHHHHH',
            'HHHHHHH',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 3), energy=80.0)
        edges = brain._edges(st, 4, 3)
        self.assertTrue(any(act == 'drop' for (_r, _c, act, _cost) in edges))
        self.assertEqual(brain.decide(st).kind, 'drop')

    def test_horizontal_white_escape_still_allowed_for_h13(self) -> None:
        # H13 既有逃路：横向挖 W 仍允许；H26 后普通挖白块同样允许
        rows = [
            'PRHW...',
            'PHHHP..',
            'PRHRP..',
            'PRSRR..',
            'WPRW.D.',
            'OHHHHHH',
            'PRRWPWW',
            'RRPHHWP',
            'WRHHHHP',
        ]
        brain = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 4), energy=57.0)
        self.assertGreater(brain._dig_cost(st, (4, 3), int(HoundCell.BLOCK_WHITE)), 0.0)

    def _grid_with_block(self, row: int, col: int, ch: str = 'P',
                         dog: tuple[int, int] = (5, 3)) -> list[str]:
        rows = [['.'] * 7 for _ in range(9)]
        for r in range(6, 9):
            for c in range(7):
                rows[r][c] = 'H'
        rows[5][1] = 'H'
        rows[5][5] = 'H'
        rows[dog[0]][dog[1]] = 'D'
        rows[row][col] = ch
        return [''.join(r) for r in rows]

    def test_falling_block_tracker_triggers_before_static_gap2(self) -> None:
        brain = HoundsBrain('safe')
        act = None
        for i, row in enumerate((0, 1, 2)):
            rows = self._grid_with_block(row, 3, 'P', dog=(5, 3))
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=10.0 + i * 0.08)
            act = brain.decide(st)
        self.assertIsNotNone(act)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertEqual(act.reason, 'falling_block_escape')

    def test_h26_falling_white_in_neighbor_does_not_trigger_escape(self) -> None:
        # H26：白块不会波及邻列 → 邻列白块下落不再触发本狗逃生（只有狗正上方列触发）
        brain = HoundsBrain('safe')
        act = None
        for i, row in enumerate((0, 1, 2)):
            rows = self._grid_with_block(row, 4, 'W', dog=(5, 3))
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=20.0 + i * 0.08)
            act = brain.decide(st)
        self.assertIsNotNone(act)
        self.assertNotEqual(act.reason, 'falling_white_escape')
        self.assertFalse((act.reason or '').startswith('falling_white'))

    def test_static_or_short_history_does_not_trigger_falling(self) -> None:
        brain = HoundsBrain('safe')
        act = None
        for i in range(3):
            rows = self._grid_with_block(2, 3, 'P', dog=(5, 3))
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=30.0 + i * 0.08)
            act = brain.decide(st)
        self.assertFalse((act.reason or '').startswith('falling_'))

    def test_falling_tracker_requires_same_class_and_recent_frames(self) -> None:
        brain = HoundsBrain('safe')
        for i, ch in enumerate(('P', 'R', 'B')):
            rows = self._grid_with_block(i, 3, ch, dog=(5, 3))
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=40.0 + i * 0.08)
            act = brain.decide(st)
        self.assertFalse((act.reason or '').startswith('falling_'))


class TestHoundsH27H28ShakeAndBreakout(unittest.TestCase):
    """0.3.20 H27 抖动预警 + H28 困死强制出洞。"""

    def _grid_with_block(self, row: int, col: int, ch: str = 'P',
                         dog: tuple[int, int] = (5, 3)) -> list[str]:
        rows = [['.'] * 7 for _ in range(9)]
        for r in range(6, 9):
            for c in range(7):
                rows[r][c] = 'H'
        rows[5][1] = 'H'
        rows[5][5] = 'H'
        rows[dog[0]][dog[1]] = 'D'
        rows[row][col] = ch
        return [''.join(r) for r in rows]

    def test_shake_tracker_requires_two_oscillating_steps(self) -> None:
        from arcade_ace.games.hounds_brain import ShakeTracker
        grid = [[0] * 7 for _ in range(9)]
        grid[5][3] = int(HoundCell.DOG)
        grid[2][3] = int(HoundCell.BLOCK_PURPLE)
        tr = ShakeTracker()
        for i, x in enumerate((0.50, 0.57, 0.50)):
            tr.update(10.0 + i * 0.07, {(2, 3): x})
        got = tr.shaking_cells(grid, (5, 3))
        self.assertIn(3, got)
        self.assertEqual(got[3][0], 2)
        # 被攻击目标格排除（自身受击动画抖动不算落块）
        self.assertEqual(tr.shaking_cells(grid, (5, 3), exclude={(2, 3)}), {})
        # 单次位移/静止不触发
        tr2 = ShakeTracker()
        for i, x in enumerate((0.50, 0.50, 0.58)):
            tr2.update(10.0 + i * 0.07, {(2, 3): x})
        self.assertEqual(tr2.shaking_cells(grid, (5, 3)), {})

    def test_h27_shaking_column_above_dog_triggers_early_escape(self) -> None:
        brain = HoundsBrain('safe')
        act = None
        for i, x in enumerate((0.50, 0.58, 0.50)):
            rows = self._grid_with_block(2, 3, 'P', dog=(5, 3))
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=50.0 + i * 0.07,
                            shake_obs={(2, 3): x})
            act = brain.decide(st)
        self.assertIn(3, brain.last_shaking_cols)
        self.assertIsNotNone(act)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertEqual(act.reason, 'dodge_drop')

    def test_h27_shaking_column_is_not_walked_into(self) -> None:
        brain = HoundsBrain('safe')
        rows = self._grid_with_block(2, 4, 'P', dog=(5, 3))
        st = None
        for i, x in enumerate((0.50, 0.58, 0.50)):
            st = make_state(rows, dog=(5, 3), energy=80.0, ts=60.0 + i * 0.07,
                            shake_obs={(2, 4): x})
            brain.decide(st)
        self.assertIn(4, brain.last_shaking_cols)
        self.assertFalse(brain._walk_in_safe(st, 5, 4))

    def test_h28_stuck_wait_timeout_breaks_out_to_safe_neighbor(self) -> None:
        rows = self._grid_with_block(0, 0, '.', dog=(5, 3))   # 周围仅左右空格，深层全 H
        st = make_state(rows, dog=(5, 3), energy=90.0, idle_seconds=1.6)
        act = HoundsBrain('safe').decide(st)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertEqual(act.reason, 'breakout_side')

    def test_h28_stuck_wait_falls_back_to_dig_soft_below(self) -> None:
        rows = [
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HHHHHHH',
            'HHHDHHH',
            'HHHWHHH',
            'HHHHHHH',
            'HHHHHHH',
        ]
        st = make_state(rows, dog=(5, 3), energy=90.0, idle_seconds=1.6)
        brain = HoundsBrain('safe')
        # 正常规划有路时仍由 _plan_next_step 决定（dig_soft）；直接验强制出洞的优先级阶梯
        act = brain._forced_breakout(st, 5, 3)
        self.assertIsNotNone(act)
        self.assertEqual(act.kind, 'dig_down')
        self.assertEqual(act.reason, 'breakout_dig')


class TestHoundsH30ToH34UnknownOscillation(unittest.TestCase):
    """0.3.21 H30–H34：OTHER 不再当道具/安全落点；下落追踪兼容 ? 闪烁；确认下落才上击；抗振荡。"""

    def test_h30_adjacent_other_is_not_eaten(self) -> None:
        g = blank(); g[4][3] = 'D'; g[4][4] = 'O'
        st = make_state(to_rows(g), dog=(4, 3), energy=85.0, depth=26)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual(act.kind, 'drop')   # 下方空 → 直接下落，不再被未知格诱骗横移

    def test_h30_other_is_not_walkable(self) -> None:
        self.assertFalse(is_walkable(int(HoundCell.OTHER)))
        self.assertTrue(is_walkable(int(HoundCell.COIN)))

    def test_h30_escape_falls_back_to_other_only_when_boxed(self) -> None:
        g = blank(fill='H')
        g[4][3] = 'D'; g[3][3] = 'O'        # 头顶紧贴未知（确认高风险）
        g[4][2] = 'O'                       # 左格也是未知：仅作为最后逃生备选
        g[5][3] = 'S'
        st = make_state(to_rows(g), dog=(4, 3))
        act = HoundsBrain('depth').decide(st)
        self.assertEqual((act.kind, act.reason), ('move_left', 'dodge_drop_unknown'))

    def test_h32_unknown_flicker_still_counts_as_falling(self) -> None:
        brain = HoundsBrain('safe')
        act = None
        for i, ch in enumerate(('W', 'O', 'W')):
            rows = [['.'] * 7 for _ in range(9)]
            for rr in (6, 7, 8):
                for cc in range(7):
                    rows[rr][cc] = 'H'
            rows[5][1] = 'H'; rows[5][5] = 'H'; rows[5][3] = 'D'
            rows[i][3] = ch
            st = make_state([''.join(rr) for rr in rows], dog=(5, 3), energy=80.0,
                            ts=10.0 + i * 0.08)
            act = brain.decide(st)
        self.assertIsNotNone(act)
        self.assertEqual(act.reason, 'falling_block_escape')

    def test_h34_oscillation_forbids_return_col_and_forces_dig(self) -> None:
        from unittest import mock
        brain = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            for pos in ((4, 3), (4, 4), (4, 3), (4, 4)):
                brain._update_oscillation(*pos)
        st = make_state(to_rows(blank(fill='H')), dog=(4, 4), energy=20.0, depth=121)
        self.assertIn(3, brain._osc_forbid_cols)
        self.assertTrue(brain._moves_into_forbidden(4, HoundsAction('move_left', 'item_path')))
        anti = brain._anti_oscillation_action(st, 4, 4, int(HoundCell.BLOCK_RED))
        self.assertIsNotNone(anti)
        self.assertEqual((anti.kind, anti.reason), ('dig_down', 'anti_oscillation_dig'))


class TestHoundsH35ToH39PocketSpartan(unittest.TestCase):
    """0.3.22 H35–H39：12-23 12:46 两局真实 ring 盘面回归（裂纹斯巴达/封路口袋/防打断）。"""

    _CHAR = {'.': 0, 'R': 1, 'B': 2, 'P': 3, 'W': 4, 'S': 5, 'H': 6, 'O': 7,
             'D': 8, '?': 9, 'L': 10, '!': 11, 'C': 12, 'I': 13}
    RING1 = 'PPHHH.S|.H....S|S.....P|S......|P..CD..|OHHHHHH|BPBBPBP|BBPPPPP|BBBBWSB'
    RING2 = '.HHHHHH|.......|.....B.|H.BBWSB|D..PBPP|SH.HBHP|PSPSPSP|BBBBBBP|HPHPHBH'

    def _parse(self, text: str) -> list[list[int]]:
        return [[self._CHAR[ch] for ch in row] for row in text.split('|')]

    def _state(self, text: str, dog: tuple[int, int], energy: float = 6.0, depth: int = 156) -> HoundsState:
        return HoundsState(rows=9, cols=7, grid=self._parse(text), dog_pos=dog,
                           stable=True, energy=energy, lives=3, depth=depth)

    def test_h35_cracked_spartan_starts_at_need_one_then_confirm_hold(self) -> None:
        st = self._state(self.RING1, (4, 4))
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_left')          # 左邻 C 只差 1 下
        self.assertAlmostEqual(brain._dig_cost(st, (4, 3), int(HoundCell.SPARTAN_CRACKED)), 1.0)
        brain.note_dig_executed(4, 3, int(HoundCell.SPARTAN_CRACKED))
        self.assertEqual((brain._spartan_need, brain._spartan_hits), (1, 1))
        hold = brain.decide(st)
        self.assertEqual((hold.kind, hold.reason), ('wait', 'spartan_confirm_hold'))
        # 第二帧确认后仍显示 C：H22 不拉黑、重置到 need-1=0，再由寻路重新补刀（绝不向右 breakout）
        retry = brain.decide(st)
        self.assertEqual(retry.kind, 'dig_left')
        self.assertNotEqual(retry.kind, 'move_right')

    def test_h35_five_hit_spartan_confirm_never_falls_to_breakout(self) -> None:
        st = self._state(self.RING2, (4, 0), energy=99.0, depth=160)
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertEqual((act.kind, act.reason), ('dig_down', 'hit_spartan'))
        for _ in range(SPARTAN_HITS_TO_BREAK):
            brain.note_dig_executed(5, 0, int(HoundCell.SPARTAN))
        hold = brain.decide(st)
        self.assertEqual((hold.kind, hold.reason), ('wait', 'spartan_confirm_hold'))
        self.assertNotEqual(hold.reason, 'breakout_jump')
        retry = brain.decide(st)
        self.assertEqual((retry.kind, retry.reason), ('dig_down', 'break_spartan'))

    def test_h36_ring1_pocket_exit_is_left_barrier_gap_not_dead_right(self) -> None:
        st = self._state(self.RING1, (4, 4))
        brain = HoundsBrain('safe')
        brain._prev_dir = 1
        act = brain._forced_breakout(st, 4, 4)
        self.assertIsNotNone(act)
        self.assertNotEqual(act.kind, 'move_right')
        self.assertEqual(act.kind, 'dig_left')           # 先打掉挡在出口路径上的 C
        self.assertEqual(act.reason, 'pocket_escape')
        self.assertEqual(brain._pocket_exit_col, 0)
        self.assertEqual(brain._pocket_barrier_row, 5)
        self.assertTrue(brain._pocket_active)

    def test_h36_exit_approach_bypasses_h34_forbid_only_on_path(self) -> None:
        g = self._parse(self.RING1)
        g[4][3] = int(HoundCell.EMPTY)                   # C 已碎，左一格可走
        st = HoundsState(rows=9, cols=7, grid=g, dog_pos=(4, 4), stable=True,
                         energy=6.0, lives=3, depth=156)
        brain = HoundsBrain('safe')
        first = brain.decide(st)
        self.assertEqual(first.kind, 'move_left')
        # H34 禁列若包含 3（出口路径列），仍不得阻断去出口的路
        brain._osc_forbid_cols = {3}
        self.assertFalse(brain._moves_into_forbidden(4, HoundsAction('move_left', 'switch_col_3')))
        # 不在路径上的反向列仍由 H34 正常拦截
        brain._osc_forbid_cols = {5}
        self.assertTrue(brain._moves_into_forbidden(4, HoundsAction('move_right', 'switch_col_5')))

    def test_h37_pocket_blocks_coin_on_dead_right_side(self) -> None:
        g = self._parse(self.RING1)
        g[4][5] = int(HoundCell.COIN)                    # 狗右侧死路放一个问号币
        st = HoundsState(rows=9, cols=7, grid=g, dog_pos=(4, 4), stable=True,
                         energy=6.0, lives=3, depth=156)
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertTrue(brain._pocket_active)
        self.assertNotEqual(act.kind, 'move_right')      # 不为右侧死路金币偏离左出口
        self.assertEqual(act.kind, 'dig_left')
        self.assertTrue(brain._pocket_blocks_collectible(
            st, 4, 4, HoundsAction('move_right', 'adjacent_item_right')))

    def test_h37_energy_critical_coin_detour_blocked_but_pomegranate_allowed(self) -> None:
        rows = [['.'] * 7 for _ in range(9)]
        rows[4][3] = 'D'; rows[4][4] = 'I'              # 右侧金币
        st = make_state([''.join(r) for r in rows], dog=(4, 3), energy=5.0, depth=120)
        brain = HoundsBrain('safe')
        brain.decide(st)
        self.assertTrue(brain._pocket_blocks_collectible(
            st, 4, 3, HoundsAction('move_right', 'adjacent_item_right')))
        self.assertFalse(brain._pocket_blocks_collectible(
            st, 4, 3, HoundsAction('move_right', 'adjacent_pomegranate_right')))

    def test_h38_ring2_spartan_hit_lock_blocks_breakout_and_blacklists_right(self) -> None:
        st = self._state(self.RING2, (4, 0), energy=99.0, depth=160)
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertEqual(act.kind, 'dig_down')
        brain.note_dig_executed(5, 0, int(HoundCell.SPARTAN))
        # 刚命中斯巴达：即使进入困死 breakout 分支也必须原地确认，不许 move_right/breakout_jump
        forced = brain._forced_breakout(st, 4, 0)
        self.assertIsNotNone(forced)
        self.assertEqual((forced.kind, forced.reason), ('wait', 'spartan_confirm_hold'))

    def test_h38_two_failed_away_moves_blacklist_dead_side(self) -> None:
        st = self._state(self.RING1, (4, 4))
        brain = HoundsBrain('safe')
        brain.decide(st)
        self.assertEqual(brain._pocket_exit_col, 0)      # 出口在左
        move = HoundsAction('move_right', 'switch_col_5')
        brain.note_action(move)
        brain.note_action(move)
        self.assertTrue(brain._edge_blocked((4, 4), 'move_right'))
        forced = brain._forced_breakout(st, 4, 4)
        self.assertIsNotNone(forced)
        self.assertNotEqual(forced.kind, 'move_right')


class TestHoundsH40TrapTrap(unittest.TestCase):
    """0.3.23 H40–H44：双蓝火刺砖机关识别/邻格危险/自触发逃逸/延时保持。"""

    @staticmethod
    def _grid_with_trap(extra: dict[tuple[int, int], str] | None = None) -> list[list[str]]:
        g = blank(7, 7)
        g[4][4] = 'X'
        for (r, c), ch in (extra or {}).items():
            g[r][c] = ch
        return g

    def test_h40_adjacent_pomegranate_on_trap_danger_cell_not_eaten(self) -> None:
        g = self._grid_with_trap({(4, 3): 'G'})
        st = make_state(to_rows(g), dog=(4, 2), ts=100.0)
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertNotEqual(act.reason, 'adjacent_pomegranate_right')
        # 机关邻格高罚分，明显高于普通格
        self.assertGreaterEqual(brain._cell_penalty(st, 4, 3), 500.0)

    def test_h41_stepping_into_trap_neighbour_immediately_escapes_away(self) -> None:
        g = self._grid_with_trap({(4, 3): 'D'})
        st = make_state(to_rows(g), dog=(4, 3), ts=100.0)
        brain = HoundsBrain('safe')
        act = brain.decide(st)
        self.assertEqual(act.kind, 'move_left')
        self.assertEqual(act.reason, 'trap_escape')
        self.assertTrue(brain._is_trap_deadly(4, 3))

    def test_h41_boxed_trigger_digs_side_block(self) -> None:
        g = self._grid_with_trap({(4, 3): 'D', (4, 2): 'R', (3, 3): 'H', (5, 3): 'H'})
        st = make_state(to_rows(g), dog=(4, 3), ts=100.0)
        act = HoundsBrain('safe').decide(st)
        self.assertEqual((act.kind, act.reason), ('dig_left', 'trap_escape_dig'))

    def test_h43_self_trigger_hold_blocks_reentry_until_expire(self) -> None:
        g = self._grid_with_trap({(4, 3): 'D'})
        st = make_state(to_rows(g), dog=(4, 3), ts=100.0)
        brain = HoundsBrain('safe')
        brain.decide(st)
        self.assertTrue(brain._is_trap_deadly(4, 3))
        # 逃到左侧安全格后，保持期内绝不往触发格回走（直接下落，不走右）
        g2 = self._grid_with_trap({})
        st2 = make_state(to_rows(g2), dog=(4, 2), ts=100.2)
        act2 = brain.decide(st2)
        self.assertNotEqual(act2.kind, 'move_right')
        self.assertTrue(brain._is_trap_deadly(4, 3))
        # 超过 TRAP_HOLD_S 后 deadly 解除，但邻格仍是高罚分危险格
        st3 = make_state(to_rows(g2), dog=(4, 2), ts=102.0)
        brain.decide(st3)
        self.assertFalse(brain._is_trap_deadly(4, 3))
        self.assertTrue(brain._is_trap_danger(4, 3))

    def test_h40_trap_memory_survives_one_vision_flicker(self) -> None:
        g = self._grid_with_trap({})
        st = make_state(to_rows(g), dog=(4, 2), ts=100.0, spike_traps=[(4, 4, 0, 0)])
        brain = HoundsBrain('safe')
        brain.decide(st)
        self.assertTrue(brain._is_trap_danger(4, 3))
        # 下一帧视觉丢失机关（grid 也没有 X），记忆期内仍视邻格为危险
        g2 = blank(7, 7)
        st2 = make_state(to_rows(g2), dog=(4, 2), ts=100.2, spike_traps=[])
        brain.decide(st2)
        self.assertTrue(brain._is_trap_danger(4, 3))
        # 超过记忆窗口后清除
        st3 = make_state(to_rows(g2), dog=(4, 2), ts=102.0, spike_traps=[])
        brain.decide(st3)
        self.assertFalse(brain._is_trap_danger(4, 3))

    def test_h40_trap_mask_single_side_limits_danger_cells(self) -> None:
        g = self._grid_with_trap({})
        # 仅左侧(bit=2)危险：机关在 (4,4)，(4,3) 危险，(4,5)/(3,4)/(5,4) 安全
        st = make_state(to_rows(g), dog=(4, 2), ts=100.0, spike_traps=[(4, 4, 0b0100, 0)])
        brain = HoundsBrain('safe')
        brain.decide(st)
        self.assertTrue(brain._is_trap_danger(4, 3))
        self.assertFalse(brain._is_trap_danger(4, 5))
        self.assertFalse(brain._is_trap_danger(3, 4))


class TestHoundsH45ShakingBlock(unittest.TestCase):
    """0.3.24 H45：头顶抖动块=确认下落立即逃；relaxed 风险兜底也不得进入抖动列/gap0 未知悬格。"""

    ROWS = [
        'HH...HH',
        'HH..PHH',
        'HHH.HHH',
        'HHP.PHH',
        'HH.D.HH',
        'HHPHHHH',
        'HHBBPHH',
        'HHPBPHH',
        'HHHHPHH',
    ]

    def _feed_shake(self, brain: HoundsBrain) -> None:
        # 同格 (3,2) 最近 3 帧横向质心左右交替，满足 ShakeTracker 连续反向位移阈值
        for i, t in enumerate((1.0, 1.1, 1.2, 1.3)):
            brain._shake.update(t, {(3, 2): 0.49 if i % 2 == 0 else 0.52})
        info = brain._shake.shaking_cells(make_state(self.ROWS, dog=(4, 3)).grid, (4, 3))
        self.assertIn(2, info)
        brain._shaking_info = info

    def test_h45a_shaking_block_overhead_bypasses_risk_commit_and_escapes(self) -> None:
        import time as _time
        brain = HoundsBrain('safe')
        self._feed_shake(brain)
        # 模拟 H13 风险兜底提交刚进入 (4,2)，且头顶 (3,2) 紫块正在抖动（原狗位 (4,3) 应恢复为空）
        rows = list(self.ROWS)
        rows[4] = 'HHD..HH'
        st = make_state(rows, dog=(4, 2), ts=1.4, shake_obs={(3, 2): 0.49})
        act = brain.decide(st)
        self.assertEqual(act.kind, 'move_right')
        self.assertEqual(act.reason, 'dodge_drop')

    def test_h45b_relaxed_fallback_never_enters_shaking_column_cell(self) -> None:
        brain = HoundsBrain('safe')
        self._feed_shake(brain)
        st = make_state(self.ROWS, dog=(4, 3), ts=1.4, shake_obs={(3, 2): 0.49})
        act = brain.decide(st)
        # 兜底不得把狗横移进 (4,2)（正上方 (3,2) 抖动紫块，下一帧就会砸下）
        self.assertNotEqual(act.kind, 'move_left')


class TestHoundsH46ToH50(unittest.TestCase):
    """0.3.25 H46–H50：wait 不饿死连击、斯巴达看门狗、跳墙、透明保护格、抬头挖安全闸。"""

    def test_h46_wait_does_not_update_last_cmd_and_starve_combo(self) -> None:
        from arcade_ace.games.hounds_brain import executor_ignores_wait
        # 操作层 _maybe_execute 以该判据在入口直接 return wait：wait 不刷新 _last_cmd_at/_last_action_key，
        # 斯巴达确认帧夹在两次 dig 之间（65ms 间隔）不会把下一拍饿死在 0.11s 最小出招间隔外。
        self.assertTrue(executor_ignores_wait('wait'))
        for k in ('dig_right', 'dig_left', 'dig_down', 'dig_up', 'move_left', 'move_right', 'drop', 'jump_right'):
            self.assertFalse(executor_ignores_wait(k))

    def test_h47_depth156_failed_spartan_yields_to_pocket_exit(self) -> None:
        rows = [
            'RP..PSS',
            'PP..SRP',
            'RR..PPS',
            'SR.R.RR',
            'RCDC.RR',
            'OHHHHHH',
            'RRPWPRW',
            'WRRRHRW',
            'SRRPPWP',
        ]
        st = make_state(rows, dog=(4, 2), stable=True, energy=3.0, depth=156)
        b = HoundsBrain('safe')
        b._spartan_pos = (4, 3)
        b._spartan_need = SPARTAN_HITS_TO_BREAK
        b._spartan_hits = 4
        # 第 5 下：先发 break_spartan，随后两帧确认仍未清 → 口袋有左出口 (4,1)，立即短冷却并让路
        first = b.decide(st)
        self.assertEqual((first.kind, first.reason), ('dig_right', 'break_spartan'))
        b.note_dig_executed(4, 3, int(HoundCell.SPARTAN_CRACKED))
        hold = b.decide(st)
        self.assertEqual((hold.kind, hold.reason), ('wait', 'spartan_confirm_hold'))
        after = b.decide(st)
        self.assertIsNone(b._spartan_pos)
        self.assertTrue(b._spartan_cooling((4, 3)))
        self.assertEqual(after.kind, 'dig_left')
        self.assertNotEqual(after.kind, 'dig_right')

    def test_h47_cracked_first_hit_not_clear_escalates_to_five(self) -> None:
        rows = ['.......'] * 4 + ['..DC...', '..HH...', '.......', '.......', '.......']
        st = make_state(rows, dog=(4, 2), stable=True, energy=30.0, depth=120)
        b = HoundsBrain('safe')
        b.note_dig_executed(4, 3, int(HoundCell.SPARTAN_CRACKED))
        self.assertEqual((b._spartan_need, b._spartan_hits), (1, 1))
        b.decide(st)   # confirm 1
        b.decide(st)   # confirm 2 → C 未清，升级 5 连击
        self.assertEqual(b._spartan_need, SPARTAN_HITS_TO_BREAK)
        self.assertEqual(b._spartan_hits, 1)
        self.assertIn((4, 3), b._spartan_full_need)

    def test_h48_depth146_hard_pit_jumps_out_without_waiting(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '.......',
            '..HDH..',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(4, 3), stable=True, energy=80.0, depth=146)
        b = HoundsBrain('safe')
        act = b.decide(st)
        self.assertIn(act.kind, ('jump_left', 'jump_right'))
        self.assertTrue(act.reason.startswith('climb_jump_'))

    def test_h49_sheltered_dog_holds_under_overhead_and_laser_still_first(self) -> None:
        # 0.3.30 H65：左右都堵死（无安全横移出口）时仍在透明格等待；有安全列则立即横移逃生
        rows = [
            '.......',
            '.......',
            '...R...',
            '.......',
            '..HDH..',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(4, 3), stable=True, energy=40.0, depth=116)
        st.dog_sheltered = True
        b = HoundsBrain('safe')
        act = b.decide(st)
        self.assertEqual((act.kind, act.reason), ('wait', 'shelter_hold'))
        # 激光不享受透明格保护，仍优先下蹲
        st_laser = make_state(rows, dog=(4, 3), stable=True, energy=40.0, depth=116, laser_cols=(3,))
        st_laser.dog_sheltered = True
        act_laser = HoundsBrain('safe').decide(st_laser)
        self.assertEqual((act_laser.kind, act_laser.reason), ('crouch', 'laser'))

    def test_h49_shelter_breaks_after_two_lost_frames_and_attracts_escape(self) -> None:
        rows = [
            '.......',
            '.......',
            '...R...',
            '.......',
            '..HDH..',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        b = HoundsBrain('safe')
        st = make_state(rows, dog=(4, 3), stable=True, energy=40.0, depth=116)
        st.dog_sheltered = True
        self.assertEqual(b.decide(st).reason, 'shelter_hold')
        # 透明格消失第 1 帧仍按保护态（2 帧确认）
        st_left = make_state(rows, dog=(4, 3), stable=True, energy=40.0, depth=116)
        self.assertEqual(b.decide(st_left).reason, 'shelter_hold')
        # 第 2 帧确认消失 → 恢复普通逃生，不允许抬头挖（稳定但 gap1 静态悬块仍触发普通躲）
        act3 = b.decide(st_left)
        self.assertNotEqual(act3.reason, 'shelter_hold')
        self.assertNotEqual(act3.kind, 'dig_up')
        # 相邻透明格即使所在列头顶有块，也作为优先逃生目标
        rows2 = list(rows)
        rows2[2] = '..RR...'
        rows2[4] = '..TD...'
        st_move = make_state(rows2, dog=(4, 3), stable=True, energy=40.0, depth=116)
        act_move = HoundsBrain('safe').decide(st_move)
        self.assertEqual((act_move.kind, act_move.reason), ('move_left', 'dodge_drop'))

    def test_h49_shelter_blocks_falling_block_below(self) -> None:
        rows = [
            '.......',
            '...R...',
            '.......',
            '...T...',
            '...D...',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        st = make_state(rows, dog=(4, 3), stable=True, energy=60.0)
        b = HoundsBrain('safe')
        self.assertIsNone(b._overhead_threat(st, 4, 3))
        self.assertEqual(b._cell_penalty(st, 4, 3), 0.0)

    def test_h50_overhead_dig_up_blocked_when_unstable_or_falling(self) -> None:
        rows = [
            '.......',
            '.......',
            '.......',
            '...O...',
            '..HDH..',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        # H52：头顶 OTHER/COIN 即使紧贴且左右/下堵死也绝不抬头挖（跳/等）；不抖动时同样不挖
        st_stable = make_state(rows, dog=(4, 3), stable=True, energy=80.0)
        act_stable = HoundsBrain('safe').decide(st_stable)
        self.assertNotEqual(act_stable.kind, 'dig_up')
        st_unstable = make_state(rows, dog=(4, 3), stable=False, energy=80.0)
        act_unstable = HoundsBrain('safe').decide(st_unstable)
        self.assertNotEqual(act_unstable.kind, 'dig_up')
        # 明确 allow_dig_up=False 也绝不抬头挖
        b = HoundsBrain('safe')
        esc = b._escape_overhead(st_stable, 4, 3, (0, int(HoundCell.OTHER)), confirmed_fall=True, allow_dig_up=False)
        self.assertIsNotNone(esc)
        self.assertNotEqual(esc.kind, 'dig_up')

    def test_h52_shaking_soft_overhead_only_dig_up_after_streak_and_cap(self) -> None:
        # 明确普通软块（R）+ 本帧确认抖动 + 狗位连续 2 帧 + 左右/下全堵 → 允许最后手段抬头挖
        rows = [
            '.......',
            '.......',
            '.......',
            '...R...',
            '..HDH..',
            '...H...',
            '.......',
            '.......',
            '.......',
        ]
        b = HoundsBrain('safe')
        obs = [0.50, 0.45, 0.55, 0.50, 0.55]
        acts = []
        for i, x in enumerate(obs[:3]):
            st = make_state(rows, dog=(4, 3), stable=True, energy=80.0, ts=10.0 + i * 0.1,
                            shake_obs={(3, 3): x})
            acts.append(b.decide(st))
        self.assertEqual((acts[-1].kind, acts[-1].reason), ('dig_up', 'overhead_break_up'))
        # 同一头顶格连续 2 次上击未破坏 → _overhead_spent 生效，第 3 帧不再 dig_up
        b.note_action(acts[-1])
        b.note_action(acts[-1])
        self.assertIn((3, 3), b._overhead_spent)
        st3 = make_state(rows, dog=(4, 3), stable=True, energy=80.0, ts=10.3, shake_obs={(3, 3): 0.50})
        act3 = b.decide(st3)
        self.assertNotEqual(act3.kind, 'dig_up')


class TestHoundsH51ToH53(unittest.TestCase):
    """0.3.26 H51–H53：跳墙提交锁、无进展看门狗、假可落/假可走格。"""

    def test_h51_jump_commit_ignores_wall_projection_and_clears_on_landing(self) -> None:
        g = blank(fill='H')
        g[4][1] = 'D'; g[4][2] = 'H'; g[3][2] = 'H'
        st0 = make_state(to_rows(g), dog=(4, 1))
        b = HoundsBrain('safe')
        b.decide(st0)
        b.note_action(HoundsAction('jump_right', 'pit_jump_right'))
        self.assertIsNotNone(b._jump_commit)
        # 翻墙过渡帧：视觉把狗短暂投影到右侧 HARD 墙格 → 必须 wait(jump_commit)，不能反向 move_left
        st_mid = make_state(to_rows(g), dog=(4, 2))
        act = b.decide(st_mid)
        self.assertEqual((act.kind, act.reason), ('wait', 'jump_commit'))
        # 到达落点 (3,2) → 提交提前解除
        st_land = make_state(to_rows(g), dog=(3, 2))
        b.decide(st_land)
        self.assertIsNone(b._jump_commit)

    def test_h51_jump_commit_breaks_for_overhead_threat(self) -> None:
        g = blank(fill='H')
        g[4][1] = 'D'; g[4][2] = 'H'; g[3][2] = 'H'; g[3][1] = 'O'
        st0 = make_state(to_rows(g), dog=(4, 1))
        b = HoundsBrain('safe')
        b.decide(st0)
        b.note_action(HoundsAction('jump_right', 'pit_jump_right'))
        act = b.decide(st0)
        self.assertNotEqual((act.kind, act.reason), ('wait', 'jump_commit'))
        self.assertIsNone(b._jump_commit)

    def test_h53_drop_no_progress_adds_phantom_and_stops_drop(self) -> None:
        g = blank()
        g[4][3] = 'D'
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        b = HoundsBrain('safe')
        a0 = b.decide(st)
        self.assertEqual(a0.kind, 'drop')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.note_action(a0)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0 + 0.5):
            a1 = b.decide(st)
        self.assertIn((5, 3), b._drop_phantom)
        self.assertNotEqual(a1.kind, 'drop')
        # 深度变化（滚屏）后清空假可落格
        st2 = make_state(to_rows(g), dog=(4, 3), depth=101)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.6):
            b.decide(st2)
        self.assertNotIn((5, 3), b._drop_phantom)


class TestHoundsH54ToH57(unittest.TestCase):
    """0.3.27 H54–H57：gap0 提交让位、二段逃生、头顶下落列记忆、紧迫横移长按重试。"""

    def test_h54_gap0_commit_yields_to_strict_safe_lateral(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'R'      # 头顶紧贴可落块 gap=0
        g[4][3] = 'D'
        g[5][3] = 'H'      # 正下方堵住 → 只能横移
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b._commit_pos = (4, 3)
            b._commit_until = 101.0
            act = b.decide(st)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertEqual(act.reason, 'dodge_drop')
        self.assertTrue(b.is_gap0_escape_move(act))

    def test_h55_gap0_secondary_escape_when_no_strict_safe_column(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'R'      # 狗头顶 gap=0
        g[3][4] = 'R'      # 右邻列上方也有悬块 → 不算严格安全列
        g[4][3] = 'D'
        g[4][2] = 'H'      # 左邻格硬块，不可一次挖
        g[5][3] = 'H'      # 正下方堵住
        # 右邻格 (4,4) 与下方 (5,4) 均可走 → 二段逃生应向右
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        b = HoundsBrain('safe')
        act = b.decide(st)
        self.assertEqual((act.kind, act.reason), ('move_right', 'dodge_drop_secondary'))
        self.assertTrue(b.is_gap0_escape_move(act))

    def test_h56_overhead_fall_memory_survives_hard_empty_flicker_and_clears(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'R'
        g[4][3] = 'D'
        b = HoundsBrain('safe')
        st1 = make_state(to_rows(g), dog=(4, 3), depth=100, ts=1.0)
        a1 = b.decide(st1)
        self.assertEqual(a1.reason, 'dodge_drop')
        # 下一帧视觉把正在下落的头顶块读成 HARD → H56 应把该列按 gap0 确认威胁继续逃
        g[3][3] = 'H'
        st2 = make_state(to_rows(g), dog=(4, 3), depth=100, ts=1.1)
        a2 = b.decide(st2)
        self.assertEqual(a2.reason, 'dodge_drop')
        self.assertEqual(b._overhead_fall_hit_cell, int(HoundCell.HARD))
        # 同一直接位重新出现稳定实体 R → 清除下落记忆
        g[3][3] = 'R'
        st3 = make_state(to_rows(g), dog=(4, 3), depth=100, ts=1.2)
        b.decide(st3)
        self.assertNotIn((3, 3), b._overhead_fall_mem)

    def test_h57_gap0_escape_qualifier_only_for_move(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'R'
        g[4][3] = 'D'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        act = b.decide(st)
        self.assertIn(act.kind, ('move_left', 'move_right'))
        self.assertTrue(b.is_gap0_escape_move(act))
        self.assertFalse(b.is_gap0_escape_move(HoundsAction(act.kind, 'dodge_drop_unknown')))
        self.assertFalse(b.is_gap0_escape_move(HoundsAction('wait', act.reason)))


class TestHoundsH58ToH60(unittest.TestCase):
    """0.3.28 H58–H60：横移失败目标格拉黑+探针、能量感知护盾退场、挖掘无进展看门狗。"""

    def test_h58_move_failure_blocks_target_and_triggers_probe(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'
        g[3][2] = 'I'      # 左侧问号币：正常应优先顺手吃
        g[4][3] = 'H'      # 下方硬块，逼出横移/等待
        st = make_state(to_rows(g), dog=(3, 3), depth=100)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            a0 = b.decide(st)
            self.assertEqual((a0.kind, a0.reason), ('move_left', 'adjacent_item_left'))
            b.note_action(a0)
            b.note_move_failure(a0)
            self.assertGreater(b._move_target_blocked.get((3, 2), 0.0), 100.0)
            self.assertIsNotNone(b._dig_probe_pending)
            a1 = b.decide(st)
            self.assertEqual((a1.kind, a1.reason), ('dig_left', 'move_fail_probe'))
            # 探针只发一次
            a2 = b.decide(st)
            self.assertNotEqual(a2.reason, 'move_fail_probe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=101.0):
            # 目标格拉黑期间也不会再反复 move_left 去吃同一格
            self.assertTrue(b._cell_move_blocked(3, 2))

    def test_h58_recently_changed_cell_qualifies_for_probe(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'
        g[3][4] = 'H'
        b = HoundsBrain('safe')
        st0 = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st0)
        g[3][4] = '.'   # 上一帧硬块 → 本帧可走：可疑误判格
        st1 = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.2):
            b.decide(st1)
            self.assertIn((3, 4), b._cell_changed_until)
            b.note_move_failure(HoundsAction('move_right', 'probe_test'))
            self.assertEqual(b._dig_probe_pending, ((3, 3), (3, 4), 'dig_right'))
            b.note_action(HoundsAction('move_right', 'probe_test'))

    def test_h59_shelter_holds_static_block_without_timeout_when_cornered(self) -> None:
        # 0.3.30 H65：左右/下都堵死时留盾等待，取消 0.9s/1.6s 强制离场；有安全横移列才立即利用
        g = blank(7, 7)
        g[3][3] = 'D'
        g[2][3] = 'R'     # 正上方紧贴软块（静态悬块）
        g[3][2] = 'H'; g[3][4] = 'H'; g[4][3] = 'H'
        st_ok = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=20.0)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            a0 = b.decide(st_ok)
            self.assertEqual((a0.kind, a0.reason), ('wait', 'shelter_hold'))
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=101.0):
            a1 = b.decide(st_ok)
            self.assertEqual((a1.kind, a1.reason), ('wait', 'shelter_hold'))
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=103.0):
            a1b = b.decide(st_ok)
            self.assertEqual((a1b.kind, a1b.reason), ('wait', 'shelter_hold'))
        # 低能量 + 下方硬块堵死 → 不横向送死，仍留盾
        st_low = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=0.5)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=200.0):
            a2 = HoundsBrain('safe').decide(st_low)
            self.assertEqual((a2.kind, a2.reason), ('wait', 'shelter_hold'))
        # 有安全横移列且能量低 → 立即横移（H65）
        g2 = blank(7, 7)
        g2[3][3] = 'D'; g2[2][3] = 'R'
        st_safe = make_state(to_rows(g2), dog=(3, 3), depth=100, dog_sheltered=True, energy=0.5)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=200.0):
            a3 = HoundsBrain('safe').decide(st_safe)
            self.assertEqual(a3.reason, 'dodge_drop_shelter')
            self.assertIn(a3.kind, ('move_left', 'move_right'))

    def test_h59_confirmed_fall_escapes_lateral_when_safe_else_holds(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'
        g[2][3] = 'R'
        b = HoundsBrain('safe')
        st0 = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=20.0)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st0)
        g[2][3] = '.'   # 上一帧实块→本帧空：H56 下落列记忆确认正在下落
        st1 = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=0.2)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.1):
            a1 = b.decide(st1)
            self.assertEqual(a1.reason, 'dodge_drop_shelter')
            self.assertIn(a1.kind, ('move_left', 'move_right'))
        # 左右堵死时即使确认下落且低能量也留盾
        gb = blank(7, 7)
        gb[3][3] = 'D'; gb[2][3] = 'R'; gb[3][2] = 'H'; gb[3][4] = 'H'; gb[4][3] = 'H'
        b2 = HoundsBrain('safe')
        st_b0 = make_state(to_rows(gb), dog=(3, 3), depth=100, dog_sheltered=True, energy=20.0)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b2.decide(st_b0)
        gb[2][3] = '.'
        st_b1 = make_state(to_rows(gb), dog=(3, 3), depth=100, dog_sheltered=True, energy=0.2)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.1):
            ab = b2.decide(st_b1)
            self.assertEqual((ab.kind, ab.reason), ('wait', 'shelter_hold'))

    def test_h60_non_spartan_dig_no_progress_long_probe_then_block(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'
        g[3][4] = 'R'      # 右侧普通块
        g[3][2] = 'H'      # 左/上/下硬块，逼出 dig_right
        g[2][3] = 'H'
        g[4][3] = 'H'
        st = make_state(to_rows(g), dog=(3, 3), depth=100)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            a0 = b.decide(st)
            self.assertEqual(a0.kind, 'dig_right')
            b.note_action(a0)
            b.note_dig_executed(3, 4, int(HoundCell.BLOCK_RED))
            a1 = b.decide(st)
            self.assertEqual(a1.kind, 'dig_right')
            b.note_action(a1)
            b.note_dig_executed(3, 4, int(HoundCell.BLOCK_RED))
            a2 = b.decide(st)
            self.assertEqual(a2.kind, 'dig_right')
            b.note_action(a2)
            b.note_dig_executed(3, 4, int(HoundCell.BLOCK_RED))
            a3 = b.decide(st)
            self.assertEqual((a3.kind, a3.reason), ('dig_right', 'dig_long_probe'))
            b.note_action(a3)
            b.note_dig_executed(3, 4, int(HoundCell.BLOCK_RED), long_probe=True)
            a4 = b.decide(st)
            self.assertIn((3, 4), b._dig_blocked)
            self.assertNotEqual((a4.kind, a4.reason), ('dig_right', 'dig_long_probe'))
            self.assertNotEqual(a4.kind, 'dig_right')

    def test_h60_spartan_and_layer_not_handled_as_generic_dig_watch(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'
        g[3][4] = 'S'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st)
            for _ in range(3):
                b.note_dig_executed(3, 4, int(HoundCell.SPARTAN))
            self.assertIsNone(b._dig_watch)
        g[3][4] = 'L'
        b2 = HoundsBrain('safe')
        st2 = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b2.decide(st2)
            for _ in range(3):
                b2.note_dig_executed(3, 4, int(HoundCell.LAYER))
            self.assertIsNone(b2._dig_watch)


class TestHoundsH61ToH64(unittest.TestCase):
    """0.3.29 H61–H64：护盾静态独立计时 / 无响应帧不记账 / 贪吃安全闸 / H55 提交锁。"""

    def test_h61_local_flicker_does_not_reset_shelter_timer(self) -> None:
        g = blank(7, 7)
        g[2][3] = 'R'
        g[3][3] = 'D'
        g[3][2] = 'H'; g[3][4] = 'H'; g[4][3] = 'H'   # H65：左右/下堵死才留盾
        # 局部闪烁/落块（非整行平移、<35% 格变化）不应清护盾计时
        g[0][0] = 'R'; g[1][6] = 'P'; g[5][1] = 'B'; g[6][5] = 'S'
        st = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=40.0)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            a0 = b.decide(st)
            self.assertEqual(a0.reason, 'shelter_hold')
            self.assertAlmostEqual(b._shelter_hold_since, 100.0)
        g[0][0] = '.'; g[1][6] = '.'; g[5][1] = '.'; g[6][5] = '.'
        st2 = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=40.0)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.5):
            a1 = b.decide(st2)
            self.assertEqual(a1.reason, 'shelter_hold')
            self.assertAlmostEqual(b._shelter_hold_since, 100.0)   # 未被局部变化重置
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=101.0):
            a2 = b.decide(st2)
            # H65：不再按 0.9s 定时退场，封死时继续留盾
            self.assertEqual((a2.kind, a2.reason), ('wait', 'shelter_hold'))

    def test_h61_row_shift_real_scroll_still_clears(self) -> None:
        b = HoundsBrain('safe')
        prev = [['.'] * 7 for _ in range(7)]
        for r in range(7):
            for c in range(7):
                prev[r][c] = 'PBRSW'[(r * 7 + c) % 5] if (r, c) != (4, 3) else '.'
        nextg = [prev[0][:] if r == 0 else prev[r - 1][:] for r in range(7)]
        nextg[4][3] = 'D'
        prev[4][3] = 'D'
        st_prev = make_state(to_rows(prev), dog=(4, 3), depth=50)
        st_next = make_state(to_rows(nextg), dog=(4, 3), depth=50)
        b.decide(st_prev)
        b._exhausted.add((5, 3))
        b.decide(st_next)
        self.assertEqual(b._exhausted, set())

    def test_h62_life_change_clears_and_blocks_accounting_window(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'; g[3][4] = 'H'
        b = HoundsBrain('safe')
        st3 = make_state(to_rows(g), dog=(3, 3), depth=100, lives=3)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st3)
            b.note_move_failure(HoundsAction('move_right', 'x'))
            self.assertIn((3, 4), b._move_target_blocked)
        st2 = make_state(to_rows(g), dog=(3, 3), depth=100, lives=2)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.1):
            b.decide(st2)
            self.assertEqual(b._move_target_blocked, {})
            self.assertGreater(b._life_recovery_until, 100.1)
            b.note_move_failure(HoundsAction('move_right', 'x'))
            self.assertEqual(b._move_target_blocked, {})

    def test_h62_suppressed_long_probe_not_counted(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'; g[3][4] = 'H'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st)
            b.note_dig_executed(3, 4, int(HoundCell.HARD))
            b.note_dig_executed(3, 4, int(HoundCell.HARD))
            b._dig_watch['attempts'] = 3
            b._update_dig_watch(st, 3, 3)
            self.assertEqual(b._dig_long_pending, ((3, 4), 'dig_right'))
            b.note_action_suppressed(HoundsAction('dig_right', 'dig_long_probe'))
            self.assertFalse(b._dig_watch.get('pending'))
            # H66：被压住不是失败，不写 suppressed_until / 冷却，下一帧可立即重新请求长探针
            self.assertEqual(b._dig_watch.get('suppressed_until', 0.0), 0.0)
            self.assertEqual(b._dig_long_cooldown_until, {})
            self.assertEqual(b._dig_long_counts, {})
            b._update_dig_watch(st, 3, 3)
            self.assertEqual(b._dig_long_pending, ((3, 4), 'dig_right'))

    def test_h63_recent_change_above_target_rejects_early_harvest(self) -> None:
        g = blank(7, 7)
        g[4][3] = 'D'; g[4][4] = 'I'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(4, 3), energy=60.0, depth=30)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b._cell_changed_until[(3, 4)] = 100.6   # 目标格正上方刚从实体变成可走：可疑误判/下落
            act = b.decide(st)
            self.assertNotEqual(act.reason, 'adjacent_item_right')

    def test_h64_secondary_commit_lock_keeps_side(self) -> None:
        g = blank(7, 7)
        g[3][2] = 'W'; g[3][3] = 'R'; g[3][4] = 'W'
        g[4][3] = 'D'
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st)
            # 锁定左侧：即使右侧评分更高/同分且 _prev_dir 向右，仍应继续向左
            b._prev_dir = 1
            b._secondary_lock_dir = -1
            b._secondary_lock_until = 100.45
            escape = b._escape_overhead(st, 4, 3, (0, int(HoundCell.BLOCK_RED)), allow_secondary=True)
            self.assertIsNotNone(escape)
            self.assertEqual((escape.kind, escape.reason), ('move_left', 'dodge_drop_secondary'))
            self.assertEqual(b._secondary_lock_dir, -1)

    def test_h64_repeat_flips_prefer_down_not_pingpong(self) -> None:
        g = blank(7, 7)
        g[3][2] = 'W'; g[3][3] = 'R'; g[3][4] = 'W'
        g[4][3] = 'D'; g[4][4] = 'H'   # 右侧被堵，只剩左
        st = make_state(to_rows(g), dog=(4, 3), depth=100)
        b = HoundsBrain('safe')
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b._secondary_flip_hist = [(99.6, 4, 1), (99.7, 4, -1), (99.8, 4, 1)]
            escape = b._escape_overhead(st, 4, 3, (0, int(HoundCell.BLOCK_RED)), allow_secondary=True)
            self.assertNotEqual((getattr(escape, 'kind', ''), getattr(escape, 'reason', '')),
                                ('move_left', 'dodge_drop_secondary'))


if __name__ == '__main__':
    unittest.main()

class TestHoundsH65ToH68(unittest.TestCase):
    """0.3.30 H65–H68：护盾安全横向逃生 / 抑制语义拆分 / 已发键无位移升级 / 低能量保命。"""

    def test_h65_shelter_escape_180ms_and_blocked_waits(self) -> None:
        g = blank(7, 7)
        g[3][3] = 'D'; g[2][3] = 'R'; g[3][4] = 'H'
        st = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=40.0)
        a = HoundsBrain('safe').decide(st)
        self.assertEqual((a.kind, a.reason), ('move_left', 'dodge_drop_shelter'))
        # 左右都不可走（HARD）但下方可走 → 低能量才向下退出
        g[3][2] = 'H'; g[4][3] = '.'
        b = HoundsBrain('safe')
        st_hi = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=40.0)
        self.assertEqual((b.decide(st_hi).kind, b.decide(st_hi).reason), ('wait', 'shelter_hold'))
        st_lo = make_state(to_rows(g), dog=(3, 3), depth=100, dog_sheltered=True, energy=5.0)
        a_lo = HoundsBrain('safe').decide(st_lo)
        self.assertEqual((a_lo.kind, a_lo.reason), ('drop', 'shelter_energy_exit'))

    def test_h66_suppressed_probe_clears_pending_without_cooldown(self) -> None:
        g = blank(7, 7); g[3][3] = 'D'; g[4][3] = 'H'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(3, 3), depth=100)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b.decide(st)
            b.note_dig_executed(4, 3, int(HoundCell.HARD))
            b.note_dig_executed(4, 3, int(HoundCell.HARD))
            b.note_dig_executed(4, 3, int(HoundCell.HARD))
            b._update_dig_watch(st, 3, 3)
            self.assertEqual(b._dig_long_pending, ((4, 3), 'dig_down'))
            b.note_action_suppressed(HoundsAction('dig_down', 'dig_long_probe'))
            self.assertIsNone(b._dig_long_pending)
            self.assertEqual(b._dig_long_cooldown_until, {})
            self.assertEqual(b._dig_long_counts, {})
            b._update_dig_watch(st, 3, 3)
            self.assertEqual(b._dig_long_pending, ((4, 3), 'dig_down'))

    def test_h67_sent_no_move_escalation_helper(self) -> None:
        from arcade_ace.games.hounds_brain import (sent_no_move_dig_excluded,
                                                  sent_no_move_escalation_action)
        # 原方向 move_right 没位移 → 同方向 jump_right；边界列向左
        e1 = sent_no_move_escalation_action('move_right', 4, 0, 7)
        self.assertEqual((e1.kind, e1.reason), ('jump_right', 'sent_no_move_escape'))
        e2 = sent_no_move_escalation_action('move_right', 4, 6, 7)
        self.assertEqual((e2.kind, e2.reason), ('jump_left', 'sent_no_move_escape'))
        # 等待卡住：优先右跳，已在最右则左跳
        self.assertEqual(sent_no_move_escalation_action('wait', 4, 0, 7).kind, 'jump_right')
        self.assertEqual(sent_no_move_escalation_action('wait', 4, 6, 7).kind, 'jump_left')
        # H69：dig_down 不再进入 H67 升级（只统计横移/横挖 + wait(stuck_wait)），纯函数仍可按安全侧选边
        self.assertEqual(sent_no_move_escalation_action('dig_down', 4, 0, 7).kind, 'jump_right')
        # 已是跳类返回 None，不叠跳
        self.assertIsNone(sent_no_move_escalation_action('jump_right', 4, 0, 7))
        # H70：原方向不安全 → 换另一侧；两侧都不安全 → 不升级跳
        self.assertEqual(sent_no_move_escalation_action(
            'move_right', 4, 3, 7, left_safe=True, right_safe=False).kind, 'jump_left')
        self.assertEqual(sent_no_move_escalation_action(
            'move_left', 4, 3, 7, left_safe=False, right_safe=True).kind, 'jump_right')
        self.assertIsNone(sent_no_move_escalation_action(
            'move_right', 4, 3, 7, left_safe=False, right_safe=False))
        self.assertIsNone(sent_no_move_escalation_action(
            'wait', 4, 3, 7, left_safe=False, right_safe=False))
        # 斯巴达/百层连击排除
        self.assertTrue(sent_no_move_dig_excluded('dig_right', int(HoundCell.SPARTAN)))
        self.assertTrue(sent_no_move_dig_excluded('dig_right', int(HoundCell.LAYER)))
        self.assertFalse(sent_no_move_dig_excluded('dig_right', int(HoundCell.BLOCK_RED)))
        self.assertFalse(sent_no_move_dig_excluded('move_right', int(HoundCell.SPARTAN)))

    def test_h70_jump_side_safety(self) -> None:
        def grid_with(col: int, cell: str = '.', below: str = '.', above1: str = '.', above2: str = '.') -> list[list[str]]:
            g = blank(7, 7)
            g[3][col] = cell
            g[4][col] = below
            g[2][col] = above1
            g[1][col] = above2
            return g
        b = HoundsBrain('safe')
        # 相邻横格可走 + 下方有支撑 → 安全；无支撑 → 不安全（H70：防跳孤立柱）
        st = make_state(to_rows(grid_with(4, '.', 'H')), dog=(3, 3))
        self.assertTrue(b.h67_jump_side_safe(st, 3, 3, 1))
        st_no_support = make_state(to_rows(grid_with(4, '.', '.')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_no_support, 3, 3, 1))
        # 目标列上方 gap=0/1 可落块拒绝；gap=2 按普通可走列放行
        st_gap0 = make_state(to_rows(grid_with(4, '.', 'H', 'R')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_gap0, 3, 3, 1))
        st_gap1 = make_state(to_rows(grid_with(4, '.', 'H', '.', 'R')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_gap1, 3, 3, 1))
        st_gap2 = make_state(to_rows(grid_with(4, '.', 'H', '.', '.')), dog=(3, 3))
        st_gap2.grid[0][4] = int(HoundCell.BLOCK_RED)
        self.assertTrue(b.h67_jump_side_safe(st_gap2, 3, 3, 1))
        # 未知占位 / 抖动列 / 刺 / 拉黑列 / 越界拒绝
        st_unk = make_state(to_rows(grid_with(4, '.', 'H', 'O')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_unk, 3, 3, 1))
        st_shake = make_state(to_rows(grid_with(4, '.', 'H')), dog=(3, 3))
        b._shaking_info = {4: (2, 3)}
        self.assertFalse(b.h67_jump_side_safe(st_shake, 3, 3, 1))
        b._shaking_info = {}
        st_spike = make_state(to_rows(grid_with(4, 'X', 'H')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_spike, 3, 3, 1))
        b._move_target_blocked[(3, 4)] = 9e9
        self.assertFalse(b.h67_jump_side_safe(st, 3, 3, 1))
        b._move_target_blocked.clear()
        b._osc_forbid_cols.add(4)
        self.assertFalse(b.h67_jump_side_safe(st, 3, 3, 1))
        b._osc_forbid_cols.clear()
        # H67 的本意是横移失败时用跳离：方向键被 H53 拉黑不应连带否决同一侧安全跳跃
        b._move_block_until[((3, 3), 'move_right')] = 9e9
        self.assertTrue(b.h67_jump_side_safe(st, 3, 3, 1))
        b._move_block_until.clear()
        self.assertFalse(b.h67_jump_side_safe(st, 3, 6, 1))
        # H48 保留：可跳到相邻 1 格高实体块顶；顶部有 gap0 悬块则拒绝
        st_climb = make_state(to_rows(grid_with(4, 'H', '.', '.', '.')), dog=(3, 3))
        self.assertTrue(b.h67_jump_side_safe(st_climb, 3, 3, 1))
        st_climb_over = make_state(to_rows(grid_with(4, 'H', '.', 'R')), dog=(3, 3))
        self.assertFalse(b.h67_jump_side_safe(st_climb_over, 3, 3, 1))
        # 透明格本身可站且自带头顶保护
        st_shelter = make_state(to_rows(grid_with(4, 'T', 'H', 'R')), dog=(3, 3))
        self.assertTrue(b.h67_jump_side_safe(st_shelter, 3, 3, 1))

    def test_h68_low_energy_pomegranate_relaxes_change_above_only(self) -> None:
        # 能量≤15：目标上方 gap≥2 静态悬块 + change_above → 允许吃一口
        g = blank(7, 7); g[4][3] = 'D'; g[4][4] = 'G'; g[1][4] = 'R'
        b = HoundsBrain('safe')
        st = make_state(to_rows(g), dog=(4, 3), energy=10.0, depth=50)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b._cell_changed_until[(3, 4)] = 100.8
            a = b.decide(st)
            self.assertEqual((a.kind, a.reason), ('move_right', 'adjacent_pomegranate_right'))
            self.assertEqual(b._pomegranate_reject_reason, '')
        # gap≤1 仍拒绝并记录原因
        g2 = blank(7, 7); g2[4][3] = 'D'; g2[4][4] = 'G'; g2[3][4] = 'R'
        b2 = HoundsBrain('safe')
        st2 = make_state(to_rows(g2), dog=(4, 3), energy=10.0, depth=50)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            a2 = b2.decide(st2)
            self.assertNotEqual(a2.reason, 'adjacent_pomegranate_right')
            self.assertEqual(b2._pomegranate_reject_reason, 'gap_lt2')
        # 低能量同一格反复无进展挖掘：第 2 次尝试后拒绝 energy_dig
        g3 = blank(7, 7); g3[4][3] = 'D'; g3[5][3] = 'R'
        b3 = HoundsBrain('safe'); st3 = make_state(to_rows(g3), dog=(4, 3), energy=6.0, depth=50)
        with mock.patch('arcade_ace.games.hounds_brain.time.monotonic', return_value=100.0):
            b3._dig_watch = {'pos': (5, 3), 'kind': 'dig_down', 'since': 99.0,
                             'attempts': 2, 'pending': False, 'long_sent': False}
            self.assertFalse(b3._energy_dig_allowed(5, 3))
            b3._dig_watch = None
            self.assertTrue(b3._energy_dig_allowed(5, 3))
