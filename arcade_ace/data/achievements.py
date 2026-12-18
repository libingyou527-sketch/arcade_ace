"""电玩店四款小游戏成就图鉴（纯数据）。

字段说明：
- game_id: 所属小游戏
- name: 成就名（未核对到官方中文名时留空字符串）
- desc: 达成条件
- auto: 自动化可达性估计
    * 'auto'   —— 策略/配置对应的 profile 可稳定自动完成
    * 'semi'   —— 需要特定运气或较长多局累积，插件能持续尝试但无法保证每局达成
    * 'manual' —— 依赖特殊死法/剧情选择，建议手动或仅作娱乐
- hint: 对应的 profile / 配置建议
"""

from __future__ import annotations

from dataclasses import dataclass

from ..const import GAME_BIZARRE_BRIGADE, GAME_MACH25, GAME_SNAKE_DUEL, GAME_SOUL_HOUNDS


@dataclass(frozen=True)
class Achievement:
    game_id: str
    name: str
    desc: str
    auto: str = 'semi'
    hint: str = ''


ACHIEVEMENTS: tuple[Achievement, ...] = (
    # ------------------------------------------------------------ 蛇对蛇（31）
    Achievement(GAME_SNAKE_DUEL, '', '单局获得 50000 分', 'auto', 'snake_profile=balanced'),
    Achievement(GAME_SNAKE_DUEL, '地头蛇', '单局获得 100000 分', 'auto', 'snake_profile=balanced/high_score'),
    Achievement(GAME_SNAKE_DUEL, '盘踞一方', '单局获得 300000 分', 'auto', 'snake_profile=high_score'),
    Achievement(GAME_SNAKE_DUEL, '', '单局获得 1000000 分', 'semi', 'snake_profile=high_score，长局'),
    Achievement(GAME_SNAKE_DUEL, '', '单局获得 3000000 分', 'semi', 'snake_profile=high_score，长局'),
    Achievement(GAME_SNAKE_DUEL, '', '单局获得 10000000 分', 'semi', 'snake_profile=high_score，超长局'),
    Achievement(GAME_SNAKE_DUEL, '', '单局获得 30000000 分', 'semi', 'snake_profile=high_score，超长局'),
    Achievement(GAME_SNAKE_DUEL, '', '累计吞噬 30 个「魔豆」', 'auto', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '吞象', '累计吞噬 100 个「魔豆」', 'auto', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '累计吞噬 200 个「魔豆」', 'auto', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '累计吞噬 1000 个「魔豆」', 'semi', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '累计获得 5 个道具', 'auto', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '累计获得 20 个道具', 'auto', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '大胃王', '累计获得 100 个道具', 'semi', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '累计获得 300 个道具', 'semi', '多局累积'),
    Achievement(GAME_SNAKE_DUEL, '', '自身长度达到 20', 'auto', 'snake_profile=balanced'),
    Achievement(GAME_SNAKE_DUEL, '庞然大物', '自身长度达到 40', 'auto', 'snake_profile=balanced/high_score'),
    Achievement(GAME_SNAKE_DUEL, '', '自身长度达到 60', 'semi', 'snake_profile=high_score'),
    Achievement(GAME_SNAKE_DUEL, '', '自身长度达到 90', 'semi', 'snake_profile=high_score'),
    Achievement(GAME_SNAKE_DUEL, '', '自身长度达到 120', 'semi', 'snake_profile=high_score（约等于绕边一周长度）'),
    Achievement(GAME_SNAKE_DUEL, '', '单次加速超过 10 秒', 'auto', 'snake_profile=boost_marathon'),
    Achievement(GAME_SNAKE_DUEL, '', '单次加速超过 30 秒', 'auto', 'snake_profile=boost_marathon'),
    Achievement(GAME_SNAKE_DUEL, '', '单次加速超过 60 秒', 'semi', 'snake_profile=boost_marathon'),
    Achievement(GAME_SNAKE_DUEL, '', '单次加速超过 120 秒', 'semi', 'snake_profile=boost_marathon'),
    Achievement(GAME_SNAKE_DUEL, '', '击毁其他蛇 1 次', 'auto', 'snake_profile=balanced'),
    Achievement(GAME_SNAKE_DUEL, '战术大师', '用身体拦住其他蛇 30 次', 'semi', 'snake_profile=balanced/high_score'),
    Achievement(GAME_SNAKE_DUEL, '', '用身体拦住其他蛇 100 次', 'semi', 'snake_profile=high_score，长局'),
    Achievement(GAME_SNAKE_DUEL, '短小精悍', '游戏结束时自身长度为 1', 'auto', 'snake_profile=short_life'),
    Achievement(GAME_SNAKE_DUEL, '禁止通行', '撞击边界死亡', 'auto', 'snake_profile=crash_wall'),
    Achievement(GAME_SNAKE_DUEL, '冤家路窄', '撞击其他蛇死亡', 'semi', 'snake_profile=crash_enemy'),
    Achievement(GAME_SNAKE_DUEL, '', '解锁「蛇对蛇」全部成就', 'manual', '集齐以上全部成就后自动解锁'),

    # ------------------------------------------------------------ 噬魂犬3（31）
    Achievement(GAME_SOUL_HOUNDS, '清扫表面', '到达深度 100 米', 'auto', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '自由挖掘', '到达深度 200 米', 'auto', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '到达深度 300 米', 'auto', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '到达深度 400 米', 'semi', 'hounds_profile=depth/safe'),
    Achievement(GAME_SOUL_HOUNDS, '遥望冥府', '到达深度 500 米', 'semi', 'hounds_profile=depth/safe'),
    Achievement(GAME_SOUL_HOUNDS, '', '到达深度 600 米', 'semi', 'hounds_profile=safe'),
    Achievement(GAME_SOUL_HOUNDS, '', '到达深度 800 米', 'semi', 'hounds_profile=safe'),
    Achievement(GAME_SOUL_HOUNDS, '回归冥府', '到达深度 1000 米', 'semi', 'hounds_profile=safe，长局'),
    Achievement(GAME_SOUL_HOUNDS, '冥后的赐福', '获得 1 个「艳色石榴」', 'auto', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '大吃大嚼', '累计获得 60 个「艳色石榴」', 'semi', 'hounds_profile=pomegranate'),
    Achievement(GAME_SOUL_HOUNDS, '', '累计获得 1000 个「艳色石榴」', 'semi', 'hounds_profile=pomegranate，多局累积'),
    Achievement(GAME_SOUL_HOUNDS, '阻塞疏通', '累计吞噬 2000 个「灵魂块」', 'auto', 'hounds_profile=depth，多局累积'),
    Achievement(GAME_SOUL_HOUNDS, '', '累计吞噬 10000 个「灵魂块」', 'semi', 'hounds_profile=depth，多局累积'),
    Achievement(GAME_SOUL_HOUNDS, '', '累计吞噬 20000 个「灵魂块」', 'semi', 'hounds_profile=depth，多局累积'),
    Achievement(GAME_SOUL_HOUNDS, '惯性定律', '下蹲坠落砸碎「灵魂块」', 'auto', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '闪电神经', '击中下落的「灵魂块」', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '苹果落下', '被坠落的「灵魂块」砸死', 'manual', '特殊死法，建议手动'),
    Achievement(GAME_SOUL_HOUNDS, '带刺的栅栏', '被「斯巴达英魂块」刺死', 'manual', '特殊死法，建议手动'),
    Achievement(GAME_SOUL_HOUNDS, '牧羊犬', '获得「金羊毛」', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '勇者的传承', '获得「残破的桂冠」', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '咬合强化', '获得「血月犬牙」', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '燃魂猛犬', '获得「焰魂长牙」', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '单次下蹲坠落砸碎多个灵魂块', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '单次下坠超过 10 格', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '单局获得高额分数', 'semi', 'hounds_profile=depth/safe'),
    Achievement(GAME_SOUL_HOUNDS, '', '在一关中吃完所有艳色石榴', 'manual', '关卡限定，建议手动'),
    Achievement(GAME_SOUL_HOUNDS, '', '使用「群猎」模式完成挑战', 'manual', '多人模式，建议手动'),
    Achievement(GAME_SOUL_HOUNDS, '', '累计获得金币/分数里程碑', 'semi', '多局累积'),
    Achievement(GAME_SOUL_HOUNDS, '', '无尽/深层挑战类成就', 'semi', 'hounds_profile=safe'),
    Achievement(GAME_SOUL_HOUNDS, '', '特殊道具组合类成就', 'semi', 'hounds_profile=depth'),
    Achievement(GAME_SOUL_HOUNDS, '', '解锁「噬魂犬3」全部成就', 'manual', '集齐以上全部成就后自动解锁'),

    # ------------------------------------------------------------ 25马赫（30）
    Achievement(GAME_MACH25, '', '使用「涡旋出租车」单局行驶 1 分钟', 'auto', 'mach25_profile=survive'),
    Achievement(GAME_MACH25, '', '使用「滑行小黄鸭」单局行驶 1 分钟', 'auto', '切换角色后 mach25_profile=survive'),
    Achievement(GAME_MACH25, '', '使用「魔壶」单局行驶 1 分钟', 'auto', '切换角色后 mach25_profile=survive'),
    Achievement(GAME_MACH25, '', '使用「迷你飞碟」单局行驶 1 分钟', 'auto', '切换角色后 mach25_profile=survive'),
    Achievement(GAME_MACH25, '', '使用「异星兽」单局行驶 1 分钟', 'auto', '切换角色后 mach25_profile=survive'),
    Achievement(GAME_MACH25, '', '使用「涡旋出租车」进入一次无敌状态', 'auto', 'mach25_profile=invincible_hunt'),
    Achievement(GAME_MACH25, '', '使用「滑行小黄鸭」进入一次无敌状态', 'auto', '切换角色后 mach25_profile=invincible_hunt'),
    Achievement(GAME_MACH25, '', '使用「魔壶」进入一次无敌状态', 'auto', '切换角色后 mach25_profile=invincible_hunt'),
    Achievement(GAME_MACH25, '', '使用「迷你飞碟」进入一次无敌状态', 'auto', '切换角色后 mach25_profile=invincible_hunt'),
    Achievement(GAME_MACH25, '', '使用「异星兽」进入一次无敌状态', 'auto', '切换角色后 mach25_profile=invincible_hunt'),
    Achievement(GAME_MACH25, '', '使用「涡旋出租车」单局获得 20000 分', 'auto', 'mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '使用「异星兽」单局获得 20000 分', 'auto', '切换角色后 mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '使用「滑行小黄鸭」单局获得 20000 分', 'auto', '切换角色后 mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '使用「魔壶」单局获得 20000 分', 'auto', '切换角色后 mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '使用「迷你飞碟」单局获得 20000 分', 'auto', '切换角色后 mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '使用「涡旋出租车」累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '使用「异星兽」累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '使用「滑行小黄鸭」累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '使用「魔壶」累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '使用「迷你飞碟」累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '累计获得 50000 分', 'auto', '多局累积'),
    Achievement(GAME_MACH25, '', '单局得分超过 50000 分', 'semi', 'mach25_profile=high_score'),
    Achievement(GAME_MACH25, '', '累计获得 100000 分', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '', '超越自己的历史最佳成绩', 'auto', '自动触发'),
    Achievement(GAME_MACH25, '', '单局 100000 分里程碑', 'semi', 'mach25_profile=high_score，长局'),
    Achievement(GAME_MACH25, '视若珍宝', '使用「异星兽」不破坏圆环并让计时自然耗尽完成一局', 'auto', '切换异星兽 + mach25_profile=pacifist'),
    Achievement(GAME_MACH25, '死水', '被第一排尖锥挡住（撞上首批路障）', 'auto', 'mach25_profile=first_crash'),
    Achievement(GAME_MACH25, '选择困难症', '在选车界面切换角色 10 次后完成一局', 'auto', 'mach25_switch_times=10'),
    Achievement(GAME_MACH25, '', '累计行驶时间/道具类里程碑', 'semi', '多局累积'),
    Achievement(GAME_MACH25, '冠军车手·街机版', '完成「25马赫」全部 30 个成就', 'manual', '集齐以上全部成就后自动解锁'),

    # ------------------------------------------------------------ 怪奇旅伴
    Achievement(GAME_BIZARRE_BRIGADE, '', '使用「阿工」通关难度 5', 'semi', 'brigade_character=阿工 + brigade_profile=balanced'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '使用「玉菜」通关难度 5', 'semi', 'brigade_character=玉菜 + brigade_profile=cabbage'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '使用「卡牌国王」通关难度 5', 'semi', 'brigade_character=卡牌国王 + brigade_profile=king'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '使用「紫紫」通关难度 5', 'semi', 'brigade_character=紫紫 + brigade_profile=purple'),
    Achievement(GAME_BIZARRE_BRIGADE, '英雄之旅', '使用「斗笠客」通关难度 5', 'semi', 'brigade_character=斗笠客'),
    Achievement(GAME_BIZARRE_BRIGADE, '冰雪传说', '使用「英雄之旅」通关难度 5', 'semi', 'brigade_character=英雄之旅'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '使用其他探梦者通关难度 5（每个角色 1 项）', 'semi', 'brigade_character 逐一切换'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '抵达 100 波次', 'semi', '长局 + 成型流派（如 cabbage）'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '累计通关次数类成就', 'semi', '多局累积'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '累计获得金币 / 单局金币里程碑', 'semi', '多局累积'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '单次战斗金币达到高额', 'semi', '高幸运 / 白菜折扣流派'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '拥有多名旅伴 / 高星级旅伴', 'semi', '商店自动购买 + 合成'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '累计消耗糖果', 'semi', '多局累积'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '解锁新探梦者（完成指定条件）', 'semi', '多局游玩自然解锁'),
    Achievement(GAME_BIZARRE_BRIGADE, '', '完成各难度通关', 'auto', '自动挑战'),
)


def achievements_of(game_id: str) -> list[Achievement]:
    """返回指定小游戏的成就列表。"""
    return [a for a in ACHIEVEMENTS if a.game_id == game_id]


def achievement_stats(game_id: str | None = None) -> dict[str, int]:
    """统计各可达性等级的数量。"""
    items = ACHIEVEMENTS if game_id is None else achievements_of(game_id)
    result = {'auto': 0, 'semi': 0, 'manual': 0, 'total': len(items)}
    for item in items:
        if item.auto in result:
            result[item.auto] += 1
    return result