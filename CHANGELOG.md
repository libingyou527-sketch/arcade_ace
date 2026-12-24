# 更新日志

本文件保留面向真机迭代的详细修复记录；更早的机制与版本记录见 [`docs/设计方案.md`](docs/设计方案.md) 与 [`docs/校准指南.md`](docs/校准指南.md)。

## v0.4.0

> 正式发行版：版本号由 `v0.3.31` 升级为 `v0.4.0`（versionCode 53），并发布 GitHub Release `v0.4.0`（`arcade_ace.zip`）。25 马赫仍属测试性质，详见 README 说明。

- 本版本汇总 `v0.3.23`–`v0.3.31` 的全部累计改动，重点包括：噬魂犬 H40–H70（双蓝火刺砖机关、透明保护格与安全横向逃生、斯巴达/石榴识别区分、横移失败拉黑与探针、挖掘无进展看门狗、H57 gap0 紧迫逃生长按重试、H62 掉命恢复、H67 已发键无进展升级、H69–H70 H67 判定修正与安全跳闸），25 马赫 M71–M104（横格优先避让、目标承诺与提交锁、制动延长与禁刹重定向、加速段提前触发等），以及蛇对蛇和怪奇旅伴的多轮真机修复。
- 验证：全量单测 513 项 OK；AST 62 文件 0 错；`validate_plugin.py --strict` 通过；全部历史 ring（120 份，共 5406 帧）brain 回放 0 异常；发布包按插件工具 `build_zip.py` 构建并通过 `validate_plugin.py --zip ... --expect-tag v0.4.0` 校验。

## v0.3.31（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H69–H70（H67 无进展判定修正 / 升级跳落点安全）

- 背景（v0.3.30 真机 103.4s 局，三条命均与 H67 直接相关）：H67 把正常滚屏下挖 `dig_down/dig_soft`、`drop/falling`、斯巴达连击后的换招等误计为「发键无位移」，整局 72 次触发 H67，其中 61 次升级 `jump_right`、11 次 `jump_left`；第一/二命被升级跳送进头顶紧贴悬块/无支撑列后无法横移，第三命因频繁打断下挖把深度 77→99 拖了 18s、能量耗尽。
- H69：进度签名改为 `(狗位置, 深度, 挖掘目标是否已变可走)`；狗位置/深度前进、横挖目标从实体变可走任一成立即清零重新计时（只记目标可走布尔值，不记 R/W/B 精确类型，防 OCR 闪烁反复清零）。只统计 `move_left/move_right/dig_left/dig_right`；`dig_down` 交 H53 落点看门狗、`drop` 交 H60 挖掘探针，均完全退出 H67；`wait` 仅处理 `stuck_wait`，不抢 `overhead_cornered`。阈值由 `0.40s / 2 次` 放宽为 `0.70s / ≥2 次`，升级后冷却由 `0.55s` 提到 `0.90s`（覆盖 `jump_commit` 0.55s 与落地恢复）。保留 H57 gap=0 紧迫逃生长按优先权；保留斯巴达/百层原地连打排除；H62 掉命时 `_h67_reset` 同时清进度签名与新状态。
- H70：新增 `HoundsBrain.h67_jump_side_safe(state, r, c, step)` 检查升级跳目标侧落点：仅允许「同行相邻格可走/透明格且下方有实体或透明格支撑」（防跳孤立柱）或「相邻 1 格高实体块顶且顶格可站、上方安全」（保留 H48）；统一拒绝抖动列、振荡禁列、刺/陷阱邻格、已拉黑目标格/跳方向、落点上方 gap≤1 可落块或未知占位。`sent_no_move_escalation_action` 增加可选 `left_safe/right_safe`（默认 True 保持旧调用兼容），原方向不安全才尝试另一侧，两侧均不安全返回 None、不升级跳；H53 方向键拉黑不连带否决同侧安全跳跃。预期第一/二命两处 `(4,5)→(4,6)` 与 `col6→col5` 均因目标列上方 gap=0 / 下方无支撑被拒，狗留在原地继续下挖/换路。
- 单测：更新 H67 纯函数断言，新增 H70 目标侧安全判定（有/无支撑、gap0/1/2、未知占位、抖动/刺/拉黑/振荡/越界、H48 块顶、透明格、两处死亡落点），新增 `tests/test_soul_hounds_h69.py` 操作层 H69–H70 状态机（dig_down/drop/wait/jump 不计入、横移 0.70s 门槛与 0.90s 冷却、深度/目标变可走清零、斯巴达排除、原方向不安全换侧、两侧不安全不跳、stuck_wait 可升级 / overhead_cornered 不抢、H57 pending 优先）。
- 25 马赫：本轮确认最新一局最后失败为车锚丢失/盲态持续约 1.9s（`anchor_ok=False` 期间车锚/车道冻结、hazards 清空，恰逢近锥逼近仍直行撞击），按约定本轮不修改 25 马赫代码。

### 验证

- 全量单测 513 项 OK（原 504 项 + 新增 9 项）；AST 62 文件 0 错；`validate_plugin.py --strict` 通过；全部历史 ring（120 份，共 5406 帧）brain 回放 0 异常；本地版本 v0.3.31 / versionCode 52（测试版，未提交/未推送/未发版）。

## v0.3.30（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H65–H68（护盾安全横向逃生 / 抑制语义拆分 / 已发键无位移升级 / 低能量保命）

- H65：取消护盾内固定 0.9s/1.6s 定时离场与「无条件等待压过横向逃生」。头顶 gap≤1/未知/抖动/确认下落时，先检查左右相邻列是否存在「可走/透明格、目标列上方无悬块或未知占位、非抖动/刺/陷阱邻格、未被拉黑」的安全列；有则立即 `dodge_drop_shelter`（操作层 180ms 长按）横向逃生（即使 confirmed falling 也先横向逃）；左右都不可逃才留在透明格等待，不设强制离场。能量≤warn 且无安全横移出口时，才尝试向下落/挖一格（`shelter_energy_exit`），绝不横向送死。保留 H49 透明格保护、H55/H57 低能量退场、H60 看门狗、H61 滚屏清缓存、H62 掉命恢复、H63 安全闸、H64 提交锁。
- H66：`note_action_suppressed` 改为纯 deferred 语义：H1 压住、最小出招间隔、横移 busy/节流、挖掘重试节流、无狗、掉命恢复窗口等「未真正发键」只清待发标记/长探针 pending，不再写 `suppressed_until`、不再写 `_dig_long_cooldown_until`，避免反复冻结 H60 看门狗；被压住的长探针仍不计 `long_sent`/`_dig_long_counts`/不拉黑，下一帧可立即重新请求。
- H67：操作层新增跨动作「已发键但狗位置不变」跟踪（不被 move↔dig 换招清零）：同格 0.5s 内已发 ≥2 次键（≥0.40s）仍无位移 → 不再重复同键，升级 `jump_right/jump_left/jump`（`sent_no_move_escape`，优先同方向跳离；向下挖/等待卡住优先向有空间一侧跳）；该升级绕过 `executor_ignores_wait`，优先于 `stuck_wait`；0.55s 内不连续升级，正常移动/掉命自动清零，不永久拉黑；斯巴达 5 连击/百层石块原地连打不计入。ring 执行诊断新增 `sent_no_move` 与 `dog_pos`。
- H68：能量≤15% 时，相邻石榴安全闸允许忽略「目标列上方近期刚变化」的 `change_above`，但 gap≤1 悬块、未知占位、下落记忆、恢复窗口仍拒绝；记录 `_pomegranate_reject_reason` 便于验证。低能量 `energy_dig/explore_dig_down` 遇同一目标已拉黑或同一目标 ≥2 次无进展尝试时禁止继续乱挖。
- 单测：更新 H49/H59/H61/H62 旧断言到 H65/H66 新语义，新增 H65 护盾安全横向逃/双侧堵死留盾/低能量向下退出、H66 被压住探针不写冷却可重发、H67 升级方向纯函数与斯巴达/百层排除、H68 低能量石榴仅放宽 change_above 与重复无进展挖掘拒绝。

### 25 马赫 M101–M104（禁刹重定向 / 轨迹禁刹 / 提交迟滞+速度锁 / 加速段提前触发）

- M101：`_rung_action_to_control` 中只要有碰撞锥且禁刹会让动作返回 0，不再原地保持：按 `m101_redirect_side` 立即朝净空侧输出有效转向（优先原目标侧；该侧贴动态边界则换另一侧；两侧都窄选空间更大侧；`brake_redirect`），贴边护栏优先。
- M102：rung dodge 宽口径禁刹不再固定 1.25 道/0.85s 一刀切，改 `brake_trajectory_cone_threat` 轨迹判定：仅当按刹车方向后 TTC 内预测落点与锥横向重叠 ≤0.45 道且 TTC≤0.45s 才禁刹；TTC<0.12s 已快擦过车头或横向 >1.0 道的锥不参与禁刹；保留原 M90 窄口径；锚丢失时退回 M90 保守逻辑，不做轨迹推断。
- M103：所有 rung dodge/no_safe/preempt 按下都记录提交方向/目标并锁 0.55s；旧方向仍清锥（`m103_commit_target_clear`）且目标变化≤0.25 道不重算方向；当前横速 |v|≥1.0 且指向提交方向时 0.5s 内不反向翻边（`_speed_lock`），除非提交侧出现 `_rung_commit_swept_dead` 新近锥（y≥0.58 或预测压线）；锁内旧方向未扫死时保持提交方向而非返回空操作。
- M104：仅 `_accel_phase` 内把 M96 触发从 y≥0.65 提前到 y≥0.52，且满足「预测 TTC≤0.45s 内横向重叠 ≤0.45 道」或「横速正朝锥侧且间距<0.65 道」（`m104_early_trigger_hazards`）；目标仍按 M99 同侧清锥线与 0.75 清锥线；最小位移不足时可用「横向速度从反向翻为指向按住方向（≥0.30 道/秒）」作为松手判据之一；M91 对 boost≥398 反向延长上限 +0.20s，仍受动态边界/贴边护栏约束；250 普通段不启用提前触发。
- 单测：新增 M101 禁刹重定向与贴边切换、M102 轨迹禁刹（同车道刹车留锥线/快擦过多锥排除/朝锥侧禁刹/远离允许）、M103 提交目标仍清锥、M104 加速段提前触发过滤 4 项。

### 验证

- 全量单测 504 项 OK（原 497 项 + 新增 7 项/更新旧断言到新语义）；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；全部历史 ring（116 份，共 5257 帧）brain 回放 0 异常，本轮 6 份死亡 ring 回放无长 `shelter_hold`/无 `brake_suppress` 原地动作；本地版本 v0.3.30 / versionCode 51（测试版，未提交/未推送/未发版）。

## v0.3.29（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H61–H64（护盾独立计时 / 无响应帧不记账 / 贪吃安全闸 / H55 提交锁）

- H61：`_maybe_reset_scroll_caches` 不再用 `diff>=4` 清坐标缓存，改为「深度变化 / 整盘行同向平移一致 / 全盘 ≥35% 格改写」才清；局部落块/金币闪烁不再误清拉黑与 `_shelter_hold_since`（修复第三命 Depth75 在透明护盾里被假滚屏重置护盾计时、0.9s 静态退场永不触发而掉命）。护盾内正上方格另设独立稳定计时：连续 ≥0.4s 不变且无新鲜抖动/下落记忆/未知占位 → 按静态悬块处理，0.9s 退场；真实抖动/下落/下落列记忆时继续留盾，但保留 1.6s 硬上限；低能量沿用 H59 立即退场。
- H62：掉命瞬间清 H57/H58/H60 临时状态并给 0.25s 恢复窗口；`dog=None`、不稳定帧、恢复窗口内不调用 `note_move_failure`、不推进 `_dig_watch`、不发送/记账探针。操作层提前返回（H1 压住、最小出招间隔、横移 busy/节流、挖掘重试节流、无狗、掉命恢复）统一回调 `note_action_suppressed`：被压住的 H60 长探针不置 `long_sent`、不计 `_dig_long_counts`、不拉黑，并短退避 0.3s + 同格冷却 0.5s。H57 长按重试改为「首次按住时长 + 0.12s 仍无位移」才触发、同方向 0.8s 最多一次、狗到达目标列/换动作即取消；H60 长探针加 1.0s 同格冷却，同格第 2 次长探针仍无进展拉黑 3.0s。
- H63：`_adjacent_collectible_action` 即使 `allow_unsafe=True` 也走安全闸：目标格正上方 gap≤1 悬块/未知占位、目标列上方 3s 内有过格类型变化、目标列有 H56 下落记忆、掉命恢复窗口或护盾刚消失 0.5s 内一律拒绝；仅上方 gap≥2 静态悬块允许 100 层前「吃一口就撤」；保留 H23/H52 道具优先与不吃 OTHER。
- H64：`_escape_overhead` 二段逃生（H55）与 H34 振荡禁列联动；选定方向后 0.45s 提交锁，旧侧仍是合法选项时不反向；同行 1.0s 内往返 ≥2 次后禁止走回刚刚离开的那一列，交给下方 `flash_down` 优先下落/下挖；不选被拉黑或越界列。
- 单测：新增 H61 局部闪烁不清护盾计时 / 整行平移仍清缓存、H62 掉命清状态与恢复窗口内不记账 / 被压住长探针不计数、H63 目标列正上方刚变化拒吃 + gap2 静态可吃、H64 二段逃生提交锁与多次往返改向下 7 项。

### 25 马赫 M98–M100（M96 限加速段 / 同侧清锥与最小位移 / 制动护栏与翻转锁）

- M98：`rung_dodge_m96_near` 与长失锚 M96 盲避让只在 `_accel_phase=True`（速度≥350 或 1s 抬升≥40 且≥280）启用；250/普通段完全交回 M76/M83/M90/M91 原逻辑（修复 v0.3.28 在 250 全程未加速局 09.547 误触 M96 并在锥右侧反向选左穿过锥中线、10.415 撞锥）。
- M99：`m96_near_cone_escape_target` 只选车当前所在侧：`lane ≥ cone.lane+0.15` 只右、`lane ≤ cone.lane-0.15` 只左；几乎压在锥中线（差 <0.15）才按左右边界余量选侧；目标必须离锥 ≥0.75 道且同向移动 ≥0.18，边界压死清不开返回 None（不再用 `x+clear` 兜底）。`steer_progress_ready` 容差提前放行只在起始已在容差内或默认 `min_progress` 时生效，M96 的 0.55 必须真实位移达标。
- M100：rung dodge 目标的横向过冲刹车改用宽口径 `brake_side_cone_threat(wide=True)`（横向 1.25 道、TTC 0.85s，含刹车侧相邻锥道），预测越墙时仍贴边护栏优先；`_apply_steer` 按下 rung dodge 时记录方向/目标/0.35s 提交锁，`_rung_action_to_control` 在锁内且旧目标未被近锥扫掠判死时禁止过冲预测反向刹车（返 `_flip_lock` 保持原目标）。
- 单测：更新 M96 旧用例为 M99 同侧规则（右侧锥只能向右、边界清不开返回 None、近中线按余量选侧），新增 M99 容差提前放行必须真实位移达标、M100 宽口径相邻锥道刹车威胁 2 项。

### 验证

- 全量单测 497 项 OK（原 487 调 2 项旧断言 + 新增 12 项）；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；全部历史 ring（108 份，共 4959 帧）brain 回放 0 异常；本地版本 v0.3.29 / versionCode 50（测试版，未提交/未推送/未发版）。

## v0.3.28（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H58–H60（横移失败目标格拉黑+探针 / 能量感知护盾退场 / 挖掘无进展看门狗）

