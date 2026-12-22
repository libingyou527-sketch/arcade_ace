"""蛇对蛇视觉：0.3.9 S11「纯 SOLID 格眼对归敌蛇列表」单元测试（需要 cv2/numpy，测试环境已具备）。"""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from arcade_ace.data import palette
from arcade_ace.games.snake_brain import SnakeState
from arcade_ace.vision.color_utils import in_hsv_range
from arcade_ace.vision.grid_board import GridBoard
from arcade_ace.vision.snake_vision import (
    SnakeRawFrame,
    SnakeVision,
    _solid_head_step_plausible,
    glow_background_mask,
    head_reject_reason,
)

ROWS, COLS = 25, 29
CELL = 32.0


def _board() -> GridBoard:
    return GridBoard(0, 0, int(COLS * CELL), int(ROWS * CELL), rows=ROWS, cols=COLS)


def _empty_labels() -> list[list[str]]:
    return [['EMPTY'] * COLS for _ in range(ROWS)]


def _eyes_at(row: int, col: int, half_gap: float = 5.0) -> list[tuple[float, float, int]]:
    cx = (col + 0.5) * CELL
    cy = (row + 0.5) * CELL
    return [(cx - half_gap, cy, 40), (cx + half_gap, cy, 40)]


class TestSnakeVisionEnemyEyes(unittest.TestCase):

    def test_pure_solid_eye_pair_goes_to_enemy_list(self) -> None:
        # 敌蛇头：SOLID 格 + 颈在上一格（朝下）+ 一对水平白眼；不与橙色蛇身相邻
        labels = _empty_labels()
        labels[9][10] = 'SOLID'
        labels[10][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10), allow_solid=False)
        self.assertIsNone(obs)
        self.assertEqual(v._enemy_eye_heads, [(10, 10, 2)])

    def test_solid_head_adjacent_to_orange_body_is_still_player_candidate(self) -> None:
        # 头格标成 SOLID，但脖子是橙色 PLAYER（与橙色身体相邻）→ 仍算玩家头候选
        labels = _empty_labels()
        labels[10][10] = 'SOLID'
        labels[11][10] = 'PLAYER'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 10))
        self.assertEqual(obs.direction, 0)
        self.assertEqual(v._enemy_eye_heads, [])

    def test_rainbow_frame_allows_solid_head(self) -> None:
        # 彩虹/无敌态（allow_solid=True）下纯 SOLID 头仍可被采信（蛇身已不是橙色）
        labels = _empty_labels()
        labels[9][10] = 'SOLID'
        labels[10][10] = 'SOLID'
        labels[11][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10),
                                     allow_solid=True, rainbow_hint=True)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 10))
        self.assertEqual(v._enemy_eye_heads, [])

    def test_s34_allow_solid_heuristic_does_not_accept_solid_enemy_body(self) -> None:
        # 12-22 13:09 局：player_count<=1 + 敌蛇 SOLID 多格 → 旧 allow_solid=True 把敌蛇身体上的
        # 眼对当玩家头（raw [2,9] 与 solid_near 同含 [2,9]）。S34：非彩虹态纯 SOLID 一律归敌蛇。
        labels = _empty_labels()
        labels[2][9] = 'SOLID'
        labels[2][10] = 'SOLID'
        labels[2][11] = 'SOLID'
        labels[3][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(2, 10),
                                     allow_solid=True, rainbow_hint=False)
        self.assertIsNone(obs)
        self.assertTrue(any((r, c) == (2, 10) for r, c, _ in v._enemy_eye_heads))

    def test_s34_solid_candidate_only_uses_player_neck(self) -> None:
        # 头格 SOLID 紧邻 PLAYER 橙身才算过渡帧；脖子方向只数 PLAYER，不把旁边 SOLID 敌蛇身算进来
        labels = _empty_labels()
        labels[10][10] = 'SOLID'
        labels[11][10] = 'PLAYER'
        labels[10][11] = 'SOLID'
        labels[9][10] = 'SOLID'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 10),
                                     allow_solid=True, rainbow_hint=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 10))
        self.assertEqual(obs.direction, 0)

    def test_orange_player_head_unchanged(self) -> None:
        # 普通橙色蛇头（PLAYER + 唯一脖子 PLAYER）照常识别
        labels = _empty_labels()
        labels[10][6] = 'PLAYER'
        labels[11][6] = 'PLAYER'
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), labels, None, eyes=_eyes_at(10, 6), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (10, 6))
        self.assertEqual(obs.direction, 0)

    def test_enemy_list_dedup(self) -> None:
        v = SnakeVision()
        v._record_enemy_eye_head(13, 18, None)
        v._record_enemy_eye_head(13, 18, 2)
        v._record_enemy_eye_head(13, 9, 0)
        self.assertEqual(v._enemy_eye_heads, [(13, 18, 2), (13, 9, 0)])


