# coding:utf-8
"""加载 / 空 / 错误三态

原来每个页面各写一份：`InfoBar.error` 弹一次 + 一个空白区域，
样式和文案都不统一，用户也分不清「没数据」和「加载失败」。

三个都在同一份 `components.qss` 里定义外观，尺寸由调用方给。

关于 `expanding`
----------------
原来这三个是「按内容定高 + 最小高」的：`setMinimumHeight(height)` 之后交给
父布局当普通控件摆放。放在面板列表区里就会出事 —— 面板被拉伸时，它们不跟着
长高，空态文字挤在面板顶部，下面留一大片空白（[03] 好友动态 / [04] 我的战绩
空数据时就是这样塌下去的）。

`expanding=True`（默认）把它们改成 `Expanding / Expanding`：父布局把多余高度
分给它们时它们会长高，内部的上下两根弹簧负责把文字按在正中间。调用方只要
`layout.addWidget(state, 1)` 就能得到一个「始终和面板同高、内容居中」的占位。
"""

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (QHBoxLayout, QLabel, QLayout, QPushButton,
                             QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

from app.common.design_tokens import color, font, mono
from app.common import theme
from app.common.qfluentwidgets import IndeterminateProgressRing


#: 三档图标度量：`(边长, 圆角, 字号, 上下留白, 图标→标题, 标题→说明)`
#:
#:   正常（>= cut）  64 / 32 / 26 / 24 / 12 / 6
#:   紧凑（150~cut） 40 / 20 / 18 / 12 / 12 / 6
#:   极紧（< 150）   32 / 16 / 14 /  8 /  8 / 4
#:
#: 131 档验算：8×2 + 32 + 8 + 20 + 4 + 16 = 96 ≤ 131（普通）；
#: `ErrorState` 再加 4 + 24 的重试行 = 124 ≤ 131。
TIER_NORMAL, TIER_COMPACT, TIER_TIGHT = 0, 1, 2

_GLYPH_METRICS = {
    TIER_NORMAL: (64, 32, 26, 24, 12, 6),
    TIER_COMPACT: (40, 20, 18, 12, 12, 6),
    TIER_TIGHT: (32, 16, 14, 8, 8, 4),
}


def _glyphCSS(tier: int) -> str:
    _size, radius, px, _margin, _gap, _spacing = _GLYPH_METRICS[tier]

    return (f"color: {color('textMuted')}; background: {color('bgCard')};"
            f" border: 1px solid {color('line')}; border-radius: {radius}px; "
            + mono(px))


class _StateBase(QWidget):
    """空态 / 加载 / 失败的公共骨架

    规范 `UI重设计规范.md:644`「图标 64px 圆形」—— 三个状态必须长同一套：
    64 圆图标 + 15px 标题 + 12px 说明，图标→标题 12、标题→说明 6。
    图标是可选的（加载态用转圈，不需要 glyph）。
    """

    def __init__(self, title: str, hint: str = '', height: int = 120,
                 parent: QWidget = None, expanding: bool = True,
                 glyph: str = ''):
        super().__init__(parent)
        self.setObjectName('stateBase')

        # height 只是「至少这么高」；传 0 表示完全交给父布局
        self.setMinimumHeight(max(0, int(height)))

        # Expanding：面板被拉伸时跟着长高，内部弹簧把文字钉在正中
        if expanding:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        else:
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 24, 16, 24)
        self._layout.setSpacing(6)  # 标题→说明，`_applyTier` 会按档改
        # 布局不要把自己的最小高反推给控件：两档缩放的判据是「父级给了我多高」，
        # 而 64 档的最小高（ErrorState 实测 191，含重试按钮）**永远 ≥170** ——
        # 让布局把最小高焊死在控件上，就成了死锁：想变矮才能进 40 档，可 64 档
        # 又不许变矮。放开约束后 131 能真的落到 131，resizeEvent 才能选中 40 档。
        self._layout.setSizeConstraint(QLayout.SetNoConstraint)
        self._layout.addStretch(1)

        self._glyph = QLabel(glyph, self)
        self._glyph.setObjectName('stateGlyph')
        self._glyph.setAlignment(Qt.AlignCenter)
        _defaultSize = _GLYPH_METRICS[TIER_NORMAL][0]
        self._glyph.setFixedSize(_defaultSize, _defaultSize)
        self._glyph.setVisible(bool(glyph))
        # ⚠ 闭包里不能引用 self：`theme.styled` 用弱引用的键存 provider，
        # provider 强引用控件的话控件永远回收不掉（theme.py:182）。所以只闭
        # 一个普通 dict，模式变了直接改 dict 再重设样式。
        #: 首次 resize 时按「正常档的内容最小高」定切换点（见 `_glyphCut`）
        self._glyphCut = None
        self._glyphMode = {'tier': TIER_NORMAL}
        theme.styled(self._glyph,
                     lambda mode=self._glyphMode: _glyphCSS(mode['tier']))

        self._glyphSpacer = QSpacerItem(0, 6, QSizePolicy.Minimum,
                                       QSizePolicy.Fixed)

        if glyph:
            self._layout.addWidget(self._glyph, 0, Qt.AlignHCenter)
            # 图标→标题的间距：layout spacing 之外补的那一段（12 − 6 = 6）
            self._layout.addItem(self._glyphSpacer)

        self._title = QLabel(title, self)
        self._title.setObjectName('stateTitle')
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setWordWrap(True)

        self._hint = QLabel(hint, self)
        self._hint.setObjectName('stateHint')
        self._hint.setAlignment(Qt.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.setVisible(bool(hint))

        self._layout.addWidget(self._title)
        self._layout.addWidget(self._hint)
        self._layout.addStretch(1)

    #: 图标从 64 缩到 40 的分界高度。
    #:
    #: 1280×720 是文档里的最小档、也是最常见的笔记本尺寸：那一档状态区只有
    #: 131px，放不下「24×2 留白 + 64 圆 + 12 + 标题 20 + 6 + 说明 16 = 166」。
    #: 第一版的做法是「矮了就隐藏图标」，被否掉 —— 那等于「常见分辨率下空态
    #: 退化成一段居中的文字」，而 64 圆本来就是空态的核心。改成**两档缩放**：
    #:
    #:   ≥ 170 → 64 圆 / 圆角 32 / 字号 26 / 上下留白 24
    #:   < 170 → 40 圆 / 圆角 20 / 字号 18 / 上下留白 12
    #:
    #: 131 档验算：131 − 12×2 = 107 ≥ 40 + 12 + 20 + 6 + 16 = 94 ✓
    GLYPH_MIN_HEIGHT = 170
    #: 低于这个高度进「极紧」档（32 图标 / 8 留白 / 8 与 4 的间距）
    GLYPH_TIGHT_HEIGHT = 150

    def resizeEvent(self, event):
        super().resizeEvent(event)

        # 切换点 = max(设计下限 170, **正常档的内容最小高**)。
        #
        # 只用 170 会漏：`ErrorState` 正常档要 191（多一行重试按钮），
        # 于是 170~190 这段会「按正常档排、但内容放不下」→ 静默裁掉 6~21px。
        #
        # ⚠ 量之前必须先回到正常档：如果首次 resize 时控件已经是紧凑档，
        # `minimumSize()` 量到的是紧凑档的值，`_glyphCut` 就变成"取决于第一次
        # resize 多高"的顺序依赖。先 `_applyTier(TIER_NORMAL)` 再量。
        if self._glyphCut is None:
            self._applyTier(TIER_NORMAL)
            self._glyphCut = max(self.GLYPH_MIN_HEIGHT,
                                 self._layout.minimumSize().height())

        self._applyTier(self._tierFor(self.height()))

    def _tierFor(self, height: int) -> int:
        """高度 → 档位（三档；阈值都是实测出来的，见 `_GLYPH_METRICS`）"""
        if height < self.GLYPH_TIGHT_HEIGHT:
            return TIER_TIGHT

        return TIER_COMPACT if height < self._glyphCut else TIER_NORMAL

    def _applyTier(self, tier: int):
        """矮条把图标缩小，不隐藏（720 / 900 都要有图标，只是更小）"""
        if not self._glyph.text():
            tier = self._glyphMode['tier']

        if tier == self._glyphMode['tier']:
            return

        self._glyphMode['tier'] = tier
        size, _radius, _px, margin, gap, spacing = _GLYPH_METRICS[tier]
        self._glyph.setFixedSize(size, size)
        self._layout.setContentsMargins(16, margin, 16, margin)
        self._layout.setSpacing(spacing)
        # 图标→标题 = 图标下方的 spacer + layout spacing
        self._glyphSpacer.changeSize(0, max(0, gap - spacing))
        # 直接落一次样式；注册过的 provider 读的是同一个 dict，切主题后一致
        self._glyph.setStyleSheet(_glyphCSS(tier))

    def setText(self, title: str, hint: str = ''):
        self._title.setText(title)
        self._hint.setText(hint)
        self._hint.setVisible(bool(hint))

    def title(self) -> str:
        """当前主文案（测试与「空态文案统一」用得上）"""
        return self._title.text()

    def hint(self) -> str:
        return self._hint.text()


class EmptyState(_StateBase):
    """没有数据。跟「加载失败」区分开：这里没有重试按钮，因为重试也没用"""

    def __init__(self, title: str = '还没有数据', hint: str = '',
                 height: int = 120, parent: QWidget = None,
                 expanding: bool = True):
        # 通用的"没有数据"，不专指某一页（B5-4b 之前这里没给 glyph，
        # 那 64 圆一直是「建了但不显示」的空控件，测试却在断言它的尺寸）。
        #
        # 用 **U+00D8 `Ø`** 而不是数学符号 U+2205 `∅`：两者字形一样，
        # 但 U+2205 在 YaHei 下按"小符号"排版，26px 只画出 14px 的细圈，
        # 和 `!`（21px 满格）视觉重量差一倍（四字符对比图见
        # `design/_qa/_glyph/chars.png`）。当然也不是豆腐块。
        super().__init__(title, hint, height, parent, expanding, glyph='Ø')
        self.setObjectName('emptyState')


class LoadingState(_StateBase):
    """正在加载：转圈 + 一行说明"""

    def __init__(self, title: str = '正在加载…', hint: str = '',
                 height: int = 120, parent: QWidget = None,
                 expanding: bool = True):
        super().__init__('', hint, height, parent, expanding)
        self.setObjectName('loadingState')
        self._title.hide()

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        ring = IndeterminateProgressRing(self)
        ring.setFixedSize(24, 24)
        row.addWidget(ring)
        row.addStretch(1)
        # 放在标题原来的位置，转圈在上、说明在下
        self._layout.insertLayout(1, row)

        self.__label = QLabel(title, self)
        self.__label.setObjectName('stateTitle')
        self.__label.setAlignment(Qt.AlignCenter)
        self._layout.insertWidget(2, self.__label)
        self.setLoadingText(title)

    def setText(self, title: str, hint: str = ''):
        """主文案写可见的那一个（`_title` 是隐藏占位，改它看不到）"""
        super().setText(title, hint)
        self.setLoadingText(title)

    def setLoadingText(self, title: str):
        """主文案（`_title` 是隐藏的占位，真正的字在转圈下面那个 label 上）"""
        self.__label.setText(title)

    def title(self) -> str:
        return self.__label.text()


class ErrorState(_StateBase):
    """加载失败：给一句人话 + 一个重试按钮

    LCU 的报错原文（英文栈信息）对用户没有意义，原文记日志就够了。
    """

    retry = pyqtSignal()

    def __init__(self, title: str = '读取失败',
                 hint: str = '客户端可能没响应，稍后重试',
                 height: int = 120, parent: QWidget = None,
                 expanding: bool = True):
        # `!` 一眼是"出错了"；加载态**不给** glyph —— 它已经有 24px 转圈环，
        # 再加一个圆就是两个图标打架
        super().__init__('', hint, height, parent, expanding, glyph='!')
        self.setObjectName('errorState')
        self._title.hide()

        self.__label = QLabel(title, self)
        self.__label.setObjectName('stateTitle')
        self.__label.setAlignment(Qt.AlignCenter)
        # 用**说明行的下标**定位，不能写死 1：有 glyph 时 layout 是
        # [弹簧, 图标, 6px, 隐藏标题, 说明, 弹簧]，插在 1 会跑到图标上面
        hintIndex = self._layout.indexOf(self._hint)
        self._layout.insertWidget(hintIndex, self.__label)

        self.__button = QPushButton('重试', self)
        self.__button.setObjectName('stateRetry')
        self.__button.setFixedSize(64, 24)
        self.__button.setCursor(Qt.PointingHandCursor)
        self.__button.setStyleSheet(
            f"QPushButton {{ color: {color('text')}; background: transparent;"
            f"  border: 1px solid {color('lineStrong')}; {font(10)} }}"
            f"QPushButton:hover {{ color: {color('brand')};"
            f"  border-color: {color('brand')}; }}")

        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        row.addStretch(1)
        row.addWidget(self.__button)
        row.addStretch(1)
        self._layout.insertLayout(self._layout.indexOf(self._hint) + 1, row)

        self.__button.clicked.connect(self.retry)

    def setText(self, title: str, hint: str = ''):
        super().setText(title, hint)
        self.__label.setText(title)

    def title(self) -> str:
        return self.__label.text()

    def retryButton(self) -> QPushButton:
        return self.__button
