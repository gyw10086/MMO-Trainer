# coding:utf-8
"""赛后复盘浮层

一张卡回答三个问题：**这局谁打赢了**（十人评分排名）、**什么时候赢的**
（经济曲线 + 关键节点）、**我在这局里的位置**（我的行高亮 + 团队占比）。

数据来自 `app/lol/review.py`：结算十人 + 每分钟时间轴。时间轴拿不到时
（太老的局、客户端没缓存）只降级曲线和节点，十人表格照常显示 —— 复盘的主体
不是曲线。

## 为什么不是「又一个详情页」

详情页（`MatchDetailView`）讲的是「这一局发生了什么」，逐条读；复盘讲的是
「这局的关键判断」，一眼看完。所以这里没有滚动、没有折叠，一屏到底。
"""
import asyncio
import os

from PyQt5.QtCore import QPoint, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QScrollArea, QSizePolicy, QStackedWidget,
                             QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.qfluentwidgets import IndeterminateProgressRing
from app.lol.connector import connector
from app.lol.map_asset import ensureMinimap, minimapPath
from app.lol.review import buildReview
from app.view.dialogs.base import ModalShell

TAG = 'ReviewDialog'

SHELL_W = 980
SHELL_H = 720

ICON_DIR = 'app/resource/game/champion icons'

SIDE_TONES = {'blue': 'brand', 'red': 'red'}

# 官方小地图（Data Dragon 的 map11），蓝方基地在左下、红方在右上
MAP_PATH = minimapPath()


def _icon(cid: int, size: int = 28):
    path = os.path.join(ICON_DIR, f'{cid}.png')

    if cid and os.path.exists(path):
        pixmap = QPixmap(path)

        if not pixmap.isNull():
            return pixmap.scaled(size, size, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation)

    return None


def _kda(kills, deaths, assists) -> str:
    return f'{kills}/{deaths}/{assists}'


def _num(value) -> str:
    return f'{value / 1000:.1f}k' if value >= 10000 else f'{int(value)}'


class GoldChart(QWidget):
    """经济曲线：蓝红两条线，两条线之间的色块表示谁领先

    只有一条线加差值文字是不够的 —— 玩家看复盘最想找的是「什么时候被反超」，
    那正好是两条线交叉的位置，画出来比读数字快。
    """

    hovered = pyqtSignal(int)
    picked = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        self.series = []
        self.marks = []
        self.events = []
        self.selectedMinute = None

    def setData(self, series, marks):
        self.series = series or []
        self.marks = marks or []
        self.update()

    def setEvents(self, events):
        self.events = [item for item in (events or []) if item.get('map')]
        self.update()

    def setSelectedMinute(self, minute):
        self.selectedMinute = minute
        self.update()

    def __geometry(self):
        """曲线区的坐标换算：给绘制和命中测试共用"""
        rect = QRectF(self.rect()).adjusted(0, 16, -2, -20)
        lastMinute = max(1, max([point['minute'] for point in self.series] or [1]))
        values = [point['blue'] for point in self.series]
        values += [point['red'] for point in self.series]
        maxValue = max(1, max(values or [1]))

        return rect, lastMinute, maxValue

    def __minuteAt(self, x) -> int:
        rect, lastMinute, _ = self.__geometry()

        if rect.width() <= 1:
            return 0

        ratio = (x - rect.left()) / rect.width()
        return max(0, min(lastMinute, int(round(ratio * lastMinute))))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        rect, lastMinute, maxValue = self.__geometry()

        if len(self.series) < 2:
            # 空态交给下面那条「时间轴还没备好 + 重试」，这里再画一遍就重复了
            return

        def toX(minute):
            return rect.left() + rect.width() * (minute / lastMinute)

        def toY(gold):
            return rect.bottom() - rect.height() * (gold / maxValue)

        # 网格：上中下三条，压得很淡，只给读数一个参照
        gridPen = QPen(QColor(withAlpha(color('textMuted'), 0x22)))
        gridPen.setWidth(1)

        for ratio in (0.0, 0.5, 1.0):
            y = rect.bottom() - rect.height() * ratio
            painter.setPen(gridPen)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        bluePen = QPen(QColor(color('brand')))
        bluePen.setWidthF(1.6)
        redPen = QPen(QColor(color('red')))
        redPen.setWidthF(1.6)

        def pathFor(key):
            path = QPainterPath()

            for index, point in enumerate(self.series):
                x = toX(point['minute'])
                y = toY(point[key])

                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)

            return path

        # 差值色块：两条线之间。蓝在上时填品牌色，红在上时填红 —— 一眼看出
        # 「这段时间谁压着谁」，不用比两条线的高低
        for index in range(len(self.series) - 1):
            left = self.series[index]
            right = self.series[index + 1]
            ahead = 'blue' if (left['blue'] - left['red']) >= 0 else 'red'
            tone = color('brand') if ahead == 'blue' else color('red')

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(withAlpha(tone, 0x1A)))
            painter.drawPolygon(*[
                self._point(toX(left['minute']), toY(left['blue'])),
                self._point(toX(right['minute']), toY(right['blue'])),
                self._point(toX(right['minute']), toY(right['red'])),
                self._point(toX(left['minute']), toY(left['red'])),
            ])

        painter.setBrush(Qt.NoBrush)
        painter.setPen(bluePen)
        painter.drawPath(pathFor('blue'))
        painter.setPen(redPen)
        painter.drawPath(pathFor('red'))

        # 事件：先铺一层很淡的竖线（资源点稍微实一点），再单独画选中的那条
        for item in self.events:
            tone = color('brand') if item.get('side') == 'blue' else color('red')
            alpha = 0x3C if item.get('kind') == 'objective' else 0x1E
            pen = QPen(QColor(withAlpha(tone, alpha)))
            pen.setWidth(1)
            painter.setPen(pen)
            x = toX(item.get('minute') or 0)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

        if self.selectedMinute is not None:
            x = toX(self.selectedMinute)
            pen = QPen(QColor(withAlpha(color('text'), 0x99)))
            pen.setWidth(1)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

        # 关键节点：竖虚线，颜色跟队伍走，标签只写「几 分」
        for mark in self.marks:
            if mark.get('label') not in ('团灭', '首男爵', '首水晶'):
                continue

            x = toX(mark['minute'])
            tone = color('brand') if mark.get('side') == 'blue' else color('red')
            pen = QPen(QColor(withAlpha(tone, 0x66)))
            pen.setWidth(1)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))

            painter.setPen(QColor(withAlpha(tone, 0xCC)))
            painter.setFont(QFont(self.font().family(), 8))
            painter.drawText(QRectF(x - 26, rect.top() - 2, 52, 12),
                             Qt.AlignCenter, mark.get('label'))

        # 轴：左侧峰值为经济量级，底部给首尾分钟
        painter.setPen(QColor(color('textMuted')))
        painter.setFont(QFont(self.font().family(), 8))
        painter.drawText(QRectF(rect.left(), rect.top() - 8, 90, 12),
                         Qt.AlignLeft | Qt.AlignVCenter, _num(maxValue))
        painter.drawText(QRectF(rect.left(), rect.bottom() + 1, 60, 12),
                         Qt.AlignLeft | Qt.AlignTop, '0 分')
        painter.drawText(QRectF(rect.right() - 44, rect.bottom() + 1, 44, 12),
                         Qt.AlignRight | Qt.AlignTop, f'{lastMinute} 分')

    @staticmethod
    def _point(x, y):
        return QPointF(x, y)

    # ------------------------------------------------------------------ 交互

    def mouseMoveEvent(self, event):
        if self.series:
            self.hovered.emit(self.__minuteAt(event.pos().x()))

        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.hovered.emit(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.series:
            self.picked.emit(self.__minuteAt(event.pos().x()))


class MarkPill(QFrame):
    """一个关键节点：`12′ 首龙 蓝`"""

    def __init__(self, mark: dict, parent=None):
        super().__init__(parent)
        self.setObjectName('markPill')

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 9, 0)
        layout.setSpacing(5)

        dot = QLabel('●', self)
        dot.setStyleSheet(
            f"color: {color('brand') if mark.get('side') == 'blue' else color('red')}; "
            + mono(7))
        layout.addWidget(dot)

        label = QLabel(f"{mark.get('minute', 0)}′ {mark.get('label', '')}", self)
        label.setStyleSheet(f"color: {color('textSub')}; " + font(10))
        layout.addWidget(label)

        side = QLabel('蓝' if mark.get('side') == 'blue' else '红', self)
        side.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        layout.addWidget(side)

        self.setFixedHeight(22)
        self.setStyleSheet(
            f"QFrame#markPill {{ background: {color('chipBg')};"
            f" border-radius: 11px; }}")


