import re
import time
from collections import OrderedDict

from qasync import asyncSlot
import asyncio
from PyQt5.QtWidgets import (QGridLayout, QVBoxLayout, QHBoxLayout,
                             QFrame, QPushButton,
                             QSpacerItem, QSizePolicy, QLabel, QStackedWidget,
                             QWidget)
from PyQt5.QtCore import QEvent, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter

from ..common.logger import logger
from ..common.qfluentwidgets import (PushButton, ToolButton, InfoBar, InfoBarPosition,
                                     IndeterminateProgressRing, ComboBox, IconWidget)

from app.common.design_tokens import color, font, mono
from app.common import favorites, theme
from app.common.style_sheet import StyleSheet
from app.common.icons import Icon
from app.common.config import cfg
from app.common.signals import signalBus
from app.components.match_detail_view import MatchDetailView
from app.components.favorite_panel import FavoritePanel
from app.components.champion_icon_widget import RoundIcon
from app.components.patch_news import ElidedLabel
from app.components.search_line_edit import SearchLineEdit
from app.components.states import _StateBase
from app.components.animation_frame import ColorAnimationFrame
from app.components.color_label import DeathsLabel
from app.lol.connector import connector
from app.lol.exceptions import SummonerGamesNotFound
from app.lol.positions import resolve as resolvePositions
from app.lol.tools import parseGameDetailData, parseGamesDataConcurrently
from ..components.seraphine_interface import SeraphineInterface


TAG = "SearchInterface"


def asyncLockDecorator(lockName):
    """
    给任何一个方法加锁, return时释放
    args[0]是self, 通过getattr找到lockName
    """
    def decorator(func):
        async def wrapper(*args, **kwargs):
            lock = getattr(args[0], lockName)
            async with lock:
                return await func(*args, **kwargs)
        return wrapper
    return decorator


class GamesTab(QFrame):
    #: 列表列宽（设计图：1440 档 300 / 1280 档 149；实现只做 160 → 149 的收窄，
    #: 因为设计图的 300 会把详情压到 634 反而掉档，而 160 已经是现状基线）
    LIST_W = 300
    LIST_W_NARROW = 149

    tabClicked = pyqtSignal(str)
    gameDetailReady = pyqtSignal(dict)
    loadFinish = pyqtSignal()

    def __init__(self, parnet=None):
        super().__init__(parnet)
        self.setFixedWidth(self.LIST_W)
        self.vBoxLayout = QVBoxLayout(self)

        self.stackWidget = QStackedWidget()
        self.buttonsLayout = QHBoxLayout()
        # 设计图里「列表列」本身没有内边距，10px 是每一行自己的 padding。
        # 容器再留边距的话，行就比列窄一圈、左边色条也对不齐列边。
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)

        self.prevButton = ToolButton(Icon.CHEVRONLEFT)
        self.pageLabel = QLabel(" ")
        self.nextButton = ToolButton(Icon.CHEVRONRIGHT)

        # 从生涯界面里调过来，需要被选中但还没被选中的 gameId
        self.waitingForSelect = None

        # 当前选中的 queueId，-1 对应所有对局
        self.queueId = -1
        #: True = 窄档（列表 149）；行用设计图的两行排布。由页面统一下发
        self.narrow = True

        # 当前所在的页码
        self.currentPageNum = 0

        # 目前已经绘制好的最大页码
        self.maxPageNum = 0

        # 目前选中的 tab
        self.currentTabSelected = None

        # 所有的对局记录（**必须是 list**）
        #
        # 原来是 `asyncio.LifoQueue`，但下面 `updateQueueIdMap()` 用的是
        # `len()` + `.append()` + 下标取值 —— asyncio 的队列三样都没有
        # （只有 qsize/put_nowait），第一次搜索直接
        # TypeError: object of type 'LifoQueue' has no len()。
        # 之所以"偶尔能用"：`clear()` 里会把它换回 `[]`（切一次模式筛选就
        # 走了那条路），所以症状是"第一次查不出战绩，动一下筛选就好了"。
        self.games = []

        # queueId 到对应 self.games 下标数组的映射
        # OrderedDict 保证线程安全 -- By Hpero4
        self.queueIdMap = OrderedDict({-1: []})

        self.__initWidget()
        self.__initLayout()
        self.__connectSignalToSlot()

    def __initWidget(self):
        self.pageLabel.setAlignment(Qt.AlignCenter)
        self.prevButton.setVisible(False)
        self.prevButton.setEnabled(False)
        self.nextButton.setVisible(False)
        self.nextButton.setEnabled(False)

    def __initLayout(self):
        defaultWidget = QWidget()
        layout = QVBoxLayout(defaultWidget)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stackWidget.addWidget(defaultWidget)
        self.stackWidget.setCurrentIndex(self.currentPageNum)

        self.buttonsLayout.addWidget(self.prevButton)
        self.buttonsLayout.addWidget(self.pageLabel)
        self.buttonsLayout.addWidget(self.nextButton)

        self.vBoxLayout.addWidget(self.stackWidget)
        self.vBoxLayout.addSpacing(10)
        self.vBoxLayout.addLayout(self.buttonsLayout)

    def __connectSignalToSlot(self):
        self.prevButton.clicked.connect(self.__onPrevButtonClicked)
        self.nextButton.clicked.connect(self.__onNextButtonClicked)

    def updateQueueIdMap(self, games):
        for game in games:
            index = len(self.games)
            self.games.append(game)
            queueId = game['queueId']

            l: list = self.queueIdMap.get(queueId)

            if not l:
                self.queueIdMap[queueId] = [index]
            else:
                l.append(index)

            self.queueIdMap[-1].append(index)

    @asyncSlot()
    async def __onPrevButtonClicked(self):
        self.currentPageNum -= 1
        self.pageLabel.setText(f"{self.currentPageNum}")
        self.stackWidget.setCurrentIndex(self.currentPageNum)

        self.resetButtonEnabled()

    @asyncSlot()
    async def __onNextButtonClicked(self):
        self.currentPageNum += 1

        if self.currentPageNum > self.maxPageNum:
            # self.games 一定足够绘制下一页，因为否则这个按钮本身就点不了
            self.prepareNextPage()

        self.pageLabel.setText(f"{self.currentPageNum}")
        self.stackWidget.setCurrentIndex(self.currentPageNum)

        self.resetButtonEnabled()

    def showTheFirstPage(self):
        self.prepareNextPage()

        self.stackWidget.setCurrentIndex(1)
        self.currentPageNum = 1
        self.pageLabel.setText("1")

        self.nextButton.setVisible(True)
        self.prevButton.setVisible(True)
        self.pageLabel.setVisible(True)

        self.resetButtonEnabled()

    def resetButtonEnabled(self):
        prevEnable = not self.currentPageNum in [0, 1]
        self.prevButton.setEnabled(prevEnable)

        nextEnable = len(
            self.queueIdMap.get(self.queueId, [])) > self.currentPageNum * 10
        self.nextButton.setEnabled(nextEnable)

    def prepareNextPage(self):
        ''' 满足
        - 当前所在页码 == 已经绘制好的最大页码时
        - 在内存中的对局记录数量大于已经绘制好的数量时

        调用该函数，绘制下一页，加入 stackedWidget
        '''

        # 游戏数据在 self.games 数组中对应的下标
        indices = self.queueIdMap[self.queueId]

        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        # 设计图是 `gap:2px` 的紧凑列表，不是松散的卡片堆
        layout.setSpacing(2)

        begin = self.maxPageNum * 10

        # 防止能画上去的不够 10 个导致越界
        end = min(10 + begin, len(indices))

        for i in range(begin, end):
            tab = GameTab(self.games[indices[i]])
            tab.setNarrow(self.narrow)
            waiting = self.waitingForSelect

            if waiting and tab.gameId == int(self.waitingForSelect):
                tab.setProperty('selected', True)
                tab.style().polish(tab)
                self.currentTabSelected = tab
                self.waitingForSelect = None

            layout.addWidget(tab, stretch=1)

        # 如果不够十个就给它填充一下
        if end - begin < 10:
            layout.addStretch(10 - (end - begin))
            spacing = layout.spacing()
            layout.addSpacing((10 - (end - begin)) * spacing)

        self.stackWidget.addWidget(widget)
        self.maxPageNum += 1

    def clearTabs(self):
        self.currentPageNum = 0
        self.maxPageNum = 0
        self.currentTabSelected = None

        for i in reversed(range(len(self.stackWidget))):
            if i == 0:
                continue

            widget = self.stackWidget.widget(i)
            self.stackWidget.removeWidget(widget)

        self.stackWidget.setCurrentIndex(0)

    def clear(self):
        self.pageLabel.setText(" ")

        self.prevButton.setVisible(False)
        self.nextButton.setVisible(False)

        self.queueId = -1
        self.games = []
        self.queueIdMap = {-1: []}

        self.clearTabs()

    def setNarrow(self, narrow: bool):
        """档位由**页面**统一下发（判据只有一个：页面宽 < 1245）

        行宽是列表列的函数，行自己再挂一个断点就会出现半态 —— 所以这里
        不让行自己判，页面说了算。
        """
        self.narrow = bool(narrow)

        for page in range(self.stackWidget.count()):
            for tab in self.stackWidget.widget(page).findChildren(GameTab):
                tab.setNarrow(narrow)

    def clickFirstTab(self):
        widget = self.stackWidget.widget(1)
        tab = widget.layout().itemAt(0).widget()

        tab.setProperty("pressed", False)
        tab.setProperty("selected", True)
        tab.style().polish(tab)
        signalBus.gameTabClicked.emit(tab)


