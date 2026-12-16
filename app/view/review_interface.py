# coding:utf-8
"""赛后复盘（一级页）

弹窗适合“顺手看一眼”，复盘要反复点、来回比，所以做成一级页：左边选对局、
右边看图，图是主视觉。

页面自己不做数据加工，全部走 `app/lol/review.buildReview`：弹窗和页面吃同一份数据，
两边的数字才不会各说各话。
"""
import asyncio

from PyQt5.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                             QToolButton, QVBoxLayout, QWidget)
from qasync import asyncSlot

from app.common.config import cfg
from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.motion import HoverFade
from app.common import theme
from app.components.review_chart import SERIES, ReviewChart
from app.components.seraphine_interface import SeraphineInterface
from app.lol.connector import connector
from app.lol.review import buildReview, fightBands
from app.lol.tools import parseGameRows
from app.components.review_widgets import EventStrip, ReviewRow

LIST_W = 288
ROW_H = 52

# 对位筛选：界面写中文，行里存的是 LCU 的 lane
LANES = (('上单', 'TOP'), ('打野', 'JUNGLE'), ('中单', 'MIDDLE'),
         ('AD', 'BOTTOM'), ('辅助', 'UTILITY'))

# 十人表的排序：默认按对位（上/野/中/AD/辅）排，两边同路对齐着看；
# 其余按数值从高到低。键名同时给排序函数和菜单用。
SORT_OPTIONS = (
    ('lane', '对位顺序'),
    ('gold', '经济'),
    ('damage', '输出'),
    ('taken', '承伤'),
    ('participation', '参团'),
    ('score', '评分'),
)

SORT_FIELDS = {
    'gold': 'goldEarned',
    'damage': 'totalDamageDealtToChampions',
    'taken': 'totalDamageTaken',
    'participation': 'killParticipation',
    'score': 'score',
}

LANE_ORDER = {code: index for index, (_label, code) in enumerate(LANES)}


def sortPlayerRows(rows, key: str = 'lane') -> list:
    """十人表排序：对位顺序，或按经济/输出/承伤/参团/评分从高到低

    只排一队内部的行，蓝红两列用同一个 key，保证同一行还是同一路对位。
    数值相同按分路、再按评分名次兜底，顺序稳定。
    """
    rows = list(rows or [])

    if key == 'lane':
        return sorted(rows, key=lambda row: (
            LANE_ORDER.get(str(row.get('position') or row.get('lane')
                               or '').upper(), len(LANES)),
            row.get('rank') or 99))

    field = SORT_FIELDS.get(key)

    if field is None:
        return rows

    def value(row):
        try:
            return float(row.get(field) or 0)
        except (TypeError, ValueError):
            return 0.0

    return sorted(rows, key=lambda row: (
        -value(row),
        LANE_ORDER.get(str(row.get('position') or row.get('lane')
                           or '').upper(), len(LANES)),
        row.get('rank') or 99))


def buttonStyle(size: int = 12, radius: int = 8, primary: bool = False) -> str:
    """页面里所有按钮的统一外观

    踩过的坑：手写 QSS 时漏掉 `font-size`，按钮就继承应用默认字号（9~10px），
    再被固定的宽高挤一下，字就小到看不清甚至被省略成「上一场…」。
    集中在一个函数里写，字号不会再漏。
    """
    if primary:
        base = (f"color: {color('textOnBrand')}; background: {color('brand')};"
                f" border: 1px solid transparent;")
        hover = f"background: {color('brandMuted')};"
    else:
        base = (f"color: {color('textSub')}; background: {color('chipBg')};"
                f" border: 1px solid {color('line')};")
        hover = f"color: {color('text')}; background: {color('hover')};"

    return (f"QPushButton {{ {base} border-radius: {radius}px;"
            f" padding: 0 12px; font-size: {size}px; }}"
            f"QPushButton:hover {{ {hover} }}"
            f"QPushButton:checked {{ color: {color('brand')};"
            f" background: {color('chipBg')};"
            f" border: 1px solid {color('borderStrong')}; }}"
            f"QPushButton:disabled {{ color: {color('textMuted')}; }}")


def toolButtonStyle(size: int = 12) -> str:
    """带下拉箭头的筛选按钮：和普通按钮同一套外观，只是多一个 ▾"""
    return (f"QToolButton {{ color: {color('textSub')};"
            f" background: {color('chipBg')}; border: 1px solid {color('line')};"
            f" border-radius: 13px; padding: 0 12px; font-size: {size}px; }}"
            f"QToolButton:hover {{ color: {color('text')};"
            f" background: {color('hover')}; }}"
            f"QToolButton::menu-indicator {{ image: none; width: 0; }}")


def menuStyle(size: int = 12) -> str:
    """筛选下拉的菜单外观：和卡片同色、圆角，别用系统默认灰"""
    return (f"QMenu {{ background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: 10px;"
            f" padding: 6px; font-size: {size}px; }}"
            f"QMenu::item {{ color: {color('textSub')}; padding: 6px 20px;"
            f" border-radius: 6px; }}"
            f"QMenu::item:selected {{ color: {color('text')};"
            f" background: {color('hover')}; }}"
            f"QMenu::separator {{ height: 1px; background: {color('line')};"
            f" margin: 4px 8px; }}")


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