- H58：操作层上报横移未生效（连续失败 2 次或 H57 长按后仍失败）时，`note_move_failure` 将具体目标格拉黑 2.0s，邻格道具/寻路/逃生均不再往该格撞（Depth173 左侧 I 进不去仍无限 `move_left`）；目标格为 COIN/OTHER/SPARTAN_CRACKED 或 3s 内刚从实体/地刺变为可走格时，下一帧补发一次 `move_fail_probe` 挖掘探针（探针目标同样只发一次，2.5s 冷却）。`soul_hounds.py` 在 `_stuck_count==2` 或 H57 长按后仍失败时上报。
- H59：透明保护格等待改为能量感知——仅「确认正在下落（头顶未知/抖动/帧间下落/头顶下落列记忆）」时无条件 `shelter_hold`；静态悬块下若能量 ≤ `energy_warn_seconds` 或已等待 ≥0.9s 则退出等待交回正常逃生/寻路，避免 Depth116/156 在护盾格把能量耗尽。护盾受击固化把狗挤到相邻格（上一格已非可走/透明格）时清护盾等待与旧横移/振荡上下文。
- H60：非斯巴达/百层/抬头挖目标连续挖掘 3 次或 ≥0.45s 无进展 → 发一次加长挖掘探针 `dig_long_probe`（0.14s，绕过重试节流）；探针后目标仍不可走则拉黑该格 1.5s（`_cell_dig_blocked`，寻路代价视为不可挖），斯巴达、百层块、抬头挖仍按 H47/H52 独立记账。
- 单测：新增 H58 横移失败拉黑+探针、近期变化格探针、H59 静态悬块能量低/超时退场但确认下落仍 hold、H60 普通块三次无效→加长探针→拉黑、斯巴达/百层不误伤 6 项。

### 25 马赫 M93–M97（加速段预测松手 / 动态可达边界与最小清锥 / 压边优先 / 近锥紧急清锥 / 压边冻结诊断）

- 证据（18:02 局，126 帧）：19.232 车速 398、车道 0.91、近锥 `(-1.9,.84),(-0.7,.58),(+0.1,.51),(+0.6,.48)`，右打目标 2.0 按住 0.34s 到 1.44 后松手仍滑到 1.64；随后车锚 x 冻结（M92 误报撞击）、右打多次无效；紫屏后 28.375 重捕获 lane=-0.94 近锥 `(-0.7,.73)` 仅 0.24 道，左打只按 0.11s 判到位松手，31.03 撞锥结束。
- M93：加速段判定 `m93_acceleration_phase`（速度≥350 或 1s 内抬升≥40 且≥280）；加速段预测 tau=0.12、到位容差 0.14，单次按住上限收紧到 0.22s；普通 <350 且未加速段仍保持 M44/M52 原 tau/容差/延长逻辑。
- M94：`m94_compact_dodge_target` 将闪避目标从盲选 2.0 收紧为刚好清出最近侧锥的最小清锥线（锥+0.75 道）并夹到动态可达边界；向外按住 ≥0.18s 无位移连续 2 次学到实测压边，动态边界向内收 0.15 道供控制/贴边/延长共同使用。
- M95：M90 的「禁朝锥侧刹车」改为在动态边界上按当前 tau 预测；预测越墙/已压动态边界时贴边护栏优先，允许回中，且 M73/M91 不得再向外延长按住。
- M96：重捕获/贴脸近锥（y≥0.65 且横向重叠≤0.75 道）覆盖为 `rung_dodge_m96_near` 最小清锥目标，并强制真实位移 ≥0.55 道才允许判「到位」松手（修 28.375 只按 0.11s）；紫屏退出后 0.8s 内长失锚重捕获只需 2 帧一致；长失锚期间若视野仍有 y≥0.68 贴脸近锥，允许每段失锚仅一次限时 0.28s 盲避让。
- M97：M92 确认原因细分 `anchor_freeze_edge`（压边冻结，按边缘 0.45 道判定并收紧动态边界）与 `impact_cone`（车锚丢失/速度骤降/非边缘冻结），日志区分「疑似压边冻结」与「疑似撞击确认(impact_cone)」。
- 单测：新增 M93 加速判定/tau/按住上限、M94 动态边界与清锥目标收紧、M96 贴脸近锥清锥目标与最小位移、M97 压边冻结/撞锥分类 4 项。

### 验证

- 全量单测 487 项 OK（原 477 + 新增 10）；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；本局 4 份噬魂犬 ring + 25 马赫 ring 与全部历史 ring（73 份噬魂犬 + 31 份 25 马赫，共 4811 帧）brain 回放 0 异常；本地版本 v0.3.28 / versionCode 49（测试版，未提交/未推送/未发版）。
- 注意：25 马赫操作层（动态边界/加速松手/盲避让）通过纯函数单测与静态检查，实际按键效果仍需下一局真机日志验证；噬魂犬 H58–H60 的操作层联动已有单测，未见与 H13–H57 冲突。

## v0.3.27（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H54–H57（gap0 提交让位 / 二段逃生 / 头顶下落列记忆 / 紧迫横移长按重试）

- H54：头顶紧贴悬块（gap=0）且存在严格安全列主逃生横移时，H13 风险提交必须让位；gap≥1 静态悬块仍保留原提交抑制，避免 Depth116 乒乓回归。
- H55：gap=0 且无严格安全列时启用二段逃生——相邻列非刺/陷阱/抖动/未知悬格、目标格可走或一次可挖软块/百层块、目标列正下方也可走或一次可挖；reason=`dodge_drop_secondary`，优先级低于主选项，仍禁止抬头挖（H50/H52 不回退）。
- H56：同列头顶直接位 0.7s 内出现 `OTHER/COIN` 或“实块→EMPTY/HARD”跳变，即使当前读成 HARD/EMPTY 仍按 gap=0 确认威胁；看到新稳定实体/狗换列/滚屏/深度变化清除。
- H57：gap=0 紧迫 `dodge_drop` / `dodge_drop_secondary` 横移第一次未改变狗列时允许一次约 0.30s 长按重试；该次不调用 `brain.note_action`、不计入 H53 拉黑/phantom；ring 增加 `exec` 执行层 telemetry。
- 单测：新增 H54 提交让位、H55 二段逃生、H56 下落列记忆与清除、H57 资格判定 4 项；三份死亡 ring 回放显示：第一命旧 `dig_right` 改为横移逃生，第三命旧 `wait(overhead_cornered)` 改为 `dig_right(dodge_drop_secondary)`。

### 25 马赫 M89–M92（小尺寸近锥补充 / 禁朝锥侧刹车与密集提交 / 近锥反打延长 / 撞击诊断收紧）

- M89：`rung_ttc_conflict` 增加同车道小尺寸近锥盲区（y≥0.47、h≥0.025、`0.32<TTC≤0.65s`、`|lane-car_lane|≤0.95`）→ 横格仍报 12/far 时按 4 格近锥回退；下限刻意避开 M81 历史远锥 ttc≈0.30 样本。
- M90：`_rung_action_to_control` 在反打刹车侧存在 TTC≤0.70s 且落在撞击带内锥时禁止朝锥侧刹车，改松手滑行（若保留旧刹车键立即松开），但目标侧预测越墙时贴边护栏优先；密集多锥无严格安全道时按扫掠选侧后至少提交 0.35s，仅新侧被 M87 扫掠判死且该侧有 TTC<0.30s 锥时允许提前翻边。
- M91：近锥保护/制动保护下，反打方向实际位移未达 0.30 道时，即使反向残留速度已 <0.8 道/秒（实局 -0.42）也不按 M46 提前松手，延长到开始朝按住方向移动或 `max_s+0.26s` 上限；普通转向仍走 M46。
- M92：疑似撞击改为单帧诊断事件，不再锁 0.6s；单帧车道跳变只记候选，后续 0.35s 内出现车锚丢失、车锚 x 冻结、或速度骤降 ≥40km/h 才确认 `impact`；`mach25.py` ring `rung_conflict` 传入当前车 lane。
- 单测：新增 M89 同车道小锥与 M81 保护、M90 刹车侧锥判定与密集提交/应急解锁、M91 实局衰减期延长、M92 后续证据确认 5 项；最新 ring 关键帧回放显示 M89 在 13.2–13.7s 即把右道小尺寸远锥判为冲突，策略由旧版向右改为向左避让。

### 验证

- 全量单测 477 项 OK（原 468 + 新增 9）；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；本地版本 v0.3.27 / versionCode 48（测试版，未提交/未推送/未发版）。
- 噬魂犬三份死亡 ring 与 25 马赫最新 ring 关键帧已回放核对；实际真机效果仍需下一局验证。

## v0.3.26（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未提交/推送/发版，待确认可控后发布。

### 噬魂犬 H51–H53（跳墙提交锁 / 抬头挖安全闸修正 / 无进展看门狗与终局诊断）

- H51 跳墙提交锁：`jump_left/jump_right` 发出后记录 `_jump_commit`（起点、落点 `(r-1,c±1)`、方向、0.55s 上限）；重放过渡帧狗被视觉投影到墙格/上格时只返回 `wait(jump_commit)`，不发反向键打断（修复 16:32:19–38 Depth151 反复 `jump_right→move_left` 循环）；到达落点提前解除；仍在起点且出现头顶未知/抖动/刺砖/激光立即威胁时允许中断逃生；超时按 H48 三次短拉黑处理。
- H52 抬头挖安全闸（修正 H50 方向写反）：`dig_up` 仅允许「正上方紧贴明确普通软块 + 本帧确认抖动 + 狗位连续 2 帧在同一格 + 左右/下方均无逃生出口 + 非透明保护格」；彻底禁止对 `OTHER/COIN/未知格` 抬头挖（修复 Depth116/172 头顶从 `.` 变 `I/O` 后连续上击 40ms～0.5s 掉命）；同一头顶格最多连续尝试 2 次，未破坏则 `_overhead_spent` 短冷却 2.5s 改跳/改路，保留三重判断与 H14 6 次兜底。
- H53 无进展看门狗 + 诊断：
  - `drop` 发出后约 0.45s 狗格和深度均不变 → 把正下方 `(r+1,c)` 记入 `_drop_phantom`（2.5s，深度变化/滚屏清空），直接下落与寻路不再把它当可落目标；修复 16:31:20–43 Depth106 约 22s 只选 `drop(falling)` 无动作进展。
  - 横移同格同方向连续 3 次失败且画面仍显示可走 → 0.8s 短拉黑外再加 2.5s `_phantom_move_until` 由 `_edge_blocked` 生效，强制换挖/跳/等；**不自动反向**（保 M31）。
  - `soul_hounds.py`：非 wait 动作每 2s 心跳日志；同 `(kind,reason,dog,depth)` 持续 ≥1.2s 打长卡 warning 并每 4s 限频落 `stuck` ring；`finish()` 任何结束路径强制写 `ended_final` 终局 ring（补 lives1→0 缺口）。
- 单测：更新 H50/M31 旧断言为新 H52/H53 语义，新增 H51 提交锁与威胁中断、H52 抖动软块 2 次上限、H53 drop 假可落与深度清空用例；最新两局历史 ring 带记账回放确认 `OTHER/COIN` 不再 `dig_up`、横移 3 次后进入 `stuck_wait/overhead_cornered` 而非继续无效左移。

### 25 马赫 M86–M88（横格越近越远交叉校验 / 目标道未来占用 / 兜底门槛细分与撞击诊断）

- 证据（16:33:33–56 局，23.3s，得分 6346）：撞前左锥 lane=-1.16、y=0.577、h=0.052、TTC=0.40s，横格却 `8.68→9.34→10.02→11.87→12`（越近越远），全程被当 >7 格远锥；16:33:53.715 单帧车道 -0.78→-0.45、横速 +4.09 系撞击弹开，随后 53.921 车锚丢失进入长盲态。TICK_MACH25=0.005s 已是最快档，实测 15–18fps/抓屏 31–47ms，本轮保持频率不换。
- M86 横格可信度校验：`rung_approach_unreliable` —— 锥 y 增大（靠近）但横格单帧增加 ≥1.5 或从 ≥4 格骤降 ≥45% 标记 `rung_unreliable`，本帧不喂横格回归；`rung_ttc_conflict` —— 横格 >7/far 但 `eff_y≥0.55`、`h≥0.04` 且 `0<TTC≤0.55s`（或横格非单调且 eff_y≥0.62）时不允许按远锥洗白，按 `M76_FALLBACK_DIST=4` 格近锥处理；保 M81：真正远锥 y<0.55/小尺寸仍按 clamp 12。
- M87 目标道未来占用 + 提前解锁：`predicted_sweep_blocked` 用当前横向速度做 0.25s 惯性预测（位移限幅 1.5 道），若滑行区间进入近锥碰撞半宽 0.95 且比当前更深入 → 过滤该候选道；`rung_adjacent_safe_lanes` 与 `_rung_least_bad_target` 均跳过被扫掠占用的候选（全不可用保持当前道制动）；目标锁旧目标 `old_clear≤5` 或未来被占用即 `old_forced`，可提前解除 M76 0.35s 锁（含 M84 反向锁例外），无 forced 时 M84 反向锁不变。
- M88 兜底门槛细分 + 撞击诊断：横格尺无效时 0.50–0.56 仍要求 `h≥0.06` 挡噪，0.56–0.60 放宽到 `h≥0.04`（真实锥样本 y=.577/h=.052 原先被 0.06 卡掉），<0.68 仍要 `h≥0.035`；`mach25.py` 接入 `rung_unreliable`/`rung_conflict`/`impact` 到 ring，单帧车道跳变 ≥0.22 且横向速度反号/突增 ≥2.8 记「疑似撞击」warning（仅诊断不改控制）；M85 120–350ms 短失锚保命不变、长失锚仍盲态。
- 单测：新增 M86 冲突/非单调/M81 不回归、M87 扫掠禁止与候选过滤、M88 门槛细分 5 项；最新 ring 关键帧回放：M86 冲突触发后左锥按 4 格近锥处理，目标锁 -1 在撞前被强制解除并转为向右避让。

### 验证

- 全量单测 468 项 OK；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；本地版本 v0.3.26 / versionCode 47（测试版，未提交/未推送/未发版）。
- 注意：本轮 25 马赫撞前左锥在环记录中直到撞前 0.1s 级才以 y=.577 出现，若视觉更早完全漏检，仍无法仅靠策略消除；下轮需结合新 `rung_conflict/impact` 字段核对识别与制动实测。

## v0.3.25（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未推送/发版，待确认可控后发布。

### 噬魂犬 H46–H50（出招间隔 / 斯巴达看门狗 / 跳墙 / 透明保护格 / 抬头挖安全闸）

- H46 `wait` 不刷新出招时钟：`hounds_brain.executor_ignores_wait`；`soul_hounds._maybe_execute` 对 `wait` 直接返回，不调用 `_mark_executed`，修复 65ms 交替 `dig_right/wait` 永远等不到 0.11s 间隔、第 5 下被饿死（Depth156 能量耗尽掉命）。
- H47 斯巴达失败看门狗：初始裂纹 C 打 1 下未清 → 升级 5 连击；打满 5 下连续 2 帧确认仍未清：若封路口袋有更优出口则立即 0.9s 短冷却让位，否则允许再打一周期，连续 2 周期仍失败再短冷却（不永久拉黑，保留 H22）。
- H48 跳墙：新增 `jump_left/jump_right` 边与 `climb_jump_left/right` 动作，邻格为实体块且落点为空格时翻越；连续 3 次同格同向失败短时拉黑（Depth146 三面无敌块卡 12 秒）。
- H49 透明保护格：`HoundCell.SHELTER=15`，四边亮白描边 + 内芯透空判定（杂质上限只看内芯，避免银币掩码与白描边重叠一票否决）；狗在格内标 `dog_sheltered` 并输出 `shelter_cells`；保护态遇落块/抖动/下落威胁 `wait(shelter_hold)`，消失需连续 2 帧确认；逃生优先相邻透明格，透明格计入可行走且阻挡下落块。
- H50 抬头挖安全闸：`_escape_overhead(allow_dig_up=)`；仅稳定帧、无抖动、头顶 gap0 已确认下落且为软块/OTHER/COIN 才允许 `dig_up`，不稳定/帧间下落只闪避不抬头挖。
- 单测：新增 H46–H50 8 项、H49 透明格视觉 3 项；Depth156 ring 21 帧带记账回放：首周期右打第 5 下后确认未清 → 立即短冷却 (4,3) → 改挖左出口 (4,1)。

### 25 马赫 M81–M85（远锥 clamp / 兜底去反转 / 最不坏邻道 / 惯性预测 / 短失锚收紧）