class TestHeadRejectReason(unittest.TestCase):
    """0.3.9 修复 S12：假蛇头过滤（真头滑入过渡帧被标 SOLID 但接着橙身 → 不再误拒）。"""

    @staticmethod
    def _labels(center: str, neighbor: str = 'EMPTY') -> list[list[str]]:
        labels = _empty_labels()
        labels[5][6] = center
        labels[4][6] = neighbor
        return labels

    def test_food_and_power_rejected(self) -> None:
        self.assertEqual(head_reject_reason(self._labels('FOOD'), 5, 6, False), 'food')
        self.assertEqual(head_reject_reason(self._labels('POWER'), 5, 6, False), 'power')

    def test_isolated_solid_rejected(self) -> None:
        labels = _empty_labels()
        labels[5][6] = 'SOLID'
        self.assertEqual(head_reject_reason(labels, 5, 6, False), 'solid')

    def test_solid_adjacent_to_player_body_not_rejected(self) -> None:
        # 12-21 14:13 局现场：蛇头 (5,6) 被标 SOLID，但四邻 (4,6) 是 PLAYER 橙身 → 真头过渡帧
        self.assertIsNone(head_reject_reason(self._labels('SOLID', neighbor='PLAYER'), 5, 6, False))

    def test_invincible_solid_not_rejected(self) -> None:
        self.assertIsNone(head_reject_reason(self._labels('SOLID'), 5, 6, True))

    def test_player_empty_or_invalid(self) -> None:
        self.assertIsNone(head_reject_reason(self._labels('PLAYER'), 5, 6, False))
        self.assertIsNone(head_reject_reason(self._labels('EMPTY'), 5, 6, False))
        self.assertIsNone(head_reject_reason(None, 5, 6, False))
        self.assertIsNone(head_reject_reason(self._labels('SOLID'), 99, 99, False))

    def test_solid_far_from_prev_head_rejected(self) -> None:
        # 0.3.9 S15：17:20 局 37.05s 的 (11,13)：SOLID 且脖子是橙身（S11 不拒），但离上次蛇头 5 格 → 金豆高光
        labels = self._labels('SOLID', neighbor='PLAYER')
        self.assertIsNone(head_reject_reason(labels, 5, 6, False, prev_head=(4, 6)))     # 距 1：真头过渡帧
        self.assertIsNone(head_reject_reason(labels, 5, 6, False, prev_head=(4, 5)))     # 距 2：跳 1 帧
        self.assertEqual(head_reject_reason(labels, 5, 6, False, prev_head=(2, 2)), 'solid')   # 距 7 → 拒
        self.assertIsNone(head_reject_reason(labels, 5, 6, True, prev_head=(2, 2)))      # 无敌态不拒


def _prev_state(head: tuple[int, int], direction: int) -> SnakeState:
    grid = [[0] * COLS for _ in range(ROWS)]
    grid[head[0]][head[1]] = 1
    return SnakeState(rows=ROWS, cols=COLS, grid=grid, player_body=[head], direction=direction, length=5)


