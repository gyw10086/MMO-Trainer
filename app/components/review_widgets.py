# coding:utf-8
"""复盘用到的绘制与卡片控件

这一支只放「怎么画」：经济曲线之外的胶囊、地图面板、事件卡条、十人表行、
时间树、人头热区。页面本身在 pp/view/review_interface.py，旧的复盘浮层
（ReviewDialog）已经删掉 —— 复盘只有一级页一套，别再长出第二套。

数据全部来自 pp/lol/review.py。
"""
import asyncio
import os
import time

from PyQt5.QtCore import (QEasingCurve, QEvent, QPoint, QPointF,
                          QPropertyAnimation, QRectF, Qt, pyqtSignal)
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout,
                             QLabel, QPushButton, QScrollArea, QSizePolicy,
                             QStackedWidget, QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.qfluentwidgets import IndeterminateProgressRing
from app.lol.connector import connector
from app.lol.map_asset import ensureMinimap, minimapPath
from app.lol.review import buildReview, formatClock
from app.view.dialogs.base import ModalShell

TAG = 'ReviewDialog'

SHELL_W = 980
SHELL_H = 720

ICON_DIR = 'app/resource/game/champion icons'

def _clockOf(item) -> str:
    """事件时间：带毫秒时间戳就出 `mm:ss`（数据本身精确到毫秒），
    只有分钟时退回 `N′` —— 老数据 / 合成数据仍然能显示
    """
    if item.get('t') is not None:
        return formatClock(item.get('t'))

    return f"{item.get('minute', 0)}′"


SIDE_TONES = {'blue': 'brand', 'red': 'red'}

# 行里存的 LCU 分路 -> 界面中文，和过滤菜单里的叫法一致
LANE_LABELS = {'TOP': '上单', 'JUNGLE': '打野', 'MIDDLE': '中单',
               'BOTTOM': 'AD', 'UTILITY': '辅助'}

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

        label = QLabel(f"{_clockOf(mark)} {mark.get('label', '')}", self)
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
            # 压一层暗色：官方底图偏亮，点位和它抢视线。
            # 这一层固定用深色 —— 浅色主题的 bgWindow 是浅灰白，盖上去整张
            # 地图会发白，看起来像加了一层滤镜。
            painter.fillRect(rect, QColor(15, 16, 18, 0x66))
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
                    # 圈内心也一样固定深色：浅色主题下用 bgWindow 会变成白洞
                    painter.setBrush(QColor(15, 16, 18, 0xAA))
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
        text = f"{_clockOf(item)} {item.get('text') or ''}"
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


def _sideColor(row, soft: bool = False) -> str:
    """阵营色：蓝方走品牌蓝、红方走红

    行数据里的 side 可能是 'blue'/'red' 也可能是 100/200，这里都认。
    """
    side = (row or {}).get('side')
    blue = side in (100, 'blue')

    return color('brand' if blue else 'red')


