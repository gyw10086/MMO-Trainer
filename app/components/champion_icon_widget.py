from PyQt5.QtCore import QEvent, Qt, pyqtSignal, QRectF, QSize
from PyQt5.QtGui import (QColor, QMouseEvent, QPainter, QPainterPath, QLinearGradient, QGradient,
                         QPen, QPixmap, qGray, qAlpha, qRgba)
from PyQt5.QtWidgets import QWidget, QFrame, QLabel, QGraphicsOpacityEffect

from app.common.qfluentwidgets import isDarkTheme
from app.components.base.avatar import (GAME_GOLD, RING_EDGE, SCALE_FIT, Avatar,
                                        AvatarButton)
from app.components.base.paint import roundPixmap

import time


class RoundIcon(Avatar):
    """圆形图标（英雄 / 符文 / 装备通用）

    构造签名、`setIcon` / `setEnabeld` / `havePic` / `image` / `borderWidth` /
    `overscaled` / `enabled` 全部与改造前一致。B3b 起绘制并到
    `app.components.base.avatar`，本类只声明配置：

    * 等比缩到框内（`fit`），不铺满
    * 无底色 —— 缺图时保持透明（玩家卡才需要垫一层）
    * 客户端金环，画在 rect 边界上，且**保留圆形裁剪**（外半圈被裁掉）
    * 未选中时不画环、整体 0.15 透明度
    """

    def __init__(self, icon=None, diameter=None, overscaled=0,
                 borderWidth=1, drawBackground=False, enabled=True, parent=None) -> None:
        super().__init__(diameter, icon,
                         overscaled=overscaled,
                         scaling=SCALE_FIT,
                         fill=None,
                         # 未选中的符文压一层纯黑，把彩色图标沉下去
                         underlay=QColor(0, 0, 0) if drawBackground else None,
                         ring=GAME_GOLD,
                         ringWidth=borderWidth,
                         ringAt=RING_EDGE,
                         ringClip=True,
                         parent=parent)

        self.drawBackground = drawBackground
        self.enabled = enabled
        self.havePic = icon is not None

    def paintEvent(self, event) -> None:
        # 没有图就整块不画（原实现是 paintEvent 第一行 return，
        # 连描边和黑底一起跳掉，这里保持一致）
        if not self.havePic:
            return

        super().paintEvent(event)

    def ringVisible(self) -> bool:
        # 未选中的符文连金环一起不画
        return bool(self.enabled and super().ringVisible())

    def paintOpacity(self) -> float:
        # 未选中压到 15%：图标还在，但一眼看得出"没挑它"
        return 1.0 if self.enabled else 0.15

    def setIcon(self, icon):
        self.havePic = True
        # 老实现每次都重读盘（图标可能刚被下载覆盖），所以这里绕开路径缓存
        self.setPixmap(QPixmap(icon) if icon else None)

    def setEnabeld(self, enabled):
        """（方法名拼写是错的，外部已经在调，不改）"""
        self.enabled = enabled
        self.update()


class RoundIconButton(AvatarButton):
    """可点的圆形图标（选英雄弹窗用）

    hover 80% / 按下 63% / 松手 `clicked(championId)`，与改造前一致；
    描边也被 hover 的透明度一起变淡（原实现是设完 opacity 再画环）。
    """
    #: 信号从 `AvatarButton` 继承（`clicked(championId)`），这里不重复声明

    def __init__(self, icon, diameter, overscaled, borderWidth, championName, championId, parent=None) -> None:
        super().__init__(diameter, icon,
                         overscaled=overscaled,
                         scaling=SCALE_FIT,
                         fill=None,
                         ring=GAME_GOLD,
                         ringWidth=borderWidth,
                         ringAt=RING_EDGE,
                         ringClip=True,
                         payload=championId,
                         parent=parent)

        self.championName: str = championName
        self.championId = championId

    def ringVisible(self) -> bool:
        # 原实现无条件画环（宽度 0 时 Qt 按 1px 发丝线处理）
        return self.ring is not None