class GamesView(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.vBoxLayout = QVBoxLayout(self)
        self.stackWidget = QStackedWidget()

        self.emptyPage = SearchEmptyState()
        self.loadingPage = QWidget()
        self.infoPage = QWidget()

        self.infoLayout = QHBoxLayout(self.infoPage)
        self.gamesTab = GamesTab()
        self.gameDetailView = MatchDetailView()

        self.loadingLayout = QHBoxLayout(self.loadingPage)
        self.processRing = IndeterminateProgressRing()

        self.__initLayout()

    def __initLayout(self):
        # 设计图是三列 grid + gap 12：列表｜详情｜侧栏之间有**两个** 12px。
        # 原来只靠外层 bottom 的那一个，账上少算了 12 —— 1280 档把列表收到
        # 149 之后，正好用这 12px 换回 625 的详情底线。
        self.infoLayout.setContentsMargins(0, 0, 0, 0)
        self.infoLayout.setSpacing(12)

        self.infoLayout.addWidget(self.gamesTab)
        self.infoLayout.addWidget(self.gameDetailView)

        self.loadingLayout.addWidget(self.processRing)

        # 0 = 空态, 1 = 加载中, 2 = 结果
        self.stackWidget.addWidget(self.emptyPage)
        self.stackWidget.addWidget(self.loadingPage)
        self.stackWidget.addWidget(self.infoPage)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.addWidget(self.stackWidget)
        self.stackWidget.setCurrentIndex(0)

    def setLoadingPageEnable(self, enable):
        self.stackWidget.setCurrentIndex(1 if enable else 2)

    def showEmpty(self):
        self.stackWidget.setCurrentIndex(0)
        self.emptyPage.refreshHistory()


#: 分路 → 两字中文（副行用）。和生涯页同一个映射，两处写死会漂
_POSITION_CN = {
    'TOP': '上单', 'JUNGLE': '打野', 'MIDDLE': '中路', 'BOTTOM': '下路',
    'UTILITY': '辅助',
}


def subText(game: dict) -> str:
    """设计图 `.g-sub` 的内容：「分路 · 模式」

    分路可能取不到（匹配/乱斗没有分路，SGP 也可能没返回），那时候只写模式，
    不要留一个孤零零的「·」。
    """
    position = _POSITION_CN.get((game.get('position') or '').upper(), '')
    mode = (game.get('name') or '').replace('排位赛 ', '').strip()

    return f'{position} · {mode}' if position and mode else (mode or position)


class GameTab(ColorAnimationFrame):
    def __init__(self, game=None, parent=None):
        if game['remake']:
            type = 'remake'
        elif game['win']:
            type = 'win'
        else:
            type = 'lose'

        super().__init__(type=type, parent=parent)

        # 高 54 锁死（设计图 .game-row 的 height）；宽**不锁** —— 设计图里
        # 141 只是「列表 160 − 左右内边距」的结果，列表收到 149 时它自然跟着变。
        self.setFixedHeight(54)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.setProperty("selected", False)

        self.grid = QGridLayout(self)
        self.infoLayout = QHBoxLayout()
        #: True = 窄档（列表 149），行用设计图的两行排布
        self.narrow = True

        self.gameId = game["gameId"]
        self.championIcon = RoundIcon(game["championIcon"], 32, 2, 2)

        # 主区第一行 = 英雄名（设计图 `.g-name`）。名字长了要出省略号，
        # 裸 QLabel 不会打，窄档会直接裁掉半个字
        self.nameLabel = ElidedLabel(game.get('championName') or '--', self)
        self.nameLabel.setStyleSheet(
            f"color: {color('text')}; " + font(12, bold=True))

        # 副行 = 分路 · 模式（设计图 `.g-sub`）。149 档放不下时整行省掉
        self.subLabel = ElidedLabel(subText(game), self)
        self.subLabel.setStyleSheet(
            f"color: {color('textMuted')}; " + font(10))

        # 149 档必须能缩到 148：默认最小宽会被「英雄名 / 副行」的文字顶到 166。
        # 允许缩 + 名字和副行都走省略号，才能在 131px 内容宽里放下
        # 头像 32 + KDA 48 + 两侧内边距 18。
        self.setMinimumWidth(0)

        self.kills = QLabel(str(game['kills']))
        self.slash1 = QLabel("/")
        self.deaths = DeathsLabel(str(game['deaths']))
        self.slash2 = QLabel("/")
        self.assists = QLabel(str(game['assists']))

        self.resultLabel = QLabel()

        if game["remake"]:
            self.resultLabel.setText(self.tr("重开"))
        elif game["win"]:
            self.resultLabel.setText(self.tr("胜"))
        else:
            self.resultLabel.setText(self.tr("负"))

        self.remake = game['remake']
        self.win = game['win']

        self.__initWidget()
        self.__initLayout()

        self.clicked.connect(lambda: signalBus.gameTabClicked.emit(self))

    def __initWidget(self):
        self.kills.setObjectName("kills")
        self.slash1.setObjectName("slash1")
        self.deaths.setObjectName("deaths")
        self.slash2.setObjectName("slash2")
        self.assists.setObjectName("assists")
        self.kills.setAlignment(Qt.AlignCenter)
        self.slash1.setAlignment(Qt.AlignCenter)
        self.deaths.setAlignment(Qt.AlignCenter)
        self.slash2.setAlignment(Qt.AlignCenter)
        self.assists.setAlignment(Qt.AlignCenter)

        # 胜负结果：设计图 `.g-res` 明确写「胜 / 负」，而它原来**从没被加进
        # 任何布局**（构造了、设了文字，然后就没人用）—— 用户只能靠卡片颜色
        # 猜胜负。11px 小字，绿走墨色档。
        self.resultLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        # 行底是 15.7% 的胜/负 tint，不是 bgCard —— 用 bgCard 上校准的 red
        # 在这里只有 3.5~4.3，所以走 `*OnTint` 两档（三种底色全过 4.5）。
        # 重开行底是**中性灰** tint（`type='remake'`），胜/负墨色压上去会
        # 变成「灰底上的一抹绿/红」，词也还是「重开」—— 这一类走 `textSub`，
        # 和左色条 `barTone()` 的中性档对齐。（B5-4 出图时抓到：重开曾经是绿的）
        if self.remake:
            resultTone = color('textSub')
        else:
            resultTone = color('winOnTint') if self.win else color('lossOnTint')

        self.resultLabel.setStyleSheet(
            f"color: {resultTone}; " + font(10, bold=True))

        self.kills.setFixedWidth(12)
        self.slash1.setFixedWidth(6)
        self.deaths.setFixedWidth(12)
        self.slash2.setFixedWidth(6)
        self.assists.setFixedWidth(12)

    def __initLayout(self):
        # 骨架照设计图 `.game-row` + 规范 620-627 的**两行**排布：
        #
        #   宽档（列表 300）：[色条][头像] [名字 / 副行]            [KDA / 胜负]
        #   窄档（列表 149）：[色条][头像] [名字]
        #                                [    KDA  胜/负 ]
        #
        # 两行是设计本身（行高 54 就是按两行算的），不是窄档临时发明。
        # 窄档几何（实测）：行 148 − 内边距 18 = 130 = 头像 32 + 间距 10 + **名字 88**。
        self.infoLayout.setContentsMargins(0, 0, 0, 0)
        self.infoLayout.setSpacing(0)
        self.infoLayout.addWidget(self.kills)
        self.infoLayout.addWidget(self.slash1)
        self.infoLayout.addWidget(self.deaths)
        self.infoLayout.addWidget(self.slash2)
        self.infoLayout.addWidget(self.assists)

        # 宽档右区：KDA 在上、胜负在下（`.g-right` 是竖排两个 span）
        self.rightCol = QWidget(self)
        right = QVBoxLayout(self.rightCol)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        right.addLayout(self.infoLayout)
        right.addWidget(self.resultLabel, 0, Qt.AlignRight)

        # 窄档第二行：KDA 和胜负**横排**，缩进到名字起点
        self.line2 = QWidget(self)
        second = QHBoxLayout(self.line2)
        second.setContentsMargins(0, 0, 0, 0)
        second.setSpacing(8)
        self.kdaText = QLabel(f'{self.kills.text()}/{self.deaths.text()}/'
                             f'{self.assists.text()}', self)
        # 第二行整条都压在胜/负 tint 上，浅色 textSecondary 在选中底 / lose 底
        # 只有 4.15 / 4.23（B5-4b ink 表），走 on-tint 版本
        self.kdaText.setStyleSheet(
            f"color: {color('textSecondaryOnTint')}; " + mono(10))
        self.resultText = QLabel(self.resultLabel.text(), self)
        self.resultText.setStyleSheet(self.resultLabel.styleSheet())
        second.addWidget(self.kdaText)
        second.addWidget(self.resultText)
        second.addStretch(1)

        # 第二格：宽档放副行、窄档放第二行 —— **同一时刻只显示一个**
        self.secondRow = QWidget(self)
        row2 = QHBoxLayout(self.secondRow)
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(0)
        row2.addWidget(self.subLabel)
        row2.addWidget(self.line2)

        self.grid.setContentsMargins(10, 0, 8, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(2)
        self.grid.addWidget(self.championIcon, 0, 0, 2, 1, Qt.AlignVCenter)
        self.grid.addWidget(self.nameLabel, 0, 1)
        self.grid.addWidget(self.secondRow, 1, 1)
        self.grid.addWidget(self.rightCol, 0, 2, 2, 1)
        self.grid.setColumnStretch(1, 1)

        self.setNarrow(self.narrow)

    def setNarrow(self, narrow: bool):
        """宽档 / 窄档两套排布互斥切换

        判据只有一个：页面宽 ≥1245（= 列表 300 档）。行宽是列表列的函数，
        再挂一个"行宽 ≥155"的断点就会出现「副行还在、KDA 已经在第二行」
        这种半态 —— 所以这里一次设完三个可见性。

        同一时刻**只能有一组**：宽档 `rightCol` 显示、`line2` 隐藏；窄档反过来。
        这页刚出过 `resultLabel` 建了从不进布局、胜/负三年没显示的事故，
        互斥由 `test_search_first_run.py` 守着。
        """
        self.narrow = bool(narrow)

        self.rightCol.setVisible(not self.narrow)
        self.line2.setVisible(self.narrow)
        self.subLabel.setVisible(not self.narrow)

    def barTone(self) -> str:
        """左色条的颜色（设计图 `.game-row.win/.loss/.remake .row-bar`）

        选中时整条变 `accent`（`.game-row.sel .row-bar`），由 `paintEvent` 处理。
        这三个都是**图形**（3px 竖条），所以用原色不用墨色 —— 3:1 就够。
        """
        if getattr(self, 'remake', False):
            return color('textMuted')

        return color('win') if getattr(self, 'win', False) else color('red')

    def event(self, e):
        # 选中态是靠 `setProperty('selected', ...)` 切换的（生产代码不动它），
        # 动态属性变化时 Qt 会发 DynamicPropertyChange，收在这儿重画一次。
        if e.type() == QEvent.DynamicPropertyChange:
            self.update()

        return super().event(e)

    def paintEvent(self, e):
        super().paintEvent(e)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)

        selected = bool(self.property('selected'))

        if selected:
            # 设计图 `.game-row.sel { background: var(--bg-selected) }`
            painter.setBrush(QColor(color('bgSelected')))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)

        tone = color('accent') if selected else self.barTone()
        # `.row-bar { left:0; top:10px; bottom:10px; width:3px; }`
        painter.setBrush(QColor(tone))
        painter.drawRoundedRect(
            QRectF(0, 10, 3, max(0, self.height() - 20)), 2, 2)


