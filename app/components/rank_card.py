# coding:utf-8
"""段位卡

LCU 的 `parseDetailRankInfo()` 每行 9 个字段：
    [队列, 总场, 胜率, 胜, 负, 当前段位, LP, 最高段位, 上季结算]

原来这 9 个字段横着铺成一张表，扫一眼拼不出「他什么水平」。
这里换成：左边一枚段位徽章 + 段位名（官方色）+ 右侧 LP，
下面一条 LP 进度条 + 一行小字（场次 / 胜率 / 最高 / 上季）。

未定级不整块消失，而是灰卡 + `--` 占位 —— 位置固定，用户不会以为「没加载出来」。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.common.design_tokens import (color, font, mono, tierColor, tierInk,
                                      withAlpha)
from app.common.rank_emblem import emblemPixmap

# 段位色的真相源已迁到 design_tokens（B1）：
# 段位色不在调色板里，`refreshStaleColors()` 换不到它们，留在本地定义会导致
# 「深色是新色、浅色是旧色」。这里的 `TIER_COLOR` 只是给老代码看的薄别名，
# 取的是**当前主题**的段位色快照，新代码一律用 `tierColor()`。
TIER_COLOR = {name: tierColor(name) for name in
              ('黑铁', '黄铜', '青铜', '白银', '黄金', '铂金', '翡翠',
               '钻石', '大师', '宗师', '王者')}

# 段位全名 -> 简称（"璀璨钻石" -> "钻石"）
_SHORT = {
    '坚韧黑铁': '黑铁', '英勇黄铜': '黄铜', '不屈白银': '白银', '荣耀黄金': '黄金',
    '华贵铂金': '铂金', '流光翡翠': '翡翠', '璀璨钻石': '钻石', '超凡大师': '大师',
    '傲世宗师': '宗师', '最强王者': '王者',
    'Iron': 'Iron', 'Bronze': 'Bronze', 'Silver': 'Silver', 'Gold': 'Gold',
    'Platinum': 'Platinum', 'Emerald': 'Emerald', 'Diamond': 'Diamond',
    'Master': 'Master', 'Grandmaster': 'Grandmaster', 'Challenger': 'Challenger',
}

# LCU 返回的是英文队列名，设计稿写的是「单双排 · 78 LP」
_QUEUE_NAME = {
    'Ranked Solo': '单双排',
    'Ranked Flex': '灵活组排',
    'RANKED_SOLO_5x5': '单双排',
    'RANKED_FLEX_SR': '灵活组排',
}

# 徽章里的短代号：设计稿 34px 方块写「D2」，中文段位名塞不进去
_TIER_CODE = {
    '黑铁': 'I', '黄铜': 'B', '白银': 'S', '黄金': 'G', '铂金': 'P',
    '翡翠': 'E', '钻石': 'D', '大师': 'M', '宗师': 'GM', '王者': 'C',
}
_DIVISION_DIGIT = {'Ⅰ': '1', 'Ⅱ': '2', 'Ⅲ': '3', 'Ⅳ': '4', '★': ''}

# 大段位没有罗马数字，用星级代替
_APEX = {'大师', '宗师', '王者', 'Master', 'Grandmaster', 'Challenger'}


def isApex(tier: str) -> bool:
    """是不是 apex 段位（大师 / 宗师 / 王者）—— 全项目唯一判据

    这三档没有分段：LCU 的 `division` / SGP 的 `rank` 恒给 `'NA'`。
    所以任何「先看 division 缺不缺、缺就未定级」的写法都会把 apex 判成
    未定级 —— 总览 [03] 好友动态就这么错过一次（所有大师好友都显示
    「未定级」，点进生涯页却是对的）。判据只留这一份：谁要判 apex 就调
    这里，别再抄一张同义集合。

    大小写不敏感（LCU 给 `'MASTER'`，本地化后是 `'大师'` / `'Master'`），
    前后空白也吃掉。
    """
    text = (tier or '').strip()
    return text in _APEX or text.title() in _APEX


_ROMAN = {'I': 'Ⅰ', 'II': 'Ⅱ', 'III': 'Ⅲ', 'IV': 'Ⅳ', 'NA': ''}


def splitRank(text: str):
    """'璀璨钻石 II' -> ('钻石', 'Ⅱ')；未定级返回 ('未定级', '')"""
    text = (text or '').strip()
    if not text or text == '--':
        return '未定级', ''

    parts = text.rsplit(' ', 1)
    tierRaw = parts[0]
    division = parts[1] if len(parts) > 1 else ''

    tier = _SHORT.get(tierRaw, tierRaw)
    if tier in _APEX:
        return tier, '★'

    return tier, _ROMAN.get(division, division)


def rankCode(tier: str, division: str) -> str:
    """『钻石 Ⅱ』->『D2』，恰好塞进徽章；没收录的段位退回罗马数字"""
    code = _TIER_CODE.get(tier)
    if not code:
        return division or '—'
    return f'{code}{_DIVISION_DIGIT.get(division, "")}'


def isBlank(value) -> bool:
    """这一项 LCU 到底有没有给

    看别人的生涯时，客户端只返回段位和 LP：场次 / 胜率 / 胜负 / 最高 / 上季
    全是 `'--'`。以前不管有没有都拼成一行，于是卡片底部出现
    「— 场 · — 胜率 · — 胜 — 负」，既没信息又像坏了 —— 拿不到就别画。
    """
    return value is None or str(value).strip() in ('', '--', '—', '-')




class RankCard(QFrame):
    """一张段位卡（单双 / 灵活各一张）

    row 直接吃 `parseDetailRankInfo()` 的一行，字段顺序不要改。
    """

    def __init__(self, row: list = None, compact: bool = False,
                 parent: QWidget = None):
        super().__init__(parent)
        self.setProperty('rankCard', True)

        self.__tier = '未定级'
        self.__color = tierColor('未定级')

        # 设计稿 `.rank-card` 左侧有一条 3px 的段位色竖条（`border-left:3px solid
        # var(--rk)`），是整张卡身份最强的信号。Qt 的 QSS 里 border-left 不能跟着
        # 圆角走，所以用一个贴着左缘的子帧代替，上下各留 9px 躲开圆角。
        self.__accent = QFrame(self)
        self.__accent.setObjectName('rankAccent')
        self.__accent.setStyleSheet(
            f'background: {self.__color}; border: none; border-radius: 1px;')

        self.__emblem = QLabel(self)
        self.__emblem.setObjectName('rankEmblem')
        self.__emblem.setAlignment(Qt.AlignCenter)
        # 官方徽章是「宽 > 高」的盾形，32 的方框里只剩 32x24，跟 15px 的
        # 段位名比太轻；放到 36（紧凑 30）刚好撑满一行文字的高度
        self.__emblem.setFixedSize(30 if compact else 36,
                                   30 if compact else 36)

        self.__name = QLabel('未定级', self)
        self.__name.setObjectName('rankName')

        self.__compact = compact
        self.__queue = QLabel('', self)
        self.__queue.setObjectName('rankQueue')
        self.__queue.setStyleSheet(f"color: {color('textMuted')}; " + font(11))
        # 设计稿的生涯块是「钻石 Ⅱ / 单双排 · 78 LP」两行，
        # 紧凑模式把 LP 併到第二行，段位名右侧就不再单独挂一个数字
        self.__queue.setVisible(True)

        self.__lp = QLabel('--', self)
        self.__lp.setObjectName('rankLp')
        self.__lp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        # 设计稿 `.rc-lp b`：`600 var(--fs-numeric-strong)`(14px 等宽)，
        # 颜色不指定 = 正文色。原来这里是 mono(10) + textSecondary，结果是
        # **弱化档的「单双排」11px 比次要档的「78 LP」10px 还大** ——
        # 浅色下弱化/次要只差 4/255，层级本来就靠字号撑着，字号一反就真的反了。
        # 按设计稿把 LP 提成"卡里最重的那个数"，不动「单双排」（它本来就该是
        # 弱化档 12px，见 `.rc-queue`）。
        self.__lp.setStyleSheet(
            f'color: {color("text")}; {mono(14, bold=True)}')
        self.__lp.setVisible(not compact)

        nameBox = QVBoxLayout()
        nameBox.setContentsMargins(0, 0, 0, 0)
        nameBox.setSpacing(1)
        nameBox.addWidget(self.__name)
        nameBox.addWidget(self.__queue)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        top.addWidget(self.__emblem, 0, Qt.AlignVCenter)
        top.addLayout(nameBox, 1)
        top.addWidget(self.__lp, 0, Qt.AlignVCenter)

        self.__bar = QFrame(self)
        self.__bar.setObjectName('rankBar')
        # 设计稿 `.rc-bar` 是 5px，并在 50% 处有一条竖向刻度（`.rc-bar::after`），
        # 读 LP 时能一眼看出「过半没有」；3px 的条子塞不下刻度
        self.__bar.setFixedHeight(5)
        self.__barFill = QFrame(self.__bar)
        self.__barFill.setObjectName('rankBarFill')
        self.__barTick = QFrame(self.__bar)
        self.__barTick.setObjectName('rankBarTick')
        self.__barTick.setStyleSheet(
            f'background: {color("borderStrong")}; border: none;')

        self.__meta = QLabel('', self)
        self.__meta.setObjectName('rankMeta')
        self.__meta.setStyleSheet(mono(10))

        # 设计稿把「最高 / 上季」顶到卡片右侧，左侧留给场次与胜率；
        # 挤在一个 label 里只能左对齐，右半张卡会空着
        self.__metaRight = QLabel('', self)
        self.__metaRight.setObjectName('rankMeta')
        self.__metaRight.setStyleSheet(mono(10))
        self.__metaRight.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # 总览的生涯块只有 125px，设计稿里没有「27 场 · 48% 胜率 最高…」这行；
        # 这些数字在右侧四个指标里已经有了，留着只会把段位名挤扁
        self.__meta.setVisible(not compact)
        self.__metaRight.setVisible(not compact)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6 if compact else 7)
        layout.addLayout(top)

        if compact:
            # 紧凑模式：进度条紧跟段位名，剩余空间留到底部
            layout.addWidget(self.__bar)
        else:
            # 弹簧放这儿: 多余高度留在「段位名」和「进度条」之间,
            # 进度条与底部小字才不会被顶到卡片最下沿
            layout.addStretch(1)
            layout.addWidget(self.__bar)

            metaRow = QHBoxLayout()
            metaRow.setContentsMargins(0, 0, 0, 0)
            metaRow.setSpacing(8)
            metaRow.addWidget(self.__meta)
            metaRow.addStretch(1)
            metaRow.addWidget(self.__metaRight)
            layout.addLayout(metaRow)

        self.update(row)

    def update(self, row: list = None):
        if not row or len(row) < 7:
            self.__apply('未定级', '', '--', 0, '未定级')
            # 这一行也必须清：切到下一个玩家时如果没清，卡片底部会留着
            # 上一个玩家的「27 场 · 48% 胜率 …」
            self.__meta.setText('')
            self.__metaRight.setText('')
            return

        queue, total, winRate, wins, losses, rankText, lp = row[:7]
        queue = _QUEUE_NAME.get(queue, queue)
        highest = row[7] if len(row) > 7 else '--'
        previous = row[8] if len(row) > 8 else '--'

        tier, division = splitRank(rankText)
        colorHex = tierColor(tier)

        rated = tier != '未定级'
        if self.__compact:
            self.__queue.setText(f'{queue} · {lp} LP' if rated else queue)
        else:
            self.__queue.setText(queue)
        self.__apply(tier, division, f'{lp} LP' if rated else '--',
                     int(lp) if rated and str(lp).isdigit() else 0,
                     colorHex)

        if rated:
            # 左：本赛季战绩；右：最高段位与上季结算
            # 逐项判空：看别人的生涯时 LCU 只给段位 + LP，这些全是 '--'
            stats = []
            if not isBlank(total):
                stats.append(f'{total} 场')
            if not isBlank(winRate):
                stats.append(f'{winRate} 胜率')
            if not isBlank(wins) and not isBlank(losses):
                stats.append(f'{wins} 胜 {losses} 负')
            self.__meta.setText(' · '.join(stats))

            right = []
            if not isBlank(highest):
                right.append(f'最高 {shortTier(highest)}')
            if not isBlank(previous):
                right.append(f'上季 {shortTier(previous)}')
            self.__metaRight.setText('　'.join(right))
        else:
            self.__meta.setText('本赛季还没有打完定级赛')
            self.__metaRight.setText('')

    def __apply(self, tier: str, division: str, lpText: str, lp: int,
                colorHex: str):
        self.__tier = tier
        self.__color = colorHex
        self.__accent.setStyleSheet(
            f'background: {colorHex}; border: none; border-radius: 1px;')
        self.__layoutAccent()

        # 段位徽章优先用拳头官方的 ranked-emblem（跟客户端里是同一套素材），
        # 没有对应素材时才退回「色块 + D2 代号」的老画法。
        emblem = emblemPixmap(tier, self.__emblem.width())
        if emblem.isNull():
            self.__emblem.setPixmap(QPixmap())
            self.__emblem.setText(rankCode(tier, division))
            # 徽章里的 `D2` 也是**文字**（12px mono），所以字色走墨色档：
            # 浅色下填充色 #6FA8F5 只有 2.44:1。描边和 8% 底色是**图形**，
            # 继续用填充色 —— 见 design_tokens「语义色 / 墨色」的规则表。
            #
            # 8% 底色必须走 `withAlpha()`：Qt 的 8 位颜色是 `#AARRGGBB`（alpha 在前），
            # 直接拼 `#6FA8F5` + `14` 会被读成 alpha=0x6F、颜色=#A8F514 ——
            # 一个 44% 的黄绿。徽章底色一直是**淡黄绿**而不是段位色的淡色，就是这个。
            self.__emblem.setStyleSheet(
                f'border: 1px solid {colorHex}; color: {tierInk(tier)}; '
                f'background: {withAlpha(colorHex, 0x14)}; {mono(12, bold=True)}')
        else:
            self.__emblem.setText('')
            self.__emblem.setStyleSheet('border: none; background: transparent;')
            self.__emblem.setPixmap(emblem)

        # 段位名用**墨色**（`tierInk`）而不是填充色：设计稿 `.rank-text`
        # 写的是 `--rank-ink`。填充色是给图形用的（徽章底、进度条），浅色主题下
        # 它是亮色 —— 原来拿它当 15px 正文色，浅色里「钻石」只有 **2.44:1**，
        # 而 `rankDiamondInk` 是 5.9:1。未定级那边更狠：深色填充色 #4A5058
        # 在卡片底上只有约 2:1，等于看不见，`rankUnrankedInk` 是 5.31:1。
        self.__name.setText(f'{tier} {division}'.strip() if division else tier)
        self.__name.setStyleSheet(
            f'color: {tierInk(tier)}; {font(15, bold=True)}')

        self.__lp.setText(lpText)
        self.__lp.setStyleSheet(f'color: {color("text")}; {mono(14, bold=True)}')

        self.__bar.setStyleSheet(
            f'background: {color("bg3")}; border: none;')
        pct = 0 if tier == '未定级' else max(3, min(100, lp))
        self.__barFill.setStyleSheet(
            f'background: {colorHex}; border: none;')
        self.__barFill.setGeometry(0, 0, max(2, int(self.__bar.width() * pct / 100)),
                                   self.__bar.height())
        self.__barTick.setGeometry(self.__bar.width() // 2, 0, 1, self.__bar.height())

    def __layoutAccent(self):
        """左侧段位色条：3px 宽，上下各留 9px 躲开卡片圆角"""
        inset = 9
        self.__accent.setGeometry(
            0, inset, 3, max(4, self.height() - inset * 2))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.__layoutAccent()
        # 进度条宽度随卡片变化，这里按当前百分比重算
        lp = 0
        if self.__tier != '未定级':
            text = self.__lp.text().replace(' LP', '')
            lp = int(text) if text.isdigit() else 0
        self.__barFill.setGeometry(
            0, 0, max(2, int(self.__bar.width() * max(3, min(100, lp)) / 100)),
            self.__bar.height())
        self.__barTick.setGeometry(self.__bar.width() // 2, 0, 1, self.__bar.height())


class RankLine(QWidget):
    """一行式段位（总览 [01] 用）

    首屏要同时放单双排和灵活组排，设计稿那种「徽章 + 两行文字」的块会撑破
    92px 的内容区，所以压成一行：

        [P3] 铂金 Ⅲ                    单双排 · 41 LP

    段位名用官方段位色，徽章里是 D2 / P3 这样的代号。
    进度条不画在这里 —— 两条长横线并排看着像分隔线，LP 数字已经说明问题了。
    """

    HEIGHT = 24

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.__tier = '未定级'

        self.__emblem = QLabel('—', self)
        self.__emblem.setAlignment(Qt.AlignCenter)
        # 跟 RankCard 同理：22 的方框里徽章只有 22x16，太轻，给到 24
        self.__emblem.setFixedSize(24, 24)
        self.__emblem.setStyleSheet(
            f'border: 1px solid {tierColor("未定级")}; '
            f'color: {tierInk("未定级")}; '
            f'background: {withAlpha(tierColor("未定级"), 0x14)}; '
            f'{mono(9, bold=True)}')

        self.__name = QLabel('未定级', self)
        self.__name.setStyleSheet(
            f'color: {tierInk("未定级")}; {font(13, bold=True)}')
        # 段位名固定宽度：单双排 / 灵活组排两行的「队列 · LP」才会左对齐，
        # 否则「大师」这种没有小段位的名字会把第二行挤歪
        self.__name.setFixedWidth(66)

        self.__sub = QLabel('', self)
        self.__sub.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.__sub.setStyleSheet(f"color: {color('textMuted')}; " + font(10))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.__emblem, 0, Qt.AlignVCenter)
        layout.addWidget(self.__name, 0, Qt.AlignVCenter)
        # 「队列 · LP」紧跟在段位名后面，右半边留白交给和指标区的间距，
        # 不然 LP 会顶到「近 10 场」旁边，两块挤在一起
        layout.addWidget(self.__sub, 0, Qt.AlignVCenter)
        layout.addStretch(1)

    def update(self, row: list = None):
        if not row or len(row) < 7:
            self.__apply('未定级', '', '', tierColor('未定级'))
            return

        queue, total, winRate, wins, losses, rankText, lp = row[:7]
        tier, division = splitRank(rankText)
        rated = tier != '未定级'

        queueName = _QUEUE_NAME.get(queue, queue)
        sub = f'{queueName} · {lp} LP' if rated else queueName

        self.__apply(tier, division, sub, tierColor(tier))

    def __apply(self, tier: str, division: str, sub: str, colorHex: str):
        self.__tier = tier

        # 与 RankCard 一致：有官方徽章就贴图，未定级退回「色块 + 代号」
        emblem = emblemPixmap(tier, self.__emblem.width())
        if emblem.isNull():
            self.__emblem.setPixmap(QPixmap())
            self.__emblem.setText(rankCode(tier, division))
            # 同上：字走墨色，边框与底色走填充色（8% 底色必须用 withAlpha）
            self.__emblem.setStyleSheet(
                f'border: 1px solid {colorHex}; color: {tierInk(tier)}; '
                f'background: {withAlpha(colorHex, 0x14)}; {mono(9, bold=True)}')
        else:
            self.__emblem.setText('')
            self.__emblem.setStyleSheet('border: none; background: transparent;')
            self.__emblem.setPixmap(emblem)

        self.__name.setText(f'{tier} {division}'.strip() if division else tier)
        # 同 RankCard：文字走墨色，`colorHex`（填充色）只留给徽章底与进度条
        self.__name.setStyleSheet(
            f'color: {tierInk(tier)}; {font(13, bold=True)}')

        self.__sub.setText(sub)


def shortTier(text: str) -> str:
    """'璀璨钻石 III' -> '钻石 Ⅲ'，用于一行小字里省宽度"""
    tier, division = splitRank(text)
    if tier == '未定级':
        return '--'
    return f'{tier} {division}'.strip()
