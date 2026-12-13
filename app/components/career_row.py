# coding:utf-8
"""生涯页「逐场记录」的表格行

设计稿 S8 的逐场记录是一张**单行表格**，一行里横向摆 10 列：

    色条 · 头像 · 英雄 104 · 分路 34 · 模式 48 · 胜点 44 · KDA 78 ·
    补刀 44 · 伤害 48 · 评分 36 · 时长 42 · 时间 50 · ▸

和总览 [04] 的 `GameRow` 不是一回事：那边面板只有 38% 宽，
英雄名和模式只能上下两行；这边面板有 62% 宽，两行反而把 38px 的行塞满了，
一屏少看 4 场，也不像表格。所以单独写一份，列宽全部按设计稿定死。

设计稿的 12/11/10px 在 1427 宽的窗口里偏小（用户反馈「字太小看着累」），
整体上调 1px：名字 13、数字列 11、评分与 KDA 12，行高跟着 38 → 40。

窄窗口下按「次要信息先走」的顺序收列：伤害 → 时长 → 补刀 → 时间。
**胜点列不参与收列**：它是本表新增的主角，最后一个才该被藏。
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QSizePolicy, QWidget)

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.motion import HoverFade
from app.components.patch_news import ElidedLabel
from app.lol.lp_tracker import deltaText, toInt

# 胜点列宽（「+22」三个字符，11px 等宽刚好）
LP_W = 44

# 队列 → 两字缩写（设计稿「单双」「乱斗」这一列只有 44px）
# 2400 / 2450 是「海克斯大乱斗」这类同图不同号的乱斗队列：漏了它们，
# 常打海克斯的人在这一列看到的就是空白（实测某个号近 20 场有 19 场是 2400）
QUEUE_SHORT = {
    420: '单双', 440: '灵活',
    400: '匹配', 430: '匹配', 490: '快速',
    450: '乱斗', 2400: '乱斗', 2450: '乱斗',
    720: '斗魂', 1700: '斗魂', 1900: '无限',
    # 「自定义」三个字在总览 [04] 的 20px 模式列里放不下（9px 等宽下 2 字
    # 18px 刚好、3 字 27px 会被裁），这里压成两字
    0: '自定',
}

# 认不出的队列退到这个文案：列表里留空比写「其他」更像加载失败
QUEUE_SHORT_FALLBACK = '其他'

# 位置两字化：LCU 有时给中文全称，有时给英文 lane
POSITION_TEXT = {
    'TOP': '上单', '上单': '上单', '上': '上单',
    'JUNGLE': '打野', '打野': '打野', '野': '打野',
    'MIDDLE': '中路', 'MID': '中路', '中单': '中路', '中': '中路',
    'BOTTOM': '下路', 'BOT': '下路', 'ADC': '下路', '下路': '下路', '下': '下路',
    'UTILITY': '辅助', 'SUPPORT': '辅助', '辅助': '辅助', '辅': '辅助',
}


def queueShort(queueId, default: str = QUEUE_SHORT_FALLBACK) -> str:
    """队列号 → 两字缩写，认不出返回 `default`

    和 `modeText()` 的区别：`modeText()` 还有「从模式名里截两个字」的兜底
    （云顶之弈 → 云顶），那是给生涯表格 48px 的模式列用的；总览 [04] 的模式
    标签只有 20px，宁可统一显示「其他」，也不要每行长度不一样把列撑歪。
    """
    try:
        queueId = int(queueId)
    except (TypeError, ValueError):
        return default

    return QUEUE_SHORT.get(queueId, default)


def modeText(game: dict) -> str:
    """模式缩写：先用 queueId 查表，查不到再从名字里截两个字"""
    short = QUEUE_SHORT.get(game.get('queueId'))
    if short:
        return short

    name = game.get('name') or ''
    if '大乱斗' in name:
        return '乱斗'
    if '云顶' in name:
        return '云顶'
    if '排位' in name or '单双' in name:
        return '单双'
    return name[:2] or '--'


def positionText(game: dict) -> str:
    raw = (game.get('position') or '').strip()
    if not raw:
        return ''

    key = raw.upper()
    if key in POSITION_TEXT:
        return POSITION_TEXT[key]

    # LCU 的 lane 值有 SUPPORT / UTILITY / SUP 几种写法，前缀判断一次
    for prefix, text in (('SUP', '辅助'), ('UTIL', '辅助'), ('JUNG', '打野'),
                         ('MID', '中路'), ('BOT', '下路'), ('TOP', '上单')):
        if key.startswith(prefix):
            return text
    return raw[:2]


def damageText(value) -> str:
    """19400 → 19.4k；不到一千直接给整数

    阈值必须是 1000 而不是 10000：伤害普遍在 5k–30k 之间，用 10000 时
    「7517 / 6152」会和「23.0k / 18.8k」挤在同一列里，一列数字宽窄不一。
    """
    try:
        value = int(value or 0)
    except (TypeError, ValueError):
        return '--'
    if value >= 1000:
        return f'{value / 1000:.1f}k'
    return str(value)


def scoreTone(score: float) -> str:
    """评分 -> 颜色（**墨色档**）

    评分是 12px 小字，和总览那边的 9px 节奏条不是一回事：浅色下
    `win` #1E8E4E 在卡片底上 3.72、`accent` #007AFF 3.59，都低于 4.5。
    图形（行首 2px 色条）继续用原色 —— 亮一档才看得出"这是胜/负"。
    """
    if score >= 7:
        return color('winInk')
    if score >= 5:
        return color('accentInk')
    return color('red')


def deltaTone(delta) -> str:
    """胜点差 → 颜色

    正数绿（`winInk`）、负数红（`red`）、0 用 `textSub`（`+0` 要读得出
    「有数据、确实没变」，不能和查不到的 `—` 混成一片灰）、
    没有数据用 `textMuted`。

    胜点数字比绿条更小：生涯页是 11px、总览 [04] 只有 9px，所以走墨色档。
    """
    value = toInt(delta)

    if value is None:
        return color('textMuted')

    if value > 0:
        return color('winInk')

    if value < 0:
        return color('red')

    return color('textSub')


class CareerRow(QFrame):
    """40px 单行战绩

    点击整行发 `clicked(game)`，由页面决定是开浮层还是跳对局信息。

    `showLp=False` 时整列胜点都不创建：胜点靠 `lp_tracker` 采集**本机登录
    账号**打完的排位，看别人的生涯时这一列永远是「—」，铺一整列空格还不如
    不出现（表头由 `CareerInterface` 一起藏掉，隐藏的 QLabel 不占宽）。
    """

    clicked = pyqtSignal(dict)
    # 右键菜单由页面来弹：行自己不知道该提供哪些动作（复盘/回放要页面的 puuid）
    menuRequested = pyqtSignal(dict)
    # 悬停时右侧浮出的「复盘」快捷：路由同样归页面
    reviewRequested = pyqtSignal(dict)

    HEIGHT = 40

    def __init__(self, game: dict, parent: QWidget = None,
                 showLp: bool = True):
        super().__init__(parent)
        self.game = game or {}
        self.showLp = bool(showLp)
        self.__lp = None
        self.setProperty('careerRow', True)
        self.setFixedHeight(self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        # 悬停底色由 paintEvent 叠一层做渐变（QSS 没有 transition）
        self.hover = HoverFade(self)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 6, 0)
        layout.setSpacing(9)

        self.__accent = QFrame(self)
        self.__accent.setFixedSize(2, 24)
        layout.addWidget(self.__accent, 0, Qt.AlignVCenter)

        self.__hero = QLabel(self)
        self.__hero.setFixedSize(26, 26)
        self.__hero.setScaledContents(True)
        layout.addWidget(self.__hero, 0, Qt.AlignVCenter)

        self.__name = ElidedLabel('', self)
        # ElidedLabel 默认 Horizontal=Ignored（让省略号生效），
        # 那样 setFixedWidth 会被一起忽略，列宽塌成 0 —— 换回 Preferred，
        # 省略仍然靠 resizeEvent 里的实测宽度
        self.__name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.__name.setFixedWidth(104)
        layout.addWidget(self.__name, 0, Qt.AlignVCenter)

        self.__lane = self.__cell(34, Qt.AlignLeft, mono(11))
        self.__mode = self.__cell(48, Qt.AlignLeft, mono(11))
        layout.addWidget(self.__lane)
        layout.addWidget(self.__mode)

        # 胜点：只有「本人」的生涯才有这一列（见类注释）
        if self.showLp:
            self.__lp = self.__cell(LP_W, Qt.AlignRight, mono(11))
            layout.addWidget(self.__lp)

        self.__kda = self.__cell(78, Qt.AlignRight, mono(12))
        layout.addWidget(self.__kda)

        self.__cs = self.__cell(44, Qt.AlignRight, mono(11))
        self.__damage = self.__cell(48, Qt.AlignRight, mono(11))
        self.__score = self.__cell(36, Qt.AlignRight, mono(12, bold=True))
        self.__duration = self.__cell(42, Qt.AlignRight, mono(11))
        for cell in (self.__cs, self.__damage, self.__score, self.__duration):
            layout.addWidget(cell)

        self.__time = QLabel('', self)
        self.__time.setFixedWidth(50)
        self.__time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.__time.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        layout.addWidget(self.__time)

        layout.addStretch(1)

        self.__fold = QLabel('▸', self)
        self.__fold.setFixedWidth(14)
        self.__fold.setAlignment(Qt.AlignCenter)
        self.__fold.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))
        layout.addWidget(self.__fold)

        # 悬停才出现的「复盘」：常驻会跟「展开」抢注意力，
        # 但藏在右键里又太深 —— 打完一局想复盘的路径应该只有一步
        self.__review = QPushButton('复盘', self)
        self.__review.setFixedSize(54, 22)
        self.__review.setCursor(Qt.PointingHandCursor)
        self.__review.setFocusPolicy(Qt.NoFocus)
        # 字号必须写死：行内其它格子是 10 号字，按钮继承了就只有指甲盖大
        self.__review.setStyleSheet(
            f"QPushButton {{ color: {color('brand')};"
            f" background: {withAlpha(color('brand'), 0x22)};"
            f" border: 1px solid {withAlpha(color('brand'), 0x77)};"
            f" border-radius: 11px; font-size: 11px; padding: 0; }}"
            f"QPushButton:hover {{ background: {withAlpha(color('brand'), 0x33)}; }}")
        self.__review.clicked.connect(
            lambda: self.reviewRequested.emit(self.game))
        self.__review.hide()
        layout.addWidget(self.__review)

        self.__apply()

    # ------------------------------------------------------------------ 绘制
    def __cell(self, width: int, align, style: str) -> QLabel:
        label = QLabel('', self)
        label.setFixedWidth(width)
        label.setAlignment(align | Qt.AlignVCenter)
        label.setStyleSheet(style)
        return label

    def __apply(self):
        g = self.game
        win = bool(g.get('win'))
        remake = bool(g.get('remake'))

        accent = (color('textMuted') if remake
                  else (color('win') if win else color('red')))
        self.__accent.setStyleSheet(f'background: {accent}; border: none;')

        pix = QPixmap(g.get('championIcon') or '')
        if not pix.isNull():
            self.__hero.setPixmap(pix)

        self.__name.setText(g.get('championName') or '--')
        self.__name.setStyleSheet(f"color: {color('text')}; " + font(13))

        self.__lane.setText(positionText(g))
        self.__lane.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        self.__mode.setText(modeText(g))
        self.__mode.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        # 胜点：只有排位（420/440）有意义。查不到就是「—」，
        # 不用平均值估算、也不隐藏整列 —— 隐藏会让人以为这功能不存在
        # （看别人的生涯时整列本来就不存在，见 `showLp`）
        delta = toInt(g.get('lpDelta'))

        if self.__lp is not None:
            self.__lp.setText(g.get('lpText') or deltaText(delta))
            self.__lp.setStyleSheet(f"color: {deltaTone(delta)}; " + mono(11))
            self.__lp.setToolTip(
                '本局胜点变化' if delta is not None else '这一局没有胜点记录')

        kills = g.get('kills', 0)
        deaths = g.get('deaths', 0)
        assists = g.get('assists', 0)
        self.__kda.setText(
            f'<b>{kills}</b>/{deaths}/<b>{assists}</b>')
        self.__kda.setStyleSheet(f"color: {color('textSub')}; " + mono(12))

        self.__cs.setText(str(g.get('cs', 0)))
        self.__cs.setStyleSheet(f"color: {color('textSub')}; " + mono(11))

        self.__damage.setText(damageText(g.get('damage')))
        self.__damage.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        score = float(g.get('score') or 0)
        self.__score.setText(f'{score:.1f}')
        self.__score.setStyleSheet(f"color: {scoreTone(score)}; " + mono(12, bold=True))

        self.__duration.setText(g.get('duration') or '--')
        self.__duration.setStyleSheet(f"color: {color('textSub')}; " + mono(11))

        # 「11-26 / 02:14」两行：46px 宽塞不下「11-26 02:14」一行。
        # shortTime 只有日期（11/26），钟点得从完整时间戳里取
        stamp = g.get('time') or ''
        date = clock = ''
        if ' ' in stamp:
            day, _, rest = stamp.partition(' ')
            date = (day[5:] if len(day) >= 10 else day).replace('/', '-')
            clock = rest[:5]
        self.__time.setText(f'{date}\n{clock}' if clock
                            else (g.get('shortTime') or '').replace('/', '-'))

        self.setToolTip(
            f"{g.get('championName', '')} · {g.get('name', '')}\n"
            f"{kills}/{deaths}/{assists} · {g.get('cs', 0)} 刀 · "
            f"{damageText(g.get('damage'))} 伤害 · {g.get('duration', '')}"
            + (f" · 胜点 {deltaText(delta)}"
               if self.__lp is not None and delta is not None else ''))

    def lpLabelText(self) -> str:
        """胜点列的文字；没有这一列（看别人的生涯）时返回空串"""
        return self.__lp.text() if self.__lp is not None else ''

    def setCompact(self, level: int = 0):
        """窄窗口收列：1 = 去伤害，2 = 再去时长，3 = 再去补刀和时间

        胜点列不收：它是这张表新增的主角，宁可先藏伤害 / 补刀。
        （`showLp=False` 时它压根没创建，这里不用判空 —— 也没得收）
        """
        self.__damage.setVisible(level < 1)
        self.__duration.setVisible(level < 2)
        self.__cs.setVisible(level < 3)
        self.__time.setVisible(level < 3)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.hover.paint()

    def enterEvent(self, event):
        self.__review.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.__review.hide()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.clicked.emit(self.game)
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        self.menuRequested.emit(self.game)
        e.accept()
