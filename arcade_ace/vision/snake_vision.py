"""蛇对蛇视觉：棋盘定位 → 网格采样 → 单元格分类 → 玩家蛇追踪 → SnakeState。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
from cv2.typing import MatLike

from ..data import palette
from ..games.snake_brain import CELL_EMPTY, CELL_FOOD, CELL_PLAYER, CELL_POWER, CELL_SOLID, DIR_VEC, SnakeState
from .color_utils import in_hsv_range, largest_blob, morph_open, to_hsv
from .grid_board import GridBoard, build_board

_DEFAULT_COLS = 30
_DEFAULT_ROWS = 25
_NO_BUCKET = -999


@dataclass
class SnakeRawFrame:
    """一帧棋盘采样结果。"""

    board: GridBoard | None = None
    labels: list[list[str]] = field(default_factory=list)
    buckets: list[list[int]] = field(default_factory=list)
    frame_id: int = 0

    @property
    def ok(self) -> bool:
        return self.board is not None and bool(self.labels)


class SnakeVision:
    """蛇对蛇画面解析器（每个实例保存上一次棋盘以便闪烁时复用）。"""

    def __init__(self, cols_hint: int = 0, rows_hint: int = 0) -> None:
        self.cols_hint: int = int(cols_hint or 0)
        self.rows_hint: int = int(rows_hint or 0)
        self._last_board: GridBoard | None = None
        self._frame_counter: int = 0

    # ------------------------------------------------------------ 棋盘定位
    def _detect_board(self, hsv: MatLike, gray: MatLike) -> GridBoard | None:
        h, w = hsv.shape[:2]
        mask = in_hsv_range(hsv, palette.SNAKE_BOARD_HSV)
        mask = morph_open(mask, 5)
        blob = largest_blob(mask, min_area=int(h * w * palette.SNAKE_BOARD_MIN_AREA_RATIO))
        if blob is None:
            return None
        rect = (blob.x, blob.y, blob.right, blob.bottom)
        board = build_board(rect, gray, cols_hint=self.cols_hint, rows_hint=self.rows_hint)
        if board is None:
            # 自动估计失败：用配置值或经验默认值兜底
            cols = self.cols_hint if self.cols_hint > 0 else _DEFAULT_COLS
            rows = self.rows_hint if self.rows_hint > 0 else _DEFAULT_ROWS
            board = GridBoard(rect[0], rect[1], rect[2], rect[3], rows=rows, cols=cols)
        return board

    # ------------------------------------------------------------ 采样
    def analyze(self, rgb: MatLike) -> SnakeRawFrame:
        self._frame_counter += 1
        hsv = to_hsv(rgb)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        board = self._detect_board(hsv, gray)
        if board is None:
            board = self._last_board
        else:
            self._last_board = board
        if board is None:
            return SnakeRawFrame(None, [], [], self._frame_counter)

        labels: list[list[str]] = []
        buckets: list[list[int]] = []
        for r in range(board.rows):
            row_labels: list[str] = []
            row_buckets: list[int] = []
            for c in range(board.cols):
                hh, ss, vv = board.sample_hsv(hsv, r, c, inner_margin=0.25)
                label, bucket = self._classify_cell(hh, ss, vv)
                row_labels.append(label)
                row_buckets.append(bucket)
            labels.append(row_labels)
            buckets.append(row_buckets)
        return SnakeRawFrame(board, labels, buckets, self._frame_counter)

    @staticmethod
    def _classify_cell(h: int, s: int, v: int) -> tuple[str, int]:
        """返回 (label, hue_bucket)。label ∈ EMPTY / FOOD / POWER / SOLID / OCC。"""
        # 1) 棋盘底色优先判空
        lo, hi = palette.SNAKE_BOARD_HSV
        if lo[0] <= h <= hi[0] and lo[1] <= s <= hi[1] and lo[2] <= v <= hi[2]:
            return 'EMPTY', _NO_BUCKET
        # 2) 道具规则
        for label, rng in palette.SNAKE_CELL_RULES:
            if label == 'EMPTY':
                continue
            rlo, rhi = rng
            if rlo[0] <= h <= rhi[0] and rlo[1] <= s <= rhi[1] and rlo[2] <= v <= rhi[2]:
                return label, _NO_BUCKET
        # 3) 暗色/低饱和 → 视为障碍（黑蛇 / 石头 / 已暗下的砖块）
        if v < 70 or s < 45:
            return 'SOLID', _NO_BUCKET
        # 4) 其他饱和色：按色相分段作为颜色标签（用于运动标定出玩家蛇）
        bucket = int(h // palette.SNAKE_HUE_BUCKET)
        return 'OCC', bucket

    # ------------------------------------------------------------ 玩家标定
    def calibrate_player(self, raw_a: SnakeRawFrame, raw_b: SnakeRawFrame) -> int | None:
        """通过「两帧之间哪一组同色像素在移动」标定玩家蛇的颜色标签（色相桶）。

        开局蛇会自动前进：玩家蛇的格子集合必然与上一帧不同且格数 ≥ 2；
        在多个移动候选中，优先选择「更靠棋盘下半区、格数更多」的那个。
        """
        if not raw_a.ok or not raw_b.ok:
            return None
        if raw_a.board is None or raw_b.board is None:
            return None
        rows, cols = raw_a.board.rows, raw_a.board.cols
        if (rows, cols) != (raw_b.board.rows, raw_b.board.cols):
            return None

        def collect(raw: SnakeRawFrame) -> dict[int, set[tuple[int, int]]]:
            out: dict[int, set[tuple[int, int]]] = {}
            for r in range(rows):
                for c in range(cols):
                    if raw.labels[r][c] == 'OCC':
                        out.setdefault(raw.buckets[r][c], set()).add((r, c))
            return out

        cells_a = collect(raw_a)
        cells_b = collect(raw_b)
        best_bucket: int | None = None
        best_score = -1.0
        for bucket, sa in cells_a.items():
            sb = cells_b.get(bucket)
            if not sb or len(sa) < 2 or len(sb) < 2:
                continue
            diff = len(sa ^ sb)
            if diff == 0:
                continue
            mean_row = (sum(r for r, _ in sb) / len(sb)) / max(1, rows - 1)
            # 玩家蛇开局位于下半区；格数越多、位移越明显越可信
            score = min(diff, 12) * 0.5 + len(sb) * 0.1 + mean_row * 2.0
            if score > best_score:
                best_score = score
                best_bucket = bucket
        return best_bucket

    # ------------------------------------------------------------ 状态构建
    def build_state(self, raw: SnakeRawFrame, player_bucket: int | None,
                    prev_state: SnakeState | None = None) -> SnakeState | None:
        """把采样帧转成策略层需要的 SnakeState；玩家不可识别时返回 None。"""
        if not raw.ok or raw.board is None or player_bucket is None:
            return None
        board = raw.board
        player_cells: set[tuple[int, int]] = set()
        for r in range(board.rows):
            for c in range(board.cols):
                if raw.labels[r][c] == 'OCC' and raw.buckets[r][c] == player_bucket:
                    player_cells.add((r, c))
        if len(player_cells) < 2:
            return None

        # 头选择：结合上一帧蛇头连续性
        prev_head = prev_state.player_body[0] if (prev_state is not None and prev_state.player_body) else None
        endpoints = [p for p in player_cells if self._neighbor_count(p, player_cells) <= 1]
        pool = endpoints if endpoints else list(player_cells)
        if prev_head is not None:
            head = min(pool, key=lambda p: abs(p[0] - prev_head[0]) + abs(p[1] - prev_head[1]))
        else:
            head = min(pool, key=lambda p: (p[0], p[1]))

        # 蛇身顺序：从蛇头在玩家格内沿四邻接一路串下去
        body: list[tuple[int, int]] = [head]
        visited = {head}
        cur = head
        while True:
            nxt = None
            for dr, dc in DIR_VEC:
                nb = (cur[0] + dr, cur[1] + dc)
                if nb in player_cells and nb not in visited:
                    nxt = nb
                    break
            if nxt is None:
                break
            visited.add(nxt)
            body.append(nxt)
            cur = nxt

        # 方向：优先用相邻两帧蛇头位移判断
        direction = prev_state.direction if prev_state is not None else 1  # 默认向右
        if prev_head is not None:
            delta = (head[0] - prev_head[0], head[1] - prev_head[1])
            if delta in DIR_VEC:
                direction = DIR_VEC.index(delta)
            elif delta == (0, 0) and prev_state is not None:
                direction = prev_state.direction
        if (prev_head is None or (head[0] - prev_head[0], head[1] - prev_head[1]) not in DIR_VEC) and len(body) >= 2:
            delta = (body[0][0] - body[1][0], body[0][1] - body[1][1])
            if delta in DIR_VEC:
                direction = DIR_VEC.index(delta)

        grid = [[CELL_EMPTY] * board.cols for _ in range(board.rows)]
        for r in range(board.rows):
            for c in range(board.cols):
                label = raw.labels[r][c]
                if (r, c) in player_cells:
                    grid[r][c] = CELL_PLAYER
                elif label == 'FOOD':
                    grid[r][c] = CELL_FOOD
                elif label == 'POWER':
                    grid[r][c] = CELL_POWER
                elif label in ('OCC', 'SOLID'):
                    grid[r][c] = CELL_SOLID
                else:
                    grid[r][c] = CELL_EMPTY

        return SnakeState(
            rows=board.rows,
            cols=board.cols,
            grid=grid,
            player_body=body,
            direction=int(direction),
            invincible=False,  # 无敌状态由操作层按画面特征处理；这里保守按非无敌规划
            length=max(1, len(player_cells)),
            frame_id=raw.frame_id,
        )

    @staticmethod
    def _neighbor_count(pos: tuple[int, int], cells: set[tuple[int, int]]) -> int:
        cnt = 0
        for dr, dc in DIR_VEC:
            if (pos[0] + dr, pos[1] + dc) in cells:
                cnt += 1
        return cnt