# coding:utf-8
"""标题栏配色（分两段：侧栏那一段用侧栏色）

qfluentwidgets 的 `TitleBar.paintEvent` 自己画背景：

    painter.setBrush(self.backgroundColor)
    painter.drawRect(self.rect())

而 `backgroundColor` 在 Mica 打开时是 `QColor(0, 0, 0, 0)` —— 完全透明，
透出来的是窗口那一层黑，实测 (0,0,0)。qss 的 `QWidget#titleBar` 也盖不住，
因为自绘在 super() 之后又刷了一遍。

## 为什么要分两段画

macOS 的侧栏一直顶到窗口上边缘，标题栏只存在于右侧内容区上方 —— 视觉上是
「一块侧栏 + 一块内容」，不是「一条横带切过侧栏」。原来整条标题栏一个颜色时：

    浅色：标题栏 #F1F2F4 压在 #E9EBEE 的侧栏上 → 顶部一条浅带横切侧栏
    深色：差 7 级，不明显但仍有缝

B2 收尾时改成两段，两行 `drawRect`：`x < 侧栏宽` 用 `bgSidebar`，
其余用 `bgWindow`，并在侧栏右缘补 1px 竖分隔线让那条线一直贯通到窗口顶端。
高度仍是 40px（`main_window.TITLE_BAR_H`），拖拽区域不变。

底色/分隔线走 `color()`, 不再写死 —— 浅色主题下原来那条 #0E1012 会变成
一道压在页面顶上的黑边。
"""
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QColor, QPainter

from app.common.design_tokens import color

_installed = False

#: 侧栏宽度兜底值：拿不到 `navigationInterface` 时用（和 `setExpandWidth(186)` 同源）
_SIDEBAR_FALLBACK = 186


def sidebarWidth(titleBar) -> int:
    """当前侧栏宽度（导航收起时是 48，展开 186）

    直接问主窗口的 `navigationInterface`，不写死 186 —— 窗口窄到 <1180 时
    导航会收成 48px 图标条，那时标题栏的左段也要跟着变窄，否则会多出一条
    属于"已经不存在的侧栏"的色块。

    另外还夹到 `panel.expandWidth`：建窗口期间导航可能短暂是 322（库的默认
    展开宽），不夹一下标题栏会先画一条 322 宽的侧栏色。
    """
    window = titleBar.window()
    nav = getattr(window, 'navigationInterface', None)

    if nav is None:
        return _SIDEBAR_FALLBACK

    try:
        panel = getattr(nav, 'panel', None)
        cap = getattr(panel, 'expandWidth', _SIDEBAR_FALLBACK)

        return max(0, min(nav.width(), cap or _SIDEBAR_FALLBACK, titleBar.width()))
    except RuntimeError:
        # 窗口正在销毁
        return _SIDEBAR_FALLBACK


def _paint(self, event):
    from qframelesswindow.titlebar import TitleBarBase

    TitleBarBase.paintEvent(self, event)

    painter = QPainter(self)
    painter.setPen(Qt.NoPen)

    left = sidebarWidth(self)
    width, height = self.width(), self.height()

    # 左段：侧栏色（视觉上侧栏贯通到窗口顶）
    if left > 0:
        painter.setBrush(QColor(color('bgSidebar')))
        painter.drawRect(QRect(0, 0, left, height - 1))

    # 右段：窗口色
    if left < width:
        painter.setBrush(QColor(color('bgWindow')))
        painter.drawRect(QRect(left, 0, width - left, height - 1))

    # 侧栏右缘那条 1px 竖线：nav_skin 只在导航自己的 rect 里画，标题栏这一段
    # 要补上，否则那条线会在 y=40 处断掉
    if 0 < left <= width:
        painter.setBrush(QColor(color('separator')))
        painter.drawRect(QRect(left - 1, 0, 1, height))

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
