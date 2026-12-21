# ZZZ-OD 插件：电玩店街机大师（arcade_ace）

面向 [ZZZ-OD（绝区零一条龙）](https://github.com/OneDragon-Anyone/ZZZ-OD) 的第三方应用插件：自动游玩六分街「金手指电玩店」的四款街机小游戏，核心目标是**拿高分、做成就**。

作者：[libingyou527-sketch](https://github.com/libingyou527-sketch) · 仓库：<https://github.com/libingyou527-sketch/arcade_ace>

| 小游戏 | 插件内策略要点 | 主要成就路线 |
| --- | --- | --- |
| 蛇对蛇 | 视觉观测门控（`SnakeTracker`，跨 3 格前跳可接受、朝向以位移为准、连续 2 帧矛盾即硬同步；0.3.8：同格同向冻结超时 `max(0.35s, 2.2×cell_dt)` 判 stale 拒收、方向变化 1 帧宽限、只在比赛中计时）；洪泛空间 + 食物最短路 + 死路规避 + 加速迟滞门禁（`BOOST_ON_CONFIRM_S`/`BOOST_MIN_HOLD_S`）；**墙前 2 格预警 + 紧急转向 + 失步视觉兜底**；格周期常速/加速两档独立估计（只收 dist==1 且前后帧 synced 的样本、常速≥110ms / 加速≥65ms、快档限幅 0.55~0.95×slow）；**硬护栏写死**不撞墙/不撞 SOLID/不撞己身（含 tracked body）；**彩虹无敌态只直行 + 越界/SOLID/己身才转**，0.3.8 加 `INV_MAX_S=3.0` 硬超时 + `inv_uncertain`（不确定时不发转向）+ 失步只收移动候选 + 同格补发上限 3 次/0.3s；死亡时落盘最近 2s 诊断环形缓冲 `debug/snake_ring_*.json`；结算/开局面板 OCR 走 ROI+指纹缓存；可选「短小精悍 / 禁止通行 / 冤家路窄」专用送死 profile；0.3.9 S7–S11：`_vision_safety` 去早退（候选头 vision_head → 被拒前原始眼对头 → tracker.head，失步时按 tracker.dir/state.direction/位移判前方 1 格不可入即发逃命键）、被 FOOD/POWER/SOLID 拒掉的头走同一 pending（连续 2 帧互连 → 硬同步）、`last_step_at` 头龄 > `max(0.6s, 3×cell_dt)` 强制寻回模式、状态行拆分拒头原因 + 头龄、纯 SOLID 眼对归敌蛇列表 | 单局 50 万~3000 万分、长度 20/40/60/90/120、单次加速 10s~120s 等 |
| 噬魂犬3 | BFS 最短路下挖（最深可达行优先，无可下行时按挖后可达性+代价 40~80 分挑同行可挖块）；头顶掉落**先躲、躲不了再闪**；兜底重排：头顶可挖 → 同行最近可挖 → 向下可挖 → 受限频的跳；**百层石块**（`HOUNDS_LAYER_STONE_HSV`，只有百层整出现，可挖 1 次解锁，`LAYER_MAX_ATTEMPTS=2` 拉黑，破局不清黑名单）、**无敌块**（`HOUNDS_HARD_PATTERN_HSV` → `HARD`，任何深度不可挖）、斯巴达块五次吸取击碎（含龟裂斯巴达）、地刺永不踏入、能量见底就地挖块回能；**横移生效按狗列连续 2 帧判**；0.3.8：非紧急动作等「网格+狗位连续 2 帧一致」才出招（闪避/打断永远即时）、生命减少落盘 1.5s 诊断（≤3 次/局）、depth≥100 打 H/L 诊断；**结算判定三路兜底**：终局 OCR（ROI 优先+关键词 14 词）→ 盘面失效（硬格占比 ≥55% 持续）→ 视觉丢失；HUD/终局 OCR 走 ROI+指纹缓存；0.3.9 H5–H9：`_overhead_threat` gap ≥ 0（正上方紧贴块=最高优先级）、目标列 `tgap ≥ 0`、`OVERHEAD_URGENT_GAP` 1→0、紧贴块时禁用原地 `dig_down`、删「有盾 +0.9/+1.8」；H6「挖了就撤」`OVERHEAD_FALL_DELAY_S=0.45`；HUD lives 允许 `×0` 并识别结算面板自动结束；不稳定帧同向最小保持 0.25s / 狗位移 1 格；删 `_has_hanging_block` 死代码 | 深度 100~1000 米、艳色石榴、累计灵魂块等 |
| 25马赫 | **车锚透视车道**（`lane_off=(x−car_x)/(K·(y−Y_H))`，`car_x`=车尾蓝焰质心，K=0.15 / Y_H=0.295）+ 贴脸紧急闪避（两侧按威胁选）+ 同行锥行 5 道可达性 DP + 价值 DP（保命>道具，时钟>油桶，减速牌只记录）+ **换道窗口检查**（目标邻道窗口内有锥改另一侧/保持）；**紫屏+速度≈598 双条件无敌**（只吃时钟）；**三段式进入**：准备页点「开始游戏」→ 选车页 → 按 J 后最多等 7s（首轮最多 5 辆 / 总预算 25s，见倒计时或 HUD 立即进）；**车辆解锁账本**按行为验证；**结算**：中心面板每 0.8s OCR 连续 2 次命中 END_WORDS / `time_left≤0` / 240s 兜底；**0.3.9 M7–M11**：换道改长按（`hold_dir` 长按 → 按满 `MACH25_STEER_HOLD_S=0.20s` 即松手〔M12 实机：闭环到位在按住期间读不到、等它会吃满 MAX→连换 2 条撞墙；200ms 4/4「换 1 条」〕，`MACH25_STEER_HOLD_MAX_S=0.24s` 仅异常兜底，松手冷却 `MACH25_STEER_COOLDOWN_S=0.45s` 等惯性滑停；`steer_arrived` 仅作松手原因标注；`self._lane` 只由实测 car_x 换算；`MACH25_STEER_HOLD_S=0.20` 由 M10 标定回填〔2026-12-21：200ms→0.63 道「换 1 条」、150ms 不稳定、300ms→2.0 道〕）、按住未动告警「按键未生效」、结算得分只取「本轮得分」（`extract_round_score_from_words`）、车锚像素阈值按 1920×1080 基准缩放校验；**M3 换道决策默认关闭**（`mach25_enable_m3=false`，配置可开；2026-12-21 起 M1 离线指标仅作视觉层诊断参考、非门禁，实机验证通过后翻默认 True） | 各角色 1 分钟/20000 分/无敌、累计分数、特殊成就 |
| 怪奇旅伴 | 俯视角风筝走位（自动攻击）+ 商店 OCR 自动购买 / 有节制刷新 + 选人自动化（0.3.9 B1–B4：选人改键盘——WASD 短按移动光标 + J 两段式确认「使用角色」→「开始战斗」，每步 ≥0.55s 且每步重新 OCR 阶段；指定角色按 OCR 坐标换算选人网格 3×7 走位，找不到默认第一格不卡死；shop 判定收紧为必须见「购买/买入」或「金币」，「按[J]键继续」不算 shop 也不算商店离开按钮；**B1–B4 代码已改、实机未验证**：`BRIGADE_SELECT_ROI` / 3×7 网格 / 光标默认 (0,0) 为无截图假设，下次真机第一优先级验选人页截图并回填），六套流派 profile | 各探梦者通关难度 5、波次/金币/旅伴类成就 |

机制、架构、自检记录见 [`docs/设计方案.md`](docs/设计方案.md)；四款游戏的情况分支与高端操作策略见 [`docs/高端策略.md`](docs/高端策略.md)；逐条成就对应配置见 [`docs/成就路线.md`](docs/成就路线.md)；真机阈值/键位校准见 [`docs/校准指南.md`](docs/校准指南.md)。

## 安装

1. 将本仓库以插件形式导入 ZZZ-OD（仓库根目录下唯一的插件包目录 `arcade_ace/` 会被识别，内含 `plugin.json` / `factory.py` / `const.py`）。
2. 在 ZZZ-OD 的「应用设置 → 电玩店街机大师」中确认开关、键位与各游戏 profile。
3. 启动前请保证角色处于大世界或电玩店任意菜单/准备页（插件启动即识别当前页面，已在电玩店时直接走最短路径；仅在大世界时传送到六分街电玩店）。

## 配置速览

- **通用**：四游戏开关、每款局数、今日已完成跳过（默认关，便于反复刷成就）、应用**全局**总时长上限（`max_total_seconds`，从启动起跨全部游戏累计、不是单局上限；0=不限，启动日志会打印当前上限）、保存调试帧、实时操控强制前台键盘。
- **键位**：`key_up/down/left/right`（默认 `w/s/a/d`）、`key_attack`（默认 `j`，蛇加速 / 噬魂犬挖掘）、`key_jump`（默认 `k`，噬魂犬跳跃，可改 `space`）。
- **蛇对蛇**：`snake_profile`（`balanced / high_score / boost_marathon / short_life / crash_wall / crash_enemy`）、单局上限、行列数（0=自动）。
- **噬魂犬3**：`hounds_profile`（`depth / pomegranate / safe`）、单局上限、能量告急阈值、深层激光规避。
- **25马赫**：`mach25_profile`（`high_score / pacifist / first_crash / invincible_hunt / survive`）、单局上限、车道数、选车切换次数、`mach25_enable_m3`（换道决策开关，**默认关**、配置可开：2026-12-21 起 M1 离线指标〔方案 A：holdout ≥200 锥才判定 + tol0.30 ≥0.90 且 Wilson 下界 ≥0.85〕仅作视觉层诊断参考、**不再是门禁**；实机验证通过后单独提交翻默认 True，见 `docs/校准指南.md` §5）。
- **怪奇旅伴**：`brigade_profile`（`balanced / cabbage / treasure / king / purple / oldkid`）、目标探梦者、自动购买、每波最大刷新次数、单局上限。

## 运行记录

每次一局结束后会写入 `best_scores`（历史最高分）、`stats`（按天统计，保留最近 14 天）与 `records`（最近一次退出原因 + 时间），可在应用运行记录中查看；`skip_if_done_today` 开启时当天成功后自动跳过。

**任务顺序**：严格按配置顺序排队，不做任何时间重排 —— 之前按「上次游玩时间」升序会把**从没玩过的**排最前，表现出来就是「一启动先去打怪奇旅伴」。日志里会额外打印每款上次游玩时间，方便对照。

**0.3.9 真机修复（12-21 17:20 蛇 34000 自撞 / 17:21 25马赫 2694 顶右墙）**：蛇对蛇 S15/S16 —— 金豆高亮光晕不再算「占据」（`SNAKE_GLOW_HSV`，消除金豆正下方假 SOLID 墙）、SOLID 格上的白眼离上次蛇头 >2 格一律拒（`SNAKE_SOLID_HEAD_MAX_STEP`，防金豆高光被当蛇头锁死）、同一格内不再改主意补发反方向（`_cmd_lock_dir`）；25 马赫 M13 —— 换道按住改 `threading.Timer` 0.20s 到点松手（`_poll_steer` 只补日志、原按满/超时分支兜底，避免主循环被 HUD/结算 OCR 阻塞把按住拖到 0.38s 过冲）、向外换道预计越过外沿 0.05 道即跳过（`MACH25_STEER_EDGE_MARGIN` + `steer_edge_blocked`）。M3 配置保持开、代码默认关；M7 单向判定延后；S6/H4/BOOST_MIN_HOLD_S 搁置。详见 `docs/设计方案.md` §23、`docs/校准指南.md` §10.5。

## 测试

策略算法 / 数据表 / 插件结构均为纯标准库，可直接运行（无需安装主程序、cv2、numpy）：

```bash
python -B -m unittest discover -s tests -t .
```

## 风险提示

- 四款小游戏均为实时操作，依赖截图像素级的棋盘/车道/战场识别，**不同分辨率、UI 缩放与版本更新可能需要按 `docs/校准指南.md` 校准**。
- 插件使用画面 OCR 与模拟键盘输入，请合理使用，遵守游戏用户协议。
- 怪奇旅伴的敌我识别为通用前景斑块近似，非精确目标检测；商店购买按 OCR 关键词与价格启发式执行。

## 目录结构

```
.
├── .github/workflows/          # 校验 / 发布工作流（官方 reusable workflow）
├── arcade_ace/                 # 唯一插件包目录（目录名 = 应用 id）
│   ├── plugin.json             # 插件清单（id/name/version/risk/compatibility）
│   ├── const.py / screens.py   # 常量与画面区域
│   ├── screen_info/            # 电玩店区域坐标 yml
│   ├── factory.py / app.py     # 应用工厂与状态机
│   ├── config.py / run_record.py / app_setting.py / setting_interface.py
│   ├── lobby/                  # 进入对局 / 离开对局
│   ├── games/                  # 四个 Operation + 四个纯算法 brain
│   ├── vision/                 # 颜色/网格工具 + 四个画面解析器
│   ├── core/                   # 输入驱动、帧读取、节流
│   └── data/                   # 游戏元数据、阈值、商店优先级、成就图鉴
├── docs/                       # 设计方案、高端策略、成就路线、校准指南
├── tools/                      # 非运行依赖（arcade_ace 运行时不 import，打包/上机不需要）：calibrate_mach25_steer.py（手动标定专用：25马赫换道长按时长，只读车锚、不改阈值）；eval_mach25_m1.py（M1 视觉层诊断专用、非门禁：单实例+假时钟 `--dt`（=抽帧间隔）+实测车锚闭环+绝对车道，只评视觉层不依赖 M3；默认 tail=最后≥30帧带锥作 holdout；诊断参照（方案 A）=holdout 带锥数≥200 才判定（带锥帧≥30 仅出参考数字下限，不足 exit 3；<200 锥 exit 4 不判定）、tol0.30 点估计≥0.90 且 Wilson 下界≥0.85；分桶诊断只读；假时钟 patch 仅脚本内）; compare_simple.py（极简对照实验专用、非运行依赖：蛇 10 类合成场景 + 噬魂犬全部 ring 稳定帧重放，比对 `snake_simple.py`/`hounds_simple.py` 与现役 brain）
└── tests/                      # 纯算法与结构单元测试
```

## License

MIT
**0.3.9 真机修复二（12-21 17:44 蛇 59000 自绕死 / 17:45 25马赫 3989 撞障碍，两局实跑旧码 8c63a55）**：开局日志新增 `代码戳=`（模块 mtime，核对是否重启）；蛇对蛇 S17 光晕只认金豆/道具 1.5 格内（`SNAKE_GLOW_CONTEXT_CELLS`，远处高光不再被当背景）、S18 晚一格转向陷阱保护（直行安全时晚一格转向会进小口袋则罚 140+10/格，防 `(7,25)` 追 `(7,24)` 金豆左转落 `(8,24)` 自堵）、状态行/ring 加 `目标=`；25 马赫 M14 打方向窗口（按住中 + 松手 0.12s 内）推迟 HUD/结算 OCR（`MACH25_OCR_DEFER_AFTER_RELEASE_S` + `ocr_defer_for_steer`），配合 M13 Timer 防 0.20s 被 OCR 拖成 0.41s 过冲。**注意：改完必须彻底退出并重启 ZZZ-OD**，否则仍在跑内存旧代码。详见 `docs/设计方案.md` §24、`docs/校准指南.md` §10.6。

**0.3.9 真机修复三（12-21 18:48 蛇 66100 撞刺球 / 18:50 25马赫 2526 撞锥，两局实跑 eb670f0）**：蛇对蛇 —— S17b `glow_background_mask` 降采样膨胀（视觉 109ms→~26ms，帧率 6.2fps 混叠、转向晚到是撞刺球主因）、S19/S19b 刺球显式识别（`SNAKE_SPIKE_HSV` + 必须 2×2 整块 + 四格均值 ≥0.20，标 SOLID、ring 记 `spike`）、S20 食物/道具按连通域质心归格（一颗只算 1 格，ring 记 `food`/`power`）；25 马赫 —— M15 金色隧道紫锥 H 上界 165→176、`MACH25_CONE_ASPECT` 下界 0.55→0.35（双锥粘连 37×15 不再整块被滤），M16 假道具（`MACH25_BOOST_HSV` 上界 45→34、`MACH25_ITEM_CAR_EXCLUDE`、道具 4× 最小面积、近场/车体过滤、独立静止过滤），绿隧道开局 `道具=` 由 8/12 回到 0。**注意：改完必须彻底退出并重启 ZZZ-OD**。详见 `docs/设计方案.md` §25、`docs/校准指南.md` §10.7。

**0.3.9 真机修复五（12-21 20:29–20:32 蛇 18000/20500 撞自己 / 25马赫 7611 闪避不及时，实跑 `2b58a50`）**：蛇对蛇 —— S25 `run<=1` 死走廊重罚（非食物格或贴墙/出界/障碍一律 -60；吃豆且下一格仅己身轻罚 -3，两局 lead 态致死转向均改直行）、S26 盲帧保守沿用上帧状态（不改向/不加速/不喂 tracker/不清 pending，pending 由 `_effective_dir` 自然失效）、S27 盲帧猜头排除上帧身体格（无新橙格回退上帧蛇头）；25 马赫 —— M21 事件按 y 降序 + DP 首事件步长 `CAR_Y−y`（不再为远处时钟无视近锥横跨 2 道；无敌期纯锥事件不参与规划）、M22 闭环目标统一相邻整数车道 + 急闪覆盖冷却、M23 车锚跳变确认加等速一致 + `analyze` 后按车道差平移锥/道具车道、M24 HUD/结算 OCR 后台线程化（主循环不再停帧 0.18–0.37s）+ `_timer_release` 收紧至 0.008s。M3 代码默认关闭保持不变；M7 单向判定延后；S6/H4/BOOST_MIN_HOLD_S 搁置。**注意：改完必须彻底退出并重启 ZZZ-OD**。详见 `docs/设计方案.md` §27、`docs/校准指南.md` §10.9。

**0.3.9 真机修复四（12-21 19:25 蛇 3500 绕豆自堵 / 19:26 25马赫 3755 撞锥，两局实跑 830d741）**：蛇对蛇 —— S21 提前一格（lead）决策（ring 实证转向键晚一格生效：在 `shift_state_one_cell` 模拟的下一格盘面上做决策，追豆不再漏一格绕圈，`_cmd_lock_cell` 记 lead 格、去掉非 hot 的 phase 上限门）、S22 `_vision_safety` 只判单个最可信朝向（头-颈位移 > 门控朝向，眼向不再参与；`safety_turn_one`；`safety_cell_blocked` 尾格放行）、S23 盲帧猜头改「最长简单链 + 离上帧头最近」（不再只信端点把尾巴当头）、S24 `high_score` 目标 ≤6 格不加速；25 马赫 —— M17 紫锥第二段 S 下限 110→150 + `MACH25_CONE_MIN_FILL=0.35`（载入用户附图：怀表边缘假锥消失、真锥全保留）、M18 贴边保护重写（只有进入最外侧车道外半区才拦，`MACH25_STEER_EDGE_MARGIN` 0.05→0.45，-1.20 放行）、M19 松手回到定稿「闭环到位优先，0.20s 最小按住、MAX=0.30 兜底超时」+ `_apply_steer` 用 `action.target_lane` + 去掉惯性段按键未生效误报、M20 每帧环形缓冲落盘 `mach25_ring_*.json` + 动作日志带近锥 + 代码戳纳入 brain/vision/palette。**注意：改完必须彻底退出并重启 ZZZ-OD**。详见 `docs/设计方案.md` §26、`docs/校准指南.md` §10.8。
