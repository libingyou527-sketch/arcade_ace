"""游戏操作层公共基类与工具：GameResult、tick 基类、OCR/数字解析辅助。

注意：本模块依赖主程序（one_dragon / zzz_od）与 cv2，仅由插件运行时导入；
纯算法单测不导入本模块。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.utils.log_utils import log
from zzz_od.operation.zzz_operation import ZOperation

from ..core.frame_reader import FrameReader
from ..core.input_driver import InputDriver
from .score_parse import parse_score_text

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


def rel_roi(screen: MatLike, rel: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    """把相对坐标 ROI (x1, y1, x2, y2 ∈ [0,1]) 换算成该帧上的像素 ROI。"""
    try:
        h, w = screen.shape[:2]
    except Exception:
        return (0, 0, 0, 0)
    x1, y1, x2, y2 = rel
    return (int(w * x1), int(h * y1), int(w * x2), int(h * y2))


def _thumb_sig(crop: MatLike) -> Any:
    """画面指纹：缩到 48×27 的灰度小图，用来判断「这一帧和上次 OCR 时是不是同一张脸」。"""
    try:
        small = cv2.resize(crop, (48, 27), interpolation=cv2.INTER_AREA)
        if small.ndim == 3:
            small = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
        return small.astype(np.int16)
    except Exception:
        return None


class RoiOcr:
    """ROI 优先的 OCR 节流器：画面指纹缓存 + 调用耗时统计。

    为什么：整屏 1920×1080 走 PaddleOCR（检测 + 识别）单次可达数百毫秒，在主循环里同步调用会把
    0.02s 的决策节拍直接卡住（日志里噬魂犬出现过 1.3s 的断档）；而结算/提示文字永远在画面中部的
    面板里，裁 ROI 后送入 OCR 的面积小 5~10 倍、检测框也少得多。画面没变（指纹差 ≤ change_tol）
    且没过 ttl 时直接复用上一次结果，避免盯着同一张静止画面反复跑 OCR。
    """

    def __init__(self, name: str, change_tol: float = 1.5, ttl: float = 2.5) -> None:
        self.name: str = name
        self.change_tol: float = float(change_tol)
        self.ttl: float = float(ttl)
        self.calls: int = 0
        self.hits: int = 0
        self.last_ms: float = 0.0
        self.ema_ms: float = 0.0
        self._roi: tuple[int, int, int, int] | None = None
        self._sig: Any = None
        self._words: list[tuple[str, float, float]] = []
        self._at: float = -1e18

    def words(self, ctx: ZContext, screen: MatLike | None,
              roi: tuple[int, int, int, int] | None = None,
              now: float | None = None, cache: bool = True) -> list[tuple[str, float, float]]:
        """OCR 一帧（可带像素 ROI）；相同 ROI 画面未变且未过期时直接返回缓存结果。"""
        if screen is None or getattr(screen, 'size', 0) == 0:
            return []
        now = time.monotonic() if now is None else float(now)
        try:
            crop = screen if roi is None else screen[max(0, roi[1]):max(0, roi[3]), max(0, roi[0]):max(0, roi[2])]
        except Exception:
            crop = screen
        sig = _thumb_sig(crop) if crop is not None and getattr(crop, 'size', 0) > 0 else None
        if (cache and sig is not None and self._sig is not None and self._roi == roi
                and 0 <= (now - self._at) <= self.ttl):
            try:
                diff = float(np.mean(np.abs(sig - self._sig)))
            except Exception:
                diff = 1e9
            if diff <= self.change_tol:
                self.hits += 1
                self._at = now
                return list(self._words)
        t0 = time.monotonic()
        words = ocr_words_with_pos(ctx, screen, roi=roi)
        ms = (time.monotonic() - t0) * 1000.0
        self.calls += 1
        self.last_ms = ms
        self.ema_ms = ms if self.ema_ms <= 0 else (self.ema_ms * 0.7 + ms * 0.3)
        if sig is not None and words:
            self._sig = sig
            self._roi = roi
            self._words = list(words)
            self._at = now
        else:
            # 空结果不进缓存：PaddleOCR 偶发漏检/漏识别，一旦把「空」缓存住又反复命中，
            # 静止的提示文字（如「点击空白处继续」）就会被永久跳过。宁可下次重跑。
            self._sig = None
            self._roi = None
            self._words = []
            self._at = -1e18
        return words

    def stat(self) -> str:
        return f'OCR[{self.name}] {self.ema_ms:.0f}ms 调用{self.calls} 命中缓存{self.hits}'


# ------------------------------------------------------------ tick 基类
class BaseArcadeGameOp(ZOperation):
    """四款实时小游戏操作的公共基类：一 tick = 一次节点执行。"""

    def __init__(self, ctx: ZContext, config: Any, game_id: str, op_name: str,
                 tick_interval: float, max_round_seconds: float) -> None:
        super().__init__(ctx=ctx, node_max_retry_times=3, op_name=op_name, need_check_game_win=False)
        self.config: Any = config
        self.game_id: str = game_id
        self.tick_interval: float = max(0.004, float(tick_interval))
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

    def hold_dir(self, direction_name: str) -> bool:
        """0.3.9 M7：按住方向键不松（key_down），直到 release_dir / release_all / finish。

        真机验证：25马赫小车移动必须长按 a/d，单点几乎不动。返回是否成功按下。
        """
        key = self.key_map().get(direction_name)
        if not key:
            return False
        self.driver.key_down(key)
        return self.driver.is_down(key)

    def release_dir(self, direction_name: str) -> None:
        """0.3.9 M7：松开 hold_dir 按住的方向键（key_up）。"""
        key = self.key_map().get(direction_name)
        if key:
            self.driver.key_up(key)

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