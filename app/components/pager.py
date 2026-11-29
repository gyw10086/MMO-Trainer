# coding:utf-8
"""分页条

设计稿里出现在每个列表底部，形态统一：
    <  1 / 3  >            共 28 场 · 每页 10 条

只做纯前端翻页 —— 数据一次性拿回来（LCU 一次最多给几十场），
翻页不重新请求，这样切换页码不会有网络等待。

箭头为什么不是字符
------------------
原来左右箭头是 `QLabel('‹')` / `QLabel('›')`（U+2039 / U+203A）。这两个码位
在 qfluentwidgets 的字体链里没有字形，Qt 回退后渲染成两根竖线，界面上就是
`| 1 2 1 |`（用户截图里的就是这样）。现在改成 `ChevronButton`：QPainter 画
两段折线，2px 圆头，颜色在 paintEvent 里现取 `color()`，切主题跟着变。

高度契约
--------
整条固定 24px（qss 里 `#pager` 也是 24）。总览页的 `__fitRecordRows()` /
`__fitChampRows()` / `__fitActivityRows()` 都用 `pager.height()` 反推一屏能放
几行，改高度必须同步改那些函数。
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from app.common import theme
from app.common.design_tokens import color, font, mono
from app.components.glyph_button import ChevronButton

# 整条分页条的高度（含 1px 上边框）：
# 22 的可点区 + 上下各 1px 余量。不要再改大 —— 列表区按它反推行数
ROW_HEIGHT = 24

# 箭头热区：视觉箭头只有 2px 折线，18x18 的点击区在 1080p 上偏小，
# 22x22 刚好和列表行的行高对齐，又不会把分页条顶高
ARROW_SIZE = 22


class Pager(QWidget):
    """页码 + 总数 + 每页条数

    pageChanged 从 0 开始；外部只需接这个信号去重画列表。
    """

    pageChanged = pyqtSignal(int)

    def __init__(self, perPage: int = 4, unit: str = '场',
                 parent: QWidget = None):
        super().__init__(parent)
        self.setObjectName('pager')
        # 高度写死：调用方（总览三个列表）都靠 pager.height() 反推一屏行数
        self.setFixedHeight(ROW_HEIGHT)

        self.__perPage = max(1, perPage)
        self.__unit = unit
        self.__total = 0
        self.__page = 0

        self.__prev = ChevronButton('left', ARROW_SIZE, 2, self)
        self.__prev.setToolTip('上一页')
        self.__next = ChevronButton('right', ARROW_SIZE, 2, self)
        self.__next.setToolTip('下一页')

        self.__pageLabel = QLabel('1', self)
        self.__pageLabel.setObjectName('pagerCur')
        self.__pageLabel.setAlignment(Qt.AlignCenter)
        self.__pageLabel.setMinimumWidth(12)

        self.__slash = QLabel('/', self)
        self.__slash.setAlignment(Qt.AlignCenter)

        self.__pages = QLabel('1', self)
        self.__pages.setObjectName('pagerTotal')
        self.__pages.setAlignment(Qt.AlignCenter)
        self.__pages.setMinimumWidth(12)

        self.__summary = QLabel('', self)
        self.__summary.setObjectName('pagerSummary')

        # 颜色用 theme.styled 挂：拼在 qss 里的色值切主题不会自己更新
        theme.styled(
            self.__pageLabel,
            lambda: f"color: {color('text')}; " + mono(11, bold=True))
        theme.styled(
            self.__slash,
            lambda: f"color: {color('textMuted')}; " + mono(11))
        theme.styled(
            self.__pages,
            lambda: f"color: {color('textMuted')}; " + mono(11))
        theme.styled(
            self.__summary,
            lambda: f"color: {color('textMuted')}; " + font(11))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 8, 0)
        layout.setSpacing(2)
        layout.addWidget(self.__prev, 0, Qt.AlignVCenter)
        layout.addWidget(self.__pageLabel, 0, Qt.AlignVCenter)
        layout.addWidget(self.__slash, 0, Qt.AlignVCenter)
        layout.addWidget(self.__pages, 0, Qt.AlignVCenter)
        layout.addWidget(self.__next, 0, Qt.AlignVCenter)
        layout.addStretch(1)
        layout.addWidget(self.__summary, 0, Qt.AlignVCenter)

        self.__prev.clicked.connect(lambda: self.go(self.__page - 1))
        self.__next.clicked.connect(lambda: self.go(self.__page + 1))

        self.__refresh()

    # ---- 对外 ----
    def setTotal(self, total: int):
        self.__total = max(0, total)
        self.__page = 0
        self.__refresh()
        self.pageChanged.emit(0)

    def setPerPage(self, perPage: int):
        self.__perPage = max(1, perPage)
        self.__page = 0
        self.__refresh()

    def go(self, page: int):
        pages = self.__pageCount()
        page = max(0, min(page, pages - 1))
        if page == self.__page:
            return
        self.__page = page
        self.__refresh()
        self.pageChanged.emit(page)

    def setCompact(self, compact: bool):
        """窄窗口下把右侧统计藏掉，只留 页码 / 总页数"""
        self.__summary.setVisible(not compact)

    def currentPage(self) -> int:
        return self.__page

    def perPage(self) -> int:
        return self.__perPage

    def pageCount(self) -> int:
        return self.__pageCount()

    def summaryText(self) -> str:
        """右侧统计文案（「共 28 场 · 每页 10 条」）"""
        return self.__summary.text()

    def prevButton(self) -> ChevronButton:
        return self.__prev

    def nextButton(self) -> ChevronButton:
        return self.__next

    # ---- 内部 ----
    def __pageCount(self) -> int:
        return max(1, (self.__total + self.__perPage - 1) // self.__perPage)

    def __refresh(self):
        pages = self.__pageCount()
        self.__pageLabel.setText(str(self.__page + 1))
        self.__pages.setText(str(pages))
        self.__summary.setText(
            f'共 {self.__total} {self.__unit} · 每页 {self.__perPage} 条')

        # 箭头自己的颜色在 paintEvent 里现取，这里只切启用状态
        self.__prev.setEnabled(self.__page > 0)
        self.__next.setEnabled(self.__page < pages - 1)
