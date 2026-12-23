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
# 棋盘底色：青蓝色高饱和高亮（中心有浅色高光但色相仍在青蓝区间）
SNAKE_BOARD_HSV: HSV = ((80, 80, 110), (105, 255, 255))
# 肉眼/棋盘短暂被特效遮挡时，沿用上一次棋盘定位的最长时间（秒）
SNAKE_BOARD_CACHE_SECONDS = 0.8
# 对局中顶部计分板区域（1920×1080 基准）：深色底 + 青色数码管数字，用于区分对局与结算画面
SNAKE_HUD_ROI: tuple[int, int, int, int] = (490, 46, 1428, 123)
SNAKE_HUD_INK_RGB = ((0, 138, 145), (112, 255, 255))   # (r_lo,g_lo,b_lo),(r_hi,g_hi,b_hi)
SNAKE_HUD_DARK_RGB = ((0, 0, 0), (55, 85, 95))
SNAKE_HUD_INK_MIN_RATIO = 0.05
SNAKE_HUD_DARK_MIN_RATIO = 0.42
# 棋盘最小面积占整屏比例（低于此值视为误检）
SNAKE_BOARD_MIN_AREA_RATIO = 0.28
# 棋盘外接框的几何校验（归一化比例，按真机 1920×1080 实测：x≈0.25~0.75、y≈0.18~0.98）
SNAKE_BOARD_WIDTH_RATIO = (0.42, 0.58)   # 宽 / 屏宽
SNAKE_BOARD_HEIGHT_RATIO = (0.70, 0.88)  # 高 / 屏高
SNAKE_BOARD_ASPECT_RATIO = (1.00, 1.28)  # 宽 / 高
SNAKE_BOARD_CX_RATIO = (0.43, 0.57)      # 中心 x / 屏宽
SNAKE_BOARD_CY_RATIO = (0.48, 0.68)      # 中心 y / 屏高
# 默认真机网格（列 × 行）；配置为 0 时使用（按参考 1920×1080 画面逐条网格线计数：29 列 × 25 行）
SNAKE_DEFAULT_COLS = 29
SNAKE_DEFAULT_ROWS = 25
# 棋盘外接框（青色掩码本体即真实格区；真机实测掩码外缘已经贴合网格，不再额外内缩）
SNAKE_BOARD_CELL_INSET = 0.0
# 单元格采样框内缩比例（只取格子中央区域，避开网格线/描边）
SNAKE_CELL_MARGIN = 0.18

# 单人模式玩家蛇：橙色（实测 HSV H≈4~15, S≈210~253, V≈248~255）
SNAKE_PLAYER_HSV: HSV = ((3, 150, 170), (18, 255, 255))
# 玩家蛇 RGB 辅助门槛：排除红色敌蛇（G 很低）、黄色敌蛇/金豆（G 很高）与粉色敌蛇（B 高）
SNAKE_PLAYER_RGB_MIN_R = 170
SNAKE_PLAYER_RGB_MIN_G = 35
SNAKE_PLAYER_RGB_MAX_G = 170
SNAKE_PLAYER_RGB_MAX_B = 170
SNAKE_PLAYER_RGB_MIN_RG = 55
# 玩家蛇白色眼睛（参考实测 RGB≈(255,245,236) / (254,243,215)）
SNAKE_EYE_RGB_LO = (212, 198, 188)
# 眼睛连通域面积 = cell 面积 × 比例；宽高上限 = cell 尺寸 × 比例
SNAKE_EYE_AREA_MIN_RATIO = 0.006
SNAKE_EYE_AREA_MAX_RATIO = 0.11
SNAKE_EYE_MAX_DIM_RATIO = 0.55
# 双眼间距（按格归一化）：沿行进方向的法线方向排布，短边几乎对齐
SNAKE_EYE_GAP_MIN_RATIO = 0.24
SNAKE_EYE_GAP_MAX_RATIO = 0.60
SNAKE_EYE_ALIGN_RATIO = 0.11
# 眼睛位置比格中心靠前约 0.12 格，用于还原连续蛇头坐标（控制转向时机）
SNAKE_EYE_FORWARD_BIAS = 0.12
# 魔豆/金钻：金黄~橙黄（H≈19~38）
SNAKE_FOOD_HSV: tuple[HSV, ...] = (
    ((19, 120, 150), (38, 255, 255)),
)
# 加速方块等绿色道具（H≈65~80，避开青蓝棋盘 H≈88~100）
SNAKE_POWER_HSV: tuple[HSV, ...] = (
    ((45, 70, 170), (80, 255, 255)),
)
# 敌蛇：紫/洋红（真机实测 H≈130~158）。彩虹无敌态的玩家蛇身也会落进这段，
# 所以只在「非无敌」帧用它对格子做 SOLID 加固，避免把敌人身体当成空格走进去。
SNAKE_ENEMY_HSV: tuple[HSV, ...] = (
    ((124, 80, 100), (172, 255, 255)),
)
SNAKE_ENEMY_MIN_FRACTION = 0.22
# 0.3.9 S19：刺球（红球，占 2×2=4 格，撞到立刻失败）。12-21 18:49 死亡帧实测球体像素：
# H 主峰 0~2 / 170~179，S≈110~166，V≈140~202；玩家橙蛇身是 H 3~18，这里只取两端的红，互不重叠。
SNAKE_SPIKE_HSV: tuple[HSV, ...] = (
    ((170, 95, 120), (179, 255, 255)),
    ((0, 95, 120), (2, 255, 255)),
)
# 死亡帧 4 格实测占比 0.165 / 0.200 / 0.496 / 0.859（均值 0.43），棋盘其余格全为 0 → 单格门槛 0.08 留余量
SNAKE_SPIKE_MIN_FRACTION = 0.08
# 0.3.9 S19b：刺球必须成「2×2 整块」才认 —— 实测死亡爆炸的红色粒子/红敌蛇头会在单个格子上过 0.08
# （18:xx 之前几局死亡帧实测：单格或 2~4 个互不成块的红点），整块四格均值还要 ≥ 0.20 防粒子拼块误报。
SNAKE_SPIKE_BLOCK_MEAN_MIN = 0.20

