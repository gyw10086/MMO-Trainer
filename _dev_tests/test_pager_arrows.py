# coding:utf-8
"""分页条：箭头必须是自绘折线，而且**颜色要对**

用户截图里左右翻页渲染成两根竖线 `| 1 2 1 |` —— 原因是
`QLabel('‹')` / `QLabel('›')`（U+2039 / U+203A）在 qfluentwidgets 的字体链里
没有字形，Qt 回退后画成竖线。

换成 QPainter 之后又踩了第二个坑：`QPen(QColor(self._tone()))` 里 `_tone()`
返回的是**令牌名**（`'textSub'` 这种），`QColor('textSub')` 不是合法颜色，Qt
按纯黑画 —— 深色主题下箭头直接看不见，而「控件类型对不对」「有没有 paintEvent」
这类断言全都照样通过。所以这个文件现在断言到**像素颜色**：

  1. 分页条里没有任何「字符箭头」，两个箭头都是自绘的 `ChevronButton`
  2. 笔画像素的最低亮度 > 80（**排除纯黑**），且
     常态 ≈ color('textSub') / 悬停 ≈ color('text') /
     禁用 ≈ color('textMuted') / 按下 ≈ color('brand')
  3. 排序图标同理（三条线，常态 textSub）
  4. 整条高度 24px 内容 + 1px 边框（总览页靠 pager.height() 反推行数）
  5. 对外 API 没变；五个使用点（总览 ×3、生涯 ×1）都是 24/25px + 自绘箭头

运行: python _dev_tests/test_pager_arrows.py
"""
import os
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PyQt5.QtGui import QColor, QMouseEvent, QPixmap  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

app = QApplication(sys.argv)

from app.common import theme  # noqa: E402
from app.common.qfluentwidgets import Theme, isDarkTheme, setTheme  # noqa: E402

# config 模块加载时会按用户存档重设主题，所以必须先导入再锁回深色
setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402
from app.common.design_tokens import color  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components import pager as pagerMod  # noqa: E402
from app.components.glyph_button import (ChevronButton,  # noqa: E402
                                         SortGlyphButton)
from app.components.pager import Pager  # noqa: E402
from app.view import career_interface as CI  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402

_failures = []
_widgets = []

# 字符箭头：这两个码位就是用户截图里那两根竖线的来源
GLYPHS = ('\u2039', '\u203a', '<', '>')


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


class _Signal:
    def connect(self, *args, **kwargs):
        pass

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, value=None):
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    def __init__(self, **values):
        self._values = values

    def __getattr__(self, name):
        item = _Item(self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        item.value = value


def pump(times=6):
    for _ in range(times):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)


def render(widget) -> dict:
    """把控件画到透明图上，返回 {(x, y): QColor}（只留不透明的像素）"""
    pixmap = QPixmap(widget.size())
    pixmap.fill(QColor(0, 0, 0, 0))
    widget.render(pixmap)
    image = pixmap.toImage()
    out = {}

    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)

            if pixel.alpha() >= 250:
                out[(x, y)] = pixel

    return out


def luminance(pixel) -> int:
    return (pixel.red() * 299 + pixel.green() * 587
            + pixel.blue() * 114) // 1000


def darkest(widget):
    """笔画里最「实」的那一个像素

    抗锯齿会把线条边缘和底色混成一片，取亮度最低的那个就是笔芯 —— 那里
    是 100% 覆盖的笔色。
    """
    pixels = render(widget)

    if not pixels:
        return None

    return min(pixels.values(), key=luminance)


def matchCount(widget, token: str, tolerance: int = 10) -> int:
    """和设计令牌同色（各通道 ±tolerance）的像素数量"""
    expected = QColor(color(token))
    count = 0

    for pixel in render(widget).values():
        if (abs(pixel.red() - expected.red()) <= tolerance
                and abs(pixel.green() - expected.green()) <= tolerance
                and abs(pixel.blue() - expected.blue()) <= tolerance):
            count += 1

    return count


def closeEnough(pixel, token: str, tolerance: int = 12) -> bool:
    expected = QColor(color(token))

    return (pixel is not None
            and abs(pixel.red() - expected.red()) <= tolerance
            and abs(pixel.green() - expected.green()) <= tolerance
            and abs(pixel.blue() - expected.blue()) <= tolerance)


# 深色主题下笔画的最低亮度（纯黑是 0，最暗的 textMuted 是 146，留足余量）
DARK_MIN_LUMINANCE = 80


