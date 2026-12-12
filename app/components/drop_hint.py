# coding:utf-8
"""全窗拖拽提示

把更新包的 zip 拖到窗口上，本来就能更新（`main_window.applyUpdatePackage`），
但拖拽过程中界面**毫无反应** —— 用户看到的只是鼠标指针变成「禁止」样，
松手前根本不知道这个动作会被接住。这一层就是给那 2 秒的可见反馈：

    ┌─────────────────────────────────────────────┐
    │                                             │
    │        ┌ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─┐       │
    │             松开鼠标，用这个更新包升级
    │        │  MMOTrainer-2.2.63.zip        │     │
    │             安装时程序会退出，覆盖后自动重启
    │        └ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─┘       │
    │                                             │
    └─────────────────────────────────────────────┘

三条实现要点（都是踩过的）：

1. **`WA_TransparentForMouseEvents` 必须开**：它是盖满整窗的子控件，
   一旦参与鼠标/拖拽事件，进出判断会在它和窗口之间来回切，提示会闪成一片。
   开了之后 Qt 的 DnD 命中测试直接跳过它，窗口继续收 dragMove/drop。
2. **`WA_NoSystemBackground` + 自己画半透明遮罩**：普通子控件会用
   `palette().Window` 铺一层不透明底，半透明遮罩根本看不见；而直接设
   `WA_TranslucentBackground` 又只对顶层窗口有效。关掉系统背景擦除，
   父窗口已经画好的内容就留在下面，`fillRect` 半透明色自然和它混合。
3. **颜色全部现读 `color()`**，并挂到 `theme.registerPaintRoot`，
   否则切完主题它还停在旧配色上。
"""
from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from app.common import theme
from app.common.design_tokens import (RADIUS, color, fontObject, withAlpha)

#: 提示框相对窗口的内缩（留出标题栏和四周呼吸位）
_INSET = 36


class DropHint(QWidget):
    """盖满父窗口的「松手即可」提示层"""

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.__fileName = ''
        self.hide()
        # 遮罩和文字都是 paintEvent 里现读颜色的，切主题要重画
        theme.registerPaintRoot(self)

    # ------------------------------------------------------------------ 接口
    def showHint(self, fileName: str = '') -> None:
        """铺满父窗口并显示；`fileName` 会显示在副标题里"""
        parent = self.parentWidget()

        if parent is None:
            return

        self.__fileName = fileName or ''
        self.setGeometry(parent.rect())
        self.raise_()
        self.show()
        self.update()

    def hideHint(self) -> None:
        self.__fileName = ''
        self.hide()

    # ------------------------------------------------------------------ 绘制
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        # 1) 半透明遮罩：压暗整窗，让注意力落到中间的框上
        painter.fillRect(self.rect(), QColor(color('scrim')))

        # 2) 虚线圆角框（用的是 accent，和"可以松手了"这个动作语义一致）
        box = QRectF(self.rect().adjusted(_INSET, _INSET, -_INSET, -_INSET))
        radius = float(RADIUS['xl'])
        pen = QPen(QColor(withAlpha(color('accent'), 0xAA)), 2, Qt.DashLine)
        pen.setDashPattern([6, 4])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(box, radius, radius)

        # 3) 两行文案：主标 + 副标
        titleFont = fontObject(15, 'demibold')
        subFont = fontObject(11)
        title = '松开鼠标，用这个更新包升级'
        sub = (self.__fileName
               if self.__fileName
               else '安装时程序会退出，覆盖后自动重启')

        painter.setPen(QColor(color('textPrimary')))
        painter.setFont(titleFont)
        titleH = QFontMetrics(titleFont).height()

        painter.setPen(QColor(color('textSecondary')))
        painter.setFont(subFont)
        subH = QFontMetrics(subFont).height()

        gap = 8
        total = titleH + gap + subH
        top = box.center().y() - total / 2

        painter.setPen(QColor(color('textPrimary')))
        painter.setFont(titleFont)
        painter.drawText(QRectF(box.left(), top, box.width(), titleH),
                         Qt.AlignHCenter | Qt.AlignVCenter, title)

        painter.setPen(QColor(color('textSecondary')))
        painter.setFont(subFont)
        painter.drawText(QRectF(box.left(), top + titleH + gap,
                                box.width(), subH),
                         Qt.AlignHCenter | Qt.AlignVCenter, sub)
