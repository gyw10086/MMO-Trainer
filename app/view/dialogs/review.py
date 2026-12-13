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

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                             QScrollArea, QSizePolicy, QStackedWidget,
                             QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.qfluentwidgets import IndeterminateProgressRing
from app.lol.connector import connector
from app.lol.review import buildReview
from app.view.dialogs.base import ModalShell

TAG = 'ReviewDialog'

SHELL_W = 980
SHELL_H = 720

ICON_DIR = 'app/resource/game/champion icons'

SIDE_TONES = {'blue': 'brand', 'red': 'red'}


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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.series = []
        self.marks = []

    def setData(self, series, marks):
        self.series = series or []
        self.marks = marks or []
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        rect = QRectF(self.rect()).adjusted(0, 16, -2, -20)

        if len(self.series) < 2:
            # 空态交给下面那条「时间轴还没备好 + 重试」，这里再画一遍就重复了
            return

        minutes = [point['minute'] for point in self.series]
        values = [point['blue'] for point in self.series]
        values += [point['red'] for point in self.series]

        lastMinute = max(1, max(minutes))
        maxValue = max(1, max(values))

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


class ReviewRow(QFrame):
    """一行玩家：图标、名字、KDA、三列占比、评分

    44px 行高是照着详情页的队伍条定的（那边 38 + 上下留白），再矮就放不下
    两行字（名字 + 分路）。
    """

    HEIGHT = 44

    def __init__(self, row: dict, isMe: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName('reviewRow')
        self.row = row or {}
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

        if isMe:
            self.setStyleSheet(
                f"QFrame#reviewRow {{ background: {color('chipBg')};"
                f" border-radius: 8px; }}")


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

        self.__objectives = QLabel('', self.__head)
        self.__objectives.setStyleSheet(f"color: {color('textSub')}; " + mono(10))
        self.__objectives.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        headLayout.addWidget(self.__objectives)

        contentLayout.addWidget(self.__head)

        # ---- 中段三视图：经济曲线 / 时间树 / 人头分布 ----
        self.__tabs = QWidget(self.__content)
        tabLayout = QHBoxLayout(self.__tabs)
        tabLayout.setContentsMargins(0, 0, 0, 0)
        tabLayout.setSpacing(4)

        self.__tabButtons = []

        for index, text in enumerate(('经济曲线', '时间树', '人头分布')):
            button = QPushButton(text, self.__tabs)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(24)
            button.clicked.connect(
                lambda _=False, page=index: self.__setTab(page))
            tabLayout.addWidget(button)
            self.__tabButtons.append(button)

        tabLayout.addStretch(1)
        contentLayout.addWidget(self.__tabs)

        self.__stack = QStackedWidget(self.__content)
        self.__chromeHeight = 300
        self.__stack.setMinimumHeight(self.__chromeHeight)

        self.__chart = GoldChart(self.__stack)
        self.__tree = TimelineTree(self.__stack)
        self.__heat = KillHeat(self.__stack)

        for page in (self.__chart, self.__tree, self.__heat):
            self.__stack.addWidget(page)

        contentLayout.addWidget(self.__stack, 1)
        self.__setTab(0)

        # ---- 时间轴缺席时的补救：说清楚原因，给一个重试 ----
        self.__retryRow = QWidget(self.__content)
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
        contentLayout.addWidget(self.__retryRow)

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

        # ---- 加载遮罩 ----
        self.__loading = QWidget(self.__content)
        loadingLayout = QVBoxLayout(self.__loading)
        loadingLayout.addStretch(1)
        ring = IndeterminateProgressRing()
        ring.setFixedSize(36, 36)
        loadingLayout.addWidget(ring, 0, Qt.AlignHCenter)
        tip = QLabel('正在读取这局的时间轴…', self.__loading)
        tip.setAlignment(Qt.AlignCenter)
        tip.setStyleSheet(f"color: {color('textSub')}; " + font(11))
        loadingLayout.addWidget(tip)
        loadingLayout.addStretch(1)
        self.__loading.hide()

        self.footNote('占比按本队计算；评分是本地自算，不是官方评分')

    # ------------------------------------------------------------------ 对外

    def load(self, gameId: int, puuid: str = '', detail: dict = None):
        """打开一场复盘；detail 已有时可直接给，省一次请求"""
        self.__gameId = int(gameId)
        self.__puuid = puuid or ''
        self.__detail = detail
        self.titleBar.subtitleLabel.setText(f"#{gameId}")

        self.__loading.setGeometry(self.__content.rect())
        self.__loading.show()
        self.__loading.raise_()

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
        except Exception as e:
            logger.exception(f'review failed {self.__gameId}', e, TAG)
            self.__result.setText('复盘读取失败')
            self.__meta.setText('客户端可能没响应，或这场记录已过期')
        finally:
            self.__loading.hide()

    def __retryTimeline(self):
        """只补时间轴：详情已经在手，重跑一遍整条加载最省事"""
        if self.__gameId is None:
            return

        self.load(self.__gameId, self.__puuid, detail=self.__detail)

    def __setTab(self, index):
        if not 0 <= index < len(self.__tabButtons):
            return

        self.__stack.setCurrentIndex(index)

        for position, button in enumerate(self.__tabButtons):
            active = position == index
            button.setChecked(active)
            button.setStyleSheet(
                f"QPushButton {{ "
                f"color: {color('text') if active else color('textMuted')}; "
                f"background: {color('chipBg') if active else 'transparent'}; "
                f"border: none; border-radius: 6px; padding: 0 10px; }}"
                + font(10, bold=active))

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

        self.__tree.setData(review.get('phases') or [], names)
        self.__heat.setData(review.get('killMap') or {})

        # 时间树 / 人头分布都靠 timeline；没有就把这两个页签禁掉，别点进去空
        timelineOk = bool(review.get('timelineAvailable'))

        for index, button in enumerate(self.__tabButtons):
            button.setEnabled(index == 0 or timelineOk)

        if not timelineOk and self.__stack.currentIndex() != 0:
            self.__setTab(0)

        while self.__markLayout.count():
            item = self.__markLayout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.deleteLater()

        for mark in (review.get('marks') or [])[:7]:
            self.__markLayout.addWidget(MarkPill(mark, self.__markRow))

        self.__markLayout.addStretch(1)

        mePuuid = (review.get('me') or {}).get('puuid') or ''

        for box, rows in ((self.__blueBox, review.get('blue') or []),
                          (self.__redBox, review.get('red') or [])):
            while box.count():
                item = box.takeAt(0)
                widget = item.widget()

                if widget:
                    widget.deleteLater()

            for row in rows:
                box.addWidget(ReviewRow(row, row.get('puuid') == mePuuid,
                                        self.__content))

        self.__content.adjustSize()

    def closeEvent(self, e):
        if self.__task and not self.__task.done():
            self.__task.cancel()
        super().closeEvent(e)
