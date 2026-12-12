# coding:utf-8
"""总览页

首屏要回答一个问题：「我是谁、现在什么状态、有什么新改动」。

版面（对应设计稿 S0）：
    ┌ 状态条：客户端 / 账号 / 对局 ──────────── 自动刷新 · 查战绩 · 设置 ┐
    ├ 左列 62% ───────────────────────┬ 右列 38% ──────────────┤
    │ [01] 我的生涯                  │ [04] 我的战绩          │
    │ [02] 近期改动                  │      模式分段 + 列表   │
    │ [03] 今日对战                  │ [05] 常用英雄          │
    │      快捷入口                  │                        │
    └────────────────────────────────┴────────────────────────┘

数据不自己拉：生涯页 `repaintInterface()` 里已经算好一份 `info`
（段位 / 近 N 场 / 英雄统计），通过 `infoLoaded` 信号送过来。
两处各自请求会让 LCU 同一份数据拉两遍，还会出现两边数字不一致。
"""
import asyncio
import datetime
import webbrowser

from PyQt5.QtCore import QEvent, QPoint, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QSizePolicy, QVBoxLayout, QWidget)

from app.common.config import cfg
from app.common.design_tokens import color, font, mono
from app.common import favorites
from app.common import theme
from app.common.motion import HoverFade
from app.common.logger import logger
from app.common.qfluentwidgets import (Action, CheckableMenu,
                                       MenuIndicatorType)
from app.common.signals import signalBus
from app.common.style_sheet import StyleSheet
from app.components.friend_activity import (FriendActivityRow,
                                            loadFriendActivities)
from app.components.game_row import GameRow, LP_W as GAME_LP_W, MODE_W as GAME_MODE_W
from app.components.glyph_button import SortGlyphButton
from app.components.layout_util import clearLayout
from app.components.pager import Pager
from app.components.patch_news import MicroBadge, PatchNewsRow
from app.components.segment import SegmentControl
from app.components.panel import Panel
from app.components.states import EmptyState, ErrorState, LoadingState
from app.components.status_dot import StatusDot
from app.components.rank_card import RankLine, splitRank
from app.components.seraphine_interface import SeraphineInterface
from app.lol.connector import connector
from app.lol.lp_tracker import lpTracker
from app.lol.patch_notes import (NEWS_HOME, PatchNotesUnavailable,
                                 loadPatchNotes, readCache)
from app.lol.queue_filter import expandQueues
from app.lol.tools import getRecentChampions, parseGameRows

# 队列筛选：None=全部，其余按 queueId 归类
# 「乱斗」这里只写 450 —— 2400 / 2450（海克斯大乱斗）靠 `expandQueues()`
# 在查询时按 mapId 补进来。写死在这张表里的话，客户端一加新乱斗队列就又漏。
MODES = [
    ('全部', None),
    ('单双', (420,)),
    ('灵活', (440,)),
    ('乱斗', (450,)),
]

# 好友动态的两种排序方式（与 cfg.activitySortMode 的选项一一对应）
SORT_AUTO = 'auto'
SORT_MANUAL = 'manual'

# 段位 -> 估算的隐藏分基数（不是官方 MMR，仅用于横向比较）
_MMR_BASE = {
    '黑铁': 400, '黄铜': 800, '白银': 1200, '黄金': 1550,
    '铂金': 1850, '翡翠': 2050, '钻石': 2250, '大师': 2500,
    '宗师': 2800, '王者': 3000,
}
_MMR_DIV = {'Ⅳ': 0, 'Ⅲ': 60, 'Ⅱ': 120, 'Ⅰ': 180, '★': 0}


def estimateMmr(rankRow: list, winRate: float) -> int:
    """用段位 + LP + 近期胜率推一个近似分

    LCU 不返回真实 MMR，所以这个数只能当「大概什么水平」看。
    界面上必须标「估算」，否则用户会拿它跟 OP.GG 对，对不上就是 bug。
    """
    if not rankRow or len(rankRow) < 7:
        return 0

    tier, division = splitRank(rankRow[5])
    if tier not in _MMR_BASE:
        return 0

    lp = rankRow[6]
    lp = int(lp) if str(lp).isdigit() else 0

    base = _MMR_BASE[tier] + _MMR_DIV.get(division, 0) + lp * 0.8
    # 胜率高于 50% 加一点，低于则减，最多 ±120
    base += max(-120, min(120, (winRate - 50) * 6))
    return int(base)


def sameDay(game: dict, day: datetime.date) -> bool:
    stamp = game.get('timeStamp') or 0
    if not stamp:
        return False
    return datetime.date.fromtimestamp(stamp / 1000) == day


class _StatCell(QWidget):
    """生涯块里的一个小指标

    设计稿 `.metric`：**标签在上**（等宽 10px 弱灰）、数字在下（等宽 18px 加粗）。
    之前写反了 —— 数字在上、标签在下，和稿子是镜像的，一眼就能看出不对劲。
    """

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.__label = QLabel(label, self)
        self.__label.setObjectName('statLabel')
        self.__label.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))

        self.__value = QLabel('--', self)
        self.__value.setObjectName('statValue')
        self.__value.setTextFormat(Qt.RichText)
        self.__value.setStyleSheet(f"color: {color('text')}; " + mono(18, bold=True))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        # 上下各留一根弹簧：整组在单元格里垂直居中，
        # 不加的话 QLabel 会被拉长，标签贴着顶、数字贴着底，两行隔了 70px
        layout.addStretch(1)
        layout.addWidget(self.__label)
        layout.addWidget(self.__value)
        layout.addStretch(1)

    def setValue(self, text: str, tone: str = ''):
        self.__value.setText(text)
        self.__value.setStyleSheet(
            f"color: {color(tone) if tone else color('text')}; " + mono(18, bold=True))

    def setHint(self, text: str):
        self.__label.setText(text)


