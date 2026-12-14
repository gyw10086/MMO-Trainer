# coding:utf-8
"""生涯页

设计稿 S8/S9。旧版的问题：
  1. 段位是 2 行 × 9 列的表格 —— 9 列里有 4 列是同一段位的时间切片
     （当前 / 最高 / 上季 / LP），横着扫完才拼出「他什么水平」；
  2. 逐场是 86px 的三行卡片，一屏只能看 6 场；
  3. 头像名字被两侧 Expanding 顶到正中，视线起点每次都在跳；
  4. 最近队友要点「按钮 → 浮层」才知道里面有什么。

这一版：
  身份条左对齐 → 两张段位卡（官方色）+ 近况带 → 逐场 38px 行 + 五段筛选 + 分页
  → 右栏常驻「常用英雄 / 最近队友」。
"""
import asyncio

import pyperclip
from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QVBoxLayout, QWidget)
from qasync import asyncSlot

from app.common.config import cfg
from app.common.logger import logger
from app.common.motion import HoverFade
from app.common.design_tokens import color, font, mono, withAlpha
from app.common.icons import Icon
from app.common.qfluentwidgets import (Action, IndeterminateProgressRing, RoundMenu,
                                       ToolButton, InfoBar, InfoBarPosition)
from app.common import theme
from app.common import favorites
from app.common.signals import signalBus
from app.common.style_sheet import StyleSheet
from app.components.career_row import LP_W as CAREER_LP_W, CareerRow
from app.components.layout_util import clearLayout
from app.components.pager import Pager
from app.components.page_head import PageHead
from app.components.panel import Panel
from app.view.dialogs.champions import ChampionPoolDialog
from app.view.dialogs.teammates import TeammatesDialog
from app.components.rank_card import RankCard
from app.components.segment import SegmentControl
from app.components.seraphine_interface import SeraphineInterface
from app.components.states import EmptyState, LoadingState
from app.lol.connector import connector
from app.lol.lp_tracker import lpTracker
from app.lol.queue_filter import expandQueues
from app.lol.tools import (getRecentChampions, getRecentTeammates,
                           parseDetailRankInfo, parseGameRows,
                           parseSummonerData)

TAG = 'Career'


class NameLabel(QLabel):
    def text(self) -> str:
        return super().text().replace("🔒", '')


class TagLineLabel(QLabel):
    def text(self) -> str:
        return super().text().replace(" ", '')