class TestSolidHeadDistanceGuard(unittest.TestCase):
    """0.3.9 S15：非彩虹态 SOLID 格白眼离上次蛇头 > SNAKE_SOLID_HEAD_MAX_STEP 格 → 金豆/障碍高光，不当蛇头。"""

    @staticmethod
    def _labels_at_tail() -> list[list[str]]:
        # 复刻 17:20 局 37.05s：候选 (11,13) 标 SOLID，脖子 (10,13) 是橙 PLAYER（绕过了 S11）
        labels = _empty_labels()
        labels[11][13] = 'SOLID'
        labels[10][13] = 'PLAYER'
        return labels

    def test_far_solid_eye_pair_rejected(self) -> None:
        prev = _prev_state((8, 15), 0)   # 上次蛇头 (8,15) → 距 (11,13) 5 格
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), self._labels_at_tail(), prev,
                                     eyes=_eyes_at(11, 13), allow_solid=False)
        self.assertIsNone(obs)
        self.assertEqual(v._enemy_eye_heads, [])

    def test_far_solid_single_eye_rejected(self) -> None:
        prev = _prev_state((8, 15), 0)
        cx = (13 + 0.5) * CELL
        cy = (11 + 0.5) * CELL
        v = SnakeVision()
        obs = v._detect_head_by_single_eye(None, _board(), self._labels_at_tail(), prev,
                                           eyes=[(cx, cy, 40)], allow_solid=False)
        self.assertIsNone(obs)

    def test_near_solid_head_still_allowed(self) -> None:
        # 真头过渡帧：离上次蛇头 1 格 → 双眼/单眼都照常采信
        prev = _prev_state((10, 13), 2)
        v = SnakeVision()
        obs = v._detect_head_by_eyes(None, _board(), self._labels_at_tail(), prev,
                                     eyes=_eyes_at(11, 13), allow_solid=False)
        self.assertIsNotNone(obs)
        self.assertEqual((obs.row, obs.col), (11, 13))
        obs1 = v._detect_head_by_single_eye(None, _board(), self._labels_at_tail(), prev,
                                            eyes=[((13 + 0.5) * CELL, (11 + 0.5) * CELL, 40)],
                                            allow_solid=False)
        self.assertIsNotNone(obs1)
        self.assertEqual((obs1.row, obs1.col), (11, 13))


class TestSnakeGlowRange(unittest.TestCase):
    """0.3.9 S15：金豆光晕（低饱和高亮）不算「占据」——否则每颗金豆正下方多出一个假 SOLID 墙。"""

    @staticmethod
    def _hit(h: int, s: int, v: int) -> bool:
        lo, hi = palette.SNAKE_GLOW_HSV
        return all(lo[i] <= x <= hi[i] for i, x in enumerate((h, s, v)))

    def test_food_halo_pixels_match(self) -> None:
        # 17:20 死亡帧金豆下方格 (2,23) 实测光晕 p25~p75：H 34~90, S 30~53, V 177~189
        self.assertTrue(self._hit(60, 39, 182))
        self.assertTrue(self._hit(34, 30, 178))
        self.assertTrue(self._hit(94, 74, 203))

    def test_saturated_objects_not_glow(self) -> None:
        self.assertFalse(self._hit(25, 200, 250))    # 金豆本体（饱和黄）
        self.assertFalse(self._hit(140, 200, 180))   # 紫色敌蛇/障碍
        self.assertFalse(self._hit(10, 220, 250))    # 橙色玩家蛇身
        self.assertFalse(self._hit(95, 130, 200))    # 青蓝棋盘底色


