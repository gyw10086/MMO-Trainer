# coding:utf-8
"""赛后复盘（一级页）

弹窗适合“顺手看一眼”，复盘要反复点、来回比，所以做成一级页：左边选对局、
右边看图，图是主视觉。

页面自己不做数据加工，全部走 `app/lol/review.buildReview`：弹窗和页面吃同一份数据，
两边的数字才不会各说各话。
"""
import asyncio

from PyQt5.QtCore import QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QScrollArea, QSizePolicy, QVBoxLayout, QWidget)
from qasync import asyncSlot

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.motion import HoverFade
from app.components.review_chart import SERIES, ReviewChart
from app.components.seraphine_interface import SeraphineInterface
from app.lol.connector import connector
from app.lol.review import buildReview
from app.lol.tools import parseGameRows
from app.view.dialogs.review import EventStrip, ReviewRow

LIST_W = 288
ROW_H = 52


def _mmss(seconds) -> str:
    seconds = int(seconds or 0)
    return f'{seconds // 60}:{seconds % 60:02d}'


class _MatchRow(QFrame):
    """左侧对局列表的一行"""

    picked = pyqtSignal(dict)

    def __init__(self, game, parent=None):
        super().__init__(parent)

        self.game = game or {}
        self.selected = False
        self.setFixedHeight(ROW_H)
        self.setCursor(Qt.PointingHandCursor)
        self.hover = HoverFade(self, color_name='hover', radius=8)
        # 选中态自己画（见 paintEvent）：写进 QSS 的话 `QFrame` 选择器会
        # 连子控件一起套一遍，看起来就是「两层边框」
        self.setObjectName('matchRow')

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(8)

        self.accent = QFrame(self)
        self.accent.setFixedSize(2, 26)
        layout.addWidget(self.accent, 0, Qt.AlignVCenter)

        self.hero = QLabel(self)
        self.hero.setFixedSize(26, 26)
        self.hero.setScaledContents(True)
        layout.addWidget(self.hero, 0, Qt.AlignVCenter)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(0)
        self.name = QLabel('', self)
        self.sub = QLabel('', self)
        text.addWidget(self.name)
        text.addWidget(self.sub)
        layout.addLayout(text, 1)

        self.kda = QLabel('', self)
        self.kda.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.kda)

        self.__apply()

    def setSelected(self, on):
        if self.selected != bool(on):
            self.selected = bool(on)
            self.__apply()

    def __apply(self):
        game = self.game
        win = bool(game.get('win'))
        remake = bool(game.get('remake'))
        accent = (color('textMuted') if remake
                  else (color('win') if win else color('red')))

        self.setStyleSheet('')
        self.accent.setStyleSheet(f'background: {accent}; border: none;')

        pix = QPixmap(game.get('championIcon') or '')

        if not pix.isNull():
            self.hero.setPixmap(pix)

        self.name.setText(game.get('championName') or '--')
        self.name.setStyleSheet(
            f"color: {color('text' if self.selected else 'textSub')}; " + font(12))
        # 解析层给的是 'duration'（"30:11"）和 'name'（"排位赛 灵活排位"），
        # 不是原始 LCU 的 gameDuration 秒数
        parts = [part for part in (game.get('duration'),
                                   game.get('name') or game.get('queueName'))
                 if part]
        self.sub.setText(' · '.join(parts))
        self.setToolTip(f"{game.get('time') or ''}　{game.get('name') or ''}")
        self.sub.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))

        self.kda.setText(f"{game.get('kills') or 0}/"
                         f"{game.get('deaths') or 0}/{game.get('assists') or 0}")
        self.kda.setStyleSheet(
            f"color: {color('win') if win else color('red')}; " + mono(11))

    def paintEvent(self, event):
        super().paintEvent(event)

        if self.selected:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(withAlpha(color('brand'), 0x1C)))
            painter.drawRoundedRect(QRectF(0, 1, self.width(), self.height() - 2),
                                    8, 8)
            painter.setBrush(QColor(color('brand')))
            painter.drawRoundedRect(QRectF(0, 8, 2, self.height() - 16), 1, 1)
            painter.end()
        else:
            self.hover.paint()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.picked.emit(self.game)

        super().mouseReleaseEvent(event)