# 单元格分类像素占比阈值（占中央采样框面积）
SNAKE_PLAYER_MIN_FRACTION = 0.25
SNAKE_FOOD_MIN_FRACTION = 0.12
SNAKE_POWER_MIN_FRACTION = 0.10
# 食物/道具需要连续这么多帧落在同一格才采纳：彩虹蛇身、眼睛高光、浮动加分字都会造成单帧假食物
SNAKE_FOOD_CONFIRM_FRAMES = 2
# 金豆/道具的高亮光晕与描边高光（低饱和、高亮度；12-21 17:20 死亡帧实测金豆光晕 H≈28~94, S≈22~74, V≈140~205）。
# 这些像素不算「被占据」：旧版把它们算进 OCCUPIED_FRACTION → 每颗金豆正下方多出一个假 SOLID 墙
# （实测格 (2,23) 非棋盘占比 0.261 里 0.236 是光晕；扣除后仅 0.025 → EMPTY）
SNAKE_GLOW_HSV: HSV = ((0, 0, 140), (179, 95, 255))
# 0.3.9 S17：光晕只认「食物/道具锚点附近」——以 FOOD/POWER 像素为锚点膨胀这么多格（按棋盘格边长计）。
# 金豆光晕主要落在金豆正下方：旧版以锚点为中心 1.5 格圆对称膨胀（连金豆上方 1.5 格也抹成背景）；
# 现在改为向下偏移椭圆（左右 ±SNAKE_GLOW_CONTEXT_CELLS、上 SNAKE_GLOW_UP_CELLS、下 SNAKE_GLOW_DOWN_CELLS），
# 远离任何金豆/道具的白色高光、淡色障碍、闪白特效不再被当背景抹掉。
SNAKE_GLOW_CONTEXT_CELLS = 1.5
SNAKE_GLOW_UP_CELLS = 0.5
SNAKE_GLOW_DOWN_CELLS = 1.5
# 0.3.9 S30：单帧误识别时域确认 —— 靠近食物/道具的占格 SOLID 需连续 2 帧才成立（防残留光晕单帧造墙）；
# 刺球（2×2 红块）需连续 2 帧确认后写入本局静态障碍记忆（被蛇身/特效遮挡单帧也不消失）。
SNAKE_SOLID_CONFIRM_FRAMES = 2
# 0.3.9 S32：强占格（非底色像素 ≥ 此比例）即使紧邻金豆也立即判 SOLID，不等 2 帧。
# 12-22 11:30 局：金豆 (14,10) 下方的敌蛇身体 (15,10) 只出现 1 帧就被当 EMPTY，蛇拐进去撞死。
SNAKE_SOLID_STRONG_FRACTION = 0.40
SNAKE_SPIKE_CONFIRM_FRAMES = 2
# 0.3.9 S30 性能：彩色掩码在 0.5× 工作图上做（面积 1/4），白眼/蛇头仍在全分辨率；
# 棋盘裁剪区达到该尺寸才降采样，小图/合成单测走原分辨率保持逐像素精确。
SNAKE_WORK_SCALE = 0.5
SNAKE_WORK_MIN_W = 360
SNAKE_WORK_MIN_H = 320
# 非彩虹态下 SOLID 格上的「蛇头候选」只允许落在离上次蛇头 ≤ 这个曼哈顿距离内：
# 蛇每步只走 1 格，离上次头 4~5 格的白眼只可能是金豆/障碍高光（12-21 17:20 局 37.05s 把 (11,13) 当蛇头 →
# 门控锁死 5 帧、蛇身 trace/指令全乱 → 最终自撞 34000 分）
SNAKE_SOLID_HEAD_MAX_STEP = 2
# 0.3.9 S23：眼睛没给出蛇头（raw.head_cell=None）时的盲帧猜头 —— 只在离上帧蛇头 ≤ 这么多格
# （曼哈顿距离）的橙格候选里挑「能串出最长蛇身链」的那个。蛇自贴成 U 形时真头不是几何端点、
# 尾巴才是（19:25 局 47.31s 旧版按端点猜成尾巴 → 整条蛇反向、body 错乱、兜底乱转）。
SNAKE_BLIND_HEAD_MAX_STEP = 3


# ============================================================ 噬魂犬3
# 参考真机 1920×1080 截图逐格实测：棋盘为 7 列 × 9 行，每格约 116px，纵向几乎占满屏幕
HOUNDS_DEFAULT_COLS = 7
HOUNDS_DEFAULT_ROWS = 9
# 棋盘真实网格区域归一化 ROI (x1, y1, x2, y2)：格区 x≈454..1266，y≈20..1070
HOUNDS_BOARD_ROI = (0.2365, 0.0185, 0.6594, 0.9907)

# 背景：深紫/深蓝，高饱和（真机实测 S≈237~255）；收紧 S 下限避免把暗蓝色花纹块/百层石块当空格
HOUNDS_BG_HSV: HSV = ((110, 170, 0), (170, 255, 170))
# 深蓝螺旋花纹块（无敌块）：真机截图2实测 H≈128,S≈128,V≈104（p10~p90 H127~128/S106~131/V60~134）。
# **永远不可挖**：0.3.6 及以前把它当成「距离层」→ 百层窗口内反复下挖掘（0.3.7 改为 HARD）。
HOUNDS_HARD_PATTERN_HSV: HSV = ((114, 60, 55), (136, 170, 165))
HOUNDS_HARD_PATTERN_MIN_FRACTION = 0.35
# 百层石块（仅「百层整」出现的灰蓝钻石大石板，可挖开解锁）：截图1(Depth=100)实测
# H≈105,S≈54,V≈178（p10~p90 H104~106/S44~85/V148~189）。S 下限取 35（像素 p10≈44 留余量，
# 6 张真机截图 378 格里非石块样本 s 最高仅 0.02 → 无误命中）。须在「空格/地刺」判定之前判，
# 否则高亮/描边帧会被 bgf 0.18~0.45 误判成 SPIKE。
HOUNDS_LAYER_STONE_HSV: HSV = ((98, 35, 135), (112, 110, 215))
HOUNDS_LAYER_STONE_MIN_FRACTION = 0.45
# 各元素像素掩码（HSV）
HOUNDS_WHITE_HSV: HSV = ((0, 0, 185), (179, 85, 255))
HOUNDS_RED_HSV: tuple[HSV, ...] = (
    ((0, 120, 140), (12, 255, 255)),
    ((168, 120, 140), (179, 255, 255)),
)
HOUNDS_BLUE_HSV: HSV = ((88, 80, 140), (115, 255, 255))
HOUNDS_PURPLE_HSV: HSV = ((120, 80, 160), (162, 255, 255))