def _eventKind(event) -> tuple:
    """事件的短标题与颜色：击杀 / 资源分成两套词"""
    if event.get('kind') == 'kill':
        if event.get('solo'):
            return '单杀', color('gold')

        return '击杀', color('brand') if event.get('side') == 'blue' \
            else color('red')

    return event.get('text') or '资源', (
        color('brand') if event.get('side') == 'blue' else color('red'))


class MinimapPanel(QWidget):
    """官方小地图 + 击杀/资源落点

    点位是时间轴里的原始坐标（0–15000 的方形空间），底图用 Data Dragon 的
    官方 map11；坐标映射在 `app/lol/review.py:mapPoint`，和九宫格共用一套，
    避免两处算出相反的上下方向。
    """

    PAD = 10
    KILL_RADIUS = 4.0
    OBJECTIVE_RADIUS = 8.0

    hovered = pyqtSignal(str)
    picked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        self.__pixmap = QPixmap(MAP_PATH) if os.path.exists(MAP_PATH) else QPixmap()
        self.__events = []
        self.__players = {}
        self.__selected = ''
        self.__hover = ''
        self.__player = ''

    def setData(self, events, players):
        self.__events = [item for item in (events or []) if item.get('map')]
        self.__players = players or {}
        self.update()

    def reloadMap(self):
        """底图刚下载好时补一次：第一次打开复盘会走这条路"""
        path = minimapPath()
        self.__pixmap = QPixmap(path) if os.path.exists(path) else QPixmap()
        self.update()

    def setSelection(self, eventId='', player=''):
        self.__selected = eventId or ''
        self.__player = player or ''
        self.update()

    def setHighlight(self, eventId: str):
        """悬停点亮：只换圈，不动已选中的那一笔"""
        eventId = eventId or ''

        if eventId == self.__hover:
            return

        self.__hover = eventId
        self.setCursor(Qt.PointingHandCursor)
        self.update()

    def __mapRect(self) -> QRectF:
        size = max(40, min(self.width(), self.height()) - self.PAD * 2)
        return QRectF((self.width() - size) / 2, (self.height() - size) / 2,
                      size, size)

    @staticmethod
    def __pointOf(event, rect: QRectF) -> QPointF:
        point = event['map']
        return QPointF(rect.left() + point['u'] * rect.width(),
                       rect.top() + point['v'] * rect.height())

    def __dim(self, event) -> bool:
        """按玩家过滤时，跟这个人无关的点压暗"""
        if not self.__player:
            return False

        return self.__player not in (event.get('participants') or [])

    def __nearest(self, pos) -> tuple:
        rect = self.__mapRect()
        best = None

        for event in self.__events:
            point = self.__pointOf(event, rect)
            distance = ((point.x() - pos.x()) ** 2
                        + (point.y() - pos.y()) ** 2) ** 0.5
            limit = 12.0

            if distance <= limit and (best is None or distance < best[0]):
                best = (distance, event, point)

        return best

    # ------------------------------------------------------------------ 绘制

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.__mapRect()

        if not self.__pixmap.isNull():
            painter.drawPixmap(rect.toRect(), self.__pixmap)
            # 压一层暗色：官方底图偏亮，点位和它抢视线
            painter.fillRect(rect, QColor(withAlpha(color('bgWindow'), 0x66)))
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color('bgCard')))
            painter.drawRoundedRect(rect, 8, 8)

        painter.setPen(QPen(QColor(withAlpha(color('text'), 0x1A)), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(-4, -4, 4, 4), 10, 10)

        # 先画击杀（小点），再画资源（大圈），最后画选中/悬停，层级不会打架
        for wanted in ('kill', 'objective'):
            for item in self.__events:
                if item.get('kind') != wanted:
                    continue

                point = self.__pointOf(item, rect)
                tone = color('brand') if item.get('side') == 'blue' else color('red')
                dim = self.__dim(item)

                if item.get('kind') == 'objective':
                    painter.setPen(QPen(QColor(withAlpha(tone, 0x55 if dim else 0xEE)), 1.6))
                    painter.setBrush(QColor(withAlpha(color('bgWindow'), 0xAA)))
                    painter.drawEllipse(point, self.OBJECTIVE_RADIUS,
                                        self.OBJECTIVE_RADIUS)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(withAlpha(tone, 0x66 if dim else 0xFF)))
                    painter.drawEllipse(point, 3.2, 3.2)
                else:
                    # 击杀点很密：小一点、去掉描边，图才看得清
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(withAlpha(tone, 0x22 if dim else 0xC8)))
                    painter.drawEllipse(point, self.KILL_RADIUS - 1.2,
                                        self.KILL_RADIUS - 1.2)

        focus = self.__hover or self.__selected

        if focus:
            for item in self.__events:
                if item.get('id') != focus:
                    continue

                point = self.__pointOf(item, rect)
                tone = color('brand') if item.get('side') == 'blue' else color('red')
                radius = (self.OBJECTIVE_RADIUS if item.get('kind') == 'objective'
                          else self.KILL_RADIUS) + 5
                painter.setPen(QPen(QColor(tone), 1.8))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(point, radius, radius)
                self.__drawTooltip(painter, item, point, rect)
                break

    def __drawTooltip(self, painter, item, point, rect):
        text = f"{item.get('minute', 0)}′ {item.get('text') or ''}"
        fontObj = QFont(self.font().family(), 9)
        painter.setFont(fontObj)
        metrics = painter.fontMetrics()
        width = min(rect.width(), metrics.width(text) + 16)
        box = QRectF(0, 0, width, 22)

        if self.__hover == item.get('id'):
            # 悬停：跟着点走，才知道说的是哪一个
            box.moveLeft(min(max(point.x() - width / 2, rect.left()),
                             rect.right() - width))
            box.moveTop(point.y() - 34 if point.y() - 34 > rect.top()
                        else point.y() + 12)
        else:
            # 选中：钉在左下角，别挡住正在看的地图
            box.moveLeft(rect.left() + 8)
            box.moveTop(rect.bottom() - box.height() - 8)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(withAlpha(color('bgWindow'), 0xF0)))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor(color('text')))
        painter.drawText(box, Qt.AlignCenter, text)

    # ------------------------------------------------------------------ 交互

    def mouseMoveEvent(self, event):
        hit = self.__nearest(event.pos())
        hover = hit[1].get('id') if hit else ''

        if hover != self.__hover:
            self.__hover = hover
            self.hovered.emit(hover or '')
            self.update()

        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.__hover:
            self.__hover = ''
            self.hovered.emit('')
            self.update()

        super().leaveEvent(event)

    def mousePressEvent(self, event):
        hit = self.__nearest(event.pos())
        self.picked.emit(hit[1].get('id') if hit else '')


