# -*- coding: utf-8 -*-
"""连胜 / 连败徽标的文案与语气（全项目唯一实现）

原来同一个概念在两个页面上各写一份：

* `friend_activity._streakBadge()` —— 只报 |连胜| ≥ 2
* `favorite_panel._streakText()`   —— 额外报 ±1（「1 胜」「1 负」）

两处返回的**都是** `(文字, 语气)`，语气又是同一套令牌名，所以任何一次改文案
（比如设计稿改成「连胜 2」这种词在前面的写法）都得记着改两处；漏一处的表现
是「同一件事在总览 [03] 和战绩查询侧栏里长得不一样」，而这种差异没有任何
测试会拦。

阈值不同**不是**笔误，是产品决定：好友动态一行还要塞段位 / 队友 / 最近五局，
±1 不值得占位；关注卡是一张独立卡片，±1 也放得下。所以收敛成「一个函数 +
一个开关」，而不是把两处行为拉平 —— 拉平就等于有一个页面悄悄少显示东西。

文案用「连胜 2」而不是「2 连胜」：设计稿的 `.tag win` 写的就是 `连胜 2`
（`03-overview.html` / `06-search.html` 都一样），`game_data` 里的徽标也是
同一个词序。三项对齐之后，全应用只有这一种写法。
"""


def streakBadge(summary: dict, singles: bool = False) -> tuple:
    """连胜连败 -> (文字, 语气令牌名)

    `singles=False`（好友动态）：只有 ≥2 才出徽标，否则返回空串。
    `singles=True` （关注卡）：±1 也出「1 胜」「1 负」。

    连败那一档仍返回 `'red'`（= `sideRed`）。**这不是笔误**：这一段**故意**
    保持和项目里其余 7 处胜负着色一致（`career_row` / `game_row` /
    `match_detail_view` / `player_card` 全都用 `color('red')`）。单独把这里换成
    `loss` 会让同一屏上出现两种红，而 `red` → `loss` 的语义迁移是要**整批**做的
    （含 4 个测试文件的断言），不在 B4b 的范围里。
    """
    streak = (summary or {}).get('streak') or 0

    if streak >= 2:
        # 9px 等宽小字 → 墨色档（`win` 在浅色卡片底上只有 4.17，
        # 规则见 design_tokens「语义色 / 墨色」）
        return f'连胜 {streak}', 'winInk'

    if streak <= -2:
        return f'连败 {-streak}', 'red'

    if not singles:
        return '', 'textMuted'

    if streak == 1:
        return '1 胜', 'textSub'

    if streak == -1:
        return '1 负', 'textMuted'

    return '', 'textMuted'