class MapFloatWindow(QWidget):
    """可拖到主窗口外面的小地图浮窗

    做成顶层工具窗口（Qt.Tool）：父窗口之上的浮层、可以移出客户区，
    跟着主窗口一起最小化/关闭、一起平移（主窗口拖到哪它跟到哪，
    相对位置由用户自己拖出来的偏移量决定）。位置记在 cfg 里，下次进来还原。
    """

    picked = pyqtSignal(str)
    hovered = pyqtSignal(str)

    MIN_SIZE = (280, 320)
    DEFAULT_SIZE = (360, 420)

    def __init__(self, owner):
        super().__init__(owner, Qt.Tool | Qt.FramelessWindowHint)

        self.setObjectName('reviewMapFloat')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f"QWidget#reviewMapFloat {{ background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: 12px; }}")
        self.setMinimumSize(*self.MIN_SIZE)
        self.resize(*self.DEFAULT_SIZE)
        self.setMouseTracking(True)

        self.__dragOffset = None

        # 拖动结束后立刻写盘：万一用户直接结束进程（任务管理器 / Alt+F4），
        # 也还有 hideEvent 兜着；但拖动中途就被强杀时，这 500ms 的防抖
        # 能让最后停留的位置先落盘
        self.__saveTimer = QTimer(self)
        self.__saveTimer.setSingleShot(True)
        self.__saveTimer.setInterval(500)
        self.__saveTimer.timeout.connect(self.__saveGeometry)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 0, 0)
        header.setSpacing(6)

        title = QLabel('小地图', self)
        title.setStyleSheet(f"color: {color('textSub')}; " + font(11, bold=True))
        header.addWidget(title)
        header.addStretch(1)

        self.__closeButton = QPushButton('✕', self)
        self.__closeButton.setCursor(Qt.PointingHandCursor)
        self.__closeButton.setFixedSize(22, 22)
        self.__closeButton.setToolTip('收起小地图（下次进复盘还会出来）')
        self.__closeButton.setStyleSheet(
            f"QPushButton {{ color: {color('textMuted')}; background: transparent;"
            f" border: none; border-radius: 11px; font-size: 12px; }}"
            f"QPushButton:hover {{ color: {color('text')};"
            f" background: {color('hover')}; }}")
        self.__closeButton.clicked.connect(self.hide)
        header.addWidget(self.__closeButton)
        layout.addLayout(header)

        from app.components.review_widgets import MinimapPanel

        self.panel = MinimapPanel(self)
        self.panel.setMinimumSize(240, 240)
        self.panel.picked.connect(self.picked.emit)
        self.panel.hovered.connect(self.hovered.emit)
        layout.addWidget(self.panel, 1)

        hint = QLabel('按住拖动 · 点地图上的点定位事件', self)
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
        layout.addWidget(hint)

    # ---- 数据 ----
    def setData(self, events, players):
        self.panel.setData(events, players)

    def setSelection(self, eventId):
        self.panel.setSelection(eventId)

    # ---- 位置 ----
    def showAtDefault(self):
        self.setGeometry(self.__targetGeometry())
        self.show()
        self.raise_()

    def __ownerWidget(self):
        owner = self.parent()

        return owner.window() if owner is not None else None

    def __targetGeometry(self):
        """还原上次位置

        坐标记的是「相对主窗口的偏移」（dx,dy,w,h）：主窗口自己会恢复上次
        的位置/尺寸，如果记绝对坐标，主窗口一挪小地图就跟不上，看起来像
        没记住。老的绝对坐标（ReviewMapGeometry）还在，读不到偏移时兜底。
        """
        width, height = self.DEFAULT_SIZE
        owner = self.__ownerWidget()
        base = owner.pos() if owner is not None else QPoint(0, 0)

        saved = str(cfg.get(cfg.reviewMapOffset) or '')
        legacy = str(cfg.get(cfg.reviewMapGeometry) or '')
        x = y = None

        if saved:
            try:
                dx, dy, width, height = [int(part) for part in saved.split(',')]
                x = base.x() + dx
                y = base.y() + dy
            except (TypeError, ValueError):
                x = y = None

        if x is None and legacy:
            try:
                x, y, width, height = [int(part)
                                       for part in legacy.split(',')]
            except (TypeError, ValueError):
                x = y = None

        width = max(self.MIN_SIZE[0], width)
        height = max(self.MIN_SIZE[1], height)

        if x is not None and y is not None:
            rect = QRectF(x, y, width, height).toRect()
            # 只要还能在任意一块屏幕上露出足够一片就原样放回；
            # 整块出屏（拔了副屏、换了分辨率）才落到主窗口右侧
            visible = any(
                screen.availableGeometry().intersected(rect).width() >= 80
                and screen.availableGeometry().intersected(rect).height() >= 80
                for screen in QApplication.screens())

            if visible:
                return rect

        area = QApplication.primaryScreen().availableGeometry() \
            if QApplication.primaryScreen() else QRectF(0, 0, 1920, 1080)
        baseRect = owner.geometry() if owner is not None else area.toRect()
        x = max(area.left() - width + 60,
                min(baseRect.right() - width - 40, area.right() - 60))
        y = max(area.top(),
                min(baseRect.top() + 120, area.bottom() - 60))
        return QRectF(x, y, width, height).toRect()

    def __saveGeometry(self):
        rect = self.geometry()
        owner = self.__ownerWidget()
        base = owner.pos() if owner is not None else QPoint(0, 0)
        cfg.set(cfg.reviewMapOffset,
                f'{rect.x() - base.x()},{rect.y() - base.y()},'
                f'{rect.width()},{rect.height()}')

        # 老字段继续写，方便回滚旧版本时至少还有个绝对坐标
        cfg.set(cfg.reviewMapGeometry,
                f'{rect.x()},{rect.y()},{rect.width()},{rect.height()}')

    def hideEvent(self, event):
        self.__saveGeometry()
        super().hideEvent(event)

    def moveEvent(self, event):
        """自己拖动、或被主窗口带着平移，都算位置变化 —— 防抖 500ms 落盘"""
        super().moveEvent(event)

        if self.isVisible():
            self.__saveTimer.start()

    # ---- 拖动 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.__dragOffset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.__dragOffset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self.__dragOffset)
            event.accept()
            return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.__dragOffset is not None:
            self.__dragOffset = None
            self.__saveGeometry()
            event.accept()
            return

        super().mouseReleaseEvent(event)