class EventCard(QFrame):
    """事件条上的一张卡：分钟 + 事件名 + 一句话"""

    WIDTH = 188
    HEIGHT = 78

    hovered = pyqtSignal(str)
    picked = pyqtSignal(str)

    def __init__(self, event, players, parent=None):
        super().__init__(parent)
        self.event = event or {}
        self.setObjectName('eventCard')
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self.__tooltip(players))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        minute = QLabel(f"{self.event.get('minute', 0)}′", self)
        minute.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        top.addWidget(minute)

        kindText, kindTone = _eventKind(self.event)
        kind = QLabel(kindText, self)
        kind.setStyleSheet(f"color: {kindTone}; " + font(11, bold=True))
        top.addWidget(kind)
        top.addStretch(1)
        layout.addLayout(top)

        detail = QLabel(self.event.get('text') or '', self)
        # 卡片里这行原来是 10 号，放在 1511 宽的窗口里几乎读不清
        detail.setStyleSheet(f"color: {color('textSub')}; " + font(11))
        metrics = detail.fontMetrics()
        detail.setText(metrics.elidedText(self.event.get('text') or '',
                                          Qt.ElideRight, self.WIDTH - 22))
        layout.addWidget(detail)

        # 参与者头像行：谁死了、谁拿的人头，一眼看出来
        crew = QHBoxLayout()
        crew.setContentsMargins(0, 0, 0, 0)
        crew.setSpacing(3)

        for puuid in (self.event.get('participants') or [])[:6]:
            row = (players or {}).get(puuid) or {}
            icon = _icon(row.get('championId') or 0, 16)
            avatar = QLabel(self)
            avatar.setFixedSize(16, 16)
            avatar.setToolTip(row.get('name') or '')

            if icon is not None:
                avatar.setPixmap(icon)

            side = 'brand' if row.get('side') in (100, 'blue') else 'red'
            avatar.setStyleSheet(
                f"border: 1px solid {color(side)}; border-radius: 4px;")
            crew.addWidget(avatar)

        crew.addStretch(1)
        layout.addLayout(crew)

        self.__applyStyle()

    def __tooltip(self, players) -> str:
        event = self.event
        names = []

        for puuid in event.get('participants') or []:
            row = (players or {}).get(puuid) or {}

            if row.get('name'):
                names.append(row['name'])

        lines = [f"{event.get('minute', 0)}′ {event.get('text') or ''}"]

        if names:
            lines.append('参与者：' + '、'.join(names[:4]))

        return '\n'.join(lines)

    def setSelected(self, selected: bool):
        self.__selected = selected
        self.__applyStyle()

    def setHighlight(self, on: bool):
        """悬停点亮：比选中弱一档，只换底和边，不加左侧色条"""
        if on == self.__highlight:
            return

        self.__highlight = on
        self.__applyStyle()

    __selected = False
    __highlight = False

    def __applyStyle(self):
        if self.__selected:
            border = f"border: 1px solid {color('brand')};"
            background = color('chipBg')
        elif self.__highlight:
            border = f"border: 1px solid {color('borderStrong')};"
            background = color('hover')
        else:
            border = f"border: 1px solid {color('line')};"
            background = color('chipBg')

        self.setStyleSheet(
            f"QFrame#eventCard {{ background: {background};"
            f" border-radius: 8px; {border} }}")

    def enterEvent(self, event):
        self.hovered.emit(self.event.get('id') or '')
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hovered.emit('')
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.picked.emit(self.event.get('id') or '')


