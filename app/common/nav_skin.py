# coding:utf-8
"""左侧导航的自绘（选中胶囊 + 主题跟随）

qfluentwidgets 的导航项是自绘的：选中态是一层 6%~10% 白的圆角块，叠在
#0A0B0D 上只有 #141517，和设计稿的 #262C33 差一档；圆角 5px 也不对。
库的 qss 只管容器，选中态写死在 paintEvent 里，只能接过来重画。

B2 起的样子（设计稿的「选中胶囊」）：

    容器底色   bgSidebar      （右侧 1px 分割线）
    悬停       bgHover        （圆角 8 的胶囊，左右内缩 8）
    选中       bgElevated     （同一个胶囊，+ 文字提亮）
    文字       textSecondary  → 选中 / 悬停 textPrimary
    分割线     1px separator，左右各内缩 12

**不再有左侧那条 2×22 的强调竖条**（见 `_paint_button` 的说明）。

## 为什么每一项都要自己铺满底色（别退回"不画就是透明"）

`main_window.__fixNavigationPaint()` 给导航项开了 `autoFillBackground(True)`，
那一层是 Qt 用 `palette().Window` 画的 —— 于是导航项**并不是透明的**，
它背后永远有一块由调色板决定的实底。

而调色板是一次性快照：`QColor(color('bg0'))` 在建窗口那一刻取值，写死进
`QPalette`。更要命的是这个快照活不过一次主题切换 ——
`applyTheme()` 里的 `updateStyleSheet()` 会让库把 `FluentStyleSheet.NAVIGATION_INTERFACE`
重新挂到 `NavigationPanel` 上，Qt 重抛光整棵子树时把子控件的 `QPalette`
重新解析回 `QStyle::standardPalette()`（浅色 #F0F0F0）。

实测（离屏，抓像素）：

    刚构造            palette.Window = #efefef  （系统默认）
    __fixNavigationPaint 之后            #0a0b0d  （我们的深色）
    applyTheme(LIGHT) 之后               #efefef  ← 被 updateStyleSheet 打回
    applyTheme(DARK)  之后的像素          #efefef  ← 整块浅灰，就是用户看到的那条

所以「项这一层没跟着切」不是没重绘（父容器 `update()` 会连带子控件），
而是**重绘时拿到的底色本来就没跟着主题变**。修法：
`_paint_button` / `_paint_separator` 自己用实时 `color()` 铺满整块，
不再依赖 `QPalette`；`register()` 再把调色板按当前主题重算一次，
兜住那些不走本模块 paintEvent 的 `NavigationWidget` 子类（树形容器、自定义项）。
"""
import weakref

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPalette, QPen

from app.common.design_tokens import color

# 登记过的导航容器：切主题时要重铺它们的项调色板
_interfaces = weakref.WeakSet()

#: 追加到 `panel` 样式表末尾的标记（主题切换会重建样式表，靠它避免重复追加）
_SIDEBAR_MARK = '/* mmot-sidebar */'


def _paint_base(painter, rect) -> None:
    """铺满容器底色（侧栏色）

    必须不透明：导航项的 `autoFillBackground` 会先垫一层 `QPalette.Window`，
    那层在主题切换后是系统浅灰（见模块头）。这里用实时 `color()` 覆盖掉它。

    **B2 起用 `bgSidebar` 而不是 `bg0`**：原来侧栏和内容区同一个颜色（都是
    `bgWindow`），4 档灰阶里的 `bgSidebar` 一次都没被用过 —— 侧栏看起来就是
    「内容区的左边一部分」，只能靠那条 1px 竖线分辨。改成 `bgSidebar` 之后
    侧栏才真的是一块独立的面，也才谈得上「侧栏贯通到窗口顶」（标题栏左段
    用同一个色，见 `titlebar_skin`）。
    """
    painter.fillRect(rect, QColor(color('bgSidebar')))