class TestSnakeGlowAnchor(unittest.TestCase):
    """0.3.9 S17：光晕只认食物/道具锚点附近（≤1.5 格）的低饱和高亮，远处淡色/高光不再算背景。"""

    CELL = 32

    def _scene(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        cell = self.CELL
        hsv = np.zeros((cell * 3, cell * 3, 3), dtype=np.uint8)
        hsv[:, :] = (90, 200, 200)                       # 青蓝棋盘底
        hsv[8:24, 8:24] = (25, 220, 240)                 # (0,0) 金豆本体：饱和黄
        hsv[40:56, 8:24] = (60, 40, 180)                 # (1,0) 紧邻金豆正下方：光晕
        hsv[72:88, 72:88] = (60, 40, 180)                # (2,2) 远离金豆的淡色高光（例如障碍高光/闪白）
        food = in_hsv_range(hsv, palette.SNAKE_FOOD_HSV[0])
        power = in_hsv_range(hsv, palette.SNAKE_POWER_HSV[0])
        return hsv, food, power

    def test_halo_next_to_food_kept(self) -> None:
        hsv, food, power = self._scene()
        glow = glow_background_mask(hsv, food, power, float(self.CELL), float(self.CELL))
        self.assertGreater(int(np.count_nonzero(glow[40:56, 8:24])), 0)

    def test_far_pale_highlight_not_glow(self) -> None:
        hsv, food, power = self._scene()
        raw = cv2.inRange(hsv, palette.SNAKE_GLOW_HSV[0], palette.SNAKE_GLOW_HSV[1])
        self.assertGreater(int(np.count_nonzero(raw[72:88, 72:88])), 0)   # 旧口径（S15）会把它当背景
        glow = glow_background_mask(hsv, food, power, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow[72:88, 72:88])), 0)    # S17：远离锚点不算光晕

    def test_no_food_power_anchor_means_no_glow(self) -> None:
        hsv, _, _ = self._scene()
        zeros = np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = glow_background_mask(hsv, zeros, zeros, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow)), 0)

    def test_power_block_also_anchors_glow(self) -> None:
        hsv, _, power = self._scene()
        zeros = np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = glow_background_mask(hsv, zeros, power, float(self.CELL), float(self.CELL))
        self.assertEqual(int(np.count_nonzero(glow)), 0)   # 该合成图里没有 POWER 像素
        hsv[8:24, 40:56] = (65, 200, 220)                  # (0,1) 绿色加速块
        power2 = in_hsv_range(hsv, palette.SNAKE_POWER_HSV[0])
        glow2 = glow_background_mask(hsv, zeros, power2, float(self.CELL), float(self.CELL))
        self.assertGreater(int(np.count_nonzero(glow2[40:56, 8:24])), 0)   # (1,0) 距 POWER 斜对角 1 格 → 算光晕

    def test_large_board_downscale_path_keeps_near_drops_far(self) -> None:
        """0.3.9 S17b：大棋盘（scale>1 降采样膨胀路径）语义仍与精确膨胀一致。"""
        h, w = int(ROWS * CELL), int(COLS * CELL)
        hsv = np.zeros((h, w, 3), dtype=np.uint8)
        hsv[:, :] = (95, 240, 220)
        hsv[2 * 32 + 8:2 * 32 + 24, 2 * 32 + 8:2 * 32 + 24] = (25, 220, 240)      # 金豆 (2,2)
        hsv[3 * 32 + 8:3 * 32 + 24, 2 * 32 + 8:2 * 32 + 24] = (60, 40, 180)      # (3,2) 紧邻光晕
        hsv[15 * 32 + 8:15 * 32 + 24, 20 * 32 + 8:20 * 32 + 24] = (60, 40, 180)  # (15,20) 远处淡色高光
        food = in_hsv_range(hsv, palette.SNAKE_FOOD_HSV[0])
        zeros = np.zeros((h, w), dtype=np.uint8)
        glow = glow_background_mask(hsv, food, zeros, CELL, CELL)
        self.assertGreater(int(np.count_nonzero(glow[3 * 32:4 * 32, 2 * 32:3 * 32])), 0)
        self.assertEqual(int(np.count_nonzero(glow[15 * 32:16 * 32, 20 * 32:21 * 32])), 0)


_BOARD_BG = (10, 180, 220)      # RGB → HSV ≈ (95, 243, 220) 落在 SNAKE_BOARD_HSV 内
_SPIKE_RED = (180, 20, 30)      # H≈179 / 0，S≈226，V=180
_FOOD_YELLOW = (250, 210, 30)   # H≈24
_POWER_GREEN = (30, 220, 60)    # H≈65


