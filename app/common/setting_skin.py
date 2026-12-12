"""设置页控件外观（对齐设计稿 S4）

qfluentwidgets 的设置卡是 Win11 风格：每行一张独立圆角卡、5% 白底、
70/50 高、胶囊开关。设计稿要的是「一块面板里的分隔行」：

    ┌───────────────────────────────┐
    │ 功能                          │  30px 组头，10px 等宽，底部 1px 线
    ├───────────────────────────────┤
    │  LCU 接口并发数         开 ●  │  50px 行，行间 1px 线
    ├───────────────────────────────┤
    │  默认对局数量           20    │
    └───────────────────────────────┘

**组头不再带 `[01]` 编号**（B2）：和面板编号一样，是方角时代的排版参考，
不是给用户看的信息。`setSerial()` 接口保留（10 个调用点不动），
值只留在 `serial` 属性上。

绘制入口都在库的 paintEvent 里，qss 改不到，所以在这里整体替换：

1. `SettingCard.paintEvent`   —— 底色改 bg1、去圆角、底部 1px 分隔线
2. `SettingCardGroup`         —— 组头压到 30px 并带编号、卡片区加 1px 外框、
                                 卡片间距 2 → 0
3. `Indicator` / `SwitchButton` —— 34×18 方角开关，滑块 12×12

只在 `skin.install()` 里调用一次。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap

from app.common import theme

from app.common.design_tokens import RADIUS, color

# 组头高度与卡片行高（B5-5 规范 :709-717）
#   组头 headline 15 semibold，行高 56（原来是 30 / 50）
HEAD_H = 32
ROW_H = 56

# 行内左右内边距 / 图标 / 图标与文字间距
PAD = 16
ICON = 28
ICON_GAP = 12

# 开关尺寸（iOS 胶囊 40×24，radiusFull；去掉「开/关」文字）
SWITCH_W, SWITCH_H = 40, 24
KNOB = 20

# 执行按钮
BUTTON_H = 32

_installed = False


def cardTitleStyle() -> str:
    """卡片标题的唯一来源（B5-5）

    在这之前有**两处**在拼这条样式：这里（`theme.styled`）和
    `setting_interface.__refreshThemeStyles()`（`setStyleSheet('color: …')`）。
    后者每次切主题都会整段重铺、把 `font-size: 13px` 抹掉，于是设置页标题
    回落成库默认 14px，和其他功能页的 13px 对不上 —— 「写下来那天就没生效」
    的第二例。现在只留这一个 builder，谁要改标题都从这个函数取。
    """
    return (f'color: {color("text")}; font-size: 13px; font-weight: 600;'
            f' background: transparent;')


def _installCard() -> None:
    from qfluentwidgets.components.settings.setting_card import SettingCard

    def paintEvent(self, e):
        """行只画一条分隔线 —— 底色由分组那张**合并卡**铺（规范 :709）"""
        painter = QPainter(self)
        painter.setPen(QPen(QColor(color('line')), 1))
        painter.drawLine(PAD, self.height() - 1, self.width() - PAD,
                         self.height() - 1)

    SettingCard.paintEvent = paintEvent

    # 行高：设计稿统一 50，原来是 70（有描述）/ 50
    originalInit = SettingCard.__init__

    def init(self, *args, **kwargs):
        originalInit(self, *args, **kwargs)
        self.setFixedHeight(ROW_H)

        # 规范 :711「行高 56；左 28px 图标；标题 bodyStrong、说明 callout」
        self.hBoxLayout.setContentsMargins(PAD, 0, PAD, 0)
        self.iconLabel.setFixedSize(ICON, ICON)
        gap = self.hBoxLayout.itemAt(1)

        if gap and gap.spacerItem():
            gap.spacerItem().changeSize(ICON_GAP, 0)

        # 标题 14 → 13，描述 11px 用次级灰（库里是 rgb(208,208,208)，偏白）。
        # 必须经 theme.styled 登记：颜色是拼进字符串的，只在构造时算一次的话，
        # 切到浅色后 50 个标题会全部留成深色主题的近白色，白底上看不见
        # `bodyStrong` = 13 semibold；说明 `callout`(12) + textTertiary
        theme.styled(self.titleLabel, cardTitleStyle)
        theme.styled(self.contentLabel, lambda: (
            f'color: {color("textTertiary")}; font-size: 12px;'
            f' background: transparent;'))

    SettingCard.__init__ = init


def _installGroup() -> None:
    from qfluentwidgets.components.settings.setting_card_group import (
        SettingCardGroup)

    originalInit = SettingCardGroup.__init__

    def __init__(self, title: str, parent=None):
        originalInit(self, title, parent)
        self.setProperty('title', title)
        self.setProperty('serial', '')

        # 卡片连成一片：库默认 spacing 2
        self.cardLayout.setSpacing(0)

        # 组头：30px，等宽小字
        self.titleLabel.setFixedHeight(HEAD_H)
        self.titleLabel.setContentsMargins(PAD, 0, PAD, 0)
        # 组头 headline 15 semibold（原来是 10px 等宽小字）
        theme.styled(self.titleLabel, lambda: (
            f'color: {color("text")}; font-size: 15px; font-weight: 600;'
            f' background: transparent;'))
        self.titleLabel.setText(title)

        # 原来标题下面有 12px 空隙，现在组头自己就是分隔，去掉
        spacer = self.vBoxLayout.itemAt(1)

        if spacer and spacer.spacerItem():
            self.vBoxLayout.removeItem(spacer)

    SettingCardGroup.__init__ = __init__

    def setTitle(self, title: str):
        """页面构造后再改标题（编号不再拼进可见文本）"""
        self.setProperty('title', title)
        self.titleLabel.setText(title)
        self.adjustSize()

    def setSerial(self, serial: str):
        """编号**不画**，只落在 `accessibleName` 里（规范 :709）

        读屏软件仍然能念出「01 禁选」，肉眼看到的只有「禁选」。
        """
        self.setProperty('serial', serial)
        self.titleLabel.setText(self.property('title') or self.titleLabel.text())
        self.setAccessibleName(f'{serial} {self.property("title") or ""}'.strip())
        self.titleLabel.setAccessibleName(self.accessibleName())

    SettingCardGroup.setTitle = setTitle
    SettingCardGroup.setSerial = setSerial

    def paintEvent(self, e):
        """整组 = **一张**合并圆角卡（bgCard + radiusLg），行间靠 separator"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(color('border')), 1))
        painter.setBrush(QColor(color('bgCard')))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1),
                                RADIUS['lg'], RADIUS['lg'])

        # 组头与第一行之间那条分隔线
        painter.setPen(QPen(QColor(color('line')), 1))
        painter.drawLine(PAD, HEAD_H - 1, self.width() - PAD, HEAD_H - 1)

    SettingCardGroup.paintEvent = paintEvent

    def adjustSize(self):
        h = self.cardLayout.heightForWidth(self.width()) + HEAD_H
        return self.resize(self.width(), h)

    SettingCardGroup.adjustSize = adjustSize