# 单元格内各颜色占比阈值（中央 90% 采样框）
HOUNDS_DOG_WHITE_MIN = 0.15
HOUNDS_DOG_RED_MIN = 0.02
HOUNDS_DOG_RELAX_WHITE_MIN = 0.07
HOUNDS_DOG_RELAX_RED_MIN = 0.012
# 狗动画/转头瞬间漏检的上一帧位置兜底阈值（比宽松阈值更低，仅用于原位置续帧）
HOUNDS_DOG_FALLBACK_WHITE_MIN = 0.045
HOUNDS_DOG_FALLBACK_RED_MIN = 0.005
HOUNDS_BLOCK_COLOR_MIN = 0.40
HOUNDS_PURPLE_MIN = 0.45
HOUNDS_SPARTAN_RED_MIN = 0.04
HOUNDS_SPARTAN_PURPLE_MIN = 0.07
HOUNDS_SPARTAN_BG_MAX = 0.30   # 0.3.15 H21：边缘列(0/6)斯巴达含 20~23% 棋盘紫边，旧 0.18 把它压成 SPIKE ! → 左边可破坏斯巴达被当刺不挖
# 0.3.14 H18：斯巴达两态视觉区分（完整紫火心 vs 打掉火心后的裂纹/碎木框）。
# 完整紫火心实测 w≈0.02 / r≈0.11~0.16 / p≈0.18~0.25 / bg≈0.00~0.06；
# 打4下后的整格木框实测 w≈0.00 / r≈0.17~0.22 / p≈0.01~0.02 / bg≈0.00，
# 第5下前碎裂木屑（狗正在吸）实测 w≈0.04 / r≈0.12 / p≈0.03 / bg≈0.48（旧阈值 bg<0.18 会把它当空格）。
HOUNDS_CRACKED_SPARTAN_RED_MIN = 0.08
HOUNDS_CRACKED_SPARTAN_RED_MAX = 0.32
HOUNDS_CRACKED_SPARTAN_PURPLE_MAX = 0.07
HOUNDS_CRACKED_SPARTAN_WHITE_MAX = 0.06
HOUNDS_CRACKED_SPARTAN_BG_MAX = 0.62
# 狗位跳格确认帧数：候选离上一帧狗位 >1 格时要连续这么多帧都指向同一新格才切换（防动画帧假狗抢位）
HOUNDS_DOG_JUMP_CONFIRM_FRAMES = 2
HOUNDS_DOG_JUMP_BONUS = 0.45          # 与上一帧狗位同格/相邻的候选加分（时间连续性）
# 0.3.14 H18：石榴是悬在暗背景上的红色旋涡果+白色描边，实测（脉动/呼吸各帧）：
# w≈0.08~0.15 / r≈0.16~0.28 / p≈0.02~0.07 / bg≈0.36~0.59。
# 旧阈值 wf<0.15、pf<0.07 太贴边：果子脉动 wf=0.15 时掉进 SPIKE，pf=0.07 时又被前面的
# SPARTAN 分支抢走（真机 81.15/81.45s 同一颗石榴在两帧间 O→!/S 抖动）。这里放宽白/紫上限，
# 并用 rf<0.33 + wf>=0.06 排除被网格切半的红色/背景块（它们 wf≈0.04、rf≈0.34~0.40）。
HOUNDS_POMEGRANATE_RED_MIN = 0.12
HOUNDS_POMEGRANATE_RED_MAX = 0.33
HOUNDS_POMEGRANATE_WHITE_MIN = 0.06
HOUNDS_POMEGRANATE_WHITE_MAX = 0.24
HOUNDS_POMEGRANATE_PURPLE_MAX = 0.09
HOUNDS_POMEGRANATE_BG_MIN = 0.25
HOUNDS_EMPTY_BG_MIN = 0.45
# 0.3.18 H23：紫色格子底上的特殊道具（灰色问号币 / 金色问号币）。旧版银币背景 bgf≈0.50 被判 EMPTY、
# 金币 bgf≈0.24 被判 SPIKE → 策略层永远看不到 OTHER。实测（攻略三格图）：
# 银币：低饱和亮像素≈0.25、红≈0、金≈0；金币：金色≈0.30、紫底≈0.18、白≈0.12；石榴/白块红或白占比更高，可区分。
HOUNDS_ITEM_GOLD_HSV: HSV = ((10, 80, 120), (42, 255, 255))
HOUNDS_ITEM_SILVER_HSV: HSV = ((0, 0, 120), (179, 85, 255))
HOUNDS_ITEM_GOLD_MIN_FRACTION = 0.12
HOUNDS_ITEM_SILVER_MIN_FRACTION = 0.18
HOUNDS_ITEM_MAX_WHITE = 0.30
# 地刺/陷阱：格子里「不是背景、又不是任何方块/道具」的中间地带（真机地刺很细，底色占比落在两档之间）。
# 低于 EMPTY 阈值但高于这个下限 → 判 SPIKE（不可落入、不可挖），避免狗踩上去掉血。
HOUNDS_TRAP_BG_MIN = 0.18
# 0.3.23 H40：200 层以下双蓝火刺砖机关（1×1 不可破坏暗体 + 左右对称亮青火心；伸出态四侧白/亮蓝长刺）。
# 依据攻略实机截图 1×1 裁块实测：机关块中心亮青占比 0.17~0.34、左右半区均 ≥0.16、≥2 个青色火核、
# 暗体占比 0.36~0.39；普通蓝块青占比 ~0.002，普通紫块有暗体但无青色火核，白块仅单侧且仅 1 个连通域。
# 必须在普通方块/金币/斯巴达/EMPTY/旧 SPIKE 之前判；方向/伸出暂时保守按「四向全危险 + 自触发延时」处理。
HOUNDS_TRAP_CYAN_HSV: HSV = ((82, 75, 140), (112, 255, 255))
HOUNDS_TRAP_DARK_HSV: HSV = ((100, 50, 40), (155, 255, 150))
HOUNDS_TRAP_CYAN_MIN = 0.055
HOUNDS_TRAP_CYAN_HALF_MIN = 0.020
HOUNDS_TRAP_DARK_MIN = 0.15
HOUNDS_TRAP_COMP_MIN_AREA = 0.008
HOUNDS_TRAP_COMP_MIN_COUNT = 2
HOUNDS_TRAP_WHITE_MAX = 0.50
HOUNDS_TRAP_RED_MAX = 0.08
HOUNDS_TRAP_PURPLE_MAX = 0.15
HOUNDS_TRAP_GOLD_MAX = 0.08
HOUNDS_TRAP_SILVER_MAX = 0.15
HOUNDS_TRAP_HARD_MAX = 0.25
HOUNDS_TRAP_INNER_MARGIN = 0.14
# 0.3.25 H49：透明保护格（金羊毛护盾受掉落方块伤害后化成可站立方块）
# 无真机 raw crop 样本前按几何特征保守判：四条边都有亮白/浅青描边（取四边最低值防普通狗/白块误中），
# 内部白色占比低于白块、背景占比仍较高；必须排在普通方块/EMPTY/SPIKE/HARD 之前。
HOUNDS_SHELTER_EDGE_MIN = 0.06       # 四条边各自白占比下限（取最小边）
HOUNDS_SHELTER_EDGE_AVG_MIN = 0.16   # 四边平均白占比下限
HOUNDS_SHELTER_CENTER_WHITE_MAX = 0.34  # 内部白占比上限（高于此值更像普通白块）
HOUNDS_SHELTER_CENTER_BG_MIN = 0.20  # 内部背景占比下限（透明感）
HOUNDS_SHELTER_CENTER_MARGIN = 0.22  # 内部采样区距边比例

