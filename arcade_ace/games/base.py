"""游戏操作层公共基类与工具：GameResult、tick 基类、OCR/数字解析辅助。

注意：本模块依赖主程序（one_dragon / zzz_od）与 cv2，仅由插件运行时导入；
纯算法单测不导入本模块。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cv2.typing import MatLike

from one_dragon.utils.log_utils import log
from zzz_od.operation.zzz_operation import ZOperation

from ..core.frame_reader import FrameReader
from ..core.input_driver import InputDriver

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


@dataclass
class GameResult:
    """一局小游戏的运行结果摘要。"""

    game_id: str
    success: bool = False
    rounds_played: int = 0
    best_score: int = 0
    last_score: int = 0
    stop_reason: str = ''
    elapsed_seconds: float = 0.0


# ------------------------------------------------------------ OCR / 数字辅助
_DIGIT_FIX_TABLE = str.maketrans({
    'O': '0', 'o': '0', 'D': '0', 'Q': '0',
    'l': '1', 'I': '1', '|': '1', '!': '1',
    'S': '5', 's': '5',
    'B': '8',
    'Z': '2', 'z': '2',
    'g': '9', 'q': '9',
    '，': '', ',': '', '：': '', ':': '', ' ': '', ' ': '', '、': '',
})


def parse_score_text(text: str) -> int | None:
    """把 OCR 文本尽可能解析为非负整数（修复常见形近字符）；无数字返回 None。"""
    if not text:
        return None
    fixed = text.translate(_DIGIT_FIX_TABLE)
    digits = ''.join(ch for ch in fixed if ch.isdigit())
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def ocr_words_with_pos(ctx: ZContext, screen: MatLike | None,
                       roi: tuple[int, int, int, int] | None = None) -> list[tuple[str, float, float]]:
    """对整屏或 ROI 做 OCR，返回 [(text, cx, cy)]，坐标为整屏像素坐标。"""
    if screen is None or screen.size == 0:
        return []
    try:
        ox, oy = 0, 0
        target = screen
        if roi is not None:
            h, w = screen.shape[:2]
            x1, y1, x2, y2 = roi
            x1, y1 = max(0, min(w, x1)), max(0, min(h, y1))
            x2, y2 = max(0, min(w, x2)), max(0, min(h, y2))
            if x2 <= x1 or y2 <= y1:
                return []
            target = screen[y1:y2, x1:x2]
            ox, oy = x1, y1
        results = ctx.ocr.ocr(target)
    except Exception:
        log.error('OCR 识别失败', exc_info=True)
        return []
    words: list[tuple[str, float, float]] = []
    for item in results or []:
        text = (getattr(item, 'data', '') or '').strip()
        if not text:
            continue
        try:
            center = item.rect.center
            cx, cy = float(ox + center.x), float(oy + center.y)
        except Exception:
            continue
        words.append((text, cx, cy))
    return words


def find_word_pos(words: list[tuple[str, float, float]], keywords: tuple[str, ...] | list[str],
                  exact: bool = False) -> tuple[str, float, float] | None:
    """在 OCR 词表中查找首个命中关键字的词，返回 (text, cx, cy)。"""
    for kw in keywords:
        for text, cx, cy in words:
            if (text == kw) if exact else (kw in text):
                return text, cx, cy
    return None


# ------------------------------------------------------------ tick 基类
class BaseArcadeGameOp(ZOperation):
    """四款实时小游戏操作的公共基类：一 tick = 一次节点执行。"""

    def __init__(self, ctx: ZContext, config: Any, game_id: str, op_name: str,
                 tick_interval: float, max_round_seconds: float) -> None:
        super().__init__(ctx=ctx, node_max_retry_times=3, op_name=op_name, need_check_game_win=False)
        self.config: Any = config
        self.game_id: str = game_id
        self.tick_interval: float = max(0.01, float(tick_interval))
        self.max_round_seconds: float = float(max_round_seconds)
        self.driver: InputDriver = InputDriver(ctx, bool(getattr(config, 'force_foreground_keyboard', True)))
        self.frame_reader: FrameReader = FrameReader(ctx)
        self.round_started_at: float = 0.0
        self.result: GameResult = GameResult(game_id=game_id)
        self._driver_opened: bool = False
        self._last_tick_at: float = 0.0

    # ------------------------------------------------------------ 生命周期
    def start_clock(self) -> None:
        self.round_started_at = time.time()
        self._last_tick_at = 0.0

    def elapsed(self) -> float:
        if self.round_started_at <= 0:
            return 0.0
        return time.time() - self.round_started_at

    def timed_out(self) -> bool:
        return self.max_round_seconds > 0 and self.elapsed() >= self.max_round_seconds

    def ensure_driver(self) -> None:
        if not self._driver_opened:
            self.driver.open()
            self._driver_opened = True

    def grab(self) -> MatLike | None:
        return self.frame_reader.grab()

    def tick_wait(self) -> Any:
        """本 tick 结束：返回 WAIT，并尽量让 tick 间隔与 round_wait_time 对齐。"""
        return self.round_wait(wait_round_time=self.tick_interval)

    def finish(self, success: bool, stop_reason: str, score: int = 0,
               status: str | None = None) -> Any:
        """结束本局：释放全部按键并产出 GameResult。"""
        try:
            self.driver.release_all()
        except Exception:
            log.error('释放按键失败', exc_info=True)
        self.result = GameResult(
            game_id=self.game_id,
            success=success,
            rounds_played=1,
            best_score=score,
            last_score=score,
            stop_reason=stop_reason,
            elapsed_seconds=self.elapsed(),
        )
        return self.round_success(status=status or stop_reason, data=self.result)

    # ------------------------------------------------------------ 键位
    def key_map(self) -> dict[str, str]:
        cfg = self.config
        return {
            'up': str(getattr(cfg, 'key_up', 'w')),
            'down': str(getattr(cfg, 'key_down', 's')),
            'left': str(getattr(cfg, 'key_left', 'a')),
            'right': str(getattr(cfg, 'key_right', 'd')),
        }

    def tap_dir(self, direction_name: str) -> None:
        key = self.key_map().get(direction_name)
        if key:
            self.driver.tap(key)

    def after_operation_done(self, result: Any) -> None:
        """操作无论成功失败：强制释放按键并恢复输入模式，杜绝卡键。"""
        try:
            self.driver.close()
        except Exception:
            log.error('关闭输入驱动失败', exc_info=True)
        super().after_operation_done(result)


def create_game_op(game_id: str, ctx: ZContext, config: Any) -> BaseArcadeGameOp:
    """按游戏 id 构造对应的操作实例（延迟导入，避免循环依赖）。"""
    from ..const import GAME_BIZARRE_BRIGADE, GAME_MACH25, GAME_SNAKE_DUEL, GAME_SOUL_HOUNDS
    if game_id == GAME_SNAKE_DUEL:
        from .snake_duel import SnakeDuelOp
        return SnakeDuelOp(ctx, config)
    if game_id == GAME_SOUL_HOUNDS:
        from .soul_hounds import SoulHoundsOp
        return SoulHoundsOp(ctx, config)
    if game_id == GAME_MACH25:
        from .mach25 import Mach25Op
        return Mach25Op(ctx, config)
    if game_id == GAME_BIZARRE_BRIGADE:
        from .bizarre_brigade import BizarreBrigadeOp
        return BizarreBrigadeOp(ctx, config)
    raise ValueError(f'未知小游戏 id: {game_id}')