# coding:utf-8
"""卡头：可拖动标题栏（真合并）+ 内容卡头（只并真同构的那一个）

## 这批只并"逐字相同"的东西

5 个卡头分成两类，重复量完全不同：

**可拖动标题栏 —— 逐字相同的两份，合成一个**

    match_detail_dialog._TitleBar     空 QWidget 当拖动把手，内容宿主自己塞
    dialogs/base._DragBar             同上

两个类的 `mousePressEvent` / `mouseMoveEvent` / `mouseReleaseEvent` 一模一样，
唯一差别是 `_TitleBar` 多一句 `setAttribute(WA_StyledBackground, True)`
（QWidget 子类默认不画 qss 的 background / border，不加这条标题栏的分隔线
永远不显示）。所以收成 `DragTitleBar` 的一个布尔参数，不是两个类。

顺带把**两份逐字相同的 `_CloseButton`** 也收成 `IconCloseButton`——这次
`grep -rn "class _CloseButton"` 才是真找到的重复，不在原计划里。

**内容卡头 —— 不是同一个东西，只并同构的那一个**

    match_detail_view.MatchHead    结果方块 + 标题 + 副信息行 + 右侧操作位
    opgg_build.ChampionTitleBar    图标 + 名字/分路 + 三列数据 + 段位标
    opgg_tier.ListTitleBar         7 列表头 + 排序按钮

`CardHead` 只做"标题 + 可选副信息行 + 右侧操作位"这一个形态，`MatchHead`
正好就是它 + 一块结果方块，所以能干净地继承。

另外两个**没有**硬塞进来，理由不是"懒得做"，是形态不同：

* `ChampionTitleBar` 的基类是 `ColorAnimationFrame`（鼠标悬停整条渐变变色）。
  要继承 `CardHead`（QFrame）就得改基类，或者让 `CardHead` 也变成
  带动效的帧 —— 前者等于让它丢掉 hover 动效，后者等于给所有卡头凭空加动效。
  两条都会改外观。
* `ListTitleBar` 没有标题、没有副信息、没有操作位，它是**表格列头**
  （7 个定宽列 + 3 个排序按钮 + 选中态）。塞进 `CardHead` 会让 4 个槽位
  全空着，得到一个比现在更难读的空壳。

这跟"条形 3→1 降级"是同一条判断：没有共同实现的类硬并，只会造出
`if kind == ...` 或者一堆用不到的槽位。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono


class IconCloseButton(QLabel):
    """✕ 关闭按钮（22×22，hover 变红底红字）

    改造前 `dialogs/base.py` 和 `match_detail_dialog.py` 各有一份逐字相同的
    `_CloseButton`，这里收成一份。点自己所在窗口的关闭，不认具体窗口类型。
    """

    def __init__(self, parent=None, tooltip: str = '关闭 (Esc)'):
        super().__init__('✕', parent)

        self.setFixedSize(22, 22)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)

        # 必须在这里取色：写成类属性会在 import 时算一次，
        # 那一刻主题还没落定，颜色会冻在错误的主题上
        self.__idle = "color: %s; %s border: 1px solid transparent;" % (
            color('textSub'), font(11))
        self.__hover = ("color: %s; %s border: 1px solid %s66; background: %s14;" % (
            color('red'), font(11), color('red'), color('red')))

        self.setStyleSheet(self.__idle)

    def enterEvent(self, e):
        self.setStyleSheet(self.__hover)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.setStyleSheet(self.__idle)
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.parent():
            self.parent().window().close()

        super().mouseReleaseEvent(e)


class DragTitleBar(QWidget):
    """标题行，兼做拖动把手

    `dialog` 是真正被移动的窗口（一般传 `self`）。子控件不拦鼠标事件，
    所以在标题上按住拖就是拖整个窗口 —— 和改造前一致。

    两种用法：

    * 只当把手：构造时不传 `title/subtitle/closable`，宿主自己 `setLayout()`
      往里塞（`MatchDetailDialog` 要多一组「上一场 / 下一场」，就是这种）
    * 自带标题 + 关闭：传 `title` / `subtitle` / `closable`，内部按
      `[标题][副标题][弹簧][操作位][关闭]` 排好（`ModalShell` 用这种）

    `styledBackground` 打开 `WA_StyledBackground`。QWidget 子类默认不画 qss 的
    background / border —— 标题栏那条分隔线要用它才显示，别默认打开：
    没有对应 qss 规则的场景多一次绘制没有收益，还可能与宿主样式互相干扰。
    """

    def __init__(self, dialog: QWidget, parent=None, *,
                 styledBackground: bool = False,
                 title: str = '', subtitle: str = '', closable: bool = False,
                 margins=(12, 0, 8, 0), spacing: int = 8, height: int = 0,
                 closeParent: QWidget = None):
        super().__init__(parent)

        self.__dialog = dialog
        self.__dragFrom = None

        if styledBackground:
            self.setAttribute(Qt.WA_StyledBackground, True)

        if height:
            self.setFixedHeight(height)

        # 标题 / 副标题 / 关闭三者都没要，就留空给宿主自己排
        if not (title or subtitle or closable):
            return

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(*margins)
        self.hBoxLayout.setSpacing(spacing)

        self.titleLabel = QLabel(title, self)
        # 不写 color 会落到 Qt 默认调色板（浅色），在深底上等于隐形
        self.titleLabel.setStyleSheet(
            "color: %s; %s" % (color('text'), font(13, bold=True)))
        # 标题空着也保留：隐藏会改变标题行的 sizeHint（高度少掉那一行字号），
        # 改造前的实现也是一直显示一个空 label

        self.subtitleLabel = QLabel(subtitle, self)
        self.subtitleLabel.setStyleSheet(
            "color: %s; %s" % (color('textMuted'), mono(10)))
        self.subtitleLabel.setVisible(bool(subtitle))

        # 宿主的中段按钮插这里（弹簧之后、关闭按钮之前）
        self.actionLayout = QHBoxLayout()
        self.actionLayout.setContentsMargins(0, 0, 0, 0)
        self.actionLayout.setSpacing(8)

        self.hBoxLayout.addWidget(self.titleLabel)
        self.hBoxLayout.addWidget(self.subtitleLabel)
        self.hBoxLayout.addStretch(1)
        self.hBoxLayout.addLayout(self.actionLayout)

        self.closeButton = None

        if closable:
            self.closeButton = IconCloseButton(closeParent or parent)
            self.hBoxLayout.addWidget(self.closeButton)

    # ------------------------------------------------------------------ 拖动
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.__dragFrom = e.globalPos() - self.__dialog.frameGeometry().topLeft()

        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.__dragFrom is not None and e.buttons() & Qt.LeftButton:
            self.__dialog.move(e.globalPos() - self.__dragFrom)

        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self.__dragFrom = None
        super().mouseReleaseEvent(e)


class CardHead(QFrame):
    """内容卡头：左侧引导位 + 标题 / 副信息 + 右侧操作位

    两种形态，**副信息的位置不同**（`flat` 参数）：

        flat=False（detail，默认 —— 对局详情那种高标题条）
            [leading]      [标题]                  [action 1][action 2]
                           [副信息 1][副信息 2] ...

        flat=True（总览 / 生涯那种 30px 面板头）
            [leading]      [标题][副信息 1][副信息 2]   ...   [action]

    B5-1 加 `flat` 的唯一原因：总览的 5 个面板头只有 30px 高，塞不下"标题一行 +
    副信息一行"两层；而设计稿 `.card.flat > .card-head` 本来就是单行
    （`<span class="card-title">好友动态</span><span class="card-sub">4 人</span>`）。
    两种形态共用同一个 `subtitleLayout` / `actionLayout`，调用方写法不变。

    调用顺序：先 `__init__`，再 `addLeading(widget)` 插左侧图形 / 方块，
    再往 `subtitleLayout` / `actionLayout` 里加东西。`titleLabel` 由基类提供。
    """

    def __init__(self, parent=None, *, margins=(14, 10, 14, 10), spacing=14,
                 flat: bool = False, height: int = 0):
        super().__init__(parent)

        #: True = 副信息与标题同行（面板头）；False = 副信息另起一行（详情头）
        self.flat = bool(flat)

        if height:
            self.setFixedHeight(height)

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(*margins)
        self.hBoxLayout.setSpacing(spacing)

        self.titleLabel = QLabel('', self)

        self.subtitleLayout = QHBoxLayout()
        self.subtitleLayout.setContentsMargins(0, 0, 0, 0)
        self.subtitleLayout.setSpacing(8)

        self.actionLayout = QHBoxLayout()
        self.actionLayout.setContentsMargins(0, 0, 0, 0)
        self.actionLayout.setSpacing(8)

        if self.flat:
            # flat 形态：标题 + 弹簧 +（操作控件直接挂在外层布局上）。
            # 为什么操作件不进 `actionLayout`：多套一层 QHBoxLayout 会让里面的
            # 控件在竖向按"这层布局的高度"居中，而不是按 header 的 30px 居中，
            # 实测页签下移 1px。面板头必须和改造前逐像素一致，所以直接挂外层。
            # 副信息行同理：`addSubtitle()` 用到时才插进去，空布局会占掉一格 spacing。
            self.titleLayout = None
            self.hBoxLayout.addWidget(self.titleLabel)
        else:
            self.titleLayout = QVBoxLayout()
            self.titleLayout.setContentsMargins(0, 0, 0, 0)
            self.titleLayout.setSpacing(4)
            self.titleLayout.addWidget(self.titleLabel)
            self.titleLayout.addLayout(self.subtitleLayout)
            self.hBoxLayout.addLayout(self.titleLayout)

        self.hBoxLayout.addStretch(1)
        self.hBoxLayout.addLayout(self.actionLayout)

    def addAction(self, widget: QWidget):
        """往右侧操作区加控件；flat 形态直接挂外层布局（见 __init__ 的说明）"""
        if self.flat:
            self.hBoxLayout.addWidget(widget, 0, Qt.AlignVCenter)
        else:
            self.actionLayout.addWidget(widget, 0, Qt.AlignVCenter)

        return widget

    def addActionSpacing(self, px: int = 6):
        if self.flat:
            self.hBoxLayout.addSpacing(px)
        else:
            self.actionLayout.addSpacing(px)

    def addSubtitle(self, widget: QWidget):
        """往副信息行加控件（flat 形态下与标题同行；detail 形态下另起一行）"""
        if self.flat and self.subtitleLayout.parent() is None                 and self.subtitleLayout.count() == 0:
            self.hBoxLayout.insertLayout(1, self.subtitleLayout)

        self.subtitleLayout.addWidget(widget)

    def addLeading(self, widget: QWidget):
        """插到最前面（结果方块 / 头像这类引导位）"""
        self.hBoxLayout.insertWidget(0, widget)

    def setTitle(self, text: str):
        self.titleLabel.setText(text)
