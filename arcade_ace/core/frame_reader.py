"""帧读取与调试截图落盘。"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike

from one_dragon.utils.log_utils import log

from ..const import APP_ID, DEBUG_DIR_NAME

if TYPE_CHECKING:
    from zzz_od.context.zzz_context import ZContext


class FrameReader:
    """从主程序控制器取帧；异常时返回 None 而不抛出。"""

    def __init__(self, ctx: ZContext) -> None:
        self.ctx: ZContext = ctx
        self.fail_count: int = 0

    def grab(self) -> MatLike | None:
        """取一帧（RGB）。失败返回 None。"""
        try:
            screen = self.ctx.controller.get_screenshot()
        except Exception:
            screen = None
        if screen is None:
            self.fail_count += 1
            return None
        self.fail_count = 0
        return screen


def save_debug_frame(ctx: ZContext, screen: MatLike | None, name: str) -> str:
    """把截图保存到 plugin_data/<APP_ID>/debug/ 下，返回文件路径（失败返回空串）。

    注意：这是运行期诊断文件，由主程序管理的插件数据目录承载，不会写入插件代码目录。
    """
    if screen is None:
        return ''
    try:
        data_dir = ctx.get_plugin_data_dir(APP_ID) / DEBUG_DIR_NAME
        data_dir.mkdir(parents=True, exist_ok=True)
        file_name = f'{name}_{int(time.time() * 1000)}.png'
        file_path = data_dir / file_name
        bgr = cv2.cvtColor(screen, cv2.COLOR_RGB2BGR)
        cv2.imwrite(str(file_path), bgr)
        log.info('调试截图已保存: %s', str(file_path))
        return str(file_path)
    except Exception:
        log.error('保存调试截图失败', exc_info=True)
        return ''