def _installSwitch() -> None:
    """iOS 胶囊开关：40×24、radiusFull、开 accent / 关 bgElevated、**无文字**

    规范 :713。原来画的是一圈方角描边 + 方角滑块（34×18），
    而且开关右边挂着「开 / 关」两个字 —— 状态靠文字说，正是要消灭的写法。
    """
    from qfluentwidgets.components.widgets.switch_button import (
        Indicator, SwitchButton)

    def indicatorInit(self, *args, **kwargs):
        originalInit(self, *args, **kwargs)
        self.setFixedSize(SWITCH_W, SWITCH_H)
        self._sliderX = 2 if not self.isChecked() else SWITCH_W - KNOB - 2
        self.slideAni.setEndValue(self._sliderX)

    originalInit = Indicator.__init__
    Indicator.__init__ = indicatorInit

    def toggleSlider(self):
        self.slideAni.setEndValue(SWITCH_W - KNOB - 2 if self.isChecked() else 2)
        self.slideAni.start()

    Indicator._toggleSlider = toggleSlider

    def paintIndicator(self, e):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        self._paintBackground(painter)
        self._paintKnob(painter)

    Indicator.paintEvent = paintIndicator

    def paintBackground(self, painter: QPainter):
        radius = SWITCH_H / 2

        if not self.isEnabled():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color('bgElevated')))
        elif self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color('accent')))
        elif self.isHover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color('borderStrong')))
        else:
            # 关：`bgInput` 在浅色下是 #FFFFFF（白卡上根本看不见），
            # 所以这一档用 bgElevated —— 深浅两套都有对比
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color('bgElevated')))

        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1),
                                radius, radius)

    Indicator._paintBackground = paintBackground

    def paintKnob(self, painter: QPainter):
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#FFFFFF'))
        painter.drawRoundedRect(int(self.sliderX), (SWITCH_H - KNOB) // 2,
                                KNOB, KNOB, KNOB / 2, KNOB / 2)

    Indicator._paintKnob = paintKnob

    originalSwitchInit = SwitchButton._SwitchButton__initWidget

    def switchInit(self):
        originalSwitchInit(self)
        self.setFixedHeight(SWITCH_H)
        self.hBox.setContentsMargins(0, 0, 0, 0)
        self.hBox.setSpacing(0)
        # 规范 :713：去掉「开 / 关」文字，只留颜色 + 位置表达状态。
        # 库在 `setChecked()` 里会 `setText(self.onText/offText)`，所以只调
        # `setOnText('')` 不够 —— 有些实例走的是字段而不是方法，两个都清掉。
        self.setOnText('')
        self.setOffText('')

        for attr in ('onText', 'offText'):
            if hasattr(self, attr):
                setattr(self, attr, '')

        self.setText('')
        self.label.setVisible(False)
        self.label.setFixedWidth(0)

    SwitchButton._SwitchButton__initWidget = switchInit

    # `SwitchSettingCard` 这类是「先构造 SwitchButton、再把 onText/offText 传进去」
    # 的：只清 initWidget 里的字段会被随后的参数覆盖。`__init__` 是被
    # `overload` 装饰过的分发器，不能直接包（会丢重载），所以从 `setText`
    # 这一层堵死 —— 这个应用从不显示开关文字，任何一次 setText 都落空。
    originalSetText = SwitchButton.setText

    def setText(self, text=''):
        originalSetText(self, '')
        self.label.setVisible(False)

    SwitchButton.setText = setText