- M81 横格尺有效时远锥（>12 格，如 13.42）clamp 到 12 并标 `rung_far/rung_valid`，不再清零回落 y/TTC 兜底；已被横格尺评估但 dist=0 的锥返回 None，绝不回落兜底误判近锥。
- M82 y/TTC 兜底加地平线噪声门槛：`eff_y<0.50` 按未知远；`0.50≤eff_y<0.60` 要求 `h≥0.06`；`eff_y<0.68` 要求 `h≥0.035`；满足后才按 `y≥0.68` 或 `TTC≤0.45s` 判近锥。
- M83 无安全邻道时不再交 `plan_lane` 救援：`_rung_least_bad_target` 在当前道与相邻道中选横格余量最大者；都不比当前好则保持当前道（`rung_no_safe_keep`），主循环只要有 `rung_action` 就直接执行，杜绝 +2.0→-1.91 翻转。
- M84 惯性预测与反向锁：候选评分按 0.12s 车道速度预测位置计距并保留贴边罚分；旧目标仍安全（>3.5 格）时禁止反向翻转。
- M85 短失锚收紧：100ms→120ms 起步（120~350ms）且不在 M75 重捕获确认期；只允许真实横格锥（剔除 y/TTC 兜底假近锥）触发 `rung_dodge*`；ring 增 `shelter/spartan.fails/rung_far/fallback_reason/steer_hold_ms/lane_delta` 遥测。
- 单测：新增 M81–M85 6 项；15:52 局 ring 关键帧回放：第 51 帧 13.42 格远锥不再误避让（`rung_keep`），第 58 帧 0 道 2.22 格近锥 + 左侧 0.9 格近锥下选择安全右道 `rung_dodge`。

### 验证

- 全量单测 459 项 OK；AST 61 文件 0 错；`validate_plugin.py --strict` 通过；本地版本 v0.3.25 / versionCode 46（测试版，未提交/未推送/未发版）。
- 透明保护格阈值尚无真机 crop 校准，首次真机需看 `last_shelter_metrics` 与 ring `shelter` 字段复核。

## v0.3.24（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未推送/发版，待确认可控后发布。

### 噬魂犬 H45（头顶抖动块立即逃 / 风险兜底不进抖动列与 gap0 未知悬格）

- 证据（12-23 15:22–15:24 局，Depth169 第三命，`hounds_ring_1798010693018_lives1to0.json`）：狗在 (4,3) 封路口袋出口 col2；t=148.10s 风险兜底 `move_left` 进入 (4,2)，其正上方 (3,2) 紫块正在抖动（`shake=[[1,4,0.495],[3,2,0.495],[3,4,0.495]]`）；t=148.16–148.80s 连续 5 帧 `dig_down(dig_soft)` 挖 (5,2)；随后 (3,2) 紫块落下，t≈149.37s 生命 1→0。根因：`escape_overhead` 的 `confirmed_here` 只认 `unknown_above`，抖动块被 H13 风险提交压住，且 relaxed 兜底允许走进抖动列。
- 修复：
  - H45a 策略：`decide` 中 `shake_above = 同列上方有抖动块`，并纳入 `confirmed_here` 与 `immediate`，抖动块按确认下落绕过 0.9s 风险提交立即逃生；静态悬块（无抖动命中）仍保留 H13 风险提交，历史 Depth116 用例不回归。
  - H45b 策略：新增 `_relaxed_cell_unsafe`，`_edges` 在 `relaxed=True` 时也拒绝进入“同列上方有抖动块”或“上方 gap0 未知悬格”的格子（横移与下落均检查）。
- 单测：新增 H45a 抖动块绕提交逃生、H45b relaxed 不进抖动列 2 项；H13 原用例保持通过。

### 25 马赫 M76–M80（横格优先简化避让 / 目标锁 / 短失锚保命）

- 证据（12-23 15:25 局 9.6s、88 帧，得分 2226，`mach25_ring_1798010721826.json`）：t=7.27s 车锚丢失，7.40s 起 `anchor_blind_keep` 冻结到结束；失锚前车在连续车道 -1.21，7.53s 锥在 -2.01（横向差 0.80<0.95 已进入碰撞走廊）；旧 `plan_lane` 在 2s 内目标反复翻转 1.82→2→-2→-0.55→2→-2…，横速 -10~+10 道/秒甩动导致丢锚。
- 修复（用户确认：横格避让第一，安全才吃道具）：
  - M76 横格主尺避让门：新增 `hazard_lane_rung_distance / lane_rung_clearance / rung_lane_threatened`；优先用 `hazard.rung_dist`（横格尺 ok、conf≥0.45、0<d≤12），失效/低置信回退 y≥0.68 或 TTC≤0.45s 兜底；横向重叠用实时连续 `car_lane`（|Δlane|<0.95），不用四舍五入整数。
  - M77 优先级：`rung_priority_action` —— ① 当前车道 ≤5 横格有锥 → 左右相邻安全车道（≤7 横格无锥）中选最近、不贴边；② 两侧都不可用 → `rung_no_safe` 回当前车道中心制动/保持，不硬转进有锥车道（旧 `plan_lane` 仅在此时作为救援/诊断，目标车道为空才用兜底稳态）；③ 当前道无威胁但 ≤7 横格有锥 → 提前换相邻安全道；④ 当前道及目标道 ≤7 横格无锥才为时钟/加速道具变道；⑤ 其余回正当前安全车道中心。
  - M78 目标锁：横格目标锁存 0.35s；旧目标仍安全时，仅新候选安全余量多 ≥2.5 横格，或旧目标 ≤3.5 横格危险区（或旧目标已不满足 7 格安全线而新目标安全）才允许翻转。
  - M79 失锚保命：短失锚 ≤0.35s 且不在 M75 重捕获确认期时，按最后有效车道 + 当前帧锥仍触发 `rung_dodge` 则发一次横格避让（按住走既有闭环，最长到 0.35s / 原 max_s 先到者）；长失锚与重捕获待确认仍盲态不发键（M62/M75 不回退）。新增 `MACH25_BLIND_DODGE_MAX_S=0.35` 与 `_steer_short_blind` 放行标记。
  - 主循环接入：`mach25.py` 优先走 `rung_priority_action` 并复用 `lateral_control_steer` 闭环（不经过旧 M71 目标覆盖）；`rung_dodge/rung_no_safe/rung_blind_dodge` 标记 urgent；`brake` 判定改为 `reason.endswith('_brake')`。
- 单测：新增 M76 连续车道/兜底/已过锥、M77 选道与夹缝制动、道具安全门、M78 目标锁 7 项；并用 15:25 最新 ring 88 帧回放确认 7.40s 短失锚触发向 0 道右打避让、不再全程冻结。
- 验证（本地，未推送）：全量单测 442 项 OK、AST 61 文件 0 错、strict 通过；本地版本 v0.3.24 / versionCode 45（测试版）。改动后需彻底退出并重启 ZZZ-OD 验证；确认可控后再提交/推送/发版。

## v0.3.23（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。本轮仅本地实现与验证，尚未推送/发版，待确认可控后发布。

### 噬魂犬 H40–H44（双蓝火刺砖机关识别 / 邻格危险 / 自触发逃逸 / 延时保持 / 终局 ring）

- 证据（12-23 14:38–14:41 局，Depth216 第三命）：狗在 (3,4) 连续 `move_left(adjacent_item_left)` 不变列；新机制为 200 层以下 1×1 不可破坏双蓝火刺砖机关（暗体 + 左右对称亮青火心），旧视觉把机关块误判成可吃道具/普通块，狗站邻格触发尖刺后未逃。
- 修复：
  - H40 视觉：`palette.py` 新增 `HOUNDS_TRAP_CYAN_HSV/DARK_HSV/CYAN_MIN/CYAN_HALF_MIN/DARK_MIN/COMP_*` 等常量；`hounds_vision.analyze` 在金币/普通块/斯巴达/旧 SPIKE 之前，用格内中央区亮青占比 + 左右半区均衡 + ≥2 个青色连通火核 + 暗体占比 + 红/紫/金/银/硬纹上限判 `SPIKE_TRAP`，输出 `spike_traps=[(r,c,mask,ext)]`（视觉暂保守输出 mask=0，策略层按四向全危险）。新增视觉单测覆盖机关/普通蓝/普通紫三分类。
  - H41/H42 策略：`HoundCell.SPIKE_TRAP=14`；`HoundsBrain._update_traps` 维护机关记忆 1.2s、危险邻格、自触发保持 1.8s；踩入任何邻格下一帧 `_trap_escape` 立即远离开关横移（优先安全空格，其次一下能破的横挖、下落、竖挖、跳）；所有路径边/直接下落/吃道具/头顶逃生/支撑规划/口袋出口/强制 breakout 均避开机关及保持期邻格，危险格高罚分 600 仅作最后通路。
  - H43 状态：自触发保持期内四邻格 `deadly` 禁止再踏入；保持过期后仍保留危险记忆至视觉消失+记忆窗口。
  - H44 诊断/收尾：`soul_hounds.py` 传入 `spike_traps`、ring 新增 `traps` 状态、`trap_escape*` 加入紧急原因、字符映射 `X`；`_dump_ring(force=True)` 保证第三命归零/结算前最后一次 ring 落盘（不受 3 次限额吞掉）。

### 25 马赫 M71–M75（目标承诺安全窗 / 扫掠可达性 / 制动延长 / 横格稳健 / 失锚恢复）

- 证据（12-23 14:41 局 10.7s、87 帧）：7.53s 新锥→7.75s 目标跳 -2、车横速 -7.15；7.96s 起失锚 36 帧；8.29s 单帧恢复立即 left、8.35s 再失锚；7.53–7.88s 横格距离 16.19→10.66→13.57→6.95→5.26→5.51 单帧逆向跳增导致 TTC 回 0；38.609s right 刹车仅按 0.20s 即因 M46 反向滑行不延长松手（横速 -8.51）。
- 修复：
  - M71 目标承诺：`Mach25Brain.target_lane_clear_horizon` 要求旧目标车道未来 `1.0s` 无锥才允许主循环覆盖新规划目标；`plan_lane` 停留旧目标也要求全程 `et==inf`，不再接受 0.55s 外仍会撞的旧目标。
  - M72 扫掠可达性：`evaluate` 在撞锥时刻 `t_hit±0.08s` 三采样取最小余量；目标在 1.4s 模拟终点离目标 >0.55 道加软惩罚（不越过保命排序）。
  - M73 制动延长：新增 `brake_reverse_extend_allowed`；仅 brake/近锥保护、反向速度 >0.8 道/s 且未超 `max_s+0.26s` 时延长按住刹停，普通转向仍遵 M46。
  - M74 横格稳健：横格距离上限 12 格，超限无效；`fit_rung_approach` 对 ≥5 点序列剔除 1 个单帧跳增又回落的离群峰，4 点序列保持旧严格判据。
  - M75 失锚恢复：短失锚重捕获也需连续 2 帧自洽（长失锚 3 帧），确认前 `_anchor_blind()` 保持盲态不发键，禁止单帧假锚立即发方向键。
- 单测：新增 15 项（噬魂犬 H40–H44 逻辑 6 项 + 视觉 3 项，25 马赫 M71–M75 6 项）。

### 验证（本地，未推送）

- 全量单测 433 项 OK、AST 61 文件 0 错、strict 通过；本地版本 v0.3.23 / versionCode 44（测试版）。改动后需彻底退出并重启 ZZZ-OD 验证；确认可控后再提交/推送/发版。

## v0.3.22（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 噬魂犬 H35–H39（裂纹斯巴达 need=1 / 确认帧硬等待 / 封路口袋出口 / 吃道具不偏离出口 / 动作防打断）

- 证据（12-23 12:46 两局）：
  - `hounds_ring_1798001196552_lives3to2.json`：狗在 (4,4)，盘面 `PPHHH.S|.H....S|S.....P|S......|P..CD..|OHHHHHH|BPBBPBP|BBPPPPP|BBBBWSB`；下方第 5 行 H 整行封路，仅 col0 的 O（石榴）是缺口，row4 col3 为裂纹 C；旧逻辑把 C 按 5 下记账，打满 5 次画面仍显示 C 时 `_dig_cost` 临时返回 0 → fallback 触发 `_forced_breakout` 按 `_prev_dir` 选右侧死路，下一帧 `_sync_tracking` 拉回打斯巴达，每 60~130ms 交替 `dig_left/break_spartan ↔ move_right/breakout_side` 直到掉命。
  - `hounds_ring_1798001205555_lives2to1.json`：狗在 (4,0)，盘面 `.HHHHHH|.......|.....B.|H.BBWSB|D..PBPP|SH.HBHP|PSPSPSP|BBBBBBP|HPHPHBH`；5 连击/下落威胁期间动作被 fallback 抢拍，横移失败后仍反复尝试。
- 修复：
  - H35 裂纹斯巴达：`note_dig_executed` 首次记录若 `cell_type==SPARTAN_CRACKED` 则 `_spartan_need=1`（完整 S 为 5）；`_dig_cost/_spartan_need_for/_action_for_step/_spartan_combo_action` 全按 need 记账，未开打但盘面为 C 时寻路成本也直接按 1 计。打满 need 且画面仍非可走时 `_spartan_combo_action` 返回 `wait/spartan_confirm_hold`，排在 unstable/吃道具/fallback 之前；`_sync_tracking` 确认 2 帧后把 hits 重置到 `max(0, need-1)`（C→0、S→4）并保留 H22 永不拉黑。
  - H36 封路口袋：`_pocket_barrier` 向下 3 行找整行 HARD/SPIKE/无敌/blocked_layer 仅一列缺口的封路墙；`_probe_exit_options` 用 `_reach_map(relaxed=True, start=目标落点)` 评估每个相邻动作后的最深可达行（跳过已拉黑横移），排序选出最深出口；`_pocket_active/_pocket_exit_col/_pocket_barrier_row/_pocket_best/_pocket_options/_pocket_diag` 接入诊断。`_moves_into_forbidden` 与 `_cell_penalty` 对口袋出口路径列绕过 H34 禁列；`_forced_breakout` 先按可达最深行候选返回（`pocket_escape/dig_*`、`breakout_dig`），旧 H28 优先级保留作无更深候选兜底。
  - H37 吃道具门控：`_pocket_blocks_collectible` 在 `pocket_active` 或能量危急时阻止会远离 `exit_col` 的相邻吃道具/`_plan_to_collectible` 首步（石榴在出口方向允许；能量危急仅拦 `adjacent_item`/`item_path` 类金币/道具）。
  - H38 防打断：`_spartan_recently_hit` 在最近 `SPARTAN_LOCK_S=0.65s` 内目标仍为邻格非可走时阻止 `_forced_breakout`/fallback 抢拍（返回 `wait/spartan_confirm_hold`）；`note_action` 同格同方向横移连续 ≥2 次且方向远离 `_pocket_exit_col` 时短时拉黑该方向 `H38_OPPOSITE_BLOCK_S=1.0s`（仅 `pocket_active` 时生效，避免把非口袋启发式当出口）。
  - `soul_hounds.py`：`pocket_escape` 加入 `_HOUNDS_URGENT_REASONS`；ring 每条记录新增 `pocket`（`active/exit_col/barrier_row/gap_col/best/options`）与 `spartan`（`pos/hits/need`）。

### 25 马赫 M66–M70（跑道横格透视尺 / 横格距离与 TTC 融合 / 道具横格 / 近锥按住保护）