def _paint_button(self, e):
    """导航项：不透明容器底色 + 圆角选中药丸（替换库里的 6% 白圆角块）

    B2 的改法（设计稿的「选中胶囊」）：

    * 选中 / 悬停都画**圆角 8、左边内缩 8、上下内缩 2** 的胶囊（右侧只让 1px，
      原因见下面 capsule 那行注释），
      不再画左侧那条 2×22 强调竖条 —— 竖条是方角时代的机能风装饰，
      圆角化之后它会在胶囊左边支出一根孤立的直线，看着像画歪了
    * 内缩**画在 paintEvent 里**，不是改布局 margin：qfluentwidgets 的
      `scrollLayout` 挂在 `scrollWidget` 上，而 scrollWidget 比面板还宽
      6px（`NavigationItemLayout` 只把分隔线拉通栏），用 margin 内缩会得到
      「左 9 右 1」这种不对称的结果（实测）。画的时候就内缩最稳。
    * 图标因此从项内 19.5 开始（= 胶囊内 11.5），文字从 52 开始
      （= 胶囊内 44），两者间距仍是 16.5

    侧栏总宽仍是 186，这条不许变。
    """
    from qfluentwidgets.common.icon import drawIcon

    from app.common.design_tokens import RADIUS

    painter = QPainter(self)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                           | QPainter.SmoothPixmapTransform)
    painter.setPen(Qt.NoPen)

    # 先按满不透明度铺底，再进 pressed / disabled 的降透明：
    # 顺序反了的话按下时底色也变半透明，又要把底层调色板露出来
    _paint_base(painter, self.rect())

    if self.isPressed:
        painter.setOpacity(0.7)
    if not self.isEnabled():
        painter.setOpacity(0.4)

    # 库用全局坐标判断鼠标是否真的在控件上，避免 leaveEvent 漏掉时留下悬停块
    hovered = (self.isEnter and self.isEnabled()
               and QRect(self.mapToGlobal(QPoint(0, 0)),
                         self.size()).contains(QCursor.pos()))

    radius = RADIUS['md']
    # 左边内缩 8，右边只内缩 1：滚动区的 viewport 比面板窄 9px（隐藏的滚动条
    # 仍然占位），项 rect 的右边缘本来就离面板右缘 9px。再缩 8 会变成
    # 「左 8 右 17」的偏右胶囊（实测），所以右边只让 1px 给容器的 1px 分割线。
    capsule = QRectF(self.rect()).adjusted(8, 2, -1, -2)

    if self.isSelected:
        painter.setBrush(QColor(color('bg3')))
        painter.drawRoundedRect(capsule, radius, radius)
    elif hovered:
        painter.setBrush(QColor(color('bgHover')))
        painter.drawRoundedRect(capsule, radius, radius)

    # 收起成 48px 图标条时把图标居中：那时项宽只有 32，固定 19.5 会溢出
    iconX = (self.width() - 16) / 2 if self.isCompacted else 19.5
    drawIcon(self._icon, painter,
             QRectF(iconX, (self.height() - 16) / 2, 16, 16))

    # 未读小红点：压在图标右上角，外面垫一圈侧栏底色，压在图标描边上才不糊
    if getattr(self, 'notifyDot', False):
        cx = iconX + 12.5
        cy = (self.height() - 16) / 2 + 3.5
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color('bgSidebar')))
        painter.drawEllipse(QPointF(cx, cy), 4.4, 4.4)
        painter.setBrush(QColor(color('red')))
        painter.drawEllipse(QPointF(cx, cy), 3.0, 3.0)

    if self.isCompacted:
        return

    painter.setFont(self.font())
    painter.setPen(QColor(color('text') if (self.isSelected or hovered)
                          else color('textSub')))
    painter.drawText(QRectF(52, 0, self.width() - 52 - 13, self.height()),
                     Qt.AlignVCenter, self.text())


def _paint_separator(self, e):
    """分组分割线：1px #1F2329，左右内缩 12（库是 15% 白、通栏）

    控件高 3px，只画第 2 行的话上下会各留 1px 的调色板垫底（浅灰），
    同样要自己铺满。
    """
    painter = QPainter(self)
    _paint_base(painter, self.rect())

    pen = QPen(QColor(color('line')))
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.drawLine(12, 1, max(12, self.width() - 12), 1)


def _paint_interface(self, e):
    """导航容器：铺 #0A0B0D + 右侧 1px #1F2329

    NavigationInterface 自带 WA_TranslucentBackground，qss 的 background-color
    对它不生效（父窗口的规则也传不下来），只能自己画。
    """
    painter = QPainter(self)
    _paint_base(painter, self.rect())

    w = self.width()
    pen = QPen(QColor(color('line')))
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.drawLine(w - 1, 0, w - 1, self.height() - 1)


def fixItemBackground(interface) -> None:
    """给导航项铺一层不透明底色

    qfluentwidgets 的导航项是自绘的：选中时画一层 4% 白的圆角块，
    但它没先清底色。Windows 上的后备缓冲是白的，4% 白叠在白底上
    就是纯白一块，文字也跟着看不见（对局信息页选中项就是这样）。
    打开 autoFillBackground 让 Qt 先用调色板 Window 铺一遍，再自绘。

    **调色板是一次性快照**：`QPalette` 在切主题时会被
    `updateStyleSheet()` 的重抛光打回系统默认浅灰，所以这个函数必须在
    每次切主题后重跑一次（见 `register`）—— 不能只在这里调一次。
    """
    from qfluentwidgets.components.navigation.navigation_widget import (
        NavigationWidget)

    # 和 `_paint_base` 同一个色：项这一层垫的必须是容器色，否则每项会露出
    # 一块比容器更深/更浅的方块
    background = QColor(color('bgSidebar'))

    for item in interface.findChildren(NavigationWidget):
        palette = item.palette()
        palette.setColor(QPalette.Window, background)
        item.setPalette(palette)
        item.setAutoFillBackground(True)


