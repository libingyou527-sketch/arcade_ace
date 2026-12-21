"""进入电玩店并开始指定小游戏的 Operation（基于当前页面的最短路径导航）。

旧流程假设每次进入都从大世界开始，并且退出对局后只要 OCR 到游戏名就当成「游戏选择页」，
结果退出后停在游戏准备页（仍显示上一款游戏名）时反复点「下一个游戏」无效，只能退回地图重进。

新流程：
1. 启动即识别当前页面：已在电玩店任意菜单页 → 跳过传送；仍在上一局/结算页 → 先退出；
2. 之后每一步都重新识别页面并执行该页面的最小动作：
   电玩店入口(单人模式) → 模式列表(街机模式) → 游戏选择页(切换到目标游戏 → 选择)
   → 游戏准备页(同游戏直接开始；其他游戏按 ESC 回轮播页重选)；
3. 25 马赫是三段式：准备页点「开始游戏」→ 进游戏后的选车页（「按[J]键继续」）→ 按 J 并用
   左上角倒计时校验；哪辆能开出比赛就把哪辆记进「已解锁」账本（OCR 读不到锁定说明也不影响）。
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from one_dragon.base.geometry.point import Point
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log
from zzz_od.operation.transport import Transport
from zzz_od.operation.wait_normal_world import WaitNormalWorld
from zzz_od.operation.zzz_operation import ZOperation

from .. import const
from ..core.input_driver import DEFAULT_ESC_PRESS_TIME, press_key_sustained
from ..data import games as game_data
from ..data import palette
from ..games.base import find_word_pos, ocr_words_with_pos
from ..screens import ensure_screens
from .leave_round import LeaveRoundOperation
from .page_detect import (
    ARCADE_MENU_PAGES,
    PAGE_ARCADE_ENTRANCE,
    PAGE_GAME_DETAIL,
    PAGE_GAME_SELECT,
    PAGE_MODE_LIST,
    PAGE_NAMES,
    PAGE_UNKNOWN,
    PageInfo,
    classify_arcade_page,
    is_locked_vehicle_texts,
    is_page_change,
)

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext

# 对局内/结算画面常见关键字：启动时若识别到这些字，先退出对局再导航
_ROUND_SCREEN_HINTS: tuple[str, ...] = (
    '本局成绩', '本次成绩', '本次分数', '本局分数', '任意键继续', '点击空白处继续',
    '点击空白处', '再次挑战', '点击返回', '返回大世界', '暂离', '离开对局', 'ESC 返回',
    'SCORE', 'HIGH SCORE', 'LENGTH', 'DEPTH', 'ENERGY', '剩余时间', '继续游戏', '退出游戏',
)

# 25 马赫车辆解锁账本：车名 → 是否可开局。靠「按 J 后是否出现比赛倒计时」行为验证写账，
# 只在本进程内有效（OCR 读锁定说明不可靠，这是唯一骗不过去的判据）。
_VEHICLE_LOCKED: dict[str, bool] = {}
# 0.3.8 M4：按 J 后等待比赛 HUD 的最长时间（录屏实测 按 J → HUD 出现 ≈4.5s，旧值 2.4s 必然误判未解锁）；
# 首次遍历 5 辆建账本的总时间上限 25s。
_MACH25_CONFIRM_WAIT_S = 7.0
_MACH25_PROBE_TOTAL_S = 25.0
_MACH25_PROBE_MAX_VEHICLES = 5

# 0.3.9 修复（12-21 14:11 真机局）：慢机/加载慢时点击后 1s 内还停在旧页面（过渡帧），旧代码固定
# sleep 1.1/1.5s 后把这帧当成新页面 → 重复点「选择」/把已开始的加载判失败/连点轮播乱转。改为
# 「点一下 → 轮询等到 (page, game_id) 真的变化再动作」，超时才重试；导航总时限放宽到能等一次加载。
NAV_CLICK_CHANGE_TIMEOUT_S = 6.0    # 点击「单人模式/街机模式/选择/开始游戏」后等页面变化的上限
NAV_ROTATE_CHANGE_TIMEOUT_S = 3.5   # 点「下一个游戏」后等轮播换游戏的上限
NAV_POLL_S = 0.35                   # 轮询间隔
NAV_DEADLINE_S = 42.0               # 单次导航总时限（旧 26s 时噬魂犬3 刚好卡在加载中判超时）


class EnterArcadeGameOperation(ZOperation):
    """进入电玩店并开始一局指定小游戏。"""

    def __init__(self, ctx: ZContext, target_game_id: str, need_transport: bool = True,
                 config: Any = None) -> None:
        meta = game_data.game_meta(target_game_id)
        super().__init__(
            ctx=ctx,
            node_max_retry_times=const.LOBBY_MAX_RETRY,
            op_name=f'进入电玩店-{meta.name}',
            need_check_game_win=False,
        )
        self.target_game_id: str = target_game_id
        self.target_name: str = meta.name
        self.need_transport: bool = bool(need_transport)
        self.config: Any = config
        self._last_page: str = ''
        self._start_tries: int = 0
        self._vehicle_switch_done: bool = False
        ensure_screens(ctx.screen_loader)

    # ------------------------------------------------------------ 节点
    @operation_node(name='前往电玩店', is_start_node=True)
    def goto_arcade(self) -> OperationRoundResult:
        screen = self.screenshot()
        info = self._detect_page(screen)
        if info.page in ARCADE_MENU_PAGES:
            log.info('进入电玩店：检测到当前页面=%s，已在电玩店菜单内，跳过传送',
                     PAGE_NAMES.get(info.page, info.page))
            self._last_page = info.page
            return self.round_success(f'已在电玩店({PAGE_NAMES.get(info.page, info.page)})')

        words = ocr_words_with_pos(self.ctx, screen) if screen is not None else []
        if screen is None or self._looks_like_round_screen(words):
            log.info('进入电玩店：检测到仍在小游戏/结算画面，先退出到电玩店主菜单')
            LeaveRoundOperation(self.ctx).execute()
            info2 = self._detect_page(self.screenshot())
            if info2.page in ARCADE_MENU_PAGES:
                self._last_page = info2.page
                return self.round_success(f'已在电玩店({PAGE_NAMES.get(info2.page, info2.page)})')

        # 不在电玩店菜单内：走原有传送+进店流程（无论 need_transport 标记如何都以实测页面为准）
        log.info('进入电玩店：当前不在电玩店菜单（need_transport=%s），传送到六分街电玩店',
                 self.need_transport)
        op = Transport(self.ctx, '六分街', '电玩店')
        res = op.execute()
        if not res.success:
            return self.round_retry('传送到电玩店失败', wait=1.0)
        wait_op = WaitNormalWorld(self.ctx)
        wait_op.execute()
        self.ctx.controller.move_w(press=True, press_time=const.ARCADE_WALK_SECONDS, release=True)
        time.sleep(1.0)
        self.ctx.controller.interact(press=True, press_time=0.2, release=True)
        time.sleep(1.5)
        return self.round_success('已到达电玩店')

    @node_from(from_name='前往电玩店')
    @operation_node(name='识别页面并导航', node_max_retry_times=const.LOBBY_MAX_RETRY)
    def navigate(self) -> OperationRoundResult:
        deadline = time.time() + NAV_DEADLINE_S
        rotate_tries = 0
        esc_tries = 0
        unknown_tries = 0
        last_page = self._last_page

        while time.time() < deadline:
            screen = self.screenshot()
            if screen is None:
                time.sleep(0.3)
                continue
            info = self._detect_page(screen)
            if info.page != last_page:
                log.info('页面识别：%s（游戏=%s，开始按钮=%s，选择按钮=%s，车辆锁定=%s，依据=%s）',
                         PAGE_NAMES.get(info.page, info.page), info.game_name or '-',
                         info.has_start_button, info.has_select_button,
                         info.locked_vehicle, info.reason)
                last_page = info.page

            if info.page == PAGE_ARCADE_ENTRANCE:
                if not self._click_by_keywords(screen, ('单人模式', '单人'), fallback=None):
                    time.sleep(0.5)
                    continue
                log.info('导航：电玩店入口 → 点击「单人模式」')
                self._wait_page_change(info, NAV_CLICK_CHANGE_TIMEOUT_S)
                continue

            if info.page == PAGE_MODE_LIST:
                words = self._words_in_area(screen, const.AREA_MODE_LIST)
                hit = find_word_pos(words, ('街机模式', '街机'))
                if hit is None:
                    full = ocr_words_with_pos(self.ctx, screen)
                    hit = find_word_pos(full, ('街机模式',))
                if hit is not None:
                    self._click(hit[1], hit[2])
                    log.info('导航：模式列表 → 点击「%s」', hit[0])
                    self._wait_page_change(info, NAV_CLICK_CHANGE_TIMEOUT_S)
                else:
                    log.warning('导航：模式列表页未识别到街机模式，等待重试')
                    time.sleep(0.5)
                continue

            if info.page == PAGE_GAME_SELECT:
                if info.game_id == self.target_game_id:
                    words = self._words_in_area(screen, const.AREA_SELECT)
                    hit = find_word_pos(words, ('选择',))
                    if hit is not None:
                        self._click(hit[1], hit[2])
                    else:
                        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_SELECT)
                        if area is None:
                            return self.round_fail('未找到选择按钮区域定义')
                        self._click(area.center.x, area.center.y)
                    log.info('导航：游戏选择页 → 已选中「%s」，点击「选择」', self.target_name)
                    if self._wait_page_change(info, NAV_CLICK_CHANGE_TIMEOUT_S) is None:
                        log.warning('导航：点击「选择」后 %.1fs 内页面未变化（可能在加载），重新识别后再试',
                                    NAV_CLICK_CHANGE_TIMEOUT_S)
                    continue

                rotate_tries += 1
                if rotate_tries > len(game_data.ordered_game_ids()) + 3:
                    return self.round_fail(f'切换游戏次数过多，当前显示: {info.game_name or "未知"}')
                next_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_NEXT_GAME)
                if next_area is None:
                    return self.round_fail('未找到下一个游戏区域定义')
                self._click(next_area.center.x, next_area.center.y)
                log.info('导航：游戏选择页 → 当前「%s」，点下一个游戏（第 %d 次）',
                         info.game_name or '未知', rotate_tries)
                if self._wait_page_change(info, NAV_ROTATE_CHANGE_TIMEOUT_S) is None:
                    log.warning('导航：点下一个游戏后 %.1fs 内轮播未变化，重新识别后再试',
                                NAV_ROTATE_CHANGE_TIMEOUT_S)
                continue

            if info.page == PAGE_GAME_DETAIL:
                if info.game_id != self.target_game_id:
                    esc_tries += 1
                    if esc_tries > 3:
                        return self.round_fail(
                            f'无法离开其他游戏准备页: {info.game_name or "未知"}')
                    log.info('导航：准备页显示其他游戏「%s」，按 ESC 返回游戏选择页',
                             info.game_name or '未知')
                    press_key_sustained(self.ctx.controller, 'esc', DEFAULT_ESC_PRESS_TIME)
                    time.sleep(1.0)
                    continue

                # 目标游戏准备页：25 马赫是三段式（准备页点开始 → 选车页 → 按 J 校验倒计时）
                if self.target_game_id == const.GAME_MACH25:
                    if self._mach25_start():
                        return self.round_success(f'已开始游戏: {self.target_name}')
                    self._start_tries += 1
                    if self._start_tries > 3:
                        return self.round_fail('25马赫：点开始游戏/按 J 后仍未出现比赛倒计时（车辆可能都未解锁）')
                    log.warning('导航：25马赫仍未进入比赛，重新识别页面后重试（第 %d 次）', self._start_tries)
                    time.sleep(0.8)
                    continue

                started = self._click_start_and_verify(info)
                if started:
                    return self.round_success(f'已开始游戏: {self.target_name}')
                self._start_tries += 1
                if self._start_tries > 4:
                    return self.round_fail('多次点击开始游戏仍未进入对局（25马赫车辆可能仍未解锁）')
                log.warning('导航：点击开始后仍停留在准备页，继续切换车辆/重试（第 %d 次）',
                            self._start_tries)
                if self.target_game_id == const.GAME_MACH25:
                    # 仍停在选车页：无论 OCR 是否读出锁定说明，都右切一辆再试（未解锁车辆无法开始）
                    self._tap_vehicle_key()
                time.sleep(0.7)
                continue

            if info.page == PAGE_UNKNOWN:
                unknown_tries += 1
                # 25马赫选车页既没有模式列表也没有「开始游戏」，很容易被判成未知页：
                # 只要能读到「按[J]键继续」就直接进选车校验，别在这里空等到超时
                if self.target_game_id == const.GAME_MACH25 and self._mach25_select_hint():
                    if self._mach25_probe_vehicles():
                        return self.round_success(f'已开始游戏: {self.target_name}')
                    self._start_tries += 1
                    if self._start_tries > 3:
                        return self.round_fail('25马赫：选车页连试多辆都无法开始（车辆可能都未解锁）')
                    time.sleep(0.8)
                    continue
                if self._click_dialog_confirm(screen):
                    time.sleep(0.8)
                    continue
                if unknown_tries > 20:
                    return self.round_fail('页面识别持续未知，无法到达目标游戏')
                time.sleep(0.45)
                continue

        return self.round_fail(f'页面导航超时，最后页面={PAGE_NAMES.get(last_page, last_page)}')

    # ------------------------------------------------------------ 页面识别
    def _words_in_area(self, screen: Any, area_name: str) -> list[tuple[str, float, float]]:
        if screen is None:
            return []
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, area_name)
        if area is None:
            return []
        roi = (area.rect.x1, area.rect.y1, area.rect.x2, area.rect.y2)
        return ocr_words_with_pos(self.ctx, screen, roi)

    def _words_text(self, screen: Any, area_name: str) -> str:
        return ' '.join(t for t, _, _ in self._words_in_area(screen, area_name)).strip()

    @staticmethod
    def _looks_like_round_screen(words: list[tuple[str, float, float]]) -> bool:
        joined = '|'.join(t for t, _, _ in words)
        return any(k in joined for k in _ROUND_SCREEN_HINTS)

    def _detect_page(self, screen: Any) -> PageInfo:
        if screen is None:
            return PageInfo(page=PAGE_UNKNOWN, reason='no_screen')
        full_words = ocr_words_with_pos(self.ctx, screen)
        full_texts = [t for t, _, _ in full_words]
        name_text = self._words_text(screen, const.AREA_GAME_NAME)
        mode_text = self._words_text(screen, const.AREA_MODE_LIST)
        start_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_START_GAME)
        select_area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_SELECT)
        start_text = self._words_text(screen, const.AREA_START_GAME)
        same_rect = (
            start_area is not None and select_area is not None
            and (start_area.rect.x1, start_area.rect.y1, start_area.rect.x2, start_area.rect.y2)
            == (select_area.rect.x1, select_area.rect.y1, select_area.rect.x2, select_area.rect.y2)
        )
        select_text = start_text if same_rect else self._words_text(screen, const.AREA_SELECT)
        bottom_text = f'{start_text} {select_text}'.strip()
        return classify_arcade_page(
            full_texts,
            game_name_text=name_text,
            mode_list_text=mode_text,
            bottom_button_text=bottom_text,
            target_game_id=self.target_game_id,
        )

    # ------------------------------------------------------------ 25 马赫选车
    def _tap_vehicle_key(self, direction: str = 'right', hold: float = 0.05) -> None:
        attr = 'key_right' if direction != 'left' else 'key_left'
        key = str(getattr(self.config, attr, 'd' if direction != 'left' else 'a') or ('d' if direction != 'left' else 'a'))
        try:
            press_key_sustained(self.ctx.controller, key, hold)
        except Exception:
            log.error('25马赫：切换车辆按键 %r 失败', key, exc_info=True)

    def _vehicle_locked_now(self) -> bool:
        screen = self.screenshot()
        if screen is None:
            return False
        words = ocr_words_with_pos(self.ctx, screen)
        return is_locked_vehicle_texts([t for t, _, _ in words])

    def _mach25_start(self) -> bool:
        """25 马赫三段式：准备页点「开始游戏」→ 选车页 → 按 J 并等倒计时确认。

        真机证据：电玩店的 25 马赫准备页是街机厅视角（左屏 MACH 25 标志、右黄横幅、
        右下「开始游戏」），**没有车辆轮播**；选车页是进入游戏后才出现的
        （「按[J]键继续」+ 右下「J 确认」）。上一版跳过点开始游戏直接按 J，等于全程空按。
        """
        if self._mach25_select_hint():
            log.info('25马赫：当前已在选车页（「按[J]键继续」），跳过准备页直接校验车辆')
        elif not self._mach25_click_start():
            return False
        elif not self._mach25_wait_select_page(5.0):
            if self._race_started_now():
                log.info('25马赫：点开始游戏后直接进入比赛')
                return True
            log.warning('25马赫：点「开始游戏」后既没看到选车页也没看到倒计时')
            return False
        return self._mach25_probe_vehicles()

    def _mach25_click_start(self) -> bool:
        screen = self.screenshot()
        if screen is None:
            return False
        hit = find_word_pos(self._words_in_area(screen, const.AREA_START_GAME), ('开始游戏', '开始'))
        if hit is None:
            hit = find_word_pos(ocr_words_with_pos(self.ctx, screen), ('开始游戏', '开始'))
        if hit is not None:
            self._click(hit[1], hit[2])
            log.info('25马赫：准备页点击「%s」(%.0f, %.0f)', hit[0], hit[1], hit[2])
            return True
        area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_START_GAME)
        if area is None:
            log.warning('25马赫：没有配置「开始游戏」区域，无法点击')
            return False
        self._click(area.center.x, area.center.y)
        log.info('25马赫：准备页未读到「开始游戏」，点区域中心 (%d, %d)',
                 int(area.center.x), int(area.center.y))
        return True

    def _mach25_select_hint(self) -> bool:
        screen = self.screenshot()
        if screen is None:
            return False
        joined = '|'.join(t for t, _, _ in ocr_words_with_pos(self.ctx, screen))
        return '键继续' in joined or ('确认' in joined and 'J' in joined)

    def _mach25_wait_select_page(self, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._mach25_select_hint():
                log.info('25马赫：已进入选车页')
                time.sleep(0.3)
                return True
            if self._race_started_now():
                return False
            time.sleep(0.45)
        return False

    # ------------------------------------------------------------ 开始游戏
    def _race_started_now(self) -> bool:
        """25 马赫「真的进比赛了吗」：顶部中央「SS'CC」倒计时 或 左上「KM/H <速度>」HUD 出现。

        选车页这两块都没有比赛 HUD（中央是 MACH 25 大 Logo，OCR 最多读出 2 位数字 "25"，
        所以倒计时只认 4 位 `SS'CC`，不再认 1~3 位数字，避免把 Logo 当倒计时）。
        """
        screen = self.screenshot()
        if screen is None:
            return False
        return self._race_hud_now(screen)

    def _race_hud_now(self, screen: Any) -> bool:
        h, w = screen.shape[:2]
        # ① 顶部中央「SS'CC」倒计时：4 位数字（前两位 00–99 秒）
        tr = palette.MACH25_HUD_TIME_ROI
        roi = (int(w * tr[0]), int(h * tr[1]), int(w * tr[2]), int(h * tr[3]))
        for text, _, _ in ocr_words_with_pos(self.ctx, screen, roi):
            digits = ''.join(ch for ch in text if ch.isdigit())
            if len(digits) == 4 and 0 <= int(digits[:2]) <= 99:
                return True
        # ② 左上「KM/H <速度>」：认 KM/H 字样或 100–700 的三位速度值
        sr = palette.MACH25_HUD_SPEED_ROI
        sroi = (int(w * sr[0]), int(h * sr[1]), int(w * sr[2]), int(h * sr[3]))
        for text, _, _ in ocr_words_with_pos(self.ctx, screen, sroi):
            if 'KM' in text.upper():
                return True
            digits = ''.join(ch for ch in text if ch.isdigit())
            if 2 <= len(digits) <= 3 and 100 <= int(digits) <= 700:
                return True
        return False

    def _mach25_probe_vehicles(self) -> bool:
        """在选车页逐辆「按 J 验证」：左上角出现倒计时才算这辆车已解锁。

        为什么不能靠 OCR 读「未解锁」：真机里锁定说明是渐隐字幕，经常整句读不到，
        读不到就被当已解锁（这正是「把未解锁车判成解锁车」的根因）。行为验证不可骗。
        """
        desired = int(getattr(self.config, 'mach25_switch_times', 0) or 0) if self.config is not None else 0
        if desired > 0 and not self._vehicle_switch_done:
            for i in range(desired):
                self._tap_vehicle_key('right' if i % 2 == 0 else 'left')
                time.sleep(0.32)
            self._vehicle_switch_done = True
            log.info('25马赫：选车页按配置切换 %d 次（选择困难症）', desired)

        limit = max(6, desired + 2)
        # 0.3.8 M4：单辆按 J 最多等 7s（视频实测 按 J→HUD ≈4.5s），首次遍历最多 5 辆、总预算 ≤25s；
        # 中途任何一次「倒计时/HUD 出现」立即进比赛；账本读不到车名不阻塞；7s 内既无倒计时也无 HUD 才判未解锁。
        budget_end = time.time() + _MACH25_PROBE_TOTAL_S
        probed = 0
        for tries in range(1, limit + 1):
            if probed >= _MACH25_PROBE_MAX_VEHICLES or time.time() >= budget_end - 1.0:
                log.warning('25马赫：车辆遍历预算用完（已试 %d 辆 / %.0fs 上限），停止继续试车',
                            probed, _MACH25_PROBE_TOTAL_S)
                break
            label = self._mach25_vehicle_label()
            if label is not None and _VEHICLE_LOCKED.get(label) and tries < limit:
                log.info('25马赫：车辆「%s」账本记录为未解锁，跳过', label)
                self._tap_vehicle_key()
                time.sleep(0.34)
                continue
            probed += 1
            remain = max(1.5, min(_MACH25_CONFIRM_WAIT_S, budget_end - time.time()))
            if self._mach25_press_confirm(timeout=remain):
                if label is not None:
                    _VEHICLE_LOCKED[label] = False
                log.info('25马赫：车辆「%s」可用，已进入比赛（第 %d 次尝试）',
                         label or '未识别名称', tries)
                return True
            if label is not None:
                _VEHICLE_LOCKED[label] = True
            log.info('25马赫：车辆「%s」按 J 后 %.1fs 内无倒计时也无 HUD → 判为未解锁，换下一辆（第 %d 次）',
                     label or '未识别名称', _MACH25_CONFIRM_WAIT_S, tries)
            if tries < limit:
                self._tap_vehicle_key()
                time.sleep(0.42)
        log.warning('25马赫：连试 %d 辆都进不了比赛（可能当前账号所有车辆均未解锁）', limit)
        return False

    def _mach25_vehicle_label(self) -> str | None:
        """尽力读出车辆名用于解锁账本；读不到就返回 None（不写账本，避免错记，且绝不阻塞流程）。

        0.3.8 M4：车名横幅在 y≈0.44–0.54（视频实测「涡喷出租车」在 0.486；下方 0.55–0.58 是车辆说明
        「有20秒额外的行驶时间」，旧 ROI 0.55–0.92 读到的是说明而不是车名）。
        """
        screen = self.screenshot()
        if screen is None:
            return None
        words = ocr_words_with_pos(self.ctx, screen)
        h = screen.shape[0]
        cand = [(t, y) for t, _, y in words
                if 0.44 * h <= y <= 0.54 * h and 2 <= len(t) <= 12
                and all('\u4e00' <= ch <= '\u9fff' for ch in t)]
        if not cand:
            return None
        cand.sort(key=lambda item: len(item[0]), reverse=True)
        return cand[0][0]

    def _mach25_press_confirm(self, timeout: float = _MACH25_CONFIRM_WAIT_S) -> bool:
        key = str(getattr(self.config, 'key_attack', 'j') or 'j')
        try:
            press_key_sustained(self.ctx.controller, key, 0.06)
        except Exception:
            log.error('25马赫：按确认键 %r 失败', key, exc_info=True)
            return False
        log.info('25马赫：选车页按确认键 %s（最多等 %.1fs 看倒计时/HUD）', key, timeout)
        started = time.time()
        deadline = started + timeout
        while time.time() < deadline:
            time.sleep(0.35)
            if self._race_started_now():
                log.info('25马赫：倒计时/HUD 出现（%.1fs），确认已进入比赛', time.time() - started)
                time.sleep(0.5)
                return True
        return False

    def _click_start_and_verify(self, info: PageInfo) -> bool:
        screen = self.screenshot()
        if screen is None:
            return False
        words = self._words_in_area(screen, const.AREA_START_GAME)
        hit = find_word_pos(words, ('开始游戏', '开始'))
        if hit is None:
            full = ocr_words_with_pos(self.ctx, screen)
            hit = find_word_pos(full, ('开始游戏', '开始'))
        if hit is not None:
            self._click(hit[1], hit[2])
        else:
            area = self.ctx.screen_loader.get_area(const.SCREEN_LOBBY, const.AREA_START_GAME)
            if area is None:
                return False
            self._click(area.center.x, area.center.y)
        log.info('导航：准备页「%s」 → 点击开始游戏', self.target_name)
        # 0.3.9 修复2（12-21 14:41 真机局）：点击开始后的 1~2 秒游戏在切场景/加载，OCR 会把准备页
        # 读成「准备页但游戏名读不到（-）」「游戏选择页」等过渡帧——首版修复据此判失败/回轮播，
        # 蛇对蛇直接进不去。现在只要「连续 2 次不再是同游戏准备页」就算已开始（未知页=加载中同样算）；
        # 只有轮询到超时仍然稳定是「同游戏准备页」才判点击未生效（返回 False 重试）。
        deadline = time.time() + NAV_CLICK_CHANGE_TIMEOUT_S
        left_detail = 0
        last: PageInfo | None = None
        while time.time() < deadline:
            time.sleep(NAV_POLL_S)
            screen = self.screenshot()
            if screen is None:
                continue
            last = self._detect_page(screen)
            if last.page == PAGE_GAME_DETAIL and last.game_id == info.game_id:
                left_detail = 0
                continue
            left_detail += 1
            if left_detail >= 2:
                log.info('导航：点击开始后已离开准备页（%s 游戏=%s），判定已开始',
                         PAGE_NAMES.get(last.page, last.page), last.game_name or '-')
                return True
        if left_detail >= 1 and last is not None:
            log.info('导航：点击开始后已离开准备页（%s），判定已开始', PAGE_NAMES.get(last.page, last.page))
            return True
        log.warning('导航：点击开始后 %.1fs 页面仍为准备页（游戏=%s，车辆锁定=%s）',
                    NAV_CLICK_CHANGE_TIMEOUT_S, info.game_name or '-', info.locked_vehicle)
        return False

    def _wait_page_change(self, before: PageInfo, timeout: float) -> PageInfo | None:
        """点击后轮询页面识别：直到 (page, game_id) 与点击前不同（加载中的未知页也算变化）或超时。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(NAV_POLL_S)
            screen = self.screenshot()
            if screen is None:
                continue
            info = self._detect_page(screen)
            if is_page_change(before, info):
                return info
        return None

    # ------------------------------------------------------------ 工具
    def _click_by_keywords(self, screen: Any, keywords: tuple[str, ...],
                           fallback: tuple[float, float] | None = None) -> bool:
        words = ocr_words_with_pos(self.ctx, screen)
        hit = find_word_pos(words, keywords)
        if hit is not None:
            self._click(hit[1], hit[2])
            return True
        if fallback is not None:
            self._click(fallback[0], fallback[1])
            return True
        return False

    def _click_dialog_confirm(self, screen: Any) -> bool:
        words = ocr_words_with_pos(self.ctx, screen)
        joined = '|'.join(t for t, _, _ in words)
        if '确认' not in joined and '确定' not in joined:
            return False
        hit = find_word_pos(words, ('确认', '确定'))
        if hit is None:
            return False
        self._click(hit[1], hit[2])
        log.info('导航：点击弹窗「%s」', hit[0])
        return True

    def _click(self, x: float, y: float) -> None:
        self.ctx.controller.click(Point(int(x), int(y)))