class ReviewInterface(SeraphineInterface):
    """赛后复盘页"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setObjectName('reviewInterface')
        self.setWidgetResizable(True)

        self.__puuid = ''
        self.__games = []
        self.__rows = []
        self.__rowWidgets = []
        self.__review = {}
        self.__index = -1
        self.__pendingGameId = None
        self.__selfRetries = 0

        self.__buildUi()

    # ------------------------------------------------------------------ 布局
    def __buildUi(self):
        content = QWidget()
        content.setObjectName('reviewContent')
        root = QVBoxLayout(content)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        # ---- 页头
        head = QWidget(content)
        headLayout = QVBoxLayout(head)
        headLayout.setContentsMargins(0, 0, 0, 0)
        headLayout.setSpacing(2)

        self.crumb = QLabel('总览 › 复盘', head)
        self.crumb.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        headLayout.addWidget(self.crumb)

        titleRow = QHBoxLayout()
        titleRow.setContentsMargins(0, 0, 0, 0)
        titleRow.setSpacing(12)

        self.title = QLabel('赛后复盘', head)
        self.title.setStyleSheet(f"color: {color('text')}; " + font(18, bold=True))
        titleRow.addWidget(self.title)

        self.playerLabel = QLabel('', head)
        self.playerLabel.setStyleSheet(f"color: {color('textSub')}; " + font(11))
        titleRow.addWidget(self.playerLabel)
        titleRow.addStretch(1)

        self.resultLabel = QLabel('', head)
        self.resultLabel.setStyleSheet(f"color: {color('textSub')}; " + mono(10))
        titleRow.addWidget(self.resultLabel)

        self.prevButton = QPushButton('上一场', head)
        self.nextButton = QPushButton('下一场', head)

        for button in (self.prevButton, self.nextButton):
            button.setFixedSize(72, 28)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton {{ color: {color('textSub')};"
                f" background: {color('chipBg')}; border: 1px solid {color('line')};"
                f" border-radius: 8px; }}"
                f"QPushButton:hover {{ color: {color('text')}; }}"
                f"QPushButton:disabled {{ color: {color('textMuted')}; }}")
            titleRow.addWidget(button)

        self.prevButton.clicked.connect(lambda: self.__step(-1))
        self.nextButton.clicked.connect(lambda: self.__step(1))

        headLayout.addLayout(titleRow)

        self.hint = QLabel('', head)
        self.hint.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
        headLayout.addWidget(self.hint)
        root.addWidget(head)

        # ---- 主体：左列表 + 右图
        body = QWidget(content)
        bodyLayout = QHBoxLayout(body)
        bodyLayout.setContentsMargins(0, 0, 0, 0)
        bodyLayout.setSpacing(14)

        listBox = QWidget(body)
        listBox.setFixedWidth(LIST_W)
        listLayout = QVBoxLayout(listBox)
        listLayout.setContentsMargins(0, 0, 0, 0)
        listLayout.setSpacing(6)

        listHead = QHBoxLayout()
        listHead.setContentsMargins(4, 0, 4, 0)
        listTitle = QLabel('最近对局', listBox)
        listTitle.setStyleSheet(f"color: {color('text')}; " + font(11, bold=True))
        listHead.addWidget(listTitle)
        listHead.addStretch(1)
        self.countLabel = QLabel('', listBox)
        self.countLabel.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        listHead.addWidget(self.countLabel)
        listLayout.addLayout(listHead)

        self.listScroll = QScrollArea(listBox)
        self.listScroll.setObjectName('reviewMatchList')
        self.listScroll.setWidgetResizable(True)
        self.listScroll.setFrameShape(QFrame.NoFrame)
        self.listScroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listScroll.viewport().setStyleSheet('background: transparent;')
        self.listScroll.setStyleSheet(
            "QScrollBar:vertical { background: transparent; width: 8px;"
            " margin: 0; border: none; }"
            f"QScrollBar::handle:vertical {{ background: {color('borderStrong')};"
            " min-height: 28px; border-radius: 4px; margin: 1px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical"
            " { height: 0; border: none; background: transparent; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical"
            " { background: transparent; }")

        self.listHost = QWidget()
        self.listHost.setStyleSheet('background: transparent;')
        self.listLayout = QVBoxLayout(self.listHost)
        self.listLayout.setContentsMargins(0, 0, 0, 0)
        self.listLayout.setSpacing(2)
        self.listLayout.addStretch(1)
        self.listScroll.setWidget(self.listHost)
        listLayout.addWidget(self.listScroll, 1)
        bodyLayout.addWidget(listBox)

        right = QWidget(body)
        rightLayout = QVBoxLayout(right)
        rightLayout.setContentsMargins(0, 0, 0, 0)
        rightLayout.setSpacing(10)

        chartBox = QFrame(right)
        self.chartBox = chartBox
        chartBox.setObjectName('reviewChartBox')
        chartBox.setStyleSheet(
            f"QFrame#reviewChartBox {{ background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: 10px; }}")
        chartLayout = QVBoxLayout(chartBox)
        chartLayout.setContentsMargins(10, 8, 10, 8)
        chartLayout.setSpacing(4)
        self.chartLayout = chartLayout

        tabs = QHBoxLayout()
        tabs.setContentsMargins(6, 0, 6, 0)
        tabs.setSpacing(6)
        self.tabButtons = {}

        for key, text in SERIES:
            button = QPushButton(text, chartBox)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(22)
            button.setStyleSheet(
                f"QPushButton {{ color: {color('textMuted')};"
                f" background: transparent; border: 1px solid transparent;"
                f" border-radius: 11px; padding: 0 10px; }}"
                f"QPushButton:hover {{ color: {color('textSub')}; }}"
                f"QPushButton:checked {{ color: {color('brand')};"
                f" background: {color('chipBg')};"
                f" border: 1px solid {color('borderStrong')}; }}")
            button.clicked.connect(lambda _=False, k=key: self.__onSeries(k))
            # 勾选态跟着 clicked 走会漏掉程序里 setChecked 的情况（比如
            # 从「经验差」被别处改回「经济差」），用 toggled 更稳
            button.toggled.connect(
                lambda checked, k=key: checked and self.__onSeries(k))
            tabs.addWidget(button)
            self.tabButtons[key] = button

        tabs.addStretch(1)
        chartLayout.addLayout(tabs)

        self.chart = ReviewChart(chartBox)
        self.chart.setMinimumHeight(320)
        self.chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.chart.picked.connect(self.__onPickMinute)
        chartLayout.addWidget(self.chart, 1)
        rightLayout.addWidget(chartBox, 1)

        self.strip = EventStrip(right)
        self.strip.setMinimumHeight(74)
        self.strip.setMaximumHeight(74)
        self.strip.picked.connect(self.__onPickEvent)
        rightLayout.addWidget(self.strip)

        tables = QWidget(right)
        tableLayout = QHBoxLayout(tables)
        tableLayout.setContentsMargins(0, 0, 0, 0)
        tableLayout.setSpacing(14)

        self.blueBox, self.blueRows = self.__buildTable(tables, '蓝方')
        self.redBox, self.redRows = self.__buildTable(tables, '红方')
        tableLayout.addWidget(self.blueBox, 1)
        tableLayout.addWidget(self.redBox, 1)
        rightLayout.addWidget(tables)

        bodyLayout.addWidget(right, 1)
        root.addWidget(body, 1)

        self.setWidget(content)
        self.__onSeries('diff')
        self.__buildMinimap()

    # ------------------------------------------------------------------ 地图浮窗
    def __buildMinimap(self):
        """贴右边的小地图浮层：跟着选中事件聚焦，离开复盘就收起来"""
        from app.view.dialogs.review import MinimapPanel

        self.minimapBox = QFrame(self)
        self.minimapBox.setObjectName('minimapBox')
        self.minimapBox.setFixedWidth(320)
        self.minimapBox.setStyleSheet(
            f"QFrame#minimapBox {{ background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: 12px; }}")
        self.minimapBox.hide()

        layout = QVBoxLayout(self.minimapBox)
        layout.setContentsMargins(2, 2, 2, 8)
        layout.setSpacing(0)

        self.minimap = MinimapPanel(self.minimapBox)
        self.minimap.setMinimumSize(300, 300)
        self.minimap.picked.connect(self.__onPickEvent)
        layout.addWidget(self.minimap, 1)

        self.minimapHint = QLabel('点地图上的点，也能定位事件', self.minimapBox)
        self.minimapHint.setAlignment(Qt.AlignCenter)
        self.minimapHint.setStyleSheet(
            f"color: {color('textMuted')}; " + font(9))
        layout.addWidget(self.minimapHint)

    def __buildTable(self, parent, title):
        box = QWidget(parent)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        head = QLabel(f'{title} · 伤害 / 承伤 / 参团', box)
        head.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
        layout.addWidget(head)

        rows = QVBoxLayout()
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(2)
        layout.addLayout(rows)
        layout.addStretch(1)
        return box, rows

    # ------------------------------------------------------------------ 数据
    def open(self, puuid: str = '', gameId=None):
        """从生涯 / 战绩查询跳进来时带上看谁、看哪局"""
        if puuid and puuid != self.__puuid:
            self.__puuid = puuid
            self.__games = []
            self.__index = -1
            self.__clearList()

        if self.__games:
            self.__selectGame(gameId)
        else:
            # 列表还没拉：先记下来，等 __reload 拿到对局再定位
            self.__pendingGameId = gameId

        self.__reload()

    def showEvent(self, event):
        """用户自己点导航进来时也要拉数据

        第一次连上客户端那一刻可能还没登录信息（`getCurrentSummoner` 会抛），
        那次拉不到就等用户再切回来 —— 不能让他看到一个永远空着的页面。
        """
        super().showEvent(event)

        if getattr(self, 'minimapBox', None) is not None and self.__review:
            self.minimapBox.setVisible(True)
            self.__layoutMinimap()

        if not self.__games and not self.hint.text().startswith('正在'):
            self.__reload()

    def hideEvent(self, event):
        """离开复盘页就收起地图浮窗"""
        if getattr(self, 'minimapBox', None) is not None:
            self.minimapBox.hide()

        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.__layoutMinimap()

    def __layoutMinimap(self):
        box = getattr(self, 'minimapBox', None)

        if box is None or box.isHidden():
            return

        # 贴在曲线区右上角：页面本身是滚动区，用 self.width() 算会跑偏
        anchor = getattr(self, 'chartBox', None)
        origin = anchor.mapTo(self, QPoint(0, 0)) if anchor else QPoint(0, 0)
        width = box.width()
        available = (anchor.width() if anchor else self.width())
        height = min(360, max(240, (anchor.height() if anchor else 400) - 24))
        box.setGeometry(origin.x() + available - width - 14, origin.y() + 12,
                        width, height)

    def setSelfSummoner(self, summoner: dict):
        """主窗口登录成功后把「我是谁」推过来；还没数据就顺手拉一轮"""
        puuid = (summoner or {}).get('puuid')

        if not puuid or puuid == self.__puuid:
            return

        # 用户已经明确在看别人时不要抢过来
        if self.__puuid and self.__games:
            return

        self.__puuid = puuid
        name = summoner.get('gameName') or summoner.get('displayName') or ''
        tag = summoner.get('tagLine') or ''
        self.playerLabel.setText(f'{name} #{tag}'.strip() if tag else name)

        if not self.__games:
            self.__reload()

    @asyncSlot()
    async def __reload(self):
        for attempt in range(6):
            if self.__puuid:
                break

            await self.__pickSelf()

            if self.__puuid:
                break

            # 客户端登录信息比窗口晚一步：等一会儿再问，别一上来就说没人
            if attempt < 5:
                await asyncio.sleep(0.8)

        if not self.__puuid:
            self.hint.setText('先在生涯里挑一个人，或者直接从战绩里点「复盘」')

            # 还拿不到就再等一轮：点击发生在登录完成之前是常态
            if self.__selfRetries < 5:
                self.__selfRetries += 1
                QTimer.singleShot(2500, self.__reload)

            return

        if not self.__games:
            self.hint.setText('正在拉对局列表…')

            try:
                # 和生涯页同源：SGP 优先、LCU 兜底，行字段也由同一套解析给出
                rawGames = await connector.getRecentGames(self.__puuid, 20)
                games = await parseGameRows(rawGames, self.__puuid)
            except Exception as error:            # noqa: BLE001
                logger.warning(f'review matches failed: {error}')
                games = []

            self.__games = games or []
            self.__fillList()

        if not self.__games:
            self.hint.setText('这个人的最近对局没拉到，稍后再试')
            return

        # 从生涯/详情跳进来时记着「要看哪一局」，列表到位之后才选得出来
        if self.__pendingGameId:
            self.__selectGame(self.__pendingGameId)
            self.__pendingGameId = None

        if self.__index < 0:
            self.__index = 0

        game = self.__games[self.__index]
        await self.__loadGame(game)

    async def __pickSelf(self):
        """取自己的 puuid

        刚启动时 `connector.manager.summoner` 还可能是空的（登录信息比窗口晚一步），
        所以先看缓存，没有就直接问客户端，别让页面停在「先在生涯里挑一个人」。
        """
        manager = getattr(connector, 'manager', None)
        summoner = getattr(manager, 'summoner', None) if manager else None

        # 连接器没起来时不要硬问：`__get` 会抛 TypeError，还会弹「LCU 请求失败」
        if not (summoner and summoner.get('puuid')) \
                and getattr(connector, 'session', None) is not None:
            try:
                summoner = await connector.getCurrentSummoner()
            except Exception as error:             # noqa: BLE001
                logger.warning(f'review self summoner failed: {error}')
                summoner = None

        if not (summoner and summoner.get('puuid')):
            # 主窗口在「客户端连上」时缓存过一份，比再问一次客户端靠谱
            summoner = getattr(self.window(), 'currentSummoner', None)

        if not (summoner and summoner.get('puuid')):
            return

        self.__puuid = summoner.get('puuid')
        name = summoner.get('gameName') or summoner.get('displayName') or ''
        tag = summoner.get('tagLine') or ''
        self.playerLabel.setText(f'{name} #{tag}'.strip() if tag else name)

    def __clearList(self):
        while self.listLayout.count() > 1:
            item = self.listLayout.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        self.__rows = []

    def __fillList(self):
        self.__clearList()
        self.countLabel.setText(f'共 {len(self.__games)} 场')

        for index, game in enumerate(self.__games):
            row = _MatchRow(game, self.listHost)
            row.picked.connect(lambda _game, i=index: self.__selectIndex(i))
            self.listLayout.insertWidget(index, row)
            self.__rows.append(row)

    def __selectGame(self, gameId):
        if not gameId:
            return

        for index, game in enumerate(self.__games):
            if str(game.get('gameId')) == str(gameId):
                self.__index = index
                return

    def __selectIndex(self, index):
        if not (0 <= index < len(self.__games)):
            return

        self.__index = index
        self.__syncRows()

        if self.isVisible():
            asyncio.ensure_future(self.__loadGame(self.__games[index]))

    def __step(self, delta):
        index = self.__index + delta

        if 0 <= index < len(self.__games):
            self.__selectIndex(index)

    def __syncRows(self):
        for index, row in enumerate(self.__rows):
            row.setSelected(index == self.__index)

        self.prevButton.setEnabled(self.__index > 0)
        self.nextButton.setEnabled(0 <= self.__index < len(self.__games) - 1)

    def __syncButtons(self):
        for key, button in self.tabButtons.items():
            button.setChecked(key == self.chart.series)

    async def __loadGame(self, game):
        gameId = game.get('gameId')

        if not gameId:
            return

        self.hint.setText('正在读这局的分钟数据…')

        detail = None
        timeline = None

        for attempt in range(3):
            try:
                detail = await connector.getGameDetailByGameId(gameId)
                timeline = await connector.getGameTimeline(gameId)
                break
            except Exception as error:             # noqa: BLE001
                logger.info(f'review load retry {attempt + 1}: {error}')
                detail = detail or {}

                if attempt == 2:
                    break

                await asyncio.sleep(0.4 + attempt * 0.6)

        review = buildReview(detail or {}, timeline or {}, self.__puuid)
        self.__review = review
        self.__render(review)

    def __render(self, review):
        me = review.get('me') or {}
        minutes = review.get('minutes') or 0
        kills = review.get('kills') or {}
        gold = review.get('gold') or {}
        win = review.get('win')

        if me:
            champion = me.get('championName') or ''
            # 英雄名拿不到就别留一个孤零零的「·」
            self.playerLabel.setText(
                f"{me.get('name') or ''} · {champion}" if champion
                else (me.get('name') or ''))

        result = ('胜利' if win else '失败') if win is not None else '—'
        self.resultLabel.setText(
            f"{result} · {minutes} 分钟 · "
            f"击杀 {kills.get('blue', 0)} : {kills.get('red', 0)} · "
            f"经济 {gold.get('blue', 0) / 1000:.1f}k : "
            f"{gold.get('red', 0) / 1000:.1f}k")
        self.resultLabel.setStyleSheet(
            f"color: {color('win') if win else color('red')}; " + mono(10))

        self.hint.setText(
            '' if review.get('timelineAvailable')
            else '这局没有分钟级数据：只显示总经济与战绩')
        self.chart.setReview(review)
        self.chart.setVisible(True)

        players = {row.get('puuid'): row
                   for row in (review.get('blue') or []) + (review.get('red') or [])}
        self.strip.setData(review.get('events') or [], players)

        if getattr(self, 'minimap', None) is not None:
            self.minimap.setData(review.get('events') or [], players)
            hasMap = bool(review.get('timelineAvailable'))
            self.minimapBox.setVisible(hasMap and self.isVisible())
            # 地图浮窗压在曲线区上会遮住后半段曲线：把曲线右内边距让出来
            self.chartLayout.setContentsMargins(10, 8,
                                                10 + (334 if hasMap else 0), 8)
            # 布局此刻还没走完（刚 setWidget），下一轮事件循环再贴边
            QTimer.singleShot(0, self.__layoutMinimap)

        self.__rowWidgets = []

        for layout, rows in ((self.blueRows, review.get('blue') or []),
                             (self.redRows, review.get('red') or [])):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()

                if widget is not None:
                    widget.deleteLater()

            for row in rows:
                widget = ReviewRow(row, (row.get('puuid') or '') == self.__puuid)
                layout.addWidget(widget)
                self.__rowWidgets.append(widget)

        self.__syncButtons()
        self.__syncRows()

    # ------------------------------------------------------------------ 联动
    def __onSeries(self, key):
        self.chart.setSeries(key)
        self.__syncButtons()

    def __onPickEvent(self, eventId):
        events = self.__review.get('events') or []
        # 卡片自己也要亮起来：只动曲线的话，用户不知道点中的是哪张卡
        self.strip.setSelection(eventId)

        for event in events:
            if event.get('id') == eventId:
                self.chart.setSelection(int(event.get('minute') or 0))
                self.__highlightParticipants(event)
                self.__focusMap(event)
                break

    def __onPickMinute(self, minute):
        """在曲线上点一下：挑这一分钟里最值得看的一条事件，再走同一条联动"""
        if minute < 0:
            return

        events = self.__review.get('events') or []
        same = [e for e in events if int(e.get('minute') or 0) == minute]

        if not same:
            # 该分钟没有事件：找最近的一条（±3 分钟），总比什么都不动强
            near = [(abs(int(e.get('minute') or 0) - minute), e)
                    for e in events if abs(int(e.get('minute') or 0) - minute) <= 3]

            if not near:
                self.strip.setSelection('')
                self.__clearRowHighlight()
                self.__focusMap(None)
                return

            same = [min(near, key=lambda item: item[0])[1]]

        # 同一分钟里优先给击杀：用户点时间轴大多是想看「这一下谁死了」
        same.sort(key=lambda e: 0 if e.get('kind') == 'kill' else 1)
        self.__onPickEvent(same[0].get('id') or '')

    def __focusMap(self, event):
        panel = getattr(self, 'minimap', None)

        if panel is None:
            return

        if event and event.get('map'):
            panel.setSelection(event.get('id') or '')
            panel.setVisible(True)
        else:
            panel.setSelection('')

    def __clearRowHighlight(self):
        for row in self.__rowWidgets:
            row.setSelected(False)

    def __highlightParticipants(self, event):
        """把这次事件的参与者标在十人表上：击杀 = 动手的那几个

        资源事件没有参与者字段，按「拿到它的那队」整队标一下，
        总比点了没反应强。
        """
        puuids = {p for p in (event.get('participants') or []) if p}

        for key in ('killer', 'victim'):
            if event.get(key):
                puuids.add(event[key])

        side = event.get('side') or ''

        for row in self.__rowWidgets:
            puuid = row.row.get('puuid') or ''
            hit = (puuid in puuids) if puuids else (row.row.get('side') == side)
            row.setSelected(hit)
