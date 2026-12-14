# coding:utf-8
"""复盘主图：经济差曲线

和原来那条「两条总量线」不同，这里画的是**差值**：零轴上方是蓝方领先、下方
是红方领先，曲线穿过零轴的位置就是这局被反超 / 反超回来的瞬间 —— 复盘真正
要看的就那一下。

三种序列可以切换（经济差 / 总经济 / 经验差），都是 timeline 里现成的
`totalGold` 与 `xp`；没有分钟数据时由页面负责降级，这里只管画。
"""
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget

from app.common.design_tokens import color, fontObject, sideColor, withAlpha

SERIES = (
    ('diff', '经济差'),
    ('gold', '总经济'),
    ('xp', '经验差'),
)


def _mono(size=9, bold=False) -> QFont:
    font = QFont('Cascadia Mono')
    font.setFamilies(['Cascadia Mono', 'Consolas', 'monospace'])
    font.setPixelSize(size)
    font.setWeight(QFont.Bold if bold else QFont.Normal)
    return font


def _value(series, minute, key):
    """按分钟线性插值，端点外取端点值"""
    if not series:
        return 0

    prev = series[0]

    for point in series[1:]:
        if point.get('minute', 0) >= minute:
            span = point.get('minute', 0) - prev.get('minute', 0)

            if not span:
                return point.get(key) or 0

            ratio = (minute - prev.get('minute', 0)) / span
            return (prev.get(key) or 0) + ((point.get(key) or 0) - (prev.get(key) or 0)) * ratio

        prev = point

    return series[-1].get(key) or 0


def _smooth(points):
    """过点三次贝塞尔（Catmull-Rom），折线在 30 个点上太硬"""
    path = QPainterPath()

    if not points:
        return path

    path.moveTo(points[0])

    for index in range(1, len(points)):
        p0 = points[index - 2] if index >= 2 else points[0]
        p1 = points[index - 1]
        p2 = points[index]
        p3 = points[index + 1] if index + 1 < len(points) else p2
        c1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6,
                     p1.y() + (p2.y() - p0.y()) / 6)
        c2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6,
                     p2.y() - (p3.y() - p1.y()) / 6)
        path.cubicTo(c1, c2, p2)

    return path


