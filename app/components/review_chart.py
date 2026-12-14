# coding:utf-8
"""复盘主图：经济差曲线

和原来那条「两条总量线」不同，这里画的是**差值**：零轴上方是蓝方领先、下方
是红方领先，曲线穿过零轴的位置就是这局被反超 / 反超回来的瞬间 —— 复盘真正
要看的就那一下。

三种序列可以切换（经济差 / 总经济 / 经验差），都是 timeline 里现成的
`totalGold` 与 `xp`；没有分钟数据时由页面负责降级，这里只管画。
"""
from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget

from app.common.design_tokens import color, fontObject, sideColor, withAlpha
from app.lol.review import formatClock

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
    # 点上/划过某个事件节点（击杀或目标）：点它直接定位到这条事件
    eventPicked = pyqtSignal(str)
    # 划到/离开某个事件节点：页面拿它去点亮下方卡片、小地图与十人表
    eventHovered = pyqtSignal(str)

    MARGIN_LEFT = 66
    MARGIN_TOP = 62
    MARGIN_RIGHT = 18
    MARGIN_BOTTOM = 52
    # 放大上限：再大也只是把 60 秒一帧的折线拉长，事件已经分得开
    MAX_ZOOM = 16.0
    DRAG_THRESHOLD = 4

    def __init__(self, parent=None):
        super().__init__(parent)

        self.review = {}
        # 过滤后的数据（只看某人 / 某一组对位）：None 表示看全量
        self.filtered = None
        # 过滤后换成「所选玩家的对位/个人曲线」：None 表示仍用全队
        self.compare = None
        self.scope = ''
        self.series = 'diff'
        self.selected = -1
        # 选中是哪条事件（非空时竖线/胶囊落在事件的真实时刻，而不是整分钟）
        self.selectedEvent = ''
        self.hover = -1
        self.hoverEvent = ''
        # 悬停是不是「外部（卡片/小地图）指过来的」：是的话清空时连游标一起收掉
        self.__hoverExternal = False
        # 视图窗口：放大看某一段（1=全局），放大后按住拖动平移
        self.__zoom = 1.0
        self.__viewStart = 0.0
        self.__pressPos = None
        self.__pressView = 0.0
        self.__dragging = False
        self.__zoomButtons = {}
        self.setMouseTracking(True)
        self.setMinimumHeight(260)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('Ctrl+滚轮缩放，放大后可按住拖动平移，双击复位')

    # ------------------------------------------------------------------ 数据
    def setReview(self, review):
        self.review = review or {}
        self.filtered = None
        self.compare = None
        self.scope = ''
        self.hoverEvent = ''
        # 默认不选中：一进页面就把第 0 分钟标亮，胶囊会压住 y 轴最下面那个刻度
        self.selected = -1
        self.selectedEvent = ''
        self.__zoom = 1.0
        self.__viewStart = 0.0
        self.__pressPos = None
        self.__dragging = False
        self.update()

    def setFiltered(self, events=None, marks=None, fights=None,
                    series=None, caption=''):
        """切换「只看谁」：传 None 恢复全量

        过滤时不只是把事件滤一遍，曲线本身也换成这几个人的数据
        （`series`：逐人的经济/经验差），这样曲线和事件条说的是同一批人；
        没给 `series`（例如分路判不出来）就仍画全队，靠 `caption` 说明。
        """
        if events is None and marks is None and fights is None:
            self.filtered = None
            self.compare = None
            self.scope = ''
        else:
            self.filtered = {'events': events or [],
                             'marks': marks or [],
                             'fights': fights or []}
            self.compare = series
            self.scope = caption or ''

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

        if minute != self.selected or self.selectedEvent:
            self.selected = minute
            # 按分钟选（点空白）：上一次的事件锚点不能留，否则竖线还停在旧事件上
            self.selectedEvent = ''
            self.__ensureVisible(minute)
            self.update()

    def selectEvent(self, eventId: str):
        """按事件选：竖线/胶囊落在事件真实时刻（精确到秒），不是整分钟断点"""
        event = self.__eventById(eventId or '')

        if event is None:
            return

        minute = int(event.get('minute') or 0)

        if self.selectedEvent == eventId and self.selected == minute:
            return

        self.selectedEvent = eventId
        self.selected = minute
        self.__ensureVisible(self.__minuteOf(event))
        self.update()

    def setHoverMinute(self, minute):
        if minute != self.hover:
            self.hover = minute
            self.update()

    def setHoverEvent(self, eventId: str):
        """外部（卡片/小地图/十人表）指到某条事件时，让曲线上的节点也亮

        这里不发 `eventHovered`：那是给鼠标划过用的，
        两边互发会兜圈（卡片亮 → 曲线亮 → 卡片亮）。
        同时把游标挪到这条事件所在的分钟，浮窗才和节点对得上。
        """
        eventId = eventId or ''

        if eventId:
            event = self.__eventById(eventId)

            if eventId == self.hoverEvent and (
                    event is None
                    or int(event.get('minute') or 0) == self.hover):
                return

            self.hoverEvent = eventId
            self.__hoverExternal = True

            if event is not None:
                self.hover = int(event.get('minute') or 0)

            self.update()
        elif self.__hoverExternal:
            self.__hoverExternal = False
            self.hoverEvent = ''
            self.hover = -1
            self.update()

    def selectedMinute(self) -> int:
        return self.selected

    # ------------------------------------------------------------------ 坐标
    def __rows(self):
        if self.compare is not None:
            return self.compare

        return self.review.get('series') or []

    def __duration(self) -> float:
        rows = self.__rows()
        span = self.__minuteOf(rows[-1]) if rows else 0.0

        # 事件偶尔比最后一帧还晚一两秒：把横轴放到最早放完的时刻，
        # 否则末尾那几个人头会落到绘图区外面，点都点不到
        for event in self.__events():
            minute = self.__minuteOf(event)

            if minute > span:
                span = minute

        return max(span, float(self.review.get('minutes') or 0), 1.0)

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

    # ------------------------------------------------------------------ 缩放
    def zoomLevel(self) -> float:
        return self.__zoom

    def viewRange(self) -> tuple:
        """当前横轴显示的时间范围（分钟）"""
        return self.__view()

    def __view(self) -> tuple:
        duration = self.__duration()
        span = duration / max(1.0, self.__zoom)
        start = min(max(0.0, self.__viewStart),
                    max(0.0, duration - span))
        return start, start + span

    def __clampStart(self, start, zoom) -> float:
        duration = self.__duration()
        span = duration / max(1.0, zoom)
        return max(0.0, min(max(0.0, duration - span), float(start)))

    def __zoomButtonsRect(self) -> dict:
        """表头右上角三个缩放按钮（减 / 百分比 / 加）的命中区域"""
        plot = self.__plot()
        right = plot.right()
        height = 18
        out = QRectF(right - 102, 4, 22, height)
        label = QRectF(right - 76, 4, 46, height)
        plus = QRectF(right - 26, 4, 22, height)
        return {'out': out, 'reset': label, 'in': plus}

    def setZoom(self, zoom, anchor=None):
        """缩放横轴；anchor 是锚点（分钟），默认以当前视图中心为锚"""
        duration = self.__duration()
        zoom = max(1.0, min(self.MAX_ZOOM, float(zoom)))

        if abs(zoom - self.__zoom) < 1e-6:
            return

        oldStart, oldEnd = self.__view()

        if anchor is None:
            anchor = (oldStart + oldEnd) / 2.0

        span = duration / max(1.0, zoom)
        oldSpan = max(1e-6, oldEnd - oldStart)
        ratio = max(0.0, min(1.0, (float(anchor) - oldStart) / oldSpan))
        self.__zoom = zoom
        self.__viewStart = self.__clampStart(float(anchor) - ratio * span, zoom)
        self.__clearHover()
        self.update()

    def resetZoom(self):
        if self.__zoom <= 1.0:
            return

        self.__zoom = 1.0
        self.__viewStart = 0.0
        self.__clearHover()
        self.update()

    def __clearHover(self):
        self.setHoverMinute(-1)

        if self.hoverEvent:
            self.hoverEvent = ''
            self.eventHovered.emit('')

    def __ensureVisible(self, minute):
        """放大状态下选中的点不在当前窗口里时，把窗口挪到它附近"""
        if self.__zoom <= 1.0:
            return

        start, end = self.__view()

        if start <= minute <= end:
            return

        span = end - start
        self.__viewStart = self.__clampStart(minute - span / 2.0, self.__zoom)

    def __toX(self, minute) -> float:
        plot = self.__plot()
        start, end = self.__view()
        span = max(1e-6, end - start)
        return plot.left() + (minute - start) / span * plot.width()

    def __minuteFloatAt(self, x) -> float:
        plot = self.__plot()

        if plot.width() <= 0:
            return 0.0

        start, end = self.__view()
        minute = start + (x - plot.left()) / plot.width() * (end - start)
        return max(start, min(end, minute))

    def __minuteAt(self, x) -> int:
        return int(round(self.__minuteFloatAt(x)))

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
        # 对位曲线通常只有几百到几千，2000 一档会把它压在中线附近
        step = 500 if self.compare is not None else 2000
        bound = max(step, (int(peak / step) + 1) * step)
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
        self.__drawEventNodes(painter, plot, low, high)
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

        start, end = self.__view()
        span = max(1e-6, end - start)
        step = 5

        for candidate in (0.5, 1, 2, 5, 10, 15, 30, 60):
            step = candidate

            if span / candidate <= 8:
                break

        index = int(start / step)

        while index * step <= end + 1e-6:
            minute = index * step
            index += 1

            if minute < start - 1e-6:
                continue

            x = self.__toX(minute)
            painter.setPen(QPen(QColor(color('line')), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor(color('textMuted')))
            label = (formatClock(int(round(minute * 60_000))) if step < 1
                     else f'{minute:g}\'')
            painter.drawText(QRectF(x - 20, plot.bottom() + 4, 40, 14),
                             Qt.AlignCenter, label)

        if low < 0:
            zero = self.__toY(0, low, high)
            painter.setPen(QPen(QColor(color('borderStrong')), 1, Qt.DashLine))
            painter.drawLine(QPointF(plot.left(), zero), QPointF(plot.right(), zero))

    def __drawSeries(self, painter, plot, low, high):
        rows = self.__rows()

        if not rows:
            return

        painter.save()
        # 放大后曲线会伸出可见窗口：统一裁到绘图区，别画到轴标签上
        painter.setClipRect(plot)

        try:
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
        finally:
            painter.restore()

    def __drawMarks(self, painter, plot):
        marks = self.__marks()

        if not marks:
            return

        painter.setFont(fontObject(9))
        for mark, box in self.__markLayout():
            tone = sideColor(mark.get('side') or 'blue')
            painter.setPen(QPen(QColor(withAlpha(tone, 0x88 if mark.get('heavy')
                                                else 0x44)), 1))
            painter.setBrush(QColor(withAlpha(tone, 0x22)))
            painter.drawRoundedRect(box, 8.5, 8.5)
            painter.setPen(QColor(tone))
            painter.drawText(box, Qt.AlignCenter, mark.get('label') or '')

            x = self.__toX(self.__minuteOf(mark))
            painter.setPen(QPen(QColor(withAlpha(tone, 0x44)), 1, Qt.DashLine))
            painter.drawLine(QPointF(x, plot.top() - 8), QPointF(x, plot.bottom()))

    def __markLayout(self) -> list:
        """顶部事件胶囊的位置：绘制和点击命中共用同一份布局

        胶囊比它的时间点宽得多（几个字 + 内边距），只按「离哪个事件近」去
        命中会点到右边相邻的事件上；所以点击胶囊本身要能选中这条事件。
        """
        marks = self.__marks()

        if not marks:
            return []

        metrics = QFontMetrics(fontObject(9))
        plot = self.__plot()
        used = []
        start, end = self.__view()
        out = []

        for mark in sorted(marks, key=lambda item: self.__minuteOf(item)):
            minute = self.__minuteOf(mark)

            if minute < start - 1e-6 or minute > end + 1e-6:
                continue

            x = self.__toX(minute)
            text = mark.get('label') or ''
            width = metrics.width(text) + 14
            bx = min(max(plot.left(), x - width / 2), plot.right() - width)
            row = 0

            while any(abs(row - item[0]) < 0.5 and bx < item[2]
                      and bx + width > item[1] for item in used):
                row += 1

            used.append((row, bx, bx + width))
            out.append((mark, QRectF(bx, plot.top() - 26 - row * 19, width, 17)))

        return out

    def __markAt(self, pos):
        for mark, box in self.__markLayout():
            if box.adjusted(-2, -2, 2, 2).contains(QPointF(pos)):
                return mark

        return None

    def __eventOfMark(self, mark):
        """顶部胶囊对应的事件：时间戳最接近的那条"""
        t = mark.get('t') or 0
        best = None
        gap = 1500.0

        for event in self.__events():
            if event.get('kind') not in ('kill', 'objective'):
                continue

            diff = abs(float(event.get('t') or 0) - float(t))

            if diff < gap:
                gap = diff
                best = event

        return best

    def __drawFights(self, painter, plot):
        fights = self.__fights()
        tone = color('brand')
        start, end = self.__view()
        span = max(1e-6, end - start)

        for fight in fights:
            count = fight.get('count') or 0
            minute = float(fight.get('minute') or 0)

            if minute < start - 2 or minute > end + 2:
                continue

            x = self.__toX(minute)
            # 窗口 2 分钟，画窄一点（0.6 窗宽）才不会和邻居连成一条线
            width = max(8, plot.width() / span * 1.2)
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
        plotRect = plot.adjusted(-2, 0, 2, 0)

        for event in kills:
            if event.get('kind') != 'kill':
                continue

            x = self.__toX(self.__minuteOf(event))

            if x < plotRect.left() or x > plotRect.right():
                continue

            tone = sideColor(event.get('side') or 'blue')
            painter.setPen(QPen(QColor(withAlpha(tone, 0xB0)), 2,
                                Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x, base), QPointF(x, base - 9))

    def __eventY(self, event, rows, low, high):
        minute = self.__minuteOf(event)
        side = event.get('side') or 'blue'

        if self.series == 'gold':
            value = _value(rows, minute, 'blue' if side == 'blue' else 'red')
        elif self.series == 'xp':
            value = _value(rows, minute, 'xpDelta')
        else:
            value = _value(rows, minute, 'delta')

        return self.__toY(value, low, high)

    def __drawEventNodes(self, painter, plot, low, high):
        """把击杀与资源点画在曲线上：不只靠顶部胶囊和底部刻度

        「点」本身是命中目标，所以画得克制些 —— 击杀小实点、目标空心环，
        悬停/选中的那个才放大描边。
        """
        rows = self.__rows()

        if not rows:
            return

        hovered = self.__eventById(self.hoverEvent) if self.hoverEvent else None
        activeIds = {item.get('id') or ''
                     for item in self.__stackEvents(hovered)}

        for event in self.__events():
            if event.get('kind') not in ('kill', 'objective'):
                continue

            x = self.__toX(self.__minuteOf(event))

            if x < plot.left() - 1 or x > plot.right() + 1:
                continue

            y = self.__eventY(event, rows, low, high)
            point = QPointF(x, y)
            tone = QColor(sideColor(event.get('side') or 'blue'))
            active = (event.get('id') or '') in activeIds

            if active:
                # 吸附停留的节点给一圈光晕，和普通节点拉开差距
                halo = QColor(tone)
                halo.setAlpha(0x33)
                painter.setPen(Qt.NoPen)
                painter.setBrush(halo)
                painter.drawEllipse(point, 10, 10)

            if event.get('kind') == 'kill':
                if active:
                    painter.setPen(QPen(tone, 1.6))
                    painter.setBrush(QColor(color('bgCard')))
                    painter.drawEllipse(point, 4.6, 4.6)
                else:
                    tone.setAlpha(0xC8)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(tone)
                    painter.drawEllipse(point, 2.4, 2.4)
            else:
                tone.setAlpha(0xE0)
                painter.setPen(QPen(tone, 1.4 if not active else 2.2))
                painter.setBrush(QColor(color('bgCard')))
                painter.drawEllipse(point, 4.2 if not active else 5.6,
                                    4.2 if not active else 5.6)

    # 吸附半径：不是命中才响应，鼠标靠近就吸到最近的事件点
    SNAP_MINUTES = 1.6

    def __snapRadius(self) -> float:
        plot = self.__plot()
        return max(24.0, plot.width() / max(1.0, self.__duration())
                   * self.SNAP_MINUTES)

    def __eventCandidates(self, pos):
        """光标吸附到的节点，只按横坐标离光标的距离排序（不看纵坐标）"""
        rows = self.__rows()

        if not rows:
            return []

        plot = self.__plot()

        # 只看横坐标是否在绘图区里，纵向（鼠标离曲线多高）不参与判断
        if pos.x() < plot.left() - 4.0 or pos.x() > plot.right() + 4.0:
            return []

        radiusX = self.__snapRadius()
        found = []

        for event in self.__events():
            if event.get('kind') not in ('kill', 'objective'):
                continue

            x = self.__toX(self.__minuteOf(event))
            dx = abs(pos.x() - x)

            if dx > radiusX:
                continue

            # 只按横坐标：鼠标左右移动时按时间顺序经过每个事件，
            # 纵坐标不参与判断（不然鼠标离曲线远就会漏掉事件）
            found.append((dx, event))

        found.sort(key=lambda item: item[0])
        return [event for _dx, event in found]

    def __eventAt(self, pos, prefer=''):
        """吸到离光标最近的可点节点

        只按横坐标算距离（约 1.6 分钟吸附窗口，窄图至少 24px），不看纵坐标。
        `prefer` 是已经吸住的节点：只要它还是「差不多最近」就沿用它，
        不因为光标在节点右半边抖一下就到右边相邻的事件上去。
        """
        found = self.__eventCandidates(pos)

        if not found:
            return None

        if prefer:
            current = None
            best = found[0]

            for event in found:
                if (event.get('id') or '') == prefer:
                    current = event
                    break

            if current is not None and current is not best:
                currentDx = abs(pos.x() - self.__toX(self.__minuteOf(current)))
                bestDx = abs(pos.x() - self.__toX(self.__minuteOf(best)))

                # 滞回比例 1.5 倍：在「当前节点」自己这一侧仍然优先它，
                # 光标越过中点往另一个节点走近到 60% 才换过去；
                # 密度高的区域（1x 下 1~2px 一个点）也还能左右横移逐个经过
                if currentDx <= bestDx * 1.5:
                    return current

        return found[0]

    def __stackEvents(self, event):
        """和这条事件同一秒（时间戳整除 1000 相同）的所有事件

        同一秒里几乎同时发生的两条，提示框各画一个框、点击时轮换；
        不同秒的事件靠放大后的横轴分开，不再按像素列硬合并。
        """
        if event is None:
            return []
        second = self.__secondOf(event)
        stack = []

        for other in self.__events():
            if other.get('kind') not in ('kill', 'objective'):
                continue
            if self.__secondOf(other) == second:
                stack.append(other)

        stack.sort(key=lambda item: (item.get('t') or 0,
                                     item.get('minute') or 0))
        return stack

    @staticmethod
    def __secondOf(item) -> int:
        t = (item or {}).get('t')

        if t is not None:
            return int((t or 0) // 1000)

        return int(round(float((item or {}).get('minute') or 0) * 60))

    def __stepEvent(self, event, step):
        """同一像素列叠了好几条事件时换下一条（点击轮换用）

        锚点优先用已选中的事件，其次用正悬停的；都没有就从最近的一条开始。
        换完同步 hover / 选中 / 事件卡 / 地图，返回换到的那个事件。
        """
        found = self.__stackEvents(event)

        if len(found) <= 1:
            return None

        ids = [event.get('id') or '' for event in found]
        anchor = self.selectedEvent if self.selectedEvent in ids else ''

        if anchor:
            chosen = found[(ids.index(anchor) + step) % len(found)]
        else:
            chosen = found[0] if step > 0 else found[-1]

        eventId = chosen.get('id') or ''
        self.hoverEvent = eventId
        self.__hoverExternal = False
        self.hover = int(chosen.get('minute') or 0)
        self.selectEvent(eventId)
        self.eventHovered.emit(eventId)
        self.eventPicked.emit(eventId)
        self.update()
        return chosen

    def __drawSelection(self, painter, plot, low, high):
        minute = self.selected
        event = self.__eventById(self.selectedEvent) if self.selectedEvent else None

        if minute < 0 and event is None:
            return

        # 选中的是一条事件时，竖线站到事件真实时刻上（和节点对齐）；
        # 按分钟选（点空白）才停在整分钟刻度。
        clock = None

        if event is not None:
            minute = self.__minuteOf(event)
            clock = (formatClock(event.get('t')) if event.get('t')
                     else self.__clock(int(event.get('minute') or 0)))
        elif minute < 0:
            return

        x = self.__toX(minute)

        if x < plot.left() - 2 or x > plot.right() + 2:
            return

        painter.fillRect(QRectF(x - 13, plot.top(), 26, plot.height()),
                         QColor(withAlpha(color('brand'), 0x12)))
        painter.setPen(QPen(QColor(color('brand')), 1.6))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        value, text = self.__readout(minute, clock)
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

    def __clock(self, minute) -> str:
        """该分钟的帧时间戳（精确到秒）

        时间轴是一分钟一帧（帧时间戳像 60015ms），所以曲线本身只能分钟级；
        能精确到秒的是这一帧真实的时间戳与事件时间，显示时用 mm:ss 而不是「N 分钟」。
        """
        try:
            minute = int(minute)
        except (TypeError, ValueError):
            return formatClock(0)

        for row in self.__rows():
            if int(row.get('minute') or 0) == minute and row.get('t'):
                return formatClock(row.get('t'))

        return formatClock(minute * 60_000)

    def __readout(self, minute, clock=None) -> tuple:
        key = {'diff': 'delta', 'xp': 'xpDelta'}.get(self.series)
        clock = clock or self.__clock(minute)

        if not key:
            blue = _value(self.__rows(), minute, 'blue')
            red = _value(self.__rows(), minute, 'red')
            return blue - red, f'{clock} 差 {(blue - red) / 1000:+.1f}k'

        value = _value(self.__rows(), minute, key)
        return value, f'{clock} {value / 1000:+.1f}k'

    def __eventById(self, eventId):
        for event in self.__events():
            if event.get('id') == eventId:
                return event

        return None

    def __drawHover(self, painter, plot, low, high):
        event = self.__eventById(self.hoverEvent) if self.hoverEvent else None
        # 吸附到事件时，十字线站到事件真实时刻上（小数分钟）与节点对齐；
        # 空白处跟光标走（连续小数分钟），不再取整到分钟刻度
        minute = self.__minuteOf(event) if event is not None else self.hover

        if minute < 0:
            return

        rows = self.__rows()

        if not rows:
            return

        x = self.__toX(minute)

        if x < plot.left() - 2 or x > plot.right() + 2:
            return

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

        if event is None:
            # 空白处：实心圆跟着光标时间走；吸附时节点已由 __drawEventNodes
            # 放大成环，不再叠旧的断点圆
            painter.setBrush(QColor(color('brand')))
            painter.drawEllipse(QPointF(x, y), 4, 4)

        # 横坐标落在同一像素列上的事件（同一时刻接连几个人头）鼠标分不开，
        # 直接把每一条各画成一个框，不再让用户靠滚轮去翻
        cards = self.__hoverCards(event, rows, minute)
        widths = []

        for lines in cards:
            width = 0

            for text, font, _tone in lines:
                painter.setFont(font)
                width = max(width, painter.fontMetrics().width(text))

            widths.append(width + 24)

        blockWidth = max(widths) if widths else 0
        tx = x + 16

        if tx + blockWidth > plot.right() - 4:
            tx = x - blockWidth - 16

        ty = plot.top() + 8

        for lines in cards:
            height = 18 * len(lines) + 12
            box = QRectF(tx, ty, blockWidth, height)
            painter.setPen(QPen(QColor(color('line')), 1))
            painter.setBrush(QColor(color('bgCard')))
            painter.drawRoundedRect(box, 8, 8)

            for index, (text, font, tone) in enumerate(lines):
                painter.setFont(font)
                painter.setPen(QColor(tone))
                painter.drawText(
                    QRectF(box.left() + 12, box.top() + 6 + index * 18,
                           blockWidth - 24, 16),
                    Qt.AlignLeft | Qt.AlignVCenter, text)

            ty += height + 6

    def __hoverCards(self, event, rows, minute=None) -> list:
        """悬停时要画的提示框列表：普通事件一个框，同像素列的多条各一个框

        没有吸附到事件（或传入 minute）时，给一张「这一时刻」的框
        """
        if event is None:
            if minute is None or not rows:
                return []

            itemMinute = float(minute)
            blue = _value(rows, itemMinute, 'blue')
            red = _value(rows, itemMinute, 'red')
            delta = blue - red
            clock = formatClock(int(round(itemMinute * 60_000)))
            lead = sideColor('blue') if delta >= 0 else sideColor('red')
            return [[
                (f'{clock} · 蓝 {blue / 1000:.1f}k / 红 {red / 1000:.1f}k',
                 fontObject(10), color('text')),
                (f'领先 {delta / 1000:+.1f}k', _mono(9), lead),
            ]]

        cards = []

        for item in self.__stackEvents(event):
            itemMinute = self.__minuteOf(item)
            itemBlue = _value(rows, itemMinute, 'blue')
            itemRed = _value(rows, itemMinute, 'red')
            itemDelta = itemBlue - itemRed
            clock = (formatClock(item.get('t')) if item.get('t')
                     else self.__clock(int(item.get('minute') or 0)))
            lead = sideColor('blue') if itemDelta >= 0 else sideColor('red')
            cards.append([
                (f"{clock} {item.get('text') or ''}", fontObject(10),
                 sideColor(item.get('side') or 'blue')),
                (f'蓝 {itemBlue / 1000:.1f}k / 红 {itemRed / 1000:.1f}k',
                 _mono(9), color('textSub')),
                (f'领先 {itemDelta / 1000:+.1f}k', _mono(9), lead),
            ])

        return cards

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

        if self.scope:
            hint = f'{self.scope} · {hint}'

        painter.drawText(QRectF(self.MARGIN_LEFT + 56, 6, 420, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, hint)

        # 右上角：缩小的横向轴可以用按钮或 Ctrl+滚轮放大
        buttons = self.__zoomButtonsRect()
        self.__zoomButtons = buttons

        for key in ('out', 'reset', 'in'):
            rect = buttons[key]
            enabled = not (key == 'out' and self.__zoom <= 1.0)
            painter.setPen(QPen(QColor(color('line')), 1))
            painter.setBrush(QColor(color('chipBg')))
            painter.drawRoundedRect(rect, 9, 9)
            painter.setFont(_mono(9, bold=True))
            painter.setPen(QColor(color('textSub' if enabled else 'textMuted')))

            if key == 'out':
                text = '−'
            elif key == 'in':
                text = '+'
            else:
                text = f'{self.__zoom * 100:.0f}%'

            painter.drawText(rect, Qt.AlignCenter, text)

    # ------------------------------------------------------------------ 交互
    def mouseMoveEvent(self, event):
        if self.__pressPos is not None:
            dx = event.pos().x() - self.__pressPos.x()

            if (not self.__dragging and self.__zoom > 1.0
                    and abs(dx) >= self.DRAG_THRESHOLD):
                self.__dragging = True
                self.__clearHover()

            if self.__dragging:
                plot = self.__plot()
                start, end = self.__view()
                span = max(1e-6, end - start)

                if plot.width() > 0:
                    self.__viewStart = self.__clampStart(
                        self.__pressView - dx * span / plot.width(),
                        self.__zoom)

                self.update()
                return

        self.__updateHover(event.pos())
        super().mouseMoveEvent(event)

    def __updateHover(self, pos):
        prefer = '' if self.__hoverExternal else (self.hoverEvent or '')
        hit = self.__eventAt(pos, prefer)
        eventId = hit.get('id') if hit else ''
        hoverChanged = eventId != self.hoverEvent
        # 鼠标进了曲线图：悬停归图表自己管，不再算外部指过来
        self.__hoverExternal = False
        self.hoverEvent = eventId

        if hit:
            minute = int(hit.get('minute') or 0)
            self.setHoverMinute(minute)
        else:
            # 空白处跟着光标走（带小数分钟），十字线不再跳到整分钟刻度上
            self.setHoverMinute(self.__minuteFloatAt(pos.x()))
            minute = self.__minuteAt(pos.x())

        # setHoverMinute 只在分钟数变化时重绘；同一分钟里有两条事件时
        # 换到另一条分钟数没变，这里必须补一次重绘，不然十字线还停在旧点上
        if hoverChanged:
            self.update()

        self.hovered.emit(minute)

        if hoverChanged:
            self.eventHovered.emit(eventId)

    def leaveEvent(self, event):
        self.__hoverExternal = False

        if self.hoverEvent:
            self.hoverEvent = ''
            self.eventHovered.emit('')
        else:
            self.hoverEvent = ''

        self.setHoverMinute(-1)
        self.hovered.emit(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return

        pos = event.pos()

        for key, rect in self.__zoomButtonsRect().items():
            if rect.contains(QPointF(pos)):
                if key == 'out':
                    self.setZoom(self.__zoom / 1.4)
                elif key == 'in':
                    self.setZoom(self.__zoom * 1.4)
                else:
                    self.resetZoom()

                event.accept()
                return

        if self.__zoom > 1.0:
            self.__pressPos = event.pos()
            self.__pressView = self.__view()[0]
            self.__dragging = False
            event.accept()
            return

        self.__handleClick(pos)

    def __handleClick(self, pos):
        mark = self.__markAt(pos)
        hit = self.__eventOfMark(mark) if mark is not None else None

        # 点下去要选中「当前看到的那条」：鼠标已经吸附到某条事件时，只要还在
        # 吸附范围内就沿用它本身，不按像素距离重算成右边相邻的事件
        if hit is None and self.hoverEvent and not self.__hoverExternal:
            candidate = self.__eventById(self.hoverEvent)

            if candidate is not None:
                x = self.__toX(self.__minuteOf(candidate))

                if abs(pos.x() - x) <= self.__snapRadius():
                    hit = candidate

        if hit is None:
            hit = self.__eventAt(pos)

        if hit:
            stack = self.__stackEvents(hit)
            ids = [item.get('id') or '' for item in stack]

            # 同一像素列叠了多条：再点一下就轮到下一条（02:23 / 02:24 连着几个人头）
            if len(stack) > 1 and self.selectedEvent in ids:
                self.__stepEvent(hit, 1)
                return

            eventId = hit.get('id') or ''
            changed = eventId != self.hoverEvent
            self.hoverEvent = eventId
            self.__hoverExternal = False
            self.hover = int(hit.get('minute') or 0)
            self.selectEvent(eventId)

            if changed:
                self.eventHovered.emit(eventId)

            self.eventPicked.emit(eventId)
            self.update()
            return

        minute = self.__minuteAt(pos.x())
        self.setSelection(minute)
        self.picked.emit(minute)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.__pressPos is not None:
            pos = event.pos()
            dragging = self.__dragging
            self.__pressPos = None
            self.__dragging = False

            if dragging:
                self.__updateHover(pos)
                self.update()
            else:
                self.__handleClick(pos)

            event.accept()
            return

        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.__zoom > 1.001:
            self.__pressPos = None
            self.__dragging = False
            self.resetZoom()
            event.accept()
            return

        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        """滚轮直接缩放（不再要求按 Ctrl，也不再拿滚轮切事件）

        事件在曲线上已经画成可点的节点，滚轮留给放大缩小更顺手；
        缩放以光标所在时间为锚点，放大的就是鼠标指着的那一段。
        """
        delta = event.angleDelta().y() or event.angleDelta().x()

        if delta and self.__rows():
            pos = event.pos()
            minute = self.__minuteFloatAt(pos.x())
            factor = 1.25 if delta > 0 else 0.8
            self.setZoom(self.__zoom * factor, minute)
            self.__updateHover(pos)
            event.accept()
            return

        super().wheelEvent(event)