class PlayerSwitchPopup(QFrame):
    """「切换」弹出层：回到我 + 本局十人（可折叠）+ 关注列表 + 名字搜索

    复盘时最常切的是这一局的九个人，所以本局十人排在关注列表上面，但默认
    收起 —— 十个人一展开就把关注列表挤出可视区。想看就点开，标题里写着人数。
    """

    picked = pyqtSignal(dict)
    searchRequested = pyqtSignal(str)

    WIDTH = 320
    LIST_HEIGHT = 260

    def __init__(self, parent, rows, title='切换查看的人', selfInfo=None,
                 selfIsCurrent=False):
        super().__init__(parent, Qt.Popup)

        self.setObjectName('switchPopup')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(self.WIDTH)
        self.setStyleSheet(
            f"QFrame#switchPopup {{ background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: 12px; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        head = QLabel(title, self)
        head.setStyleSheet(f"color: {color('text')}; " + font(12, bold=True))
        layout.addWidget(head)

        # 「回到我」放在最上面：切到别人之后就靠它，不能让人翻列表找自己
        selfInfo = selfInfo or {}

        if selfInfo.get('puuid'):
            backText = selfInfo.get('name') or '我'
            back = QPushButton(f'回到我（{backText}）', self)
            back.setCursor(Qt.PointingHandCursor)
            back.setFixedHeight(30)
            back.setEnabled(not selfIsCurrent)
            back.setStyleSheet(
                f"QPushButton {{ color: {color('text')};"
                f" background: {color('chipBg')}; border: none;"
                f" border-radius: 8px; padding: 0 10px; font-size: 12px;"
                f" text-align: left; }}"
                f"QPushButton:hover {{ background: {color('hover')}; }}"
                f"QPushButton:disabled {{ color: {color('textMuted')};"
                f" background: transparent; }}")
            back.clicked.connect(
                lambda _checked=False, info=selfInfo: self.picked.emit(info))
            layout.addWidget(back)

        searchRow = QHBoxLayout()
        searchRow.setContentsMargins(0, 0, 0, 0)
        searchRow.setSpacing(8)

        self.searchEdit = QLineEdit(self)
        self.searchEdit.setPlaceholderText('名字#编号，回车搜索')
        self.searchEdit.setFixedHeight(30)
        self.searchEdit.setStyleSheet(
            f"QLineEdit {{ color: {color('text')}; background: {color('bg1')};"
            f" border: 1px solid {color('line')}; border-radius: 8px;"
            f" padding: 0 10px; font-size: 12px; }}")
        self.searchEdit.returnPressed.connect(self.__submitSearch)
        searchRow.addWidget(self.searchEdit, 1)

        searchButton = QPushButton('搜索', self)
        searchButton.setCursor(Qt.PointingHandCursor)
        searchButton.setFixedHeight(30)
        searchButton.setStyleSheet(buttonStyle(12, 8, primary=True))
        searchButton.clicked.connect(self.__submitSearch)
        searchRow.addWidget(searchButton)
        layout.addLayout(searchRow)

        self.message = QLabel('', self)
        self.message.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        self.message.hide()
        layout.addWidget(self.message)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setFixedHeight(self.LIST_HEIGHT)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setStyleSheet('background: transparent;')
        scroll.setStyleSheet(
            "QScrollBar:vertical { background: transparent; width: 8px;"
            " margin: 0; border: none; }"
            f"QScrollBar::handle:vertical {{ background: {color('borderStrong')};"
            " min-height: 28px; border-radius: 4px; margin: 1px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical"
            " { height: 0; border: none; background: transparent; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical"
            " { background: transparent; }")

        host = QWidget()
        host.setStyleSheet('background: transparent;')
        hostLayout = QVBoxLayout(host)
        hostLayout.setContentsMargins(0, 0, 0, 0)
        hostLayout.setSpacing(2)

        self.__addSection(hostLayout, '本局十人', rows, host, collapsible=True)
        self.__addSection(hostLayout, '我的关注', self.__favorites(), host)
        hostLayout.addStretch(1)

        scroll.setWidget(host)
        layout.addWidget(scroll)
        theme.registerQssRoot(self)
        self.adjustSize()

    @staticmethod
    def __favorites():
        from app.common import favorites

        items = []

        for item in (favorites.load() or [])[:60]:
            name = item.get('name') or item.get('gameName') or ''
            tag = item.get('tagLine') or ''
            items.append({'puuid': item.get('puuid') or '',
                          'name': name,
                          'tagLine': tag,
                          'championName': ''})

        return [item for item in items if item['puuid']]

    def __addSection(self, layout, title, rows, parent, collapsible=False):
        if not rows:
            return

        # 可折叠的段：标题做成按钮（右侧带 ▸/▾），身体默认收起
        if collapsible:
            arrow = '▸'
            label = QPushButton(f'{arrow} {title} · {len(rows)} 人', parent)
            label.setCursor(Qt.PointingHandCursor)
            label.setFixedHeight(26)
            label.setStyleSheet(
                f"QPushButton {{ color: {color('textSub')}; background: transparent;"
                f" border: none; padding: 0 4px; font-size: 11px;"
                f" font-weight: 600; text-align: left; }}"
                f"QPushButton:hover {{ color: {color('text')}; }}")
        else:
            arrow = ''
            label = QLabel(title, parent)
            label.setStyleSheet(
                f"color: {color('textMuted')}; " + font(10, bold=True))

        layout.addWidget(label)

        body = QWidget(parent)
        body.setStyleSheet('background: transparent;')
        bodyLayout = QVBoxLayout(body)
        bodyLayout.setContentsMargins(0, 0, 0, 0)
        bodyLayout.setSpacing(2)

        for row in rows:
            name = row.get('name') or ''
            tag = row.get('tagLine') or ''
            champion = row.get('championName') or ''
            text = f'{name} #{tag}' if tag else name

            if champion:
                text = f'{text} · {champion}'

            item = QPushButton(text, body)
            item.setCursor(Qt.PointingHandCursor)
            item.setFixedHeight(30)
            item.setStyleSheet(
                f"QPushButton {{ color: {color('textSub')}; background: transparent;"
                f" border: none; border-radius: 8px; padding: 0 8px;"
                f" font-size: 12px; text-align: left; }}"
                f"QPushButton:hover {{ color: {color('text')};"
                f" background: {color('hover')}; }}")
            item.clicked.connect(
                lambda _checked=False, info=row: self.picked.emit(info))
            bodyLayout.addWidget(item)

        layout.addWidget(body)

        if collapsible:
            body.hide()

            def toggle(checked=False, body=body, label=label, arrow=arrow,
                       title=title, count=len(rows)):
                shown = not body.isVisible()
                body.setVisible(shown)
                label.setText(
                    f"{'▾' if shown else arrow} {title} · {count} 人")

            label.clicked.connect(toggle)

    def __submitSearch(self):
        text = self.searchEdit.text().strip()

        if not text:
            return

        if '#' not in text:
            self.message.setText('要带编号：名字#编号')
            self.message.show()
            return

        self.message.hide()
        self.searchRequested.emit(text)


def comparisonSeries(review, targets, lanes=(), focusName=''):
    """过滤后坐标系换数据：看哪几个人，就画那几个人的经济/经验

    选「对位」或「只看某人」时，把这几个人的同分路对手也算进来，
    画的是对位两人的差（打野 vs 打野），而不是继续看两队总量 ——
    否则曲线是整局全队、事件条却是过滤后的，两个东西对不上。
    返回 `(series, caption)`；拼不出曲线时 `series` 是 None。
    """
    rows = (review.get('blue') or []) + (review.get('red') or [])
    targeted = [row for row in rows if row.get('puuid') in targets]

    if not targeted:
        return None, ''

    positions = {row.get('position') for row in targeted
                 if row.get('position')}

    if positions:
        picked = [row for row in rows if row.get('position') in positions]
        if lanes:
            names = '、'.join(title for title, lane in LANES
                              if lane in positions)
            caption = f'{names}对位'
        else:
            name = focusName or '某人'
            title = next((title for title, lane in LANES
                          if lane in positions), '')
            caption = f'{name} · {title}对位' if title else f'{name} · 对位'
    else:
        picked = targeted
        caption = focusName or '所选玩家'

    blue = [row.get('participantId') for row in picked
            if row.get('teamId') == 100]
    red = [row.get('participantId') for row in picked
           if row.get('teamId') == 200]
    frames = review.get('playerSeries') or {}

    # 只有一边（分路没判出来，找不到对手）就不换曲线了：一条线没有「差」
    if not blue or not red or not frames:
        return None, ''

    def load(pid):
        return {point['minute']: point for point in frames.get(pid) or []}

    blueTracks = [load(pid) for pid in blue]
    redTracks = [load(pid) for pid in red]
    minutes = sorted({minute for track in blueTracks + redTracks
                      for minute in track})

    if not minutes:
        return None, ''

    result = []

    for minute in minutes:
        blueGold = sum((track.get(minute) or {}).get('gold') or 0
                       for track in blueTracks)
        redGold = sum((track.get(minute) or {}).get('gold') or 0
                      for track in redTracks)
        blueXp = sum((track.get(minute) or {}).get('xp') or 0
                     for track in blueTracks)
        redXp = sum((track.get(minute) or {}).get('xp') or 0
                    for track in redTracks)
        stamp = next(((track.get(minute) or {}).get('t')
                      for track in blueTracks + redTracks
                      if (track.get(minute) or {}).get('t')), 0)
        result.append({
            'minute': minute,
            't': stamp,
            'blue': blueGold,
            'red': redGold,
            'delta': blueGold - redGold,
            'xpBlue': blueXp,
            'xpRed': redXp,
            'xpDelta': blueXp - redXp,
        })

    return result, caption


class ReviewInterface(SeraphineInterface):
    """赛后复盘页"""

    # 十人表里点某一行：请求主窗口跳到这个人的生涯页
    careerRequested = pyqtSignal(str)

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
        # 过滤：只看某个人（puuid）或某几路对位（lane）。两者互斥，
        # 同时开的话没人看得懂「既是我又是打野」之外的语义。
        self.__focusPuuid = ''
        self.__focusName = ''
        self.__lanes = set()
        self.__filterInstalled = False
        self.__filteredEvents = []
        self.__turnPending = False
        self.__ownerWindow = None
        self.__switchPopup = None
        # 「我是谁」单独存：切换查看别人时 __puuid 会变，回到我必须还认得出
        self.__selfPuuid = ''
        self.__selfName = ''
        # 鼠标当前停在哪条事件上：曲线节点、下方卡片、小地图四处共用一个
        self.__hoverEventId = ''
        # 十人表排序：对位顺序为默认；可选经济/输出/承伤/参团/评分
        self.__sortKey = 'lane'
        self.__sortActions = {}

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
        self.playerLabel.setStyleSheet(f"color: {color('textSub')}; " + font(13))
        titleRow.addWidget(self.playerLabel)

        self.switchButton = QPushButton('切换', head)
        self.switchButton.setCursor(Qt.PointingHandCursor)
        self.switchButton.setFixedHeight(26)
        self.switchButton.setStyleSheet(buttonStyle(12, 13))
        self.switchButton.clicked.connect(self.__openSwitchPopup)
        titleRow.addWidget(self.switchButton)

        self.refreshButton = QPushButton('刷新', head)
        self.refreshButton.setCursor(Qt.PointingHandCursor)
        self.refreshButton.setFixedHeight(26)
        self.refreshButton.setStyleSheet(buttonStyle(12, 13))
        self.refreshButton.setToolTip('重新拉当前这个人的最近对局')
        self.refreshButton.clicked.connect(self.refresh)
        titleRow.addWidget(self.refreshButton)

        titleRow.addStretch(1)

        self.resultLabel = QLabel('', head)
        self.resultLabel.setStyleSheet(f"color: {color('textSub')}; " + mono(10))
        titleRow.addWidget(self.resultLabel)

        self.prevButton = QPushButton('上一场', head)
        self.nextButton = QPushButton('下一场', head)

        for button in (self.prevButton, self.nextButton):
            # 只给下限、不写死宽度：72px 装不下「上一场」+ 内边距时 Qt 会
            # 直接省略成「上一场…」，这也是之前那三条灰条的来源
            button.setMinimumWidth(82)
            button.setFixedHeight(30)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(buttonStyle(12, 9))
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
            button.setFixedHeight(26)
            button.setStyleSheet(
                f"QPushButton {{ color: {color('textMuted')};"
                f" background: transparent; border: 1px solid transparent;"
                f" border-radius: 13px; padding: 0 12px; font-size: 12px; }}"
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

        # ---- 过滤条：只看某人 / 对位（可多选）
        filterRow = QHBoxLayout()
        filterRow.setContentsMargins(0, 0, 0, 0)
        filterRow.setSpacing(8)

        self.focusButton = QToolButton(chartBox)
        self.focusButton.setText('全部事件')
        self.focusButton.setCursor(Qt.PointingHandCursor)
        self.focusButton.setFixedHeight(26)
        self.focusButton.setPopupMode(QToolButton.InstantPopup)
        self.focusButton.setStyleSheet(toolButtonStyle())

        self.laneButton = QToolButton(chartBox)
        self.laneButton.setText('对位 · 全部')
        self.laneButton.setCursor(Qt.PointingHandCursor)
        self.laneButton.setFixedHeight(26)
        self.laneButton.setPopupMode(QToolButton.InstantPopup)
        self.laneButton.setStyleSheet(toolButtonStyle())

        for button in (self.focusButton, self.laneButton):
            filterRow.addWidget(button)

        self.filterHint = QLabel('', chartBox)
        self.filterHint.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        filterRow.addWidget(self.filterHint)
        filterRow.addStretch(0)
        tabs.addLayout(filterRow)
        chartLayout.addLayout(tabs)

        self.chart = ReviewChart(chartBox)
        self.chart.setMinimumHeight(320)
        self.chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.chart.picked.connect(self.__onPickMinute)
        self.chart.eventPicked.connect(self.__syncSelection)
        # 曲线节点悬停：下方卡片、小地图跟着亮（点位与下方对得上）
        self.chart.eventHovered.connect(self.__onHoverEvent)
        chartLayout.addWidget(self.chart, 1)
        rightLayout.addWidget(chartBox, 1)

        self.strip = EventStrip(right)
        # 卡片 78 高 + 描边：给 96 才不会把下沿切掉（之前给 74，卡片下半截被挡）
        self.strip.setMinimumHeight(96)
        self.strip.setMaximumHeight(96)
        self.strip.picked.connect(self.__onPickEvent)
        self.strip.hovered.connect(self.__onHoverEvent)
        rightLayout.addWidget(self.strip)

        tables = QWidget(right)
        tableWrap = QVBoxLayout(tables)
        tableWrap.setContentsMargins(0, 0, 0, 0)
        tableWrap.setSpacing(2)

        # 排序条：紧挨着十人表右上方，两个阵营列共用同一个排序
        sortRow = QHBoxLayout()
        sortRow.setContentsMargins(0, 0, 0, 0)
        sortRow.setSpacing(8)
        sortRow.addStretch(1)

        sortLabel = QLabel('排序', tables)
        sortLabel.setStyleSheet(f"color: {color('textSub')}; " + font(11))
        sortRow.addWidget(sortLabel)

        self.sortButton = QToolButton(tables)
        self.sortButton.setText('对位顺序')
        self.sortButton.setCursor(Qt.PointingHandCursor)
        self.sortButton.setFixedHeight(26)
        self.sortButton.setPopupMode(QToolButton.InstantPopup)
        self.sortButton.setStyleSheet(toolButtonStyle(11))
        sortRow.addWidget(self.sortButton)
        tableWrap.addLayout(sortRow)

        tableLayout = QHBoxLayout()
        tableLayout.setContentsMargins(0, 0, 0, 0)
        tableLayout.setSpacing(14)

        self.blueBox, self.blueRows = self.__buildTable(tables, '蓝方')
        self.redBox, self.redRows = self.__buildTable(tables, '红方')
        tableLayout.addWidget(self.blueBox, 1)
        tableLayout.addWidget(self.redBox, 1)
        tableWrap.addLayout(tableLayout)
        rightLayout.addWidget(tables)

        bodyLayout.addWidget(right, 1)
        root.addWidget(body, 1)

        self.setWidget(content)
        self.__onSeries('diff')
        self.__buildMinimap()
        self.__buildFilterMenus()

    # ------------------------------------------------------------------ 地图浮窗
    def __buildMinimap(self):
        """小地图做成独立浮窗

        页内控件做不到「拖到主窗口外面」——只要它还是子控件，就被父窗口的
        客户区裁掉。所以换成 `Qt.Tool` 顶层窗口：始终浮在主窗口之上，
        可以拖到屏幕任何位置；进复盘显示、离开收起、主窗口最小化跟着藏。
        """
        self.minimapWindow = MapFloatWindow(self)
        # 从地图/曲线选过来的：卡片要滚到正中（用户自己点卡片时不滚）
        self.minimapWindow.picked.connect(self.__syncSelection)
        self.minimapWindow.hovered.connect(self.__onHoverEvent)
        self.minimap = self.minimapWindow.panel

    def __buildTable(self, parent, title):
        box = QWidget(parent)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        # 阵营用颜色标出来：只靠文字「蓝方 / 红方」要读字才能分清谁是谁
        tone = color('brand') if title == '蓝方' else color('red')
        head = QLabel(f'{title} · 伤害 / 承伤 / 参团', box)
        head.setStyleSheet(
            f"color: {tone}; border-left: 2px solid {tone}; padding-left: 6px; "
            + font(9, True))
        layout.addWidget(head)

        rows = QVBoxLayout()
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(2)
        layout.addLayout(rows)
        layout.addStretch(1)
        return box, rows

    # ------------------------------------------------------------------ 数据
    # ------------------------------------------------------------------ 过滤
    def __buildFilterMenus(self):
        from PyQt5.QtWidgets import QMenu

        self.focusMenu = QMenu(self.focusButton)
        self.focusMenu.setStyleSheet(menuStyle())
        self.focusButton.setMenu(self.focusMenu)

        self.laneMenu = QMenu(self.laneButton)
        self.laneMenu.setStyleSheet(menuStyle())
        self.laneButton.setMenu(self.laneMenu)

        self.sortMenu = QMenu(self.sortButton)
        self.sortMenu.setStyleSheet(menuStyle(11))
        self.sortButton.setMenu(self.sortMenu)

        for key, label in SORT_OPTIONS:
            action = self.sortMenu.addAction(
                label, lambda k=key: self.__onSortChosen(k))
            action.setCheckable(True)
            self.__sortActions[key] = action

        self.__syncSortMenu()
        self.__refreshFilterMenus()

    def __syncSortMenu(self):
        for key, action in self.__sortActions.items():
            action.setChecked(key == self.__sortKey)

    def __onSortChosen(self, key):
        if key == self.__sortKey:
            return

        self.__sortKey = key
        label = dict(SORT_OPTIONS).get(key, '对位顺序')
        self.sortButton.setText(label)
        self.__syncSortMenu()

        if self.__review:
            self.__rebuildPlayerRows()

    def __refreshFilterMenus(self):
        from PyQt5.QtWidgets import QMenu

        self.focusMenu.clear()
        self.focusMenu.addAction('全部事件', lambda: self.__onFocusChosen('', ''))

        me = (self.__review or {}).get('me') or {}

        if me.get('puuid'):
            self.focusMenu.addAction(
                f"只看我（{me.get('name') or ''}）",
                lambda: self.__onFocusChosen(me.get('puuid'), me.get('name') or '我'))

        rows = ((self.__review or {}).get('blue') or []) + \
               ((self.__review or {}).get('red') or [])

        if rows:
            self.focusMenu.addSeparator()

            for row in rows:
                puuid = row.get('puuid') or ''

                if not puuid or puuid == me.get('puuid'):
                    continue

                name = row.get('name') or ''
                champion = row.get('championName') or ''
                text = f'{name} · {champion}' if champion else name
                self.focusMenu.addAction(
                    text, lambda _c=False, p=puuid, n=name: self.__onFocusChosen(p, n))

        self.laneMenu.clear()

        for title, lane in LANES:
            action = self.laneMenu.addAction(title)
            action.setCheckable(True)
            action.setChecked(lane in self.__lanes)
            action.triggered.connect(
                lambda checked, code=lane: self.__toggleLane(code, checked))

        self.laneMenu.addSeparator()
        self.laneMenu.addAction('清除对位', self.__clearLanes)

    def __onFocusChosen(self, puuid, name):
        self.__focusPuuid = puuid or ''
        self.__focusName = name or ''
        self.__lanes = set()
        self.__syncFilterButtons()
        self.__applyFilter()

    def __toggleLane(self, lane, checked):
        if checked:
            self.__lanes.add(lane)
        else:
            self.__lanes.discard(lane)

        if self.__lanes:
            self.__focusPuuid = ''
            self.__focusName = ''

        self.__syncFilterButtons()
        self.__applyFilter()

    def __clearLanes(self):
        self.__lanes = set()
        self.__syncFilterButtons()
        self.__applyFilter()

    def __syncFilterButtons(self):
        if self.__focusPuuid:
            label = self.__focusName or '某人'
            self.focusButton.setText(f'只看 {label}')
        else:
            self.focusButton.setText('全部事件')

        if self.__lanes:
            names = '、'.join(
                title for title, lane in LANES if lane in self.__lanes)
            self.laneButton.setText(f'对位 · {names}')
        else:
            self.laneButton.setText('对位 · 全部')

        self.__refreshFilterMenus()

    def __filterPuuids(self):
        if self.__focusPuuid:
            return {self.__focusPuuid}

        if not self.__lanes:
            return set()

        rows = ((self.__review or {}).get('blue') or []) + \
               ((self.__review or {}).get('red') or [])
        return {row.get('puuid') for row in rows
                if row.get('puuid')
                and (row.get('position') or row.get('lane') or '') in self.__lanes}

    def __comparisonSeries(self, review, targets):
        return comparisonSeries(review, targets, self.__lanes, self.__focusName)

    @staticmethod
    def __touched(event):
        ids = {event.get('killer') or '', event.get('victim') or ''}
        ids.update(event.get('participants') or [])
        ids.discard('')
        return ids

    def __applyFilter(self):
        review = self.__review or {}

        if not review:
            return

        events = review.get('events') or []
        # 队伍色要跟着人走：blue/red 两份列表里的行本身没写 side，
        # 这里补上，卡片才能按阵营给名字和头像上色
        players = {}
        for team, rows in (('blue', review.get('blue') or []),
                           ('red', review.get('red') or [])):
            for row in rows:
                if row.get('puuid'):
                    players[row['puuid']] = dict(row, side=team)
        targets = self.__filterPuuids()
        hasMap = bool(review.get('timelineAvailable'))

        if not targets:
            self.chart.setFiltered()
            self.strip.setData(events, players)
            self.minimapWindow.setData(events, players)
            self.filterHint.setText('')
            self.__filteredEvents = events
            return

        filtered = [event for event in events
                    if self.__touched(event) & targets]

        # 目标点（龙/塔/水晶）没参与人字段，但 builder 里记了拿它的人，
        # 所以只留「过滤后仍然出现的目标分钟」，胶囊才不会全亮着
        objectiveMinutes = {event.get('minute') for event in filtered
                            if event.get('kind') != 'kill'}
        marks = [mark for mark in (review.get('marks') or [])
                 if mark.get('minute') in objectiveMinutes]
        kills = [{'minute': event.get('minute')}
                 for event in filtered if event.get('kind') == 'kill']
        fights = fightBands(kills) if kills else []
        series, caption = self.__comparisonSeries(review, targets)

        self.chart.setFiltered(filtered, marks, fights,
                               series=series, caption=caption)
        # 事件条保留全部卡片，只有命中的亮着：全删掉的话，坐标轴上点到的
        # 事件不在条里，联动就断了；变灰但还在，点它照样能看详情
        keep = {event.get('id') for event in filtered}
        self.strip.setData(events, players, focus=keep)
        self.minimapWindow.setData(filtered, players)
        self.filterHint.setText(
            f'{caption} · {len(filtered)} 条事件' if caption
            else f'过滤后 {len(filtered)} 条事件')
        self.__filteredEvents = filtered

    # ------------------------------------------------------------------ 切换人
    def __openSwitchPopup(self):
        review = self.__review or {}
        rows = []

        for row in (review.get('blue') or []) + (review.get('red') or []):
            if row.get('puuid'):
                rows.append({'puuid': row.get('puuid'),
                             'name': row.get('name') or '',
                             'tagLine': row.get('tagLine') or '',
                             'championName': row.get('championName') or ''})

        popup = PlayerSwitchPopup(
            self, rows, selfInfo={
                'puuid': self.__selfPuuid,
                'name': self.__selfName or '我',
                'tagLine': '',
                'championName': ''},
            selfIsCurrent=(self.__puuid == self.__selfPuuid))
        popup.picked.connect(self.__onSwitchPicked)
        popup.searchRequested.connect(self.__onSwitchSearch)
        popup.adjustSize()

        point = self.switchButton.mapToGlobal(
            QPoint(0, self.switchButton.height() + 6))
        popup.move(point)
        popup.show()
        self.__switchPopup = popup

    def __onSwitchPicked(self, info):
        puuid = (info or {}).get('puuid') or ''

        # 选完就收起：弹层是 Qt.Popup，点外面才自动关，点里面选完不会自己关
        if self.__switchPopup is not None:
            self.__switchPopup.close()
            self.__switchPopup = None

        if not puuid:
            return

        if puuid == self.__puuid:
            # 已经是这个人了：不重新拉，免得点「回到我」也转圈
            return

        # 留在复盘页，直接换成这个人的对局列表
        self.open(puuid)

    @asyncSlot()
    async def __onSwitchSearch(self, text):
        """搜索名字：和战绩查询一个口径，查到就直接去生涯页

        去生涯而不是在这里硬查，是因为生涯页本来就有「复盘」入口——
        顺手还能看这个人的段位和最近 20 场，比只换一个复盘列表有用。
        """
        try:
            summoner = await connector.getSummonerByName(text)
        except Exception as error:                     # noqa: BLE001
            logger.warning(f'review switch search failed: {error}')
            summoner = None

        message = getattr(self.__switchPopup, 'message', None)

        if not summoner or summoner.get('errorCode'):
            if message is not None:
                message.setText('没找到这个召唤师，检查一下编号')
                message.show()

            return

        if self.__switchPopup is not None:
            self.__switchPopup.close()
            self.__switchPopup = None

        window = self.window()
        career = getattr(window, 'careerInterface', None)
        switch = getattr(window, 'checkAndSwitchTo', None)

        if career is not None and callable(switch):
            switch(career)
            await career.updateInterface(summoner=summoner)
            return

        self.open(summoner.get('puuid') or '')

    # ------------------------------------------------------------------ 数据
    def open(self, puuid: str = '', gameId=None, turn: bool = False):
        """从生涯 / 战绩查询跳进来时带上看谁、看哪局

        turn=True 表示「先进这一页、再翻到这一局」：从列表里点某局复盘时用，
        这样用户能看到左列表定位到那一行，而不是页面已经悄悄翻好了。
        """
        if puuid and puuid != self.__puuid:
            self.__puuid = puuid
            self.__games = []
            self.__index = -1
            self.__clearList()

        self.__pendingGameId = gameId
        self.__turnPending = bool(turn)
        self.__reload()

    def pageAt(self, index: int):
        """外部（主窗口/生涯）让复盘页翻到第 index 局"""
        if 0 <= index < len(self.__games):
            self.__step(index - self.__index)

    def refresh(self):
        """重新拉当前这个人的最近对局，并停在最新一局

        刚打完一局就进来看到的还是旧列表 —— 这个按钮就是给那一刻用的。
        只清列表不动曲线：拉取期间旧的图还在，不会闪成一片空白。
        """
        self.__games = []
        self.__index = -1
        self.__clearList()
        self.__pendingGameId = None
        self.__turnPending = False
        self.countLabel.setText('正在刷新…')
        self.hint.setText('正在刷新对局列表…')
        self.__reload()

    def __consumePendingGame(self) -> None:
        """列表到齐后定位到 pending 的那一局"""
        gameId = self.__pendingGameId
        self.__pendingGameId = None

        if not self.__games:
            return

        target = -1

        for index, game in enumerate(self.__games):
            if gameId and game.get('gameId') == gameId:
                target = index
                break

        if target < 0:
            target = 0

        self.__step(target - self.__index)

    def showEvent(self, event):
        """用户自己点导航进来时也要拉数据

        第一次连上客户端那一刻可能还没登录信息（`getCurrentSummoner` 会抛），
        那次拉不到就等用户再切回来 —— 不能让他看到一个永远空着的页面。
        """
        super().showEvent(event)

        if not self.__filterInstalled:
            window = self.window()

            if window is not None:
                window.installEventFilter(self)
                self.__ownerWindow = window
                self.__ownerPos = window.pos()
                self.__filterInstalled = True

        if getattr(self, 'minimapWindow', None) is not None and self.__review:
            hasMap = bool(self.__review.get('timelineAvailable'))

            # 用 showAtDefault 而不是 setVisible：它会把 cfg 里记的位置还原回来。
            # 之前只在 __render 里调，而 __render 可能在页面还没显示时就跑过，
            # 结果每次进来地图都落在父窗口居中的默认位置。
            if hasMap:
                self.minimapWindow.showAtDefault()
            else:
                self.minimapWindow.hide()

        if not self.__games and not self.hint.text().startswith('正在'):
            self.__reload()

    def hideEvent(self, event):
        """离开复盘页就收起地图浮窗"""
        if getattr(self, 'minimapWindow', None) is not None:
            self.minimapWindow.hide()

        super().hideEvent(event)

    def eventFilter(self, obj, event):
        """主窗口最小化时把浮窗一起收起来，恢复时再露出来

        浮窗是顶层窗口，不会跟着父窗口自动最小化；不管的话主窗口收进任务栏，
        屏幕上会孤零零留一张地图。
        """
        window = self.__ownerWindow

        # 主窗口拖动时把小地图带着走：浮窗是独立顶层窗口，不会自动跟随。
        # 用位移量而不是绝对坐标，用户自己把地图拖到旁边时那份偏移量也保留着。
        if obj is window and event.type() == QEvent.Move:
            pos = window.pos()
            last = getattr(self, '_ReviewInterface__ownerPos', None)

            if last is not None and pos != last:
                delta = pos - last
                floater = getattr(self, 'minimapWindow', None)

                if floater is not None and floater.isVisible():
                    floater.move(floater.pos() + delta)

            self.__ownerPos = pos

            return super().eventFilter(obj, event)

        # 页面切走以后 self.window() 会是 None，所以记住当初挂载的那个窗口
        if window is not None and obj is window \
                and event.type() == QEvent.WindowStateChange:
            self.__ownerPos = window.pos()
            if window.isMinimized() or not window.isVisible():
                self.minimapWindow.hide()
            elif self.isVisible() and self.__review \
                    and self.__review.get('timelineAvailable'):
                self.minimapWindow.show()

        return super().eventFilter(obj, event)

    def setSelfSummoner(self, summoner: dict):
        """主窗口登录成功后把「我是谁」推过来；还没数据就顺手拉一轮"""
        summoner = summoner or {}
        puuid = summoner.get('puuid')

        if puuid:
            self.__selfPuuid = puuid
            self.__selfName = (summoner.get('gameName')
                               or summoner.get('displayName') or '')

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

        # 从生涯/详情跳进来时记着「要看哪一局」，列表到位之后才选得出来；
        # turn=True 的请求要先露出页面再翻，翻页动画才看得见
        if self.__pendingGameId and self.__turnPending:
            self.__turnPending = False
            self.__consumePendingGame()
            return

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

        name = summoner.get('gameName') or summoner.get('displayName') or ''
        tag = summoner.get('tagLine') or ''
        # 记住「我」是谁：切换看别人之后「回到我」靠它
        self.__selfPuuid = summoner.get('puuid')
        self.__selfName = name
        self.__puuid = self.__selfPuuid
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

        # 结算接口给的分路是老字段，实测会出现两个中单；国服能从 SGP 拿到
        # 十人的官方 teamPosition，这里按 gameId 找回那一局的原始数据补上
        positions = {}

        try:
            # 只取这一局十人的官方分路；原始对局（20 场约 3.7MB）用完即弃，
            # 不在连接器里缓存整页
            positions = await connector.getSgpPositions(
                self.__puuid, gameId, 20)
        except Exception as error:               # noqa: BLE001
            logger.info(f'review positions failed: {error}')

        review = buildReview(detail or {}, timeline or {}, self.__puuid,
                             positions=positions)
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

        # 队伍色要跟着人走：blue/red 两份列表里的行本身没写 side，
        # 这里补上，卡片才能按阵营给名字和头像上色
        players = {}
        for team, rows in (('blue', review.get('blue') or []),
                           ('red', review.get('red') or [])):
            for row in rows:
                if row.get('puuid'):
                    players[row['puuid']] = dict(row, side=team)
        self.strip.setData(review.get('events') or [], players)

        # 小地图已经搬到独立浮窗里了，这里以前还在看 self.minimap（已不存在），
        # 导致「还原上次位置」和「没有时间轴就收起」两条都没执行
        if getattr(self, 'minimapWindow', None) is not None:
            hasMap = bool(review.get('timelineAvailable'))
            self.minimapWindow.setData(review.get('events') or [], players)

            if hasMap and self.isVisible():
                self.minimapWindow.showAtDefault()
            elif not hasMap:
                self.minimapWindow.hide()

        self.__rowWidgets = []

        self.__rebuildPlayerRows()

        self.__syncButtons()
        self.__syncRows()
        self.__syncFilterButtons()
        self.__applyFilter()

    def __rebuildPlayerRows(self):
        """按当前排序键重建十人表；排序切换时只动这一块"""
        review = self.__review or {}
        self.__rowWidgets = []

        for team, layout, rows in (
                ('blue', self.blueRows, review.get('blue') or []),
                ('red', self.redRows, review.get('red') or [])):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()

                if widget is not None:
                    widget.deleteLater()

            for row in sortPlayerRows(rows, self.__sortKey):
                widget = ReviewRow(dict(row, side=team),
                                   (row.get('puuid') or '') == self.__puuid)
                widget.picked.connect(self.__onRowPicked)
                layout.addWidget(widget)
                self.__rowWidgets.append(widget)

        # 排序变了但当前还选中着某条事件：把高亮重新贴到新行上
        selectedEvent = getattr(self.chart, 'selectedEvent', '')

        if selectedEvent:
            for event in (review.get('events') or []):
                if event.get('id') == selectedEvent:
                    self.__highlightParticipants(event)
                    break

    # ------------------------------------------------------------------ 联动
    def __onRowPicked(self, puuid):
        """点某个人的行：把 puuid 交给主窗口，打开他的生涯"""
        puuid = (puuid or '').strip()

        if not puuid:
            return

        self.careerRequested.emit(puuid)

    def __onSeries(self, key):
        self.chart.setSeries(key)
        self.__syncButtons()

    def __onPickEvent(self, eventId):
        # 灰掉的事件也允许点开看详情（只是不在当前过滤里），所以这里找全量
        events = self.__review.get('events') or []
        # 卡片自己也要亮起来；从曲线/地图过来的选中要把卡片滚到正中，
        # 用户自己点卡片时则一动不动（否则点哪张哪张跑位）
        self.strip.setSelection(eventId, center=False)

        for event in events:
            if event.get('id') == eventId:
                # 竖线落在事件真实时刻上，而不是整分钟刻度
                self.chart.selectEvent(eventId)
                self.__highlightParticipants(event)
                self.__focusMap(event)
                break

    def __onHoverEvent(self, eventId):
        """悬停联动：曲线节点 ↔ 下方事件卡 ↔ 小地图 指到同一条事件

        选中（点）与悬停分开：悬停只「亮一下」，不会滚卡片、不会改表格高亮，
        免得鼠标扫过一圈就把页面滚得乱七八糟。
        """
        eventId = eventId or ''

        if eventId == self.__hoverEventId:
            return

        self.__hoverEventId = eventId
        self.strip.setHighlight(eventId)
        panel = getattr(self, 'minimapWindow', None)

        if panel is not None:
            panel.panel.setHighlight(eventId)

        self.chart.setHoverEvent(eventId)

    def __syncSelection(self, eventId):
        """曲线/地图选中：卡片亮起来并滚到中间"""
        for event in (self.__review.get('events') or []):
            if event.get('id') == eventId:
                self.chart.selectEvent(eventId)
                self.__highlightParticipants(event)
                self.__focusMap(event)
                break

        self.strip.setSelection(eventId, center=True)

    def __onPickMinute(self, minute):
        """在曲线上点一下：挑这一分钟里最值得看的一条事件，再走同一条联动"""
        if minute < 0:
            return

        # 过滤生效时曲线画的是这几个人，点击也只能命中过滤后的事件
        events = (self.__filteredEvents if self.__filterPuuids()
                  else self.__review.get('events')) or []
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
        # 曲线是「外部选择」：卡片要滚到正中，才看得见点的是哪一条
        self.__syncSelection(same[0].get('id') or '')

    def __focusMap(self, event):
        panel = getattr(self, 'minimapWindow', None)

        if panel is None:
            return

        if event and event.get('map'):
            panel.setSelection(event.get('id') or '')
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