class EventStrip(QScrollArea):
    """横向事件条：只放「值得点」的事件，滚不完就横向滚"""

    hovered = pyqtSignal(str)
    picked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setStyleSheet(self.__scrollStyle())
        self.viewport().setStyleSheet('background: transparent;')

        self.__body = QWidget()
        self.__layout = QHBoxLayout(self.__body)
        self.__layout.setContentsMargins(0, 0, 0, 0)
        self.__layout.setSpacing(8)
        self.__layout.addStretch(1)
        self.setWidget(self.__body)

        self.__cards = {}
        self.__message = ''

    def wheelEvent(self, event):
        """竖直滚轮转横向滚动

        这是一条横条：用户几乎不会去拖底下的细滚动条，顺手滚一下轮子
        却发现页面不动是最难受的。竖着滚就横向走，到头了再交回父控件。
        """
        bar = self.horizontalScrollBar()
        delta = event.angleDelta().y() or event.angleDelta().x()

        if delta and bar.maximum() > 0:
            bar.setValue(bar.value() - delta)
            event.accept()
            return

        super().wheelEvent(event)

    @staticmethod
    def __scrollStyle() -> str:
        return (
            "QScrollBar:horizontal { background: transparent; height: 8px;"
            " margin: 0; border: none; }"
            f"QScrollBar::handle:horizontal {{ background: {color('borderStrong')};"
            " min-width: 40px; border-radius: 4px; margin: 1px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal"
            " { width: 0; border: none; background: transparent; }"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal"
            " { background: transparent; }"
        )

    def setMessage(self, message: str):
        self.__message = message or ''
        self.__clear()

        if self.__message:
            label = QLabel(self.__message, self.__body)
            label.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
            self.__layout.addWidget(label)

        self.__layout.addStretch(1)

    def __clear(self):
        self.__cards = {}

        while self.__layout.count():
            item = self.__layout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

    def setData(self, events, players):
        self.__clear()

        for event in events or []:
            card = EventCard(event, players, self.__body)
            card.hovered.connect(self.hovered.emit)
            card.picked.connect(self.picked.emit)
            self.__layout.addWidget(card)
            self.__cards[event.get('id')] = card

        self.__layout.addStretch(1)

    def setSelection(self, eventId: str):
        for key, card in self.__cards.items():
            card.setSelected(key == eventId)

        card = self.__cards.get(eventId)

        if card:
            # 直接按卡片位置滚，别用 ensureWidgetVisible：它会把卡片对到
            # 视口里"刚好露出"，第一张卡看起来就像被裁了一半
            self.horizontalScrollBar().setValue(max(0, card.x() - 8))

    def setHighlight(self, eventId: str):
        """悬停点亮：地图上悬停的那一笔，在事件条里也亮一下"""
        for key, card in self.__cards.items():
            card.setHighlight(key == eventId)


class ReviewRow(QFrame):
    """一行玩家：图标、名字、KDA、三列占比、评分

    44px 行高是照着详情页的队伍条定的（那边 38 + 上下留白），再矮就放不下
    两行字（名字 + 分路）。
    """

    HEIGHT = 44

    picked = pyqtSignal(str)

    def __init__(self, row: dict, isMe: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName('reviewRow')
        self.row = row or {}
        self.puuid = row.get('puuid') or ''
        self.__isMe = isMe
        self.__selected = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(self.HEIGHT)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 10, 2)
        layout.setSpacing(8)

        icon = _icon(row.get('championId') or 0, 26)

        if icon is not None:
            avatar = QLabel(self)
            avatar.setFixedSize(26, 26)
            avatar.setPixmap(icon)
        else:
            avatar = QLabel('?', self)
            avatar.setFixedSize(26, 26)
            avatar.setAlignment(Qt.AlignCenter)
            avatar.setStyleSheet(
                f"color: {color('textMuted')}; background: {color('chipBg')};"
                f" border-radius: 6px; " + font(11))

        layout.addWidget(avatar)

        rawName = row.get('name') or '—'
        name = QLabel(rawName, self)
        name.setStyleSheet(
            f"color: {color('text') if isMe else color('textSub')}; "
            + font(11, bold=isMe))
        name.setFixedWidth(96)
        name.setToolTip(rawName)
        # 名字列定宽 + 省略：不定宽的话长名字会把后面的 KDA 挤歪，
        # 十行一列就再也对不齐了
        metrics = name.fontMetrics()
        name.setText(metrics.elidedText(rawName, Qt.ElideRight, 92))
        layout.addWidget(name)

        kda = QLabel(_kda(row.get('kills') or 0, row.get('deaths') or 0,
                          row.get('assists') or 0), self)
        kda.setFixedWidth(58)
        kda.setStyleSheet(f"color: {color('text')}; " + mono(10))
        layout.addWidget(kda)

        for key, fmt in (('damageShare', '{:.0f}%'), ('takenShare', '{:.0f}%'),
                         ('killParticipation', '{:.0f}%')):
            label = QLabel(fmt.format((row.get(key) or 0) * 100), self)
            label.setFixedWidth(44)
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            label.setStyleSheet(f"color: {color('textSub')}; " + mono(10))
            layout.addWidget(label)

        score = QLabel(f"{row.get('score') or 0:.1f}", self)
        score.setFixedWidth(28)
        score.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value = row.get('score') or 0
        scoreTone = 'gold' if value >= 7 else ('red' if value < 4 else 'text')
        score.setStyleSheet(f"color: {color(scoreTone)}; " + mono(11, bold=True))
        layout.addWidget(score)

        rank = QLabel(f"{row.get('rank') or ''}", self)
        rank.setFixedWidth(14)
        rank.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        rank.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        layout.addWidget(rank)

        self.__applyBackground()

    def setSelected(self, selected: bool):
        self.__selected = bool(selected)
        self.__applyBackground()

    def __applyBackground(self):
        """选中 > 我自己 > 普通，三层优先级"""
        if self.__selected:
            background = withAlpha(color('brand'), 0x22)
            border = f"1px solid {withAlpha(color('brand'), 0x88)}"
        elif self.__isMe:
            background = color('chipBg')
            border = '1px solid transparent'
        else:
            background = 'transparent'
            border = '1px solid transparent'

        self.setStyleSheet(
            f"QFrame#reviewRow {{ background: {background};"
            f" border-radius: 8px; border: {border}; }}")

    def mousePressEvent(self, event):
        self.picked.emit(self.puuid)


