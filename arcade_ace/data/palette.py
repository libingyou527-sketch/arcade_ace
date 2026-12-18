"""视觉阈值与布局常量集中表（纯数据，无第三方依赖）。

HSV 采用 OpenCV 约定：H ∈ [0, 179]，S ∈ [0, 255]，V ∈ [0, 255]。
所有数值均为「初始经验阈值」，实际效果以游戏内画面为准；
调试时可配合插件配置 `debug_save_frames` 保存首帧，按 docs/校准指南.md 微调本文件。

区间写法：((h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi))。
"""

from __future__ import annotations

HSV = tuple[tuple[int, int, int], tuple[int, int, int]]


# ============================================================ 通用
# 判定单元格「被某物占据」的非背景像素占比阈值
OCCUPIED_FRACTION = 0.22

# ============================================================ 蛇对蛇
# 棋盘底色：青蓝色高饱和高亮
SNAKE_BOARD_HSV: HSV = ((80, 80, 110), (105, 255, 255))
# 棋盘最小面积占整屏比例（低于此值视为误检）
SNAKE_BOARD_MIN_AREA_RATIO = 0.06

# 单元格分类规则（按顺序匹配，先匹配到的生效；后两条为兜底）：(类别, HSV 区间)
# 类别：EMPTY / FOOD / POWER / PLAYER / SOLID
SNAKE_CELL_RULES: tuple[tuple[str, HSV], ...] = (
    # 魔豆：金黄/橙黄
    ('FOOD', ((15, 130, 150), (38, 255, 255))),
    # 钻石：青白高亮（比棋盘底色更亮更低饱和）
    ('FOOD', ((80, 0, 225), (105, 110, 255))),
    # 加速方块：亮绿
    ('POWER', ((40, 110, 140), (78, 255, 255))),
    # 无敌/炸弹/特殊道具：彩虹紫/粉/高饱和非棋盘色
    ('POWER', ((135, 100, 160), (170, 255, 255))),
    # 棋盘底色
    ('EMPTY', SNAKE_BOARD_HSV),
)
# 其余被占据的像素：若是「玩家蛇颜色标签」→ PLAYER，否则 SOLID（其他蛇/刺球/砖块/石头）

# 蛇身颜色标签量化：按 Hue 每 12 度为一段，便于做运动标定
SNAKE_HUE_BUCKET = 12


# ============================================================ 噬魂犬3
# 背景：深紫/深蓝，明度低
HOUNDS_BG_HSV: HSV = ((110, 40, 0), (165, 255, 120))
# 默认网格（自动检测失败时使用；可在校准中调整）
HOUNDS_DEFAULT_COLS = 9
HOUNDS_DEFAULT_ROWS = 9
# 棋盘在画面中的归一化 ROI (x1, y1, x2, y2)：中央偏左的方形游戏区（右侧为 HUD 栏）
HOUNDS_BOARD_ROI = (0.20, 0.13, 0.68, 1.00)
# 单个方块连通域面积占整屏比例下限（用于估计格距）
HOUNDS_BLOB_MIN_AREA_RATIO = 0.0015
# 格距与 ROI 估算的最大偏差（超过则放弃细化，直接用 ROI 均分）
HOUNDS_PITCH_MAX_RATIO = 0.25

# 方块/道具分类规则：(类别, HSV 区间)；类别：
# BLOCK_RED / BLOCK_WHITE / BLOCK_BLUE / BLOCK_PURPLE / SPARTAN / HARD / POMEGRANATE / DOG / OTHER
HOUNDS_CELL_RULES: tuple[tuple[str, HSV], ...] = (
    # 艳色石榴 / 红块：红粉高饱和
    ('RED', ((0, 130, 150), (8, 255, 255))),
    ('RED', ((168, 130, 150), (179, 255, 255))),
    # 蓝块
    ('BLUE', ((95, 110, 150), (125, 255, 255))),
    # 白块（低饱和高亮）
    ('WHITE', ((0, 0, 195), (179, 70, 255))),
    # 紫块（高亮紫）
    ('PURPLE', ((126, 90, 165), (160, 255, 255))),
    # 斯巴达块：棕金
    ('SPARTAN', ((18, 90, 110), (40, 255, 235))),
)
# 单元格「非背景占比」分档
HOUNDS_FULL_TILE_FRACTION = 0.62   # 占比高于此值 → 完整方块
HOUNDS_PARTIAL_MIN_FRACTION = 0.10 # 低于 OCCUPIED_FRACTION 则视为 EMPTY

