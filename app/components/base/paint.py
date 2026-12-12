# coding:utf-8
"""绘制助手：圆角裁剪 + 条形轨道

改造前这两件事散在 6 个文件里，各写各的：9 处 `QPainterPath()` +
`painter.setClipPath()`（圆、圆角矩形、"只圆上面两角" 三种形态各写一遍），
3 套条形轨道（`color('track')` / `color('lineStrong')` / 各写一个半径）。

这里**只收"画法"，不收"语义"**：
`barTrack` 只管把轨道画出来（轨道色 / 半径），**填多少、填什么颜色仍然由
调用方自己决定** —— 胜率条的"≥60 金 / ≤45 灰"、对战条的双阵营色、
双方对比条的"各占半边"，是三套完全不同的语义，硬塞进一个函数只会变成
一堆 `if kind == ...`，比原来更难读。
"""
from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QPainterPath, QColor, QPainter

from app.common.design_tokens import color

#: 裁剪形态。`rect` 圆角矩形 / `circle` 正圆 / `top` 只圆上面两角
SHAPES = ('rect', 'circle', 'top')


def roundPath(rect: QRectF, radius: float = 0.0, shape: str = 'rect') -> QPainterPath:
    """按形态生成裁剪路径

    `circle` 用 `addEllipse`（不是"半径给到一半的圆角矩形"）：两者在
    antialiasing 下的边缘像素不完全一样，圆头像一直走的是 `addEllipse`。
    `top` 是「整块圆角矩形 ∪ 下半平面」—— 上两角圆、下两角直，用于
    头像下半部分压一层渐隐的那种画法。
    """
    path = QPainterPath()

    if shape == 'circle':
        path.addEllipse(rect)
        return path

    if shape == 'top':
        upper = QPainterPath()
        upper.addRoundedRect(rect, radius, radius)

        lower = QPainterPath()
        lower.addRect(QRectF(rect.x(), rect.y() + rect.height() / 2,
                             rect.width(), rect.height() / 2))

        return upper.united(lower)

    if radius <= 0:
        path.addRect(rect)
        return path

    path.addRoundedRect(rect, radius, radius)
    return path


def roundPixmap(painter: QPainter, rect: QRectF, radius: float = 0.0,
                shape: str = 'rect') -> QPainterPath:
    """裁剪 painter 并返回那条路径

    返回 path 是有用的：好几个调用点在裁剪之后还要
    `painter.fillPath(path, 底色)` 铺一层占位底色（图标缺失时不至于全透明）。
    """
    path = roundPath(rect, radius, shape)
    painter.setClipPath(path)

    return path


def barTrack(painter: QPainter, rect: QRectF, track: str = None,
             radius: float = None) -> float:
    """画条形轨道（不画笔），返回实际用的半径

    `radius` 不给就取 `高度 / 2`（胶囊形轨道，胜率条 / 对比条都是这个形态）。
    返回值让调用方填进度时用同一个半径 —— 各写一个值的话，填进去的那一段
    和轨道圆角对不上，会露出一圈毛边。
    """
    radius = rect.height() / 2 if radius is None else radius
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(track or color('barTrack')))
    painter.drawRoundedRect(rect, radius, radius)

    return radius
