# coding:utf-8
"""标题栏配色（整条一个颜色）

qfluentwidgets 的 `TitleBar.paintEvent` 自己画背景：

    painter.setBrush(self.backgroundColor)
    painter.drawRect(self.rect())

而 `backgroundColor` 在 Mica 打开时是 `QColor(0, 0, 0, 0)` —— 完全透明，
透出来的是窗口那一层黑，实测 (0,0,0)。qss 的 `QWidget#titleBar` 也盖不住，
因为自绘在 super() 之后又刷了一遍。

## 为什么整条一个颜色

B2 收尾时试过「侧栏那一段用侧栏色」，让侧栏看起来一直顶到窗口上沿（macOS
那种）。但侧栏色比窗口色亮 7 级，深色主题下左上角就是一块明显偏亮的灰，
标题栏像被切了一刀 —— 实测用户第一反应就是「这里颜色有差异，不好看」。
浅色下两种色只差 4 级，本来就看不出来。

所以现在整条统一用 `bgWindow`：标题栏与内容区同色，侧栏从 y=40 才开始，
视觉上仍是「侧栏 + 内容」两块，但标题栏不再横切过去。

高度仍是 40px（`main_window.TITLE_BAR_H`），拖拽区域不变。底色/分隔线走
`color()`，不再写死。
"""
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QPainter

from app.common.design_tokens import color

_installed = False


def _paint(self, event):
    from qframelesswindow.titlebar import TitleBarBase

    TitleBarBase.paintEvent(self, event)

    painter = QPainter(self)
    painter.setPen(Qt.NoPen)

    width, height = self.width(), self.height()

    # 整条统一用窗口色（见文件头：分两段会在深色下露出一块偏亮的灰）
    painter.setBrush(QColor(color('bgWindow')))
    painter.drawRect(QRect(0, 0, width, height - 1))

    # 整条底边发丝线
    painter.setBrush(QColor(color('separator')))
    painter.drawRect(QRect(0, height - 1, width, 1))
    painter.end()


def register(titleBar) -> None:
    """让标题栏跟着主题重绘

    底色是 `paintEvent` 里现读 `color()` 画的，库里不会因为换主题就重画 ——
    深色切浅色时标题栏会留着那条黑底，直到下一次重绘。
    """
    from app.common import theme
    theme.registerPaintRoot(titleBar)


def install() -> None:
    global _installed
    if _installed:
        return

    from qframelesswindow.titlebar import TitleBar

    TitleBar.paintEvent = _paint
    _installed = True
