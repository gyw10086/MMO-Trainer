# coding:utf-8
"""面板壳：卡片

设计稿里每个区块统一是「标题 ──── 右上角操作」+ 内容区。
把标题、右上角插槽固化下来，避免每个页面各写一套 header。

样式用属性选择器 `QFrame[panel="true"]`，不用类名选择器 ——
PyQt 里 Python 子类的 QSS 类名匹配不稳定，属性选择器是可靠的。

`primary=True` 是设计稿的 `.panel.primary`：底色抬一档、边框提一档。
**B2 起不再画左上 / 右下那两个 9px 的 L 形角标** —— 角标是方角时代的装饰，
圆角化之后它会横在 12px 倒角上露出直角边，比改造前更难看。
`code`（`'01'`~`'05'`）也不再画成 `[01]` 灰字：编号是设计稿的排版参考，
不是给用户看的信息，现在只留作 `accessibleName` 与 `panelCode` 属性。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget

from app.common.design_tokens import font
from app.components.base.card_head import CardHead


class Panel(QFrame):
    """带标题的面板

    Parameters
    ----------
    code: 面板编号，如 '01'；**不画出来**，只进 accessibleName 与
          `panelCode` 属性（B2：编号是设计稿排版参考，不是给用户看的信息）
    title: 标题文字
    dense: 紧凑模式，标题行 26px 而不是 30px
    primary: 主面板（抬底色 + 更强描边）
    """

    def __init__(self, code: str = '', title: str = '', dense: bool = False,
                 primary: bool = False, parent: QWidget = None):
        super().__init__(parent)
        self.setProperty('panel', True)
        self.__code = code or ''

        # 编号不再画成 `[01]`：视觉上删掉，但要留住它的两个去处 ——
        # 1) accessibleName（读屏念得出来这块是什么）
        # 2) `panelCode` 属性（测试/自检还能按编号定位到面板）
        self.setProperty('panelCode', self.__code)
        self.setAccessibleName(f'{self.__code} {title}'.strip() if self.__code
                               else title)

        # 纵向 Expanding：面板在布局里没人给 stretch 时（或者内容 sizeHint 很小
        # 时）也能吃掉余量。默认的 Preferred 会让它停在 sizeHint 上 ——
        # 「空数据时 [04] 我的战绩整块塌下去」就是这一层引起的
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        if primary:
            self.setProperty('primary', True)

        # B5-1：面板头就是 `CardHead` 的 flat 形态（标题 + 副信息同行），
        # 不再自己拼一份 QLabel + QHBoxLayout。B3c 建 CardHead 时只有一个真实
        # 用户（MatchHead），形状是按"标题压副信息"定的；面板头只有 30px，
        # 塞不下两层 —— 所以给 CardHead 加了 `flat`，**没有**为了迁就它把面板头写歪。
        # 数字逐项对齐改造前：高 30 / dense 26、边距 16-0-12-0、间距 8、标题 14 bold。
        self.__header = CardHead(
            self, flat=True, margins=(16, 0, 12, 0), spacing=8,
            height=26 if dense else 30)
        self.__header.setObjectName('panelHeader')
        # 不再打 `panelHeader` 属性：那条 qss（`border-bottom: 1px`）在改造前
        # **从来没画出来过**（纯 QWidget 不画样式表边框），换成 QFrame 之后它开始
        # 生效，结果面板头里的分隔线和右侧页签整体下移 1px。设计稿
        # `.card.flat > .card-head` 本来也没有这条线，所以直接不打这个属性。

        self.__titleLabel = self.__header.titleLabel
        self.__titleLabel.setObjectName('panelTitle')
        self.__titleLabel.setStyleSheet(font(14, bold=True))
        self.__header.setTitle(title)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)

        self.__layout = QVBoxLayout(self)
        self.__layout.setContentsMargins(1, 0, 1, 1)
        self.__layout.setSpacing(0)
        self.__layout.addWidget(self.__header)
        self.__layout.addLayout(self.body, 1)

    def addAction(self, widget: QWidget) -> QWidget:
        """往标题行右侧塞控件（筛选、页码、刷新…）"""
        self.__header.addAction(widget)
        return widget

    def addActionSpacing(self, px: int = 6):
        self.__header.addActionSpacing(px)

    def setTitle(self, text: str):
        self.__titleLabel.setText(text)
        self.setAccessibleName(f'{self.__code} {text}'.strip() if self.__code
                               else text)

    def setCode(self, code: str):
        """只改编号的去处（属性 + accessibleName），不产生可见控件"""
        self.__code = code or ''
        self.setProperty('panelCode', self.__code)
        title = self.__titleLabel.text()
        self.setAccessibleName(f'{self.__code} {title}'.strip() if self.__code
                               else title)

    def header(self) -> CardHead:
        return self.__header
