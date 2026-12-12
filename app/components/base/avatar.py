# coding:utf-8
"""头像：6 个旧控件收成 1 个实现 + 1 个可点版本

改造前真正"画头像"的实现有 6 份，每份自己写一遍 `paintEvent`：

    CardAvatar        玩家卡头像（阵营描边 / 马赛克 / 锁 / 等级角标）
    RoundIcon         圆形图标（符文 / 装备 / 英雄）
    RoundIconButton   同 RoundIcon + hover/pressed + clicked
    RoundIconWithLevel  RoundIcon + RoundLevel 角标（两个 widget 拼）
    RoundLevelAvatar  头像 + ProgressArc 进度环
    RoundLevel        上面那个 22px 角标自己（又是一份 paintEvent）

里面重复的其实是同一串动作：圆形裁剪 → 垫底色 → 缩图 → 描边 → 角标。
差异只有参数（缩放模式 / 描边位置和颜色 / 角标大小和位置）。所以这一轮：

    Avatar        统一绘制（裁剪 + 底色 + 遮罩 + 描边 + 角标 + overlay 钩子）
    AvatarButton  + hover / pressed + clicked

其余 4 个变成 `Avatar` 的**配置子类**（类名、构造签名、公开方法全部不变，
外部 import 一行不用改），`RoundLevel` 被角标配置吃掉。

## 为什么配置这么碎

因为要"逐像素等于改造前"。差异全是像素级的：

* `CardAvatar`：`KeepAspectRatioByExpanding` + `size*dpr`，底色 `bg3`，
  圆环在 `adjusted(1,1,-1,-1)` / 宽 2 / 阵营色，描边前**取消裁剪**
* `RoundIcon`：先按 `overscaled` 裁原图一圈再 `KeepAspectRatio`，无底色，
  圆环画在整条 rect 上 / 宽 `borderWidth` / 客户端金色，且**不取消裁剪**
  （描边被圆形裁掉外半圈），`enabled=False` 时整体 0.15 透明度且不描边
* `RoundLevelAvatar`：头像不是铺满控件，而是内缩 `0.3*diameter/2` 给进度环让位

"描边时是否取消裁剪"（`ringClip`）这种差异没有任何审美含义，纯粹是原实现
留下的历史行为。保留它是有意的：这一轮的目标是"换实现不换外观"，
要改这个 0.5px 的观感应该是单独一次改动 + 截图对比，不能混在重构里。

## 保留的字面量（不是遗漏）

`GAME_GOLD` 是英雄联盟客户端那套金色描边。它属于"游戏截图配色"，
不该跟着界面换肤变 —— 所以它是常量而不是令牌。原来在 4 个文件里各写一遍
`QColor(120, 90, 40)`，现在只在这里定义一次。
"""
from collections import namedtuple

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QWidget

from app.common.design_tokens import color
from app.components.base.paint import roundPixmap

#: 描边位置：`inside` 画在 rect 内缩 1px 处（玩家卡的阵营环）、
#: `edge` 画在 rect 边界上（图标的客户端金环）
RING_INSIDE = 'inside'
RING_EDGE = 'edge'

#: 缩放方式：`expand` 铺满（溢出裁掉）、`fit` 等比缩到框内
SCALE_EXPAND = 'expand'
SCALE_FIT = 'fit'

#: 英雄联盟客户端金。**不是界面令牌**：界面换肤时它不该变，见模块注释。
GAME_GOLD = QColor(120, 90, 40)

#: 等级角标的配置包。`fill / ring / textColor` 接受三种写法：
#: 令牌名（`'bg1'`）、字面量（`'#RRGGBB'` / `QColor`）、无参可调用（取当前主题）。
#: `textOffset` 是文字框相对角标圆的偏移 —— 原实现里两个角标一个对齐、
#: 一个上移 1px，这种 1px 差异也得照抄，否则文字基线对不上。
Badge = namedtuple(
    'Badge',
    'text size x y fill ring ringWidth textColor font textOffset')
Badge.__doc__ = """等级角标

    text        显示的文字（已 str 过）
    size        直径
    x, y        左上角（相对头像控件，可以超出头像圆的边界）
    fill        圆底色
    ring        描边色
    ringWidth   描边宽度
    textColor   文字色
    font        QFont；None 用控件当前字体
    textOffset  (dx, dy) 文字框相对角标圆的偏移
    """


def ink(value):
    """令牌名 / `#RRGGBB` / QColor / 无参可调用 → QColor

    `design_tokens.color()` 对未知名字会**静默**回退成主文字色，所以这里
    必须先按写法分流：`#` 开头或已是 QColor 的当字面量，其余当令牌名。
    加可调用这一档是为了让角标颜色在**绘制时**取主题 —— 原来的
    `RoundLevel` 就是每次 paintEvent 里问一次 `isDarkTheme()`。
    """
    if value is None:
        return None

    if callable(value):
        return ink(value())

    if isinstance(value, QColor):
        return value

    if str(value).startswith('#'):
        return QColor(value)

    return QColor(color(value))