# 兼容旧校准字段（当前视觉使用上面的颜色占比分类）
HOUNDS_OLD_BLOB_MIN_AREA_RATIO = 0.0015
HOUNDS_PITCH_MAX_RATIO = 0.25
HOUNDS_CELL_RULES: tuple[tuple[str, HSV], ...] = (
    ('RED', ((0, 130, 150), (8, 255, 255))),
    ('RED', ((168, 130, 150), (179, 255, 255))),
    ('BLUE', ((95, 110, 150), (125, 255, 255))),
    ('WHITE', ((0, 0, 195), (179, 70, 255))),
    ('PURPLE', ((126, 90, 165), (160, 255, 255))),
    ('SPARTAN', ((18, 90, 110), (40, 255, 235))),
)
HOUNDS_FULL_TILE_FRACTION = 0.62
HOUNDS_PARTIAL_MIN_FRACTION = 0.10

# 激光检测（纵深关卡）：竖直亮线颜色（浅紫白/亮红），左右扫描
HOUNDS_LASER_HSV: HSV = ((140, 0, 215), (179, 90, 255))
HOUNDS_LASER_COL_FRACTION = 0.55


# ============================================================ 25马赫
# 0.3.8 M1/M2/M6：按 12-20 录屏 198 帧（2560×1440，0.5s/帧）重标；全部常量集中在这里。
# 紫色尖锥（两段紫；实测锥体 H≈157–161 S≈167–234 V≈132–179 → 第二段上界 136→165）
# 0.3.9 M15：12-21 18:50 局金色隧道远距锥实测 H≈161–174（中位 169）→ 第二段上界 165→176（否则整段漏检=全程“没锥”）
# 0.3.9 M17：12-21 19:26 局用户附图实测：真紫锥 S 中位 202–219、fill 0.45–0.56；假锥（蓝色怀表边缘）S 中位 128–157、
# fill 0.05–0.17 → 第二段 S 下限 110→150，另加 MACH25_CONE_MIN_FILL=0.35 过滤低填充碎片
# 0.3.9 M31：12-21 22:48 录屏逐帧核对：真锥 HSV 中位 H≈163 S≈180 V≈155；
# 旧第一段 ((118,110,55)-(136,255,150)) 把蓝灰闹钟/车尾紫蓝尾焰整片收进来，制造「近锥」假目标乱打方向 →
# 删除第一段，只保留高饱和紫红段（H 148–179 S≥135 V≥95）。
MACH25_CONE_HSV: tuple[HSV, ...] = (
    ((148, 135, 95), (179, 255, 255)),
)
MACH25_CONE_MIN_FILL = 0.35   # 尖锥连通域填充率下限（area / (w*h)）；低于此值按特效/高光边缘碎片丢弃
# 尖锥斑块面积上限（按 1080p 参考面积缩放）：超过这个尺寸不是锥（近场紫墙/特效/整屏紫）
MACH25_CONE_MAX_AREA = 30000
# 0.3.9 M31：近场尺寸门槛——透视下真锥越近越大（y=.73 时 1440p 实测 5000–7000px），车尾紫焰假锥
# 同位置只有 ~200px；y≥0.60 时面积小于 500*scale 直接按尾焰/边角碎片丢弃；远场小锥（y<0.60）不受影响。
MACH25_CONE_NEAR_Y_GATE = 0.60
MACH25_CONE_NEAR_MIN_AREA = 500
# 闹钟（蓝灰圆盘：实测表圈 H≈93–101 S≈25–70 V≈123–200，旧阈值 V≥205 只能认高光）
MACH25_CLOCK_HSV: HSV = ((86, 10, 110), (112, 120, 235))
# 加速道具（绿色油桶 + 深绿闪电：实测桶身 H≈20–28 S≈120–180 V≈110–190）
# 0.3.9 M16：H 上界 45→34 —— 12-21 18:50 绿隧道前几段路面色阶实测 H≈42–45（S≈220,V≈190）被旧阈值整段认成 boost；
# 真油桶注释实测 H≤28，34 留余量且避开绿路面
MACH25_BOOST_HSV: HSV = ((19, 100, 105), (34, 225, 235))
# 0.3.9 M16：道具自身（车头/引擎盖）遮挡区 (half_w_ratio, y_min)：|x-car_x| < 0.12 且 y ≥ 0.62 一律不算道具
# （12-21 18:50 绿隧道开局：橙色引擎盖 H≈21,S≈174 → 被认成 76×40 的 boost；车顶小高光被认成 clock）
MACH25_ITEM_CAR_EXCLUDE = (0.12, 0.62)
# 减速牌（红棕三角框：实测框 H≈172–179 / 0–6，S≈150–215，V≈100–200）：只记录，不参与换道决策
MACH25_SLOW_SIGN_HSV: tuple[HSV, ...] = (
    ((170, 140, 95), (179, 255, 225)),
    ((0, 140, 95), (7, 255, 225)),
)
# 车锚（车尾蓝焰：底区蓝紫像素，实测 2560×1440 下 200–1300px；整屏紫时会命中 40 万 px → 用上下限剔除）
MACH25_CAR_FLAME_HSV: HSV = ((100, 110, 170), (146, 255, 255))
MACH25_CAR_ANCHOR_ROI = (0.24, 0.62, 0.78, 0.95)   # (x1, y1, x2, y2) 归一化：车尾蓝焰所在底区
MACH25_CAR_ANCHOR_MIN_PX = 30                     # 1080p 参考面积下的最小蓝焰像素数（按分辨率缩放）
MACH25_CAR_ANCHOR_MAX_PX = 4000                   # 上限：紫屏/整屏蓝紫时直接拒绝
MACH25_CAR_ANCHOR_Y_RANGE = (0.68, 0.98)          # 蓝焰质心 y 落在这个带里才算车锚
MACH25_CAR_ANCHOR_FALLBACK_X = 0.5                # 还没锚上时的兜底锚点（开局车在屏幕正中）
MACH25_CAR_ANCHOR_MAX_STEP = 0.12                 # 单帧锚点跳变超过这个值 → 不直接采信，要连续 2 帧自洽
MACH25_CAR_ANCHOR_AGREE = 0.08                    # 连续 2 帧候选 x 相差 ≤ 这个值才算自洽
# 0.3.9 M28：变道倾斜时车尾蓝焰被车身遮住，只剩 14~20 px 的竖条（21:43 局实测）；旧下限 30px 直接判没测到，
# 闭环在 0.31s 按住期间以为车没动，放到 MAX 后惯性冲到 -1.8 道撞边锥。低像素帧只要质心紧贴上次车锚（±0.09）就采信。
MACH25_CAR_ANCHOR_MIN_PX_TILT = 8                 # 1080p 参考：低像素倾斜帧最少蓝焰像素
MACH25_CAR_ANCHOR_TILT_STEP = 0.09                # 低像素帧质心距上次车锚的最大横向偏移
# 紫屏无敌（M2：中心区主色紫，实测紫态 H 峰值 140–150，非紫帧峰值 <100；像素占比 0.605 vs ≤0.41）
MACH25_PURPLE_HSV: HSV = ((136, 90, 120), (160, 255, 255))
MACH25_PURPLE_ROI = (0.32, 0.55, 0.68, 0.92)
MACH25_PURPLE_MIN_FRACTION = 0.48
# 无敌速度（KM/H）：紫屏 + 速度 OCR≈598 双条件才判无敌；OCR 失败不判
MACH25_INV_SPEED_KMH = 598
MACH25_INV_SPEED_TOL = 12
# 车道透视（车锚模型）：lane_off = (x − car_x) / pitch(y)，pitch(y) = K·(y − Y_H)
# K=0.15 / Y_H=0.295 为 12-20 实机录屏网格搜索得到的经验参数（不是固定跑道假设，线上跑道/车道会变化）
# 2026-12-21：离线固定车道评估已废弃（跑道不固定，离线命中率无代表意义；旧 eval 脚本与单测已删除），
# 视觉层验收一律以实机 ring JSON + 录屏逐帧核对为准；M3 去留由实机验证决定（验证期默认 false、配置可开）
MACH25_LANE_PITCH_K = 0.15
MACH25_LANE_PITCH_YH = 0.295
MACH25_LANE_PITCH_MIN = 0.020
MACH25_LANE_OFFSET_MAX = 2.8   # 离车超过这么多车道宽度的锥/道具一律丢弃（5 车道最远也就 ±2.5）
# 0.3.9 M33：实测车道换算（车锚 car_x → 车道号）：lane = (car_x − 0.5) / pitch(y_car)
# 12-22 局 12:23 蓝焰质心实测 y≈0.722（旧值 0.92 让 pitch 放大 1.46 倍：车在最左边界被误报 -1.41 而非 -2.06）
MACH25_LANE_CENTER_X = 0.5
MACH25_CAR_ROW_Y = 0.722   # 车锚缺 car_y 时的兜底；运行期优先用 raw.car_y（蓝焰实测质心 y）
# 0.3.9 M19 换道时序（M10 标定 + 用户定稿 2026-12-21）：精度靠 raw.car_x 实测闭环（到位优先，仅 anchor_ok 帧采信）：
# 按住至少 HOLD_S=0.20s（最小按住），之后每 ~30ms 用实测车道判「单向到位」→ 到位即松；MAX_S=0.30s 只是防过冲兜底。
# 标定抖动 ±0.3 道、且非单调（200ms→0.63/0.87/0.93/0.96 道 4/4 换 1 条；150/180ms 不稳；300ms→1.83–2.17 道 连换 2 条）。
# 19:26 局实测 250km/h 下按满 0.20s 仅横移 0.3–0.6 道（470km/h 的 M10 标定不适用低速），故不能按满 0.20 即松。
# 0.3.10 M35：按键时长按 12-21/12-22 两日 99 次真机转向日志重标：
# - 旧 HOLD_S=0.20 最小按住：到位 2 例中 1 例 0.20s 已滑 1.56 道（车已在反向惯性中）、另 1 例只 0.17 道后
#   松手惯性又滑 0.74 道；0.20/0.30 开环按住无法同时覆盖两种状态。
# - 旧 99 次里 83 次按到 0.30s 超时，中位位移仅 0.42–0.48 道：超时多半是因为车带着反向惯性/加速延迟，
#   继续死按到 0.30s 反而把横向速度攒大，松手后惯性再冲 0.4–1.9 道。
# 新口径：HOLD_S=0.12 允许“刚到位就松”；松手判定改用「预测停点 = lane + vel×TAU」；tol 0.25；
# MAX 仍 0.30（慢启动/反向刹车兜底）；COOLDOWN/REVERSE_LOCK 缩短，松手滑行中可及时反向刹车。
MACH25_STEER_HOLD_S = 0.10       # 0.3.10 M38-beta 全局下限（实际每次按下按距离/速度由 tap_hold_bounds 给）
MACH25_STEER_HOLD_MAX_S = 0.70
# 0.3.14 M43：15:59 局 398KM/H 连续 3 次右打 0.28~0.30s 位移 -0.08/-0.07/-0.10 道（车锚原地不动），
# 旧逻辑到 MAX 就松手、再等冷却重按，高速度段永远攒不出位移 → 停在 lane1.55 被 1.22 的锥擦撞。
# 超时但按转向方向位移 < STALL_PROGRESS 时，保持按住不松（最多再延 EXTEND_S），直到车真的动/到位。
MACH25_STEER_STALL_EXTEND_S = 0.32
MACH25_STEER_STALL_PROGRESS = 0.05
# 0.3.17 M47：反向滑行松手后短窗口内不立刻反向重打（锥贴脸 0.78 仍可紧急覆盖）
MACH25_STEER_REVERSE_CANCEL_S = 0.14
# 0.3.17 M48：车锚连续丢失超过此时间立刻松手，不按冻结 lane 盲打
MACH25_ANCHOR_LOST_RELEASE_S = 0.12
MACH25_HIGH_SPEED_KMH = 350
MACH25_HIGH_SPEED_ARRIVE_TOL = 0.12
MACH25_HIGH_SPEED_COAST_TAU_S = 0.04   # 0.3.14 M44：高速段松手几乎不再滑（实测 1.74 松手即停并回落），预测惯性大幅缩短
MACH25_HIGH_SPEED_ARRIVE_TOL = 0.12
MACH25_STEER_ARRIVE_TOL = 0.22   # 0.3.10 M38-beta 预测停点容差
MACH25_STEER_COAST_TAU_S = 0.34  # 0.3.19 M52：21:09 局松手滑行实测 τ≈0.34~0.37s（249KM/H），旧 0.28 提前松手判据偏晚
MACH25_WALL_STOP_MARGIN = 0.18   # 0.3.11 M40：松手预测停点越过外沿(±2)+0.18 道 → 立即松手防撞墙
MACH25_STEER_HOLD_SCALE = 0.55   # 0.3.11 M40：最小按满时长从 tap_hold_bounds 下限缩到 55%（12-22 实测下限 0.22s 把松手拖晚 0.05~0.07s 致过冲）
# 道路透视模型（扫描带遮罩用；相机不横向跟车，所以只用来限定「大致的路面走廊」，不做车道换算）
MACH25_ROAD: dict[str, float] = {
    'y_horizon': 0.30,      # 灭点 y
    'y_bottom': 0.92,       # 车所在位置参考 y
    'bottom_half': 0.36,    # y_bottom 处道路半宽 / 画面宽
    'top_half': 0.06,       # y_horizon 处道路半宽 / 画面宽
}
MACH25_SCAN_Y_TOP = 0.34    # 只扫描 y 在此之上的画面（0.34 ~ 0.90）
MACH25_SCAN_Y_BOTTOM = 0.90
MACH25_NEAR_Y_MAX = 0.855   # 低于此 y 的斑块属于车头/尾焰近场，既躲不掉也最容易误判 → 直接丢弃
# 0.3.9 M31：旧值 (0.40, 0.60, 0.78) 被视觉代码错读成「半宽 0.60 且 y≥0.78 就丢」→ 把近场真锥整个吞掉，
# 形成「假锥指挥乱打、真锥看不见撞上」。改为明确语义 (半宽比, y_min)，且只丢「小块」车体碎片：
# 靠近车 x 轴、y≥0.80 且面积 < MACH25_CONE_NEAR_MIN_AREA*scale 的紫焰碎片；大块近场真锥必须保留！
MACH25_CAR_ZONE = (0.085, 0.80)  # (half_w_ratio, y_min)：仅配合小面积门槛剔除车体紫焰碎片
# 0.3.9 M31：安全避让口径
MACH25_SAFETY_NEAR_Y = 0.55      # 当前走廊内尖锥底边到达这个高度才触发紧急避让（约 0.4–0.5s 余量）
MACH25_SAFETY_WINDOW_Y = 0.40    # 选方向时同走廊内 y≥此值的锥都算障碍（防止往相邻锥道/穿锥方向打）
MACH25_HAZARD_LANE_TOLERANCE = 0.75
# 0.3.9 M32：视觉层「同车道/同位置合并」横向容差单独收窄。旧版沿用 0.75 → 19.80s 并排锥
# (车道 +0.13 与 +1.01, y=.71) 接近车头时被当同一个合并成车道 +0.43，当前车道 1.16 的锥凭空消失。
MACH25_HAZARD_MERGE_LANE_TOL = 0.32
MACH25_HAZARD_MERGE_Y_TOL = 0.04
MACH25_HAZARD_CARRY_S = 0.10     # 0.3.10 M37：单帧丢检保持窗口（12-22 13:12 局 ring t8.89 三锥同时空 1 帧、t8.96 复现已贴脸）
MACH25_LANE_ANCHOR_GUARD = 3.2   # 0.3.10 M34：实测车道只做异常护栏，不再钳到 [-2,2]（真机车被惯性带到 true lane 2.8 被记成 2.0）
MACH25_SAFETY_LANE_HALF = 0.65   # 判断「锥在当前/候选车道」的横向容差（车道；车半宽+锥半宽≈0.55，留 0.10 余量）
MACH25_STEER_COOLDOWN_S = 0.20   # 0.3.11 M39：连续跨两道需更快接续；松手后滑行仍由到位预测控制
MACH25_STEER_REVERSE_LOCK_S = 0.22  # 0.3.10 M35：0.32→0.22，允许滑行中及时反向刹车（仍防左右秋千）
MACH25_SAFETY_REVERSE_OVERRIDE_Y = 0.78  # 反向锁定例外：当前车道锥已贴到 y≥此值（约 0.05–0.1s 内撞）才允许立刻反打
# 0.3.9 M15：下界 0.55→0.35。18:50 局远处并排两只锥被 close(5) 粘成 37×15 一个 blob（aspect 0.405 < 0.55 被整块滤掉），
# 放宽后可检出（车道偏移取两锥中线）；单锥 aspect 仍 ≥1，过扁的速度线/条纹也不会误入
MACH25_CONE_ASPECT = (0.35, 4.0)      # 尖锥高/宽比：过扁（尾焰/条纹）或过细（扫描线）都不是锥
# 0.3.18 M50：锥像素高度/可见道路长度 → 距离与撞击时间（TTC）
# 透视下锥底 y_bottom = YH + C/Z，锥高归一化 h = Kc*(y_bottom-YH)；Kc 可用在线样本自适应修正。
MACH25_CONE_SIZE_K = 0.36             # 初始 Kc（h_norm / (y_bottom - YH)），真机样本会在线 EMA 校准
MACH25_CONE_SIZE_K_MIN = 0.18
MACH25_CONE_SIZE_K_MAX = 0.70
MACH25_CONE_SIZE_MIN_H = 0.025        # 归一化锥高低于此值（远景小噪点）不用来反推 y
MACH25_CONE_Y_SIZE_TOL = 0.16         # 尺寸反推 y 与底部 y 偏差超过此值视为裁切/粘连，不融合
MACH25_CONE_TTC_MIN_S = 0.05
MACH25_CONE_TTC_MAX_S = 3.0
MACH25_CONE_SIZE_RATE_MIN = 0.04      # 归一化锥高增长速率下限（/s），低于此按噪声处理
# 0.3.19 M52：横向控制闭环（响应延迟/加速度/目标锁存）
MACH25_STEER_RESPONSE_LATENCY_S = 0.08
MACH25_STEER_MODEL_ACCEL = 24.0
MACH25_STEER_CONTROL_DEADBAND = 0.10
MACH25_STEER_BRAKE_OVERSHOOT = 0.18
MACH25_TARGET_LATCH_S = 0.36       # 0.3.21 M64：0.28→0.36 防目标反复横跳
MACH25_TARGET_FLIP_LOCK_S = 0.45   # M64：目标刚设定后 <0.45s 禁止 ≥1.5 道的大跨度翻转（除非硬否决）
MACH25_OCR_DEFER_MAX_S = 0.35      # M63：OCR 被反复推迟的上限，超过则强制做终局 OCR
MACH25_ANCHOR_RECOVER_STREAK = 3   # M62：失锚后重新捕获需连续 3 帧自洽车锚才接受
MACH25_ANCHOR_RECOVER_TOL = 0.30   # M62：重捕获自洽容差（车道）
MACH25_LONG_GRAB_MS = 250.0        # M65：单次抓屏超过此耗时为长抓屏（游戏整体卡顿），该帧不做控制并清速度样本
MACH25_EARLY_REVERSE_HAZARD_Y = 0.55  # M64：当前车道锥 y≥此值允许提前松手反打（低于 M47 的 0.78 安全阈值）
# 0.3.23 M73：制动反打延长——刹车时仍带反向高速惯性，旧 M46 直接拒绝延长导致 0.20s 就松手；
# 仅在 brake 或近锥保护场景，且反向速度仍 >0.8 道/s 时延长，最多再按 BRAKE_EXTEND_S。
MACH25_BRAKE_EXTEND_S = 0.26
MACH25_BRAKE_AGAINST_SPEED = 0.8
# 0.3.23 M74：横格距离异常上限（可见跑道约 10~12 格；超过视为峰链异常，不喂给逼近回归）
MACH25_RUNG_MAX_DIST = 12.0
# 0.3.23 M75：短失锚恢复也至少需要连续 2 帧自洽，禁止单帧假锚立即发键
MACH25_ANCHOR_RECOVER_SHORT_STREAK = 2
# 0.3.22 M66–M70：跑道横向格线作为纵向透视尺（直接数格 + 格内插值，不依赖固定 u 等距假设）
MACH25_RUNG_ENABLED = True
MACH25_RUNG_STRIPS = ((0.40, 0.44), (0.56, 0.60))  # 车两侧竖带，避开中央车体/尾焰
MACH25_RUNG_Y_MIN = 0.42
MACH25_RUNG_Y_MAX = 0.86
MACH25_RUNG_MIN_PEAKS = 4
MACH25_RUNG_MIN_CONF = 0.45
MACH25_RUNG_MIN_PROMINENCE = 0.010      # 归一化灰度高通峰显著度下限（8bit≈2.5级）
MACH25_RUNG_TRACK_N = 5
MACH25_RUNG_TTC_MIN_SAMPLES = 4
MACH25_RUNG_TTC_REL_TOL = 0.35
MACH25_RUNG_TTC_JUMP_MAX_S = 0.15
MACH25_RUNG_DODGE_PROGRESS = 0.30       # M70：近锥横格 TTC 危急时要求至少让出 0.30 道才按到位处理
# 0.3.24 M76–M80：横格优先避让（主控制器）+ 短失锚保命
MACH25_RUNG_TRIGGER = 5.0               # M76：当前车道锥 ≤5 横格 → 立即避让
MACH25_RUNG_SAFE = 7.0                  # M76：目标/道具车道 ≤7 横格有锥不算安全
MACH25_RUNG_FALLBACK_Y = 0.68           # M76：横格尺无效时 y≥0.68 视为近锥
MACH25_RUNG_FALLBACK_TTC = 0.45         # M76：横格尺无效时 TTC≤0.45s 视为近锥
MACH25_RUNG_LOCK_S = 0.35               # M78：横格目标锁存防抖
MACH25_RUNG_FLIP_ADVANTAGE = 2.5        # M78：新候选安全余量需多 ≥2.5 横格才翻转
MACH25_RUNG_ABORT = 3.5                 # M78：旧目标进入 ≤3.5 横格危险区允许翻转
MACH25_BLIND_DODGE_MAX_S = 0.35         # M79：短失锚 ≤0.35s 仍按最后有效车道做一次保命避让
MACH25_BLIND_DODGE_MIN_MS = 120.0       # 0.3.25 M85：短失锚 ≥120ms 才允许保命避让（与 ANCHOR_LOST_RELEASE 对齐）
# 0.3.19 M54：双参数锥尺寸标定 h=K*(y-Y0)（21:09 局 76 样本拟合 K=0.3288,Y0=0.3605）
MACH25_CONE_MODEL_K = 0.3288
MACH25_CONE_MODEL_Y0 = 0.3605
MACH25_CONE_MODEL_K_MIN = 0.26
MACH25_CONE_MODEL_K_MAX = 0.42
MACH25_CONE_MODEL_Y0_MIN = 0.28
MACH25_CONE_MODEL_Y0_MAX = 0.45
MACH25_CONE_TTC_TRACK_N = 5
MACH25_CONE_TTC_MIN_SAMPLES = 4
MACH25_CONE_TTC_MIN_H = 0.04
MACH25_CONE_TTC_REL_TOL = 0.30
MACH25_CONE_TTC_JUMP_MAX_S = 0.15
MACH25_CONE_SHAPE_SAMPLES_MAX = 120
MACH25_STATIC_HAZARD_S = 1.2          # 同一屏幕位置静止超过这么久 = 背景花纹，忽略 3s
MACH25_GATE_TIMEOUT_S = 12.0          # 开局门禁：这么久还没看到比赛 HUD 就退出，绝不盲打
MACH25_MIN_BLOB_AREA = 60   # 1080p 下的最小尖锥连通域面积（会按分辨率缩放）
# 0.3.9 M27：任意两次打键之间至少留出的「空档」（含松手→同方向再按 / 急闪覆盖冷却）。
# 21:14 局 16.899s 起连续同方向 left 以 2ms 间隔重按，游戏没看到 key-up→key-down 边沿直接丢键：
# 日志连续「告警 按住 left 到上限 0.31s 且车锚未动」，车停在 -1.25 被锥撞死（用户体感「直接不躲了」）。
MACH25_STEER_REPRESS_GAP_S = 0.06  # 松手后 60ms 空档（防同方向重按被游戏丢键）
# 0.3.9 M18 重写贴边保护：只有车「已进入最外侧车道外半区」才禁止继续往外打。
# 19:26 局 48.914s：实测车道 -1.20（道间位置，最左车道中心 -2.0）却被旧公式 lane-1 < lo-margin（-2.2 < -2.05）
# 判成贴边禁止左打 → 唯一能躲开 -1.1 尖锥的方向被锁死；0.05 过严，改为 0.45（≈半个车道宽的「外半区」）。
# steer>0 仅当 lane >= hi - margin 禁止；steer<0 仅当 lane <= lo + margin 禁止。
MACH25_STEER_EDGE_MARGIN = 0.20
# 0.3.9 M14：打方向窗口（按住中 / 刚松手这么久内）推迟 HUD 与结算 OCR。
# 12-21 17:45 局（实跑 8c63a55，没有 M13 定时器）：0.20s 的 right 被主循环里的 OCR 阻塞拖成 0.41s
# → 实测车道 -0.48 一路滑到 1.56 撞障碍 → 随后 left/right 都「按键未生效」→ GAME OVER 3989。
# 即使有了 M13 定时器，OCR 里的原生推理段也可能拖住 GIL；索性让按住/刚松手这 0.32s 窗口里一次 OCR 都不跑。
MACH25_OCR_DEFER_AFTER_RELEASE_S = 0.12
MACH25_THREAT_SAFE = 0.55   # 当前车道最近障碍 y 低于此值判定为「还远」
MACH25_SWITCH_MARGIN = 0.12 # 候选车道得分需高于当前车道此值才转向（防抖）
MACH25_HUD_OCR_INTERVAL_S = 1.0
# 25 马赫 HUD ROI（按 2560×1440 录屏实测；占位是整幅画面归一化坐标）
MACH25_HUD_SPEED_ROI = (0.235, 0.04, 0.36, 0.22)    # 左上「KM/H <速度>」+ L 槽
MACH25_HUD_TIME_ROI = (0.44, 0.03, 0.57, 0.14)      # 顶部中央「SS'CC」倒计时
MACH25_HUD_SCORE_ROI = (0.55, 0.035, 0.75, 0.15)    # 右上「分数」九位数
MACH25_END_PANEL_ROI = (0.26, 0.22, 0.76, 0.95)     # GAME OVER 面板 +「按[J]键继续」
MACH25_END_OCR_INTERVAL_S = 0.8                     # 结算面板 OCR 间隔（连续 2 次命中才判结束）
MACH25_END_HITS_REQUIRED = 2
MACH25_END_WORDS: tuple[str, ...] = (
    'GAME OVER', '本轮得分', '最高得分', '按[J]键继续', '再次挑战', '本轮成绩',
    '再来一次', '重新开始', '本局得分', '挑战结束', '最高分', '游戏结束', '本局成绩', '再来一局',
    '开始游戏',   # M63：机台开始页（12-23 09:29 第二局误把开始页当赛道，35s 后假锚撞墙）
)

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

# ---- 0.3.9 B1–B4：选人阶段（键盘 WASD 选格 + J 两段确认；不再鼠标点角色名/按钮） ----
# 状态：代码已改、实机未验证 —— 以下 ROI / 3×7 / 光标默认 (0,0) 均为无截图假设；下次真机第一优先级验选人页截图并回填
BRIGADE_CONFIRM_KEY = 'j'                     # 确认键：第一次 J=使用角色，第二次 J=开始战斗
BRIGADE_SELECT_ROI = (0.04, 0.16, 0.96, 0.88)  # 选人网格（头像 + 角色名）占屏归一化 ROI，实机校准项
BRIGADE_SELECT_ROWS = 3                       # 选人网格行数（21 名探梦者 → 3×7），实机校准项
BRIGADE_SELECT_COLS = 7                       # 选人网格列数，实机校准项
BRIGADE_SELECT_STEP_INTERVAL_S = 0.55         # 选人阶段每步（一次 WASD 短按 / 一次 J）最小间隔（≥0.5s）
BRIGADE_SELECT_START_RETRY_S = 3.0            # 第二次 J（开始战斗）后若仍在选人阶段，间隔多久才允许补按