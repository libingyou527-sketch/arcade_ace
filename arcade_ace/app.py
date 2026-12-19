"""电玩店街机大师应用状态机。

流程：
开始（生成队列 / 可选当日完成跳过）
  → 进入电玩店（Transport → 交互 → 街机模式 → 选游戏 → 选择 → 开始游戏）
  → 游玩一局（按游戏 id 创建对应实时 Operation，tick 循环内响应停止/暂停）
  → 离开对局（结算/返回 → 回到电玩店主菜单）
  → 选择下一款（继续同游戏剩余局数 / 下一款游戏 / 全部完成 / 应用总时长到）
  → 返回大世界并结束
"""

from __future__ import annotations

import time
from typing import Any, ClassVar

from one_dragon.base.operation.application import application_const
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.application.zzz_application import ZApplication
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.back_to_normal_world import BackToNormalWorld

from . import const
from .config import ArcadeAceConfig
from .data import games as game_data
from .games.base import GameResult, create_game_op
from .lobby.enter_arcade_game import EnterArcadeGameOperation
from .lobby.leave_round import LeaveRoundOperation
from .run_record import ArcadeAceRunRecord
from .screens import ensure_screens


class ArcadeAceApp(ZApplication):
    """电玩店街机大师应用。"""

    STATUS_QUEUE_READY: ClassVar[str] = '任务队列已生成'
    STATUS_ENTERED: ClassVar[str] = '已进入游戏'
    STATUS_ROUND_DONE: ClassVar[str] = '一局结束'
    STATUS_LEFT_OK: ClassVar[str] = '已离开对局'
    STATUS_CONTINUE_SAME: ClassVar[str] = '继续当前游戏'
    STATUS_NEXT_GAME: ClassVar[str] = '切换下一款游戏'
    STATUS_ALL_DONE: ClassVar[str] = '全部完成'
    STATUS_SKIPPED_GAME: ClassVar[str] = '跳过该游戏'

    def __init__(self, ctx: ZContext, config: ArcadeAceConfig | None = None,
                 run_record: ArcadeAceRunRecord | None = None) -> None:
        super().__init__(
            ctx=ctx,
            app_id=const.APP_ID,
            op_name=const.APP_NAME,
            run_record=run_record,
        )
        self.config: ArcadeAceConfig = config or ArcadeAceConfig(
            instance_idx=self.ctx.current_instance_idx,
            group_id=application_const.DEFAULT_GROUP_ID,
        )
        self.run_record: ArcadeAceRunRecord | None
        ensure_screens(self.ctx.screen_loader)

        self._queue: list[str] = []
        self._remaining: dict[str, int] = {}
        self._active_game: str = ''
        self._need_transport: bool = True
        self._in_arcade: bool = False
        self._force_finish: bool = False
        self._app_started_at: float = 0.0
        self._total_rounds: int = 0
        self._success_rounds: int = 0
        self._last_result: GameResult | None = None

    # ------------------------------------------------------------ 节点
    @operation_node(name='开始', is_start_node=True)
    def start_node(self) -> OperationRoundResult:
        self._app_started_at = time.time()
        self._force_finish = False
        self._need_transport = True
        self._in_arcade = False
        self._total_rounds = 0
        self._success_rounds = 0
        self._last_result = None

        if self.run_record is not None:
            try:
                self.run_record.check_and_update_status()
            except Exception:
                log.error('检查运行记录失败', exc_info=True)
            if bool(self.config.skip_if_done_today) and self.run_record.is_done:
                log.info('电玩店街机大师：今日已完成，跳过本次运行')
                return self.round_success('今日已完成')

        rounds = max(1, int(self.config.rounds_per_game))
        queue: list[str] = []
        remaining: dict[str, int] = {}
        for gid in game_data.ordered_game_ids():
            meta = game_data.game_meta(gid)
            if bool(getattr(self.config, meta.enable_prop, False)):
                queue.append(gid)
                remaining[gid] = rounds
        if not queue:
            return self.round_fail('未启用任何小游戏')
        # 轮换顺序固定按配置顺序：按「上次游玩时间」重排会让从没玩过的游戏（at=0）永远排最前，