class ReviewChart(QWidget):
    """复盘主图

    * `setReview()` 灌数据；`setSeries()` 切序列；`setSelection()` 定位分钟
    * 悬停发 `hovered`，点击发 `picked`，两个都是整数分钟
    """

    hovered = pyqtSignal(int)
    picked = pyqtSignal(int)

    MARGIN_LEFT = 66
    MARGIN_TOP = 62
    MARGIN_RIGHT = 18
    MARGIN_BOTTOM = 52

    def __init__(self, parent=None):
        super().__init__(parent)

        self.review = {}
        # 过滤后的数据（只看某人 / 某一组对位）：None 表示看全量
        self.filtered = None
        self.series = 'diff'
        self.selected = -1
        self.hover = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(260)
        self.setCursor(Qt.PointingHandCursor)

    # ------------------------------------------------------------------ 数据
    def setReview(self, review):
        self.review = review or {}
        self.filtered = None
        rows = self.review.get('series') or []
        # 默认不选中：一进页面就把第 0 分钟标亮，胶囊会压住 y 轴最下面那个刻度
        self.selected = -1
        self.update()

    def setFiltered(self, events=None, marks=None, fights=None):
        """切换「只看谁」：传 None 恢复全量

        曲线本身（经济差/总经济）是整局的，不随人变；变的是标记、刻度、
        团战带这些跟「事件」走的图层。
        """
        if events is None and marks is None and fights is None:
            self.filtered = None
        else:
            self.filtered = {'events': events or [],
                             'marks': marks or [],
                             'fights': fights or []}

        self.update()

    def __events(self):
        if self.filtered is not None:
            return self.filtered.get('events') or []

        return self.review.get('events') or []

    def __marks(self):
        if self.filtered is not None:
            return self.filtered.get('marks') or []

        return self.review.get('marks') or []

    def __fights(self):
        if self.filtered is not None:
            return self.filtered.get('fights') or []

        return self.review.get('fights') or []

    def setSeries(self, key):
        if key not in [item[0] for item in SERIES]:
            return

        self.series = key
        self.update()

    def setSelection(self, minute: int):
        minute = int(minute)

        if minute != self.selected:
            self.selected = minute
            self.update()

    def setHoverMinute(self, minute: int):
        if minute != self.hover:
            self.hover = minute
            self.update()

    def selectedMinute(self) -> int:
        return self.selected

    # ------------------------------------------------------------------ 坐标
    def __rows(self):
        return self.review.get('series') or []

    def __duration(self) -> int:
        rows = self.__rows()
        last = rows[-1]['minute'] if rows else 0
        return max(int(last or 0), int(self.review.get('minutes') or 0), 1)

    def __plot(self) -> QRectF:
        return QRectF(self.MARGIN_LEFT, self.MARGIN_TOP,
                      max(10, self.width() - self.MARGIN_LEFT - self.MARGIN_RIGHT),
                      max(10, self.height() - self.MARGIN_TOP - self.MARGIN_BOTTOM))

    @staticmethod
    def __minuteOf(item) -> float:
        """事件落点：带毫秒时间戳就折成小数分钟，刻度/竖线才落得准；
        没有 t 的老数据退回整分钟
        """
        t = (item or {}).get('t')

        if t is not None:
            return (t or 0) / 60_000.0

        return float((item or {}).get('minute') or 0)

    def __toX(self, minute) -> float:
        plot = self.__plot()
        return plot.left() + minute / self.__duration() * plot.width()

    def __minuteAt(self, x) -> int:
        plot = self.__plot()

        if plot.width() <= 0:
            return 0

        minute = round((x - plot.left()) / plot.width() * self.__duration())
        return max(0, min(self.__duration(), int(minute)))

    def __bounds(self) -> tuple:
        """(下界, 上界)：差值序列取对称，总量序列取 0 到峰值"""
        rows = self.__rows()

        if not rows:
            return 0, 1

        if self.series == 'gold':
            peak = max(max(row.get('blue') or 0, row.get('red') or 0)
                       for row in rows)
            return 0, max(1000, peak * 1.05)

        key = 'delta' if self.series == 'diff' else 'xpDelta'
        peak = max(abs(row.get(key) or 0) for row in rows)
        bound = max(2000, (int(peak / 2000) + 1) * 2000)
        return -bound, bound

    def __toY(self, value, low, high) -> float:
        plot = self.__plot()

        if high == low:
            return plot.center().y()

        return plot.bottom() - (value - low) / (high - low) * plot.height()

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)

        rows = self.__rows()
        plot = self.__plot()
        low, high = self.__bounds()

        self.__drawGrid(painter, plot, low, high)
        self.__drawSeries(painter, plot, low, high)
        self.__drawKillTicks(painter, plot)
        self.__drawMarks(painter, plot)
        self.__drawFights(painter, plot)
        self.__drawSelection(painter, plot, low, high)
        self.__drawHover(painter, plot, low, high)
        self.__drawHeader(painter)

        if not rows:
            painter.setFont(fontObject(11))
            painter.setPen(QColor(color('textMuted')))
            painter.drawText(plot, Qt.AlignCenter, '这局没有分钟级数据')

        painter.end()

    def __drawGrid(self, painter, plot, low, high):
        painter.setFont(_mono(9))

        ticks = 4
        keys = []

        if low < 0:
            keys = [high, high / 2, 0, low / 2, low]
        else:
            keys = [high, high * 0.75, high * 0.5, high * 0.25, 0]

        for value in keys:
            y = self.__toY(value, low, high)
            painter.setPen(QPen(QColor(color('line')), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

            if abs(value) >= 1000:
                label = f'{value / 1000:.1f}k'.replace('.0k', 'k')
            else:
                label = f'{value:.0f}'

            # 总经济是绝对量，没有「正号」这回事；差值和经验差才需要
            if value > 0 and self.series != 'gold':
                label = '+' + label

            painter.setPen(QColor(color('textMuted' if value else 'textSub')))
            painter.drawText(QRectF(plot.left() - 52, y - 8, 46, 16),
                             Qt.AlignRight | Qt.AlignVCenter, label)

        step = 5 if self.__duration() <= 40 else 10

        for minute in range(0, self.__duration() + 1, step):
            x = self.__toX(minute)
            painter.setPen(QPen(QColor(color('line')), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor(color('textMuted')))
            painter.drawText(QRectF(x - 16, plot.bottom() + 4, 32, 14),
                             Qt.AlignCenter, f"{minute}'")

        if low < 0:
            zero = self.__toY(0, low, high)
            painter.setPen(QPen(QColor(color('borderStrong')), 1, Qt.DashLine))
            painter.drawLine(QPointF(plot.left(), zero), QPointF(plot.right(), zero))

    def __drawSeries(self, painter, plot, low, high):
        rows = self.__rows()

        if not rows:
            return

        blue = sideColor('blue')
        red = sideColor('red')

        if self.series == 'gold':
            for key, tone in (('blue', blue), ('red', red)):
                points = [QPointF(self.__toX(row['minute']),
                                  self.__toY(row.get(key) or 0, low, high))
                          for row in rows]
                path = _smooth(points)
                area = QPainterPath(path)
                area.lineTo(points[-1].x(), plot.bottom())
                area.lineTo(points[0].x(), plot.bottom())
                area.closeSubpath()
                painter.fillPath(area, QColor(withAlpha(tone, 0x1F)))
                painter.setPen(QPen(QColor(tone), 1.6))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)

            return

        key = 'delta' if self.series == 'diff' else 'xpDelta'
        points = [QPointF(self.__toX(row['minute']),
                          self.__toY(row.get(key) or 0, low, high))
                  for row in rows]
        zero = self.__toY(0, low, high)
        path = _smooth(points)

        for sign, tone in ((1, blue), (-1, red)):
            clip = QPainterPath()
            top = plot.top() if sign > 0 else zero
            bottom = zero if sign > 0 else plot.bottom()

            if bottom <= top:
                continue

            clip.addRect(QRectF(plot.left(), top, plot.width(), bottom - top))
            area = QPainterPath(path)
            area.lineTo(points[-1].x(), zero)
            area.lineTo(points[0].x(), zero)
            area.closeSubpath()
            painter.save()
            painter.setClipPath(clip)
            painter.fillPath(area, QColor(withAlpha(tone, 0x3D)))
            painter.restore()

        # 线按正负分段上色：一段领先一个颜色
        for index in range(1, len(points)):
            p1 = points[index - 1]
            p2 = points[index]
            tone = blue if (p1.y() + p2.y()) / 2 < zero else red
            painter.setPen(QPen(QColor(tone), 1.8))
            painter.drawLine(p1, p2)

    def __drawMarks(self, painter, plot):
        marks = self.__marks()

        if not marks:
            return

        painter.setFont(fontObject(9))
        used = []

        for mark in sorted(marks, key=lambda item: self.__minuteOf(item)):
            x = self.__toX(self.__minuteOf(mark))
            tone = sideColor(mark.get('side') or 'blue')
            text = mark.get('label') or ''
            width = painter.fontMetrics().width(text) + 14
            bx = min(max(plot.left(), x - width / 2), plot.right() - width)
            row = 0

            while any(abs(row - item[0]) < 0.5 and bx < item[2]
                      and bx + width > item[1] for item in used):
                row += 1

            used.append((row, bx, bx + width))
            box = QRectF(bx, plot.top() - 26 - row * 19, width, 17)
            painter.setPen(QPen(QColor(withAlpha(tone, 0x88 if mark.get('heavy')
                                                else 0x44)), 1))
            painter.setBrush(QColor(withAlpha(tone, 0x22)))
            painter.drawRoundedRect(box, 8.5, 8.5)
            painter.setPen(QColor(tone))
            painter.drawText(box, Qt.AlignCenter, text)

            painter.setPen(QPen(QColor(withAlpha(tone, 0x44)), 1, Qt.DashLine))
            painter.drawLine(QPointF(x, plot.top() - 8), QPointF(x, plot.bottom()))

    def __drawFights(self, painter, plot):
        fights = self.__fights()
        tone = color('brand')

        for fight in fights:
            count = fight.get('count') or 0
            x = self.__toX(fight.get('minute') or 0)
            # 窗口 2 分钟，画窄一点（0.6 窗宽）才不会和邻居连成一条线
            width = max(8, plot.width() / max(1, self.__duration()) * 1.2)
            alpha = min(0x22 + count * 0x1E, 0xAA)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(withAlpha(tone, alpha)))
            painter.drawRoundedRect(
                QRectF(x + 2, plot.bottom() + 22, width, 6), 3, 3)

    def __drawKillTicks(self, painter, plot):
        """每一次击杀都画一根细刻度

        顶部胶囊只放目标级别的节点，但用户想知道「这一分钟到底打没打」，
        所以把全部击杀按阵营画成贴底的短刻度，密的地方自然连成一条。
        """
        kills = self.__events()
        base = plot.bottom() - 2

        for event in kills:
            if event.get('kind') != 'kill':
                continue

            x = self.__toX(self.__minuteOf(event))
            tone = sideColor(event.get('side') or 'blue')
            painter.setPen(QPen(QColor(withAlpha(tone, 0xB0)), 2,
                                Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x, base), QPointF(x, base - 9))

    def __drawSelection(self, painter, plot, low, high):
        minute = self.selected

        if minute < 0:
            return

        x = self.__toX(minute)
        painter.fillRect(QRectF(x - 13, plot.top(), 26, plot.height()),
                         QColor(withAlpha(color('brand'), 0x12)))
        painter.setPen(QPen(QColor(color('brand')), 1.6))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        value, text = self.__readout(minute)
        painter.setFont(_mono(9, bold=True))
        width = painter.fontMetrics().width(text) + 18
        # 胶囊放到底部：顶部那条留给时间轴标签，放上去会和一血标签撞
        box = QRectF(min(max(plot.left(), x - width / 2), plot.right() - width),
                     plot.bottom() - 24, width, 18)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color('brand')))
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(QColor('#FFFFFF'))
        painter.drawText(box, Qt.AlignCenter, text)

    def __readout(self, minute) -> tuple:
        key = {'diff': 'delta', 'xp': 'xpDelta'}.get(self.series)

        if not key:
            blue = _value(self.__rows(), minute, 'blue')
            red = _value(self.__rows(), minute, 'red')
            return blue - red, f"{minute}' 差 {(blue - red) / 1000:+.1f}k"

        value = _value(self.__rows(), minute, key)
        return value, f"{minute}' {value / 1000:+.1f}k"

    def __drawHover(self, painter, plot, low, high):
        minute = self.hover

        if minute < 0:
            return

        rows = self.__rows()

        if not rows:
            return

        x = self.__toX(minute)
        blue = _value(rows, minute, 'blue')
        red = _value(rows, minute, 'red')
        delta = blue - red

        if self.series == 'diff':
            value = delta
        elif self.series == 'xp':
            value = _value(rows, minute, 'xpDelta')
        else:
            value = max(blue, red)

        y = self.__toY(value, low, high)
        painter.setPen(QPen(QColor(withAlpha(color('textSub'), 0x99)), 1,
                            Qt.DashLine))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        painter.setBrush(QColor(color('brand')))
        painter.drawEllipse(QPointF(x, y), 4, 4)

        line1 = f'{minute} 分钟 · 蓝 {blue / 1000:.1f}k / 红 {red / 1000:.1f}k'
        line2 = f'领先 {delta / 1000:+.1f}k'

        painter.setFont(fontObject(10))
        width1 = painter.fontMetrics().width(line1)
        painter.setFont(_mono(9))
        width2 = painter.fontMetrics().width(line2)
        width = max(width1, width2) + 24
        tx = x + 16

        if tx + width > plot.right() - 4:
            tx = x - width - 16

        box = QRectF(tx, plot.top() + 8, width, 48)
        painter.setPen(QPen(QColor(color('line')), 1))
        painter.setBrush(QColor(color('bgCard')))
        painter.drawRoundedRect(box, 8, 8)
        painter.setFont(fontObject(10))
        painter.setPen(QColor(color('text')))
        painter.drawText(QRectF(box.left() + 12, box.top() + 6, width - 24, 16),
                         Qt.AlignLeft | Qt.AlignVCenter, line1)
        painter.setFont(_mono(9))
        painter.setPen(QColor(sideColor('blue') if delta >= 0 else sideColor('red')))
        painter.drawText(QRectF(box.left() + 12, box.top() + 26, width - 24, 16),
                         Qt.AlignLeft | Qt.AlignVCenter, line2)

    def __drawHeader(self, painter):
        title = dict(SERIES)[self.series]
        painter.setFont(fontObject(11, 'bold'))
        painter.setPen(QColor(color('text')))
        painter.drawText(QRectF(self.MARGIN_LEFT - 6, 6, 260, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, f'{title}曲线')
        painter.setFont(fontObject(9))
        painter.setPen(QColor(color('textMuted')))

        hint = ('零轴上方是蓝方领先，下方是红方领先' if self.series != 'gold'
                else '两队总经济，间距就是这局的差距')
        painter.drawText(QRectF(self.MARGIN_LEFT + 56, 6, 420, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, hint)

    # ------------------------------------------------------------------ 交互
    def mouseMoveEvent(self, event):
        minute = self.__minuteAt(event.pos().x())
        self.setHoverMinute(minute)
        self.hovered.emit(minute)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.setHoverMinute(-1)
        self.hovered.emit(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return

        minute = self.__minuteAt(event.pos().x())
        self.setSelection(minute)
        self.picked.emit(minute)
