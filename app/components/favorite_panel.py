# -*- coding: utf-8 -*-
"""我的关注（战绩查询页右侧那一列）

只做「一眼看近况」：最近在玩什么英雄、战损、单双战绩、几连胜。点卡片进
他的生涯页看具体对局 —— 这里再摊开 20 场会和下面的战绩查询撞在一起。

形态是**竖排侧栏**（像客户端的好友列表），不是搜索框下面横铺的一条：关注位
最多 20 个，横排第三个人就已经出屏了，横着永远看不全。

数据每条 20 场（LCU 本地缓存，一次请求）+ 一次段位。某个人拉失败只让那张
卡片显示 `--`，不影响其他人；结果在内存里缓存 `TTL` 秒，来回切页不会重复拉。
"""
import asyncio
import time
from collections import OrderedDict

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from app.common import favorites, theme
from app.common.design_tokens import color, font, mono
from app.common.logger import logger
from app.common.signals import signalBus
from app.components.champion_icon_widget import RoundIcon
from app.components.states import EmptyState
from app.components.streak_badge import streakBadge
from app.lol.connector import connector
from app.lol.queue_filter import QUEUE_SOLO, queueIdOf

TAG = 'Favorites'


def summarize(rawGames, rankInfo=None) -> dict:
    """把原始对局压成一张卡片要的几个数

    输入是 LCU matchlist 的 `games`（`participants[0]` 是本人），不依赖
    `parseGameData` —— 那边会为了图标把每场都翻一遍，10 个人 × 20 场没必要。

    `rankInfo` 只为兼容旧调用保留：单双战绩已改成样本口径（段位接口对别人
    只给胜场，负场恒为 0，算出来的胜率恒等于 100%），这里不再读它。
    """
    games = [game for game in (rawGames or []) if isinstance(game, dict)]
    games.sort(key=lambda game: game.get('gameCreation') or 0, reverse=True)

    champions = OrderedDict()
    kills = deaths = assists = 0
    counted = 0
    # 单双（420）在**这 20 场样本**里的胜负 —— 比赛季胜率可信
    soloWins = 0
    soloGames = 0

    # 连胜 / 连败：正数是连胜，负数是连败。重开不算，也不打断。
    # 注意 streak_done 只是「不再更新连胜」，不能 break —— 一 break 后面的
    # 场次、KDA、英雄统计全被截断，卡片会显示成另一个人的数据
    streak = 0
    streak_started = False
    streak_done = False

    for game in games:
        participants = game.get('participants') or []

        if not participants:
            continue

        me = participants[0] or {}
        stats = me.get('stats') or {}

        if not stats:
            continue

        remake = bool(stats.get('gameEndedInEarlySurrender'))
        win = bool(stats.get('win'))

        if remake:
            continue

        counted += 1
        kills += stats.get('kills') or 0
        deaths += stats.get('deaths') or 0
        assists += stats.get('assists') or 0

        # 单双战绩：只看这 20 场、只算非重开。`queueId` 可能是 str / None
        if queueIdOf(game.get('queueId')) == QUEUE_SOLO:
            soloGames += 1
            soloWins += 1 if win else 0

        championId = me.get('championId') or 0

        if championId:
            champ = champions.setdefault(
                championId, {'id': championId, 'games': 0, 'wins': 0})
            champ['games'] += 1
            champ['wins'] += 1 if win else 0

        if streak_done:
            continue

        if not streak_started:
            streak_started = True
            streak = 1 if win else -1
        elif win and streak > 0:
            streak += 1
        elif not win and streak < 0:
            streak -= 1
        else:
            # 连胜被终结（或连败被终结）就定住，后面的场次照常统计
            streak_done = True

    top = sorted(champions.values(),
                 key=lambda item: item['games'], reverse=True)[:3]

    for champ in top:
        champ['name'] = ''

        try:
            if connector.manager:
                champ['name'] = connector.manager.getChampionNameById(
                    champ['id']) or ''
        except Exception:
            pass

    return {
        'games': counted,
        'kills': kills,
        'deaths': deaths,
        'assists': assists,
        'kda': (kills + assists) / max(1, deaths),
        # 单双战绩 = 这 20 场里 420 的胜负（赛季胜率对别人永远是 100%，是假的）
        'soloWins': soloWins,
        'soloGames': soloGames,
        'streak': streak,
        'champions': top,
    }


