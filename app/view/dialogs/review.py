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
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSizePolicy,
                             QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono, withAlpha
from app.common.logger import logger
from app.common.qfluentwidgets import IndeterminateProgressRing
from app.lol.connector import connector
from app.lol.review import buildReview
from app.view.dialogs.base import ModalShell

TAG = 'ReviewDialog'

SHELL_W = 980
SHELL_H = 600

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
            painter.setPen(QColor(color('textMuted')))
            painter.setFont(QFont(self.font().family(), 9))
            painter.drawText(rect, Qt.AlignCenter, '这局没有拿到时间轴')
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

        # ---- 曲线 ----
        self.__chart = GoldChart(self.__content)
        contentLayout.addWidget(self.__chart)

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

    async def __run(self):
        try:
            detail = self.__detail

            if not detail:
                detail = await connector.getGameDetailByGameId(self.__gameId)

            timeline = None

            try:
                timeline = await connector.getGameTimeline(self.__gameId)
            except Exception as e:
                # 时间轴缺席只影响曲线与节点，不该让整张复盘卡打不开
                logger.info(f'timeline unavailable {self.__gameId}: {e}', TAG)

            self.__review = buildReview(detail, timeline, self.__puuid)
            self.__render()
        except Exception as e:
            logger.exception(f'review failed {self.__gameId}', e, TAG)
            self.__result.setText('复盘读取失败')
            self.__meta.setText('客户端可能没响应，或这场记录已过期')
        finally:
            self.__loading.hide()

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
