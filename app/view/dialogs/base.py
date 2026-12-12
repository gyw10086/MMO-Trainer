# coding:utf-8
"""弹窗外壳

S11 的两个「查看全部」都是同一副样子：无边框、深色壳、标题行 + 关闭、
内容区自定、底部一行说明。抽出来避免两处各画一遍。

## 与 `message_box`（qfluentwidgets 的 MessageBoxBase）的样式对齐

同一屏上会出现两种弹窗：这种内容壳，和库的确认框。B3c 把两者的**视觉语言**
对齐到一套，实测数值见 `design/_qa/b3c/` 的对照图：

    阴影   blur 60 / offset (0, 10) / alpha 50   —— 与库完全相同
    标题带 26px → 44px                            —— 库是"24 边距 + 38 标题"≈62，
                                                     那 62 是给标题留的内边距，
                                                     不是一个标题"栏"；44 是本项目
                                                     `MatchDetailDialog` 已有的标题
                                                     栏高，壳内上下两条带同高
    底部带 34px → 44px                            —— 库是 81（给按钮留呼吸位），
                                                     我们的底部是脚注带，不照抄

**圆角没有对齐**，仍是令牌 `@r-lg@` = 12，库是 10。两条路都堵死了：

* 改库的那一侧：`FluentStyleSheet.DIALOG` 是在 `MessageBoxBase.widget` 上
  `setStyleSheet` 的，应用级样式表压不过它 —— 实测把应用级
  `QFrame#centerWidget { border-radius: 30px }` 加上后，第 0 行首个不透明列
  从 5 → 5，一点没变。要改只能逐个 8 个子类去动，那是明令禁止的。
* 改我们这侧：`skin.quantizeRadius` 只允许 {0,4,6,8,12,16,999} 六档，
  10px 写进 qss 会被吸附回 8 或 12，**根本表达不出来**。

所以保留 12。差 2px，并排截图里看不出来；但这是"设计系统 12 / 库 10"的
真实分歧，记在这里而不是偷偷糊过去。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QDialog, QFrame, QGraphicsDropShadowEffect,
                             QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from app.common.design_tokens import color, mono
from app.common import theme
from app.components.base.card_head import DragTitleBar, IconCloseButton

#: 投影留边。库的卡片浮在整个父窗口上，60px 模糊有的是地方扩散；
#: 我们的壳和窗口一样大，不留边投影会被窗口边界整条裁掉（等于没加）。
#: 留 24 是把窗口撑大、卡片尺寸不变，所以 `width/height` 的语义没变。
SHADOW_MARGIN = 24

#: 标题栏 / 底部脚注带的高度（壳内上下同高）
#:
#: **这里有过一次回退，实测数据记下来**：B3c 一开始按"和 MessageBox 对齐"把它们
#: 都定成 44（合计 88，改造前是 22+34=56）。
#:
#: 后果：`PatchNotesDialog` 的滚动视口 471 → 439（−32），列表最后一行的
#: **可见高度从 31px 掉到 0** —— 整行消失，列表看起来像"到底了"，用户不会想到
#: 还要滚。改回 34/34（合计 68，−12）后：**整行数改前改后都是 10 行**（没丢行），
#: 最后一行的可见高度 19px（还能看出"下面还有"）。
#:
#: 注意别被截图误导：两张对照图上左边能数到 11 个标题、右边 10 个 —— 那第 11 个
#: 本来就是**半行**（top=440，视口 471 → 只露出 31px），不是完整行。
#: 量"整行数"要拿每行 mapTo(viewport) 的几何去比视口高度，不能数图。
#:
#: 代价：标题带 34 vs 库的 62，并排看不是一个高度。这一条按 lead 的裁决接受 ——
#: "视觉对齐不如内容完整重要"。
BAR_H = 34
FOOT_H = 34


class _CloseButton(IconCloseButton):
    """兼容名 —— 实现并到 `app.components.base.card_head`

    改造前这个 ✕ 在 `dialogs/base.py` 和 `match_detail_dialog.py` 里各有一份
    逐字相同的拷贝，B3c 收成一份；这里只留旧名字，方便原有 import 不改。
    """


class _DragBar(DragTitleBar):
    """兼容名 —— 拖动逻辑并到 `app.components.base.card_head.DragTitleBar`

    构造签名仍是 `(dialog, parent=None)`，所以 `ModalShell` 与老代码的调用
    一行都不用改。
    """


class ModalShell(QDialog):
    """无边框弹窗壳

    子类往 `self.body` 里塞内容，往 `self.footLeft` / `self.footRight` 里加页脚。
    `width` / `height` 是**卡片**尺寸，不含投影留边。
    """

    def __init__(self, title: str, subtitle: str = '', width: int = 560,
                 height: int = 420, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(width + 2 * SHADOW_MARGIN, height + 2 * SHADOW_MARGIN)
        self.setMinimumSize(width - 80 + 2 * SHADOW_MARGIN,
                            height - 60 + 2 * SHADOW_MARGIN)

        self.__shell = QFrame(self)
        self.__shell.setObjectName('modalShell')

        # 和 MessageBoxBase 同一个投影参数，两种弹窗落影一致
        shadow = QGraphicsDropShadowEffect(self.__shell)
        shadow.setBlurRadius(60)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 50))
        self.__shell.setGraphicsEffect(shadow)

        # 标题 / 副标题 / 关闭按钮现在由 `DragTitleBar` 自己排，
        # 布局顺序和改造前一致：[标题][副标题][弹簧][关闭]
        self.titleBar = DragTitleBar(
            self, self.__shell, title=title, subtitle=subtitle, closable=True,
            closeParent=self.__shell, height=BAR_H)
        # 兼容旧属性名：原来这两个 label 挂在 ModalShell 上
        self.titleLabel = self.titleBar.titleLabel
        self.subtitleLabel = self.titleBar.subtitleLabel
        self.closeButton = self.titleBar.closeButton
        bar = self.titleBar

        self.body = QVBoxLayout()
        self.body.setContentsMargins(12, 10, 12, 10)
        self.body.setSpacing(6)

        self.footLeft = QHBoxLayout()
        self.footLeft.setContentsMargins(0, 0, 0, 0)
        self.footLeft.setSpacing(6)
        self.footRight = QHBoxLayout()
        self.footRight.setContentsMargins(0, 0, 0, 0)
        self.footRight.setSpacing(6)

        foot = QWidget(self.__shell)
        foot.setObjectName('modalFoot')
        foot.setFixedHeight(FOOT_H)
        footLayout = QHBoxLayout(foot)
        footLayout.setContentsMargins(12, 0, 12, 0)
        footLayout.setSpacing(6)
        footLayout.addLayout(self.footLeft)
        footLayout.addStretch(1)
        footLayout.addLayout(self.footRight)

        shellLayout = QVBoxLayout(self.__shell)
        shellLayout.setContentsMargins(1, 0, 1, 1)
        shellLayout.setSpacing(0)
        shellLayout.addWidget(bar)
        shellLayout.addLayout(self.body, 1)
        shellLayout.addWidget(foot)

        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN,
                               SHADOW_MARGIN, SHADOW_MARGIN)
        root.addWidget(self.__shell)

        # 弹窗是独立顶层窗口, 不在主窗口子树里: 组件 qss（列表行 / 格子 / 分段）
        # 得自己挂一份, 否则深色下弹窗内容是浅色、浅色下又反过来
        theme.registerQssRoot(self)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

    def footNote(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color: {color('textMuted')}; " + mono(9))
        self.footLeft.addWidget(label)
        return label