- 证据（12-23 12:47 第二局 `mach25_ring_1798001254100.json`、得分 4359）：13.31–14.85s 目标锁在 +2.0，当前车道锥 y .505→.622 逼近；14.91s 目标才翻到 -0.97，15.01s 发 left 后 15.16s 车锚丢失（`anchor_ok=False`），随后 `anchor_blind_keep` 到结束。旧锥距/TTC 依赖锥在画面上的大小与纵速拟合，远锥刚出现时变化小、决策偏晚，横移按住又可能因进度未到阈值提前松手。
- 实现说明：原方案拟用 `y_h/du` 拟合横格透视；用真机绿/橙帧自检发现横格在 `u=1/(y-y_h)` 空间并非严格等距（绿色开局帧峰间距 .010→.085），因此 M66 改为**横格峰序数直接计数 + 格内线性插值**（不依赖固定透视参数），并保留峰列表/置信度/回退诊断。
- 修复：
  - M66 横格识别：`palette.py` 新增 `MACH25_RUNG_ENABLED/STRIPS=((.40,.44),(.56,.60))/Y_MIN=.42/Y_MAX=.86/MIN_PEAKS=4/MIN_CONF=.45/MIN_PROMINENCE=.010` 等常量；`mach25_vision.detect_rung_peaks(rgb)` 取车两侧竖带平均灰度 → 高通暗线成峰 → `_chain_rung_candidates` 按向车方向间距单调变宽串链；`Mach25RawFrame` 新增 `rung_peaks/rung_conf/rung_ok`；`analyze` 非紫屏帧计算横格，并把每个 hazard/item 写入 `rung_dist`（用 `hazard_effective_y` 与当前 `_car_y`）；低置信帧保留峰进诊断。
  - M67 横格 TTC：`mach25_brain.rung_ordinal/rung_distance/fit_rung_approach`（最近 5 点线性拟合，要求总体下降、单次回升≤8%、t 跨度≥.09s、残差≤均值 30%）；新增纯函数 `fuse_rung_ttc`：横格高置信且有效时，与旧 TTC 差≤40% 做 `0.65*rung+0.35*old`，差>40% 仅允许横格在「更早且 `rung_dist<=4.5`」时提前保命，绝不允许横格把 TTC 往后拖；无旧 TTC 直接采用横格；保留向上跳变限幅。
  - M68 规划接入：`Hazard` 新增 `rung_dist/rung_ttc`，`TrackItem.rung_dist`；`hazard_ttc` 优先采用融合后的 `ttc`，`plan_lane` 的 TTC 采样自然吃到横格提前量。
  - M69 诊断：`mach25.py` 逐锥维护 `rung_hist`，`_rung_diag` 记录 `ok/n/conf/fallback/car_y/peaks`；ring 每条 `hz_obs` 末尾追加 `[rung_dist, rung_ttc]`，顶层新增 `rung`，道具新增 `rungs`；2s 状态日志补最近锥横格数与横格尺状态。
  - M70 近锥按住保护：主循环每帧记录当前车道近锥最小 TTC `_near_cone_ttc` 与侧向偏移 `_near_cone_offset`；`_apply_steer` 在 urgent 且非刹车且 `near_ttc<=PLAN_HARD_VETO_S`、目标在远离锥一侧时置 `_steer_near_cone_guard=True`；`_steer_should_extend` 在该保护下把 progress 阈值从 `STEER_STALL_PROGRESS` 提到 `MACH25_RUNG_DODGE_PROGRESS=0.30`，松手/新局复位；保留 M47 反向滑行抑制、M64 急反打、贴边过冲护栏。
- 单测：新增 16 项（`test_mach25_brain` M66–M70 5 项、`test_mach25_vision` 横格检测 3 项、`test_hounds_brain` H35–H38 8 项）。

### 验证

- 全量单测 418 项 OK、AST 61 文件 0 错、strict 通过；版本 v0.3.22 / versionCode 43（测试版）。改动后需彻底退出并重启 ZZZ-OD。
- 真机关注：噬魂犬裂纹 C 是否 1 下击碎后不再被右侧死路抢拍、封路口袋是否沿缺口/最优深路离开、金币是否不再把狗拉向死路；25 马赫 ring 新增 `rung/hz_obs[...,rung_dist,rung_ttc]/rungs` 是否稳定给出横格数，近锥横移是否不再中途松手、失锚率是否下降。

## v0.3.21（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 噬魂犬 H30–H34（未知格/问号币分离 / 紧急横移 / 下落追踪 / H18 收紧 / 抗振荡低能量防饿死）

- 证据（12-23 09:26–09:27 两局 `hounds_ring_1797989218116_lives3to2.json`、`hounds_ring_1797989224156_lives2to1.json`）：
  - 第 1 次掉命 68.34–68.79 在 (4,1) 连续 8 帧 `move_left(dodge_drop)` 未挪动，68.60 左格变 `?`，68.86 转 `dig_up(overhead_break_up)` 被静态悬块砸死；`shaking=[]`（H27 抖动观测不成立）。
  - 第 2 次掉命 74.48–74.76 连续 6 帧 `move_right(switch_col_4)` 未挪动，转 `dig_down(hit_spartan)` ~1s，75.78 头顶才现 `?` 后 80ms 掉命。
  - 末段 09:27:43–52 在 (4,0)/(4,1) 振荡：同一右格在 `?`(OTHER)、`H`、`!`(SPIKE) 间变，`adjacent_item_right(OTHER)` 与 `switch_col_0` 互拉；下方 (5,0)=R 被抢占没连挖。
- 修复：
  - H30 未知格与问号币分离：新增 `HoundCell.COIN=13`，`hounds_vision.py` 金/银问号币映射 `COIN`；`is_walkable` 仅 EMPTY/POMEGRANATE/COIN，`OTHER` 不再可走/当道具；`_adjacent_collectible_action` 与 `_plan_to_collectible` 只认 POMEGRANATE+COIN；`_escape_overhead` 中邻格 `OTHER` 仅作成本 50 的最后逃生备选（`dodge_drop_unknown`）。
  - H31 紧急横移：`HOUNDS_MOVE_ESCAPE_TAP_S=.15`、二次失败 `RETRY=.18`、节流 `.14`；`soul_hounds.py` 对逃生横移使用 priority=0；`InputDriver` 异步点按队列升级为 `PriorityQueue(priority, seq)`，紧急横移插队到旧挖掘 combo 之前；`_move_busy_until` 防长按重复入队叠加连走两格。
  - H32 下落追踪兼容闪烁：`GridMotionTracker._nearest_block` 将 `OTHER/COIN` 也按占位格参与帧间下移；`_falling_compatible` 允许未知/问号占位与可落块类别兼容；`_walk_in_safe/_escape_overhead` 不再往头顶有未知悬格/抖动列躲。
  - H33 H18 收紧：`_escape_overhead(confirmed_fall=...)` 仅当头顶紧贴 `?`（`_unknown_overhead`）或帧间下落已确认时才允许 `dig_up(overhead_break_up)`；静态悬块不再原地抬头挖；确认下落可打断 H13 提交/连挖；H27 抖动仅保留提前预警，不再作为“确定要砸”的依据。
  - H34 抗振荡/防饿死：`_update_oscillation` 记录同一行 1.2s 内列切换，≥3 次往返则禁止回到另一列（`_osc_forbid_cols`）并强制 `_anti_oscillation_action` 向下挖软块/向下落；`_edge/_plan_to_*/forced_breakout` 与 `_cell_penalty` 避开禁列；`energy_dig/anti_oscillation_dig/anti_oscillation_drop/dodge_drop_unknown` 加入 urgent 集合，不被 H1 稳定门控压住。
  - 单测：全量 396→402 项（`test_hounds_brain` 新增 H30/H32/H33/H34 与 H18 `?` 触发共 6 项、旧 H13/H21/H23 板面不含 `I` 问号币的部分按新语义改为 `I`；`test_hounds_vision` 金/银问号币改断言 `COIN`）。
- 回归：`test_hounds_brain` 回放本轮两份 ring 无异常；第 2 次掉命末帧由旧 `switch_col_4` 改走 `dodge_drop` 逃生。

### 25 马赫 M61–M65（无锥保持居中 / 失锚盲态与重捕获 / OCR 防饿死 / 控制翻转与滞回 / 长抓屏兜底）

- 证据（12-23 09:28–09:41 两局 `mach25_ring_1797989310130.json`、`mach25_start_1797989299630/1797989353335.png`、`mach25_nohazard_1797989375587.png`）：
  - 第一局 09:28:19–30：无锥时 `plan_lane` 无 hazards 且整数道返回 None → 回落旧 `decide()` 价值 DP 选 ±2 道 `switch`，下一帧 `lane_plan_ctrl` 又拉回 → 左右摆；26.34–27.36 目标 1.0/-1.0/-2.0 翻转、车线 0.45s 从 1.89 扫到 -1.01、横速 ±10；27.735 前同车道有锥(-0.97,y=.505)，`grab_ms=797ms`，ring 7.364→8.177 断档且锥 y .505→.508 几乎不动（抓屏/游戏整体卡住），恢复后 anchor_ok=False、lane 冻结 -1.07，30.127 GAME OVER 2262。
  - 第二局 09:29:13–41：20.779 后 anchor x 冻 .434；21.007 起每 ~100ms `按下 right` + `松开 right（车锚丢失，按住 0.00s）`，`_ocr_deferred()` 因刚松手始终 True → OCR 饿死；35.586 `mach25_nohazard` 诊断帧实际是机台开始页“25马赫 1/开始游戏”；36.5 后假锚 lane -1.79→-3.20（正是 `MACH25_LANE_ANCHOR_GUARD=3.2` 钳位值）触发 edge_recover 连续 right 至手动暂停。
- 修复：
  - M61 `mach25_brain.plan_lane`：无 hazards（含过滤后为空）时已整数中心返回 `Mach25Action(0,'lane_plan_keep',near_int)`、半道回正；有锥但当前整数道安全也显式 keep；不再返回 None 回落 decide 左右摆。
  - M62 `mach25.py`：`_update_lane_from_anchor` 对 `abs(raw_measured)>guard+.05` 直接视作丢锚（不再 clamp 成 ±3.2 假锚）；丢锚 ≥.12s 后重新捕获需连续 3 帧自洽（差 ≤.30 道）才接受并清空速度样本；`_anchor_blind()` 盲态禁止 `_apply_steer` 按键、禁止 `edge_recover` 与 M49 shadow；`_poll_steer` 盲态强制松手。
  - M63：`_ocr_deferred` 记录连续推迟起点，≥.35s 或失锚 ≥.25s 强制放行 OCR；移除结算 OCR 处重复调用 `_ocr_deferred()` 造成刚放行又重置的饿死路径；`MACH25_END_WORDS` 补 `开始游戏`（机台开始页两次命中退出）。
  - M64：`_apply_steer` 支持急反打提前松手（当前车道近锥 y≥.55 且策略反向 → 立即 `_release_steer('急反打提前松手')`）；M47 反向滑行抑制在 urgent 且当前车道 y≥.55 时放行；`MACH25_TARGET_LATCH_S=.28→.36`，新增 `MACH25_TARGET_FLIP_LOCK_S=.45` 防目标刚设定即 ≥1.5 道大翻转（旧目标被硬否决除外）。
  - M65：抓屏耗时 >250ms 记长抓屏 `long_grab_count/max_grab_ms`，`_reset_motion_samples_for_stall` 清空横移/锥速/逐锥轨迹样本，该帧跳过控制并立即松开正在按住的键；ring/状态行新增 `long_grab/blind/anchor_lost_ms/ocr_defer_ms/长抓屏/盲态` 观测。
  - 单测：`test_mach25_brain` 4 项无锥/当前道安全用例由 `assertIsNone` 改为断言 `lane_plan_keep`（M61 新契约）。
- 回归：402 项全量单测 OK；AST 61 文件 0 错；strict 通过；测试版声明见 README。

### 验证

- 全量单测 402 项 OK、AST 61 文件 0 错、strict 通过；版本 v0.3.21 / versionCode 42（测试版）。改动后需彻底退出并重启 ZZZ-OD。
- 真机关注：噬魂犬 `?` 闪烁时是否及时横移/上击、末段 (4,0)/(4,1) 是否再振荡、`dodge_drop_unknown` 是否只在无路时出现；25 马赫无锥段是否保持居中、长抓屏后是否先松手等 3 帧重捕获、OCR 推迟是否 ≤350ms、结算/开始页是否正常退出。

## v0.3.20（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 25 马赫 M55–M60（5 车道几何修正 / 鬼影过滤 / 自适应速度 / 无进展禁松手 / 整数道规划与全碰撞兜底）

- 证据（12-22 21:52 局 `mach25_ring_1797947531381.json` 107 帧、21:09 局 `mach25_ring_1797944951106.json` 104 帧）：1920×1080 截图 y=.86 实测路面宽 .444 ≈ 5.24 lane_pitch，确认是 **5 车道**，墙约 ±2.6 道、±2.1 是真实外侧锥；旧 M45 的 ±1.40/±1.46 来自 3 车道误判，会把车锁在中间 3 道并放过外侧锥；旧 8 帧 LS 速度在急变向时滞后；松手判定只看位置会被速度残余/惯性骗过；全碰撞时 planner 旧逻辑 `keep` 等撞。
- 修复：
  - `mach25_brain.py` M56 新几何 `ROAD_LANE_MIN=-2.25 / ROAD_LANE_MAX=2.25 / ROAD_CENTER_MIN=-2.05 / ROAD_CENTER_MAX=2.05 / PLAN_HAZARD_LANE_MARGIN=0.55 / PLAN_GAP_MIN_WIDTH=0.28`（过滤只去 >±2.8 的墙外鬼影，保留 ±2.1 真锥）；`steer_step_target` 允许在 ±2.05 内取浮点目标。
  - M57 `_weighted_lane_slope(tau=.12)` + `fit_lane_velocity_adaptive` 返回 `(v_used, v_fast, v_slow)`：保留 8 帧 LS 为 `v_slow`，最新两帧差分为 `v_fast`，当 `|v_fast|>=3` 且与旧速反向或差≥2 时按 0.65/0.35 注入，`mach25.py` 记 `v_fast/v_slow`。
  - M58 `PLAN_MOVE_MIN_PROGRESS=0.04` + `steer_progress_ready`：已进入目标单向 tol 内放行，否则要求沿转向方向真实位移≥0.04 道；接入 `_poll_steer` 与 `_timer_release`，ring 记 `steer_move/progress`；保留旧 `COAST_TAU=.34` 不盲改。
  - M59 重写 `plan_lane`：候选为主整数道 -2..2 + 宽度≥0.28 的窄安全空隙中点 + 锁存目标，不再把当前小数位当长期目标；局部 `sample_x` 对每个锥 `hazard_ttc` 时刻求最早碰撞与横向最小余量；当前道安全时延续安全锁存目标或吸附最近整数中心；全碰撞兜底不再 keep，排序 `(safe, target_blocked, near_veto, -margin, -earliest, soft, dist, abs(c))`，并把锥所在车道列为 `target_blocked` 禁止主动选入；`PLAN_TIME_ACCEL=28.0 / PLAN_TIME_MAX_SPEED=8.5`，palette `MACH25_TARGET_LATCH_S` 0.22→0.28。
  - `tests/test_mach25_brain.py`：更新 M45 边界误判断言 + 新增 `TestMach25M55M59FiveLaneAndProgressGate` 5 项（±2 可达、±2.1 保留而 ±3.0 过滤、21:52 7.9s 四锥全碰撞返回非 keep、progress gate、自适应速度）。
- 回归：`tests/test_mach25_brain.py` 75 项通过；离线回放 21:52 ring：t=7.58 起锁存 -2 并放弃 -1 锥道；21:09 ring 7.95 全碰撞改选 -2（旧选 -1 锥道）；因回放喂的是旧实际 lane（开环），7.90 后轨迹漂移属回放失真，待真机闭环验证。

### 噬魂犬 H26–H29（删除 H24 白块特殊禁令 / 下落前抖动预警 / 困死强制出洞 / 截屏与 OCR 异步化）

- 证据（12-22 21:49–21:51 三局 `hounds_ring_1797947397289/1797947481813/1797947499961`）：H24 把白块当“会爆裂邻列”一刀切禁止垂直挖白块、打白块上方斯巴达、落白块，导致可走路线被误封、在 (4,6)/(4,5) 等结构卡到能量耗尽；实机确认白块只是普通灵魂块，同色相连一起消失、无爆裂波及邻列；旧主循环同步 HUD/终局/百层诊断 OCR 每次阻塞 0.25–0.36s，TICK 0.02 下断档。
- 修复：
  - H26 `hounds_brain.py` 删除 `_first_solid_below_is_white / _would_fall_onto_white / _dig_white_lethal / _white_neighbor_above` 与 `WHITE_NEIGHBOR_PENALTY`；`decide` 头顶立即逃生恢复仅 `threat[0] <= 1`；H25 下落分支删除邻列白块特判；`_dig_cost/_edges/_cell_penalty/_spartan_combo_action` 全部恢复白块=普通软块（H13 横挖/逃路保留）。
  - H27 `ShakeTracker`：`hounds_vision.py` 对狗头上方 4 行、±2 列可落块计算前景质心 `shake_x`（按格宽归一化，面积占比<0.02 跳过，激光列跳过）；brain 要求最近 3 个非空帧间隔≤.25s、跨度≤.45s，同格同块两次帧间位移 `|dx|>=.028` 且换向或总摆幅≥2.2×阈值；狗列正在抖动时走提前 `_escape_overhead`，`_walk_in_safe/_escape_overhead/_adjacent_collectible_action/_cell_penalty` 均避开抖动列（罚 70），攻击目标 `_dig_pos/_spartan_pos/_layer_pos` 与激光列排除；滚动缓存/行变化时 reset。
  - H28 `STUCK_FORCE_BREAKOUT_S=1.3` + `_forced_breakout`：`stuck_wait` 达到 1.3s 后按「无头顶威胁可走邻列 → 挖下方任意软块 → 带头顶风险可走邻列 → 横挖邻块 → 向上挖 → 限频跳」强制出洞，reason 用既有 urgent 词 `breakout_side/dig/up/jump`。
  - H29 `TICK_HOUNDS` 0.02→0.01；`soul_hounds.py` 后台 daemon OCR 线程（`_submit_ocr/_ocr_worker_loop/_drain_ocr_results/_stop_ocr_worker/_apply_hud_words`）：HUD（3s）、终局（面板/按钮/整屏）、百层诊断（5s，独立 `HoundsVision().sample_layer_stone` 防竞争）全部后台执行，主线程只提交与 drain；`finish` 收口线程；ring 新增 `shake/shaking/grab_ms/vision_ms/dec_ms/loop_ms`；修正 `_diag_layer` 对重命名常量的引用。
  - `tests/test_hounds_brain.py`：旧 H24/M31/H23 白块特判测试按 H26 更新为“白块=普通块”；新增 `TestHoundsH27H28ShakeAndBreakout` 5 项（抖动需两次往复/受击排除、抖列提前逃生、抖列禁止走入、1.3s 强制出洞、出洞优先级阶梯）。
