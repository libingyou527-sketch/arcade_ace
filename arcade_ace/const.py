"""电玩店街机大师常量定义。

本文件必须保持零第三方依赖，便于测试与打包校验脚本直接读取。
"""

APP_ID = 'arcade_ace'
APP_NAME = '电玩店街机大师'
DEFAULT_GROUP = False
NEED_NOTIFY = False
INTERNAL_APP = False

PLUGIN_VERSION = '0.3.20'
PLUGIN_AUTHOR = 'libingyou527-sketch'
PLUGIN_HOMEPAGE = 'https://github.com/libingyou527-sketch/arcade_ace'

# ---------------------------------------------------------------- 小游戏 ID
GAME_SNAKE_DUEL = 'snake_duel'
GAME_SOUL_HOUNDS = 'soul_hounds'
GAME_MACH25 = 'mach25'
GAME_BIZARRE_BRIGADE = 'bizarre_brigade'

ALL_GAME_IDS = (
    GAME_SNAKE_DUEL,
    GAME_SOUL_HOUNDS,
    GAME_MACH25,
    GAME_BIZARRE_BRIGADE,
)

# ---------------------------------------------------------------- 场景名
SCREEN_LOBBY = '街机大师-电玩店'
SCREEN_LOBBY_ID = 'arcade_ace_lobby'

# 电玩店区域名（与 screen_info/arcade_ace.yml 保持一致）
AREA_GAME_NAME = '游戏名称'
AREA_NEXT_GAME = '下一个游戏'
AREA_SELECT = '选择'
AREA_MODE_LIST = '模式列表'
AREA_START_GAME = '开始游戏'
AREA_SNAKE_CONTINUE = '蛇对蛇-点击空白处继续'
AREA_SNAKE_LOADED = '蛇对蛇-加载完成'

# ---------------------------------------------------------------- 运行期常量
# 实时循环的默认最小节拍（秒）：各游戏独立；实际帧间隔 = max(节拍, 截图+视觉+决策耗时)
TICK_SNAKE = 0.005
TICK_HOUNDS = 0.01    # 0.3.20 H29：0.02→0.01，配合后台 OCR，目标 20~25fps 消除 0.25~0.36s 断档
TICK_MACH25 = 0.005  # 0.3.10 M38-beta：不再人为 sleep 20ms，主循环按抓屏+视觉速度全力跑（目标 20fps+）
TICK_BRIGADE_BATTLE = 0.03
TICK_BRIGADE_SHOP = 0.25
TICK_LOBBY = 0.5

# 单节点最大重试次数
LOBBY_MAX_RETRY = 8

# 电玩店入口：前进时长（与主程序 ArcadeStartGame 一致）
ARCADE_WALK_SECONDS = 1.5

# 调试截图目录名（位于 plugin_data/<APP_ID>/ 下）
DEBUG_DIR_NAME = 'debug'