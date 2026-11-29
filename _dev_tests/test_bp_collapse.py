# coding:utf-8
"""BP 浮窗的「展开 / 收起」入口

2.2.54 之前折叠能力是有的（`setCollapsed`），但**展开状态下界面上没有
任何收起入口** —— 只能右键菜单里点「收起成 5 条」，或者把浮窗拖到别处
再找。用户实际反馈是「希望浮窗上能设置个展开收缩」。

这轮加的是：
  - 展开态：每张卡标题栏最右一个自绘 ∧（收起），刷新 ⟳ 往左让一档
  - 折叠态：每条右端一个自绘 ∨（展开），点整条仍然能展开
  - 悬停提亮 + 手型光标（不加的话没人知道那里能点）
  - 收起 / 展开时按中心对齐，不会「往左缩掉一大截」

覆盖：
  - 5 张卡（含还没锁人的空格子）最右都是收起键
  - 刷新键让位后仍可点，且不压「你的对位」徽标
  - 点收起 -> 折叠；点折叠条 -> 展开；尺寸 / mask 跟着变
  - persist=False 时一个字节都不写配置
  - 收起和展开对位置偏移的调整是对称的（来回点不漂）
  - ∧ / ∨ 是画出来的（渲染到图上能数到笔芯像素），不是字符
  - 悬停态和常态渲染结果不同

> **注意**：本文件的绘制测试只画**有人的卡**（`ROSTER` 5 个人全 active）。
> 2.2.55 把收起键那处调用改漏在 `__paintPending`（「等待敌方锁定」的空位
> 格子）里，就是从这里漏过去的 —— 那条分支一次都没被画到，选人一开始 5 格
> 全空直接闪退。空位格子 / 0~5 人全阵容 / 折叠态的绘制，见
> `test_bp_paint_all_slots.py`。

运行: python _dev_tests/test_bp_collapse.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QPoint, QRect, Qt  # noqa: E402
from PyQt5.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.view import bp_overlay as O  # noqa: E402
from app.view.bp_overlay import BpOverlay  # noqa: E402


class _Signal:
    def connect(self, *args, **kwargs):
        pass

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, name, value=None):
        self.name = name
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    """只认浮窗用得到的那几项，不读写用户真实的 config.json

    和 test_bp_cards 里的那份差别是「记住每一项的名字」—— 这个文件要断言
    「persist=False 时到底写没写盘」，得看得见是哪一项被写了。
    """

    def __init__(self, **values):
        self._values = values
        self.writes = []

    def __getattr__(self, name):
        item = _Item(name, self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        self.writes.append((getattr(item, 'name', '?'), value))
        item.value = value


def freshCfg():
    cfg = FakeCfg(bpOverlayCollapsed=False, bpOverlayOffset='',
                  bpOverlayOffsetSchema=O.OFFSET_SCHEMA,
                  opggTier='emerald_plus', opggRegion='cn',
                  bpOverlayEnabled=True)
    O.cfg = cfg
    return cfg


freshCfg()

_failures = []
_widgets = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


ROSTER = [
    {'id': 64, 'name': '千珏', 'lane': 'JUNGLE', 'mine': False},
    {'id': 103, 'name': '九尾妖狐', 'lane': 'MIDDLE', 'mine': True},
    {'id': 202, 'name': '复仇之矛', 'lane': 'BOTTOM', 'mine': False},
    {'id': 412, 'name': '魂锁典狱长', 'lane': 'UTILITY', 'mine': False},
    {'id': 86, 'name': '圣锤之毅', 'lane': 'TOP', 'mine': False},
]


def makeOverlay(collapsed=False):
    """造一个不跟随真实客户端的浮窗（不然它会去查 LoL 窗口然后自己 hide）"""
    w = BpOverlay()
    w.k = 1.0
    w._BpOverlay__follow = lambda *a, **k: None
    w._BpOverlay__offset = None
    w.setRoster(ROSTER)
    w.setEnemies([])
    w.collapsed = bool(collapsed)
    w.resizeToFit()
    _widgets.append(w)

    return w


def step(i):
    return i * (O.CARD_W + O.CARD_GAP)


# ---------------------------------------------------------------- 热区
def testHitZones():
    w = makeOverlay()
    hit = w._BpOverlay__hitTest

    for i in range(O.CARD_COUNT):
        x = step(i) + O.CARD_W - 12
        check(f'第 {i + 1} 张卡最右是收起键',
              hit(QPoint(x, 10)) == f'collapse:{i}', hit(QPoint(x, 10)))

    check('刷新键让到收起键左边（仍有 6px 间隔）',
          hit(QPoint(O.CARD_W - 50, 10)) == 'refresh:0',
          hit(QPoint(O.CARD_W - 50, 10)))
    check('标题栏左侧点下去还是整卡',
          hit(QPoint(60, 10)) == 'card:0', hit(QPoint(60, 10)))
    check('标题栏以下不是按钮', hit(QPoint(O.CARD_W - 12, 60)) == 'card:0',
          hit(QPoint(O.CARD_W - 12, 60)))

    # 空卡（还没锁人）也要能收起，但没有刷新键
    w.setRoster(ROSTER[:1])
    x = step(3) + O.CARD_W
    check('空卡最右也是收起键', hit(QPoint(x - 12, 10)) == 'collapse:3',
          hit(QPoint(x - 12, 10)))
    check('空卡没有刷新键', hit(QPoint(x - 50, 10)) == 'card:3',
          hit(QPoint(x - 50, 10)))

    # 收起键不能压到「你的对位」徽标（徽标 186..242）
    refreshLeft = O.CARD_W - O.HEAD_BTN * 2 - O.HEAD_BTN_INSET - O.HEAD_BTN_GAP
    check('刷新键不压「你的对位」徽标', refreshLeft > 186 + 56,
          f'{refreshLeft} vs 242')

    # 折叠态：整条都能点（箭头只是视觉提示，不单独开热区）
    c = makeOverlay(collapsed=True)
    chit = c._BpOverlay__hitTest
    for i in range(O.CARD_COUNT):
        x = i * (O.BAR_W + O.CARD_GAP) + O.BAR_W - 12
        check(f'折叠后第 {i + 1} 条右端命中 bar:{i}',
              chit(QPoint(x, 20)) == f'bar:{i}', chit(QPoint(x, 20)))


# ---------------------------------------------------------------- 点击
def testClickToggle():
    cfg = freshCfg()
    w = makeOverlay()
    check('初始是展开态', not w.collapsed)

    QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(O.CARD_W - 12, 10))

    check('点收起键 -> 折叠', w.collapsed is True)
    check('折叠后宽度 = 5 条', w.width() == O.BAR_TOTAL_W, str(w.width()))
    check('折叠后高度 = 条高', w.height() == O.BAR_H, str(w.height()))
    check('折叠后 mask 还是 5 块',
          [r.width() for r in w.mask().rects()] == [O.BAR_W] * 5,
          str([r.width() for r in w.mask().rects()][:3]))
    check('折叠状态写进了配置',
          [v for n, v in cfg.writes if n == 'bpOverlayCollapsed'] == [True],
          str(cfg.writes))

    QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(60, 20))

    check('点折叠条 -> 展开', w.collapsed is False)
    check('展开后宽度回到 5 张卡', w.width() == O.BASE_W, str(w.width()))
    check('展开后高度回到面板高', w.height() == O.PANEL_H, str(w.height()))
    check('展开状态也写进了配置',
          [v for n, v in cfg.writes if n == 'bpOverlayCollapsed']
          == [True, False],
          str(cfg.writes))

    # 点标题栏左边的空白不该收起
    QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(60, 10))
    check('点标题栏不是收起键', w.collapsed is False)


def testPersistOff():
    cfg = freshCfg()
    w = makeOverlay()

    w.setCollapsed(True, persist=False)

    check('persist=False 不写配置', cfg.writes == [], str(cfg.writes))
    check('但界面照样折叠', w.collapsed is True and w.height() == O.BAR_H)


# ---------------------------------------------------------------- 位置
def testKeepCenter():
    freshCfg()
    w = makeOverlay()
    w._BpOverlay__offset = (100.0, -200.0)

    wide = w.width()
    w.setCollapsed(True, persist=False)
    narrow = w.width()
    dx = w._BpOverlay__offset[0]

    check('收起时按半个宽度差往右挪（视觉中心不动）',
          abs(dx - (100.0 + (wide - narrow) / 2.0)) < 0.01,
          f'dx={dx} 期望 {100.0 + (wide - narrow) / 2.0}')

    w.setCollapsed(False, persist=False)
    check('展开后偏移回到原值（来回点不漂）',
          abs(w._BpOverlay__offset[0] - 100.0) < 0.01,
          str(w._BpOverlay__offset[0]))

    # 没拖过的浮窗（居中贴上方）不需要这套补偿，别把 offset 凭空造出来
    freshCfg()
    w2 = makeOverlay()
    w2.setCollapsed(True, persist=False)
    check('没拖过时不会凭空写偏移', w2._BpOverlay__offset is None,
          str(w2._BpOverlay__offset))


# ---------------------------------------------------------------- 绘制
def _ink(image, rect, minLight=100):
    """数一块区域里「亮到能看见」的像素 —— offscreen 下字体库是空的，
    文字一个都画不出来，所以这里只该数到自绘的线条"""
    count = 0

    for y in range(max(0, rect.top()), min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(image.width(), rect.right() + 1)):
            c = image.pixelColor(x, y)

            if c.alpha() > 40 and c.lightness() > minLight:
                count += 1

    return count


def _paintInto(w, width, height, fn):
    """把某个绘制函数画到独立 pixmap 上

    为什么不用 `w.grab()` / `w.render()`：offscreen 平台下它们会让进程
    静默死掉（连 traceback 都没有，EXIT=127），根本拿不到结果。绘制函数
    收的是外部 painter，直接喂一个 pixmap 最稳，测的也正是那段绘制代码。
    """
    pm = QPixmap(width, height)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    fn(w, p)
    p.end()

    return pm.toImage()


def _headImage(w, idx=0):
    slot = w.enemies[idx]
    return _paintInto(w, O.CARD_W, O.CARD_HEAD_H,
                      lambda win, p: win._BpOverlay__paintCardHead(
                          p, 0, idx, slot, False))


def _barImage(w, idx=0):
    return _paintInto(w, O.BAR_W, O.BAR_H,
                      lambda win, p: win._BpOverlay__paintBar(p, 0, idx))


COLLAPSE_RECT = QRect(O.CARD_W - O.HEAD_BTN - O.HEAD_BTN_INSET, 2,
                      O.HEAD_BTN, O.CARD_HEAD_H - 4)
EXPAND_RECT = QRect(O.BAR_W - O.HEAD_BTN - 8, 0, O.HEAD_BTN, O.BAR_H)


def testChevronPainted():
    w = makeOverlay()

    img = _headImage(w)
    ink = _ink(img, COLLAPSE_RECT.adjusted(2, 6, -2, -6))

    check('卡片头部画出了收起折线', ink >= 15, str(ink))

    # 笔芯必须是弱正文色，不能是纯黑 ——「令牌名当色值传」那个坑（2.2.53
    # 分页箭头全画成 #000000）在这里换个形式复现的话，正是这个症状
    pen = _penColor(img, COLLAPSE_RECT)
    check('箭头颜色不是纯黑', pen.lightness() > 100, pen.name())
    check('箭头是 TEXT3 而不是正文色',
          abs(pen.lightness() - O.TEXT3.lightness()) < 24,
          f'{pen.name()} vs {O.TEXT3.name()}')

    # 换一张卡（idx=4）同样有：绘制不依赖具体下标
    check('第 5 张卡的头部也有收起键',
          _ink(_headImage(w, 4), COLLAPSE_RECT.adjusted(2, 6, -2, -6)) >= 15)

    # 折叠态：右端的展开箭头
    c = makeOverlay(collapsed=True)
    bimg = _barImage(c)
    bink = _ink(bimg, EXPAND_RECT.adjusted(2, 9, -2, -9))

    check('折叠条画出了展开折线', bink >= 15, str(bink))
    check('展开箭头也不是纯黑',
          _penColor(bimg, EXPAND_RECT).lightness() > 100,
          _penColor(bimg, EXPAND_RECT).name())

    # 收起是 ∧、展开是 ∨ —— 同一个函数换个方向，墨迹该「上宽下窄」反过来。
    # 用横向跨度判断而不是墨迹多少：两段线一样长，只是开口朝哪边不同。
    upImg = _chevronImage(w, 'up')
    downImg = _chevronImage(w, 'down')
    check('两个方向都画得出线条',
          _ink(upImg, QRect(0, 0, 40, 40)) >= 15
          and _ink(downImg, QRect(0, 0, 40, 40)) >= 15,
          f'{_ink(upImg, QRect(0, 0, 40, 40))} / '
          f'{_ink(downImg, QRect(0, 0, 40, 40))}')

    downTop = _spanX(downImg, QRect(0, 0, 40, 20))
    downBottom = _spanX(downImg, QRect(0, 20, 40, 20))
    check('∨ 上宽下窄', downTop > downBottom + 6,
          f'上 {downTop} / 下 {downBottom}')

    upTop = _spanX(upImg, QRect(0, 0, 40, 20))
    upBottom = _spanX(upImg, QRect(0, 20, 40, 20))
    check('∧ 下宽上窄', upBottom > upTop + 6, f'上 {upTop} / 下 {upBottom}')


def _chevronImage(w, direction):
    return _paintInto(
        w, 40, 40,
        lambda win, p: win._BpOverlay__paintChevron(
            p, QRect(0, 0, 40, 40), direction, O.TEXT3))


def _spanX(image, rect, minAlpha=80):
    """墨迹在 x 方向上的跨度 —— 折线的「宽窄」比墨迹多少更能说明朝向"""
    left, right = None, None

    for y in range(max(0, rect.top()), min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(image.width(), rect.right() + 1)):
            if image.pixelColor(x, y).alpha() > minAlpha:
                left = x if left is None else min(left, x)
                right = x if right is None else max(right, x)

    return (right - left + 1) if left is not None else 0


def _alphaCount(image, rect):
    """有几个像素不是全透明

    悬停底色是 `QColor(255, 255, 255, 16)` 叠上去的，不透明度只有 16/255，
    `_ink` 的 alpha>40 门槛会把它整个漏掉 —— 那样「垫了一层底」就测不出来。
    """
    n = 0

    for y in range(max(0, rect.top()), min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(image.width(), rect.right() + 1)):
            if image.pixelColor(x, y).alpha() > 0:
                n += 1

    return n


def _penColor(image, rect):
    """区域里那颗笔芯（alpha 满覆盖、最亮的像素）

    抗锯齿边缘会往背景色靠，只有 100% 覆盖的像素才是真正的线色。
    """
    best = None

    for y in range(max(0, rect.top()), min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(image.width(), rect.right() + 1)):
            c = image.pixelColor(x, y)

            if c.alpha() < 200:
                continue

            if best is None or c.lightness() > best.lightness():
                best = c

    return best or QColor(0, 0, 0, 0)


def testHover():
    w = makeOverlay()

    base = _headImage(w)
    baseInk = _ink(base, COLLAPSE_RECT.adjusted(2, 6, -2, -6), minLight=180)

    w._BpOverlay__hoverHit = 'collapse:0'
    hover = _headImage(w)
    hoverInk = _ink(hover, COLLAPSE_RECT.adjusted(2, 6, -2, -6), minLight=180)

    check('悬停后箭头更亮（提亮到正文色）', hoverInk > baseInk,
          f'{hoverInk} vs {baseInk}')
    # 底色只有 16/255 的不透明度，`_ink` 的 alpha>40 门槛会把它整个漏掉，
    # 这里按「非全透明」数
    check('悬停时垫了一层浅底',
          _alphaCount(hover, COLLAPSE_RECT)
          > _alphaCount(base, COLLAPSE_RECT) + 200,
          f'{_alphaCount(hover, COLLAPSE_RECT)} vs '
          f'{_alphaCount(base, COLLAPSE_RECT)}')

    # 悬停别的卡不该点亮第一张
    w._BpOverlay__hoverHit = 'collapse:3'
    other = _headImage(w)
    check('悬停第 4 张时第 1 张回到常态',
          _ink(other, COLLAPSE_RECT.adjusted(2, 6, -2, -6), minLight=180)
          <= baseInk,
          str(_ink(other, COLLAPSE_RECT.adjusted(2, 6, -2, -6), minLight=180)))


def testHoverClearedOnDrag():
    """按下拖动时不能一直亮着按钮，看着像被按住了"""
    freshCfg()
    w = makeOverlay()
    w._BpOverlay__hoverHit = 'collapse:0'
    w._BpOverlay__dragFrom = QPoint(0, 0)
    w._BpOverlay__dragOrigin = QPoint(0, 0)
    w._dragged = False

    event = type('E', (), {'globalPos': lambda self: QPoint(40, 0)})()

    w.mouseMoveEvent(event)

    check('拖动过程中清掉悬停态', w._BpOverlay__hoverHit == '',
          str(w._BpOverlay__hoverHit))


# ---------------------------------------------------------------- 右键菜单
def testMenuStillHasBoth():
    """右键菜单是原有的入口，加了按钮不能把它弄丢"""
    w = makeOverlay()
    captured = []

    realMenu = O.QMenu

    class FakeAction:
        def setEnabled(self, value):
            pass

    class FakeMenu:
        def __init__(self, *a, **k):
            captured.append(self)
            self.items = []
            self.seps = 0

        def setStyleSheet(self, *a):
            pass

        def addAction(self, text, *a, **k):
            self.items.append(text)
            return FakeAction()

        def addSeparator(self):
            self.seps += 1

        def exec_(self, *a):
            pass

    O.QMenu = FakeMenu

    try:
        w._BpOverlay__showMenu(QPoint(0, 0))
    finally:
        O.QMenu = realMenu

    items = captured[0].items
    check('菜单里有「收起成 5 条」', any('收起' in t for t in items),
          str(items))
    check('菜单里仍有刷新全部', any('刷新全部' in t for t in items), str(items))


def main():
    testHitZones()
    testClickToggle()
    testPersistOff()
    testKeepCenter()
    testChevronPainted()
    testHover()
    testHoverClearedOnDrag()
    testMenuStillHasBoth()

    print()

    # 造的顶层窗口要显式销毁：解释器退出时 Qt 的析构顺序不可控，
    # 会出现「断言全过但 EXIT=139」
    for w in _widgets:
        w.hide()
        w.setParent(None)
        w.deleteLater()

    app.processEvents()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        return 1

    print('全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