# 真机表现就是「一启动先打怪奇旅伴」——用户明确不要这种排序，这里只记录、不改顺序。
        self._queue = queue
        self._remaining = remaining
        self._active_game = queue[0]
        self._log_last_played(queue)
        log.info('电玩店街机大师：任务队列 %s，每款 %d 局', queue, rounds)
        # 0.3.7 D：明确计时口径——max_total_seconds 是「本次应用运行的全局上限」（从启动起跨全部游戏累计），
        # 不是单局上限（单局的时长限制走各游戏的 *_max_round_seconds）；0 表示不限。
        max_total = int(getattr(self.config, 'max_total_seconds', 0) or 0)
        log.info('电玩店街机大师：全局计时上限 %ds（启动起跨全部游戏累计 / 单局不计；0=不限）', max_total)
        return self.round_success(self.STATUS_QUEUE_READY)

    def _log_last_played(self, queue: list[str]) -> None:
        """仅用于日志：告诉用户每款上次玩是什么时候，方便判断为什么先打这款。"""
        if self.run_record is None:
            return
        try:
            raw: Any = self.run_record.get('records', {})
        except Exception:
            return
        records: dict[str, Any] = raw if isinstance(raw, dict) else {}
        now = int(time.time())

        def last_at(gid: str) -> int:
            entry = records.get(gid)
            if isinstance(entry, dict):
                try:
                    return int(entry.get('at', 0) or 0)
                except (TypeError, ValueError):
                    return 0
            return 0

        detail = '，'.join(
            f'{game_data.game_meta(g).name}='
            + ('未玩过' if last_at(g) <= 0 else f'{max(0, (now - last_at(g)) // 60)} 分钟前')
            for g in queue
        )
        log.info('电玩店街机大师：上次游玩 → %s（顺序按配置，不按时间重排）', detail)

    @node_from(from_name='开始', status=STATUS_QUEUE_READY)
    @node_from(from_name='选择下一款', status=STATUS_CONTINUE_SAME)
    @node_from(from_name='选择下一款', status=STATUS_NEXT_GAME)
    @operation_node(name='进入电玩店')
    def goto_arcade(self) -> OperationRoundResult:
        meta = game_data.game_meta(self._active_game)
        log.info('进入电玩店：目标=%s（%s），需要传送=%s', meta.name, self._active_game, self._need_transport)
        op = EnterArcadeGameOperation(
            self.ctx, self._active_game, need_transport=self._need_transport, config=self.config,
        )
        res = op.execute()
        if res.success:
            self._need_transport = False
            self._in_arcade = True
            return self.round_success(self.STATUS_ENTERED)
        log.warning('进入电玩店失败: %s', res.status)
        self._in_arcade = False
        return self.round_fail(f'进入电玩店失败: {res.status}')

    @node_from(from_name='进入电玩店')
    @operation_node(name='游玩一局')
    def play_round(self) -> OperationRoundResult:
        gid = self._active_game
        meta = game_data.game_meta(gid)
        log.info('开始游玩：%s（剩余 %d 局）', meta.name, self._remaining.get(gid, 0))
        op = create_game_op(gid, self.ctx, self.config)
        op_res = op.execute()
        result: GameResult = op.result
        self._last_result = result
        self._total_rounds += 1
        if result.success:
            self._success_rounds += 1
        self._remaining[gid] = max(0, self._remaining.get(gid, 0) - 1)

        best = result.best_score
        if self.run_record is not None:
            try:
                best = self.run_record.record_result(gid, score=result.last_score,
                                                     rounds=1, stop_reason=result.stop_reason)
            except Exception:
                log.error('写入运行记录失败', exc_info=True)
        log.info('本局结束：%s success=%s 分数=%d 历史最佳=%d 用时=%.1fs 原因=%s op_status=%s',
                 meta.name, result.success, result.last_score, best, result.elapsed_seconds,
                 result.stop_reason, op_res.status)
        return self.round_success(self.STATUS_ROUND_DONE)

    @node_from(from_name='游玩一局')
    @operation_node(name='离开对局')
    def leave_round(self) -> OperationRoundResult:
        op = LeaveRoundOperation(self.ctx)
        res = op.execute()
        if res.success:
            log.info('已离开对局回到电玩店主菜单')
            self._in_arcade = True
            return self.round_success(self.STATUS_LEFT_OK)
        log.warning('自动离开对局失败(%s)，将直接返回大世界', res.status)
        self._in_arcade = False
        self._force_finish = True
        return self.round_success('离开对局失败')

    @node_from(from_name='进入电玩店', success=False)
    @operation_node(name='处理进入失败')
    def handle_enter_failed(self) -> OperationRoundResult:
        gid = self._active_game
        meta = game_data.game_meta(gid)
        log.warning('无法进入 %s，跳过该游戏剩余局数', meta.name)
        self._remaining[gid] = 0
        self._in_arcade = False
        self._need_transport = True
        return self.round_success(self.STATUS_SKIPPED_GAME)

    @node_from(from_name='离开对局')
    @node_from(from_name='处理进入失败')
    @operation_node(name='选择下一款')
    def decide_next(self) -> OperationRoundResult:
        # 1) 强制结束（离开对局失败）
        if self._force_finish:
            return self.round_success(self.STATUS_ALL_DONE)
        # 2) 应用总时长上限
        max_total = int(self.config.max_total_seconds)
        if max_total > 0 and (time.time() - self._app_started_at) >= max_total:
            log.info('电玩店街机大师：达到应用总时长上限 %ds，结束本次运行', max_total)
            return self.round_success(self.STATUS_ALL_DONE)
        # 3) 当前游戏还有剩余局数
        if self._remaining.get(self._active_game, 0) > 0:
            return self.round_success(self.STATUS_CONTINUE_SAME)
        # 4) 按队列顺序找下一款还有剩余局数的游戏
        for gid in self._queue:
            if self._remaining.get(gid, 0) > 0:
                self._active_game = gid
                # 只有确认位于电玩店菜单内才免传送；否则重新传送到电玩店
                self._need_transport = not self._in_arcade
                return self.round_success(self.STATUS_NEXT_GAME)
        return self.round_success(self.STATUS_ALL_DONE)

    @node_from(from_name='选择下一款', status=STATUS_ALL_DONE)
    @operation_node(name='返回大世界并结束')
    def back_to_world(self) -> OperationRoundResult:
        try:
            BackToNormalWorld(self.ctx).execute()
        except Exception:
            log.error('返回大世界失败', exc_info=True)
        log.info('电玩店街机大师：本次运行结束，共 %d 局（成功 %d 局）', self._total_rounds, self._success_rounds)
        return self.round_success('电玩店街机大师运行结束')