- 回归：全量单测 **396 项 OK**（`test_hounds_brain`+`test_hounds_vision` 83 项全过）、AST 61 文件 0 错、strict 通过；离线回放最新三局 ring：无异常，H26 后 126.80 段不再被白块禁令逼向左侧，H28 后 `stuck_jump` 帧转 `dig_soft`，尾段 `overhead_cornered` 改 `dodge_drop`。

### 验证

- 全量单测 396 项 OK、AST 61 文件 0 错、strict 通过；版本 v0.3.20 / versionCode 41（测试版）。改动后需彻底退出并重启 ZZZ-OD。
- 真机关注：25 马赫 `v_fast/v_slow/steer_move/progress` 与 5 车道外侧 ±2 选道、全碰撞是否还停等；噬魂犬 ring `shake/shaking/grab_ms/vision_ms/loop_ms` 帧率是否稳定 20fps+、抖动阈值 .028 是否误报/漏报、1.3s 出洞是否自然。

## v0.3.19（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 噬魂犬 H24–H25（白块硬避让 + 视觉帧时间戳下落跟踪）

- 证据（12-22 21:06–21:08 局 `hounds_ring_1797944813143/1797944912515`）：狗在可落白块/白块上方支撑被挖后下落砸死；OCR 方块位置无时间戳，无法判断方块是否在下落。
- 修复：
  - `hounds_brain.py`：新增 `_first_solid_below_is_white` / `_would_fall_onto_white` / `_dig_white_lethal`；垂直挖白块、`dig_down` 挖到白块、打白块上方支撑的斯巴达、会落到白块的 `drop` 均禁止；旁侧横挖白块保留（兼容 H13 Depth116 唯一逃路）；站在白块正上方不立即触发（兼容 H23 实盘）；`_edges` 挖掘边传真实站位 `from_pos` 防 Dijkstra 中途方向误判。
  - `hounds_brain.py` / `soul_hounds.py`：`GridMotionTracker` 维护最近 6 帧 `(ts, grid_sig, dog_pos)`，时间倒退或帧间隔 >0.30s 清历史；最近 3 帧同列同类块连续下移≥1 格且距狗≤3 行判 `falling_cols`；`decide` 在头顶 immediate 逃生后新增狗列任意落块 `falling_block_escape`、邻列白块下落 `falling_white_escape`；`HoundsState.ts` 与 ring `ts` 写入；urgent 集合新增对应 reason。
- 回归：`tests/test_hounds_brain.py` 新增 `TestHoundsH24H25WhiteBombAndFallingTracker` 8 项；离线回放 `hounds_ring_1797944813143_lives3to2.json`、`hounds_ring_1797944912515_lives1to0.json`，死亡前不再选 `dig_down` 挖白块/打斯巴达；H23 站白块吃石榴与横挖边界保留，68 项单测 OK。

### 25 马赫 M51–M54（横向速度平滑、双参数锥模型/TTC、时序选道、位置+速度闭环）

- 证据（21:09 局 `mach25_ring_1797944951106.json` 104 帧）：t=7.83 车 .629/v=-6.12，旧 TTC 中锥 0@y.584 达 .98，旧 planner 选 -1.0 后 7.95 翻 +1.0 导致撞停；旧 τ=0.28 与实测 0.34–0.37 偏差，反向松手滑行被 M47 抑制后无主动刹车。
- 修复：
  - `mach25_brain.py`：M51 `fit_lane_velocity` 最近 8 帧最小二乘 + 平滑；M52 `lateral_control_steer` 位置+速度闭环、预测停点越过目标时主动反打刹车（输出与 err 反向的控制量）；`steer_arrived_predictive` 增响应延迟/加速项（默认 0 兼容旧公式）；M53 `simulate_plan_trajectory` + 重写 `plan_lane` 按 1.4s 时序轨迹与最早碰撞时间选道、目标锁存 ±0.18 加分、硬否决 0.55s；M54 `fit_cone_shape` 最小二乘拟合双参数 `y_size=Y0+h/K`（默认 K=0.3288、Y0=0.3605，限幅且残差中位≤0.012 才更新）、`estimate_cone_ttc_from_track` 对最近 5 个 `1/h` 做线性回归 TTC（≥4 样本、跨度≥0.09s、增幅≥6%、拟合 RMS≤0.35×均值才用），与 `t_y` 偏差 >30% 回退 `t_y`。
  - `mach25.py`：`_update_lane_from_anchor` 维护 `_lane_samples` 并接 `fit_lane_velocity`，丢锚>0.36s 清样本与速度防恢复瞬间假速度；`_enrich_hazard_distances` 采样 `(y,h)`、拟合双参数并 EMA(0.85/0.15) 慢更，`_haz_tracks` 存 6 帧历史，TTC 用平滑后的全局 `_hazard_y_rate` 计算 `t_y`（修复局部 dy 噪声把 0.3s 误估成 0.6s），加入向上跳变限速 0.15s；`play_loop` 接入目标锁存 0.22s、`prev_target` 强保持（未被硬否决且未到位时）、`lateral_control_steer` 决策（`lane_plan_ctrl` / `lane_plan_brake` / `lane_plan_keep`），主动刹车绕过 M47 反向抑制；`_predict_arrived` 低速段加入 0.08s 延迟与 24 道/s²，高速段保持旧纯 τ 口径；ring 增 `cone_y0/lane_n/target`。
  - `palette.py`：`MACH25_STEER_COAST_TAU_S` 0.28→0.34，新增 M52 延迟/加速度/死区/过冲、目标锁存、双参数锥模型与 TTC 常量。
- 自检两遍：
  1. 冲突检查：M42 浮点目标、M43 停滞延长、M44 高速松手、M45 边界、M46 反向滑行带符号停点、M47 反向抑制 0.14s（仅主动刹车绕过）、M48 丢锚 0.12s 松手、M49 shadow、M50 `Hazard` 旧构造与无 h/w 回退均保留；高速段仍走旧 τ。
  2. 失败模式与离线回放：真实 ring 逐帧重建 `hz_obs` 并接新 `_enrich` + planner + 控制器，t=7.83 由旧选 -1.0/7.95 翻 +1.0 变为 `lane_plan_keep` 保持 0.63→0.57，全程不再切换极左目标；TTC 由旧 0@.584=0.98 收窄到 0.30，左锥 -1.05@.632=0.25；K/Y0 稳定在 0.3288/0.3605；`fit_cone_shape` 恢复参数误差≤0.01、TTC 回归误差≤0.04、双计数 stay 不误选、M52 过冲反打与贴边保护、M51 单帧噪声均有单测。
- 回归：`tests/test_mach25_brain.py` 新增 `TestMach25M51M54ControlAndConeModel` 6 项并更新 M50 双参数期望；`tests/test_mach25_vision.py` τ 期望更新为 0.34。

### 验证

- 全量单测 386 项 OK、AST 61 文件 0 错、strict 通过；版本 v0.3.19 / versionCode 40（测试版）。改动后需彻底退出并重启 ZZZ-OD。
- 真机关注：25 马赫 ring `hz_obs/k_size/cone_y0/lane_n/target` 与真实 TTC/撞锥率、是否出现反向刹车抖动；噬魂犬白块下落与能量耗尽前回能情况。

## v0.3.18（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 噬魂犬 H23（只改三处：100 层前石榴/问号币、头顶白块下落、结束页判定）

- 证据（12-22 20:21–20:27 两局）：
  - 100 层前不吃左右道具/石榴：`hounds_profile: safe`、`energy_warn_seconds=18` → 54s 才想石榴，能量 86.8/68.6/62.7 时旁边安全石榴/道具都不绕路；20:25:29 能量 43.45 的石榴因头顶有悬块被 `_walk_in_safe` 放弃。视觉层更根因：`HoundCell.OTHER` 此前从未被赋值，灰问号币 `bgf≈0.50` 判 EMPTY、金问号币 `bgf≈0.24` 判 SPIKE，策略永远看不到道具。
  - 白块下落不躲：`hounds_ring_1797942419988_lives2to1.json` t=128.072 狗=(4,3)、col3 上方 row1 白块 gap=2，旧 `decide` 只在 gap≤1 才逃，gap2 被当稳定帧选 `move_left` 进白块落点，随后 20:26:59 命 2→1。`overhead_break_up` 又不在 H1 urgent 集合，严格门控压住向上攻击。
  - 结束后无法判结束：20:23:46 后街机商店“开始游戏”页被误读成 54H/63（85.7%）且假狗 (6,0)，`board_looks_ended` 要求 ≥92% 且无狗永不触发；`END_WORDS` 无“开始游戏”，右下按钮不在 `_END_PANEL_ROI` 内；HUD `×0` 若 OCR 成 `×O` 或拆词 `×`+`0` 则 lives 保持旧值。
- 修复：
  - `palette.py`/`hounds_vision.py`：新增金币/银币 HSV 常量与积分图，在方块颜色之前判 `HoundCell.OTHER`（灰币 `sfv≥0.18`、金币 `gf≥0.12`，白/红/紫约束防抢 SPARTAN）；新增 `_to_lives_int` 处理 `×O/命O/×l` 与 `×`+数字拆词配对。
  - `hounds_brain.py`：新增 `EARLY_HARVEST_DEPTH=100`、`EARLY_HARVEST_MAX_COST=5.0`、`EARLY_COLLECT_COMMIT_S=0.22`；`decide` 第 1 步白块 gap≤2 也立即 `_escape_overhead`，不稳定帧邻列有白块也横移/横挖；step3b `_adjacent_collectible_action(allow_unsafe=early_harvest)` 100 层前允许先吃头顶有悬块的石榴/道具并 0.22s 风险提交，下一帧由头顶逃生退回；step3c 新增 `_plan_to_collectible(max_cost=5.0, approach_neighbors=True)` 排在 drop 前，可绕到不安全目标四邻安全格；新增 `board_looks_invalid`（hard_ratio≥0.80 无论有无狗都不像棋盘）；旧 `_adjacent_pomegranate_action` / `_plan_to_pomegranate` / `board_looks_ended` 保留，100 层后与高能量行为不变。
  - `soul_hounds.py`：`END_WORDS` 增“开始游戏”，`_end_hits_in` 支持按行拼接拆词；新增右下 `_END_BUTTON_ROI=(0.68,0.84,1.0,1.0)` + `_ocr_endbtn`，中央面板无命中时补查；结束判定改用 `board_looks_invalid`（1.2s 怀疑、4.5s 兜底不变）；`_HOUNDS_URGENT_REASONS` 增 `overhead_break_up`。
- 自检两遍：
  1. 与既有修复冲突：H12 safe 默认、H13 gap≥2 普通悬块不触发 immediate escape（防 Depth45 乒乓）仍保留，仅白块 gap2 例外；H14 不稳定帧 drop 保留并加白块邻列逃生；H16 活局 65–68% 不误判（阈值 0.80）；H18 裂纹斯巴达、H19 石榴优先、H21 边缘斯巴达 bg≤0.245、H22 5 下未碎不清零均未动。用 `hounds_ring_1797942419988` 逐帧回放：128.02/128.07 决策由旧 wait/pomegranate_path(move_left) 变为 `dodge_drop(move_right)`，不再走进白块落点；正常局 126.8–127.9 仍按原 `switch_col_2` 左移，无回退。
  2. 失败模式：100 层前只允许吃“相邻一步”风险目标，远目标必须先到四邻安全格，不出现长距离穿悬块；代价上限 5.0 防为高代价道具绕远；H23 单测覆盖 100 层前吃左石榴、吃右道具、横移绕道具、100 层后不绕路、gap2 白块 dodge、标题页判 invalid。
- 回归：新增 `TestHoundsH23EarlyHarvestAndWhiteFall`、`TestParseHoundsHudLivesZero`（×O、×+0）与 `TestHoundsH23ItemVision`（灰/金问号币 → OTHER）；旧 H19 用例改为 depth=120 以保留“100 层后保守”约束。

### 25 马赫 M50（锥尺寸 + 可见道路长度融合距离/TTC，测试版）

- 证据（20:27:41 局 `mach25_ring_1797942481795.json` 96 帧）：t=18.119 车在 0.69 道、v=-0.22、锥在 -0.96@y0.586；t=18.221 双锥 `-1.06@0.613 / 1.0@0.511`，脑选 `lane_plan` 目标 0 道；执行层越过 0 道滑到 -0.395（v=-3.01）撞 y≈0.82 的 -1.07 道锥。旧视觉 `Hazard` 只有 `lane/y`，丢弃 blob 的 `w/h/area`，只能用全锥最大 dy/dt 估 TTC，对大小/远近没把握。
- 修复：
  - `palette.py`：`MACH25_CONE_SIZE_K=0.36`（Kc 初值，范围 0.18–0.70）、`MACH25_CONE_YH=0.295`、`MACH25_CONE_SIZE_MIN_H=0.025`、`MACH25_CONE_Y_SIZE_TOL=0.16`、`MACH25_TTC_MIN_S=0.05`、`MACH25_TTC_MAX_S=3.0`、`MACH25_CONE_SIZE_RATE_MIN=0.04`。
  - `mach25_vision.py`：`Hazard` 写入归一化 `h=b.h/h_frame`、`w=b.w/w_frame`。
  - `mach25_brain.py`：`Hazard` 增可选 `h/w/y_est/ttc`（旧 `Hazard(lane,y)` 兼容）；新增 `hazard_effective_y`、`hazard_ttc`、`fuse_cone_observation`：`y_size=YH+h/Kc`，与像素 y 相差≤0.16 时 `y_est=0.65y+0.35y_size`；`t_y=(car_y-y_est)/y_rate`；若 h≥0.025、前后帧 h 比 0.9–2.2、增长率≥0.04/s 且 `t_size=h/(dh/dt)` 在 0.35–2.5×t_y 内，则 `ttc=0.5*t_y+0.5*t_size`。`plan_lane`/`lane_cost`/横移走廊/`trajectory_collides` 统一改用 `hazard_effective_y`/`hazard_ttc`，其余 M49 模型不变。
  - `mach25.py`：主循环 `_update_motion_estimates` 后调用 `_enrich_hazard_distances`，按 lane/时间匹配上一帧锥，y∈[0.38,0.84] 且 h≥0.025 时用 EMA(0.98/0.02) 在线校准 Kc；仅当 `y_size>0` 时写 `y_est/ttc`，否则完全走旧口径；ring 原 `hazards=[[lane,y]]` 保留，新增 `hz_obs=[[lane,y,h,ttc,y_est]]` 与 `k_size` 供下局离线校准。
- 自检两遍：
  1. 与既有修复冲突：M42 浮点目标、M43 停滞延长（反向不延长）、M44 高速松手、M45 边界（-1.40/1.46/1.28）、M46 反向滑行、M47 反向抑制 0.14s、M48 锚丢失 0.12s、M49 shadow 均未改公式；`Hazard` 旧构造与旧字段全保留，无 h/w 时 `hazard_effective_y=h.y`、`hazard_ttc` 回退旧 `(0.84-y)/y_rate`；安全急闪仍按原 y≥0.55 触发。
  2. 失败模式：Kc 用线上 EMA 而非写死，锥顶被扫描带截断或远锥只有几像素时（h<0.025）不融合尺寸；尺寸与像素 y 差>0.16 视为误匹配只用 y；h 帧间比异常（遮挡/误检）不用尺寸 TTC；所有 ttc 夹在 0.05–3.0s。单测覆盖尺寸融合 TTC、无尺寸回退、`hazard_ttc` 优先融合值、`trajectory_collides` 用 TTC 判撞与视觉 `h/w` 归一化。