class TestSnakeSpikeAndItems(unittest.TestCase):
    """0.3.9 S19/S20：刺球显式标 SOLID；食物/道具按连通域质心落格（一颗只算 1 格）。"""

    @staticmethod
    def _board() -> GridBoard:
        return GridBoard(0, 0, int(COLS * CELL), int(ROWS * CELL), rows=ROWS, cols=COLS)

    @staticmethod
    def _frame() -> np.ndarray:
        frame = np.full((int(ROWS * CELL), int(COLS * CELL), 3), _BOARD_BG, dtype=np.uint8)
        # 刺球（r=30px）：跨 (5,3)(5,4)(6,3)(6,4) 四格，相邻格距离 >30px 不命中
        cv2.circle(frame, (int(4 * CELL), int(6 * CELL)), 30, _SPIKE_RED, -1)
        cv2.circle(frame, (int(5.5 * CELL), int(10.5 * CELL)), 9, _FOOD_YELLOW, -1)      # 金豆 (10,5)
        cv2.rectangle(frame, (int(8 * CELL + 6), int(14 * CELL + 6)),
                      (int(9 * CELL - 6), int(15 * CELL - 6)), _POWER_GREEN, -1)         # 加速块 (14,8)
        return frame

    def test_spike_marked_solid_and_items_land_in_centroid_cell(self) -> None:
        v = SnakeVision()
        v._last_board = self._board()
        v.analyze(self._frame())
        raw = v.analyze(self._frame())   # 第二帧：两帧食物票满
        for rc in ((5, 3), (5, 4), (6, 3), (6, 4)):
            self.assertEqual(raw.labels[rc[0]][rc[1]], 'SOLID')
        self.assertEqual(sorted(raw.spike_cells), [(5, 3), (5, 4), (6, 3), (6, 4)])
        self.assertEqual(raw.labels[10][5], 'FOOD')
        self.assertEqual(raw.labels[14][8], 'POWER')

    def test_lone_red_particle_not_spike(self) -> None:
        """0.3.9 S19b：死亡爆炸红粒子/红蛇头单格过门槛也不成 2×2 块 → 不算刺球。"""
        frame = np.full((int(ROWS * CELL), int(COLS * CELL), 3), _BOARD_BG, dtype=np.uint8)
        cv2.circle(frame, (int(6.5 * CELL), int(6.5 * CELL)), 8, _SPIKE_RED, -1)
        v = SnakeVision()
        v._last_board = self._board()
        raw = v.analyze(frame)
        self.assertEqual(raw.spike_cells, [])

    def test_straddling_blob_counts_only_centroid_cell(self) -> None:
        h, w = int(ROWS * CELL), int(COLS * CELL)
        mask = np.zeros((h, w), dtype=np.uint8)
        # 横跨 col 5 / col 6 交界：x 从 5*32+26 到 6*32+6，质心 x=191.5 → 只归一格 (10,5)
        mask[10 * 32 + 10:10 * 32 + 22, 5 * 32 + 26:6 * 32 + 6] = 255
        cells = SnakeVision._item_blob_cells(mask, self._board(), palette.SNAKE_FOOD_MIN_FRACTION)
        self.assertEqual(cells, {(10, 5)})

    def test_noise_blob_below_half_cell_ignored(self) -> None:
        h, w = int(ROWS * CELL), int(COLS * CELL)
        mask = np.zeros((h, w), dtype=np.uint8)
        mask[4 * 32 + 10:4 * 32 + 14, 4 * 32 + 10:4 * 32 + 14] = 255   # 16px² < 0.12×半格面积
        self.assertEqual(SnakeVision._item_blob_cells(mask, self._board(), palette.SNAKE_FOOD_MIN_FRACTION), set())