def _syncSidebarColor(interface) -> None:
    """把滚动区的底色刷成侧栏色

    侧栏真正露脸的那一层不是 `NavigationInterface`，而是它内部 `panel` 里的
    `scrollArea` —— 库的导航 qss 里有这条：

        QScrollArea, #scrollWidget { background-color: <窗口底色> }

    我们的 `skin.solid()` 又把它改写成 `color('bg0')`（窗口色），所以滚动区
    永远和内容区一个颜色，侧栏看起来只是「内容区左边的一部分」。
    这里给滚动区挂一条**自己的**样式表（子控件自己的样式优先于父级的），
    颜色取 `bgSidebar`，于是侧栏才是一块独立的面，标题栏左段同色就能接上。

    必须在每次切主题后重刷 —— `register()` 把它挂进 `theme.registerPaintRoot`。
    """
    panel = getattr(interface, 'panel', None)
    content = getattr(panel, 'scrollWidget', None) if panel is not None else None

    if content is None:
        return

    try:
        # 侧栏真正露脸的那一层是 `panel.scrollWidget`（`QScrollArea` 的 viewport 内容）。
        # 库的导航 qss 里有 `#scrollWidget { background-color: <窗口底色> }`，
        # 我们的 `skin.solid()` 又把它改写成 `color('bg0')` —— 所以侧栏一直和
        # 内容区同色。三条路只有这一条有效（都实测过）：
        #   · 给 scrollArea（父级）挂样式表 → scrollWidget 不跟着变
        #   · 在 panel 样式表末尾追加同选择器规则 → 被库重建样式表覆盖
        #   · 给 scrollWidget 本身挂**带 objectName 选择器**的样式表 → 生效
        # 用 `QWidget#scrollWidget` 而不是裸声明，避免样式往下渗给每个导航项。
        css = 'QWidget#scrollWidget { background-color: %s; border: none; }' % color('bgSidebar')

        if content.styleSheet() != css:
            content.setStyleSheet(css)
    except RuntimeError:
        # 控件已销毁
        pass
        pass


def _syncBaseColors() -> None:
    """把登记过的导航容器按当前主题重铺一遍项调色板

    做成模块级函数（不是 lambda / 闭包）是有意的：`theme` 那边把它当弱回调
    存着，闭包捕获 interface 会形成「值持有键」的循环，控件就回收不掉了。
    """
    for interface in list(_interfaces):
        try:
            # 顺序不能反：先设滚动区样式（会连带重抛光整棵子树、把子控件的
            # QPalette 打回系统默认），再重铺项调色板，后做的那个才留得住
            _syncSidebarColor(interface)
            fixItemBackground(interface)
        except RuntimeError:
            # C++ 对象已经销毁，弱集里还留着一个壳
            pass


def register(interface) -> None:
    """让导航跟着主题重绘

    导航项的选中/悬停底色是 `paintEvent` 里现读 `color()` 画出来的，库里没有
    任何主题信号 —— 不补一次 `update()`，切完主题它会一直停在旧色，直到鼠标
    划过或者切页才"突然变过来"。这就是「点了以后过一会儿才变色」的一半原因。

    只 `update()` 不够：`autoFillBackground` 垫的那层用的是 `QPalette`，
    它在切主题时会被库的重抛光打回系统浅灰（见模块头）。所以额外挂一个
    刷新钩子，在重绘之前把调色板按当前主题重算一遍。
    """
    from app.common import theme

    _interfaces.add(interface)
    _syncSidebarColor(interface)
    fixItemBackground(interface)
    theme.registerPaintRoot(interface, _syncBaseColors)


def install() -> None:
    """进程级安装，必须在建窗口之前调用"""
    from qfluentwidgets.components.navigation.navigation_interface import (
        NavigationInterface)
    from qfluentwidgets.components.navigation.navigation_widget import (
        NavigationPushButton, NavigationSeparator)

    NavigationInterface.paintEvent = _paint_interface
    NavigationPushButton.paintEvent = _paint_button
    NavigationSeparator.paintEvent = _paint_separator