class EventCard(QFrame):
    """事件条上的一张卡：分钟 + 事件名 + 一句话"""

    WIDTH = 188
    HEIGHT = 78
    DRAG_SLOP = 6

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

        minute = QLabel(_clockOf(self.event), self)
        minute.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        top.addWidget(minute)

        kindText, kindTone = _eventKind(self.event)
        kind = QLabel(kindText, self)
        kind.setStyleSheet(f"color: {kindTone}; " + font(11, bold=True))
        top.addWidget(kind)
        top.addStretch(1)
        layout.addLayout(top)

        # 击杀类事件把「谁杀谁」拆成两个标签：杀人者跟自己队友同色、被杀者
        # 跟对面同色。原来整行一个灰标签，一眼分不出谁是哪边的。
        killer = (players or {}).get(self.event.get('killer')) or {}
        victim = (players or {}).get(self.event.get('victim')) or {}

        if killer.get('name') and victim.get('name'):
            detail = QHBoxLayout()
            detail.setContentsMargins(0, 0, 0, 0)
            detail.setSpacing(4)
            budget = self.WIDTH - 34

            # 谁杀谁：A → B 紧凑排一行，多出来的空放在最右边。
            # 先量出杀人者占多宽，剩下的宽度再给被害者，长名字各自省略，
            # 不让箭头或名字顶出卡外。
            for row, prefix in ((killer, ''), (victim, '→')):
                if prefix:
                    arrow = QLabel(prefix, self)
                    arrow.setStyleSheet(
                        f"color: {color('textMuted')}; " + font(11))
                    detail.addWidget(arrow)
                    budget -= arrow.sizeHint().width() + 4

                name = QLabel(row.get('name') or '', self)
                name.setStyleSheet(
                    f"color: {_sideColor(row)}; " + font(11, bold=True))
                name.setToolTip(row.get('name') or '')
                name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                metrics = name.fontMetrics()
                limit = budget if prefix else budget // 2
                text = metrics.elidedText(
                    row.get('name') or '', Qt.ElideRight, max(24, limit))
                name.setText(text)
                budget -= metrics.horizontalAdvance(text)
                detail.addWidget(name)

            detail.addStretch(1)
            layout.addLayout(detail)
        else:
            detailText = QLabel(self.event.get('text') or '', self)
            detailText.setStyleSheet(
                f"color: {color('textSub')}; " + font(11))
            metrics = detailText.fontMetrics()
            detailText.setText(metrics.elidedText(
                self.event.get('text') or '', Qt.ElideRight,
                self.WIDTH - 22))
            layout.addWidget(detailText)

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

            # 1px 边在深色底上几乎看不出阵营，加粗到 2px
            avatar.setStyleSheet(
                f"border: 2px solid {_sideColor(row)}; border-radius: 5px;")
            crew.addWidget(avatar)

        crew.addStretch(1)
        layout.addLayout(crew)

        # 按下先不选：等松手且没有拖动才算一次点击，
        # 这样在卡片上按住往左右拖是滚动事件条，而不是选中这张卡
        self.__pressPos = None
        self.__pressMoved = False
        self.__applyStyle()

    def __tooltip(self, players) -> str:
        event = self.event
        names = []

        for puuid in event.get('participants') or []:
            row = (players or {}).get(puuid) or {}

            if row.get('name'):
                names.append(row['name'])

        lines = [f"{_clockOf(event)} {event.get('text') or ''}"]

        if names:
            lines.append('参与者：' + '、'.join(names[:4]))

        return '\n'.join(lines)

    def setDimmed(self, dimmed: bool):
        """过滤掉的卡片只变灰、不移除：位置还在，点得动，只是不抢眼

        用透明度而不是改每个子标签的颜色 —— 卡里颜色有五套（阵营/文字/
        边框），逐个改很容易漏。
        """
        if dimmed:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(0.38)
            self.setGraphicsEffect(effect)
        else:
            self.setGraphicsEffect(None)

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
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return

        self.__pressPos = event.pos()
        self.__pressMoved = False
        event.accept()

    def mouseMoveEvent(self, event):
        if self.__pressPos is not None and (event.buttons() & Qt.LeftButton):
            if (event.pos() - self.__pressPos).manhattanLength() >= self.DRAG_SLOP:
                self.__pressMoved = True

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.__pressPos is not None:
            moved = self.__pressMoved
            self.__pressPos = None
            self.__pressMoved = False

            if not moved and self.rect().contains(event.pos()):
                self.picked.emit(self.event.get('id') or '')

            event.accept()
            return

        super().mouseReleaseEvent(event)