class TestSnakeS23BlindHeadGuess(unittest.TestCase):
    """0.3.9 S23：盲帧（raw.head_cell=None）猜头 —— 取能串出最长蛇身链的候选，不再只信端点（会选到尾巴）。"""

    def test_blind_head_prefers_longest_chain_over_only_endpoint_tail(self) -> None:
        # 19:25 局 47.31s 结构复刻：橙蛇自贴，真头 (5,5) 有 2 邻格（不是端点），唯一端点是尾巴 (7,5)
        body_cells = {(5, 5), (5, 6), (5, 7), (6, 7), (6, 6), (6, 5), (7, 5)}
        prev = SnakeState(rows=ROWS, cols=COLS, grid=[[0] * COLS for _ in range(ROWS)],
                          player_body=[(5, 4), (5, 3), (5, 2)], direction=1)
        v = SnakeVision()
        guess = v._guess_blind_head(set(body_cells), prev)
        self.assertEqual(guess, (5, 5))
        # 旧逻辑端点集合里只有尾巴 (7,5)（真头有 2 邻格，不是端点）→ 旧版会选尾巴把整条蛇反向
        endpoints = [p for p in body_cells if v._neighbor_count(p, body_cells) <= 1]
        self.assertEqual(endpoints, [(7, 5)])
        # 最长简单链：真头与尾巴都能串满整条 7 格（并列），再由「离上帧蛇头最近」决胜：真头距 (5,4) 为 1，尾巴为 3
        self.assertEqual(v._trace_chain_len((5, 5), set(body_cells), (5, 4)), 7)
        self.assertEqual(v._trace_chain_len((7, 5), set(body_cells), (5, 4)), 7)
        self.assertEqual(v._neighbor_count((5, 5), body_cells), 2)
        self.assertEqual(v._neighbor_count((7, 5), body_cells), 1)

    def test_blind_head_never_picks_previous_body_cell(self) -> None:
        # 0.3.9 S27：20:31 局 27.19s 真头被遮，只剩旧身体格 (17,21) 的橙块 → 旧版猜成新头拼断链蛇身；
        # 现在旧身体格（尾巴除外）不进候选，没有新橙格 → 回退上帧蛇头。
        prev_body = [(19, 20), (19, 21), (18, 21), (17, 21), (17, 20)]
        prev = SnakeState(rows=ROWS, cols=COLS, grid=[[0] * COLS for _ in range(ROWS)],
                          player_body=prev_body, direction=3)
        v = SnakeVision()
        self.assertEqual(v._guess_blind_head({(17, 21), (18, 21)}, prev), (19, 20))
        # 有真正新橙格 (18,20) 时选它（dist=2 且在旧身体外）
        self.assertEqual(v._guess_blind_head({(17, 21), (18, 20)}, prev), (18, 20))