### 验证

- 全量单测 372 项 OK、AST、strict 通过；版本 v0.3.18 / versionCode 39（测试版）。改动后需彻底退出并重启 ZZZ-OD。
- 真机关注：ring `hz_obs/k_size` 校准情况；噬魂犬 100 层前是否主动吃左右石榴/道具、白块掉落是否逃离、结束后是否 3s 内识别；25 马赫撞锥率与 `y_est/ttc` 是否与实际一致。

## v0.3.17（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 25马赫 M46–M49（自检后分阶段落地：先执行层防反向滑行/锚丢失，M49 轨迹选道先 shadow）

- 证据（17:07 局 `mach25_ring_1797930463401.json` 111 帧）：t=7.41 右打 target1 松手后惯性到 1.42；t=7.74 左打刹车时先 1.23→1.42（moved=-0.19）仍被旧 M43 `moved<0.05` 当成「没生效」延长 0.32s；t=7.98 lane1.24 v=-0.94，t=8.11 已滑到 0.44 v=-5.12，随后右打只在原地刹停（0.44 v -5.12→-1.29），t=8.32 `anchor_ok=False` 撞锥。不是单纯按键时长，是反向惯性/松手模型与锚丢失处理问题。
- **M46（反向滑行不延长 + 带符号预测停点）**：
  - 新增 `steer_motion_against(lane, lane_vel, start_lane, steer_dir)`：`(lane-start)*dir < -0.03` 或 `lane_vel*dir < -0.5` 判反向滑行；`steer_should_extend` 明确禁止反向延长，只保留真正「位移≈0 且速度≈0」的无响应延长（旧 M43 保留）。
  - `steer_arrived_predictive` 改为带符号停点 `lane + lane_vel*tau`：已越过目标仍按单向过冲算到位；未到目标时反向惯性不提前松。保留 M44 高速同向提前松手参数。
  - 日志 `M46 反向滑行不延长`。
- **M47（反向滑行松手后短窗不立刻反打）**：`_last_release_against` 记录松手时是否反向滑行；`_apply_steer` 对刚松手 140ms 内的反方向请求打 `M47_SUPPRESS` 日志并跳过，锥贴脸 y≥0.78 的紧急避让仍放行（保留 M21 急闪优先级）。
- **M48（锚丢失 0.12s 立刻松手）**：`anchor_lost_expired` 纯函数；`_anchor_lost_since` 在主循环记录，`_poll_steer` 与 `_timer_release` 在 anchor_ok 连续丢失≥`MACH25_ANCHOR_LOST_RELEASE_S` 后以 `车锚丢失` 松手，不再按冻结 lane 等到 max_s；保留 M43「无锚不延长」。
- **M49（轨迹采样选道，先 shadow 不控制）**：新增 `simulate_lane_path` / `trajectory_collides` / `trajectory_recommend`，对保持/左/右各模拟 0.6s（含带符号横向速度 18 道/s² 刹车/加速），用锥纵向逼近速率查碰撞，候选目标夹在 M45 `ROAD_CENTER_MIN/MAX=-1.40/1.28` 内；主循环只记 `M49_SHADOW` 日志与 ring `m49` 字段，不改变实际 action。
- 回归：`TestMach25M46M49`（反向滑行判定、M43 反向不延长、带符号停点、M48 0.12s 阈值、M49 夹边界）；M42–M45 原测试全部保留通过。

## v0.3.16（测试版 / beta）

> 测试版声明：本版本为测试版，25 马赫功能仍属测试性质，请勿作为稳定版使用。

### 真机修复十八（12-22 17:04–17:07 局：蛇对蛇提前发键拐进死路 + SOLID 假头劫持；噬魂犬 5 次发包没碎却永久拉黑斯巴达卡死 68s 掉两命）

- 蛇对蛇 S41（位移朝向优先 + SOLID 假头跨格拒绝 + 提前发键两格安全）：
  - 事故：17:04 局 69.17s 观察头 `(6,4)` 朝 UP、lead=`(5,4)` 发 LEFT；键提前在 `(6,4)` 生效拐到 `(6,3)`，而下一格 `(6,2)` 是己身，实际被带进 3×4 死 pocket。69.45s 真头 `(6,3)` 的位移是 LEFT，但脖子 `(6,4)` 被闪效读成 SOLID，视觉按旧身格 `(6,2)` 反推成 RIGHT → 门控拒收；69.5s SOLID 假头/敌头 `(6,5)` 跨 2 格被接受并 `RIGHT→DOWN`，把已入死 pocket 的蛇最后一次指令送进己身。最终 70.3s 后才真正丢蛇，**本次不是盲帧缺兜底**。
  - 修复：`build_state` 朝向优先用「上帧头 → 本帧头」的单位位移，同格才用上帧朝向，视觉眼睛方向仅作无位移兜底；SOLID 过渡头只允许在上一帧头 1 格内或沿当前朝向正前方 2 格（`_solid_head_step_plausible`，两条眼睛检测分支同用），拒绝侧后 2 格的敌头/假头；`snake_duel._control` 原有 S36 观察格提前发键检查从 1 格扩到 2 格：若提前落在观察格后两格内是墙/SOLID/己身，就等蛇头进入 lead 格再发。S36 贴墙球豁免、S37–S40 盲帧护栏全部保留，未恢复已删除的 S33 复查。
  - 回归：`TestSnakeVisionS41DisplacementDirection`（位移压过错误眼向；`(6,3)→(6,5)` 侧后 2 格拒绝）。
- 噬魂犬 H22（发满 5 次后画面仍 S/C 时重置连击并续打，不再加入 `_exhausted`）：
  - 事故：17:06 局 Depth104 狗 `(4,6)`，下方 `(5,6)` 是 `SPARTAN_CRACKED`；06.233 `dig_down(hit_spartan)`→06.885 `break_spartan` 之间 110ms 连发 5 次，但游戏未全部判定命中，C 仍留盘面。`_sync_tracking` 在 hits≥5 且仍非空 2 帧后把 `(5,6)` 加入 `_exhausted` 永久拉黑 → `_dig_cost=0`、`_edges` 无路，`stuck_wait` 持续 68s 直到能量 43→0，连掉 2 命。**视觉已正确认出 C，盘面无石榴，不是石榴判断失误，不需要调高精度。**
  - 修复：`_sync_tracking` 不再 `_exhausted.add`；只要格子仍为 SPARTAN/SPARTAN_CRACKED 就把 `_spartan_hits` 重置为 `SPARTAN_HITS_TO_BREAK-1`（=4），下一帧继续 `break_spartan` 补最后一下。H18–H21、`SPARTAN_CRACKED=12`、石榴/紫火心区分、110ms 连击与 retry 均不变。
  - 回归：`TestHoundsH22SpartanNotExhausted`；旧 M31 永久拉黑断言按 H22 更新。
- 25 马赫：本轮只出优化方案并自检两遍（见 `docs/设计方案.md` 41 节），未改代码；M42–M45 原样保留。
- 全量单测 352 项 OK、AST、strict 通过；版本 v0.3.16 / versionCode 37。改动后需彻底退出并重启 ZZZ-OD。

## v0.3.15

### 真机修复十七（12-22 16:40–16:44 局：蛇顶行盲帧强制转向撞己身；噬魂犬边缘斯巴达误判地刺卡死 60s+；25马赫右墙标定偏大持续右打压墙）

- 蛇对蛇 S40（盲帧护栏无安全垂直出口时禁止硬转）：
  - 事故：16:40 局 41.20s 蛇在顶行 `(0,21)` 朝 RIGHT；41.61s 盲帧护栏把投影头 `(0,22)` 判前方 SOLID 发 DOWN；41.766s 投影头 `(0,23)` 朝 RIGHT，UP 越界、DOWN=(1,23) 是己身，`_safe(DOWN)` 本为 False；但旧版 `if not cands: cands = perp` 无条件回退，仍按顺序选 DOWN → 主动转入 `(1,23)` 自己身体死亡（最终 45300）。
  - 修复：`blind_safety_plan` 取消 `cands = perp` 兜底；两个垂直方向都不安全时直接返回 None，绝不主动发撞墙/撞身方向。S36 贴墙球豁免、S37/S38 全走廊+本帧 SOLID 扫描、去重 key 全部保留；若前方只是瞬时误判 SOLID，保持直行还能等到下一帧真标签。
  - 回归：`test_blind_top_row_all_perp_blocked_returns_none_not_body`；既有 S36/S37/S38/S39 测试全部保留通过。
- 噬魂犬 H21（边缘列斯巴达 bg 阈值 0.18→0.30）：
  - 事故：16:41–16:43 局 Depth116 狗 `(4,2)` 卡死 60s+ 连掉 3 命。日志网格 `....RPP|R...RW!|R.HHHPW|P....PP|!.D..RW|OHHHHHH|RPRWWRP|WRWRWHW|WRHRSWP`（第 3 命首帧 `..RWRPP|R.PWRW!|R.HHHPW|P....PP|!.D..RW|OHHHHHH|RPRWWRP|WRWRWHW|WRHRSWP`）里左侧 `(4,0)` 与右侧 `(1,6)` 的真斯巴达被识别成 `!` SPIKE；狗左有可挖斯巴达 `(4,0)`、下是石榴 `(5,0)`（破块后即达），但把斯巴达当地刺禁止挖/走 → 全图无新目标只剩 `wait(stuck_wait)`。
  - 根因：实帧取色 `(4,0)` rf=.168/pf=.178/bgf=.200，`(1,6)` rf=.125/pf=.180/bgf=.231，正常 `(8,4)` bgf=.037；边缘列(0/6)含棋盘紫边 20~23%，旧 `HOUNDS_SPARTAN_BG_MAX=0.18` 把两格挤到 SPIKE。
  - 修复：`HOUNDS_SPARTAN_BG_MAX=0.30`（仍要求 rf≥.04/pf≥.07/wf<.14/rf<.35，紫块 rf≈0 不会误中）；实帧复算 `(4,0)/(1,6)` 归 S，H19/H20 与 `SPARTAN_CRACKED=12` 顺序不变。修后同盘首步 `move_left(pomegranate_path)` → `(4,1)` 处 `dig_left(dig_spartan_0)`。
  - 回归：`TestHoundsH21EdgeSpartanNotSpike`。
- 25 马赫 M45（右墙中心上限 2.30→1.28，保留 M42–M44 机制）：
  - 事故：16:44 局 19.787s 起持续向目标 1.9~2.0 右打：实测 1.25→1.45 到顶后回落，1.46 处按住 right 位移 -0.16，1.54(car_x .612) 被墙弹回，21.955s 后 `anchor_ok=False` 冻结在 1.282 直到结算（7096）。ring 显示当时最近锥在 lane 0.4/0.1（与车差 0.9~1.2 道），不是锥识别/距离问题；旧 M41 用 y=0.92 宽路面算出的右沿 +2.65 在 y≈0.72 车线透视下偏大约 1.2 道。
  - 修复：`ROAD_LANE_MAX=1.46`（实局接触），`ROAD_CENTER_MAX=1.28`（留 0.18 道安全余量）；`plan_lane`/`safety_dodge_steer`/`_apply_steer`/`steer_wall_overshoot`/`edge_recover` 全部走新上限，车前 lane1.28 遇左侧锥时不再选右墙外车道（`lane_plan_keep` 或左打）。M42 浮点目标、M43 停滞延长（仍要求 anchor_ok，不会在丢锚时盲延）、M44 高速松手全部保留。
  - 回归：`TestMach25M42M44CenterBoundsAndStall`（改为墙内目标断言 + 原 1.22 锥场景不再右打越界）。

## v0.3.14

### 真机修复十六（12-22 15:55–15:59 局：蛇贴墙球前提前转；噬魂犬不主动找石榴/斯巴达受击态混淆；25马赫右打无位移撞锥）

- 蛇对蛇 S39（盲帧贴墙球豁免，吸收 S36 经验）：
  - 事故：15:56 局目标最右列贴墙食物 `(9,28)`，头在 `(21,8)→(20,8)` 段连续盲帧触发护栏；S38 扫全走廊时把「球后面的越界墙」当第一撞点，基准收回球前一格并在进入球格前就强制垂直转走，与 S36 的贴墙入口豁免冲突。
  - 修复：`blind_safety_plan` 仅当第一处障碍是 `墙/越界` 且前一格是 `CELL_FOOD/CELL_POWER` 时豁免：头龄投影还没到球格（`steps < item_k`）直接返回 None 保持直行；到达后才从球格垂直脱离。敌蛇/己身紧跟不豁免；S37/S38 全走廊扫描与去重不变。
  - 回归：`test_blind_wall_item_does_not_turn_before_entering`、`test_blind_enemy_right_behind_item_still_turns_early`。
- 噬魂犬 H18/H19/H20（石榴/斯巴达多状态视觉区分 + 主动找石榴）：
  - 视觉证据：13:46 录屏 80.7–81.9s 真石榴 HSV w0.08~0.15/r0.16~0.28/p0.02~0.07/bg0.36~0.59；旧分类顺序 `SPARTAN→POMEGRANATE` 且阈值过宽，石榴脉动 p≥0.07 被抢成 S、w≥0.15 掉 SPIKE → 身边石榴时有时无。完整紫火心斯巴达 p0.18~0.25/bg0~0.06；受击后依次白闪→暗焰(p0.08)→无焰木框(p0.01)→碎木(w0.04/r0.12/bg0.48，旧版误成石榴/空格)。
  - 修复视觉：POMEGRANATE 分支提前并收紧（r0.12~0.33、w0.06~0.24、p<0.09、bg≥0.25、r≥1.1w）；完整 SPARTAN（r≥0.04、p≥0.07、w<0.14、r<0.35、bg<0.18）；新增 `HoundCell.SPARTAN_CRACKED=12`（裂纹/无焰木框/碎木：r0.08~0.32、p<0.07、w<0.06、bg<0.62），日志/ring 记 `C`；策略所有斯巴达判定统一走 `is_spartan()`（可挖、参与 5 连击）。
  - 策略修复：H19 左右紧邻石榴且头顶安全时优先横移吃掉，排在「下方可走就 drop」之前（否则脚下空格每帧先掉走）；H20 `safe` 找石榴阈值从 1.5× 放宽到 3.0×（27%→54%），15:57 Depth46 能量46% 不再埋头往下挖；找路/砸支撑日志改记 `pomegranate_path / fruit_support_path / break_fruit_support` 便于真机确认。注意 Depth46 的 `(4,2)` 石榴正上方压 4 块，钻入会被落块砸，仍不硬吃。
  - 回归：`TestHoundsH18H19H20Pomegranate`；13:46 录屏 81.15/81.45 石榴归 `O`、96.0 碎木归 `C`。
- 25 马赫 M42/M43/M44（安全中心范围 + 浮点目标可达 + 转向停滞延长 + 高速松手收紧）：
  - 事故：15:59 局 12–13.6s 车在 lane1.5~1.7 反复右打，最近锥 1.22（差 0.44<0.95 必撞，需 ≥2.17）；`plan_lane` 给 2.42 但执行层 `steer_step_target(... -2,2)` clamp 到 2.0，且 `steer_edge_blocked` 在 1.8+ 禁右打；同时 398KM/H 右打 0.28~0.30s 实测位移 -0.08/-0.07/-0.10 道，到 MAX 即松、冷却重按一直无效；13.64s 碰撞时 lane≈1.56（不是静态路墙 2.9）。视觉/ring 正常检出该锥。
  - 修复：M42 新增 `ROAD_CENTER_MIN=-1.40 / ROAD_CENTER_MAX=2.30`（右侧扣车半宽 0.35），`plan_lane`、`safety_dodge_steer`、`_apply_steer` 的步进/贴边/真实墙保护、`edge_recover`、urgent 威胁夹取全部改用安全中心范围并允许浮点目标；M43 `steer_should_extend`：按满 MAX 沿转向方向位移<0.05 且离目标>0.10 时保持按住最多 +0.32s（总上限≤0.62s）并记日志；M44 速度≥350KM/H 时松手预测 `ARRIVE_TOL=0.12 / COAST_TAU=0.04`，避免 lane1.74 即判到位提前松手。
  - 回归：`TestMach25M42M44CenterBoundsAndStall`；锥 1.22 时规划目标 2.23（落在 2.17~2.30 内）。