class _ElideLabel(QLabel):
    """宽度不够时把尾部省略成 `…` 的单行标签

    QLabel 自己只会硬裁 —— 中文被切一半比省略号难看得多。而且它的
    `minimumSizeHint()` 直接等于 `sizeHint()`：名字一长就把卡片顶宽，固定宽度的
    侧栏里立刻冒出横向滚动条。这里改两条：

    - `minimumSizeHint()` 的宽给 0 —— 文字再长也只影响显示，不占最小宽度
    - `sizeHint()` 按**完整文字**算并夹到 `maxWidth`，不按当前显示的那份算 ——
      否则「省略 -> 变窄 -> 更短 -> 重排」会来回抖
    """

    def __init__(self, text: str = '', parent=None, maxWidth: int = 0):
        super().__init__(text, parent)
        self.__full = text or ''
        self.__maxWidth = maxWidth or 0
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.__sync()

    def fullText(self) -> str:
        return self.__full

    def setFullText(self, text: str):
        """换文字：原文留着，实际显示的那份交给 __sync 按当前宽度重算"""
        self.__full = text or ''
        self.updateGeometry()
        self.__sync()

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:
        # horizontalAdvance：QFontMetrics.width() 从 Qt 5.15 起已废弃
        width = self.fontMetrics().horizontalAdvance(self.__full)

        if self.__maxWidth:
            width = min(width, self.__maxWidth)

        return QSize(width, super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.__sync()

    def __sync(self):
        metrics = self.fontMetrics()
        text = metrics.elidedText(self.__full, Qt.ElideRight,
                                  max(0, self.width()))

        if text != super().text():
            super().setText(text)


class _FavoriteCard(QFrame):
    """一张卡：名字 + 连胜徽标 / 三个英雄 + KDA · 单双战绩

    高度固定 62，宽度跟着侧栏走 —— 侧栏是定宽的，卡片再定宽只会多出横向滚动条。
    """

    opened = pyqtSignal(str)
    removed = pyqtSignal(str)

    HEIGHT = 62

    def __init__(self, entry: dict, summary: dict = None, parent=None):
        super().__init__(parent)
        self.setObjectName('favoriteCard')
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('点击查看他的生涯 · 右键取消关注')
        self.puuid = entry.get('puuid') or ''
        self.__entry = entry
        self.__summary = summary
        self.__labels = []

        layout = QVBoxLayout(self)
        # 左右 7px（原 9px）：底部那串 `KDA 16.0 · 单双12胜8负` 比原来的
        # `· 单双58%` 长，20 人时 body 被竖向滚动条挤到 242，这 4px + 下面
        # 两处间距收窄是它不被省略号截断的余量（见 testWidestCardContent）
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        nameText = entry.get('name') or '--'
        tagText = f"#{entry['tagLine']}" if entry.get('tagLine') else ''

        name = _ElideLabel(nameText, self, maxWidth=130)
        # 编号只留 4~5 位，#0001 那种（52px 刚好放下 #1002），再长就省略
        tag = _ElideLabel(tagText, self, maxWidth=52)

        top.addWidget(name, 1)
        top.addWidget(tag)
        top.addSpacing(2)

        # 连胜连败徽标：唯一实现 + 开关在 `streak_badge`；关注卡放得下，±1 也显示
        streakText, streakTone = streakBadge(summary, singles=True)
        streak = QLabel(streakText, self)
        top.addWidget(streak)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(2)

        icons = QHBoxLayout()
        icons.setContentsMargins(0, 0, 0, 0)
        icons.setSpacing(1)

        if summary is None:
            metaText = '加载中…'
        elif not summary.get('games'):
            metaText = '最近没有对局'
        else:
            kda = summary.get('kda') or 0
            soloGames = summary.get('soloGames') or 0
            soloWins = summary.get('soloWins') or 0
            # 分隔符挤一点：'· 单双58%' 那种写法在 256 宽里会截掉最后的 '8%'；
            # 而且那个百分比是假的（别人的负场恒为 0），改成这 20 场里 420 的胜负
            metaText = f'KDA {kda:.1f}'

            if soloGames:
                metaText += f' · 单双{soloWins}胜{soloGames - soloWins}负'

        for champ in (summary or {}).get('champions') or []:
            icon = champ.get('icon') or ''

            if not icon:
                continue

            iconWidget = RoundIcon(icon, 16, borderWidth=0)

            if champ.get('name'):
                rate = champ.get('wins', 0) * 100 // max(1, champ.get('games', 0))
                iconWidget.setToolTip(
                    f"{champ['name']} · {champ.get('games', 0)} 场 {rate}%")

            icons.addWidget(iconWidget)

        # 这里不能再 addStretch：图标那边一撑开，右边这串 KDA 就被压成「KD…」。
        # 留白交给 meta 自己的 stretch
        meta = _ElideLabel(metaText, self)
        # 右对齐交给 label 自己：addWidget 里带对齐标志的话，布局不会把多余宽度
        # 给它，160px 的文字会被塞进一半的宽度里截掉「58%」
        meta.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        bottom.addLayout(icons)
        bottom.addWidget(meta, 1)

        layout.addLayout(top)
        layout.addLayout(bottom)

        # 底部那行是**次要**信息（这 20 场的 KDA 与单双战绩），不是弱化信息：
        # 设计稿 `.fc-kda` 给的是 `--text-secondary`。原来和上面那个 `#编号`
        # 同色同字号（都是弱化档 10px），一行卡里出现两个"第三级"，读上去分不清
        # 哪个是名字的一部分、哪个是数据。
        self.__labels = [(name, 'text', 12, True),
                         (tag, 'textMuted', 10, False),
                         (meta, 'textSub', 10, False)]
        self.__streakLabel = (streak, streakTone)
        self.__applyStyle()

        theme.register(self)

    def applyTheme(self):
        self.__applyStyle()

    def __applyStyle(self, *_):
        # 底色用 `bgCard` 而不是 `bg1`(`bgSidebar`)：
        # 卡片是**浮在窗口底上**的，两套主题里都得比窗口亮一档。原来取
        # bgSidebar 在深色下刚好比窗口亮（#16181B > #0F1012）、在浅色下却比
        # 窗口**暗**（#E9EBEE < #F1F2F4）—— 同一个控件在两套主题里一浮一沉，
        # 浅色下那 20 张卡看着像被禁用。设计稿 `.fav-card` 写的是 `--bg-card`。
        #
        # 描边改成**用卡片底色描**而不是删掉那条 `border`：删一行 CSS 会让
        # contentsRect 变大 1px，里面所有文字整体位移（B4a 在玩家卡上量过：
        # 8053px 差异里 6880px 是重排，只有 1173px 是真描边）。设计稿 `.fav-card`
        # 本来就没有描边，把颜色换成底色既得到"无描边"，又不动盒模型。
        self.setStyleSheet(
            f"QFrame#favoriteCard {{ background: {color('bgCard')};"
            f"  border: 1px solid {color('bgCard')};"
            f"  border-radius: 12px; }}"
            f"QFrame#favoriteCard:hover {{ border-color: {color('brand')}; }}")

        for label, tone, size, bold in self.__labels:
            label.setStyleSheet(
                f"color: {color(tone)}; " + font(size, bold=bold))

        label, tone = self.__streakLabel
        label.setStyleSheet(f"color: {color(tone)}; " + mono(9, bold=True))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.puuid:
            self.opened.emit(self.puuid)
        elif e.button() == Qt.RightButton:
            self.__showMenu(e)
        super().mouseReleaseEvent(e)

    def __showMenu(self, e):
        menu = QMenu(self)
        action = menu.addAction('取消关注')
        action.triggered.connect(lambda: self.removed.emit(self.puuid))
        menu.exec_(e.globalPos())


class FavoritePanel(QWidget):
    """战绩查询页右侧的关注侧栏：没人时只留一句引导"""

    openCareer = pyqtSignal(str)

    TTL = 180
    PREFETCH = 3

    # 侧栏定宽：跟着窗口伸缩的话，窗口一宽名字就飘到屏幕中间，不像列表了。
    # 256 是「卡片里那串 KDA · 单双战绩」不用省略就能放下的最小值，再窄就得
    # 截掉战绩（实测 240 宽下 card 内宽 206，图标 56 + 文字 160 已经放不下）
    WIDTH = 256

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('favoritePanel')
        self.setFixedWidth(self.WIDTH)

        self.__cache = {}
        self.__token = 0
        self.__cards = []

        self.__title = QLabel('我的关注', self)
        self.__count = QLabel('', self)
        self.refreshButton = QPushButton('刷新', self)
        self.refreshButton.setFixedHeight(22)
        self.refreshButton.setCursor(Qt.PointingHandCursor)
        self.refreshButton.clicked.connect(lambda: self.reload(force=True))

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self.__title)
        head.addWidget(self.__count)
        head.addStretch(1)
        head.addWidget(self.refreshButton)

        # 空态：没人时这一块整块顶上来居中，而不是贴一条「还没有关注的人」
        # 然后下面空一大片。`hint` 这个名字保留（外部测试与样式都按它取），
        # 只是从「一行 QLabel」换成了统一的三态控件。
        self.hint = EmptyState(
            '还没有关注的人',
            '在任意生涯页点「关注」，这里就能看到他的近况',
            height=0, parent=self)
        self.hint.setObjectName('favoritePanelEmpty')

        # 竖向列表的容器：宽高都由 QScrollArea 分配（widgetResizable），
        # 自己 adjustSize 那条路走不通 —— 里面全是定高卡片，撑不出一个宽度来。
        # 这里保留裸 QScrollArea 是有意的：它会把竖向滚动条的宽度从视口里扣掉，
        # 卡片不会被滚动条盖住（换成 qfluentwidgets 的 SmoothScrollArea 是浮层
        # 滚动条，256 宽的侧栏里会压到最右边的「连败 3」徽标）。
        # 它的外观由 components.qss 里 `QScrollArea#favoritesScroll` 那段统一成令牌色。
        self.body = QWidget()
        self.bodyLayout = QVBoxLayout(self.body)
        self.bodyLayout.setContentsMargins(0, 0, 0, 0)
        self.bodyLayout.setSpacing(6)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName('favoritesScroll')
        # 这一行就是上一版空白的根因：widgetResizable(False) 时没人给 body 定尺寸，
        # body 停在 0×0，父级 0 宽高把卡片全裁掉了
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        self.scroll.viewport().setStyleSheet('background: transparent;')

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)
        root.addLayout(head)
        # 给 stretch=1：空态时它吃掉整块高度、文字居中；有人时它被隐藏，
        # 空间全给下面那个 scroll
        root.addWidget(self.hint, 1)
        # 不给高度：面板在布局里被拉到和对局视图同高，scroll 吃掉剩下的
        root.addWidget(self.scroll, 1)

        self.__applyStyle()
        theme.register(self)

        signalBus.favoritesChanged.connect(lambda: self.reload(force=False))

        self.reload()

    # ------------------------------------------------------------------ 样式
    def applyTheme(self):
        self.__applyStyle()

        for card in self.__cards:
            card.applyTheme()

    def __applyStyle(self, *_):
        self.__title.setStyleSheet(f"color: {color('text')}; " + font(12, bold=True))
        self.__count.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        # 空态的文字颜色由 components.qss 的 #stateTitle / #stateHint 管
        # （qss 按主题分目录，切主题由库统一重刷），这里不能再拼字符串覆盖
        self.refreshButton.setStyleSheet(
            f"QPushButton {{ color: {color('textMuted')}; background: transparent;"
            f"  border: 1px solid {color('lineStrong')}; padding: 0 8px;"
            f"  {font(10)} }}"
            f"QPushButton:hover {{ color: {color('brand')};"
            f"  border-color: {color('brand')}; }}")

    # ------------------------------------------------------------------ 数据
    def reload(self, force: bool = False):
        """重新读名单并补齐过期数据（`force` 忽略缓存）"""
        self.refreshButton.setEnabled(False)
        coro = self.__loadAll(force)

        try:
            asyncio.create_task(coro)
        except RuntimeError:
            # 没有事件循环（测试 / 退出途中）就只按缓存画
            coro.close()
            self.__rebuild(favorites.load())
            self.refreshButton.setEnabled(True)

    async def __loadAll(self, force: bool):
        self.__token += 1
        token = self.__token

        entries = favorites.load()
        self.__rebuild(entries)

        if not entries:
            self.refreshButton.setEnabled(True)
            return

        semaphore = asyncio.Semaphore(self.PREFETCH)

        async def one(entry):
            async with semaphore:
                return await self.__fetch(entry, force)

        results = await asyncio.gather(
            *(one(entry) for entry in entries), return_exceptions=True)

        if token != self.__token:
            return

        for entry, result in zip(entries, results):
            if isinstance(result, Exception):
                logger.warning(
                    f"关注对象拉取失败 {entry.get('name')}: {result}", TAG)

        self.__rebuild(entries)
        self.refreshButton.setEnabled(True)

    async def __fetch(self, entry: dict, force: bool):
        puuid = entry['puuid']
        cached = self.__cache.get(puuid)

        if cached and not force and time.time() - cached[0] < self.TTL:
            return cached[1]

        rawGames = []
        rankInfo = None

        try:
            data = await connector.getSummonerGamesByPuuid(puuid, 0, 19)
            rawGames = (data or {}).get('games') or []
        except Exception as e:
            logger.warning(f'关注对象战绩拉取失败: {e}', TAG)

        try:
            rankInfo = await connector.getRankedStatsByPuuid(puuid)
        except Exception as e:
            logger.warning(f'关注对象段位拉取失败: {e}', TAG)

        summary = summarize(rawGames, rankInfo)

        for champ in summary['champions']:
            try:
                champ['icon'] = await connector.getChampionIcon(champ['id'])
            except Exception:
                champ['icon'] = ''

        self.__cache[puuid] = (time.time(), summary)
        return summary

    # ------------------------------------------------------------------ 渲染
    def __rebuild(self, entries):
        while self.bodyLayout.count():
            item = self.bodyLayout.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        self.__cards = []
        entries = entries or []

        hasAny = bool(entries)
        self.hint.setVisible(not hasAny)
        self.scroll.setVisible(hasAny)
        self.__count.setText(f'{len(entries)} 人' if entries else '')

        if not hasAny:
            return

        for entry in entries:
            cached = self.__cache.get(entry['puuid'])
            summary = cached[1] if cached else None
            card = _FavoriteCard(entry, summary, self.body)
            card.opened.connect(self.openCareer)
            card.removed.connect(self.__onRemove)
            self.bodyLayout.addWidget(card)
            self.__cards.append(card)

        # 人少时让卡片贴顶，不要被拉成几张大卡
        self.bodyLayout.addStretch(1)

    def __onRemove(self, puuid: str):
        favorites.remove(puuid)
        self.__cache.pop(puuid, None)
        signalBus.favoritesChanged.emit()