def hintStyle(hint):
    """搜索空态的提示文字

    这段是 RichText，中间加粗的那半句自带颜色 —— 颜色写在文本里，
    光重设样式改不到它，所以文本和样式必须一起重算。
    """
    hint.setText(
        '输入召唤师名字或「名字#编号」后回车；也可以在'
        f'<b style="color:{color("textSub")}">对局信息页右键任意玩家卡</b>，<br>'
        '直接跳到这个人的生涯 —— 不用先把名字抄下来。')

    # 说明统一 12px（规范 644：图标 64 / 标题 15 / 说明 12）
    return f"color: {color('textMuted')}; " + font(12)


class SearchEmptyState(_StateBase):
    """搜索页空态（设计稿 S6）

    没查过人时页面只剩一个输入框，用户不知道这里能干什么。
    空态一次说清「查谁 / 怎么查 / 快捷键」，并把历史查询做成可点的胶囊。

    B5-4：原来是一个裸 `QWidget` 自己拼 glyph + 标题 + 说明，和
    `states._StateBase` 是**两套平行实现**（图标 40 vs 64、标题 14px textSub
    vs 12px textPrimary）。现在继承 `_StateBase` 复用 64 圆图标 / 标题 / 说明，
    只保留这里特有的 kbd 提示与历史胶囊。
    """

    picked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__('查谁？', '', height=0, parent=parent, glyph='⌕')
        self.setObjectName('searchEmpty')
        # QWidget 默认不画 QSS 的边框，得开 WA_StyledBackground
        self.setAttribute(Qt.WA_StyledBackground, True)

        # 文本和样式都由 hintStyle 一起生成：中间加粗那半句的颜色写在 RichText 里，
        # 只重设样式改不到它
        self._hint.setTextFormat(Qt.RichText)
        self._hint.setVisible(True)
        theme.styled(self._hint, lambda: hintStyle(self._hint))

        keys = QHBoxLayout()
        keys.setContentsMargins(0, 0, 0, 0)
        keys.setSpacing(8)
        keys.addStretch(1)
        for text in ('Ctrl + V 粘贴 ID', 'Enter 查询', 'Esc 清空'):
            keys.addWidget(self.__kbd(text))
        keys.addStretch(1)

        self.__history = QHBoxLayout()
        self.__history.setContentsMargins(0, 12, 0, 0)
        self.__history.setSpacing(8)
        self.__historyBox = QWidget(self)
        self.__historyBox.setLayout(self.__history)
        theme.styled(self.__historyBox, lambda: (
            f'border-top: 1px solid {color("line")}; padding-top: 12px;'))

        # 插在说明之后、底部弹簧之前（保留基类的垂直居中）
        index = self._layout.indexOf(self._hint) + 1
        self._layout.insertLayout(index, keys)
        self._layout.insertSpacing(index + 1, 2)
        self._layout.insertWidget(index + 2, self.__historyBox, 0,
                                  Qt.AlignHCenter)

        self.refreshHistory()
    def __kbd(self, text: str) -> QLabel:
        label = QLabel(text, self)
        theme.styled(label, lambda: (
            f"color: {color('textMuted')}; border: 1px solid {color('lineStrong')}; "
            f"padding: 2px 7px; " + mono(9)))
        return label

    def refreshHistory(self):
        """历史查询来自 cfg.searchHistory，和输入框的候选条同源"""
        while self.__history.count():
            item = self.__history.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        raw = cfg.get(cfg.searchHistory) or ''
        names = [name for name in raw.split(',') if name.strip()][:4]

        if not names:
            self.__historyBox.setVisible(False)
            return

        self.__historyBox.setVisible(True)
        head = QLabel('最近查询')
        theme.styled(head,
                     lambda: f"color: {color('textMuted')}; " + font(10))
        self.__history.addWidget(head)

        for name in names:
            btn = QPushButton(name)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            # 苹果的「标签」是填充胶囊，不是描边圆角矩形
            theme.styled(btn, lambda: (
                f"QPushButton {{ color: {color('textSub')}; background: {color('chipBg')};"
                f"  border: none; border-radius: 12px; padding: 0 10px; {font(10)} }}"
                f"QPushButton:hover {{ color: {color('text')};"
                f"  background: {color('hover')}; }}"))
            btn.clicked.connect(lambda _, n=name: self.picked.emit(n))
            self.__history.addWidget(btn)

        clear = QPushButton('清空')
        clear.setFixedHeight(24)
        clear.setCursor(Qt.PointingHandCursor)
        # 清空是文字按钮：不描边、不画虚线框（虚线框是原型稿的标记，不该进成品）
        theme.styled(clear, lambda: (
            f"QPushButton {{ color: {color('textMuted')}; background: transparent;"
            f"  border: none; border-radius: 12px; padding: 0 10px; {font(10)} }}"
            f"QPushButton:hover {{ color: {color('red')};"
            f"  background: {color('hover')}; }}"))
        clear.clicked.connect(self.__clearHistory)
        self.__history.addWidget(clear)

    def __clearHistory(self):
        cfg.set(cfg.searchHistory, '')
        self.refreshHistory()