def notBlack(pixel, dark=None) -> bool:
    """「这个像素不是纯黑」——`QColor('令牌名')` 那个 bug 的表现就是纯黑

    阈值必须跟主题走：深色主题的笔色都偏亮（textSub 亮度 161、text 235），
    用「亮度 > 80」判黑没问题；但浅色主题的 `text` 是 #12151A（亮度 20），
    同一条断言会把**正确**的笔画判成黑色。所以深色走亮度下限，浅色只排除
    R=G=B=0 —— 「不是纯黑」这条保证本身不变，只是换了个判据。

    `dark` 显式传进来是为了能单独测两条分支（见下面的判据自检）。
    """
    if pixel is None:
        return False

    dark = isDarkTheme() if dark is None else bool(dark)

    if dark:
        return luminance(pixel) > DARK_MIN_LUMINANCE

    return (pixel.red() + pixel.green() + pixel.blue()) > 0


def toneNameWhenHovered(button):
    button.enterEvent(QEvent(QEvent.Enter))
    name = button.toneName()
    button.leaveEvent(QEvent(QEvent.Leave))
    return name


def toneNameWhenPressed(button):
    """模拟按下。用 leaveEvent 收尾：它会把 hover / pressed 一起复位，
    不会像 mouseRelease 那样顺手 emit 一次 clicked 把页码翻掉"""
    button.enterEvent(QEvent(QEvent.Enter))
    event = QMouseEvent(QEvent.MouseButtonPress, QPointF(8, 8),
                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    button.mousePressEvent(event)
    name = button.toneName()
    button.leaveEvent(QEvent(QEvent.Leave))
    return name


print('箭头控件类型')
pager = Pager(4, '场')
_widgets.append(pager)
pager.resize(360, pagerMod.ROW_HEIGHT)
pager.show()
pump()

prevButton = pager.prevButton()
nextButton = pager.nextButton()
check('左箭头是 ChevronButton', isinstance(prevButton, ChevronButton),
      type(prevButton).__name__)
check('右箭头是 ChevronButton', isinstance(nextButton, ChevronButton),
      type(nextButton).__name__)
check('左箭头方向 left', prevButton.direction() == 'left',
      prevButton.direction())
check('右箭头方向 right', nextButton.direction() == 'right',
      nextButton.direction())

labels = pager.findChildren(QLabel)
texts = [label.text() for label in labels]
check('分页条里没有字符箭头',
      not any(text.strip() in GLYPHS for text in texts), texts)
check('分页条里没有 U+2039 / U+203A',
      not any('\u2039' in text or '\u203a' in text for text in texts), texts)
check('页码是「1」', '1' in texts, texts)
check('分隔符是「/」', '/' in texts, texts)

print('\n尺寸与 API')
# qss 里 `#pager{min-height:24px; max-height:24px; border-top:1px}`：
# 24 是内容高，1px 上边框加在外面，控件实际高 25px —— 和改动前实测一致
check(f'整条内容高 {pagerMod.ROW_HEIGHT}px（控件含边框 '
      f'{pagerMod.ROW_HEIGHT + 1}px）',
      pager.height() == pagerMod.ROW_HEIGHT + 1, pager.height())
check('箭头热区 22x22',
      (prevButton.width(), prevButton.height()) == (22, 22),
      (prevButton.width(), prevButton.height()))

pager.setTotal(0)
check('空列表至少 1 页', pager.pageCount() == 1, pager.pageCount())
pager.setTotal(9)
check('9 条 / 每页 4 = 3 页', pager.pageCount() == 3, pager.pageCount())
check('统计文案', pager.summaryText() == '共 9 场 · 每页 4 条',
      pager.summaryText())
pager.go(1)
check('翻到第 2 页', pager.currentPage() == 1, pager.currentPage())
pager.go(99)
check('越界钳到末页', pager.currentPage() == 2, pager.currentPage())
pager.go(-5)
check('负数钳到首页', pager.currentPage() == 0, pager.currentPage())
pager.setPerPage(2)
check('setPerPage 生效', pager.perPage() == 2, pager.perPage())
pager.setCompact(True)
check('setCompact 隐藏右侧统计',
      pager.findChild(QLabel, 'pagerSummary').isHidden())
pager.setCompact(False)
check('setCompact(False) 恢复显示',
      not pager.findChild(QLabel, 'pagerSummary').isHidden())

print('\n笔画颜色（像素级，排除纯黑）')

# 判据自检：这条断言是「排除纯黑」的关键，不能因为它自己写错而永远通过。
# 两条分支都单测一遍，这样以后有人把整个文件挪到浅色主题跑，也不会莫名其妙红。
check('纯黑在深色判据下被拒', notBlack(QColor(0, 0, 0), dark=True) is False)
check('纯黑在浅色判据下被拒', notBlack(QColor(0, 0, 0), dark=False) is False)
check('浅色的近黑正文 #12151A 是合法笔色',
      notBlack(QColor('#12151A'), dark=False) is True)
check('同样的近黑在深色下等于看不见，被拒',
      notBlack(QColor('#12151A'), dark=True) is False)
check('当前主题的 text 笔色合法',
      notBlack(QColor(color('text'))) is True, color('text'))
# 三个独立的按钮挂在同一个父控件上量，避免「控件自己是顶层窗口」时
# render() 先把整块底色刷成系统浅灰，把笔画混掉
host = QWidget()
hostLayout = QVBoxLayout(host)
hostLayout.setContentsMargins(0, 0, 0, 0)
host.resize(40, 120)
_widgets.append(host)

plain = ChevronButton('left', 22, 2, host)
plainDown = ChevronButton('right', 22, 2, host)
plainMini = ChevronButton('up', 16, 2, host)
sortGlyph = SortGlyphButton(20, 2, host)
for button in (plain, plainDown, plainMini, sortGlyph):
    hostLayout.addWidget(button)
host.show()
pump()

pen = darkest(plain)
check('常态画出了笔画', len(render(plain)) > 20, len(render(plain)))
check('常态笔画不是纯黑', notBlack(pen),
      pen.name() if pen else None)
check(f'常态笔画 ≈ textSub({color("textSub")})',
      closeEnough(pen, 'textSub'), pen.name() if pen else None)
check('常态笔画像素数量对得上（>= 20 个同色像素）',
      matchCount(plain, 'textSub') >= 20, matchCount(plain, 'textSub'))
check('常态不是 textMuted（禁用色）',
      not closeEnough(pen, 'textMuted', 6), pen.name() if pen else None)

plain.setEnabled(False)
pump(1)
pen = darkest(plain)
check('禁用时画出了笔画', len(render(plain)) > 20, len(render(plain)))
check('禁用笔画不是纯黑', notBlack(pen),
      pen.name() if pen else None)
check(f'禁用笔画 ≈ textMuted({color("textMuted")})',
      closeEnough(pen, 'textMuted'), pen.name() if pen else None)

plain.setEnabled(True)
plain.enterEvent(QEvent(QEvent.Enter))
pump(1)
pen = darkest(plain)
# 深色下 text 是近白（亮度 235），比禁用/常态都亮，靠「和 textSub 不同」判断
check(f'悬停笔画 ≈ text({color("text")})',
      closeEnough(pen, 'text'), pen.name() if pen else None)
hoverPixels = render(plain)
check('悬停时整块有底色（不只是笔画）',
      len(hoverPixels) > len(render(plainMini)) // 2)
plain.leaveEvent(QEvent(QEvent.Leave))
pump(1)

plainDown.enterEvent(QEvent(QEvent.Enter))
plainDown.mousePressEvent(QMouseEvent(
    QEvent.MouseButtonPress, QPointF(11, 11), Qt.LeftButton, Qt.LeftButton,
    Qt.NoModifier))
pump(1)
pen = darkest(plainDown)
check(f'按下笔画 ≈ brand({color("brand")})',
      closeEnough(pen, 'brand'), pen.name() if pen else None)
plainDown.leaveEvent(QEvent(QEvent.Leave))
pump(1)

print('\n排序图标 / 手动排序的 ↑↓ 也是同一套笔色')
pen = darkest(sortGlyph)
check('排序图标画出了笔画', len(render(sortGlyph)) > 20, len(render(sortGlyph)))
check('排序图标不是纯黑', notBlack(pen),
      pen.name() if pen else None)
check('排序图标 ≈ textSub', closeEnough(pen, 'textSub'),
      pen.name() if pen else None)
pen = darkest(plainMini)
check('16px 小箭头不是纯黑', notBlack(pen),
      pen.name() if pen else None)
check('16px 小箭头 ≈ textSub', closeEnough(pen, 'textSub'),
      pen.name() if pen else None)

print('\n令牌名 / 色值没有再次混用')
check('常态令牌名是 textSub', plain.toneName() == 'textSub',
      plain.toneName())
check('禁用令牌名是 textMuted', (plain.setEnabled(False)
                                 or plain.toneName()) == 'textMuted',
      plain.toneName())
plain.setEnabled(True)
check('toneColor() 返回的是有效颜色',
      plain.toneColor().isValid()
      and plain.toneColor().name().upper() == color('textSub').upper(),
      plain.toneColor().name())
check('悬停令牌名是 text', toneNameWhenHovered(plain) == 'text',
      toneNameWhenHovered(plain))
check('按下令牌名是 brand', toneNameWhenPressed(plain) == 'brand',
      toneNameWhenPressed(plain))

print('\n启用状态 / 光标 / 光标形状')
pager.setPerPage(4)
pager.setTotal(8)          # 2 页 → 首页：左禁右开
pump(1)
check('禁用态光标不是手型', prevButton.cursor().shape() == Qt.ArrowCursor,
      prevButton.cursor().shape())
check('启用态光标是手型', pager.nextButton().cursor().shape()
      == Qt.PointingHandCursor, pager.nextButton().cursor().shape())
pager.go(1)
pump(1)
check('翻到末页后左箭头启用', prevButton.isEnabled())
check('翻到末页后右箭头禁用', not pager.nextButton().isEnabled())

print('\n页数字体')
pageLabel = pager.findChild(QLabel, 'pagerCur')
pagesLabel = pager.findChild(QLabel, 'pagerTotal')
check('当前页用等宽字体', 'Cascadia Mono' in pageLabel.styleSheet(),
      pageLabel.styleSheet())
check('当前页加粗', 'bold' in pageLabel.styleSheet(),
      pageLabel.styleSheet())
check('当前页用正文色',
      color('text').upper() in pageLabel.styleSheet().upper(),
      pageLabel.styleSheet())
check('总数用弱灰',
      color('textMuted').upper() in pagesLabel.styleSheet().upper(),
      pagesLabel.styleSheet())

print('\n主题切换')
check('箭头实现了 applyTheme', hasattr(prevButton, 'applyTheme'))
prevButton.applyTheme()     # 不抛异常即可（颜色现取，只需 update）
check('applyTheme 可调用', True)

print('\n五个使用点都是 24/25px + 自绘箭头')
FAKE_NOTES = {'version': '26.23', 'date': '2026-11-18', 'url': '',
              'fetchedAt': 0, 'stale': False,
              'items': [{'kind': '英雄', 'name': '安妮', 'title': 't',
                         'date': '', 'url': ''}] * 5}

fakeCfg = FakeCfg(autoFollowGame=True, activitySortMode='auto', careerGamesNumber=20)
with mock.patch.object(OV, 'cfg', fakeCfg), \
        mock.patch.object(CI, 'cfg', fakeCfg), \
        mock.patch.object(OV, 'loadPatchNotes', return_value=FAKE_NOTES), \
        mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
        mock.patch('app.common.favorites.load', return_value=[]):
    overview = OV.OverviewInterface()
    _widgets.append(overview)
    overview.resize(1280, 826)
    overview.show()

    career = CI.CareerInterface()
    _widgets.append(career)
    career.resize(1280, 900)
    career.setLoadingPageEnabled(False)
    career.show()

    pump(8)

overviewPagers = overview.findChildren(Pager)
careerPagers = career.findChildren(Pager)
check('总览页有 3 个分页条', len(overviewPagers) == 3, len(overviewPagers))
check('生涯页有 1 个分页条', len(careerPagers) == 1, len(careerPagers))
check('所有分页条高度不变（24 内容 + 1px 上边框）',
      all(item.height() == pagerMod.ROW_HEIGHT + 1
          for item in overviewPagers + careerPagers),
      [item.height() for item in overviewPagers + careerPagers])
check('所有分页条的箭头都是自绘控件',
      all(isinstance(item.prevButton(), ChevronButton)
          and isinstance(item.nextButton(), ChevronButton)
          for item in overviewPagers + careerPagers))
check('总览页三个箭头颜色都不是黑',
      all(notBlack(darkest(item.prevButton())) for item in overviewPagers),
      [darkest(item.prevButton()).name() for item in overviewPagers])

print('\n排序图标（同样是自绘）')
sortButton = getattr(overview, '_OverviewInterface__sortButton', None)
check('排序入口是 SortGlyphButton', isinstance(sortButton, SortGlyphButton),
      type(sortButton).__name__)
check('排序入口尺寸 20x20',
      sortButton is not None
      and (sortButton.width(), sortButton.height()) == (20, 20),
      (sortButton.width(), sortButton.height()) if sortButton else None)
check('排序图标画出了三条线',
      sortButton is not None and len(render(sortButton)) > 10,
      len(render(sortButton)) if sortButton else 0)
check('排序入口没有用字符',
      all(label.text().strip() != '\u2630'
          for label in overview.findChildren(QLabel)))

print('\n清理')
for widget in _widgets:
    widget.close()
    widget.deleteLater()
pump()

print()
if _failures:
    print(f'{len(_failures)} 项失败: {_failures}')
    sys.exit(1)

print('全部通过')