## v0.3.13

### 真机修复十五（12-22 15:28–15:31 局：蛇盲帧被投影跳过敌蛇；噬魂犬假石榴卡死 17.6s；25马赫选了墙外 -2 道）

- 蛇对蛇 S38（盲帧护栏扫整条走廊 + 本帧新障碍）：
  - 事故：15:29 局 36.985s 在 `(24,6)` 发 RIGHT；37.235s 后连续盲帧 >1.1s，tracker 冻结在 `(24,7)`；37.438s 起 `solid_near` 出现 `(24,8)`、37.532s `(24,9)`、37.735s `(24,10)`，敌蛇沿第 24 行迎面滑来。盲帧前 0.35s `blind_hold` 直接复用 `ref_state`，把新 SOLID 全丢掉；0.35s 后 `blind_safety_plan` 又把投影点 `(24,9)` 当成基准，只查投影点前方 `(24,10)` 还是空 → 返回 None；直到 37.73s `(24,10)` 变 SOLID 才发 DOWN，已撞。
  - 结论：`blind_safety_plan` 不是常驻，只在盲帧 / `tracker.stale` 分支调用；保持「盲帧兜底」而非正常帧常驻（正常帧交给完整 brain 更安全），但兜底必须扫全走廊。
  - 修复：`snake_brain.blind_safety_plan` 从最后确认头起逐格扫描 `1..steps+ahead_cells`（含投影落点本身），第一处障碍前一格即作为基准（不超过原投影步数）；`snake_duel._fresh_obstacle_grid` 用本帧 `raw.labels` 把新 SOLID/OCC/PLAYER 叠加到旧 grid（保留旧墙，不回删）；去重 key 改为 `(最后确认头, 朝向, 逃命方向)`，不随投影位移反复重发。
- 噬魂犬 H17/H18（龟裂斯巴达误判成石榴 + 向上击块 + 横移失败计数）：
  - 事故：15:30:00–14s 狗在 Depth67 `(4,3)` 卡 17.6s，能量 25→4→扣命。ring 网格第 4 行 `RWODSBB`：左侧 `(4,2)` 被识别成 `O` 石榴，狗反复 `move_left(switch_col_2)` 却纹丝不动；掉命后同格变成 `S` 斯巴达。根因：视觉石榴判据 `rf≥0.10 & wf≥0.03 & wf<0.15 & pf<0.07` 没有背景占比条件，**龟裂斯巴达**（满格块、bgf≈0.05、rf≈0.18）整段落进石榴分支；且 dog 每跳一次 `stuck_jump` 就把 `_same_send_count` 清零，`MOVE_FAIL_LIMIT=3` 永不触发。
  - 修复视觉：`HOUNDS_POMEGRANATE_BG_MIN=0.18`，石榴必须 `bgf≥0.18`（悬在背景上的果子）；满格龟裂块继续落入其后 `SPARTAN` 分支。这也解释了「没找石榴意向」——它一直追的是假石榴，真石榴并未出现在该盘。
  - 新增 H18：`_escape_overhead` 在左右无路、下方也躲不了时，若头顶紧贴 `gap==0` 且是普通软块（`is_soft`）→ 返回 `dig_up(overhead_break_up)`，主动打掉落石源头（斯巴达/硬块/地刺不走此分支）。
  - 新增 H17 记账：`note_action` 的非横移动作（jump/wait/dig）不再重置横移失败计数，同格同向失败 3 次仍会在 0.8s 内拉黑该方向。
- 25 马赫 M41（真实道路边界 + 连续空隙选道 + 贴墙不再空按）：
  - 事故：15:31 局 11.91s 车 lane=-0.12，锥在 -0.53(y=.493) 与 +1.68(y=.446)；整数 5 道全被 0.82 半宽覆盖，旧 `plan_lane` 只剩最左 `-2` 道可选 → 打左；但实测左墙在 -1.41（多局实测 -1.41~-1.49），车卡墙后与 -0.49 的锥只隔 0.92 道，12.98s 锥到 y=.811 擦撞 GAME OVER。ring 全程正确检出该锥（36 帧、帧率约 19fps、视觉 15~16ms），**不是距离识别问题**。
  - 修复：`mach25_brain` 新增 `ROAD_LANE_MIN=-1.40 / ROAD_LANE_MAX=2.65 / PLAN_LANE_HALF=0.95`；`plan_lane` 候选改为「墙内整数道 + 锥占道区间之间的安全空隙中点」（float target），上述局会选两锥之间的 `≈+0.575` 向右，而不是墙外 -2；`safety_dodge_steer` 同样把候选夹进真实道路范围；`mach25._apply_steer` 增加真实路墙保护，车已在 -1.40 / +2.65 时不发向外按键（消除 34.64s 对墙空按 0.28s 超时告警）。`Mach25Action.target_lane` 改为 float，ring 记录保留 2 位小数。
- 回归/测试：新增蛇 `test_blind_scan_catches_obstacle_skipped_by_projection`、犬 `test_overhead_break_up_when_triple_condition` / `TestHoundsH17MoveFailPersist`、25 马赫 `TestMach25M41RealRoadBounds`；全量单测 336 项 OK、AST、strict 校验见提交说明。改动后需彻底退出并重启 ZZZ-OD。

## v0.3.12

### 真机修复十四（12-22 14:57–15:01 局：蛇盲帧撞墙；噬魂犬误判结束；25马赫平移过冲撞外墙）

- 蛇对蛇 S37（盲帧外推硬护栏）：
  - 事故：14:58 局蛇头 `(10,3)` 吃完贴墙豆后视觉看丢（`raw.head_cell=None`，ring 23.547s 起 `blind=True`、`solid_near` 只有 `(10,3)`、`food=(10,1)`），tracker 冻结在 `(10,3)`；旧版盲帧分支 `_control` 直接 `return` 保持 LEFT，蛇实际继续前进 0.37s 到达 `(10,1)` 后撞左墙 GAME OVER（15300 分，截图有 `+1200` 与彩色残影）。
  - 修复：`snake_brain.blind_safety_plan(...)` 纯函数——用 `tracker.head + 当前有效朝向 × floor(头龄/格周期)` 外推投影头（最多 12 格并钳回盘内），检查前方 1..3 格（越界 / grid SOLID 敌蛇 / grid PLAYER / tracker+vision 己身）；命中就选垂直方向，候选需从投影格与「滞后 1 格」探针位起转的下一格都安全，优先 runway 最长、并列按 `(cur+1, cur+3)`（LEFT 先 UP 后 DOWN）；两侧都判堵仍选跑道最长那条，绝不继续直行。
  - 接入：`snake_duel._control` 盲帧分支（原 543）和 `tracker.stale` 分支先调 `_blind_safety`；同 `(投影头,方向,逃命方向)` 在 `VISION_SAFETY_DEDUP_S=0.12s` 内去重，受 `TURN_INPUT_COOLDOWN_S` 约束；`_blind_safety_turns` 诊断计数。
- 噬魂犬 H16（取消硬格占比误杀活局）：
  - 事故：15:00 局 Depth166、8460 分、命×2、能量 50 的明显活局（`hounds_end_1797922825061.png`）因 `grid_hard_ratio=68% ≥ 0.55` 持续 4.5s 被 `finish(True,'ended')`；深盘两侧整列固定 HARD + 顶部花纹本来就让硬格占比 65–68%，旧阈值完全不可靠。
  - 修复：`hounds_brain.board_looks_ended(hard_ratio, dog_found, threshold=0.92)`——必须「硬格≥92% 且本帧找不到狗」才进入疑似结算；`_BOARD_INVALID_HARD_RATIO 0.55→0.92`。正常深盘（68% 丢狗帧）不再计时/提前退出。真正结束仍靠 HUD `lives<=0`、`_check_end_once` 结算词或视觉长时间丢失。
- 25 马赫 M40（贴边过冲硬护栏 + 最小按住不再拖晚松手）：
  - 事故：15:00 局实测 lane 0.52 右打去 2 道，护栏 0.22~0.36s，按满最小 0.22s 才松（日志「松开 right 实测车道 0.52→1.80」，ring 松手时约 1.44、v≈5.2），松手后惯性继续滑到 2.27；车半宽≈0.25 道，右沿≈2.52 越过外墙≈2.5 在 ring t=8.41 左右撞墙，随后车体左滑冻结在 1.75（此后 54.93s 的左打/超时告警都是撞停后的无效帧）。
  - 修复一：`mach25_brain.steer_wall_overshoot(lane, lane_vel, steer, lo, hi, coast_tau, margin)`——向外打时若预测停点 `lane + 沿向外速度×τ` 越过外沿 `hi+0.18`（左对称 `lo-0.18`）或当前位置已越过 `hi+0.09`，定时器/主循环立即松手（why=`贴边防过冲`），不受 hold_s 约束；向内回盘永远放行。`palette.MACH25_WALL_STOP_MARGIN=0.18`。
  - 修复二：`_apply_steer` 的最小按住从 `tap_hold_bounds` 下限改为 `max(HOLD_S=0.10, hb_min×MACH25_STEER_HOLD_SCALE=0.55)`（1.48 道目标由 0.22s 降到约 0.12s），让预测到位能提前松；`hb_max` 仍按原上限防抖。
- 回归/测试：新增 `TestSnakeBlindSafety`（撞墙外推、无危险不乱转、SOLID 敌蛇、己身 body 4 项）、`test_wall_overshoot_guard_blocks_outer_overshoot_only`、H16 `board_looks_ended` 5 断言；全量单测 332 项 OK、AST、strict 校验见提交说明。改动后需彻底退出并重启 ZZZ-OD。

## v0.3.11

### 真机修复十三（12-22 14:29–14:34 局：蛇贴墙豆不敢吃+提前转弯撞自己；噬魂犬同色连消/dig_down 按法/狗位抖动；25马赫高速按太短撞锥）

- 蛇对蛇 S36：
  - 贴墙 FOOD 不敢吃：`snake_brain.py` 把 S34 只给贴墙 POWER 的 `run<=1` 豁免（-600→-3）与直行前瞻豁免（-60→0）推广到所有 FOOD/POWER；目标 `(14,28)` 一直被识别为 FOOD/POWER（`rej_head` 只是上次被拒记录），不是白光被当墙。
  - 提前一格发键撞自己：`snake_duel.py` 在 lead 态发键前增加护栏——观察头尚未进食物格时不提前转；从观察格立即转 desired 若下一格越界/SOLID/PLAYER（含尾格）则本轮不发，等观察头真正进格再转。61.437s 事故为 `lookahead_blocked(RIGHT,2)` 触发 hot 立即发 DOWN，键落到观察格 `(13,10)` 时下一格 `(14,10)` 正是尾格。
- 噬魂犬 H15：
  - 机制补齐（游民/米游社/Icy Veins）：4 连通同色普通方块一次消除；上方落块遇到同色会粘住，数量≥4 自动消；`hounds_brain._same_color_group_size` 建模连通群，`_dig_cost` 对大连消群折价（5 块折到 0.3），规划优先吃大连消块；实际仍只按 1 下。
  - `dig_down` 按法：新增 `InputDriver.tap_combo_async(方向键按住 + J)`（`_combo_blocking`，默认 75ms），`soul_hounds.py` dig 改走组合键；旧 FIFO 是 Down 40ms 松开后再按 J，向下挖实际无效，14:31 局狗在 `(4,3)` 连续 dig_down 8s 没挖开正下方 R 块，能量耗尽掉命。
  - 狗位列抖动：`hounds_vision.py` 狗候选评分加同列±1 行粘滞 +0.18，抑制转头时 `(4,3)/(4,4)` 逐帧跳导致 drop/dig_down 交替。
- 25 马赫 M39（延续测试版）：
  - 按键时长物理模型重标：两局实测 250KM/H 按 0.19–0.22s 总位移约 0.9–1.0 道；349KM/H 按 0.14–0.17s 位移 0~0.13 道；398–472KM/H 按 0.14–0.16s 位移 0~0.06 道。旧公式把 60fps 录屏拟合值再除以速度比，高速被压到 0.10–0.15s，车停在 -1.62 被 -1.26 的锥擦中。新公式 `dead=0.08s, τ=0.28s, A=24.5/sr²` 反解按住时长（250/350/400/470 ≈ 0.20/0.24/0.30/0.41s），HOLD_MAX 0.22→0.70。
  - 贴边保护 `STEER_EDGE_MARGIN` 0.45→0.20，lane=-1.62 允许继续左打到 -2 道中心；ARRIVE_TOL 0.28→0.22、COOLDOWN 0.30→0.20、REPRESS_GAP 0.08→0.06。抓屏 47–63ms 仍是帧率瓶颈（下限约 16–19fps），下一轮继续看截屏链路。
- 顺手修 `const.PLUGIN_VERSION` 0.3.9 与 plugin.json 0.3.10 不一致（README 同步 0.3.11）；全量单测 327 项、AST、strict 校验结果见提交说明。

## v0.3.10

### 真机修复十二（12-22 13:46–13:49 局：25马赫把油桶闪电图标当锥；噬魂犬慢；蛇对蛇撞敌蛇身体）

- 25 马赫 M38-beta（按用户要求先测试版，先把识别/截屏帧率做扎实）：
  - 视觉：先识别道具（油桶/怀表/减速牌）再识别尖锥，剔除落在道具本体上的假锥（横向 <0.45 道、纵向 <0.065）；12-22 13:49 局 live ring 的「近锥」与绿色加速油桶逐帧重合，实为桶面紫色闪电图标，直接触发 `safety_dodge` 撞毁；道具检测改半分辨率（1920 宽起）将视觉耗时 21.6→15.4ms，尖锥保持全分辨率。
  - 截屏/帧率：`TICK_MACH25` 0.02→0.005（不再人为 sleep 20ms），日志/ring 实测 帧率、抓屏 ms、视觉 ms、锥纵向速度，按实测看是否达 20fps+；HUD/结算 OCR 仍走后台线程并避开按住窗口。
  - 控制重写：新增 `Mach25Brain.plan_lane` 防守车道规划（y≥0.36 提前评估，`t_hit=(0.84−y)/y_rate` 与横移耗时 `0.12+0.12×距离` 比较，走廊+目标车道一起评分；所有候选被占才 keep），取代旧贴脸 `safety_dodge` 覆盖；仅无威胁时交给价值 DP 吃道具；`lane_plan` 不受「必须停稳居中」闸门限制。
  - 按键时长：新增 `tap_hold_bounds(目标距离, 速度比)`（60fps 录屏实测 250KM/H 按 0.28s 就冲到最外道，含起步延迟与松手滑行拟合：0.5/1/2 道 ≈0.115/0.145/0.20s），每次按下动态设 最小/最大按住（全局 HOLD_S=0.10 / HOLD_MAX=0.22 / TOL=0.28 / COAST_TAU=0.28）；松手日志与 ring `steer_calibration` 记录 `held_ms / moved_lanes / rate_lanes_s / speed_kmh / hold_bound`，下局据此继续回调。
  - 说明：`mach25_enable_m3` 仍需开（用户配置已开）；默认 M3 不变。
- 噬魂犬 H14（提速，三轮自检通过）：`_invincible` 600ms×6 次无碎块由永久拉黑改为 TTL 2.5s 重探（修原地死等 10s）；不稳定帧若下方可走仍发 `drop(falling_unstable)` 加速下落/触发下落攻击，操作层 `drop` 不再受 H1 严格稳定门控，`HOUNDS_STRICT_HOLD_MAX_S` 0.9→0.35s；默认 `safe` 稳健推进不变。
- 蛇对蛇 S35（存活优先，之前已改未提交）：新增敌蛇 SOLID 块识别+0.20s 记忆与两端外推、敌蛇 3 格半径内切换 survival 模式（放弃贴敌蛇诱饵目标、目标权重 0、关闭加速、按离敌最近距离奖励）；敌蛇格/邻近格重罚（620/160/90/10）。12-22 13:46 局根因是食物 (4,15) 紧贴紫敌蛇仍被追；环输入复现改为 `turn_to=DOWN, target=None, boost=False`。
- 全量单测 326 项 OK、AST 61 文件 0 错误、strict 插件校验通过；详见 `docs/设计方案.md` §35、`docs/校准指南.md` §10.17。**需彻底退出并重启 ZZZ-OD** 后再跑验证 25 马赫测试版与噬魂犬提速。

## v0.3.9