class _QuickItem(QFrame):
    """左列底部的快捷入口

    设计稿是 56px 两行：主标题 13px + 快捷键 10px 等宽。
    用 QFrame 而不是 QPushButton —— 按钮里塞两行 label 要对齐两次，反而更绕。
    """

    clicked = pyqtSignal()

    def __init__(self, title: str, hint: str, parent=None):
        super().__init__(parent)
        self.setObjectName('quickItem')
        self.setFixedHeight(56)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        # 悬停底色由 paintEvent 叠一层做渐变；底色用的是 bg2（不透明），
        # 所以进度同时就是它的 alpha，1.0 时和原来的 :hover 完全一致
        self.hover = HoverFade(self, color_name='bg2', radius=12)
        self.titleLabel = QLabel(title, self)
        self.hintLabel = QLabel(hint, self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(3)
        layout.addStretch(1)
        layout.addWidget(self.titleLabel)
        layout.addWidget(self.hintLabel)
        layout.addStretch(1)

        self.__applyStyle()
        theme.register(self)

    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调"""
        self.__applyStyle()

    def __applyStyle(self, *_):
        # 直接写样式而不用属性选择器：QFrame 的默认 palette 是浅色，
        # 属性没匹配上就是一块白底，很难看出是哪一层挂了
        self.setStyleSheet(
            f"QFrame#quickItem {{ background-color: {color('bg1')};"
            f" border: 1px solid {color('line')}; }}"
            f"QFrame#quickItem:hover {{ border-color: {color('lineStrong')}; }}")

        self.titleLabel.setStyleSheet(f"color: {color('text')}; " + font(13))
        self.hintLabel.setStyleSheet(
            f"color: {color('textMuted')}; " + mono(10))

    def paintEvent(self, event):
        super().paintEvent(event)
        self.hover.paint()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class PatchNotesLoader(QThread):
    """官方公告是外网请求，不能压在 UI 线程上

    最快也要 300ms 往返，慢的时候十几秒；同步拉会让整个窗口在启动时白屏。
    """

    loaded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, force: bool = False, parent=None):
        super().__init__(parent)
        self.__force = force

    def run(self):
        try:
            self.loaded.emit(loadPatchNotes(self.__force))
        except PatchNotesUnavailable as error:
            self.failed.emit(str(error) or '获取官方公告失败')
        except Exception as error:  # 解析结构变了也要落回可读文案
            self.failed.emit(f'获取官方公告失败：{error}')


class OverviewInterface(SeraphineInterface):
    """总览"""

    refreshRequested = pyqtSignal()
    detailRequested = pyqtSignal(dict)
    # 好友动态里点某一局：要连「这局属于谁」一起送出去，否则成员都不是我
    # 的对局会在详情里解析失败
    activityDetailRequested = pyqtSignal(dict, list, str)
    openCareer = pyqtSignal(str)
    openSearch = pyqtSignal()
    openGameInfo = pyqtSignal()
    openSetting = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('overviewInterface')

        self.__info = None
        self.__games = []
        self.__champions = []
        # 「我自己那份数据」有没有到过。[04]/[05] 的空态要分三种：
        # 还没加载完（loading）/ 没连客户端（别转圈）/ 确实没有（真空态）。
        # 没有这个标志的话，软件刚打开那几秒会显示「这个模式下还没有对局记录」，
        # 那是在说反话 —— 根本没加载完。
        self.__infoLoaded = False
        # 好友动态：关注对象的近况（段位 / 连胜 / 队友 / 最近几局）
        self.__activity = []
        self.__activityToken = 0
        # 三态：正在拉 / 拉失败 / 确实没人。原来只有「有没有数据」两种，
        # 软件刚启动那几秒网络请求还没回来时，用户看到的是「还没有关注的人」——
        # 那是错的，也是这次要修的第二件事
        self.__activityLoading = False
        self.__activityError = ''
        # 排序方式：auto 按数据排、manual 按用户点 ↑↓ 定下的顺序
        self.__activitySortMode = self.__loadSortMode()
        self.__records = []
        self.__mode = 0
        # [04] 的「按队列真查」
        # --------------------
        # 原来切「单双」只是在生涯页送来的最近 20 场里做减法
        # （`[g for g in games if g['queueId'] in queueIds]`）。用户近 20 场是
        # 19 场海克斯大乱斗 + 1 场灵活，切单双必然是 0 条 —— 他看到的空态不是
        # 「没打过单双」，是「这 20 场里没有单双」。
        # 现在非「全部」的页签都和生涯页一样单独按队列去翻（见 __loadModeGames）：
        #   __modeCache   页签序号 -> 那个队列的 N 场（切回来不重拉）
        #   __modeToken   趟号：连点两个页签时只有最后一趟能落地
        #   __modeLoading 正在翻页（列表区显示 LoadingState，不留上一个模式的行）
        #   __modeError   翻页失败（ErrorState + 重试，和「确实没打过」分开）
        #   __modeScanned 这一趟实际看了多少场（空态文案要说「往前翻了 N 场」）
        self.__modeCache = {}
        self.__modeToken = 0
        self.__modeLoading = False
        self.__modeError = ''
        self.__modeScanned = 0
        # 当前这份数据是谁的。换人时必须清掉按模式的缓存，否则会拿上一个人
        # 的单双战绩顶着新名字显示
        self.__puuid = ''
        # 「全部」的常用英雄由生涯页算好送来；切到单双 / 灵活 / 乱斗时按那批
        # 对局重算，切回「全部」再还原 —— 不能就地覆盖 __champions
        self.__allChampions = []
        self.__clientOnline = False
        self.__gameStatus = 'None'
        self.__todayRows = []
        self.__recordRows = []
        self.__noticeRows = 5
        self.__compact = False
        self.__recentRecord = None
        self.__colHeaders = {}

        # [02] 近期改动：官方版本公告（英雄 / 装备 / 系统），不是软件更新日志
        self.__patchNotes = None
        self.__patchLoader = None
        self.__patchError = ''
        self.__patchRequested = False
        self.__careerUpdatedAt = None

        self.view = QWidget()
        self.view.setObjectName('overviewView')
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setViewportMargins(0, 0, 4, 0)

        self.__initLayout()
        self.__connectSignalToSlot()
        StyleSheet.OVERVIEW_INTERFACE.apply(self)
        self.__loadPatchNotes()

        # 「N 分钟前更新」每分钟自己走一格，不用等下一次刷新
        self.__metaTimer = QTimer(self)
        self.__metaTimer.setInterval(60_000)
        self.__metaTimer.timeout.connect(self.__refreshCareerMeta)
        self.__metaTimer.start()

    # ---------------------------------------------------------------- 布局
    def __initLayout(self):
        self.__statusBar = self.__buildStatusBar()

        self.__careerPanel = self.__buildCareerPanel()
        self.__noticePanel = self.__buildNoticePanel()
        self.__todayPanel = self.__buildTodayPanel()
        self.__recordsPanel = self.__buildRecordsPanel()
        self.__champPanel = self.__buildChampionsPanel()

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(12)
        left.addWidget(self.__careerPanel)
        left.addWidget(self.__noticePanel)
        # [03] 用 stretch 吃掉左列剩余高度（设计稿 flex:1），快捷行被它顶到列底。
        # 以前是「公式算出的固定高度 + 一根 addStretch」：公式的间距账比 Qt
        # 实际生效的间距少一档 12px（0 高 spacer 会和相邻 spacing 合并），
        # 文档因此恒比视口高 12px，右缘永远挂着一条滚动条。
        # 改成 stretch 后 today 拿到的是「实际剩余」，间距怎么收都不会溢出。
        left.addWidget(self.__todayPanel, 1)
        left.addLayout(self.__buildQuickRow())

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        # 设计稿 [04] flex:2.1 / [05] flex:1，约 68:32
        right.addWidget(self.__recordsPanel, 7)
        right.addWidget(self.__champPanel, 3)

        columns = QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(14)
        columns.addLayout(left, 62)
        columns.addLayout(right, 38)

        # 设计稿 .content{padding:16px 20px; gap:12px}
        root = QVBoxLayout(self.view)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)
        root.addWidget(self.__statusBar)
        root.addLayout(columns, 1)

        # [04]/[05] 一开始是空的（数据要等生涯页算完才送过来）。先画一遍空位，
        # 否则这两块在首帧就是纯空白 —— 用户看到的比「加载中」更糟。
        # 这时 __clientOnline 还是 False，画出来是「还没连上客户端」。
        self.__refreshDataPlaceholders()
        # [03] 同理：好友动态也要等网络，首帧不能是一块空版面
        self.__renderActivity()

    def __buildStatusBar(self) -> QWidget:
        """状态条：客户端 / 账号 / 对局 —— 右侧自动刷新提示与刷新区

        设计稿 `.statusbar`：34px 高、项间距 18px，左三项之间是 1x12 细线；
        每项内部是「等宽 10px 弱灰的键 + 12px 的值」，间距 7px。
        「查询战绩」「设置」两个文字按钮不在稿子里，收回导航 ——
        「自动跟随」角标点一下就能进设置，比原来的按钮更省位置。
        """
        bar = QFrame()
        bar.setObjectName('statusBar')
        bar.setFixedHeight(34)

        self.__clientDot = StatusDot('red', 6, bar)
        self.__clientText = QLabel('未连接')
        self.__clientText.setStyleSheet(f"color: {color('red')}; " + font(12))

        self.__accountText = QLabel('--')
        self.__accountText.setStyleSheet(f"color: {color('text')}; " + font(12))
        self.__accountTag = QLabel('')
        self.__accountTag.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        self.__gameText = QLabel('\u25cb 空闲')
        self.__gameText.setStyleSheet(f"color: {color('textMuted')}; " + font(12))

        self.__autoDot = StatusDot('win', 6, bar)
        self.__autoLabel = QLabel('对局结束自动刷新')
        self.__autoLabel.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))

        self.__autoBadge = MicroBadge('自动跟随 已开启', 'winInk')
        self.__autoBadge.setToolTip('在「设置 → 功能」里可以关掉')
        self.__autoBadge.clicked.connect(self.openSetting)

        self.__refreshBtn = self.__iconButton('\u21bb', '立即刷新 (F5)')
        self.__refreshBtn.clicked.connect(self.refreshRequested)

        account = QWidget()
        accountRow = QHBoxLayout(account)
        accountRow.setContentsMargins(0, 0, 0, 0)
        accountRow.setSpacing(3)
        accountRow.addWidget(self.__accountText)
        accountRow.addWidget(self.__accountTag)

        auto = QWidget()
        autoRow = QHBoxLayout(auto)
        autoRow.setContentsMargins(0, 0, 0, 0)
        autoRow.setSpacing(6)
        autoRow.addWidget(self.__autoDot)
        autoRow.addWidget(self.__autoLabel)

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 0, 8, 0)
        layout.setSpacing(18)
        layout.addWidget(self.__statusItem('客户端', self.__clientDot, self.__clientText))
        layout.addWidget(self.__sep())
        layout.addWidget(self.__statusItem('账号', account))
        layout.addWidget(self.__sep())
        layout.addWidget(self.__statusItem('对局', self.__gameText))
        layout.addStretch(1)
        layout.addWidget(auto)
        layout.addWidget(self.__autoBadge)
        layout.addSpacing(2)
        layout.addWidget(self.__refreshBtn)

        self.__syncAutoFollow()
        try:
            cfg.autoFollowGame.valueChanged.connect(self.__syncAutoFollow)
        except Exception:
            pass
        return bar

    def __syncAutoFollow(self, *_):
        """「自动跟随」角标跟着设置项走，别写死一个「已开启」骗人"""
        try:
            enabled = bool(cfg.get(cfg.autoFollowGame))
        except Exception:
            enabled = True

        self.__autoBadge.setText(f"自动跟随 {'已开启' if enabled else '已关闭'}")
        self.__autoBadge.applyTone('winInk' if enabled else 'textMuted')
        self.__autoDot.setTone('win' if enabled else 'textMuted')

    def __statusItem(self, key: str, *widgets) -> QWidget:
        """状态条里的一项：键名 + 值（值可能是多个控件），项内间距 7px"""
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        row.addWidget(self.__tag(key))
        for widget in widgets:
            row.addWidget(widget)
        return box

    def __tag(self, text: str) -> QLabel:
        """设计稿 `.statusbar .k`：等宽 10px、弱灰"""
        label = QLabel(text)
        label.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        return label

    def __sep(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(1, 12)
        line.setStyleSheet(f"background: {color('line')}; border: none;")
        return line

    def __iconButton(self, glyph: str, tip: str) -> QPushButton:
        """22x22 方角图标按钮（设计稿 `.refresh-btn`）"""
        btn = QPushButton(glyph)
        btn.setFixedSize(22, 22)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setStyleSheet(
            f"QPushButton {{ color: {color('textMuted')}; background: transparent; "
            f"border: 1px solid {color('line')}; {mono(13)} }}"
            f"QPushButton:hover {{ color: {color('brand')}; border-color: {color('brand')}; "
            f"background: {color('bg2')}; }}")
        return btn

    def __buildCareerPanel(self) -> Panel:
        # 设计稿 S0 里这块是 .panel.primary：底色抬一档 + 四角标
        panel = Panel('01', '我的生涯', primary=True)
        panel.setFixedHeight(125)

        # 设计稿右上角：「3 分钟前更新」+ 只刷这一块的按钮
        self.__careerMeta = QLabel('')
        self.__careerMeta.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        panel.addActionSpacing(4)
        panel.addAction(self.__careerMeta)

        self.__careerRefresh = QLabel('↻')
        self.__careerRefresh.setFixedSize(16, 16)
        self.__careerRefresh.setAlignment(Qt.AlignCenter)
        self.__careerRefresh.setCursor(Qt.PointingHandCursor)
        self.__careerRefresh.setStyleSheet(
            f"color: {color('textMuted')}; " + font(12))
        self.__careerRefresh.setToolTip('只刷新生涯数据')
        self.__careerRefresh.mouseReleaseEvent = (
            lambda event: self.refreshRequested.emit())
        panel.addAction(self.__careerRefresh)

        # 单双排 + 灵活组排都要在首屏能看见，各占一行
        self.__rankSolo = RankLine()
        self.__rankFlex = RankLine()
        self.__careerRankBox = QVBoxLayout()
        self.__careerRankBox.setContentsMargins(0, 0, 0, 0)
        self.__careerRankBox.setSpacing(8)
        self.__careerRankBox.addStretch(1)
        self.__careerRankBox.addWidget(self.__rankSolo)
        self.__careerRankBox.addWidget(self.__rankFlex)
        self.__careerRankBox.addStretch(1)

        # 同上：标签在渲染时按实际场次改写
        self.__statRecent = _StatCell('近况')
        self.__statWinRate = _StatCell('胜率')
        self.__statKda = _StatCell('KDA')
        self.__statMmr = _StatCell('隐藏分（估算）')

        statsRow = QHBoxLayout()
        statsRow.setContentsMargins(0, 0, 0, 0)
        # 四个指标之间留口气, 窄窗口下「4 胜 5 负」和「44%」会粘在一起
        statsRow.setSpacing(12)
        for cell in (self.__statRecent, self.__statWinRate,
                     self.__statKda, self.__statMmr):
            statsRow.addWidget(cell, 1)

        body = QHBoxLayout()
        # 设计稿 panel-body 左右各 14px，段位块自己不再留内边距
        body.setContentsMargins(14, 0, 14, 0)
        body.setSpacing(28)
        # 段位块按内容定宽，四个指标均分剩下的宽度 —— 段位块给固定比例的话，
        # 「单双排 · 41 LP」右边会空一大块，看着像两块内容被硬拆开
        body.addLayout(self.__careerRankBox, 0)
        body.addLayout(statsRow, 1)

        panel.body.addLayout(body)
        return panel

    def __buildNoticePanel(self) -> Panel:
        """[02] 近期改动 = 官方版本改动

        这里显示的是 **游戏** 的平衡性调整（英雄 / 装备 / 系统），
        不是本软件的更新日志 —— 软件更新在设置页「关于」里看。
        """
        panel = Panel('02', '近期改动')
        # 5 行 × 44 + 表头 30 + 上下补白；固定高度，否则左列余量全灌进这里
        panel.setFixedHeight(254)

        self.__patchVersion = MicroBadge('— 版本', 'accentInk')
        self.__patchVersion.setToolTip('当前显示的官方版本')

        self.__patchSource = MicroBadge('官方公告', 'accentInk')
        self.__patchSource.setCursor(Qt.ArrowCursor)
        self.__patchSource.setToolTip('数据来源：英雄联盟官方版本更新公告')

        # 一版公告通常 20 条左右改动，面板只放得下几行，这里进全量列表
        self.__patchMore = QPushButton('全部 ›')
        self.__patchMore.setFixedHeight(18)
        self.__patchMore.setCursor(Qt.PointingHandCursor)
        self.__patchMore.setStyleSheet(
            f"QPushButton {{ color: {color('textSub')}; background: transparent;"
            f" border: none; padding: 0 2px; {font(10)} }}"
            f"QPushButton:hover {{ color: {color('brand')}; }}")
        self.__patchMore.setToolTip('查看这个版本的全部改动')
        self.__patchMore.setVisible(False)
        self.__patchMore.clicked.connect(self.__openPatchDialog)

        # 成功态也给一个手动刷新：官网刚发版本时不用等 45 分钟缓存过期
        self.__patchRefresh = QPushButton('⟳')
        self.__patchRefresh.setFixedSize(18, 18)
        self.__patchRefresh.setCursor(Qt.PointingHandCursor)
        self.__patchRefresh.setStyleSheet(
            f"QPushButton {{ color: {color('textSub')}; background: transparent;"
            f" border: none; {font(11)} }}"
            f"QPushButton:hover {{ color: {color('brand')}; }}")
        self.__patchRefresh.setToolTip('重新拉取官方版本公告')
        self.__patchRefresh.clicked.connect(
            lambda: self.__loadPatchNotes(force=True))

        panel.addAction(self.__patchVersion)
        panel.addAction(self.__patchSource)
        panel.addAction(self.__patchRefresh)
        panel.addAction(self.__patchMore)

        self.__noticeBox = QVBoxLayout()
        self.__noticeBox.setContentsMargins(0, 4, 0, 0)
        self.__noticeBox.setSpacing(0)
        panel.body.addLayout(self.__noticeBox)
        panel.body.addStretch(1)
        return panel

    def __buildTodayPanel(self) -> Panel:
        """[03] 好友动态

        成员名和版面位置沿用原来的「今日对战」那一格，内容换成关注对象：
        段位 / 连胜连败 / 最近和谁玩 / 最近几局的英雄与战损。
        """
        panel = Panel('03', '好友动态')
        panel.setMinimumHeight(150)
        # 纵向 Ignored：行内容（每行 58px）不参与左列 sizeHint —— 否则满数据时
        # 行内容会把文档顶高、滚动条又回来了。高度全部由左列 stretch 分配，
        # 行数由 __fitActivityRows 按实际高度反推（链路不变）
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)

        # 右上角：手动排序提示 + 排序入口 + 人数角标
        self.__sortHint = QLabel('手动排序')
        # 走 theme.styled：色值拼在 qss 字符串里，切主题要重拼一次
        theme.styled(self.__sortHint,
                     lambda: f"color: {color('accentInk')}; " + mono(9))
        self.__sortHint.setToolTip('当前按你点 ↑↓ 定下的顺序显示')
        self.__sortHint.setVisible(self.__activitySortMode == SORT_MANUAL)
        panel.addAction(self.__sortHint)

        # 排序入口：自绘三横线图标（不依赖字体字符），点开是 RoundMenu
        self.__sortButton = SortGlyphButton(20)
        self.__sortButton.setToolTip('好友动态排序：自动 / 手动')
        self.__sortButton.clicked.connect(self.__showSortMenu)
        panel.addActionSpacing(6)
        panel.addAction(self.__sortButton)

        # 人数角标，点一下强制刷新（比再加一个按钮省地方）
        self.__activityCount = MicroBadge('0 人', 'textMuted')
        self.__activityCount.setToolTip('点击刷新好友动态')
        self.__activityCount.clicked.connect(
            lambda: self.__reloadActivity(force=True))
        self.__activityCount.setVisible(False)
        panel.addActionSpacing(6)
        panel.addAction(self.__activityCount)

        self.__todayBox = QVBoxLayout()
        self.__todayBox.setContentsMargins(0, 0, 0, 0)
        self.__todayBox.setSpacing(0)
        panel.body.addLayout(self.__todayBox, 1)

        self.__activityRows = []
        self.__activityPager = Pager(4, '人')
        self.__activityPager.pageChanged.connect(
            lambda _: self.__renderActivity())
        panel.body.addWidget(self.__activityPager)

        # 高度是布局算出来的，比窗口 resizeEvent 晚一帧；直接听面板自己的
        # Resize，每页人数才不会按旧高度算
        panel.installEventFilter(self)
        return panel

    def __buildQuickRow(self) -> QHBoxLayout:
        """设计稿 .quick-item：56px 两行，主标题 13px + 快捷键 10px 等宽"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)

        for title, hint, signal in (
                ('查战绩', 'CTRL + 4', self.openSearch),
                ('对局信息', 'CTRL + 2', self.openGameInfo),
                ('我的生涯', 'CTRL + 3', lambda: self.openCareer.emit(''))):
            item = _QuickItem(title, hint)
            item.clicked.connect(signal)
            row.addWidget(item, 1)
        return row

    def __buildRecordsPanel(self) -> Panel:
        panel = Panel('04', '我的战绩')
        panel.setMinimumHeight(260)

        self.__modeSegment = SegmentControl(MODES)
        self.__modeSegment.changed.connect(self.__onModeChanged)
        panel.addAction(self.__modeSegment)

        # 列表头
        header = QWidget()
        header.setObjectName('rowHeader')
        header.setFixedHeight(20)
        headLayout = QHBoxLayout(header)
        headLayout.setContentsMargins(8, 0, 8, 0)
        headLayout.setSpacing(8)
        headLayout.addSpacing(2)
        self.__colHeaders = {}
        for text, width, align in (('英雄 / 分路', 0, Qt.AlignLeft),
                                   ('模式', GAME_MODE_W, Qt.AlignCenter),
                                   ('胜点', GAME_LP_W, Qt.AlignRight),
                                   ('KDA', 58, Qt.AlignRight),
                                   ('补刀', 36, Qt.AlignRight),
                                   ('时长', 38, Qt.AlignRight),
                                   ('结果', 20, Qt.AlignCenter)):
            label = QLabel(text)
            label.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
            if width:
                label.setFixedWidth(width)
            label.setAlignment(align | Qt.AlignVCenter)
            self.__colHeaders[text] = label
            if width == 0:
                headLayout.addWidget(label, 1)
            else:
                headLayout.addWidget(label)
        # 模式列只在「全部」页签显示（其它页签整列都是同一个队列，写出来是废话）。
        # 这里跟着每一帧一起切，不然会出现「行里有模式、表头没有」的错位
        self.__colHeaders['模式'].setVisible(False)
        panel.body.addWidget(header)

        self.__recordsBox = QVBoxLayout()
        self.__recordsBox.setContentsMargins(0, 0, 0, 0)
        self.__recordsBox.setSpacing(0)
        panel.body.addLayout(self.__recordsBox, 1)

        self.__recordsPager = Pager(10, '场')
        self.__recordsPager.pageChanged.connect(lambda _: self.__renderRecords())
        panel.body.addWidget(self.__recordsPager)

        # 面板高度是布局算出来的，比窗口 resizeEvent 晚一帧；
        # 直接监听面板自己的 Resize，行数才不会按旧高度算
        panel.installEventFilter(self)
        return panel

    def __buildChampionsPanel(self) -> Panel:
        panel = Panel('05', '常用英雄')
        panel.setMinimumHeight(170)

        self.__champCount = QLabel('')
        self.__champCount.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))
        panel.addAction(self.__champCount)

        self.__champBox = QVBoxLayout()
        self.__champBox.setContentsMargins(0, 0, 0, 0)
        self.__champBox.setSpacing(0)
        panel.body.addLayout(self.__champBox, 1)

        self.__champPager = Pager(3, '个')
        self.__champPager.pageChanged.connect(lambda _: self.__renderChampions())
        panel.body.addWidget(self.__champPager)
        return panel

    # ---------------------------------------------------------------- 信号
    def __connectSignalToSlot(self):
        signalBus.infoLoaded.connect(self.updateInfo)
        signalBus.gameStatusChanged.connect(self.__onGameStatus)
        # 关注名单变了立刻重画，不用等下一次生涯刷新
        signalBus.favoritesChanged.connect(
            lambda: self.__reloadActivity(force=True))
        # 客户端上下线：[04]/[05] 的空位要跟着在「正在加载」和「还没连上」
        # 之间切换，不能一直挂着转圈
        signalBus.lolClientStarted.connect(lambda *_: self.__setClientFlag(True))
        signalBus.lolClientEnded.connect(self.__onClientEnded)

    def __onClientEnded(self):
        """客户端断开：清掉上一条连接的数据，[01]/[03]/[04]/[05] 一起回到「还没连上」

        不清数据的话，界面会一直显示上一条连接的战绩和好友近况，而状态条上写着
        「未连接」，两处自相矛盾。四块必须一起清 —— 少清一块，用户就会看到
        「未连接」配着「近 12 场 12 胜 0 负 100%」这种上一场连接的数字。
        """
        self.__setClientFlag(False)
        self.__renderAccount('')
        self.__resetCareer()

        self.__infoLoaded = False
        self.__info = None
        self.__games = []
        self.__champions = []
        self.__allChampions = []
        self.__records = []
        self.__recordRows = []

        # [04] 按模式的缓存 / 在飞的那一趟 / 加载态，全部一起清：
        # 断开后既不能留着上一条连接的单双战绩，也不能留着那个页签的错误文案。
        # 趟号 +1 让在飞的那一趟落地时被丢掉。
        self.__modeToken += 1
        self.__modeCache.clear()
        self.__modeLoading = False
        self.__modeError = ''
        self.__modeScanned = 0
        self.__puuid = ''

        # [03] 好友动态：数据是在线时拉的，断开后没有意义。趟号 +1 让在飞的那一趟
        # 落地时被丢掉（否则它会把刚清空的行又画回来）。
        # 排序方式是本地配置（cfg.activitySortMode），断开不影响
        self.__activityToken += 1
        self.__activity = []
        self.__activityError = ''
        self.__activityLoading = False

        pager = getattr(self, '_OverviewInterface__recordsPager', None)

        if pager is not None:
            pager.setTotal(0)
            self.__champPager.setTotal(0)

        activityPager = getattr(self, '_OverviewInterface__activityPager', None)

        if activityPager is not None:
            activityPager.setTotal(0)

        self.__renderActivity()

    def __resetCareer(self):
        """[01] 我的生涯 回到「未定级 / --」

        和 [03]/[04]/[05] 同一个理由：断开后不该留着上一条连接的数字。
        重连后 `updateInfo()` → `__updateCareer()` 会把这些全部重新写满。
        """
        # 段位：`RankLine.update(None)` 就是「未定级」态（首次渲染也走这条路）
        self.__rankSolo.update(None)
        self.__rankFlex.update(None)
        # 灵活组排没数据时本来就隐藏（见 __updateCareer），这里保持一致
        self.__rankFlex.setVisible(False)

        self.__statRecent.setHint('近况')
        self.__statRecent.setValue('--')
        self.__statWinRate.setValue('--')
        self.__statKda.setValue('--')
        self.__statMmr.setValue('--')

        # [05] 标题行右上角的「近 N 场」也是上一次连接算出来的，一起清
        self.__champCount.setText('')

        self.__recentRecord = None
        # 右上角「N 分钟前更新」必须一起清，不然断开后还写着「5 分钟前更新」
        self.__careerUpdatedAt = None
        self.__refreshCareerMeta()

    def __onGameStatus(self, status: str):
        self.__gameStatus = status or 'None'
        mapping = {
            'None': ('空闲', 'textMuted'),
            'Lobby': ('房间中', 'textSub'),
            'Matchmaking': ('匹配中', 'brand'),
            'ChampSelect': ('选人中', 'brand'),
            'GameStart': ('对局加载', 'accent'),
            # 12px 小字 → 墨色档（`accent` 在浅色卡片底上 3.59）
            'InProgress': ('对局中', 'accentInk'),
            'WaitingForStats': ('结算中', 'textSub'),
            'PreEndOfGame': ('结算中', 'textSub'),
            'EndOfGame': ('结算中', 'textSub'),
        }
        text, tone = mapping.get(self.__gameStatus, (self.__gameStatus, 'textSub'))
        self.__setGameText(text, tone if tone != 'textSub' else 'textSub')

    def setClientOnline(self, online: bool, name: str = ''):
        """外部（主窗口）告诉我们客户端连没连上

        断开走 `__onClientEnded()`：清数据 + [04]/[05] 回「还没连上客户端」。
        只是切个标志位的话，用户会看到「未连接」配着一整套上一局的战绩。
        """
        if not online:
            self.__onClientEnded()
            return

        self.__setClientFlag(True)
        self.__renderAccount(name)

    def __setClientFlag(self, online: bool):
        """只切「客户端连没连上」的显示与 [04]/[05] 的空位，不动账号文字"""
        self.__clientOnline = bool(online)

        if online:
            self.__clientDot.setTone('win')
            self.__clientText.setText('已连接')
            self.__clientText.setStyleSheet(
                f"color: {color('winInk')}; " + font(12))
        else:
            self.__clientDot.setTone('red')
            self.__clientText.setText('未连接')
            self.__clientText.setStyleSheet(f"color: {color('red')}; " + font(12))
            self.__setGameText('空闲', 'textMuted')

        # 数据还没到时，[04]/[05] 的空位文案跟着连接状态走：客户端断开后不能
        # 还留着一个永远转下去的圈（用户没开客户端，转圈是在骗人）
        if not self.__infoLoaded:
            self.__refreshDataPlaceholders()

    def __refreshDataPlaceholders(self):
        """数据还没到时，按连接状态重画 [04] 我的战绩 / [05] 常用英雄 的空位"""
        if not getattr(self, '_OverviewInterface__recordsPager', None):
            return

        self.__renderRecords()
        self.__renderChampions()

    def __renderAccount(self, name: str):
        """`念尘词 #78063` 拆成「名字 + 弱灰 tag」：tag 是等宽小一号"""
        name = (name or '').strip()
        if '#' in name:
            head, _, tag = name.rpartition('#')
            if head.strip() and tag.strip():
                self.__accountText.setText(head.strip())
                self.__accountTag.setText(f'#{tag.strip()}')
                return
        self.__accountText.setText(name or '--')
        self.__accountTag.setText('')

    def __setGameText(self, text: str, tone: str):
        """`\u25cf 对局中` / `\u25cb 空闲`：圆点用文字画，省一个子控件"""
        glyph = '\u25cb' if tone == 'textMuted' else '\u25cf'
        self.__gameText.setText(f'{glyph} {text}')
        self.__gameText.setStyleSheet(
            f"color: {color(tone)}; " + font(12))

    # ---------------------------------------------------------------- 数据
    def hasInfo(self) -> bool:
        """是否已经拿到过「我自己的」那份数据

        切到总览时用它兜底：客户端刚连上就先去查了别人的话，自己这份还没
        加载过，总览会是一片空白。
        """
        return bool(self.__info)

    def updateInfo(self, info: dict):
        if not info:
            return

        self.__infoLoaded = True
        self.__info = info
        self.__games = (info.get('games') or {}).get('games') or []
        self.__allChampions = info.get('champions') or []

        # 换了个人：按模式的缓存是上一个人的队列，必须整批丢掉。
        # 中途换了人还要让在飞的那一趟作废（趟号 +1），否则它落地时会把
        # 新人的页面写成旧人的战绩
        puuid = info.get('puuid') or ''
        identityChanged = bool(puuid) and puuid != self.__puuid

        if identityChanged:
            self.__puuid = puuid
            self.__modeCache.clear()
            self.__modeToken += 1

        self.__updateCareer(info)
        self.__updateToday()
        # refresh=True：生涯页刚重新拉过数据，按模式的缓存也该跟着作废。
        # keepRows 只在「还是同一个人定时刷新」时为真 —— 换人时必须清行进 loading，
        # 否则上一个人的 20 行会一直挂在新名字下（新请求再失败就永久停在那儿，
        # 既没有错误提示也没有重试入口）
        self.__updateRecords(refresh=True, keepRows=not identityChanged)
        self.__updateChampions()

    def __updateCareer(self, info: dict):
        rankTable = info.get('rankTable') or []
        self.__rankSolo.update(rankTable[0] if rankTable else None)

        # 灵活组排是第二行；没打过的号也要占位显示「未定级」
        flex = rankTable[1] if len(rankTable) > 1 else None
        self.__rankFlex.update(flex)
        self.__rankFlex.setVisible(bool(flex))

        games = [g for g in self.__games if g.get('queueId') != 0]
        # 全部取回的场次，不再截前 10 场 —— 生涯页统计的是全部（默认 20 场），
        # 两处口径不一致会出现「总览 2 胜 8 负 / 生涯 2 胜 18 负」这种对不上的数字
        recent = games
        wins = sum(1 for g in recent if g.get('win') and not g.get('remake'))
        losses = sum(1 for g in recent if not g.get('win') and not g.get('remake'))
        winRate = wins * 100 / max(1, wins + losses)

        kills = sum(g.get('kills', 0) for g in recent)
        deaths = sum(g.get('deaths', 0) for g in recent)
        assists = sum(g.get('assists', 0) for g in recent)
        kda = (kills + assists) / max(1, deaths)

        self.__recentRecord = (wins, losses) if recent else None

        if recent:
            self.__statRecent.setHint(f'近 {len(recent)} 场')
            self.__statRecent.setValue(self.__recentText(wins, losses))
        else:
            self.__statRecent.setHint('近况')
            self.__statRecent.setValue('--')

        # 胜率用机能黄（--accent），KDA 用终端青（--highlight）
        self.__statWinRate.setValue(f'{winRate:.0f}%' if recent else '--', 'brand')
        self.__statKda.setValue(f'{kda:.1f}' if recent else '--', 'accent')

        solo = rankTable[0] if rankTable else None
        mmr = estimateMmr(solo, winRate) if solo else 0
        if mmr:
            self.__statMmr.setValue(f'{mmr:,}')
        else:
            self.__statMmr.setValue('--')

        account = info.get('name') or ''
        tag = info.get('tagLine') or ''
        self.setClientOnline(True, f'{account} #{tag}' if tag else account)

        self.__careerUpdatedAt = datetime.datetime.now()
        self.__refreshCareerMeta()

    def __refreshCareerMeta(self):
        """右上角的时间戳：刚刷过显示「刚刚更新」，之后按分钟走"""
        if not getattr(self, '_OverviewInterface__careerMeta', None):
            return

        if not self.__careerUpdatedAt:
            self.__careerMeta.setText('')
            return

        minutes = int((datetime.datetime.now() - self.__careerUpdatedAt)
                      .total_seconds() // 60)
        self.__careerMeta.setText('刚刚更新' if minutes < 1 else f'{minutes} 分钟前更新')

    def __updateToday(self):
        """好友动态：进总览 / 生涯数据刷新时重拉一次关注对象的近况

        方法名沿用原来的「今日对战」入口（`updateInfo` 按原顺序调用它），
        实际数据来自 SGP + LCU，见 `app/components/friend_activity.py`。
        模块级 TTL 会让频繁刷新只读缓存。
        """
        self.__reloadActivity()

    def __reloadActivity(self, force: bool = False):
        """重新拉一遍关注对象的近况

        三种状态要分开处理，不能让「正在加载」显示成「还没有关注的人」：

        * 名单是空的 → 直接空态，不发请求、不转圈（请求回来了也还是空）
        * 有名单 → 立刻切 loading 态，等 `__loadActivity` 落地再换内容
        * 拉失败 → ErrorState + 重试（重试就是再调一次本方法）

        趟号 token：连点刷新只认最后一趟的结果。
        """
        self.__activityToken += 1
        token = self.__activityToken

        try:
            entries = favorites.load()
        except Exception as e:
            logger.warning(f'读取关注名单失败: {e}', 'Overview')
            entries = []

        if not entries:
            # 没人可拉：把在飞的那一趟作废，直接空态
            self.__activityLoading = False
            self.__activityError = ''
            self.__activity = []
            self.__activityPager.setTotal(0)
            self.__renderActivity()
            return

        self.__activityError = ''
        # 已经有一屏数据时（自动刷新 / 手动刷新）不切 loading：那会让列表每分钟
        # 闪一次白。只有「还没东西可看」（首次加载、上次失败）才用 loading 占位
        self.__activityLoading = not self.__activity
        self.__renderActivity()

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # 没有事件循环（测试 / 退出途中）：不能一直挂着转圈，
            # 按已有数据画一遍就收工。
            # 先拿 loop 再造协程 —— 反过来写 `__loadActivity(...)` 已经建出来了，
            # create_task 再抛 RuntimeError，这个协程就永远没人 await。
            self.__activityLoading = False
            self.__renderActivity()
            return

        loop.create_task(self.__loadActivity(token, force))

    async def __loadActivity(self, token: int, force: bool):
        error = ''
        rows = []

        try:
            rows = await loadFriendActivities(force)
        except Exception as e:
            logger.warning(f'好友动态加载失败: {e}', 'Overview')
            error = '客户端可能没响应，稍后再试一次'

        # 旧的一趟不许把新一趟的 loading 关掉
        if token != self.__activityToken:
            return

        self.__activityLoading = False
        self.__activityError = error

        if not error:
            self.__activity = rows

        # setTotal 自己会 emit pageChanged(0) → __renderActivity，
        # 这里再调一次兜住「总数没变、pageChanged 没触发」的情况
        self.__activityPager.setTotal(len(self.__activity))
        self.__renderActivity()

    # ---------------------------------------------------------------- 排序
    @staticmethod
    def __loadSortMode() -> str:
        """读排序方式；配置读不到 / 值不认识时按自动排"""
        try:
            mode = str(cfg.get(cfg.activitySortMode) or SORT_AUTO)
        except Exception:
            mode = SORT_AUTO

        return SORT_MANUAL if mode == SORT_MANUAL else SORT_AUTO

    def activitySortMode(self) -> str:
        return self.__activitySortMode

    def __orderedActivity(self) -> list:
        """按当前模式给出要显示的顺序（不动 favorites 文件）

        自动排序：最近一局 → 连胜/连败绝对值 → KDA → 名字。
        手动排序：就是 favorites 里的顺序（`self.__activity` 与之一致）。
        """
        items = list(self.__activity)

        if self.__activitySortMode == SORT_MANUAL:
            return items

        return sorted(items, key=lambda item: (
            -(item.get('lastGameAt') or 0),
            -abs(item.get('streak') or 0),
            -(item.get('kda') or 0),
            item.get('name') or '',
        ))

    def __setActivitySortMode(self, mode: str):
        mode = SORT_MANUAL if mode == SORT_MANUAL else SORT_AUTO

        if mode != self.__activitySortMode:
            self.__activitySortMode = mode

            try:
                cfg.set(cfg.activitySortMode, mode)
            except Exception as e:
                logger.warning(f'保存好友动态排序方式失败: {e}', 'Overview')

        self.__sortHint.setVisible(mode == SORT_MANUAL)

        # 已经画出来的行就地切 ↑↓ 的可见性，不重建（重建会重新解码头像）
        for row in self.__activityRows:
            row.setReorderMode(mode == SORT_MANUAL)

        # 顺序本身变了（自动 ↔ 手动），整块重画一次
        self.__renderActivity()

    def __showSortMenu(self):
        menu = self.__buildSortMenu()
        # 从按钮下沿弹出来，别盖住按钮自己
        origin = self.__sortButton.mapToGlobal(
            QPoint(0, self.__sortButton.height() + 2))
        menu.exec(origin)

    def __buildSortMenu(self) -> CheckableMenu:
        """排序菜单：自动 / 手动（单选）+ 分隔线 + 刷新

        抽成独立方法是为了能在测试里拿到菜单对象检查勾选态 ——
        `exec()` 会阻塞在事件循环里，测试里不该点开它。
        """
        menu = CheckableMenu(parent=self, indicatorType=MenuIndicatorType.RADIO)

        auto = Action('自动排序', menu, checkable=True)
        auto.setChecked(self.__activitySortMode == SORT_AUTO)
        auto.triggered.connect(lambda: self.__setActivitySortMode(SORT_AUTO))
        menu.addAction(auto)

        manual = Action('手动排序', menu, checkable=True)
        manual.setChecked(self.__activitySortMode == SORT_MANUAL)
        manual.triggered.connect(lambda: self.__setActivitySortMode(SORT_MANUAL))
        menu.addAction(manual)

        menu.addSeparator()

        refresh = Action('刷新好友动态', menu)
        refresh.triggered.connect(lambda: self.__reloadActivity(force=True))
        menu.addAction(refresh)

        return menu

    def __moveActivity(self, puuid: str, delta: int):
        """手动排序：上移 / 下移一位，然后把**全量**顺序写回关注名单

        注意写回的是跨页的完整顺序 —— 只写当前页的话，翻到第二页再调一次就会
        把第一页的顺序覆盖掉。
        """
        order = [item.get('puuid') or '' for item in self.__activity]

        if puuid not in order:
            return

        index = order.index(puuid)
        target = index + delta

        if target < 0 or target >= len(order):
            return

        order[index], order[target] = order[target], order[index]
        byPuuid = {item.get('puuid') or '': item for item in self.__activity}
        self.__activity = [byPuuid[key] for key in order if key in byPuuid]

        try:
            favorites.reorder(order)
        except Exception as e:
            # 存盘失败不影响这一屏的顺序，下次刷新会回到原样，记一条就够了
            logger.warning(f'保存好友动态顺序失败: {e}', 'Overview')

        # 移到别的页去了就跟着翻过去，否则用户会觉得「点了一下人没了」
        size = max(1, self.__activityPager.perPage())
        page = self.__activityPager.currentPage()

        if target // size != page:
            self.__activityPager.go(target // size)
            return

        self.__renderActivity()

    def __onModeChanged(self, index: int):
        """切页签 = 换一批数据，不是「在刚才那 20 场里做减法」

        趟号在这里 +1：连点「单双 → 灵活」时，先发出去的那一趟回来得晚，
        落地就会把灵活的行盖成单双的。
        """
        self.__mode = index
        self.__modeToken += 1
        self.__updateRecords()

    def __modeQueueIds(self):
        """当前页签要查的队列集合（`None` = 全部，不按队列查）

        「乱斗」交给 `expandQueues()` 按 mapId=12 补 2400 / 2450 这些同图队列，
        和生涯页共用同一份规则。
        """
        if not 0 <= self.__mode < len(MODES):
            return None

        queueIds = MODES[self.__mode][1]

        if not queueIds:
            return None

        return expandQueues(queueIds)

    def __modeLabel(self) -> str:
        if 0 <= self.__mode < len(MODES):
            return MODES[self.__mode][0]

        return '该模式'

    def __updateRecords(self, refresh: bool = False, keepRows: bool = True):
        """按当前页签决定 [04] 显示什么

        @param refresh:  数据刚被重新拉过（生涯页刷新 / 换了个人）。缓存作废重拉。
        @param keepRows: 重拉期间是否把屏上已有的行先留着。同一个人定时刷新时
                         留着（别每分钟闪一次白）；**换人时必须 False** ——
                         上一个人的行挂在新名字下，再说「刷新失败就保留旧行」
                         就会永久停在那儿。
        """
        queueIds = self.__modeQueueIds()

        if queueIds is None:
            # 「全部」：就是生涯页送来的近 N 场，再在本地做减法只会自相矛盾
            self.__modeLoading = False
            self.__modeError = ''
            self.__modeScanned = 0
            self.__records = list(self.__games)
            self.__champions = list(self.__allChampions)
            self.__recordsPager.setTotal(len(self.__records))
            self.__updateChampions()
            return

        if refresh:
            self.__modeCache.pop(self.__mode, None)

        cached = self.__modeCache.get(self.__mode)

        if cached is not None:
            self.__applyModeRecords(cached)
            return

        self.__startModeLoad(tuple(queueIds), keepRows=refresh and keepRows)

    def __startModeLoad(self, queueIds: tuple, keepRows: bool = False):
        """发起一趟「按队列翻页」

        没有事件循环（单测 / 退出途中）时不能一直挂着转圈：直接落成错误态，
        用户还能点重试。
        """
        self.__modeError = ''
        # 换模式时上一批行必须让位（否则「单双」页签下挂着乱斗的行）；
        # 同模式的刷新则保留旧行，避免每分钟闪一次白
        self.__modeLoading = not keepRows

        if not keepRows:
            self.__records = []
            # [05] 一起清：留着上一个模式的常用英雄，「单双」页签正文是转圈、
            # 右边却是乱斗英雄，比空着更让人困惑
            self.__champions = []
            self.__recordsPager.setTotal(0)
            self.__updateChampions()

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # 没有事件循环：先拿 loop 再造协程，否则协程建了没人 await
            self.__modeLoading = False
            self.__modeError = '当前没有可用的网络环境，稍后再试一次'
        else:
            loop.create_task(self.__loadModeGames(
                self.__mode, queueIds, self.__modeToken))

        self.__renderRecords()

    async def __loadModeGames(self, index: int, queueIds: tuple, token: int):
        """按队列往前翻，直到凑够 `cfg.careerGamesNumber` 场或翻到上限"""
        puuid = self.__puuid
        count = max(1, int(cfg.get(cfg.careerGamesNumber) or 20))
        stats = {}
        games = []
        error = ''

        try:
            rawGames = await connector.getRecentGamesByQueues(
                puuid, queueIds, count, stats=stats)
            games = await parseGameRows(rawGames, puuid)
        except Exception as e:
            logger.warning(f'按队列加载战绩失败: {e}', 'Overview')
            error = '客户端可能没响应，稍后再试一次'

        # 连点两个页签 / 中途换人：只有最后一趟能落地
        if token != self.__modeToken or puuid != self.__puuid:
            return

        self.__modeLoading = False
        self.__modeScanned = int(stats.get('scanned') or 0)

        if error:
            # 屏上已经有这个模式的行（刷新失败）→ 留着旧行，别换成一块错误提示：
            # 一次网络抖动不该把用户正在看的 20 场清空。真的空着才把错误摆出来
            if self.__records:
                logger.warning('刷新按队列战绩失败，保留上一次的结果', 'Overview')
                error = ''

            self.__modeError = error
            self.__renderRecords()
            return

        self.__modeError = ''
        self.__modeCache[index] = games
        # 用户可能已经切走了，缓存照写（下次切回来是热的），但不改当前这一屏
        if index == self.__mode:
            self.__applyModeRecords(games)
            return

        self.__renderRecords()

    def __applyModeRecords(self, games):
        """把某个队列的结果摆到 [04] / [05] 上

        [05] 必须跟着变：[04] 写着「单双 12 场」、右边却还是乱斗的常用英雄，
        是两处自相矛盾 —— 用户看到会以为英雄统计坏了。
        """
        self.__modeLoading = False
        self.__modeError = ''
        self.__records = list(games or [])
        self.__champions = getRecentChampions(self.__records) if self.__records else []
        self.__recordsPager.setTotal(len(self.__records))
        self.__updateChampions()

    def __retryMode(self):
        """错误态上的「重试」：把缓存清掉再走一遍（同一趟号，页签没变）"""
        self.__modeCache.pop(self.__mode, None)
        self.__modeToken += 1
        self.__updateRecords()

    def __updateChampions(self):
        # 设计稿这一格只写「近 N 场」，英雄个数在下面的分页条里。
        # N 必须和 [04] 当前页签同一个口径，否则会出现「单双 12 场」配乱斗英雄
        self.__champCount.setText(f'近 {len(self.__records)} 场'
                                  if self.__records else '')
        self.__champPager.setTotal(len(self.__champions))

    # ---------------------------------------------------------------- 渲染
    def __clear(self, layout):
        # 统一走 `clearLayout`：它把旧控件挪进不显示的垃圾桶再排队销毁。
        # 直接 `setParent(None)` 会让「建出来还没显示过就被清掉」的控件
        # 变成顶层窗口（切页签时闪一下、标题栏写着 pythonw 的白框），
        # 原因见 `app/components/layout_util.py` 的模块注释
        clearLayout(layout)

    def __renderActivity(self):
        self.__clear(self.__todayBox)
        self.__activityRows = []
        # 旧「今日对战」的行列表留空：其它地方（含离线测试）还会遍历它
        self.__todayRows = []

        # 三态优先：loading → error → empty。state 用 stretch=1 摆进列表区，
        # 面板被拉伸时它跟着长高，内部弹簧把文案按在正中（原来是一个固定 60px
        # 的 QLabel，面板一高，空文案就贴在上面、下面一大片空白）
        if self.__activityLoading:
            self.__activityCount.setVisible(False)
            self.__todayBox.addWidget(self.__stateWidget(
                LoadingState('正在加载好友动态…', '正在从客户端拉取关注对象的近况',
                             height=0)), 1)
            return

        if self.__activityError:
            self.__activityCount.setVisible(False)
            state = self.__stateWidget(
                ErrorState('好友动态没加载出来', self.__activityError, height=0))
            state.retry.connect(lambda: self.__reloadActivity(force=True))
            self.__todayBox.addWidget(state, 1)
            return

        if not self.__activity:
            self.__activityCount.setVisible(False)
            # 断开后没有数据，和「关注了 0 个人」是两件事：前者要告诉他去开客户端，
            # 后者要告诉他去哪点「关注」
            if not self.__clientOnline:
                self.__todayBox.addWidget(self.__stateWidget(
                    EmptyState('还没连上客户端',
                               '启动客户端并登录后，这里会显示关注对象的近况',
                               height=0)), 1)
                return

            self.__todayBox.addWidget(self.__stateWidget(
                EmptyState('还没有关注的人',
                           '在任意生涯页点「关注」，这里就能看到他的近况',
                           height=0)), 1)
            return

        self.__activityCount.setText(f'{len(self.__activity)} 人')
        self.__activityCount.setVisible(True)

        page = self.__activityPager.currentPage()
        size = self.__activityPager.perPage()
        # 显示顺序按排序模式算；`self.__activity` 本身保持 favorites 的顺序，
        # 手动排序才能一次写回全量顺序
        ordered = self.__orderedActivity()
        manual = self.__activitySortMode == SORT_MANUAL
        total = len(ordered)

        for offset, item in enumerate(ordered[page * size:(page + 1) * size]):
            row = FriendActivityRow(item)
            row.careerRequested.connect(self.openCareer)
            row.gameRequested.connect(self.__onActivityGame)
            row.moveRequested.connect(self.__moveActivity)
            row.setReorderMode(manual)
            index = page * size + offset
            row.setMoveState(canUp=index > 0, canDown=index < total - 1)
            self.__todayBox.addWidget(row)
            self.__activityRows.append(row)

        # 不加这根弹簧, QVBoxLayout 会把剩余高度平均摊到每行之间
        self.__todayBox.addStretch(1)

    @staticmethod
    def __stateWidget(state: QWidget) -> QWidget:
        """三态控件的统一收尾：占满列表区、内容居中

        `states._StateBase(expanding=True)` 本身已经是 Expanding 策略，这里再钉
        一次是为了防调用方传了 `expanding=False`。配合调用处的
        `addWidget(state, 1)`，面板被拉伸时三态会跟着长高 —— 这样面板高度由
        外层 stretch 决定，不会因为「空态只有一个 60px 的 label」而塌下去。
        """
        state.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        return state

    def __loadedPlaceholder(self, loadingTitle: str, loadingHint: str,
                            emptyTitle: str, emptyHint: str) -> QWidget:
        """[04]/[05] 的空位分三种，不能一律画成「没有数据」

        1. 数据还没到（刚打开软件 / 刚登录）→ 转圈。这时候说「没有对局」
           是骗人的，用户会以为战绩丢了；
        2. 客户端没连上 → 「还没连上客户端」。**不能转圈**：用户没启动客户端
           时一个永远转下去的圈比一句实话更糟；
        3. 数据到了但确实是空 → 真空态。
        """
        if self.__infoLoaded:
            return EmptyState(emptyTitle, emptyHint, height=0)

        if self.__clientOnline:
            return LoadingState(loadingTitle, loadingHint, height=0)

        return EmptyState('还没连上客户端',
                          '启动客户端并登录后，这里会显示你的对局记录',
                          height=0)

    def __onActivityGame(self, game: dict, puuid: str):
        """点某一局 → 详情浮层

        context 传这个人的最近几局，浮层里才有「上一场 / 下一场」；
        puuid 必须是他本人，否则「这局里没有我」会解析失败。
        """
        context = []

        for item in self.__activity:
            if item.get('puuid') == puuid:
                context = [dict(recent) for recent in (item.get('recent') or [])]
                break

        self.activityDetailRequested.emit(dict(game or {}), context, puuid)

    def __emptyRecordText(self) -> tuple:
        """[04] 的空态文案：分「全部」和「某个模式」两种写法

        某个模式必须带上扫描深度：用户切到单双看到空白，第一反应是「我明明
        打过」。说清「往前翻了 137 场都没有」，他才不会以为战绩丢了。
        """
        if self.__mode == 0:
            return ('这个模式下还没有对局记录。',
                    '换个模式看看，或者打完一局再刷新')

        label = self.__modeLabel()

        if self.__modeScanned:
            return (f'最近 {self.__modeScanned} 场里没有{label}对局',
                    '已经往前翻过更早的战绩了；打完一局再刷新就有了')

        return (f'还没有{label}对局记录', '打完一局再刷新就有了')

    def __renderRecords(self):
        self.__clear(self.__recordsBox)
        # 行列表必须在这里就清空：三态分支都直接 return，只在「画行」那一段
        # 重置的话，切到加载态后外面还留着上一批已经 deleteLater 的行的引用
        # （`__fitRecordRows` 会去 setCompact 那些已销毁的对象）
        self.__recordRows = []

        # 模式列只在「全部」显示：其它页签整列都是同一个队列，写出来是废话；
        # 表头跟着行一起进退，否则会出现「行里有模式、表头没有」的错位
        showMode = self.__mode == 0
        header = self.__colHeaders.get('模式')

        if header is not None:
            header.setVisible(showMode)

        # 胜点列：一局都还没采到（刚装新版 / 换号）就整列收起 —— 铺一列「—」
        # 会被当成功能坏了（用户就是这么报的）。第一局排位打完 entries 非空，
        # 下次刷新这一列自动回来
        showLp = lpTracker.hasRecords()
        lpHeader = self.__colHeaders.get('胜点')

        if lpHeader is not None:
            lpHeader.setVisible(showLp)

        # 三态优先：loading → error → empty。和 [03] 好友动态同一套写法，
        # 「正在翻页」不能显示成「没有对局」
        if self.__modeLoading:
            self.__recordsBox.addWidget(self.__stateWidget(
                LoadingState('正在翻找这个模式的对局…',
                             '最近几场不一定是这个模式，会一直往前翻',
                             height=0)), 1)
            return

        if self.__modeError:
            state = self.__stateWidget(
                ErrorState('这个模式的战绩没加载出来', self.__modeError, height=0))
            state.retry.connect(self.__retryMode)
            self.__recordsBox.addWidget(state, 1)
            return

        if not self.__records:
            # 空态也占满列表区：面板高度由外层的 stretch 决定，
            # 空态自己不撑开的话，面板看着就像缩水了
            emptyTitle, emptyHint = self.__emptyRecordText()
            self.__recordsBox.addWidget(self.__stateWidget(
                self.__loadedPlaceholder(
                    '正在加载对局记录…', '客户端已连接，正在拉取最近的对局',
                    emptyTitle, emptyHint)), 1)
            return

        page = self.__recordsPager.currentPage()
        size = self.__recordsPager.perPage()
        self.__recordRows = []
        # 胜点：按当前页的 gameId 批量查一次再注入副本，别每行读一次文件
        pageGames = self.__records[page * size:(page + 1) * size]
        for game in lpTracker.attach(pageGames):
            row = GameRow(game, 'full', showMode=showMode, showLp=showLp)
            row.clicked.connect(self.detailRequested)
            row.setCompact(self.__compact)
            self.__recordsBox.addWidget(row)
            self.__recordRows.append(row)

        self.__recordsBox.addStretch(1)

    def __renderChampions(self):
        self.__clear(self.__champBox)

        if not self.__champions:
            self.__champBox.addWidget(self.__stateWidget(
                self.__loadedPlaceholder(
                    '正在加载常用英雄…', '客户端已连接，正在统计最近常用的英雄',
                    '还没有英雄记录。', '打完一局之后这里会列出常用英雄')), 1)
            return

        page = self.__champPager.currentPage()
        size = self.__champPager.perPage()
        for champ in self.__champions[page * size:(page + 1) * size]:
            self.__champBox.addWidget(self.__champRow(champ))

        self.__champBox.addStretch(1)

    def __champRow(self, champ: dict) -> QWidget:
        row = QWidget()
        row.setFixedHeight(38)

        icon = QLabel(row)
        icon.setFixedSize(24, 24)
        icon.setScaledContents(True)
        pix = QPixmap(champ.get('icon') or '')
        if not pix.isNull():
            icon.setPixmap(pix)

        name = QLabel(champ.get('name') or '--', row)
        name.setStyleSheet(f"color: {color('text')}; " + font(12))

        games = champ.get('total', 0)
        wins = champ.get('wins', 0)
        rate = wins * 100 // max(1, games)

        meta = QLabel(f'{games} 场', row)
        meta.setStyleSheet(f"color: {color('textMuted')}; " + mono(11))

        rateLabel = QLabel(f'{rate}%', row)
        rateLabel.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        rateLabel.setFixedWidth(38)
        # 设计稿三档：≥60% 绿、50~59% 青、<50% 红
        # 11px 小字 → 墨色档（`win` / `accent` 在浅色卡片底上 3.72 / 3.59）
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
        layout.addWidget(name, 1)
        layout.addWidget(meta)
        layout.addWidget(rateLabel)
        return row

    # ---------------------------------------------------------------- 版本改动
    def __loadPatchNotes(self, force: bool = False):
        """先用本地缓存铺满，再去官方拉新的

        公告在外部网络，同步请求会把首屏卡住。缓存里通常已经有上一个版本，
        先把它渲染出来，用户看到的是有内容的列表而不是转圈。
        """
        if self.__patchNotes is None:
            cached = readCache()
            if cached:
                cached['stale'] = True
                self.__patchNotes = cached
                self.__renderPatchNotes()

        self.__startPatchLoader(force)

    def __startPatchLoader(self, force: bool = False):
        if self.__patchLoader and self.__patchLoader.isRunning():
            return

        self.__patchLoader = PatchNotesLoader(force, self)
        self.__patchLoader.loaded.connect(self.__onPatchLoaded)
        self.__patchLoader.failed.connect(self.__onPatchFailed)
        self.__patchLoader.finished.connect(self.__onPatchLoaderFinished)
        self.__patchLoader.start()

    def __onPatchLoaderFinished(self):
        # 线程对象必须活到 run() 结束；但如果期间又起了新线程，
        # 老线程的 finished 不能把新引用清掉
        if self.sender() is self.__patchLoader:
            self.__patchLoader = None

    def __onPatchLoaded(self, data: dict):
        if not data:
            return
        self.__patchError = ''
        self.__patchNotes = data
        self.__renderPatchNotes()

    def __onPatchFailed(self, message: str):
        self.__patchError = message
        if not self.__patchNotes:
            self.__renderPatchNotes()

    def __renderPatchNotes(self):
        self.__clear(self.__noticeBox)
        data = self.__patchNotes

        if not data:
            self.__patchVersion.setText('暂无版本')
            self.__patchMore.setVisible(False)
            if self.__patchError:
                self.__noticeBox.addWidget(self.__patchState(
                    '暂时连不上官方公告',
                    '公告页需要联网获取，恢复网络后会自动更新',
                    retry=True), 1)
            else:
                self.__noticeBox.addWidget(self.__patchState(
                    '正在获取官方版本改动…',
                    '首次读取会慢一点，之后走本地缓存'), 1)
            return

        version = data.get('version') or ''
        reason = data.get('staleReason') or ('offline' if data.get('stale') else '')
        suffix = '· 陈旧' if reason == 'outdated' else ('· 缓存' if reason else '')

        if version and suffix:
            self.__patchVersion.setText(f'{version} 版本 {suffix}')
        else:
            self.__patchVersion.setText(f'{version} 版本' if version else '官方版本')

        # 过期的数据不能还挂着「当前版本」的牌子，角标转警示色
        self.__patchVersion.applyTone('red' if reason else 'accentInk')
        self.__patchVersion.setToolTip(
            '远端数据已多日未更新，官网结构可能变了；这里是最后一次成功拿到的版本'
            if reason == 'outdated'
            else '本地缓存，网络恢复后会自动更新' if reason
            else '当前官方版本')

        total = len(data.get('items') or [])
        self.__patchMore.setText(f'全部 {total} 条 ›' if total else '全部 ›')
        self.__patchMore.setVisible(bool(total))

        items = (data.get('items') or [])[:self.__noticeRows]
        for index, item in enumerate(items):
            row = PatchNewsRow(item, last=(index == len(items) - 1))
            row.clicked.connect(self.__onPatchRowClicked)
            self.__noticeBox.addWidget(row)

        self.__noticeBox.addStretch(1)

    def __patchState(self, title: str, hint: str, retry: bool = False) -> QWidget:
        """面板内的加载 / 失败占位

        不用 components/states.py：那套是按整页留白设计的（120px 起），
        塞进 300px 的面板里会偏上；这里自己排，文案颜色也显式写死，
        避免 QLabel 落到 Qt 默认调色板（浅色字）在深底上隐形。
        """
        box = QWidget()
        # 占满列表区高度，文案才会落在面板正中，而不是挤在顶部
        box.setMinimumHeight(max(120, self.__noticeRows * 44))

        layout = QVBoxLayout(box)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.setSpacing(4)
        layout.addStretch(1)

        titleLabel = QLabel(title, box)
        titleLabel.setAlignment(Qt.AlignCenter)
        titleLabel.setStyleSheet(f"color: {color('text')}; " + font(12))

        hintLabel = QLabel(hint, box)
        hintLabel.setAlignment(Qt.AlignCenter)
        hintLabel.setStyleSheet(f"color: {color('textMuted')}; " + font(10))

        layout.addWidget(titleLabel)
        layout.addWidget(hintLabel)

        if retry:
            button = QPushButton('重试', box)
            button.setFixedSize(64, 24)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton {{ color: {color('text')}; background: transparent;"
                f" border: 1px solid {color('lineStrong')}; {font(10)} }}"
                f"QPushButton:hover {{ color: {color('brand')};"
                f" border-color: {color('brand')}; }}")
            button.clicked.connect(lambda: self.__loadPatchNotes(force=True))

            row = QHBoxLayout()
            row.setContentsMargins(0, 6, 0, 0)
            row.addStretch(1)
            row.addWidget(button)
            row.addStretch(1)
            layout.addLayout(row)

        layout.addStretch(1)
        return box

    def __onPatchRowClicked(self, item: dict):
        self.__openUrl((item or {}).get('url') or NEWS_HOME)

    def __openPatchDialog(self):
        if not self.__patchNotes:
            return

        from app.view.dialogs.patch_notes import PatchNotesDialog

        dialog = PatchNotesDialog(self.__patchNotes, self.window())
        dialog.exec_()

    @staticmethod
    def __openUrl(url: str):
        if not url:
            return
        try:
            webbrowser.open(url)
        except Exception:
            pass

    # ---------------------------------------------------------------- 响应式
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.__applyResponsive()

    @staticmethod
    def __clamp(value: int, low: int, high: int) -> int:
        return max(low, min(high, value))

    def __applyResponsive(self):
        """按视口尺寸重排

        高度：面板高度不再写死像素，一律取视口高度的百分比再夹上下限 ——
        1080 高的屏上生涯块 124px 才不显空，728 高上 92px 才不挤。
        宽度：先砍「值得知道」的列（补刀 / 评分 / 统计文案），再砍说明文字。
        """
        if not hasattr(self, '_OverviewInterface__careerPanel'):
            return

        h = self.viewport().height()
        w = self.viewport().width()
        if h < 120 or w < 200:
            return

        # ── 高度 ──
        # 设计稿 840 高的画布上：状态条 34 / 生涯 125 / 改动 256（5 行）/ 今日 258 / 快捷 56
        # 比例换算成当前视口高度，保证任何窗口下都和稿子同一个观感
        career = self.__clamp(int(h * 0.148), 112, 132)
        self.__careerPanel.setFixedHeight(career)

        # 改动面板：44px 一行，840 高时 5 行；1080 高时 6 行
        rows = self.__clamp(int(h / 168 + 0.5), 4, 7)
        if rows != self.__noticeRows:
            self.__noticeRows = rows
            self.__renderPatchNotes()
        noticeH = 34 + rows * 44 + 2
        self.__noticePanel.setFixedHeight(noticeH)

        # 今日对战：高度不再按公式算 —— 左列用 stretch=1 让它吃掉剩余空间。
        # 原公式 `h - 32 - 34 - 12 - career - 12 - noticeH - 12 - 56` 的间距账
        # 比 Qt 实际生效的间距少一档 12px（0 高 spacer 和相邻 spacing 合并），
        # 文档因此恒比视口高 12px、右缘永远挂着一条滚动条。改成 stretch 后
        # 行数自适应 __fitActivityRows 依旧按 panel.height() 反推，链路不变。
        self.__todayPanel.setMinimumHeight(150)

        # 右列：矮屏收一点最小高，免得两栏互相挤
        self.__recordsPanel.setMinimumHeight(210 if h < 700 else 260)
        self.__champPanel.setMinimumHeight(140 if h < 700 else 170)

        # [04] / [05] 的行数都要等布局落定才知道面板多高，排到下一轮事件循环再算。
        # 之前用「视口高 * 0.4」估常用英雄面板，估出来比实际高一截，
        # 最后两行和分页条会被裁掉
        QTimer.singleShot(0, self.__fitRecordRows)
        QTimer.singleShot(0, self.__fitChampRows)
        QTimer.singleShot(0, self.__fitActivityRows)

        # ── 宽度 ──
        # viewport 宽度是逻辑像素。窗口最小 1280、导航展开时视口约 1089，
        # 断点留 15px 余量，避免在最小窗口边界反复翻档（原来贴着 1090，
        # 窗口在 1280/1281 之间拖一下列就闪一次）
        narrow = w < 1104
        veryNarrow = w < 1000

        for row in self.__recordRows:
            row.setCompact(narrow)

        self.__recordsPager.setCompact(veryNarrow)
        self.__activityPager.setCompact(veryNarrow)
        self.__champPager.setCompact(veryNarrow)
        # 窄窗口先收起「对局结束自动刷新」；圆点要跟着一起走，
        # 只藏文字会剩一颗孤零零的绿点
        self.__autoLabel.setVisible(not narrow)
        self.__autoDot.setVisible(not narrow)

        self.__compact = narrow

        # 表头和数据列同进同退（窄屏要藏两列：补刀 + 时长）
        for name in ('补刀', '时长'):
            col = self.__colHeaders.get(name)
            if col is not None:
                col.setVisible(not narrow)

        # 窄屏把「5 胜 4 负」压成「5-4」，四个指标才不打架
        if getattr(self, '_OverviewInterface__recentRecord', None):
            wins, losses = self.__recentRecord
            self.__statRecent.setValue(self.__recentText(wins, losses))

    def __recentText(self, wins: int, losses: int) -> str:
        """「6胜 4负」：数字 18px，单位压到 12px 弱灰（设计稿 .metric 的写法）

        数字和单位之间不留空格 —— 最小窗口（1280，导航展开）下每个指标只有
        108px，「4 胜 5 负」要多花 18px，会把「胜」字挤掉。
        """
        unit = f"font-size:12px; color:{color('textMuted')}"
        return (f"{wins}<span style='{unit}'>胜</span> "
                f"{losses}<span style='{unit}'>负</span>")

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            if obj is getattr(self, '_OverviewInterface__recordsPanel', None):
                self.__fitRecordRows()
            elif obj is getattr(self, '_OverviewInterface__todayPanel', None):
                self.__fitActivityRows()

        return super().eventFilter(obj, event)

    def __fitRecordRows(self):
        """按 [04] 面板的实际高度决定一屏放几行

        固定 10 行时，1080 以上的窗口每页下面会空出一条（36px 起）；
        这里按「面板高 - 表头 - 列表头 - 分页条」反推，能放几行放几行。
        """
        panel = getattr(self, '_OverviewInterface__recordsPanel', None)
        pager = getattr(self, '_OverviewInterface__recordsPager', None)
        if panel is None or pager is None:
            return

        body = panel.height() - 30 - 1          # 标题行 30 + 底边 1
        available = body - 20 - pager.height()
        rows = self.__clamp(available // 38, 6, 14)
        if rows != pager.perPage():
            pager.setPerPage(rows)
            self.__renderRecords()

    def __fitChampRows(self):
        """按 [05] 面板的实际高度决定一屏放几行

        面板高度是 7:3 分出来的，跟视口高不是固定比例，只能等布局算完再反推：
        标题行 30 + 底边 1 + 分页条，剩下的按 38px 一行。
        """
        panel = getattr(self, '_OverviewInterface__champPanel', None)
        pager = getattr(self, '_OverviewInterface__champPager', None)
        if panel is None or pager is None:
            return

        body = panel.height() - 30 - 1
        available = body - pager.height()
        rows = self.__clamp(available // 38, 3, 8)
        if rows != pager.perPage():
            pager.setPerPage(rows)
            self.__renderChampions()

    def __fitActivityRows(self):
        """按 [03] 好友动态面板的实际高度决定一屏放几个人

        高度是「视口高减掉生涯 / 改动 / 快捷行」剩下的，窗口一矮就只剩两百
        出头 —— 固定 4 人时第 4 行会被裁掉（4×58 + 标题 30 + 分页条 24 = 286，
        而 1280×720 上面板只有 238）。按实际高度反推，至少留 2 人。
        """
        panel = getattr(self, '_OverviewInterface__todayPanel', None)
        pager = getattr(self, '_OverviewInterface__activityPager', None)
        if panel is None or pager is None:
            return

        body = panel.height() - 30 - 1
        available = body - pager.height()
        rows = self.__clamp(available // FriendActivityRow.HEIGHT, 2, 6)
        if rows != pager.perPage():
            pager.setPerPage(rows)
            self.__renderActivity()

    # ---------------------------------------------------------------- 其它
    def setLoadingPageEnabled(self, enable: bool):
        """保留接口名，总览页用骨架文案代替转圈，不做整页遮挡"""
        pass

    def refresh(self):
        self.refreshRequested.emit()

    def detailContext(self) -> list:
        """「我的战绩」当前筛选出的全部场次，给详情浮层做上一场 / 下一场"""
        return list(self.__records)

    def reloadPatchNotes(self, force: bool = False):
        """外部（主窗口刷新、切回总览页）要求更新版本改动

        默认走缓存优先（45 分钟内直接命中）；`force=True` 时绕过缓存，
        用于用户主动点刷新。
        """
        self.__loadPatchNotes(force)

    def stopLoader(self):
        """退出时收掉公告线程

        requests 的阻塞读没法优雅中断，所以先等一个网络超时周期；
        还没退才 terminate —— 和主窗口处理其它监听线程的策略保持一致。
        """
        loader = self.__patchLoader
        if loader is None or not loader.isRunning():
            return

        if not loader.wait(1500):
            loader.terminate()
            loader.wait(300)