class ResultStrip(QWidget):
    """近 N 场胜负序列：一条轨道里一段一场，从左到右由旧到新

    设计经过：设计稿 `.form-seq .q` 是 11x24 的半透明竖条 + 同色细描边，
    照着画出来在真机上偏脏 —— 深色底上 50% 的绿/红糊成两块暗色砖，一排列
    看着像「栅栏」，和卡里其它元素（12px 圆角胶囊、2px 色条、细进度条）也
    不是一个语汇。

    现在的画法：整条装进一个 `chipBg` 圆角轨道（跟左栏胶囊一个底），里面
    每场一段 14x16 的圆角小块；**赢满色、输降到 40% 不透明度**，让「哪几场
    赢了」先跳出来，输的只作背景信息。悬停某一段给这一场的英雄 / KDA。

    格数：至少 20 格（没打的留空槽），数据超过 20 场时跟着长 —— 宽度按实际
    场次算会让右侧随数据长短伸缩，翻页 / 换人时整条都在跳。
    """

    CELL_W = 14
    CELL_H = 16
    GAP = 3
    PAD = 5
    MIN_CELLS = 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self.__items = []
        self.__hover = -1
        self.setFixedHeight(self.CELL_H + self.PAD * 2)
        self.setMouseTracking(True)
        self.__fitWidth()

    # ---------- 尺寸 ----------

    def __cells(self) -> int:
        return max(self.MIN_CELLS, len(self.__items))

    def __fitWidth(self):
        width = self.__cells() * (self.CELL_W + self.GAP) - self.GAP
        self.setFixedWidth(width + self.PAD * 2)

    def widthForCells(self, cells: int) -> int:
        """给表头对位用：N 格时这条带有多宽"""
        return cells * (self.CELL_W + self.GAP) - self.GAP + self.PAD * 2

    # ---------- 数据 ----------

    def setResults(self, results):
        """`results` 可以是 bool（胜/负）、None（重开/没打），
        也可以是 `{'win': bool, 'champion': str, 'kda': str}`，
        带字典时悬停会显示这一场的细节
        """
        self.__items = [self.__normalize(item) for item in (results or [])]
        self.__hover = -1
        self.__fitWidth()
        self.update()

    @staticmethod
    def __normalize(item):
        if isinstance(item, dict):
            if item.get('remake'):
                return None

            return {
                'win': bool(item.get('win')),
                'champion': item.get('champion') or '',
                'kda': item.get('kda') or '',
            }

        if item is None:
            return None

        return {'win': bool(item), 'champion': '', 'kda': ''}

    # ---------- 交互 ----------

    def __indexAt(self, x: int) -> int:
        unit = self.CELL_W + self.GAP
        index = int((x - self.PAD) // unit)

        if index < 0 or index >= self.__cells():
            return -1

        # 落在缝里不算
        if (x - self.PAD) - index * unit > self.CELL_W:
            return -1

        return index

    def mouseMoveEvent(self, event):
        index = self.__indexAt(event.x())

        if index != self.__hover:
            self.__hover = index
            self.update()

        item = self.__items[index] if 0 <= index < len(self.__items) else None

        if item is None:
            self.setToolTip('')
        else:
            parts = [f'第 {index + 1} 场 · {"胜" if item["win"] else "负"}']

            if item['champion']:
                parts.append(item['champion'])

            if item['kda']:
                parts.append(item['kda'])

            self.setToolTip('  '.join(parts))

        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.__hover = -1
        self.setToolTip('')
        self.update()
        super().leaveEvent(event)

    # ---------- 绘制 ----------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        # 轨道：比卡片底再暗一档的内凹槽，像 iOS 的分段控件。
        # 用 bg1（深 #16181B / 浅 #E9EBEE）而不是半透明白：浅色下也要看得见槽。
        painter.setBrush(QColor(color('bg1')))
        painter.drawRoundedRect(0, 0, self.width(), self.height(),
                                self.PAD + 3, self.PAD + 3)

        winColor = QColor(color('win'))
        loseColor = QColor(withAlpha(color('red'), 0x99))
        emptyColor = QColor(withAlpha(color('border'), 0xCC))

        for index, item in enumerate(self.__items):
            x = self.PAD + index * (self.CELL_W + self.GAP)
            y = self.PAD

            if item is None:
                painter.setBrush(emptyColor)
            else:
                painter.setBrush(winColor if item['win'] else loseColor)

            painter.drawRoundedRect(x, y, self.CELL_W, self.CELL_H, 3, 3)

        # 悬停的那一段压一层白，别改字号也别加描边：缩放会带起整条重排
        if 0 <= self.__hover < len(self.__items) and self.__items[self.__hover] is not None:
            x = self.PAD + self.__hover * (self.CELL_W + self.GAP)
            painter.setBrush(QColor(withAlpha(color('text'), 0x33)))
            painter.drawRoundedRect(x, self.PAD, self.CELL_W, self.CELL_H, 3, 3)

        painter.end()


class _Stat(QWidget):
    """近况带的一格：大数字 + 标签"""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.value = QLabel('--', self)
        self.value.setStyleSheet(mono(14, bold=True))
        self.label = QLabel(label, self)
        self.__tone = ''
        self.__applyStyle()
        theme.register(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.value)
        layout.addWidget(self.label)

    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调"""
        self.__applyStyle()

    def __applyStyle(self, *_):
        # 颜色是拼进 qss 的，换主题要重拼一次，否则浅色下标签是淡灰、数字是近白
        self.label.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
        self.value.setStyleSheet(
            f"color: {self.__tone or color('text')}; " + mono(14, bold=True))

    def setHint(self, text: str):
        """改标签文案

        场次是变化的（默认 20 场，配置可改），写死在构造时就会出现
        「2 胜 18 负」配「近 10 场」这种自相矛盾的显示。
        """
        self.label.setText(text)

    def setValue(self, text, tone=''):
        self.__tone = tone
        self.value.setText(text)
        self.value.setStyleSheet(
            f"color: {tone or color('text')}; " + mono(14, bold=True))


class CareerAvatar(QFrame):
    """身份条头像：58×58 方框 + 右下角等级徽章（设计稿 .id-avatar / .lv）

    原来用的是 RoundLevelAvatar —— 那个控件是按「圆形头像 + 外圈经验进度」
    设计的：直径默认 100，塞进 72 高的身份条直接上下裁掉；改成 58 之后，
    它自己又留了 30% 给进度环，头像圆只剩 40px，等级数字还压在圆底外面
    （被身份条裁一半）。设计稿要的是方角头像 + 独立小徽章，重画一个。
    """

    SIZE = 58

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('careerAvatar')
        self.setFixedSize(self.SIZE, self.SIZE)

        self.image = QLabel(self)
        self.image.setGeometry(1, 1, self.SIZE - 2, self.SIZE - 2)
        self.image.setScaledContents(True)
        self.image.setStyleSheet('background: transparent;')

        self.badge = QLabel('', self)
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedHeight(16)
        self.badge.setMinimumWidth(28)
        # 9px 小字：浅色下 brand(#007AFF) 只有 3.59，走墨色档；边框是图形，
        # 跟着文字一起用墨色也够 3:1，不单拆一个色
        self.badge.setStyleSheet(
            f"color: {color('accentInk')}; background: {color('bg0')};"
            f" border: 1px solid {color('lineStrong')}; " + mono(9))
        self.badge.hide()

    def updateIcon(self, icon, xpSinceLastLevel=None, xpUntilNextLevel=None,
                   text=''):
        pix = QPixmap(icon or '')

        if not pix.isNull():
            self.image.setPixmap(pix)

        text = str(text or '').strip()
        self.badge.setText(text)

        if not text or text == 'None':
            self.badge.hide()
            return

        self.badge.adjustSize()
        width = max(28, self.badge.width())
        self.badge.resize(width, 16)
        self.badge.move(self.SIZE - width - 1, self.SIZE - 17)
        self.badge.show()


class _PrimaryCard(QFrame):
    """无标题的 `.panel.primary`：抬一档底色 + 更强描边

    身份条是生涯页「这屏最重要的一块」，但用 Panel 会多出 30px 标题行，
    所以单独写一个没有标题行的版本。

    B2：原本左上/右下还画两个 9px 的 L 形角标，跟着 Panel 一起删了 ——
    圆角化之后那两条直线会横在 12px 倒角上露出直角边。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty('primary', True)


class _ChampRow(QWidget):
    """常用英雄里的一行：整行可点，点了就按这个英雄筛逐场记录

    行本身只是个容器，没有焦点也不吃键盘；给手型光标 + 悬停渐变就够了。
    """
    clicked = pyqtSignal(str)

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.__name = name or ''
        self.setCursor(Qt.PointingHandCursor)
        self.hover = HoverFade(self, color_name='hover', radius=8)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.hover.paint()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.clicked.emit(self.__name)
        super().mouseReleaseEvent(e)


class CareerInterface(SeraphineInterface):

    # (标题, 宽度, 对齐) —— 与 CareerRow 的列一一对应
    COLUMNS = (
        ('英雄', 104, Qt.AlignLeft),
        ('分路', 34, Qt.AlignLeft),
        ('模式', 48, Qt.AlignLeft),
        # 胜点：本局加了 / 减了多少（`lp_tracker` 采集，查不到显示「—」）
        ('胜点', CAREER_LP_W, Qt.AlignRight),
        ('KDA', 78, Qt.AlignRight),
        ('补刀', 44, Qt.AlignRight),
        ('伤害', 48, Qt.AlignRight),
        ('评分', 36, Qt.AlignRight),
        ('时长', 42, Qt.AlignRight),
        ('时间', 50, Qt.AlignRight),
    )
    gameInfoBarClicked = pyqtSignal(str)
    iconLevelExpChanged = pyqtSignal(dict)

    GAMES_PER_PAGE = 9
    MODES = [('全部', None), ('单双', (420,)), ('灵活', (440,)),
             ('大乱斗', (450,))]

    #: 根布局的下边距（`root.setContentsMargins(14, 12, 14, 12)` 的最后一个）。
    #: 算"还能用多高"时要从视口高度里扣掉它。
    BOTTOM_MARGIN = 12

    # 「胜点」表头的 tooltip：说清楚为什么有「—」，别让人以为功能坏了
    LP_HEADER_TIP = '只记录开启工具后打完的排位对局，更早的对局显示「—」'

    def __init__(self, parent=None):
        super().__init__(parent)

        self.loginSummonerPuuid = None
        self.puuid = None
        self.showTagLine = False
        self.games = {}
        self.rankInfo = None
        self.champions = []
        # 身份条副行里要显示等级，repaintInterface 里填
        self.__level = None
        self.allGames = []
        self.filtered = []
        # 当前「模式」下真正展示的那批对局：全部 = allGames，单双 / 灵活 /
        # 大乱斗 = 单独按队列拉回来的 20 场（见 __loadModeGames）
        self.currentGames = []
        self.recentTeammatesInfo = None
        self.loadGamesTask = None
        self.w = None
        self.__compact = False
        self.__rows = []
        # 右栏两块各自能放几行，由 __applyResponsive 按可用高度算
        self.__champRows = 5
        self.__teamRows = 5
        # 从「常用英雄」全部弹窗点进来的筛选；None = 不筛
        self.__champFilter = None
        # 切到还没缓存的模式时的加载态（列表区显示 LoadingState，不是空态）
        self.__gamesLoading = False
        self.__gamesLoadingTitle = '对局'
        # 最近队友是另一次异步统计：结果没回来前显示「正在统计」，不是「没有队友」
        self.__teamLoading = True
        # 各队列的 20 场缓存：切回来不用重新拉。0 号（全部）走 allGames
        self.__modeCache = {}
        # 趟号：连点单双 / 灵活时，只有最后一趟的结果能落地
        self.__modeToken = 0
        # 「全部」的常用英雄由 parseSummonerData 算好，切模式时按队列重算
        self.__allChampions = []

        self.view = QWidget()
        self.view.setObjectName('careerView')
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setViewportMargins(0, 0, 4, 0)

        self.progressRing = IndeterminateProgressRing(self)
        self.progressRing.setFixedSize(40, 40)

        self.__initWidget()
        self.__initLayout()
        self.__connectSignalToSlot()

        StyleSheet.CAREER_INTERFACE.apply(self)
        self.setLoadingPageEnabled(True)

    # ------------------------------------------------------------------ 构建
    def __initWidget(self):
        self.icon = CareerAvatar(self)
        self.icon.updateIcon('app/resource/images/champion-0.png')

        self.name = NameLabel('连接中…')
        self.name.setObjectName('careerName')
        self.tagLineLabel = TagLineLabel()
        self.tagLineLabel.setVisible(False)

        self.copyButton = ToolButton(Icon.COPY)
        self.copyButton.setFixedSize(22, 22)
        self.copyButton.setEnabled(False)
        self.copyButton.setToolTip('复制召唤师名')

        self.backToMeButton = QPushButton('回到我自己')
        self.refreshButton = QPushButton('刷新')
        self.searchButton = QPushButton('查战绩')
        # 关注 / 取消关注：名单在战绩查询页顶部展示近况
        self.followButton = QPushButton('关注')
        self.followButton.setToolTip('加入「我的关注」，在战绩查询页一眼看到他的近况')
        # 自己的生涯不显示；等 repaintInterface 拿到 puuid 再决定
        self.followButton.setVisible(False)

        for btn in (self.backToMeButton, self.refreshButton,
                    self.searchButton, self.followButton):
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)

        # 刷新按钮上要轮流显示「刷新中 / +2 场 / 无新对局」，
        # 宽度必须固定，否则每次改文案 header 都会抖一下
        self.refreshButton.setFixedWidth(66)

        self.backToMeButton.setEnabled(False)
        self.__applyButtonStyle()
        # 按钮颜色是拼进 qss 的, 换主题要重拼; 统一由 theme 回调, 不再各自 connect
        theme.register(self)

        self.modeSegment = SegmentControl(self.MODES)
        self.modeSegment.changed.connect(self.__onModeChanged)

        # 从「常用英雄」全部弹窗点进来后的筛选提示，点一下清除
        self.champChip = QPushButton('')
        self.champChip.setFixedHeight(22)
        self.champChip.setCursor(Qt.PointingHandCursor)
        self.champChip.setVisible(False)
        self.champChip.setStyleSheet(
            # 10px 小字 → 墨色档（浅色下 brand 在 brandSoft 上只有 3.6 左右）
            f"QPushButton {{ color: {color('accentInk')};"
            f" background: {color('brandSoft')};"
            f"  border: 1px solid {color('accentInk')}; padding: 0 8px;"
            f"  {font(10)} }}"
            f"QPushButton:hover {{ color: {color('red')}; border-color: {color('red')}; }}")
        self.champChip.setToolTip('点一下清除英雄筛选')
        self.champChip.clicked.connect(self.__clearChampFilter)

        self.pager = Pager(self.GAMES_PER_PAGE, '场')
        self.pager.pageChanged.connect(lambda _: self.__renderGames())

        # 设计稿 S8 页头：总览 › 生涯 [本人] .......... 数据来自客户端本地缓存
        self.pageHead = PageHead(
            self.tr('生涯'), crumbs=(self.tr('总览'),), sec='', parent=self)
        self.pageHead.crumbClicked.connect(self.__onCrumb)

        self.headHint = QLabel(self.tr('数据来自客户端本地缓存'))
        self.headHint.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        self.pageHead.addAction(self.headHint)

    def __initLayout(self):
        root = QVBoxLayout(self.view)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        root.addWidget(self.pageHead)
        root.addWidget(self.__buildIdentity())
        root.addWidget(self.__buildRankRow())
        root.addWidget(self.__buildRecent())
        root.addLayout(self.__buildMain(), 1)

        # 「最近队友」是另一次异步统计：先把加载态摆上，否则这块在数据回来前
        # 是一片空白（看着像面板没加载出来）
        self.__renderTeammates()

    def __buildIdentity(self) -> QWidget:
        bar = _PrimaryCard()
        bar.setObjectName('careerIdentity')
        # 58 头像 + 上下 11 内边距 = 80，与设计稿 .idcard 一致
        bar.setFixedHeight(80)

        nameBox = QVBoxLayout()
        nameBox.setContentsMargins(0, 0, 0, 0)
        nameBox.setSpacing(2)

        nameRow = QHBoxLayout()
        nameRow.setContentsMargins(0, 0, 0, 0)
        nameRow.setSpacing(6)
        self.name.setStyleSheet(font(20, bold=True))
        nameRow.addWidget(self.name)
        nameRow.addWidget(self.tagLineLabel)
        nameRow.addWidget(self.copyButton)
        nameRow.addStretch(1)

        self.identitySub = QLabel('--')
        self.identitySub.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        nameBox.addLayout(nameRow)
        nameBox.addWidget(self.identitySub)
        nameBox.addStretch(1)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(14)
        layout.addWidget(self.icon)
        layout.addLayout(nameBox, 1)
        layout.addWidget(self.followButton)
        layout.addWidget(self.backToMeButton)
        layout.addWidget(self.refreshButton)
        layout.addWidget(self.searchButton)
        return bar

    def __buildRankRow(self) -> QWidget:
        """段位区：满宽两列，一段一卡（设计稿 .rank-grid）

        原来和近况带挤在同一行（5 : 6），卡片只剩一半宽度，meta 行被压到
        换行；改成满宽两列后，卡里那行「模式 · 场次 · 胜率 · 胜负 · 最高 ·
        上季」才放得下。
        """
        box = QWidget()
        # 96 是「内容刚好 + 一点余量」: 再高卡片中间就会出现一条空带
        box.setFixedHeight(96)

        self.soloCard = RankCard()
        self.flexCard = RankCard()

        cards = QHBoxLayout(box)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(8)
        cards.addWidget(self.soloCard, 1)
        cards.addWidget(self.flexCard, 1)
        return box

    def __buildRecent(self) -> QWidget:
        """近况带：五个指标 + 最近 20 场胜负序列，单独一整行"""
        # 标签在 __renderSummary 里按实际场次改写，这里只是没数据时的占位
        self.statRecent = _Stat('近况')
        self.statWinRate = _Stat('胜率')
        self.statKda = _Stat('KDA')
        self.statDamage = _Stat('场均伤害')
        self.statScore = _Stat('场均评分')

        self.strip = ResultStrip()

        box = QFrame()
        box.setObjectName('careerRecent')
        box.setFixedHeight(52)

        layout = QHBoxLayout(box)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(18)

        for stat in (self.statRecent, self.statWinRate, self.statKda,
                     self.statDamage, self.statScore):
            layout.addWidget(stat)

        layout.addStretch(1)

        self.__stripLabel = QLabel('近 -- 场')
        theme.styled(self.__stripLabel,
                     lambda: f"color: {color('textMuted')}; " + font(10))
        layout.addWidget(self.__stripLabel, 0, Qt.AlignVCenter)
        layout.addWidget(self.strip, 0, Qt.AlignVCenter)
        return box

    def __buildMain(self) -> QHBoxLayout:
        self.gamesPanel = Panel('01', '逐场记录')
        self.gamesPanel.addAction(self.champChip)
        self.gamesPanel.addAction(self.modeSegment)

        self.rowHeader = QWidget()
        self.rowHeader.setObjectName('rowHeader')
        self.rowHeader.setFixedHeight(22)
        headLayout = QHBoxLayout(self.rowHeader)
        # 边距和列宽必须和 CareerRow 完全一致，否则表头会和内容错位
        headLayout.setContentsMargins(4, 0, 6, 0)
        headLayout.setSpacing(9)
        # 行首是 2px 色条 + 9 + 26px 头像 + 9，表头留空跳过这 46px
        headLayout.addSpacing(2 + 9 + 26 + 9)
        self.__colHeaders = {}
        for text, width, align in self.COLUMNS:
            label = QLabel(text)
            label.setStyleSheet(f"color: {color('textMuted')}; " + font(11))
            label.setFixedWidth(width)
            label.setAlignment(align | Qt.AlignVCenter)
            self.__colHeaders[text] = label
            headLayout.addWidget(label)
        headLayout.addStretch(1)
        headLayout.addSpacing(12)

        # 胜点列只对本人可见；这里先按初始状态摆好，换人时由 __syncLpColumn() 兜
        self.__syncLpColumn()

        self.gamesPanel.body.addWidget(self.rowHeader)

        self.gamesBox = QVBoxLayout()
        self.gamesBox.setContentsMargins(0, 0, 0, 0)
        self.gamesBox.setSpacing(0)
        self.gamesPanel.body.addLayout(self.gamesBox, 1)
        self.gamesPanel.body.addWidget(self.pager)
        self.gamesPanel.installEventFilter(self)

        self.champPanel = Panel('02', '常用英雄')
        self.champCount = QLabel('')
        self.champCount.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        self.champPanel.addAction(self.champCount)
        self.champPanel.addActionSpacing(6)
        self.__champMore = self.__moreButton(self.__openChampionPool)
        self.champPanel.addAction(self.__champMore)

        self.champBox = QVBoxLayout()
        self.champBox.setContentsMargins(0, 0, 0, 0)
        self.champBox.setSpacing(0)
        self.champPanel.body.addLayout(self.champBox, 1)
        self.champPanel.installEventFilter(self)

        self.teamPanel = Panel('03', '最近队友')
        self.teamCount = QLabel('')
        self.teamCount.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        self.teamPanel.addAction(self.teamCount)
        self.teamPanel.addActionSpacing(6)
        self.__teamMore = self.__moreButton(self.__openTeammates)
        self.teamPanel.addAction(self.__teamMore)

        self.teamBox = QVBoxLayout()
        self.teamBox.setContentsMargins(0, 0, 0, 0)
        self.teamBox.setSpacing(0)
        self.teamPanel.body.addLayout(self.teamBox, 1)
        self.teamPanel.installEventFilter(self)

        side = QVBoxLayout()
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        side.addWidget(self.champPanel, 1)
        side.addWidget(self.teamPanel, 1)

        main = QHBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(8)
        main.addWidget(self.gamesPanel, 62)
        main.addLayout(side, 38)
        return main

    def __connectSignalToSlot(self):
        self.backToMeButton.clicked.connect(self.__changeToCurrentSummoner)
        self.refreshButton.clicked.connect(self.refresh)
        self.searchButton.clicked.connect(
            lambda: signalBus.toSearchInterface.emit(self.getSummonerName()))
        self.copyButton.clicked.connect(
            lambda: pyperclip.copy(self.getSummonerName()))
        self.followButton.clicked.connect(self.__toggleFollow)

    def __onCrumb(self, name: str):
        """面包屑前级：总览 → 跳回总览页"""
        if name != self.tr('总览'):
            return

        window = self.window()
        target = getattr(window, 'overviewInterface', None)

        if target is not None and hasattr(window, 'switchTo'):
            window.switchTo(target)

    # ------------------------------------------------------------------ 状态
    def setLoadingPageEnabled(self, enable: bool):
        self.view.setVisible(not enable)
        self.progressRing.setVisible(enable)
        if enable:
            self.__centerRing()

    def __centerRing(self):
        self.progressRing.move(
            (self.viewport().width() - self.progressRing.width()) // 2,
            (self.viewport().height() - self.progressRing.height()) // 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.progressRing.isVisible():
            self.__centerRing()
        self.__applyResponsive()

    def __applyResponsive(self):
        w = self.viewport().width()
        h = self.viewport().height()
        if w < 200 or h < 200:
            return

        # 列是按设计稿定死的，窄了就按「伤害 → 时长 → 补刀/时间」的顺序收。
        # 胜点列（44px + 9px 间距）不参与收列，所以每一档的断点都要往后挪：
        # 实测行最小宽 全列 688 / 去伤害 631 / 再去时长 580 / 再去补刀时间 468，
        # 而面板宽 ≈ 0.6 × view 宽，据此把断点定在 1160 / 1065 / 980
        # （不挪的话 1280 窗口下游戏列表会被撑出横向滚动条）
        width = self.view.width()
        level = 0 if width >= 1160 else (1 if width >= 1065 else
                                         (2 if width >= 980 else 3))
        self.__compact = level
        for row in self.__rows:
            row.setCompact(level)

        for key, threshold in (('伤害', 1), ('时长', 2), ('补刀', 3), ('时间', 3)):
            label = self.__colHeaders.get(key)
            if label is not None:
                label.setVisible(level < threshold)

        self.pager.setCompact(w < 1000)

        self.__fitRows()

        self.__fitSideRows()

    def __availHeight(self, widget: QWidget) -> int:
        """`widget` 这一列在视口里还能用多高

        不能用 `widget.height()`：面板高度被自己的内容顶大之后就缩不回去
        （行多了面板最小高度变大 → 高度不降 → 算出来的行数不变），这是个
        棘轮。按"面板在视口里的位置"算，只依赖布局几何，不受内容反推。

        @param widget: 这一列的**第一个**元素（左列 gamesPanel / 右栏 champPanel）
        """
        top = widget.mapTo(self.viewport(), QPoint(0, 0)).y()
        bottom = self.viewport().height() - self.BOTTOM_MARGIN

        return max(0, bottom - top)

    def __fitSideRows(self):
        """右栏两块各放几行

        和 `__fitRows` 同一个坑：`champPanel.height()` 被内容顶大之后不会自己
        缩回去。所以只用**几何**：右栏这一列在视口里还剩多高，两块各取一半。
        `champPanel.y() == 0` 说明布局还没跑完（那时候位置是 0），直接不动 ——
        等面板自己的 Resize 事件把我们叫回来。

        为什么不能拿 `min(panel.height(), each)` 兜底：`panel.height()` 在早期
        一轮里还是"很多行"那个值，会把行数钉在 8~9，之后再也没人把它改回来。
        """
        if self.champPanel.y() <= 0:
            return

        each = (self.__availHeight(self.champPanel) - 8) // 2

        if each < 100:
            return

        champRows = max(3, min(9, (each - 39) // 38))
        teamRows = max(2, min(5, (each - 39) // 38))

        if champRows != self.__champRows:
            self.__champRows = champRows
            self.__renderChampions()

        if teamRows != self.__teamRows:
            self.__teamRows = teamRows
            self.__renderTeammates()

    def __fitRows(self):
        """每页行数按面板**能用的**高度算

        之前固定 12 行：881 高的窗口底部会空出 160px，看着像列表没加载完。
        面板高度是布局分配的，比窗口 resize 晚一帧，所以除了 resize 还要听
        面板自己的 QEvent.Resize，否则第一次会按默认 480 算出个偏小的值。

        坑（B5-3）：拿 `panelH` 单独当输入会**形成棘轮** —— 面板高度被自己
        的内容顶大之后就缩不回去，算出来的行数永远是"刚才那么多"。右栏塞满
        5+5 行时 1280×720 就装不下，整页溢出 50px 出滚动条。所以取
        `min(panelH, 可用高度)`：900 / 1080 下两者相等、行为不变，只在面板
        被内容顶大时才真的往下收。
        """
        panelH = self.gamesPanel.height()
        if panelH < 200:
            return

        avail = self.__availHeight(self.gamesPanel)
        # 面板高 - 标题 31 - 表头 22 - 分页条 25 - 余量 6
        rows = max(5, min(18, (min(panelH, avail) - 84) // CareerRow.HEIGHT))
        if rows != self.pager.perPage():
            self.pager.setPerPage(rows)
            self.__renderGames()

    def eventFilter(self, obj, event):
        # 左列听 gamesPanel，右栏听两块 —— 它们的最小高度都取决于"现在放了几行"，
        # 所以必须在自己被布局改过尺寸之后再算一次，否则永远停在第一轮的估算上。
        if event.type() == QEvent.Resize:
            if obj is getattr(self, 'gamesPanel', None):
                self.__fitRows()
            elif obj is getattr(self, 'champPanel', None) or                     obj is getattr(self, 'teamPanel', None):
                self.__fitSideRows()

        return super().eventFilter(obj, event)

    # ------------------------------------------------------------------ 数据
    def setLoginSummonerPuuid(self, puuid):
        self.loginSummonerPuuid = puuid
        # 登录账号变了 =「是不是本人」的判定变了，胜点列要跟着变
        self.__syncLpColumn()

    def __syncLpColumn(self):
        """「胜点」列只对本人显示（表头 + 行内单元格一起）

        胜点靠 `lp_tracker` 采集**本机登录账号**打完的排位，别人的对局永远
        采不到 —— 看好友的生涯时那一列必然全是「—」，纯噪音。整列不出现比
        铺一列破折号干净。

        同样的道理也适用于「本人但一局都还没采到」：`lpTracker.hasRecords()`
        为假时整列一起收起，等第一局排位打完（entries 非空）再自动出现。

        隐藏的 QLabel 会被 QLayout 跳过、不占宽度，所以藏掉表头之后每一列的
        x 仍然和行内单元格逐列对齐，不需要重算列宽。
        """
        header = self.__colHeaders.get('胜点')

        if header is None:
            return

        # 两个条件：看的是本人（别人的对局采不到），而且真的采集到过数据。
        # 刚装上新版 / 换号后 entries 是空的，铺一列「—」只会让人以为坏了
        visible = bool(self.isLoginSummoner()) and lpTracker.hasRecords()
        header.setVisible(visible)
        header.setToolTip(self.LP_HEADER_TIP if visible else '')

    def getSummonerName(self) -> str:
        """带 `#编号` 的完整名字

        只给名字的话，战绩查询那边按名字搜会查不到 —— 同一大区重名的人很多，
        LCU 的按名查询需要 `名字#编号` 才能定位到具体这个号。
        """
        name = self.name.text()
        tag = ''

        if self.showTagLine:
            tag = self.tagLineLabel.text().lstrip('#').strip()

        return f'{name}#{tag}' if tag else name

    def isLoginSummoner(self):
        return self.loginSummonerPuuid == self.puuid

    async def updateNameIconExp(self, info):
        if not self.isLoginSummoner():
            return

        name = info.get('gameName') or info['displayName']
        name = name if info['privacy'] == 'PUBLIC' else f'{name}🔒'
        icon = await connector.getProfileIcon(info['profileIconId'])

        self.name.setText(name)
        level = info['summonerLevel']
        levelStr = str(level) if level != -1 else 'None'
        self.icon.updateIcon(icon, info['xpSinceLastLevel'],
                             info['xpUntilNextLevel'], levelStr)

    @asyncSlot()
    async def __changeToCurrentSummoner(self):
        self.setLoadingPageEnabled(True)
        summoner = await connector.getCurrentSummoner()
        await self.updateInterface(summoner=summoner)
        self.setLoadingPageEnabled(False)

    @asyncSlot()
    async def refresh(self):
        """重新拉一次当前这个人的战绩

        以前点完按钮什么都不变：拉到了、没拉到、报错了，用户都看不出来 ——
        表现就是「点了没反应」。现在三种结果都写在按钮上。

        对局刚结束时 LCU 那边的历史可能还没写全（新场次的 `gameId` 是 0），
        这种情况会显示「无新对局」，隔几秒再点一次就有了。
        """
        if not self.puuid:
            return

        index = self.modeSegment.index()
        before = {g.get('gameId') for g in self.allGames}
        self.__setRefreshState('busy')

        try:
            await self.updateInterface(puuid=self.puuid)
            # updateInterface 已经按当前选中的模式重画过了。这里只在索引被
            # 别处改过时补一次 —— 无条件 setIndex 会再触发一遍 __onModeChanged，
            # 同一个队列白白多拉一次 SGP
            if self.modeSegment.index() != index:
                self.modeSegment.setIndex(index)
        except Exception as e:
            logger.error(f'刷新生涯失败: {e}', TAG)
            self.setLoadingPageEnabled(False)
            self.__setRefreshState('fail')
            return

        added = len({g.get('gameId') for g in self.allGames} - before)
        self.__setRefreshState('done' if added else 'same', added)

    def __setRefreshState(self, state: str, count: int = 0):
        labels = {'busy': '刷新中', 'done': f'+{count} 场',
                  'same': '无新对局', 'fail': '刷新失败'}

        self.refreshButton.setText(labels.get(state, '刷新'))
        self.refreshButton.setEnabled(state != 'busy')

        if state != 'busy':
            QTimer.singleShot(1600, self.__resetRefreshState)

    def __resetRefreshState(self):
        self.refreshButton.setText('刷新')
        self.refreshButton.setEnabled(True)

    async def updateInterface(self, puuid=None, summoner=None):
        """通过 `puuid` 或 `summoner` 更新界面"""
        assert summoner or puuid

        self.setLoadingPageEnabled(True)
        self.recentTeammatesInfo = None
        self.__teamLoading = True

        # 任何一步抛异常都要把 loading 页收掉：卡在转圈上比报错更像"点了没反应"；
        # 同时弹一条提示 —— 静默变空白比报错更难查（用户只会说「数据全没了」）
        try:
            if summoner is None:
                summoner = await connector.getSummonerByPuuid(puuid)

            if 'errorCode' in summoner:
                return

            self.loadGamesTask = asyncio.create_task(
                self.__loadAllGames(summoner['puuid']))
            rankTask = asyncio.create_task(
                connector.getRankedStatsByPuuid(summoner['puuid']))

            info = await parseSummonerData(summoner, rankTask,
                                           self.loadGamesTask)
            await self.repaintInterface(info)
        except Exception as e:
            logger.exception('加载生涯失败', e, TAG)
            self.__showLoadError(e)
            raise
        finally:
            self.setLoadingPageEnabled(False)

    async def __loadAllGames(self, puuid):
        """「全部」页签：最近 N 场，**不限队列**

        以前直接调 `connector.getSummonerGamesByPuuid()`（LCU matchlist）。
        那个接口读客户端本地缓存，刚启动 / 刚换号时历史没同步完，实测只回
        最新 6 场 —— 界面上就是「共 6 场」，用户实际近 20 场，而且另外三个
        页签（单双 / 灵活 / 大乱斗）照样是 20 场，看着像数据丢了。

        现在和那三个页签同源：都走 SGP（`connector.getRecentGames()`，
        SGP 拿不到才退 LCU），总览 `[04]` 吃的是同一份 `info['games']['games']`，
        也会一起变成 20 场。

        `gameCount` 必须留着：`search_interface` 在读 `games['gameCount']`
        （`parseSummonerData` 也读），少了那个键等于整条链路 KeyError。
        """
        count = max(1, cfg.get(cfg.careerGamesNumber))
        games = await connector.getRecentGames(puuid, count)

        return {'gameCount': len(games), 'games': games}

    def __showLoadError(self, e: Exception):
        """加载失败时给一句人话，而不是留一个空白页"""
        detail = f'{type(e).__name__}: {e}'
        hint = '可以点右上角「刷新」重试'

        try:
            InfoBar.error(
                '生涯数据加载失败', f'{detail}\n{hint}',
                orient=Qt.Vertical, isClosable=True,
                position=InfoBarPosition.TOP, duration=6000, parent=self)
        except Exception:
            pass

    async def repaintInterface(self, info):
        name = info['name'] if info['isPublic'] else f"{info['name']}🔒"
        self.name.setText(name)
        self.puuid = info['puuid']

        # 换人 = 换一套列：看别人不显示胜点列，看本人恢复（行由下面的
        # __onModeChanged → __renderGames 重画，表头在这里先跟着变）
        self.__syncLpColumn()

        # 「本人」标签只在自己的生涯页出现；看别人时不挂，免得误认
        self.pageHead.setBadge(
            self.tr('本人') if self.isLoginSummoner() else '')

        self.__level = info['level'] if info['level'] != -1 else None

        self.icon.updateIcon(info['icon'], info['xpSinceLastLevel'],
                             info['xpUntilNextLevel'],
                             str(info['level']) if info['level'] != -1 else 'None')

        if info.get('tagLine'):
            self.showTagLine = True
            self.tagLineLabel.setText(f"# {info['tagLine']}")
            self.tagLineLabel.setVisible(True)
            self.tagLineLabel.setStyleSheet(
                f"color: {color('textMuted')}; " + font(11))
        else:
            self.showTagLine = False
            self.tagLineLabel.setVisible(False)

        rankInfo = info.get('rankInfo') or {}
        if 'queueMap' in rankInfo:
            self.rankInfo = parseDetailRankInfo(rankInfo)
            self.copyButton.setEnabled(True)
        else:
            self.rankInfo = None
            self.copyButton.setEnabled(False)

        # 看别人时只保留段位名与 LP, 场次 / 胜率属于隐私
        if not self.isLoginSummoner() and self.rankInfo:
            for i in range(2):
                for j in (1, 2, 3, 4):
                    self.rankInfo[i][j] = '--'

        self.soloCard.update(self.rankInfo[0] if self.rankInfo else None)
        self.flexCard.update(self.rankInfo[1] if self.rankInfo else None)

        games = info.get('games') or {}
        self.games = games
        # 换了个人还留着上一个人的英雄筛选, 会得到一个空列表
        self.__champFilter = None
        self.allGames = games.get('games') or []
        self.champions = info.get('champions') or []
        self.__allChampions = list(self.champions)
        # 换人 / 刷新：队列缓存全部作废，切到哪个模式就重拉哪个
        self.__modeCache.clear()

        # 近况带、常用英雄、逐场列表都由它按「当前选中的模式」统一重画
        self.__onModeChanged(self.modeSegment.index())

        self.__refreshFollowButton()

        self.backToMeButton.setEnabled(not self.isLoginSummoner())
        self.setLoadingPageEnabled(False)

        # 总览页展示的是「我的」那套数据（段位 / 近期战绩 / 常用英雄），
        # 查别人时不能拿别人的去覆盖它 —— 否则点回总览看到的还是别人。
        # 上面几处渲染本来就是给「当前查看的人」用的，不受影响。
        if self.isLoginSummoner():
            signalBus.infoLoaded.emit({**info, 'rankTable': self.rankInfo})

        if self.allGames:
            asyncio.create_task(self.__updateRecentTeammates())
        else:
            # 一场都没有：没有统计可做，直接收起加载态，别一直转圈
            self.__teamLoading = False
            self.__renderTeammates()

    # ------------------------------------------------------------------ 渲染
    def __identitySubText(self, total: int, wins: int, losses: int) -> str:
        """身份条第二行：等级 · 场次 · 胜负（设计稿的 .id-sub）

        等级要等 `repaintInterface` 拿到，场次要等战绩加载完，谁先到谁先写；
        两段都缺就退回「还没有对局记录」。
        """
        parts = []

        if self.__level:
            parts.append(f'等级 {self.__level}')

        if total:
            parts.append(f'{total} 场')
            parts.append(f'{wins} 胜 {losses} 负')
        elif not parts:
            parts.append('还没有对局记录')

        return '  ·  '.join(parts)

    def __renderSummary(self):
        # 统计跟着当前模式走：切到单双后「近况 / 胜率 / KDA / 伤害 / 评分」
        # 说的都应该是单双这 20 场，而不是全部模式混着算
        games = self.currentGames
        wins = sum(1 for g in games if g.get('win') and not g.get('remake'))
        losses = sum(1 for g in games if not g.get('win') and not g.get('remake'))

        self.identitySub.setText(self.__identitySubText(len(games), wins, losses))

        # 场次文案必须跟着真实数据走：以前写死「近 10 场」，
        # 实际统计的是取回来的 20 场，2 胜 18 负配「近 10 场」看着就是错的
        self.statRecent.setHint(f'近 {len(games)} 场' if games else '近况')
        self.statRecent.setValue(f'{wins} 胜 {losses} 负' if games else '--')
        self.statWinRate.setValue(
            f'{wins * 100 // max(1, wins + losses)}%' if games else '--')

        kills = sum(g.get('kills', 0) for g in games)
        deaths = sum(g.get('deaths', 0) for g in games)
        assists = sum(g.get('assists', 0) for g in games)
        self.statKda.setValue(
            f'{(kills + assists) / max(1, deaths):.1f}' if games else '--')

        # 场均伤害 / 评分只统计非重开, 否则 0 伤的重开局会把均值拉垮
        valid = [g for g in games if not g.get('remake')]
        if valid:
            avgDamage = sum(g.get('damage', 0) for g in valid) / len(valid)
            avgScore = sum(g.get('score', 0) for g in valid) / len(valid)
            self.statDamage.setValue(f'{avgDamage / 1000:.1f}k')
            self.statScore.setValue(f'{avgScore:.1f}')
        else:
            self.statDamage.setValue('--')
            self.statScore.setValue('--')

    def __renderRecent(self):
        results = []
        for game in self.currentGames:
            if game.get('remake'):
                results.append(None)
                continue

            # 带英雄和 KDA：悬停某一段能直接看到是哪一场，不用再去左栏对
            results.append({
                'win': bool(game.get('win')),
                'champion': game.get('championName') or '',
                'kda': f"{game.get('kills', 0)}/{game.get('deaths', 0)}/"
                       f"{game.get('assists', 0)}",
            })

        self.strip.setResults(results)

        if results:
            self.__stripLabel.setText(f'近 {len(results)} 场')
        else:
            self.__stripLabel.setText('近 -- 场')

    def __onModeChanged(self, index: int):
        """切模式 = 换一批对局，不是「在 20 场里做减法」

        LCU 只缓存最近 20 场且不能按队列过滤，从这 20 场里筛单双，最多也就
        七八场 —— 用户看到的是「近 20 场」其实是「近 20 场里的 7 场」。
        现在非「全部」的模式都单独按队列拉 20 场，拉过的进缓存。
        """
        self.__modeToken += 1

        if not 0 <= index < len(self.MODES):
            return

        queueIds = self.__modeQueueIds(index)

        if queueIds is None:
            self.__applyModeGames(self.allGames, self.__allChampions)
            return

        cached = self.__modeCache.get(index)

        if cached is not None:
            self.__applyModeGames(cached)
            return

        self.__showModeLoading(index)
        asyncio.create_task(
            self.__loadModeGames(index, tuple(queueIds), self.__modeToken))

    def __modeQueueIds(self, index: int):
        """页签 -> 队列号

        「大乱斗」不能只认 450：海克斯大乱斗是 2400 / 2450 这些**同图不同号**
        的队列，只写 450 的话这个页签对打了海克斯的人永远是空的。

        规则本身在 `queue_filter.expandQueues()`，和总览 [04] 共用一份 ——
        两处各写一遍，改了一处忘了另一处，用户就会「总览查得到、生涯查不到」。
        """
        queueIds = self.MODES[index][1]

        if not queueIds:
            return queueIds

        return expandQueues(queueIds)

    async def __loadModeGames(self, index: int, queueIds: tuple, token: int):
        puuid = self.puuid
        count = max(1, cfg.get(cfg.careerGamesNumber))
        games = []

        try:
            rawGames = await connector.getRecentGamesByQueues(
                puuid, queueIds, count)
            games = await self.__parseGames(puuid, rawGames)
        except Exception as e:
            logger.warning(f'按队列加载失败: {e}', TAG)

        # 连点两个模式 / 中途换人：只有最后一趟能落地
        if token != self.__modeToken or puuid != self.puuid:
            return

        self.__modeCache[index] = games
        self.__applyModeGames(games)

    async def __parseGames(self, puuid: str, rawGames: list) -> list:
        """把原始对局解析成列表行要的字段

        实现在 `tools.parseGameRows()`，总览 [04] 按队列查战绩时用的是同一份：
        两处各写一遍，同一场比赛在生涯页和总览页上的分路 / 评分会不一样。
        """
        return await parseGameRows(rawGames, puuid)

    def __applyModeGames(self, games, champions=None):
        self.__gamesLoading = False
        self.currentGames = list(games or [])

        if champions is not None:
            self.champions = list(champions)
        else:
            self.champions = (getRecentChampions(self.currentGames)
                              if self.currentGames else [])

        self.filtered = list(self.currentGames)

        if self.__champFilter:
            self.filtered = [g for g in self.filtered
                             if (g.get('championName') or '') == self.__champFilter]

        self.champChip.setVisible(bool(self.__champFilter))
        if self.__champFilter:
            self.champChip.setText(f'{self.__champFilter} ✕')

        self.__renderSummary()
        self.__renderRecent()
        self.__renderChampions()
        self.pager.setTotal(len(self.filtered))
        self.__renderGames()

    def __showModeLoading(self, index: int):
        """切到还没缓存的队列时，列表区给一句「正在加载」，别留上一个模式的行

        `__gamesLoading` 必须单独记：`pager.setTotal(0)` 会立刻 emit
        `pageChanged(0)` → `__renderGames()`，没有这个标志的话加载文案在同一个
        调用栈里就被「这个模式下还没有对局记录」覆盖掉了 —— 用户看到的永远是
        空状态，不是加载中。
        """
        title = self.MODES[index][0] if 0 <= index < len(self.MODES) else ''

        self.__gamesLoading = True
        self.__gamesLoadingTitle = title or '对局'
        self.currentGames = []
        self.champions = []
        self.filtered = []

        # setTotal 自己会重画一次列表区（loading 态占满列表区、文字居中）
        self.pager.setTotal(0)
        self.__renderSummary()
        self.__renderRecent()
        self.__renderChampions()

    def __renderGames(self):
        self.__clear(self.gamesBox)
        self.__rows = []

        # 表头和行必须同进同退：切人之后没到这里的话，表头会留着上一套列
        self.__syncLpColumn()

        if self.__gamesLoading:
            self.gamesBox.addWidget(
                LoadingState(f'正在加载{self.__gamesLoadingTitle}…',
                             '正在向客户端请求这个模式的对局', height=0), 1)
            return

        if not self.filtered:
            # 空态不是「一个 80px 的死标签」：它要吃掉列表区的所有高度，
            # 否则面板被拉伸时下面会空出一大块、看着像列表没加载完
            self.gamesBox.addWidget(
                EmptyState('这个模式下还没有对局记录',
                           '换个模式看看，或者打完一局再刷新', height=0), 1)
            return

        page = self.pager.currentPage()
        size = self.pager.perPage()
        # 胜点：按当前页的 gameId 批量查一次，注到副本里再交给行
        # （`parseGameRows()` 的产出保持原样，两个页面共用同一套注入逻辑）
        # 别人的对局永远查不到胜点（采集只认本机登录账号），看别人时整列不建、
        # 也不白跑一次 attach
        # 表头和数据列同进同退：一局都没采到时不建胜点列
        self.__syncLpColumn()
        showLp = bool(self.isLoginSummoner()) and lpTracker.hasRecords()
        games = self.filtered[page * size:(page + 1) * size]

        if showLp:
            games = lpTracker.attach(games)

        for game in games:
            row = CareerRow(game, showLp=showLp)
            row.setCompact(self.__compact)
            row.clicked.connect(self.__onGameClicked)
            # 行右侧那个「复盘」按钮自己只发信号，路由归页面：
            # 页面才知道「现在看的是谁」，要连 puuid 一起带过去
            row.reviewRequested.connect(self.__openReviewPage)
            row.menuRequested.connect(
                lambda g=game, r=row: self.__onRowMenu(g, r))
            self.gamesBox.addWidget(row)
            self.__rows.append(row)

        self.gamesBox.addStretch(1)

    def __renderChampions(self):
        self.__clear(self.champBox)

        self.__champMore.setEnabled(bool(self.champions))
        if not self.champions:
            self.champBox.addWidget(
                EmptyState('还没有英雄记录', '打完一局之后这里会列出常用英雄',
                           height=0), 1)
            return

        shown = min(len(self.champions), self.__champRows)
        # 被高度截断时要写「5/9 个」—— 只写「9 个」会让人以为下面还有 4 行，
        # 只写「5 个」又像数据不全。虚线后面的全是真实总数。
        self.champCount.setText(
            f'{len(self.champions)} 个' if shown == len(self.champions)
            else f'{shown}/{len(self.champions)} 个')
        for champ in self.champions[:self.__champRows]:
            self.champBox.addWidget(self.__champRow(champ))
        self.champBox.addStretch(1)

    def __champRow(self, champ: dict) -> QWidget:
        name = champ.get('name') or ''
        row = _ChampRow(name)
        row.setFixedHeight(38)
        row.clicked.connect(self.__filterByChampion)

        icon = QLabel(row)
        icon.setFixedSize(24, 24)
        icon.setScaledContents(True)
        pix = QPixmap(champ.get('icon') or '')
        if not pix.isNull():
            icon.setPixmap(pix)

        nameLabel = QLabel(name or '--', row)
        nameLabel.setStyleSheet(f"color: {color('text')}; " + font(12))

        games = champ.get('total', 0)
        wins = champ.get('wins', 0)
        rate = wins * 100 // max(1, games)

        meta = QLabel(f'{games} 场', row)
        meta.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        rateLabel = QLabel(f'{rate}%', row)
        rateLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        rateLabel.setFixedWidth(38)
        # 与总览一致的三档：≥60% 绿、50~59% 青、<50% 红
        # 11px 小字，绿/青走墨色档（浅色下原色只有 3.72 / 3.59）
        if rate >= 60:
            tone = color('winInk')
        elif rate >= 50:
            tone = color('accentInk')
        else:
            tone = color('red')
        rateLabel.setStyleSheet(f"color: {tone}; " + mono(11, bold=True))

        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(8)
        layout.addWidget(icon)
        layout.addWidget(nameLabel, 1)
        layout.addWidget(meta)
        layout.addWidget(rateLabel)
        return row

    def __renderTeammates(self):
        self.__clear(self.teamBox)
        info = self.recentTeammatesInfo or {}
        summoners = info.get('summoners') or []

        if self.__teamLoading:
            # 队友是另一次异步统计，第一次结果没回来之前不能画成「没有队友」
            self.teamBox.addWidget(
                LoadingState('正在统计最近队友…', '按最近的对局找出同队最多的人',
                             height=0), 1)
            self.teamCount.setText('')
            self.__teamMore.setEnabled(False)
            return

        if not summoners:
            self.teamBox.addWidget(
                EmptyState(f'最近 {len(self.allGames)} 场没有重复队友',
                           '和朋友一起排几局，这里会列出同队最多的人',
                           height=0), 1)
            self.teamCount.setText('')
            self.__teamMore.setEnabled(False)
            return

        shown = min(len(summoners), self.__teamRows)
        self.teamCount.setText(
            f'{len(summoners)} 人' if shown == len(summoners)
            else f'{shown}/{len(summoners)} 人')
        self.__teamMore.setEnabled(True)
        for summoner in summoners[:shown]:
            self.teamBox.addWidget(self.__teamRow(summoner))
        self.teamBox.addStretch(1)

    def __teamRow(self, summoner: dict) -> QWidget:
        row = _TeamRow(summoner, self)
        row.opened.connect(self.__openCareer)
        return row

    # ------------------------------------------------------------------ 交互

    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调

        页面自己的 qss 由库的样式管理器重刷, 这里只负责拼在字符串里的按钮颜色。
        """
        self.__applyButtonStyle()

    def __applyButtonStyle(self, *_):
        """页头三个按钮 + 英雄筛选 chip

        颜色原来是构造时拼死的: 深色切浅色后按钮只剩边框, 文字是白的 —
        白底上等于消失。
        """
        style = (
            f"QPushButton {{ color: {color('text')}; background: transparent;"
            f"  border: 1px solid {color('lineStrong')}; padding: 0 12px;"
            f"  {font(10)} }}"
            f"QPushButton:hover {{ border-color: {color('accentInk')};"
            f"  color: {color('accentInk')}; }}"
            f"QPushButton:disabled {{ color: {color('textMuted')};"
            f"  border-color: {color('line')}; }}")

        for btn in (self.backToMeButton, self.refreshButton,
                    self.searchButton, self.followButton):
            btn.setStyleSheet(style)

        chip = getattr(self, 'champChip', None)

        if chip is not None:
            chip.setStyleSheet(
                f"QPushButton {{ color: {color('accentInk')};"
                f"  background: {color('brandSoft')};"
                f"  border: 1px solid {color('accentInk')}; padding: 0 8px;"
                f"  {font(10)} }}"
                f"QPushButton:hover {{ color: {color('red')};"
                f"  border-color: {color('red')}; }}")

    def __moreButton(self, slot) -> QPushButton:
        btn = QPushButton('全部 ›')
        btn.setFixedHeight(22)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            f"QPushButton {{ color: {color('textSub')}; background: transparent;"
            f"  border: 1px solid transparent; padding: 0 4px; {font(10)} }}"
            f"QPushButton:hover {{ color: {color('accentInk')}; }}"
            f"QPushButton:disabled {{ color: {color('textMuted')}; }}")
        btn.clicked.connect(slot)
        return btn

    def __openChampionPool(self):
        if not self.champions:
            return

        dialog = ChampionPoolDialog(self.champions, len(self.currentGames), self.window())
        dialog.picked.connect(self.__filterByChampion)
        dialog.exec_()

    def __openTeammates(self):
        summoners = (self.recentTeammatesInfo or {}).get('summoners') or []
        if not summoners:
            return

        dialog = TeammatesDialog(summoners, len(self.allGames),
                                  self.window())
        dialog.picked.connect(self.__openCareer)
        dialog.exec_()

    def __filterByChampion(self, name: str):
        if not name:
            return
        self.__champFilter = name
        self.__onModeChanged(self.modeSegment.index())

    def __clearChampFilter(self):
        self.__champFilter = None
        self.__onModeChanged(self.modeSegment.index())

    def __onRowMenu(self, game: dict, row):
        """逐场行右键：详情 / 复盘 / 回放

        左键一行的默认动作还是看详情；复盘和回放不占常驻按钮，
        但也不能藏进详情里再点一次 —— 打完之后想复盘的路径要短。
        """
        menu = RoundMenu(parent=row)

        detail = Action('查看详情', menu)
        detail.triggered.connect(lambda: self.__onGameClicked(game))
        menu.addAction(detail)

        review = Action('赛后复盘', menu)
        review.triggered.connect(lambda: self.__openReviewPage(game))
        menu.addAction(review)

        replay = Action('看回放', menu)
        replay.triggered.connect(lambda: self.__openReplay(game))
        menu.addAction(replay)

        menu.exec_(QCursor.pos())

    def __openReviewPage(self, game: dict):
        """行右侧「复盘」和右键菜单都走这里：开一级页而不是弹窗"""
        gameId = game.get('gameId')

        if not gameId:
            return

        window = self.window()
        show = getattr(window, 'showReview', None)

        if callable(show):
            show(self.puuid, gameId, turn=True)

    def __openReplay(self, game: dict):
        from app.common.qfluentwidgets import InfoBar, InfoBarPosition

        gameId = game.get('gameId')

        if not gameId:
            return

        async def run():
            try:
                await connector.downloadReplay(gameId)
                InfoBar.success('回放开始下载', '下载完成后客户端会自动打开观战端',
                                InfoBarPosition.TOP_RIGHT, 3200, self.window())
            except Exception:
                InfoBar.error('回放下载失败', '可能是这局太旧，客户端没留回放文件',
                              InfoBarPosition.TOP_RIGHT, 4000, self.window())

        asyncio.ensure_future(run())

    def __onGameClicked(self, game: dict):
        """本页浮层看详情, 不再跳去战绩查询页 —— 那边没有回程"""
        window = self.window()
        if hasattr(window, 'openMatchDetail'):
            # 把当前筛选后的整个列表带过去, 浮层里才能直接翻上一场 / 下一场;
            # 同时把「这页是谁的生涯」传下去 —— 看好友单排的对局时,
            # 详情必须按好友的 puuid 解析, 按当前登录账号会一个人都对不上
            window.openMatchDetail(
                game, list(self.filtered), getattr(self, 'puuid', '') or '')

    def __openCareer(self, puuid):
        signalBus.toCareerInterface.emit(puuid)

    # ------------------------------------------------------------------ 关注
    def __refreshFollowButton(self):
        """只有「别人的生涯」才给关注按钮：总览点进来的一律是自己"""
        visible = bool(self.puuid) and not self.isLoginSummoner()
        self.followButton.setVisible(visible)

        if not visible:
            return

        followed = favorites.has(self.puuid)
        self.followButton.setText('已关注' if followed else '关注')
        self.followButton.setToolTip(
            '已在我的关注里，点一下取消' if followed
            else '加入「我的关注」，在战绩查询页一眼看到他的近况')

    def __toggleFollow(self):
        if not self.puuid:
            return

        followed = favorites.toggle({
            'puuid': self.puuid,
            'name': self.name.text().replace('🔒', '').strip(),
            'tagLine': (self.tagLineLabel.text().lstrip('#').strip()
                        if self.showTagLine else ''),
        })
        self.__refreshFollowButton()
        signalBus.favoritesChanged.emit()

        try:
            if followed:
                InfoBar.success(
                    title='已加入关注',
                    content='在战绩查询页顶部可以看到他的近况',
                    orient=Qt.Vertical, isClosable=True,
                    position=InfoBarPosition.BOTTOM_RIGHT,
                    duration=3000, parent=self.window())
            else:
                InfoBar.info(
                    title='已取消关注', content='',
                    orient=Qt.Vertical, isClosable=True,
                    position=InfoBarPosition.BOTTOM_RIGHT,
                    duration=3000, parent=self.window())
        except Exception as e:
            logger.warning(f'关注提示弹出失败: {e}', TAG)

    async def __updateRecentTeammates(self):
        try:
            self.recentTeammatesInfo = await getRecentTeammates(
                self.allGames, self.puuid)
        except Exception:
            self.recentTeammatesInfo = None

        self.__teamLoading = False
        self.__renderTeammates()

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def __clear(layout):
        # 走 `clearLayout`：旧控件挪进不显示的垃圾桶再销毁，避免「没显示过
        # 就被清掉」的控件断父级之后变成顶层窗口（详见 layout_util 注释）
        clearLayout(layout)


class _TeamRow(QWidget):
    """最近队友的一行：头像 + 名字 + 同队场次 + 共同胜率

    只写「同队 5 场」的话，半年前打的 5 场和昨天打的 5 场看起来一样，
    所以共同胜率也一起给出来。
    """

    opened = pyqtSignal(str)

    def __init__(self, summoner: dict, parent=None):
        super().__init__(parent)
        self.puuid = summoner.get('puuid') or ''
        self.setFixedHeight(38)
        self.setCursor(Qt.PointingHandCursor)

        icon = QLabel(self)
        icon.setFixedSize(24, 24)
        icon.setScaledContents(True)
        pix = QPixmap(summoner.get('icon') or '')
        if not pix.isNull():
            icon.setPixmap(pix)

        total = summoner.get('total', 0)
        wins = summoner.get('wins', 0)
        rate = wins * 100 // max(1, total)

        self.nameLabel = QLabel(summoner.get('name') or '--', self)
        self.metaLabel = QLabel(f'同队 {total} 场', self)
        self.rateLabel = QLabel(f'{rate}%', self)
        self.rateLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.rateLabel.setFixedWidth(38)
        self.__rate = rate

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(8)
        layout.addWidget(icon)
        layout.addWidget(self.nameLabel, 1)
        layout.addWidget(self.metaLabel)
        layout.addWidget(self.rateLabel)

        self.__applyStyle()
        theme.register(self)

    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调"""
        self.__applyStyle()

    def __applyStyle(self, *_):
        # 这行原来把颜色拼死在构造里, 浅色主题下名字是近白色 —— 白底上看不见
        self.nameLabel.setStyleSheet(f"color: {color('text')}; " + font(12))
        self.metaLabel.setStyleSheet(
            f"color: {color('textMuted')}; " + mono(11))

        # 同常用英雄：11px 小字走墨色档
        if self.__rate >= 60:
            tone = color('winInk')
        elif self.__rate >= 50:
            tone = color('accentInk')
        else:
            tone = color('red')

        self.rateLabel.setStyleSheet(f"color: {tone}; " + mono(11, bold=True))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.puuid:
            self.opened.emit(self.puuid)
        super().mouseReleaseEvent(e)
