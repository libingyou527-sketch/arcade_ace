# ZZZ-OD 插件：电玩店街机大师（arcade_ace）

面向 [ZZZ-OD（绝区零一条龙）](https://github.com/OneDragon-Anyone/ZZZ-OD) 的第三方应用插件：自动游玩六分街「金手指电玩店」的四款街机小游戏，核心目标是**拿高分、做成就**。

作者：[libingyou527-sketch](https://github.com/libingyou527-sketch) · 仓库：<https://github.com/libingyou527-sketch/arcade_ace>

| 小游戏 | 插件内策略要点 | 主要成就路线 |
| --- | --- | --- |
| 蛇对蛇 | 运动模型（`SnakeTracker`）按格周期推进蛇头，视觉只做校正；食物/道具需连续 2 帧确认（彩虹蛇身/高光不算），敌蛇按紫色单独加固成障碍；洪泛空间 + 食物最短路 + 死路规避 + 冲长度/加速；可选「短小精悍 / 禁止通行 / 冤家路窄」专用送死 profile | 单局 50 万~3000 万分、长度 20/40/60/90/120、单次加速 10s~120s 等 |
| 噬魂犬3 | 逐列下挖软块、悬空落块与顶部掉块闪避、无敌块四次未破即拉黑、斯巴达块五次吸取击碎（唯一通路是斯巴达也照打）、距离层只在百层整解锁、地刺永不踏入、能量见底就地挖块回能 | 深度 100~1000 米、艳色石榴、累计灵魂块等 |
| 25马赫 | 透视车道 + 动态规划选通道 + `safety_dodge` 贴脸保命；**选车页按 J 确认 + 开局门禁**（左上角没出现倒计时就一帧方向键都不发，杜绝在选车界面切车）；近场/车头/静止/形状四重假锥过滤；吃时钟/加速、迟滞防抖；选车只在已解锁车辆里挑 | 各角色 1 分钟/20000 分/无敌、累计分数、特殊成就 |
| 怪奇旅伴 | 俯视角风筝走位（自动攻击）+ 商店 OCR 自动购买 / 有节制刷新 + 选人自动化，六套流派 profile | 各探梦者通关难度 5、波次/金币/旅伴类成就 |

机制、架构、自检记录见 [`docs/设计方案.md`](docs/设计方案.md)；四款游戏的情况分支与高端操作策略见 [`docs/高端策略.md`](docs/高端策略.md)；逐条成就对应配置见 [`docs/成就路线.md`](docs/成就路线.md)；真机阈值/键位校准见 [`docs/校准指南.md`](docs/校准指南.md)。

## 安装

1. 将本仓库以插件形式导入 ZZZ-OD（仓库根目录下唯一的插件包目录 `arcade_ace/` 会被识别，内含 `plugin.json` / `factory.py` / `const.py`）。
2. 在 ZZZ-OD 的「应用设置 → 电玩店街机大师」中确认开关、键位与各游戏 profile。
3. 启动前请保证角色处于大世界或电玩店任意菜单/准备页（插件启动即识别当前页面，已在电玩店时直接走最短路径；仅在大世界时传送到六分街电玩店）。

## 配置速览

- **通用**：四游戏开关、每款局数、今日已完成跳过（默认关，便于反复刷成就）、应用总时长上限、保存调试帧、实时操控强制前台键盘。
- **键位**：`key_up/down/left/right`（默认 `w/s/a/d`）、`key_attack`（默认 `j`，蛇加速 / 噬魂犬挖掘）、`key_jump`（默认 `k`，噬魂犬跳跃，可改 `space`）。
- **蛇对蛇**：`snake_profile`（`balanced / high_score / boost_marathon / short_life / crash_wall / crash_enemy`）、单局上限、行列数（0=自动）。
- **噬魂犬3**：`hounds_profile`（`depth / pomegranate / safe`）、单局上限、能量告急阈值、深层激光规避。
- **25马赫**：`mach25_profile`（`high_score / pacifist / first_crash / invincible_hunt / survive`）、单局上限、车道数、选车切换次数。
- **怪奇旅伴**：`brigade_profile`（`balanced / cabbage / treasure / king / purple / oldkid`）、目标探梦者、自动购买、每波最大刷新次数、单局上限。

## 运行记录

每次一局结束后会写入 `best_scores`（历史最高分）、`stats`（按天统计，保留最近 14 天）与 `records`（最近一次退出原因 + 时间），可在应用运行记录中查看；`skip_if_done_today` 开启时当天成功后自动跳过。

**任务顺序**：每款游戏的局数按设置生成队列，再按「上次游玩时间」升序重排 —— 从没玩过的排最前，刚打完的排最后。这样中途停掉重开应用，也不会又从头去打刚玩过的那款（旧版固定按配置顺序，日志里看起来像在循环刷同一款）。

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
└── tests/                      # 纯算法与结构单元测试
```

## License

MIT