class TestSnakeS30TemporalAndPerf(unittest.TestCase):
    """0.3.9 S30：向下偏移光晕、刺球静态记忆、SOLID 时域确认、分段计时。"""

    @staticmethod
    def _board() -> GridBoard:
        return GridBoard(0, 0, int(COLS * CELL), int(ROWS * CELL), rows=ROWS, cols=COLS)

    @staticmethod
    def _base() -> np.ndarray:
        return np.full((int(ROWS * CELL), int(COLS * CELL), 3), _BOARD_BG, dtype=np.uint8)

    def test_glow_offset_ellipse_keeps_below_drops_above(self) -> None:
        """光晕向下偏移：金豆正上方 1 格淡色块不再被抹背景，正下方 1 格仍算光晕。"""
        hsv = np.zeros((int(ROWS * CELL), int(COLS * CELL), 3), dtype=np.uint8)
        hsv[:, :] = (95, 240, 220)
        hsv[10 * 32 + 8:10 * 32 + 24, 10 * 32 + 8:10 * 32 + 24] = (25, 220, 240)   # 金豆 (10,10)
        hsv[9 * 32 + 8:9 * 32 + 24, 10 * 32 + 8:10 * 32 + 24] = (60, 40, 180)      # 正上方淡色块
        hsv[11 * 32 + 8:11 * 32 + 24, 10 * 32 + 8:10 * 32 + 24] = (60, 40, 180)    # 正下方淡色块
        food = in_hsv_range(hsv, palette.SNAKE_FOOD_HSV[0])
        zeros = np.zeros(hsv.shape[:2], dtype=np.uint8)
        glow = glow_background_mask(hsv, food, zeros, CELL, CELL)
        self.assertEqual(int(np.count_nonzero(glow[9 * 32:10 * 32, 10 * 32:11 * 32])), 0)
        self.assertGreater(int(np.count_nonzero(glow[11 * 32:12 * 32, 10 * 32:11 * 32])), 0)

    def test_spike_memory_two_frames_and_survives_cover_reset_clears(self) -> None:
        frame = self._base()
        cv2.circle(frame, (int(4 * CELL), int(6 * CELL)), 30, _SPIKE_RED, -1)
        v = SnakeVision()
        v._last_board = self._board()
        raw1 = v.analyze(self._board_frame(frame))
        self.assertEqual(raw1.spike_cells, [])          # 单帧不确认
        raw2 = v.analyze(self._board_frame(frame))
        self.assertEqual(sorted(raw2.spike_cells), [(5, 3), (5, 4), (6, 3), (6, 4)])
        covered = self._base()                          # 刺球被完全遮住：静态记忆仍保持 SOLID
        raw3 = v.analyze(covered)
        self.assertEqual(sorted(raw3.spike_cells), [(5, 3), (5, 4), (6, 3), (6, 4)])
        for rc in ((5, 3), (5, 4), (6, 3), (6, 4)):
            self.assertEqual(raw3.labels[rc[0]][rc[1]], 'SOLID')
        v.reset_play_state()
        raw4 = v.analyze(covered)
        self.assertEqual(raw4.spike_cells, [])

    def test_solid_hysteresis_near_anchor_and_far_cell(self) -> None:
        frame = self._base()
        cv2.circle(frame, (int(5.5 * CELL), int(10.5 * CELL)), 9, _FOOD_YELLOW, -1)   # 金豆 (10,5)
        gray = (110, 110, 110)
        # 0.3.9 S32：靠近金豆的强占格（≥40%，如敌蛇身体）首帧立即 SOLID，不等 2 帧
        frame[11 * 32 + 4:12 * 32 - 4, 5 * 32 + 4:6 * 32 - 4] = gray
        # 远离金豆的占格：首帧立即 SOLID
        frame[2 * 32 + 6:3 * 32 - 6, 2 * 32 + 6:3 * 32 - 6] = gray
        v = SnakeVision()
        v._last_board = self._board()
        r1 = v.analyze(frame)
        self.assertEqual(r1.labels[2][2], 'SOLID')
        self.assertEqual(r1.labels[11][5], 'SOLID')   # S32 强占格首帧立即 SOLID
        # 弱占格（22%~40%，可能是光晕残留）：纯逻辑层仍要连续 2 帧确认
        vw = SnakeVision()
        self.assertFalse(vw._solid_occupied(10, 6, 0.25, 0.25, near_anchor=True))
        self.assertTrue(vw._solid_occupied(10, 6, 0.25, 0.25, near_anchor=True))
        # 强占格（≥40%）：即使近金豆也首帧立即成立
        vs = SnakeVision()
        self.assertTrue(vs._solid_occupied(10, 6, palette.SNAKE_SOLID_STRONG_FRACTION + 0.02, 0.5,
                                           near_anchor=True))
        # 消失：连续 2 帧空才释放 SOLID
        clean = self._base()
        cv2.circle(clean, (int(5.5 * CELL), int(10.5 * CELL)), 9, _FOOD_YELLOW, -1)
        r2 = v.analyze(clean)
        self.assertEqual(r2.labels[11][5], 'SOLID')
        r3 = v.analyze(clean)
        self.assertEqual(r3.labels[11][5], 'EMPTY')
        self.assertEqual(r3.labels[2][2], 'EMPTY')

    def test_solid_occupied_glow_ambiguity_never_creates_wall(self) -> None:
        v = SnakeVision()
        # raw 占格但扣光晕后为空：不新造墙；已确认障碍则保持
        self.assertFalse(v._solid_occupied(3, 3, 0.05, 0.60, near_anchor=True))
        v._solid_cells.add((3, 3))
        self.assertTrue(v._solid_occupied(3, 3, 0.05, 0.60, near_anchor=True))

    def test_s31_glow_no_anchor_returns_empty_without_inrange(self) -> None:
        # 0.3.9 S31-2a：当前帧无食物/道具锚点 → 直接空掩码（不因无锚点漏新食物：新食物已在 food_mask 里）
        hsv = np.zeros((64, 64, 3), dtype=np.uint8)
        hsv[10:30, 10:30] = (30, 30, 220)   # 即使整片都是光晕色
        zeros = np.zeros((64, 64), dtype=np.uint8)
        v = SnakeVision()
        out = v._glow_background_cached(hsv, zeros, zeros, 32.0, 32.0)
        self.assertEqual(int(np.count_nonzero(out)), 0)
        self.assertEqual(out.shape[:2], hsv.shape[:2])
        self.assertIsNone(v._glow_near_key)   # near 缓存也未被无谓重建

    @staticmethod
    def _board_frame(frame: np.ndarray) -> np.ndarray:
        return frame

    def test_stage_timing_dict_and_work_scale(self) -> None:
        frame = self._base()
        cv2.circle(frame, (int(5.5 * CELL), int(10.5 * CELL)), 9, _FOOD_YELLOW, -1)
        v = SnakeVision()
        v._last_board = self._board()
        v.analyze(frame)
        for key in ('prep', 'masks', 'blobs', 'cells', 'eyes', 'head'):
            self.assertIn(key, v.last_stage_ms)
            self.assertGreaterEqual(v.last_stage_ms[key], 0.0)
        self.assertAlmostEqual(v.last_work_scale, float(palette.SNAKE_WORK_SCALE))