def _installExpandable() -> None:
    """可展开卡（代理 / 主题色 / 队列过滤这些）也要进同一块面板

    它们不是 SettingCard 子类——`ExpandSettingCard` 是 QScrollArea，
    里面套一张 `HeaderSettingCard`（这个才是 SettingCard 子类，但自己
    重写了 paintEvent 画 5% 白 + 圆角）。展开区 `#view` 同样是 5% 白。
    """
    from qfluentwidgets.components.settings.expand_setting_card import (
        ExpandBorderWidget, ExpandSettingCard, HeaderSettingCard)

    def headerPaint(self, e):
        # 底色由分组那张合并卡铺，这一行只画分隔线
        painter = QPainter(self)
        painter.setPen(QPen(QColor(color('line')), 1))
        painter.drawLine(PAD, self.height() - 1, self.width() - PAD,
                         self.height() - 1)

    HeaderSettingCard.paintEvent = headerPaint

    # 展开态的外框由分组统一画，这里不再叠一层圆角边
    def borderPaint(self, e):
        pass

    ExpandBorderWidget.paintEvent = borderPaint

    def expandInit(self, *args, **kwargs):
        originalInit(self, *args, **kwargs)

        # QScrollArea 的 viewport 会用 palette 的 Window 色铺满整块，
        # 把分组画在左边的 1px 外框盖掉 —— 关掉自动填充，让它透明
        self.viewport().setAutoFillBackground(False)
        self.setFrameShape(0)
        # 规范 :714：展开区底色**下沉一档**（bgWindow），内边距 16；
        # 里面的输入框 / 下拉 / 按钮统一 radiusMd
        self.setStyleSheet(
            f'ExpandSettingCard {{ background: transparent; border: none; }}'
            f'#scrollWidget {{ background: transparent; }}'
            f'#view {{ background: {color("bgWindow")}; border: none;'
            f' border-radius: 0px; padding: 16px; }}'
            f'QLabel {{ color: {color("text")}; font-size: 13px;'
            f' font-weight: 600; background: transparent; }}'
            f'QLabel#contentLabel {{ color: {color("textTertiary")};'
            f' font-size: 12px; font-weight: 400; }}'
            f'LineEdit, ComboBox, SpinBox, PushButton {{'
            f' border-radius: {RADIUS["md"]}px; }}')

    originalInit = ExpandSettingCard.__init__
    ExpandSettingCard.__init__ = expandInit