def iconFont(family: str, pixelSize: int, bold: bool = True) -> QFont:
    """自绘图标上的小字（角标数字）

    对应原来的 QSS `font: bold 11px 'Segoe UI'` —— QSS 的 `11px` 是
    **像素**尺寸，不是磅值，所以这里用 `setPixelSize`。
    """
    font = QFont(family)
    font.setPixelSize(pixelSize)
    font.setBold(bold)

    return font


class Avatar(QWidget):
    """圆形头像

    Parameters
    ----------
    diameter: 头像圆的直径（px）。44 是玩家卡的固定值，别随内容改。
        控件尺寸默认等于直径，子类可以再放大（角标要压出圆外时）
    pixmap: 初始图（路径或 QPixmap）；之后用 `setPixmap()`
    overscaled: 先按这个像素数把原图四周裁掉一圈（图标自带外边距时用）
    scaling: `expand` / `fit`，见模块注释
    smooth: 是否对 `drawPixmap` 的落位做平滑插值。`None` = 跟着 `scaling` 走
        （`expand` 开、`fit` 关，和改造前的 4 个实现一致）。
        只有一个例外：`RoundLevelAvatar` 用的是 `expand` 却**没开**平滑，
        它显式传 `False`
    fill: 圆底下垫的底色（令牌名），None 不垫 —— 缺图时不至于全透明
    underlay: 图下面再压一层的纯色（QColor），None 不压。
        符文未选中时那层黑就是在用它
    ring: 描边颜色；None 不描边
    ringWidth: 描边宽度；0 不描边
    ringAt: `inside` / `edge`
    ringClip: 描边时是否保留圆形裁剪。`True` 是 `RoundIcon` 的历史行为
        （描边外半圈被裁掉，看起来细一点），详见模块注释
    pixelate: >0 时先缩到 `pixelate`px 再放大，得到马赛克效果（匿名头像）
    badge: `Badge` 配置，None 不画角标
    """

    def __init__(self, diameter: int = 44, pixmap=None, *,
                 overscaled: int = 0, scaling: str = SCALE_EXPAND,
                 smooth: bool = None,
                 fill: str = 'bg3', underlay=None,
                 ring=None, ringWidth: float = 2, ringAt: str = RING_INSIDE,
                 ringClip: bool = False, pixelate: int = 0,
                 badge=None, parent=None):
        super().__init__(parent)

        self.diameter = diameter
        self.overscaled = overscaled
        self.scaling = scaling
        self.smooth = (scaling == SCALE_EXPAND) if smooth is None else bool(smooth)
        self.fill = fill
        self.underlay = underlay
        self.ring = ring
        self.ringWidth = ringWidth
        self.ringAt = ringAt
        self.ringClip = ringClip
        self.pixelate = pixelate
        self.badge = badge

        self._opacity = 1.0

        if isinstance(pixmap, str):
            self._source = pixmap
            self._pixmap = QPixmap(pixmap) if pixmap else QPixmap()
        else:
            self._source = None
            self._pixmap = QPixmap(pixmap) if pixmap else QPixmap()

        self.setFixedSize(diameter, diameter)

    # -------------------------------------------------------------- 公开接口
    @property
    def pixmap(self) -> QPixmap:
        return self._pixmap

    @pixmap.setter
    def pixmap(self, value):
        self.setPixmap(value)

    @property
    def image(self) -> QPixmap:
        """`RoundIcon` 的老属性名，转发到 `pixmap`"""
        return self._pixmap

    @image.setter
    def image(self, value):
        self.setPixmap(value)

    @property
    def borderWidth(self) -> float:
        """`RoundIcon` 的老属性名，转发到 `ringWidth`"""
        return self.ringWidth

    @borderWidth.setter
    def borderWidth(self, value):
        self.ringWidth = value
        self.update()

    def setPixmap(self, pixmap):
        """换图（路径或 QPixmap）；路径没变就不重读盘

        对局中这张图每秒都会刷新，重读盘是白费 IO。
        """
        if isinstance(pixmap, str):
            if pixmap and pixmap == self._source:
                return

            self._source = pixmap
            self._pixmap = QPixmap(pixmap) if pixmap else QPixmap()
        else:
            self._source = None
            self._pixmap = QPixmap(pixmap) if pixmap else QPixmap()

        self.update()

    def setRing(self, ring, width: float = None):
        self.ring = ring

        if width is not None:
            self.ringWidth = width

        self.update()

    def setBadge(self, badge):
        self.badge = badge
        self.update()

    def setPaintOpacity(self, value: float):
        """给子类做 hover / pressed / disabled 用（0~1）"""
        self._opacity = max(0.0, min(1.0, value))
        self.update()

    # -------------------------------------------------------------- 可覆盖点
    def ringVisible(self) -> bool:
        """`RoundIcon` 靠它实现"未选中时不描边" """
        return bool(self.ring and self.ringWidth)

    def paintOpacity(self) -> float:
        """绘制时的不透明度。`RoundIcon` 靠它实现"未选中压到 15%"

        不用 `setPaintOpacity()`：那个会 `update()`，在 paintEvent 里调用
        等于自己给自己排队重绘。这里只要求返回一个值。
        """
        return self._opacity

    def paintOverlay(self, painter: QPainter):
        """描边之后、角标之前的一层。玩家卡用它画锁，默认什么都不画"""

    # -------------------------------------------------------------- 内部绘制
    def avatarRect(self) -> QRectF:
        """头像圆的绘制矩形。`RoundLevelAvatar` 靠覆盖它给进度环让位"""
        return QRectF(0, 0, self.diameter, self.diameter)

    def sourcePixmap(self) -> QPixmap:
        """按 `overscaled` 裁边后的原图"""
        if self.overscaled and not self._pixmap.isNull():
            width = self._pixmap.width() - 2 * self.overscaled
            height = self._pixmap.height() - 2 * self.overscaled

            return self._pixmap.copy(self.overscaled, self.overscaled,
                                     width, height)

        return self._pixmap

    def scaleTarget(self) -> QSize:
        """缩放目标尺寸（物理像素，已乘 DPR）"""
        size = int(self.diameter)

        return QSize(size, size) * self.devicePixelRatioF()

    def scaledPixmap(self) -> QPixmap:
        source = self.sourcePixmap()

        if source.isNull():
            return source

        if self.pixelate:
            # 连英雄都不知道：先缩到 6px 再放大，比高斯模糊省事且更彻底
            small = source.scaled(
                self.pixelate, self.pixelate,
                Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

            return small.scaled(
                QSize(int(self.diameter), int(self.diameter)),
                Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        mode = (Qt.KeepAspectRatioByExpanding if self.scaling == SCALE_EXPAND
                else Qt.KeepAspectRatio)

        return source.scaled(self.scaleTarget(), mode,
                             Qt.SmoothTransformation)

    def paintEvent(self, event):
        painter = QPainter(self)
        # TextAntialiasing 一起打开：角标数字是原实现独立画的（另一个 widget），
        # 少这个 hint 时字形覆盖像素会和改造前差几个像素
        painter.setRenderHints(
            QPainter.Antialiasing | QPainter.TextAntialiasing)

        if self.smooth:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)

        rect = self.avatarRect()
        path = roundPixmap(painter, rect, shape='circle')

        # 底色：没选英雄 / 图标缺失时不至于是一片透明
        if self.fill:
            painter.fillPath(path, ink(self.fill))

        painter.setOpacity(self.paintOpacity())

        if self.underlay:
            # 画笔留成默认的 1px 黑：原实现画黑底时没清画笔，圆边会多一圈
            # 发丝描边。这是历史行为，不是新加的装饰，照抄。
            painter.setPen(QPen())
            painter.setBrush(ink(self.underlay))
            painter.drawEllipse(rect)

        image = self.scaledPixmap()

        if not image.isNull():
            painter.drawPixmap(rect.toRect(), image)

        if not self.ringClip:
            painter.setClipping(False)

        if self.ringVisible():
            painter.setPen(QPen(ink(self.ring), self.ringWidth))
            painter.setBrush(Qt.NoBrush)

            target = (rect.adjusted(1, 1, -1, -1)
                      if self.ringAt == RING_INSIDE else rect)
            painter.drawEllipse(target)

        # overlay / 角标要能画到圆外（角标压在容器右下角），所以一定放开裁剪；
        # 透明度也归 1 —— 描边跟着图一起变淡是原实现的行为，角标不是。
        painter.setClipping(False)
        painter.setOpacity(1.0)

        self.paintOverlay(painter)

        if self.badge:
            self.paintBadge(painter, self.badge)

        super().paintEvent(event)

    def paintBadge(self, painter: QPainter, badge):
        """画一个等级角标（圆底 + 描边 + 居中数字）"""
        rect = QRectF(badge.x, badge.y, badge.size, badge.size)

        painter.save()
        painter.setPen(QPen(ink(badge.ring), badge.ringWidth))
        painter.setBrush(ink(badge.fill))
        painter.drawEllipse(rect)

        painter.setPen(ink(badge.textColor))

        if badge.font is not None:
            painter.setFont(badge.font)

        painter.drawText(
            rect.translated(badge.textOffset[0], badge.textOffset[1]),
            Qt.AlignCenter, badge.text)
        painter.restore()


class AvatarButton(Avatar):
    """可点的头像：hover 80%、按下 63%，松手发 `clicked(payload)`

    透明度和改造前 `RoundIconButton` 一致（0.80 / 0.63），并且**描边也跟着
    一起变淡** —— 原实现是先把 opacity 设好再画环，改了就是换了观感。
    """

    clicked = pyqtSignal(int)

    def __init__(self, diameter: int = 44, pixmap=None, *, payload: int = 0,
                 parent=None, **kwargs):
        super().__init__(diameter, pixmap, parent=parent, **kwargs)

        self.payload = payload
        self.isPressed = False
        self.isHover = False

    def enterEvent(self, event):
        self.isHover = True
        self.setPaintOpacity(0.80)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.isHover = False
        self.setPaintOpacity(1.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.isPressed = True
        self.setPaintOpacity(0.63)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.isPressed = False
        self.setPaintOpacity(0.80 if self.isHover else 1.0)
        result = super().mouseReleaseEvent(event)
        self.clicked.emit(self.payload)

        return result
