"""怪奇旅伴商店购买优先级表（纯数据）。

每个流派对应一组 (关键词, 权重, 备注)。商店商品名称 OCR 文本命中关键词时取最高权重。
关键词覆盖：探梦者推荐旅伴、道具、通用强力羁绊。未命中的商品权重为 0，不自动购买。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BuyRule:
    keyword: str
    weight: float
    note: str = ''


PROFILE_LABELS: dict[str, str] = {
    'balanced': '通用均衡',
    'cabbage': '玉菜·小白菜流',
    'treasure': '阿吞·寻宝流',
    'king': '卡牌国王·旅伴流',
    'purple': '紫紫·碰撞流',
    'oldkid': '老顽童·爆炸流',
}

SHOP_PRIORITY: dict[str, tuple[BuyRule, ...]] = {
    'balanced': (
        BuyRule('彩虹', 9.0, '强力范围输出'),
        BuyRule('虹彩光碟', 9.0, '主角攻击时范围伤害'),
        BuyRule('羽毛笔', 8.8, '刷新费-1 并可叠加，商店经济核心引擎'),
        BuyRule('希望', 8.6, '后期高价值大件，波次越靠后越强'),
        BuyRule('平和水', 8.5, '全队伤害/暴击/护盾'),
        BuyRule('便当盒', 8.4, '前期复利滚金币，越早买收益越高'),
        BuyRule('噩梦', 8.2, '后期高风险高收益，残局前补强'),
        BuyRule('走音磁带', 8.2, '旅伴数量越多伤害越高，召伴流核心'),
        BuyRule('香水', 8.0, '受伤成长'),
        BuyRule('小白菜', 8.0, '白菜羁绊核心'),
        BuyRule('眯眼狐', 8.0, '按刷新费叠伤害，配合羽毛笔质变'),
        BuyRule('关刀', 8.0, '强力旅伴武器'),
        BuyRule('三叉戟', 7.5, '强力旅伴武器'),
        BuyRule('双头剑', 7.5, '强力旅伴武器'),
        BuyRule('石中剑', 7.5, '强力旅伴武器'),
        BuyRule('咬咬', 7.8, '按怪物数量成长，持久战伤害核心'),
        BuyRule('护颈环', 7.8, '70金币等价护甲，前期最稳生存装'),
        BuyRule('怪味饮料', 7.6, '首次刷新费用-2，前期提速找核心'),
        BuyRule('毛线手套', 7.2, '25%远程减伤，应对远程弹幕'),
        BuyRule('橙悦', 7.0, '幸运/体型'),
        BuyRule('早睡', 7.0, '半血回复+减伤，挂机生存件'),
        BuyRule('饺子', 7.0, '拾取回血，提升续航'),
        BuyRule('清泉水', 6.8, '前期稳定回血'),
        BuyRule('贪婪', 6.8, '前期加金币，后期可转分数'),
        BuyRule('忍耐', 6.5, '击退与攻速'),
        BuyRule('安眠眼罩', 6.5, '寻宝'),
        BuyRule('尖刺瑜伽球', 6.5, '护甲与碰撞'),
        BuyRule('胆怯', 6.5, '后期生存兜底，半血以下减伤'),
        BuyRule('勇气', 6.0, '护甲'),
        BuyRule('寂静闹钟', 6.0, '每秒自伤触发爆炸'),
        BuyRule('酸味橘子', 6.0, '主角攻速上限'),
        BuyRule('电视头', 5.5, '宝箱羁绊'),
        BuyRule('尖帽巫', 5.5, '宝箱羁绊'),
        BuyRule('海盗', 5.5, '宝箱羁绊'),
    ),
    'cabbage': (
        BuyRule('小白菜', 10.0, '玉菜被动：购买即+1弹道，3棵合成二级旅伴，5棵7折'),
        BuyRule('虹彩光碟', 8.5, '远程/攻速流核心道具'),
        BuyRule('橙悦', 8.0, '幸运提高小白菜刷新'),
        BuyRule('酸味橘子', 7.0, '弹道拉满后爆发'),
        BuyRule('平和水', 6.5, '全队增伤'),
        BuyRule('远程', 5.0, '远程增幅'),
        BuyRule('攻速', 5.0, '攻击速度'),
    ),
    'treasure': (
        BuyRule('安眠眼罩', 10.0, '寻宝核心'),
        BuyRule('忍耐', 9.0, '宝箱旅伴击退与攻速'),
        BuyRule('香水', 7.0, '受伤成长'),
        BuyRule('平和水', 7.0, '全队增伤'),
        BuyRule('寻宝', 8.0, '寻宝属性'),
        BuyRule('幸运', 6.5, '幸运'),
        BuyRule('电视头', 8.0, '宝箱羁绊'),
        BuyRule('尖帽巫', 8.0, '宝箱羁绊'),
        BuyRule('海盗', 8.0, '宝箱羁绊'),
        BuyRule('彩虹', 6.0, '范围输出'),
    ),
    'king': (
        BuyRule('关刀', 10.0, '卡牌国王共享属性给持有者'),
        BuyRule('三叉戟', 9.5, '强力旅伴武器'),
        BuyRule('双头剑', 9.5, '强力旅伴武器'),
        BuyRule('石中剑', 9.5, '强力旅伴武器'),
        BuyRule('香水', 8.5, '受伤成长'),
        BuyRule('平和水', 8.5, '全队增伤/护盾'),
        BuyRule('彩虹', 7.0, '范围输出'),
    ),
    'purple': (
        BuyRule('尖刺瑜伽球', 10.0, '护甲+碰撞伤害'),
        BuyRule('碰撞', 8.0, '碰撞伤害'),
        BuyRule('香水', 7.0, '受伤成长'),
        BuyRule('平和水', 7.0, '全队增伤/护盾'),
        BuyRule('护甲', 6.0, '护甲'),
        BuyRule('勇气', 6.5, '护甲'),
    ),
    'oldkid': (
        BuyRule('寂静闹钟', 10.0, '每秒自伤持续触发爆炸'),
        BuyRule('勇气', 9.0, '四叶草/水果羁绊加护甲'),
        BuyRule('四叶草', 8.5, '提升爆炸伤害'),
        BuyRule('水果', 7.5, '生命恢复'),
        BuyRule('平和水', 7.0, '全队增伤/护盾'),
        BuyRule('香水', 6.0, '受伤成长'),
    ),
}


def score_item_name(profile: str, item_name: str) -> tuple[float, str]:
    """返回 (权重, 命中关键词/说明)，未命中返回 (0.0, '')。"""
    if not item_name:
        return 0.0, ''
    rules = SHOP_PRIORITY.get(profile) or SHOP_PRIORITY['balanced']
    best_w = 0.0
    best_key = ''
    for rule in rules:
        if rule.keyword and rule.keyword in item_name and rule.weight > best_w:
            best_w = rule.weight
            best_key = rule.keyword
    return best_w, best_key