class TestSnakeVisionS41DisplacementDirection(unittest.TestCase):
    """0.3.16 S41：17:04 局 69.45s 真头 (6,4)→(6,3) 被脖子闪断 + 旧身格反推定成 RIGHT + SOLID 假头 (6,5)。"""

    def test_displacement_direction_beats_eye_direction(self) -> None:
        labels = _empty_labels()
        for r, c in ((10, 10), (10, 11), (11, 11), (12, 11)):
            labels[r][c] = 'PLAYER'
        raw = SnakeRawFrame(
            board=_board(), labels=labels, head_cell=(10, 10),
            head_dir=1, eyes_detected=True,  # 眼睛误判 RIGHT
        )
        grid = [[0] * COLS for _ in range(ROWS)]
        prev = SnakeState(rows=ROWS, cols=COLS, grid=grid,
                          player_body=[(10, 11), (11, 11), (12, 11)],
                          direction=0, length=3)  # 上帧实际向上
        st = SnakeVision().build_state(raw, prev, now=0.0)
        self.assertIsNotNone(st)
        self.assertEqual(st.player_body[0], (10, 10))
        self.assertEqual(st.direction, 3)  # 真实位移 LEFT，绝不被眼睛旧朝向带成 RIGHT

    def test_solid_head_behind_two_cells_rejected(self) -> None:
        grid = [[0] * COLS for _ in range(ROWS)]
        prev = SnakeState(rows=ROWS, cols=COLS, grid=grid,
                          player_body=[(6, 3), (6, 4)], direction=3, length=2)  # 朝 LEFT
        # 侧后方 2 格 (6,5) 是敌蛇/假头，不是玩家过渡头
        self.assertFalse(_solid_head_step_plausible(prev, 6, 5))
        # 正前方 2 格（朝 LEFT 应为 (6,1)）允许作为一步迟滞
        self.assertTrue(_solid_head_step_plausible(prev, 6, 1))
        # 1 格内正常允许
        self.assertTrue(_solid_head_step_plausible(prev, 6, 2))


if __name__ == '__main__':
    unittest.main()