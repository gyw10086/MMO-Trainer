# coding:utf-8
"""自绘小图标按钮（chevron / 排序三横线）

为什么自己画
------------
两处都踩过同一个坑：**用字符当图标**。

1. 分页条的左右箭头原来写的是 `QLabel('‹')` / `QLabel('›')`（U+2039 / U+203A）。
   这两个码位在 qfluentwidgets 的字体链（Segoe UI Variable / Microsoft YaHei UI /
   Segoe UI）里没有字形，Qt 回退到第一个「能画出点东西」的字体，实际渲染成
   两根竖线 —— 界面上就是 `| 1 2 1 |`，看起来完全是坏了。
2. 好友动态的排序入口要一个「三横线」图标，`☰`(U+2630) / `≡`(U+2261) 在不同
   系统上字宽、基线都不一样，还得靠 padding 调，不如画。

所以这里统一用 QPainter 画折线 / 直线，几何尺寸由控件自己的边长算，
到哪台机器、哪个 DPI 都一样。

颜色规则
--------
**一律在 paintEvent 里现取 `color()`，不缓存颜色字符串。** 库的
`updateStyleSheet()` 会把控件调色板打回系统的浅色，构造时拼死的颜色在切主题后
就是错的；现取则永远跟着当前主题。切主题只需要重画一帧，所以
`theme.register(self)` + `applyTheme() -> update()` 就够了。
"""
from PyQt5.QtCore import QPointF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QWidget

from app.common import theme
from app.common.design_tokens import color

# 折线在控件里的视觉半宽：22px 热区配 0.30 的边长比，箭头看着是「小箭头」
# 而不是一个占满格子的大 V
ARM_RATIO = 0.30