### 真机修复十一（12-22 13:08–13:12 局：蛇对蛇撞顶墙；噬魂犬 Depth45/116 卡死；25马赫撞锥）

- 蛇对蛇 S34：非彩虹态下纯 SOLID（四邻无 PLAYER 橙身）上的眼对一律归敌蛇，相邻 PLAYER 的 SOLID 过渡帧也只认 PLAYER 脖子（修掉 `allow_solid=True` 时把敌蛇身体当玩家假头 `(2,9)` 冻结半秒撞墙）；贴顶墙 POWER `(0,8)` 且吃后左右有出口时，`run<=1` 由 -600 改为 -3、直行 2 格撞墙 -60 也不罚（修掉围着魔豆转圈）；删除 S33 `observed_turn_unsafe` 发键前观察态复查（用户反馈用处不大，turn 决策仍由 brain 负责）。
- 噬魂犬 H13：滚屏清缓存补清斯巴达连击/百层/普通挖掘/提交（修 Depth45 新盘斯巴达沿用旧 5 连击被当挖空→左右乒乓 37s 掉命）；`dodge_drop` immediate escape 阈值与 `_walk_in_safe` 统一为 gap≤1（gap≥2 只罚分，不弹回）；严格安全路完全无路时允许 relaxed 风险寻路（仍在悬块下方限 0.9s 提交、仍禁 HARD/刺球、安全路永远优先）修 Depth116 死锁。两处卡死视觉复跑与日志网格一致，无需改视觉。
- 25 马赫 M34–M37：实测车道不再钳到 [-2,2]（护栏 3.2），越界 `edge_recover` 回最近合法车道，`steer_step_target` 防越界回正跨道；新增横向速度 EMA + `steer_arrived_predictive` 预测松手停点；`HOLD_S 0.20→0.12 / ARRIVE_TOL 0.35→0.25 / COAST_TAU 0.16 / COOLDOWN 0.45→0.30 / REVERSE_LOCK 0.32→0.22`（按两日 99 次真机转向日志重标）；锥单帧丢检保持 `MACH25_HAZARD_CARRY_S=0.10`（连续丢检按原始时间到期不续命）；ring 新增 `v`/`car_y`。
- 全量单测 318 项 OK、AST 61 文件 0 错误、strict 插件校验通过；详见 `docs/设计方案.md` §34、`docs/校准指南.md` §10.16。需彻底退出并重启 ZZZ-OD 生效。


### 真机修复十（12-22 12:18–12:24 局：蛇对蛇撞刺球；噬魂犬 Depth26 死等 48s；25马赫撞锥/不拿油钟）

- 蛇对蛇 S33：新增 `observed_turn_unsafe`，直行安全时若转向会在观察格立即生效后撞己身/障碍或进入非食物 1 格死胡同，取消转向保持直行；非食物 `run<=1` 罚分 -60→-600。死亡链 80.72s obs(22,12) 朝 UP，LEFT/RIGHT 均不安全，ring 刺球 `(21,9)-(22,10)` 早已识别、非视觉漏判。
- 噬魂犬 H12：`_escape_overhead` 在 `gap<=1` 时允许连挖「正上方完全无落块」的斯巴达打通安全列，修复 Depth26 右侧斯巴达被跳过→`wait(overhead_cornered)` 死等 48s 掉命；默认 profile 与配置兜底改为 `safe`（稳健推进），`safe` 找石榴阈值 18s→27s；斯巴达仍 5 下、硬块/地刺不挖。视觉分类无误（截图左侧是紫软块 P，右侧才是斯巴达）。
- 25 马赫 M33：`MACH25_CAR_ROW_Y` 0.92→0.722（实测蓝焰 y=0.7217，旧 pitch 放大 1.46×）；`Mach25Vision` 记录实测 `car_y`，`Mach25._update_lane_from_anchor` 用 `raw.car_y` 换算车道；车在左二道 (0.368) 由 -1.41 恢复为 -2.06，修掉贴边误判/ping-pong 和伪半车道挡主动换道。锁定参数 `0.20/0.30/0.35/0.45/0.08`、M3 默认关不变。
- 全量单测 309 项 OK、AST 61 文件 0 错误、strict 插件校验通过；详见 `docs/设计方案.md` §33、`docs/校准指南.md` §10.15。需彻底退出并重启 ZZZ-OD 生效。


### 真机修复九（12-22 11:26–11:34 局：噬魂犬两处卡住/低能量停住/石榴不掉落；蛇对蛇撞敌蛇；25马赫撞锥；S31 并行项）

- 噬魂犬 H11：盘面明显滚动（≥4 格变化）时清空屏坐标拉黑缓存（`_exhausted/_blocked_layers/_invincible/_move_block_until`），修复滚屏后新斯巴达被当已打满而 `stuck_wait` 30s；走位前检查头顶落块（`_walk_in_safe`），石榴格不安全时不追进去，避免 `move_left/right(dodge_drop)` 乒乓；新增 `_plan_drop_support`（石榴在软块上方时走到支撑块旁拆支撑让石榴掉落，reason=`break_fruit_support`）；低能量无更深路径时先 `dig_down`/侧向软块（`energy_dig/explore_dig_*`）不再原地 wait。能量 OCR 核对：右侧 HUD 采样约 3s 一次、读数基本准确但有 1–3s 滞后，新增 `_effective_energy` 在采样间按 1 能量/秒外推（仅显示/低能量阈值更及时，不改采样间隔）。
- 蛇对蛇 S32：敌蛇身体漏判修复——靠近金豆/道具（8 邻域）的 SOLID 中，占格比例 ≥`SNAKE_SOLID_STRONG_FRACTION=0.40` 的强占格首帧立即 SOLID（仅 22–40% 弱占格仍需 2 帧确认）；`SNAKE_ENEMY_HSV` 放宽到 124–172/80–255/100–255；ring 新增 `solid_near` 记录蛇头 3 格内 SOLID 格。S31 并行项：5 紧急补发去重（`EMERG_DEDUP_S=0.10`，同格同向 0.10s 内抑制但下一步会撞时不抑制，日志 `EMERG_DECIDE/RESEND/SUPPRESSED`）；6a 长度≥20 尾部可达性 shadow（ring `tail_risk`，只记录不降权）；6b 加速建议迟滞 shadow（直行≥3 格且连续同向≥2 格，保持 0.20s/关闭 0.15s，状态行 `建议加速%`、ring `boost_shadow`）；2a 无食物/道具锚点直接返回空光晕掩码（不再空跑全图 inRange；新食物已在当前帧 food_mask 中不会漏）；2b 眼白 ROI 与 2c 分段计时沿用 S30。
- 25 马赫 M32：视觉锥合并容差从 0.75 道收紧为 `MACH25_HAZARD_MERGE_LANE_TOL=0.32` / `MACH25_HAZARD_MERGE_Y_TOL=0.04`，相邻两锥不再被合成中间假车道（19.80s +0.13/+1.05@0.68 曾合成 +0.43 导致保命看不到本车道锥）；保命车道半宽 `SAFETY_LANE_HALF` 0.55→0.65（车在 1.16 道仍看见 1.05 道锥）。锁定参数 0.20/0.30/0.35/0.45/0.08、M3 默认关不变。车停在 1.25–1.47 道间的回正/控向问题留待下轮真机数据。
- 全量单测 301 项 OK、AST 61 文件 0 错误、strict 插件校验通过；详见 `docs/设计方案.md` §32、`docs/校准指南.md` §10.14。需彻底退出并重启 ZZZ-OD 生效。

### 真机修复八（12-21 22:48 局：噬魂犬 7130 / 25马赫 8303 撞锥）

- 噬魂犬 H10：重写策略为「统一危险地图 + 带权最短路」——头顶悬块按空隙罚分直接进寻路（不再与 BFS 打架），不稳定帧只等稳定（除紧急），斯巴达 5 连击/百层块/无敌块/地刺规则保留；同格同方向横移连续 3 次未换格拉黑 0.8s；删除操作层「自动反向补键」并把横移按住提到 90ms。修复 (4,5) 原地卡死后被反向送进悬块列砸死。
- 25 马赫 M31：锥色收紧为单段高饱和紫（删 118–136 段），近场按面积过滤车尾焰，修正 `MACH25_CAR_ZONE=(0.085,0.80)` 不再吞掉贴车大真锥；保命选道改为横移走廊感知（车 -0.62 锥 -1.06 不再往左穿锥）；主动换道要求车停稳在车道中心且走廊/目标道无近锥；松手 0.32s 内禁反向打（真锥 y≥0.78 例外）。
- 蛇对蛇本轮不改；S31 候选优化分低风险可并行（补发去重/光晕锚点/眼白 ROI）与先 shadow（尾部可达性、加速迟滞、棋盘底色计时）两批。
- 全量单测 292 项 OK、AST 61 文件 0 错误、strict 插件校验通过。详见 `docs/设计方案.md` §31、`docs/校准指南.md` §10.13。

### 蛇对蛇 S30：视觉提速 + 时域抗误识别

- 性能：棋盘裁剪区 ≥360×320 时彩色掩码/积分/光晕/食物道具连通域改在 0.5× 工作图（面积 1/4）计算；光晕 near 邻域按锚点缩略图缓存；眼白只扫 `PLAYER/SOLID` 候选格 ROI；状态行新增 `视觉 xxms[分段 prep/masks/blobs/cells/eyes/head ×0.5]`。
- 时域：金豆/道具光晕改为向下偏移椭圆（横 ±1.5 / 上 0.5 / 下 1.5 格），不再误抹锚点上方淡色障碍；刺球连续 2 帧确认后写入本局静态障碍记忆（遮挡单帧仍判 SOLID）；靠近食物/道具的新 SOLID 需 2 帧确认，glow 歧义格不新造墙，消失需连续 2 帧空才释放。
- 仅改视觉与状态日志，决策/追踪不变；全量 320 项单测 OK、AST 61 文件 0 错误。详见 `docs/设计方案.md` §30、`docs/校准指南.md` §10.12。

### 真机修复七（12-21 21:42–21:43 两局 25马赫 2526/2442 撞锥；蛇对蛇 158100）

- 25 马赫 M28：车锚倾斜帧低像素兜底——变道倾斜时蓝焰只剩 14~20px 被旧下限 30px 拒掉，导致按住 0.31s 车锚冻结、闭环冲到 MAX 过冲；现 ≥8px 且质心距上次车锚 ≤0.09 即采信（远离车身的蓝色装饰仍拒绝）。
- 25 马赫 M29：保命闪避候选加离中心罚分 `SAFETY_EDGE_BIAS=0.04`，威胁并列时不再默认往左侧边道躲，优先回中间车道。
- 蛇对蛇本轮无改动，158100 表现稳定。
- M3 代码默认关不变；M7 单向到位判定延后；S6/H4/BOOST_MIN_HOLD_S 搁置不变。
- 详见 `docs/设计方案.md` §29、`docs/校准指南.md` §10.11。

### 真机修复六（12-21 21:12–21:14 蛇 14100 撞墙 / 25马赫 3662「直接不躲」）

- 25 马赫 M26：视觉锥/道具绝对车道改为 `(x−0.5)/pitch(y)`，修复旧公式把车锚混进目标 y 透视导致的同车道误判、闪避反向/来回抽；`play_loop` 去掉车道差平移。
- 25 马赫 M27：新增 `MACH25_STEER_REPRESS_GAP_S=0.08`，任意两次按键间留 80ms 空档，修复松手后立刻同方向重按被游戏丢键。
- 蛇对蛇 S28：拐弯进 `run==2` 贴墙走廊重罚 -12；S29：盲帧沿用上限 `BLIND_HOLD_MAX_S=0.35s`，退化状态视为丢失并落盘死亡帧/死前 ring。
- 详见 `docs/设计方案.md` §28、`docs/校准指南.md` §10.10。

### 真机修复五（12-21 20:29–20:32 蛇 18000/20500 撞自己 / 25马赫 7611 闪避不及时）

- 蛇对蛇 S25：`run<=1` 死走廊重罚（非食物格或贴墙/出界/障碍一律 -60）；S26：盲帧保守沿用上帧状态；S27：盲帧猜头排除上帧身体格。
- 25 马赫 M21：事件按 y 降序 + DP 首事件步长 `CAR_Y−y`（不再为远处时钟无视近锥横跨 2 道；无敌期纯锥事件不参与规划）；M22：闭环目标统一相邻整数车道 + 急闪覆盖冷却；M23：车锚跳变确认加等速一致 + 按车道差平移锥/道具车道；M24：HUD/结算 OCR 后台线程化（主循环不再停帧 0.18–0.37s）+ `_timer_release` 收紧至 0.008s。
- 详见 `docs/设计方案.md` §27、`docs/校准指南.md` §10.9。

### 真机修复四（12-21 19:25 蛇 3500 绕豆自堵 / 19:26 25马赫 3755 撞锥）

- 蛇对蛇 S21：提前一格（lead）决策，追豆不再漏一格绕圈；S22：`_vision_safety` 只判单个最可信朝向；S23：盲帧猜头改「最长简单链 + 离上帧头最近」；S24：`high_score` 目标 ≤6 格不加速。
- 25 马赫 M17：紫锥第二段 S 下限 110→150 + `MACH25_CONE_MIN_FILL=0.35`，消除怀表边缘假锥；M18：贴边保护重写（仅进入最外侧车道外半区才拦，`MACH25_STEER_EDGE_MARGIN` 0.05→0.45）；M19：松手回到「闭环到位优先，0.20s 最小按住、MAX=0.30 兜底超时」+ `_apply_steer` 用 `action.target_lane`；M20：每帧环形缓冲落盘 `mach25_ring_*.json` + 动作日志带近锥 + 代码戳纳入 brain/vision/palette。
- 详见 `docs/设计方案.md` §26、`docs/校准指南.md` §10.8。

### 真机修复三（12-21 18:48 蛇 66100 撞刺球 / 18:50 25马赫 2526 撞锥）

- 蛇对蛇 S17b：`glow_background_mask` 降采样膨胀（视觉 109ms→约 26ms）；S19/S19b：刺球显式识别（`SNAKE_SPIKE_HSV` + 必须 2×2 整块 + 四格均值 ≥0.20，标 SOLID）；S20：食物/道具按连通域质心归格。
- 25 马赫 M15：金色隧道紫锥 H 上界 165→176、`MACH25_CONE_ASPECT` 下界 0.55→0.35；M16：假道具过滤（`MACH25_BOOST_HSV` 上界 45→34、`MACH25_ITEM_CAR_EXCLUDE`、道具 4× 最小面积、近场/车体过滤、独立静止过滤）。
- 详见 `docs/设计方案.md` §25、`docs/校准指南.md` §10.7。

### 真机修复二（12-21 17:44 蛇 59000 自绕死 / 17:45 25马赫 3989 撞障碍）

- 开局日志新增 `代码戳=`（模块 mtime，核对是否重启）。
- 蛇对蛇 S17：光晕只认金豆/道具 1.5 格内（`SNAKE_GLOW_CONTEXT_CELLS`）；S18：晚一格转向陷阱保护（罚 140+10/格）。
- 25 马赫 M14：打方向窗口（按住中 + 松手 0.12s 内）推迟 HUD/结算 OCR（`MACH25_OCR_DEFER_AFTER_RELEASE_S`），防止 0.20s 被拖成 0.41s 过冲。
- 详见 `docs/设计方案.md` §24、`docs/校准指南.md` §10.6。

### 真机修复一（12-21 17:20 蛇 34000 自撞 / 17:21 25马赫 2694 顶右墙）

- 蛇对蛇 S15/S16：金豆高亮光晕不再算「占据」（`SNAKE_GLOW_HSV`）；SOLID 格上的白眼离上次蛇头 >2 格一律拒（`SNAKE_SOLID_HEAD_MAX_STEP`）；同一格内不再改主意补发反方向（`_cmd_lock_dir`）。
- 25 马赫 M13：换道按住改 `threading.Timer` 0.20s 到点松手；向外换道预计越过外沿 0.05 道即跳过（`MACH25_STEER_EDGE_MARGIN` + `steer_edge_blocked`）。
- 详见 `docs/设计方案.md` §23、`docs/校准指南.md` §10.5。

### 其他 0.3.9 内容

- 蛇对蛇 S7–S11、噬魂犬 H5–H9、25马赫 M7–M11、怪奇旅伴 B1–B4（代码已改、实机未验证）与之前各版本改动见 `docs/设计方案.md`。