def _installIcon() -> None:
    """行首图标 28px、无方框、`textSecondary`；卡片开启时 `accent`（规范 :711）

    原来的做法是画一个 22×22 描边方框 + 16×16 图标 —— 方框是"方角时代"的
    装饰，规范里已经没有它；现在只留图标本体，颜色随开关状态走。
    """
    from qfluentwidgets.common.icon import drawIcon
    from qfluentwidgets.components.settings.setting_card import SettingIconWidget

    def paintEvent(self, e):
        painter = QPainter(self)
        parent = self.parent()

        if not self.isEnabled():
            painter.setOpacity(0.36)

        checked = bool(getattr(parent, 'isChecked', lambda: False)())
        tone = color('accent') if checked else color('textSecondary')

        painter.setRenderHints(QPainter.Antialiasing
                               | QPainter.SmoothPixmapTransform)

        # 先画到透明底、再用 SourceIn 染色：图标是白色 SVG，
        # 直接给 `color=` 属性不保证每个 FluentIcon 都吃
        size = min(self.width(), self.height())
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)

        one = QPainter(pixmap)
        drawIcon(self._icon, one, pixmap.rect().adjusted(2, 2, -2, -2))
        one.end()

        two = QPainter(pixmap)
        two.setCompositionMode(QPainter.CompositionMode_SourceIn)
        two.fillRect(pixmap.rect(), QColor(tone))
        two.end()

        painter.drawPixmap(
            (self.width() - size) // 2, (self.height() - size) // 2, pixmap)

    SettingIconWidget.paintEvent = paintEvent


def _installButtons() -> None:
    """设置卡右侧按钮：把库里 36px 的左右内边距收窄到 12px

    库给 `QPushButton` 的默认样式是 `padding: 5px 36px`，而设置页为了对齐
    把按钮统一钉成 100px 宽：内容区只剩 100 - 72 - 2 = 26px，四个汉字
    （「立即检查」「选择文件」）只能画出中间两个 —— 用户看到的是「即检」
    「择文」，会以为按钮本身坏了。

    按钮里的文案最长也就五六个字，12px 足够，内容区能回到 74px。
    只改 `PushSettingCard` 自己的按钮，不碰库里其他 QPushButton（那些
    36px 是有意留白的）。
    """
    from qfluentwidgets.components.settings.setting_card import PushSettingCard

    originalInit = PushSettingCard.__init__

    def __init__(self, *args, **kwargs):
        originalInit(self, *args, **kwargs)
        # 规范 :715：执行按钮高 32、radiusMd。库里默认 `padding: 5px 36px`，
        # 会把「立即检查」这种四字文案挤成「即检」
        self.button.setFixedHeight(BUTTON_H)
        self.button.setStyleSheet(
            f'padding-left: 12px; padding-right: 12px;'
            f' border-radius: {RADIUS["md"]}px;')

    PushSettingCard.__init__ = __init__


def install() -> None:
    """进程级安装，创建设置页之前调用一次"""
    global _installed

    if _installed:
        return

    _installCard()
    _installGroup()
    _installExpandable()
    _installIcon()
    _installSwitch()
    _installButtons()
    _installed = True