class EventStrip(QScrollArea):
    """横向事件条：只放「值得点」的事件，滚不完就横向滚"""

    DRAG_SLOP = 6
    FLING_MS = 220
    FLING_DURATION = 260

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
        self.__pressX = None
        self.__pressValue = 0
        self.__dragging = False
        self.__samples = []
        self.__scrollAnim = None

        # 卡片自己会吃掉按下/移动事件，所以拖动从事件过滤里接：
        # 整条横条（卡片、卡片里的标签、空隙）按住往左右拖 = 横向滚动
        self.viewport().installEventFilter(self)
        self.__body.installEventFilter(self)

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
            " min-width: 40px; border-radius: 4px; margin: 2px 1px 0 1px; }"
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
            label.installEventFilter(self)
            self.__layout.addWidget(label)

        self.__layout.addStretch(1)

    def __clear(self):
        self.__cards = {}

        while self.__layout.count():
            item = self.__layout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

    def setData(self, events, players, focus=None):
        self.__clear()

        for event in events or []:
            card = EventCard(event, players, self.__body)
            # focus = 当前过滤命中的事件 id 集合；None 表示不过滤，全部正常
            if focus is not None:
                card.setDimmed(event.get('id') not in focus)
            card.hovered.connect(self.hovered.emit)
            card.picked.connect(self.picked.emit)
            card.installEventFilter(self)

            for child in card.findChildren(QLabel):
                child.installEventFilter(self)

            self.__layout.addWidget(card)
            self.__cards[event.get('id')] = card

        self.__layout.addStretch(1)

    def setSelection(self, eventId: str, center: bool = False):
        """点亮某张卡

        `center=False`（用户自己点的卡）时**不碰滚动位置**——点一下就被拽到
        最左是很难受的；`center=True`（从曲线/地图选过来的）才把卡片滚到
        正中，让人看清"点的是哪一条"。
        """
        for key, card in self.__cards.items():
            card.setSelected(key == eventId)

        card = self.__cards.get(eventId)

        if card is None or not center:
            return

        bar = self.horizontalScrollBar()
        target = card.x() - max(0, (self.viewport().width() - card.width()) // 2)
        target = max(0, min(target, bar.maximum()))

        if target == bar.value():
            return

        anim = self.__anim()
        anim.stop()
        anim.setDuration(160)
        anim.setStartValue(bar.value())
        anim.setEndValue(target)
        anim.start()

    def setHighlight(self, eventId: str):
        """悬停点亮：地图上悬停的那一笔，在事件条里也亮一下"""
        for key, card in self.__cards.items():
            card.setHighlight(key == eventId)

    # ------------------------------------------------------------ 拖动横向滚动
    def __anim(self):
        if self.__scrollAnim is None:
            bar = self.horizontalScrollBar()
            self.__scrollAnim = QPropertyAnimation(bar, b'value', self)
            self.__scrollAnim.setEasingCurve(QEasingCurve.OutCubic)

        return self.__scrollAnim

    def eventFilter(self, obj, event):
        kind = event.type()

        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            bar = self.horizontalScrollBar()

            if bar.maximum() <= 0:
                return False

            self.__pressX = event.globalPos().x()
            self.__pressValue = bar.value()
            self.__dragging = False
            self.__samples = [(time.monotonic(), bar.value())]
            return False

        if kind == QEvent.MouseMove and self.__pressX is not None:
            if not (event.buttons() & Qt.LeftButton):
                self.__pressX = None
                self.__dragging = False
                return False

            dx = event.globalPos().x() - self.__pressX

            if not self.__dragging and abs(dx) >= self.DRAG_SLOP:
                self.__dragging = True

                if self.__scrollAnim is not None:
                    self.__scrollAnim.stop()

                self.viewport().setCursor(Qt.ClosedHandCursor)

            if self.__dragging:
                bar = self.horizontalScrollBar()
                bar.setValue(max(0, min(self.__pressValue - dx, bar.maximum())))
                self.__samples.append((time.monotonic(), bar.value()))

                if len(self.__samples) > 12:
                    del self.__samples[:len(self.__samples) - 12]

                return True

            return False

        if kind == QEvent.MouseButtonRelease and self.__pressX is not None:
            was = self.__dragging
            samples = self.__samples
            self.__pressX = None
            self.__dragging = False
            self.__samples = []

            if was:
                self.viewport().unsetCursor()
                self.__fling(samples)
                # 拖动结束的松开不算点击，避免顺手选中一张卡
                return True

            return False

        if kind == QEvent.Wheel:
            # 卡片 / 标签上的滚轮也转成横向滚动：它们会吃掉事件，
            # 不能指望冒泡到 QScrollArea 的 wheelEvent
            bar = self.horizontalScrollBar()
            delta = event.angleDelta().y() or event.angleDelta().x()

            if delta and bar.maximum() > 0:
                bar.setValue(bar.value() - delta)
                event.accept()
                return True

        return super().eventFilter(obj, event)

    def __fling(self, samples):
        """松手后的惯性：按拖动末尾的速度再滑一小段"""
        if len(samples) < 2:
            return

        now = time.monotonic()
        recent = [item for item in samples if now - item[0] <= 0.12]

        if len(recent) < 2:
            recent = samples[-2:]

        dt = recent[-1][0] - recent[0][0]

        if dt <= 0.001:
            return

        velocity = (recent[-1][1] - recent[0][1]) / dt

        if abs(velocity) < 0.05:
            return

        bar = self.horizontalScrollBar()
        # velocity 是 px/秒，FLING_MS 是毫秒：先换成秒再乘
        step = velocity * self.FLING_MS / 1000.0
        # 一次甩动最多滑一屏多一点：再快也不让整条一下飞到最右
        limit = max(0.0, self.viewport().width() * 1.2)
        step = max(-limit, min(step, limit))
        target = bar.value() + step
        target = int(max(0, min(target, bar.maximum())))

        if target == bar.value():
            return

        anim = self.__anim()
        anim.stop()
        anim.setDuration(self.FLING_DURATION)
        anim.setStartValue(bar.value())
        anim.setEndValue(target)
        anim.start()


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
        # 行里只显示占比和评分；排序按经济/输出/承伤时这些数在悬停提示里看
        self.setToolTip(
            f"经济 {float(row.get('goldEarned') or 0) / 1000:.1f}k · "
            f"输出 {float(row.get('totalDamageDealtToChampions') or 0):,.0f} · "
            f"承伤 {float(row.get('totalDamageTaken') or 0):,.0f} · "
            f"参团 {(float(row.get('killParticipation') or 0)) * 100:.0f}% · "
            f"评分 {float(row.get('score') or 0):.1f}\n点击查看生涯")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 10, 2)
        layout.setSpacing(8)

        # 阵营色条：光看文字「蓝方 / 红方」要读字才分得清，左边一根色条更快
        sideBar = QFrame(self)
        sideBar.setObjectName('reviewRowSide')
        sideBar.setFixedSize(2, 24)
        sideBar.setStyleSheet(
            f"background: {_sideColor(self.row)}; border-radius: 1px;")
        layout.addWidget(sideBar)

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
        # 名字 + 分路两行：44px 行高刚好装下（11px 名字 + 9px 分路）
        nameColumn = QWidget(self)
        nameColumn.setFixedWidth(96)
        nameLayout = QVBoxLayout(nameColumn)
        nameLayout.setContentsMargins(0, 0, 0, 0)
        nameLayout.setSpacing(0)

        name = QLabel(rawName, nameColumn)
        name.setStyleSheet(
            f"color: {color('text') if isMe else color('textSub')}; "
            + font(11, bold=isMe))
        name.setFixedWidth(96)
        name.setToolTip(rawName)
        # 名字列定宽 + 省略：不定宽的话长名字会把后面的 KDA 挤歪，
        # 十行一列就再也对不齐了
        metrics = name.fontMetrics()
        name.setText(metrics.elidedText(rawName, Qt.ElideRight, 92))
        nameLayout.addWidget(name)

        lane_code = row.get('position') or row.get('lane') or ''
        lane_text = LANE_LABELS.get(lane_code, '')

        if lane_text:
            laneLabel = QLabel(lane_text, nameColumn)
            laneLabel.setFixedWidth(96)
            laneLabel.setStyleSheet(f"color: {color('textMuted')}; " + font(9))
            nameLayout.addWidget(laneLabel)

        layout.addWidget(nameColumn)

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

        minute = QLabel(_clockOf(entry), self)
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