class TimelineTree(QWidget):
    """时间树：早 / 中 / 晚三段并排，一眼看出哪一段崩了

    掌上英雄联盟那套是竖向流水，那是手机屏的排法。桌面这边宽度富余、
    高度要留给下面十人表，所以三段横向并排：每列一段小结（段末经济差 +
    这一段的人头数）加几条值得看的条目，三段并排直接对比。

    一列放不下就写「另有 N 条」——时间树的作用是让人看出崩在哪一段，
    不是把每个击杀都摆出来（全量在下面的人头分布和列表里）。
    """

    MAX_ENTRIES = 8

    def __init__(self, parent=None):
        super().__init__(parent)

        self.__layout = QHBoxLayout(self)
        self.__layout.setContentsMargins(0, 2, 0, 2)
        self.__layout.setSpacing(18)
        self.__layout.addStretch(1)

    def __clear(self):
        while self.__layout.count():
            item = self.__layout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

    def setData(self, phases, names):
        self.__clear()

        for phase in phases or []:
            column = QWidget(self)
            columnLayout = QVBoxLayout(column)
            columnLayout.setContentsMargins(0, 0, 0, 0)
            columnLayout.setSpacing(2)

            columnLayout.addWidget(PhaseHeader(phase, column))

            entries = phase.get('entries') or []

            # 目标（龙 / 塔 / 水晶 / 先锋）先占位：被逐条截断时，一段的
            # 结论性事件不该输给第 8 个击杀
            objectives = [e for e in entries if e.get('kind') != 'kill']
            kills = [e for e in entries if e.get('kind') == 'kill']
            budget = max(self.MAX_ENTRIES - min(len(objectives), 4), 3)
            shown = sorted(objectives[:4] + kills[:budget],
                           key=lambda item: item.get('minute', 0))

            for entry in shown:
                columnLayout.addWidget(TimelineEntry(entry, names, column))

            rest = len(entries) - len(shown)

            if rest > 0:
                more = QLabel(f'另有 {rest} 条', column)
                more.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
                columnLayout.addWidget(more)

            columnLayout.addStretch(1)
            self.__layout.addWidget(column, 1)

        self.__layout.addStretch(1)