class TopRoundedLabel(QLabel):
    def __init__(self, imagePath=None, radius=4.0, parent=None):
        super().__init__(parent)
        self.setPixmap(QPixmap(imagePath))

        self.havePic = imagePath != None
        self.radius = radius

        self.opacity = QGraphicsOpacityEffect(opacity=1)
        self.setGraphicsEffect(self.opacity)

    def paintEvent(self, e):
        if not self.havePic:
            return super().paintEvent(e)

        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing)

        pixmap = self.pixmap().scaled(
            self.size()*self.devicePixelRatioF(),
            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        # 上两角圆、下两角直（头像下半部分压渐隐的那种画法）
        roundPixmap(painter, QRectF(self.rect()), self.radius, shape='top')

        grad = QLinearGradient(0, 0, 0, self.rect().height())
        grad.setColorAt(0.7, Qt.GlobalColor.black)
        grad.setColorAt(1, Qt.GlobalColor.transparent)
        self.opacity.setOpacityMask(grad)

        painter.drawPixmap(self.rect(), pixmap)

    def setPicture(self, imagePath):
        self.havePic = True

        self.setPixmap(QPixmap(imagePath))
        self.repaint()

    def setRedius(self, radius):
        self.radius = radius
        self.repaint()

    def setText(self, text):
        self.havePic = False

        return super().setText(text)


class RoundedLabel(QLabel):
    def __init__(self, imagePath=None, radius=4.0, borderWidth=2, borderColor: QColor = None, drawBackground=False, parent=None):
        super().__init__(parent)
        self.setPixmap(QPixmap(imagePath))

        self.havePic = imagePath != None
        self.radius = radius
        self.borderWidth = borderWidth
        self.borderColor = borderColor if borderColor else GAME_GOLD
        self.drawBackground = drawBackground

    def paintEvent(self, e):
        if not self.havePic:
            return super().paintEvent(e)

        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing)

        pixmap = self.pixmap().scaled(
            self.size()*self.devicePixelRatioF(),
            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        roundPixmap(painter, QRectF(self.rect()), self.radius)

        if self.drawBackground:
            painter.save()
            painter.setBrush(QColor(0, 0, 0))
            painter.setOpacity(0.8)
            painter.drawRoundedRect(
                QRectF(self.rect()), self.radius, self.radius)
            painter.restore()

        painter.drawPixmap(self.rect(), pixmap)

        if self.borderWidth != 0:
            painter.setPen(
                QPen(self.borderColor, self.borderWidth, Qt.SolidLine))

            painter.drawRoundedRect(
                QRectF(self.rect()), self.radius, self.radius)

    def setPicture(self, imagePath):
        self.havePic = True

        self.setPixmap(QPixmap(imagePath))
        self.repaint()

    def setRedius(self, radius):
        self.radius = radius
        self.repaint()

    def setText(self, text):
        self.havePic = False

        return super().setText(text)


class SummonerSpellButton(QFrame):
    clicked = pyqtSignal(int)

    def __init__(self, imagePath=None, spellId=None, parent=None):
        super().__init__(parent)

        if imagePath:
            self.image = QPixmap(imagePath)
        else:
            self.image = None

        self.spellId = spellId
        self.radius = 5.0
        self.borderWidth = 2
        self.borderColor = GAME_GOLD

        self.isPressed = False
        self.isHovered = False
        self.enabled = True

    def paintEvent(self, e):
        if not self.image:
            return super().paintEvent(e)

        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing)

        roundPixmap(painter, QRectF(self.rect()), self.radius)

        size = self.size() * self.devicePixelRatioF()
        image = self.image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)

        if not self.enabled:
            painter.setOpacity(0.5)
        elif self.isPressed:
            painter.setOpacity(0.63)
        elif self.isHovered:
            painter.setOpacity(0.80)
        else:
            painter.setOpacity(1)

        painter.drawPixmap(self.rect(), image)

        painter.setPen(
            QPen(self.borderColor, self.borderWidth, Qt.SolidLine))

        painter.drawRoundedRect(
            QRectF(self.rect()), self.radius, self.radius)

        return super().paintEvent(e)

    def setPicture(self, path):
        self.image = QPixmap(path)

    def setSpellId(self, id):
        self.spellId = id

    def getSpellId(self):
        return self.spellId

    def enterEvent(self, a0: QEvent) -> None:
        self.isHovered = True
        self.update()
        return super().enterEvent(a0)

    def leaveEvent(self, a0: QEvent) -> None:
        self.isHovered = False
        self.update()
        return super().leaveEvent(a0)

    def mousePressEvent(self, a0: QMouseEvent) -> None:
        self.isPressed = True
        self.update()
        return super().mousePressEvent(a0)

    def mouseReleaseEvent(self, a0: QMouseEvent) -> None:
        self.isPressed = False
        self.update()
        ret = super().mouseReleaseEvent(a0)

        if self.enabled:
            self.clicked.emit(self.spellId)

        return ret

    def isEnabled(self):
        return self.isEnabled()

    def setEnabled(self, enabled: bool):
        self.enabled = enabled
        return super().setEnabled(enabled)