# 噬魂犬特征：白身 + 红耳（同一格内同时存在高占比白与红）
HOUNDS_DOG_WHITE_MIN = 0.18
HOUNDS_DOG_RED_MIN = 0.04

# 激光检测（纵深关卡）：竖直亮线颜色（浅紫白/亮红），左右扫描
HOUNDS_LASER_HSV: HSV = ((140, 0, 215), (179, 90, 255))
HOUNDS_LASER_COL_FRACTION = 0.55


# ============================================================ 25马赫
# 紫色尖锥（两段紫）
MACH25_CONE_HSV: tuple[HSV, ...] = (
    ((118, 110, 55), (136, 255, 150)),
    ((136, 110, 115), (158, 255, 255)),
)
# 时钟：白/浅青高亮圆盘
MACH25_CLOCK_HSV: HSV = ((80, 0, 205), (110, 90, 255))
# 加速道具：黄绿闪电/电池
MACH25_BOOST_HSV: HSV = ((32, 130, 160), (58, 255, 255))
# 减速道具：粉紫
MACH25_SLOW_HSV: HSV = ((158, 110, 160), (179, 255, 255))

# 道路透视模型（归一化到实际画面宽高）
MACH25_ROAD: dict[str, float] = {
    'y_horizon': 0.30,      # 灭点 y
    'y_bottom': 0.92,       # 车所在位置参考 y
    'bottom_half': 0.36,    # y_bottom 处道路半宽 / 画面宽
    'top_half': 0.06,       # y_horizon 处道路半宽 / 画面宽
}
MACH25_SCAN_Y_TOP = 0.34    # 只扫描 y 在此之上的画面（0.34 ~ 0.90）
MACH25_SCAN_Y_BOTTOM = 0.90
MACH25_MIN_BLOB_AREA = 60   # 1080p 下的最小尖锥连通域面积（会按分辨率缩放）
MACH25_HAZARD_LANE_TOLERANCE = 0.75
MACH25_STEER_COOLDOWN_S = 0.10
MACH25_THREAT_SAFE = 0.55   # 当前车道最近障碍 y 低于此值判定为「还远」
MACH25_SWITCH_MARGIN = 0.12 # 候选车道得分需高于当前车道此值才转向（防抖）
MACH25_HUD_OCR_INTERVAL_S = 1.0

# ============================================================ 怪奇旅伴
BRIGADE_ARENA_ROI = (0.06, 0.14, 0.94, 0.96)  # (x1, y1, x2, y2) 归一化
BRIGADE_PLAYER_CENTER = (0.5, 0.58)           # 相机跟随下玩家近似屏幕位置
BRIGADE_BLOB_MIN_AREA = 40                    # 归一化前的最小斑块面积（1080p 像素）
BRIGADE_BLOB_MAX_AREA = 60000
BRIGADE_BG_DISTANCE = 42                      # 与背景色（地面）RGB 欧氏距离超过此值算前景
BRIGADE_THREAT_RADIUS = 0.42                  # 归一化距离，超出则不参与威胁计算
BRIGADE_PICKUP_RADIUS = 0.45
BRIGADE_DIRECTION_HYSTERESIS = 0.15           # 方向切换迟滞
BRIGADE_SHOP_OCR_INTERVAL_S = 0.6