class PhaseHeader(QWidget):
    """一段的小结：标签 + 段末经济差 + 击杀数"""

    def __init__(self, phase, parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        label = QLabel(phase.get('label') or '', self)
        label.setStyleSheet(f"color: {color('text')}; " + font(11, bold=True))
        layout.addWidget(label)

        delta = phase.get('delta') or 0
        deltaText = f"{'+' if delta >= 0 else '-'}{abs(delta) / 1000:.1f}k"
        deltaLabel = QLabel(deltaText, self)
        deltaLabel.setStyleSheet(
            f"color: {color('win') if delta >= 0 else color('red')}; " + mono(9))
        layout.addWidget(deltaLabel)

        kills = QLabel(f"{phase.get('killCount', 0)} 个人头", self)
        kills.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
        layout.addWidget(kills)

        layout.addStretch(1)


class TimelineEntry(QWidget):
    """时间树的一行：时间 + 谁的一笔 + 干了什么"""

    def __init__(self, entry, names, parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        minute = QLabel(f"{entry.get('minute', 0):02d}:00", self)
        minute.setFixedWidth(40)
        minute.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        layout.addWidget(minute)

        side = entry.get('side') or 'blue'
        bar = QFrame(self)
        bar.setFixedSize(2, 12)
        bar.setStyleSheet(
            f"background: {color('brand') if side == 'blue' else color('red')};"
            f" border-radius: 1px;")
        layout.addWidget(bar)

        text = QLabel(self.__text(entry, names), self)
        text.setStyleSheet(f"color: {color('textSub')}; " + font(10))
        layout.addWidget(text, 1)

    def __text(self, entry, names):
        if entry.get('kind') == 'kill':
            killer = names.get(entry.get('killerId'), '?')
            victim = names.get(entry.get('victimId'), '?')
            solo = '单杀 ' if entry.get('solo') else ''

            return f"{solo}{killer} → {victim}"

        return entry.get('text') or ''


class KillHeat(QWidget):
    """人头分布：3×3 区域热力

    没有小地图底图也能回答「哪片区域最危险」——坐标按 5000 一格切，
    蓝方基地在左下、红方在右上，方向与地图一致。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(168)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.data = {'cells': [], 'total': 0, 'unknown': 0}

    def setData(self, killMap):
        self.data = killMap or {'cells': [], 'total': 0, 'unknown': 0}
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        cells = self.data.get('cells') or []
        total = max(1, self.data.get('total') or 0)
        rect = QRectF(self.rect()).adjusted(28, 6, -6, -22)
        cellW = rect.width() / 3
        cellH = rect.height() / 3

        for row in range(3):
            for col in range(3):
                index = row * 3 + col
                cell = cells[index] if index < len(cells) else {}
                count = cell.get('count') or 0
                blue = cell.get('blue') or 0
                red = cell.get('red') or 0
                box = QRectF(rect.left() + col * cellW + 2,
                             rect.top() + row * cellH + 2,
                             cellW - 4, cellH - 4)

                # 底色按占比加深：一眼看出哪一格最热
                ratio = count / total
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(withAlpha(
                    color('brand') if blue >= red else color('red'),
                    int(0x14 + ratio * 0x66))))
                painter.drawRoundedRect(box, 8, 8)

                painter.setPen(QColor(color('text') if count else color('textMuted')))
                painter.setFont(QFont(self.font().family(), 15, QFont.DemiBold))
                painter.drawText(box.adjusted(0, 0, 0, -12), Qt.AlignCenter,
                                 str(count))

                if count:
                    painter.setFont(QFont(self.font().family(), 8))
                    painter.setPen(QColor(color('textMuted')))
                    painter.drawText(
                        box.adjusted(0, 0, 0, -6),
                        Qt.AlignHCenter | Qt.AlignBottom,
                        f"{blue} : {red}")

        painter.setPen(QColor(color('textMuted')))
        painter.setFont(QFont(self.font().family(), 8))

        for row, label in enumerate(('上', '中', '下')):
            painter.drawText(
                QRectF(0, rect.top() + row * cellH, 26, cellH),
                Qt.AlignCenter, label)

        painter.drawText(
            QRectF(0, self.height() - 17, self.width(), 15),
            Qt.AlignCenter, '蓝方基地在左下 · 数字是这一区域的人头数')


class ReviewDialog(ModalShell):
    """赛后复盘：一屏看完一局的关键判断"""

    def __init__(self, parent=None):
        super().__init__('赛后复盘', '', SHELL_W, SHELL_H, parent)

        self.__gameId = None
        self.__puuid = ''
        self.__detail = None
        self.__task = None
        self.__review = None

        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)

        self.__content = QWidget(self)
        contentLayout = QVBoxLayout(self.__content)
        contentLayout.setContentsMargins(16, 8, 16, 4)
        contentLayout.setSpacing(10)

        # ---- 头部：结果 + 经济 + 目标 ----
        self.__head = QWidget(self.__content)
        headLayout = QHBoxLayout(self.__head)
        headLayout.setContentsMargins(0, 0, 0, 0)
        headLayout.setSpacing(14)

        self.__result = QLabel('—', self.__head)
        self.__result.setStyleSheet(f"color: {color('text')}; " + font(17, bold=True))
        headLayout.addWidget(self.__result)

        self.__meta = QLabel('', self.__head)
        self.__meta.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        headLayout.addWidget(self.__meta)

        headLayout.addStretch(1)

        # 加载状态放在头部右侧：点开就有反应，不用盯着转圈猜
        self.__status = QLabel('', self.__head)
        self.__status.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        headLayout.addWidget(self.__status)

        self.__objectives = QLabel('', self.__head)
        self.__objectives.setStyleSheet(f"color: {color('textSub')}; " + mono(10))
        self.__objectives.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        headLayout.addWidget(self.__objectives)

        contentLayout.addWidget(self.__head)

        # ---- 中段：左小地图 + 右侧曲线与事件条 ----
        self.__stage = QWidget(self.__content)
        stageLayout = QHBoxLayout(self.__stage)
        stageLayout.setContentsMargins(0, 0, 0, 0)
        stageLayout.setSpacing(14)

        mapBox = QWidget(self.__stage)
        mapBox.setFixedWidth(342)
        mapLayout = QVBoxLayout(mapBox)
        mapLayout.setContentsMargins(0, 0, 0, 0)
        mapLayout.setSpacing(4)

        mapHead = QLabel('小地图 · 击杀与资源落点', mapBox)
        mapHead.setStyleSheet(f"color: {color('textSub')}; " + font(10, bold=True))
        mapLayout.addWidget(mapHead)

        self.__minimap = MinimapPanel(mapBox)
        mapLayout.addWidget(self.__minimap, 1)

        stageLayout.addWidget(mapBox, 0)

        rightBox = QWidget(self.__stage)
        rightLayout = QVBoxLayout(rightBox)
        rightLayout.setContentsMargins(0, 0, 0, 0)
        rightLayout.setSpacing(8)

        # 三段小结：哪一段开始崩，比逐条读事件快
        self.__phaseRow = QWidget(rightBox)
        phaseLayout = QHBoxLayout(self.__phaseRow)
        phaseLayout.setContentsMargins(0, 0, 0, 0)
        phaseLayout.setSpacing(18)
        self.__phaseLayout = phaseLayout
        rightLayout.addWidget(self.__phaseRow)

        self.__chart = GoldChart(rightBox)
        rightLayout.addWidget(self.__chart)

        self.__strip = EventStrip(rightBox)
        self.__strip.setFixedHeight(68)
        self.__strip.setMessage('正在读这局的时间轴…')
        rightLayout.addWidget(self.__strip)

        # ---- 时间轴缺席时的补救：说清楚原因，给一个重试 ----
        self.__retryRow = QWidget(rightBox)
        retryLayout = QHBoxLayout(self.__retryRow)
        retryLayout.setContentsMargins(0, 0, 0, 0)
        retryLayout.setSpacing(8)

        self.__retryTip = QLabel(
            '这局的时间轴还没备好，客户端缓存里没有分钟数据', self.__retryRow)
        self.__retryTip.setStyleSheet(
            f"color: {color('textMuted')}; " + font(10))
        retryLayout.addWidget(self.__retryTip)
        retryLayout.addStretch(1)

        self.__retryButton = QPushButton('重试', self.__retryRow)
        self.__retryButton.setFixedSize(56, 24)
        self.__retryButton.setCursor(Qt.PointingHandCursor)
        self.__retryButton.setStyleSheet(
            f"QPushButton {{ color: {color('text')}; "
            f"background: {color('chipBg')}; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background: {color('hover')}; }}")
        self.__retryButton.clicked.connect(self.__retryTimeline)
        retryLayout.addWidget(self.__retryButton)

        self.__retryRow.hide()
        rightLayout.addWidget(self.__retryRow)
        rightLayout.addStretch(1)

        stageLayout.addWidget(rightBox, 1)
        contentLayout.addWidget(self.__stage, 1)

        # ---- 关键节点 ----
        self.__markRow = QWidget(self.__content)
        markLayout = QHBoxLayout(self.__markRow)
        markLayout.setContentsMargins(0, 0, 0, 0)
        markLayout.setSpacing(6)
        self.__markLayout = markLayout
        contentLayout.addWidget(self.__markRow)

        # ---- 两列十人 ----
        columns = QWidget(self.__content)
        columnLayout = QHBoxLayout(columns)
        columnLayout.setContentsMargins(0, 0, 0, 0)
        columnLayout.setSpacing(14)

        self.__blueBox = QVBoxLayout()
        self.__blueBox.setContentsMargins(0, 0, 0, 0)
        self.__blueBox.setSpacing(2)
        self.__redBox = QVBoxLayout()
        self.__redBox.setContentsMargins(0, 0, 0, 0)
        self.__redBox.setSpacing(2)

        for box, title in ((self.__blueBox, '蓝方'), (self.__redBox, '红方')):
            column = QWidget(columns)
            inner = QVBoxLayout(column)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(2)

            head = QWidget(column)
            headLayoutInner = QHBoxLayout(head)
            headLayoutInner.setContentsMargins(6, 0, 10, 2)
            headLayoutInner.setSpacing(8)

            titleLabel = QLabel(f'{title} · 伤害 / 承伤 / 参团', head)
            titleLabel.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
            headLayoutInner.addWidget(titleLabel, 1)

            inner.addWidget(head)
            inner.addLayout(box)
            columnLayout.addWidget(column, 1)

        contentLayout.addWidget(columns)
        contentLayout.addStretch(1)

        self.body.addWidget(self.__content, 1)

        # ---- 四位联动：地图 / 曲线 / 事件条 / 表格 ----
        self.__rows = []
        self.__players = {}
        self.__events = {}
        self.__selectedId = ''
        self.__selectedPlayer = ''
        self.__me = ''

        self.__minimap.hovered.connect(self.__onHoverEvent)
        self.__minimap.picked.connect(self.__onPickEvent)
        self.__strip.hovered.connect(self.__onHoverEvent)
        self.__strip.picked.connect(self.__onPickEvent)
        self.__chart.picked.connect(self.__onPickMinute)

        self.footNote('占比按本队计算；评分是本地自算，不是官方评分')

    # ------------------------------------------------------------------ 对外

    def load(self, gameId: int, puuid: str = '', detail: dict = None):
        """打开一场复盘；detail 已有时可直接给，省一次请求"""
        self.__gameId = int(gameId)
        self.__puuid = puuid or ''
        self.__detail = detail
        self.titleBar.subtitleLabel.setText(f"#{gameId}")

        # 先给骨架和状态，别让人盯着空白猜「是不是没拿到」
        self.__status.setText('正在读客户端缓存…')
        self.__strip.setMessage('正在读这局的时间轴…')
        self.__chart.setData([], [])
        self.__chart.setEvents([])
        self.__minimap.setData([], {})

        if self.__task and not self.__task.done():
            self.__task.cancel()

        self.__task = asyncio.ensure_future(self.__run())

    # 时间轴第一次常常拉不到：客户端还没把这一局的分钟数据备好。实测同一局
    # 先 GET 一次 404、隔几秒再来就是 200。所以这里自己重试，不要一上来就
    # 把「没有时间轴」摆给用户看 —— 那正是「退出再进才有数据」的来源。
    TIMELINE_ATTEMPTS = 3
    TIMELINE_BACKOFF = (0.4, 1.0)

    async def __fetchTimeline(self):
        error = None

        for attempt in range(self.TIMELINE_ATTEMPTS):
            try:
                return await connector.getGameTimeline(self.__gameId)
            except Exception as e:
                error = e
                delay = self.TIMELINE_BACKOFF[
                    min(attempt, len(self.TIMELINE_BACKOFF) - 1)]
                logger.info(
                    f'timeline attempt {attempt + 1} failed '
                    f'{self.__gameId}: {e}', TAG)
                await asyncio.sleep(delay)

        logger.warning(
            f'timeline unavailable after retries {self.__gameId}: {error}', TAG)

        return None

    async def __ownerPuuid(self):
        """没人告诉我「我是谁」时去问客户端，不然高亮不出自己那一行"""
        try:
            summoner = await connector.getCurrentSummoner()

            return (summoner or {}).get('puuid') or ''
        except Exception as e:
            logger.info(f'owner puuid unavailable: {e}', TAG)

            return ''

    async def __run(self):
        try:
            detail = self.__detail

            if not detail:
                detail = await connector.getGameDetailByGameId(self.__gameId)

            if not detail:
                raise RuntimeError('empty game detail')

            puuid = self.__puuid or await self.__ownerPuuid()
            timeline = await self.__fetchTimeline()

            self.__review = buildReview(detail, timeline, puuid)
            self.__render()

            # 底图是运行时素材（游戏资源不入库）：先按纯色底把点位画出来，
            # 下载在渲染之后补，不挡第一帧
            if await ensureMinimap():
                self.__minimap.reloadMap()
        except Exception as e:
            logger.exception(f'review failed {self.__gameId}', e, TAG)
            self.__result.setText('复盘读取失败')
            self.__meta.setText('客户端可能没响应，或这场记录已过期')
            self.__strip.setMessage('这局读不出来，可以退出再试一次')
        finally:
            self.__status.setText('')

    def __retryTimeline(self):
        """只补时间轴：详情已经在手，重跑一遍整条加载最省事"""
        if self.__gameId is None:
            return

        self.load(self.__gameId, self.__puuid, detail=self.__detail)

    # ------------------------------------------------------------------ 渲染

    def __render(self):
        review = self.__review or {}

        win = review.get('win')
        self.__result.setText('胜利' if win else ('失败' if win is False else '—'))
        self.__result.setStyleSheet(
            f"color: {color('win') if win else color('red')}; " + font(17, bold=True))

        gold = review.get('gold') or {}
        kills = review.get('kills') or {}
        self.__meta.setText(
            f"{review.get('minutes', 0)} 分钟 · 击杀 {kills.get('blue', 0)} : "
            f"{kills.get('red', 0)} · 经济 {_num(gold.get('blue', 0))} : "
            f"{_num(gold.get('red', 0))}")

        objectives = review.get('objectives') or {}
        blue = objectives.get('blue') or {}
        red = objectives.get('red') or {}
        self.__objectives.setText(
            f"蓝 塔 {blue.get('tower', 0)} 龙 {blue.get('dragon', 0)} "
            f"男 {blue.get('baron', 0)} ｜ "
            f"红 塔 {red.get('tower', 0)} 龙 {red.get('dragon', 0)} "
            f"男 {red.get('baron', 0)}")

        self.__chart.setData(review.get('series') or [], review.get('marks') or [])

        # 没有曲线只有两种情况：时间轴真缺，或者这局本来就没有分钟数据。
        # 前者给重试，后者（重开局 / 数据过期）说明白就行
        hasSeries = bool(review.get('series'))
        self.__retryRow.setVisible(
            not hasSeries and review.get('timelineAvailable') is False)

        # 没有曲线就把画布收起来：留一块空网格加一句「没有时间轴」比不显示更糟
        self.__chart.setVisible(hasSeries)

        names = {}

        for row in (review.get('blue') or []) + (review.get('red') or []):
            names[row.get('participantId')] = (
                row.get('name') or f"#{row.get('championId')}")

        events = review.get('events') or []
        players = {}

        for row in (review.get('blue') or []) + (review.get('red') or []):
            players[row.get('puuid') or ''] = {
                'name': names.get(row.get('participantId'), ''),
                'championId': row.get('championId'),
                'side': row.get('teamId'),
            }

        self.__players = players
        self.__events = {event['id']: event for event in events}
        self.__selectedId = ''

        self.__minimap.setData(events, players)
        self.__minimap.setSelection('', self.__me or '')

        # 一局上百个事件，一分钟一条竖线才不至于把曲线糊成栅栏
        seen = set()
        marks = []
        for event in events:
            minute = event.get('minute', 0)
            if minute in seen:
                continue
            seen.add(minute)
            marks.append(event)
        self.__chart.setEvents(marks)
        self.__chart.setSelectedMinute(None)

        hasEvents = bool(events)
        timelineOk = bool(review.get('timelineAvailable')) and hasSeries

        if hasEvents:
            self.__strip.setData(events, players)
        elif timelineOk:
            self.__strip.setMessage('这一局没有单杀、团战或资源事件可列')
        else:
            self.__strip.setMessage('没有这局的分钟数据，只显示经济曲线与战绩总览')

        # 三段小结：哪一段开始崩，比逐条读事件快
        while self.__phaseLayout.count():
            item = self.__phaseLayout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

        for phase in (review.get('phases') or []):
            self.__phaseLayout.addWidget(PhaseHeader(phase, self.__phaseRow))

        self.__phaseLayout.addStretch(1)
        self.__phaseRow.setVisible(bool(review.get('phases')))

        while self.__markLayout.count():
            item = self.__markLayout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

        for mark in (review.get('marks') or [])[:7]:
            self.__markLayout.addWidget(MarkPill(mark, self.__markRow))

        self.__markLayout.addStretch(1)

        # 交互提示放最右，不占小地图的高度
        self.__mapHint = QLabel('点地图或事件卡看这一条，点空白处取消', self.__markRow)
        self.__mapHint.setStyleSheet(
            f"color: {color('textMuted')}; " + font(9))
        self.__markLayout.addWidget(self.__mapHint)

        mePuuid = (review.get('me') or {}).get('puuid') or ''
        self.__me = mePuuid
        self.__rows = []

        for box, rows in ((self.__blueBox, review.get('blue') or []),
                          (self.__redBox, review.get('red') or [])):
            while box.count():
                item = box.takeAt(0)
                widget = item.widget()

                if widget:
                    widget.deleteLater()

            for row in rows:
                widget = ReviewRow(row, row.get('puuid') == mePuuid,
                                   self.__content)
                widget.picked.connect(self.__selectPlayer)
                box.addWidget(widget)
                self.__rows.append(widget)

        self.__content.adjustSize()

    # ------------------------------------------------------------ 四处联动

    def __onHoverEvent(self, eventId: str):
        """悬停：地图上的点和事件条互相点亮，不改变已选中的那一笔"""
        self.__minimap.setHighlight(eventId)
        self.__strip.setHighlight(eventId)

    def __onPickEvent(self, eventId: str):
        if not eventId:
            self.__clearSelection()

            return

        self.__selectEvent(eventId)

    def __onPickMinute(self, minute):
        """曲线上的点击：把这一分钟的事件挑出来，多个就轮着选"""
        if minute is None:
            self.__clearSelection()

            return

        candidates = [
            event for event in self.__events.values()
            if event.get('minute') == minute
        ]

        if not candidates:
            self.__minimap.setSelection('', self.__selectedPlayer)
            self.__chart.setSelectedMinute(minute)

            return

        current = self.__selectedId
        ids = [event['id'] for event in candidates]
        index = ids.index(current) + 1 if current in ids else 0
        self.__selectEvent(ids[index % len(ids)])

    def __selectEvent(self, eventId: str):
        event = self.__events.get(eventId)

        if not event:
            return

        self.__selectedId = eventId
        self.__chart.setSelectedMinute(event.get('minute'))
        self.__minimap.setSelection(eventId, '')
        self.__strip.setSelection(eventId)

        targets = set(event.get('participants') or [])

        for widget in self.__rows:
            widget.setSelected(widget.puuid in targets)

    def __selectPlayer(self, puuid: str):
        """点表格里某个人：地图只留他的事件，曲线上标出他的每一笔"""
        if not puuid:
            self.__clearSelection()

            return

        self.__selectedPlayer = puuid
        self.__selectedId = ''
        self.__minimap.setSelection('', puuid)
        self.__chart.setSelectedMinute(None)
        self.__strip.setSelection('')

        for widget in self.__rows:
            widget.setSelected(widget.puuid == puuid)

    def __clearSelection(self):
        self.__selectedId = ''
        self.__selectedPlayer = ''
        self.__chart.setSelectedMinute(None)
        self.__minimap.setSelection('', '')
        self.__strip.setSelection('')

        for widget in self.__rows:
            widget.setSelected(False)

    def closeEvent(self, e):
        if self.__task and not self.__task.done():
            self.__task.cancel()
        super().closeEvent(e)