class _GlyphButton(QWidget):
    """自绘图标按钮的公共部分：悬停 / 按下 / 禁用 三种底色与三种线色

    子类只需要实现 `_paint(painter, rect)`。
    """

    clicked = pyqtSignal()

    # 常态线色：比正文弱一档，悬停才提到 text，视觉上「点了才亮」
    NORMAL_TONE = 'textSub'

    def __init__(self, size: int = 22, parent: QWidget = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        # 没有 WA_Hover 就收不到 enterEvent / leaveEvent，悬停态永远不会触发
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.__hover = False
        self.__pressed = False
        theme.register(self)

    # ---- 主题 ----
    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调（颜色现取，重画一帧即可）"""
        self.update()

    # ---- 状态 ----
    def isHovered(self) -> bool:
        return self.__hover

    def isPressed(self) -> bool:
        return self.__pressed

    def setEnabled(self, enable: bool):
        super().setEnabled(bool(enable))
        # 禁用时不能还是手型光标：点下去没有任何反应，光标要跟着说实话
        self.setCursor(Qt.PointingHandCursor if enable else Qt.ArrowCursor)
        self.update()

    def enterEvent(self, event):
        self.__hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.__hover = False
        self.__pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self.__pressed = True
            self.update()
            # accept 之后 release 才会回到自己身上，也不会冒泡给父控件
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        wasPressed = self.__pressed
        self.__pressed = False
        self.update()

        # 必须 accept 且不往上传：`FriendActivityRow` 整行可点（进生涯），
        # 冒泡上去会「移一位的同时跳进他的生涯」
        if event.button() == Qt.LeftButton and self.isEnabled():
            if wasPressed and self.rect().contains(event.pos()):
                self.clicked.emit()
            event.accept()
            return

        super().mouseReleaseEvent(event)

    # ---- 绘制 ----
    def toneName(self) -> str:
        """当前该用哪个设计令牌（`text` / `textSub` / `textMuted` / `brand`）

        注意：这是**令牌名**，不是色值。要画笔用的颜色请取 `toneColor()`。
        这两者混用过一次，结果是 `QColor('text')` 不是合法颜色，Qt 按纯黑画，
        深色主题下箭头直接看不见（`test_pager_arrows.py` 现在有像素级断言兜底）。
        """
        if not self.isEnabled():
            return 'textMuted'

        if self.__pressed:
            return 'brand'

        if self.__hover:
            return 'text'

        return self.NORMAL_TONE

    def toneColor(self) -> QColor:
        """把令牌名解析成当前主题的 QColor（必须在 paintEvent 里现取）"""
        return QColor(color(self.toneName()))

    def _paint(self, painter, rect):
        raise NotImplementedError

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = self.rect()

        if self.isEnabled() and self.__pressed:
            painter.fillRect(rect, QColor(color('hoverStrong')))
        elif self.isEnabled() and self.__hover:
            painter.fillRect(rect, QColor(color('hover')))

        self._paint(painter, rect)
        painter.end()


class ChevronButton(_GlyphButton):
    """一个 `<` / `>` / `^` / `v` 形状的折线按钮

    Parameters
    ----------
    direction: 'left' / 'right' / 'up' / 'down'
    size: 热区边长（视觉箭头只占中间 60%，热区比视觉大一圈才好点）
    thickness: 折线笔宽
    """

    DIRECTIONS = ('left', 'right', 'up', 'down')

    def __init__(self, direction: str = 'left', size: int = 22,
                 thickness: int = 2, parent: QWidget = None):
        super().__init__(size, parent)
        self.__direction = (direction if direction in self.DIRECTIONS
                            else 'left')
        self.__thickness = max(1, int(thickness))

    def direction(self) -> str:
        return self.__direction

    def setDirection(self, direction: str):
        if direction in self.DIRECTIONS and direction != self.__direction:
            self.__direction = direction
            self.update()

    def _points(self, rect) -> QPolygonF:
        """折线的三个点：两条边长度相等、端点圆头"""
        width, height = rect.width(), rect.height()
        cx, cy = width / 2.0, height / 2.0
        arm = min(width, height) * ARM_RATIO
        # 折线在「指向」那根轴上只走到 0.6 个 arm，看起来才不偏
        reach = arm * 0.6

        forward = {
            'left': (QPointF(cx + reach, cy - arm),
                     QPointF(cx - reach, cy),
                     QPointF(cx + reach, cy + arm)),
            'right': (QPointF(cx - reach, cy - arm),
                      QPointF(cx + reach, cy),
                      QPointF(cx - reach, cy + arm)),
            'up': (QPointF(cx - arm, cy + reach),
                   QPointF(cx, cy - reach),
                   QPointF(cx + arm, cy + reach)),
            'down': (QPointF(cx - arm, cy - reach),
                     QPointF(cx, cy + reach),
                     QPointF(cx + arm, cy - reach)),
        }
        return QPolygonF(list(forward[self.__direction]))

    def _paint(self, painter, rect):
        pen = QPen(self.toneColor(), self.__thickness)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPolyline(self._points(rect))


class SortGlyphButton(_GlyphButton):
    """三横线（上长下短）图标：排序入口

    不用 `☰` / `≡` 那张字体表 —— 见模块开头的说明。
    """

    # 三条线的相对长度：上 100%、中 72%、下 44%，读起来像「由粗到细的列表」
    LINE_RATIOS = (1.0, 0.72, 0.44)

    def __init__(self, size: int = 20, thickness: int = 2,
                 parent: QWidget = None):
        super().__init__(size, parent)
        self.__thickness = max(1, int(thickness))

    def _paint(self, painter, rect):
        pen = QPen(self.toneColor(), self.__thickness)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        width, height = rect.width(), rect.height()
        longest = width * 0.52
        left = (width - longest) / 2.0
        count = len(self.LINE_RATIOS)
        step = height * 0.20
        top = height / 2.0 - step * (count - 1) / 2.0

        for index, ratio in enumerate(self.LINE_RATIOS):
            y = top + step * index
            painter.drawLine(QPointF(left, y),
                             QPointF(left + longest * ratio, y))