#: 列表宽档位断点（页面宽）：`625 + 40(边距) + 300(列表) + 24(两个 12) + 256(侧栏)`
#: = 1245。比它窄就必须用 149，否则详情会掉到 620 < C4 的 625 底线。
BREAKPOINT = 1245


class SearchInterface(SeraphineInterface):
    summonerPuuidGetted = pyqtSignal(str)
    gamesNotFound = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.puuid = 0
        # 当前搜索结果对应的 summoner 字典（关注时要拿名字和 tagLine）
        self.__summoner = None
        # 自己是谁：懒加载，只取了才知道「查自己」不该给关注按钮
        self.__loginPuuid = None
        self.gameLoadingTask: asyncio.Task = None

        self.vBoxLayout = QVBoxLayout(self)

        self.searchLayout = QHBoxLayout()
        self.searchLineEdit = SearchLineEdit()
        self.careerButton = PushButton(self.tr("生涯"))
        self.filterComboBox = ComboBox()

        self.gamesView = GamesView()
        self.currentSummonerName = None

        self.detailViewLoadTask = None
        self.loadingGameId = 0

        self.loadFirstPageLock = asyncio.Lock()

        self.__initWidget()
        self.__initLayout()
        self.__connectSignalToSlot()

    def __initWidget(self):
        self.searchLineEdit.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.searchLineEdit.setClearButtonEnabled(True)
        self.searchLineEdit.setPlaceholderText('输入召唤师名称')
        self.searchLineEdit.setFixedHeight(40)
        # 输入框本身透明，边框交给外层 searchBar 画，整条看起来是一个控件
        theme.styled(self.searchLineEdit, lambda: (
            "SearchLineEdit { background: transparent; border: none; "
            f"color: {color('text')}; " + font(13) + " }"))

        self.searchHint = QLabel('支持「名字#编号」或纯名字')
        theme.styled(self.searchHint,
                     lambda: f"color: {color('textMuted')}; " + font(10))

        self.searchButton = QPushButton('查询')
        self.searchButton.setFixedSize(72, 40)
        self.searchButton.setCursor(Qt.PointingHandCursor)
        # 苹果的按钮是「圆角 10 的实色块」，hover 只是把同一块蓝压一点，
        # 不该跳成橙色（那是机能黄时代留下的）
        theme.styled(self.searchButton, lambda: (
            f"QPushButton {{ color: {color('textOnBrand')}; background: {color('brand')};"
            f"  border: none; border-radius: 10px; {font(12, bold=True)} }}"
            f"QPushButton:hover {{ background: {color('brandMuted')}; }}"
            f"QPushButton:pressed {{ background: {color('brandMuted')}; }}"))
        self.searchButton.clicked.connect(self.searchLineEdit.searchButton.click)
        # 输入框自带一个放大镜按钮，我们已经在右侧放了「查询」，两个会打架
        self.searchLineEdit.searchButton.setVisible(False)

        self.careerButton.setText('生涯')
        self.careerButton.setFixedHeight(40)
        self.careerButton.setEnabled(False)
        self.careerButton.setCursor(Qt.PointingHandCursor)
        # 次级按钮不画边框：苹果的「次级」靠底色和字色区分，描边是 Windows 味
        theme.styled(self.careerButton, lambda: (
            f"QPushButton {{ color: {color('textSub')}; background: transparent;"
            f"  border: none; border-radius: 10px; padding: 0 14px; {font(11)} }}"
            f"QPushButton:hover {{ color: {color('text')}; background: {color('hover')}; }}"
            f"QPushButton:disabled {{ color: {color('textMuted')}; background: transparent; }}"))

        # 关注 / 已关注：名单在右侧侧栏常驻展示近况（语义同生涯页那个按钮）
        self.followButton = PushButton('关注')
        # 文案会在「关注」/「已关注」之间切换，宽度必须钉死 ——
        # 否则右边那条模式筛选框会被顶得左右位移
        self.followButton.setFixedSize(76, 40)
        self.followButton.setCursor(Qt.PointingHandCursor)
        # 还没查过人时不该出现；查到人之后由 __refreshFollowButton 决定
        self.followButton.setVisible(False)
        self.followButton.setToolTip('加入「我的关注」，右侧侧栏一眼看到他的近况')
        theme.styled(self.followButton, lambda: (
            f"QPushButton {{ color: {color('textSub')}; background: transparent;"
            f"  border: none; border-radius: 10px; padding: 0 10px; {font(11)} }}"
            f"QPushButton:hover {{ color: {color('text')}; background: {color('hover')}; }}"))

        self.filterComboBox.setFixedSize(96, 40)
        self.filterComboBox.setEnabled(False)
        # 下拉同样用填充块，不再描边：搜索条里已经有输入框这一块，
        # 再叠一层 1px 边框会显得三层线挤在一起
        theme.styled(self.filterComboBox, lambda: (
            f"ComboBox {{ background: {color('bgCard')}; border: none;"
            f"  border-radius: 10px; padding: 0 10px; {font(11)} }}"
            f"ComboBox:hover {{ background: {color('hover')}; }}"
            f"ComboBox:disabled {{ background: {color('bgCard')};"
            f"  color: {color('textMuted')}; }}"))

        StyleSheet.SEARCH_INTERFACE.apply(self)

        self.filterComboBox.addItems(
            ['全部', '匹配', '大乱斗', '单双排', '灵活组排'])
        self.filterComboBox.setCurrentIndex(0)

        self.gamesView.emptyPage.picked.connect(self.__onHistoryPicked)

        # 我的关注：右侧常驻一列，点一下直接进他的生涯（形态见 favorite_panel）
        self.favoritePanel = FavoritePanel(self)
        self.favoritePanel.openCareer.connect(
            lambda puuid: signalBus.toCareerInterface.emit(puuid))

    def __buildPageHead(self) -> QWidget:
        """面包屑 + 页面标题 + 右侧快捷键提示（设计稿 S6）"""
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        crumb = QLabel('总览')
        theme.styled(crumb,
                     lambda: f"color: {color('textMuted')}; " + font(11))
        sep = QLabel('›')
        theme.styled(sep,
                     lambda: f"color: {color('textMuted')}; " + font(11))
        title = QLabel('战绩查询')
        theme.styled(title,
                     lambda: f"color: {color('text')}; " + font(18, bold=True))

        row.addWidget(crumb)
        row.addWidget(sep)
        row.addWidget(title)
        row.addStretch(1)

        tip = QLabel('任意页面按')
        theme.styled(tip,
                     lambda: f"color: {color('textMuted')}; " + font(11))
        kbd = QLabel('Ctrl + F')
        theme.styled(kbd, lambda: (
            f"color: {color('textSub')}; border: 1px solid {color('lineStrong')};"
            f" padding: 2px 6px; " + mono(9)))
        arrive = QLabel('可直达')
        theme.styled(arrive,
                     lambda: f"color: {color('textMuted')}; " + font(11))

        row.addWidget(tip)
        row.addWidget(kbd)
        row.addWidget(arrive)
        return head

    def __buildSearchBar(self) -> QWidget:
        """搜索区：左边一块浅填充的输入框，右边是浮在页面上的动作按钮

        苹果的搜索条不是「一个带边框的大盒子把按钮都装进去」：输入框自己是
        一块浅填充的圆角块（10px），动作按钮直接落在页面底色上，中间留 8px。
        原来整条一个 1px 边框的大框、按钮贴着输入框右缘，看上去像一堆控件
        被塞进了同一个盒子 —— 也正是截图里圈出来的那一块。
        """
        # 外层保持 QFrame：_dev_tests/test_follow_sidebar_sync.py 按
        # findChild(QFrame, 'searchBar') 找这条，别改成别的类型
        bar = QFrame()
        bar.setObjectName('searchBar')
        bar.setFixedHeight(40)

        field = QFrame(bar)
        field.setObjectName('searchField')
        field.setFixedHeight(40)
        theme.styled(field, lambda: (
            f"QFrame#searchField {{ background: {color('bgCard')};"
            f"  border: none; border-radius: 10px; }}"))

        # 放大镜用真图标：原来是字符 '⌕'（U+2315 电话录音符号），不同字体下
        # 长得完全不一样，圆头也不像放大镜
        glyph = IconWidget(Icon.SEARCH, field)
        glyph.setFixedSize(16, 16)

        fieldRow = QHBoxLayout(field)
        fieldRow.setContentsMargins(12, 0, 12, 0)
        fieldRow.setSpacing(8)
        fieldRow.addWidget(glyph)
        fieldRow.addWidget(self.searchLineEdit, 1)
        fieldRow.addWidget(self.searchHint)

        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(field, 1)
        row.addWidget(self.searchButton)
        row.addWidget(self.careerButton)
        row.addWidget(self.followButton)
        row.addWidget(self.filterComboBox)
        return bar

    def __initLayout(self):
        self.vBoxLayout.setContentsMargins(20, 16, 20, 16)
        self.vBoxLayout.setSpacing(12)
        self.vBoxLayout.addWidget(self.__buildPageHead())
        self.vBoxLayout.addWidget(self.__buildSearchBar())

        # 下半区：对局视图占满左侧，关注侧栏钉在右侧（和客户端好友栏一个形态）。
        # 侧栏不 stretch、也不给固定高度，跟着这一行被拉到和对局视图同高
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(12)
        bottom.addWidget(self.gamesView, 1)
        bottom.addWidget(self.favoritePanel)
        self.vBoxLayout.addLayout(bottom, 1)

        # 空态时收起关注侧栏：设计稿 S6 的空态是「一个面板居中」，三栏
        # （列表 / 详情 / 256 侧栏）是 06-search.html 结果态的形态。空态就把
        # 256px 的侧栏摆出来，主面板会被挤窄，跟稿子差得最明显。
        self.gamesView.stackWidget.currentChanged.connect(
            self.__onResultStackChanged)
        self.__onResultStackChanged(self.gamesView.stackWidget.currentIndex())

    def __onResultStackChanged(self, index: int) -> None:
        """只在「空态」这一页收起关注栏，结果态/加载态照旧保留"""
        page = self.gamesView.stackWidget.widget(index)
        isEmpty = page is not None and page.objectName() == 'searchEmpty'

        self.favoritePanel.setVisible(not isEmpty)

    def resizeEvent(self, event):
        """列表列两档：页面宽 ≥1245 → 300（设计图 1440 档），否则 149（1280 档）

        完整的账（设计图 `06-search.html` 是 `300px 1fr 256px` + `gap:12px`）：

            `页面宽 − 40(页边距) − 列表 − 12 − 详情 − 12 − 256(侧栏) = 0`

        实测（不是推算）：

            窗口 1280 → 页面 1094 → 列表 149 → **详情 625**
            窗口 1440 → 页面 1254 → 列表 300 → **详情 634**

        **1280 档是零余量**：625 就是 C4 的底线，一个像素都不多。所以列表
        **不能**在 1280 档回到 160（那会变成 614，直接破线），149 是必须的。

        断点取 1245 也是算出来的，不是凑的：
        `页面 ≥ 625 + 40 + 300 + 24 + 256 = 1245` 才能用 300，差 1px 就掉到
        620 < 625。1366 窗口（页面 1180）因此走 149 档。
        """
        super().resizeEvent(event)

        tab = getattr(getattr(self, 'gamesView', None), 'gamesTab', None)

        if tab is None:
            return

        wide = self.width() >= BREAKPOINT

        want = GamesTab.LIST_W if wide else GamesTab.LIST_W_NARROW

        if tab.width() != want:
            tab.setFixedWidth(want)

        # 同一个断点、同一次设完 —— 不再有第二个"行宽 ≥155"的判据
        tab.setNarrow(not wide)

    def showEvent(self, event):
        """每次进这一页都补一次关注列表：别人可能在生涯页刚加过人"""
        super().showEvent(event)
        panel = getattr(self, 'favoritePanel', None)

        if panel is not None:
            panel.reload()

    def __onHistoryPicked(self, name: str):
        self.searchLineEdit.setText(name)
        self.searchButton.click()

    def setEnabled(self, a0: bool) -> None:
        self.gamesView.gameDetailView.clear()
        self.gamesView.gamesTab.clear()
        self.searchLineEdit.clear()
        # 断开客户端时退回空态，别留一个空白的结果页
        self.gamesView.showEmpty()

        self.searchLineEdit.setEnabled(a0)
        self.searchLineEdit.searchButton.setEnabled(a0)

        if not a0:
            self.filterComboBox.setEnabled(a0)
            # 页面已清空，关注按钮不能还挂在上一个人身上。**puuid 也必须清**：
            # 只隐藏按钮的话，重连之后任何一次 favoritesChanged 都会按这个
            # 残留的 puuid 把按钮重新算成「可见」，指向一个屏幕上已经不存在的人。
            # 清成 0 之后「生涯」回落到「看我自己」（main_window 里 `puuid or
            # loginSummonerPuuid`），比看一个查过的人更对。
            self.puuid = 0
            self.__summoner = None
            self.followButton.setVisible(False)

        return super().setEnabled(a0)

    def __connectSignalToSlot(self):
        # 回车挂在可见的「查询」上：输入框内置按钮已经藏起来，
        # 快捷键挂在隐藏控件上不会触发
        self.searchButton.setShortcut(Qt.Key.Key_Return)
        self.searchLineEdit.searchButton.clicked.connect(
            self.onSearchButtonClicked)

        # `self.puuid` 断开客户端后是 0，而 toCareerInterface 是 pyqtSignal(str) ——
        # 往 str 信号里 emit int 会抛 TypeError，槽里的未捕获异常会直接把程序 abort。
        # 空串才是「看我自己」的约定（main_window.__switchToCareerInterface）
        self.careerButton.clicked.connect(
            lambda: signalBus.toCareerInterface.emit(self.puuid or ''))
        self.followButton.clicked.connect(self.__toggleFollow)
        # 侧栏右键取消关注后，这条按钮的文案要跟着变回「关注」
        signalBus.favoritesChanged.connect(self.__refreshFollowButton)
        self.filterComboBox.currentIndexChanged.connect(
            self.__onFilterComboxChanged)

        signalBus.gameTabClicked.connect(self.__onGameTabClicked)

    def __showSummonerNotFoundMsg(self):
        InfoBar.error(
            title=self.tr("找不到该召唤师"),
            content=self.tr("请检查召唤师名称后重试"),
            orient=Qt.Vertical,
            duration=5000,
            position=InfoBarPosition.BOTTOM_RIGHT,
            parent=self
        )

    def __showFavoriteFullMsg(self):
        """关注位满了：不能靠 toggle() 落盘（save 会静默挤掉最早的一个人）"""
        InfoBar.warning(
            title=self.tr("关注位已满"),
            content=self.tr("最多 20 人，先取消一个再关注"),
            orient=Qt.Vertical,
            duration=5000,
            position=InfoBarPosition.BOTTOM_RIGHT,
            parent=self
        )

    # ------------------------------------------------------------------ 关注
    async def __ensureLoginPuuid(self):
        """记下「自己」的 puuid —— 查自己的战绩时不该出现关注按钮

        只在第一趟问一次 LCU。未登录 / 请求失败就保持 None：此时「我是谁」无从
        判断，按钮照常显示（宁可多给一个关注入口，也不要因为一次接口失败把所有
        人都判成自己），下次搜索会再试一次。异常一律吞掉，不能连累搜索流程。
        """
        if self.__loginPuuid is not None:
            return

        try:
            info = await connector.getCurrentSummoner()
        except Exception as e:
            logger.debug(f"取当前登录账号失败，本次不判断「查自己」: {e}", TAG)
            return

        if isinstance(info, dict):
            self.__loginPuuid = info.get('puuid') or None

    def __refreshFollowButton(self):
        """按钮的唯一真相来源：当前 puuid 是不是「别人」、在不在名单里

        文案是这里唯一改它的地方 —— 搜索、点击、侧栏取消关注都汇到这一处，
        免得三个入口各写一份判断然后走偏。
        """
        visible = bool(self.puuid) and self.puuid != self.__loginPuuid
        self.followButton.setVisible(visible)

        if not visible:
            return

        followed = favorites.has(self.puuid)
        self.followButton.setText('已关注' if followed else '关注')
        self.followButton.setToolTip(
            '已在我的关注里，点一下取消' if followed
            else '加入「我的关注」，右侧侧栏一眼看到他的近况')

    def __followEntry(self) -> dict:
        """把当前 summoner 收敛成名单条目（形状固定在 favorites._normalize）"""
        info = self.__summoner or {}
        name = str(info.get('gameName') or '').strip()

        if not name:
            # 老账号 / 部分大区没有 gameName，displayName 形如「名字#TAG」
            name = str(info.get('displayName') or '').split('#')[0].strip()

        return {
            'puuid': self.puuid,
            'name': name,
            'tagLine': str(info.get('tagLine') or '').strip(),
        }

    def __toggleFollow(self):
        """关注 / 取消关注，落盘后通知侧栏刷新"""
        if not self.puuid:
            return

        # 满位保护：此时 toggle() 会 save() 成 21 条，被静默截掉的是最早那个人
        if not favorites.has(self.puuid) \
                and len(favorites.load()) >= favorites.MAX_COUNT:
            self.__showFavoriteFullMsg()
            return

        favorites.toggle(self.__followEntry())
        self.__refreshFollowButton()
        signalBus.favoritesChanged.emit()

    # Fix: 超快速的在候选栏选中两次同样puuid会起两个task加载战绩, 100%干掉客户端 -- By Hpero4
    @asyncLockDecorator('loadFirstPageLock')
    async def searchAndShowFirstPage(self, puuid=None):
        name = self.searchLineEdit.text()
        if name == "":
            return False

        if re.match(r"\S+-\S+-\S+-\S+-\S+", name):
            summoner = await connector.getSummonerByPuuid(name)
        else:
            summoner = await connector.getSummonerByName(name)

        if 'errorCode' in summoner:
            self.__showSummonerNotFoundMsg()
            return False

        # 关注按钮要判断「这是不是我自己」，登录账号是懒加载的
        await self.__ensureLoginPuuid()

        self.gamesView.setLoadingPageEnable(True)

        self.careerButton.setEnabled(True)
        self.filterComboBox.setEnabled(True)

        self.gamesView.gameDetailView.clear()

        # NOTE 如果是生涯和搜索反复横跳, 就不重新启 loadgames 任务了
        if puuid != self.puuid:
            if self.gameLoadingTask:
                self.gameLoadingTask.cancel()

                while not self.gameLoadingTask.cancelled() \
                        and not self.gameLoadingTask.done():
                    await asyncio.sleep(.3)

            self.puuid = summoner['puuid']
            self.__summoner = summoner
            self.gamesView.gamesTab.clear()

            # 这里就刷新：下面「没有对局」那条 return 也不该让按钮停在上一人身上
            self.__refreshFollowButton()

            # 先加载两页，让用户看着
            try:
                games = await connector.getSummonerGamesByPuuid(self.puuid, 0, 19)
            except SummonerGamesNotFound:
                games = []
            else:
                # 分路单独取（SGP），缓存命中后就是一次字典查询
                positions = await resolvePositions(self.puuid, games['games'])
                games = await parseGamesDataConcurrently(games['games'], positions)

            if len(games) == 0:
                self.gamesView.gamesTab.nextButton.setVisible(False)
                self.gamesView.gamesTab.prevButton.setVisible(False)
                self.filterComboBox.setEnabled(False)
                self.gamesView.setLoadingPageEnable(False)
                return False

            self.gamesView.gamesTab.updateQueueIdMap(games)

            # 启动任务，往 gamesTab 里丢数据
            # NOTE 既然创建新任务, 并且刷新了self.puuid 就应该用self的, 否则就违背了loadGames判断的初衷

            self.gameLoadingTask = asyncio.create_task(
                self.__loadGames(self.puuid))
        else:
            # 生涯页「查战绩」跳过来且还是同一个人：不重开加载任务，但按钮要跟上
            self.__summoner = summoner
            self.__refreshFollowButton()

        self.gamesView.gamesTab.showTheFirstPage()
        self.gamesView.setLoadingPageEnable(False)

        self.__addSearchHistroy(name)

        return True

    def waitingForDrawSelect(self, gameId):
        '''
        从生涯界面点下面进来的时候，绘制选中的提示框
        '''
        tabs = self.gamesView.gamesTab

        # 遍历一下目前已经画好的第一页有没有这个 tab，有的话就直接画上
        # FIXME -- By Hpero4
        #  如果在绘制前Tabs的StackWidget改变, 会导致画错框甚至找不到绘制对象 AttributeError
        #  必须保证绘制时界面没有被改变; (目前暂时是将耗时操作移到画框后面)
        # FIXME -- By Hpero4
        #  如果选中的对局不在第一页中(> 11), 将不会画上选择框
        layout = tabs.stackWidget.widget(1).layout()
        for i in range(layout.count()):
            item = layout.itemAt(i)

            if not item.widget():
                continue

            widget: GameTab = item.widget()

            if widget.gameId == int(gameId):
                tabs.currentTabSelected = widget
                widget.setProperty("selected", True)
                widget.style().polish(widget)
                widget.repaint()
            else:
                widget.setProperty("selected", False)
                widget.style().polish(widget)

        if not tabs.currentTabSelected:
            tabs.waitingForSelect = gameId

    @asyncSlot()
    async def onSearchButtonClicked(self):
        if not await self.searchAndShowFirstPage():
            return

        self.filterComboBox.setCurrentIndex(0)  # 将筛选条件回调至"全部" -- By Hpero4
        self.gamesView.gamesTab.clickFirstTab()

    async def __loadGames(self, puuid):
        begIdx = 20
        endIdx = 29

        logger.debug(f"welcome load games task: {puuid}", TAG)

        # NOTE 换了查询目标, 若之前正在查, 先等 task 被 release 掉 -- By Hpero4
        while self.gameLoadingTask \
                and not self.gameLoadingTask.done() \
                and puuid != self.puuid:
            await asyncio.sleep(.2)

        logger.debug(f"start load {puuid}", TAG)
        # 连续查多个人时, 将前面正在查的task给release掉
        while self.puuid == puuid:
            # 为加载战绩详情让行
            while (
                (self.detailViewLoadTask and not self.detailViewLoadTask.done())
                or
                (self.window().careerInterface.loadGamesTask and not self.window(
                ).careerInterface.loadGamesTask.done())
            ):
                await asyncio.sleep(.2)

            t1 = time.time()
            try:
                games = await connector.getSummonerGamesByPuuidSlowly(
                    puuid, begIdx, endIdx)
            except SummonerGamesNotFound:
                # TODO 这里可以弹个窗  -- By Zzaphkiel
                # NOTE 触发 SummonerGamesNotFound 时, 异常信息会通过 connector 下发到 main_window 的 __onShowLcuConnectError
                #  理论上会有弹框提示  -- By Hpero4
                return
            t2 = time.time()

            logger.debug(
                f"load games {self.puuid} [{begIdx}-{endIdx}] finish {t2-t1}s", TAG)
            # 1000 局搜完了，或者正好上一次就是最后
            # 在切换了puuid时, 就不要再把数据刷到Games上了 -- By Hpero4
            if games['gameCount'] == 0 or self.puuid != puuid:
                return

            # 处理数据，交给 gamesTab，更新其 games 成员以及 queueIdMap
            positions = await resolvePositions(puuid, games['games'])
            games = await parseGamesDataConcurrently(games['games'], positions)

            if self.puuid != puuid:
                return

            self.gamesView.gamesTab.updateQueueIdMap(games)

            # 如果用户下一页点得太猛，在还没加载完的时候点到了能绘制的最后一页
            # 由于 __onNextButtonClicked 的逻辑，在用户进入最后一页时，nextButton 会被设置为不可用。
            # 而现在，由于新的两页对局数据加载好了，可以绘制上去了，要让 button 变得可用
            self.gamesView.gamesTab.resetButtonEnabled()

            # 如果长度小于 10，也说明搜完了已经
            if len(games) < 10:
                return

            begIdx = endIdx + 1
            endIdx = begIdx + 9

            # 睡不睡都行
            await asyncio.sleep(.1)

    @asyncSlot(QWidget)
    async def __onGameTabClicked(self, tab: GameTab):
        tabs: GamesTab = self.gamesView.gamesTab
        cur: GameTab = tabs.currentTabSelected

        if tab is cur:
            return

        self.gamesView.gameDetailView.clear()

        tab.setProperty("selected", True)
        tab.style().polish(tab)

        if cur:
            cur.setProperty("selected", False)
            cur.style().polish(cur)

        tabs.currentTabSelected = tab
        self.loadingGameId = tab.gameId
        await self.updateGameDetailView(tab.gameId, self.puuid)

    async def updateGameDetailView(self, gameId, puuid):
        # if cfg.get(cfg.showTierInGameInfo):
        if True:
            self.gamesView.gameDetailView.setLoadingPageEnabled(True)

        # NOTE self.detailViewLoadTask 用于标记详情正在加载, self.loadGame会为其让行 -- By Hpero4
        self.detailViewLoadTask = asyncio.create_task(
            connector.getGameDetailByGameId(gameId))
        game = await self.detailViewLoadTask

        # 加载GameDetail的过程中, 切换了搜索对象(self.puuid变更), 将后续任务pass -- By Hpero4
        if puuid == self.puuid:
            self.detailViewLoadTask = asyncio.create_task(
                parseGameDetailData(puuid, game))
            game = await self.detailViewLoadTask
            self.gamesView.gameDetailView.updateGame(game)

        # if cfg.get(cfg.showTierInGameInfo):
        if True:
            self.gamesView.gameDetailView.setLoadingPageEnabled(False)

    @asyncSlot(int)
    async def __onFilterComboxChanged(self, index):
        self.gamesView.gameDetailView.clear()
        tabs = self.gamesView.gamesTab
        tabs.clearTabs()

        ids = (-1, 430, 450, 420, 440)
        tabs.queueId = ids[index]

        self.gamesView.setLoadingPageEnable(True)

        while len(self.gamesView.gamesTab.queueIdMap.get(tabs.queueId, [])) < 10:
            await asyncio.sleep(.2)

        enable = tabs.queueIdMap.get(tabs.queueId) is not None
        tabs.prevButton.setVisible(enable)
        tabs.nextButton.setVisible(enable)
        tabs.nextButton.setVisible(enable)

        self.gamesView.setLoadingPageEnable(False)

        if enable:
            self.gamesView.gamesTab.showTheFirstPage()

    def __addSearchHistroy(self, name):
        history: list = cfg.get(cfg.searchHistory).split(',')

        if name in history:
            history.remove(name)

        history.insert(0, name)
        cfg.set(cfg.searchHistory, ",".join(
            [t for t in history if t][:10]), True)
