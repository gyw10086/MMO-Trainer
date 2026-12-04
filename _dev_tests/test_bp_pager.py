# coding:utf-8
"""BP 浮窗：卡片内翻页（看第 6 名以后的克制英雄）

## 为什么要这个文件

2.2.61 之前的浮窗有个隐形死区：`__hitTest()` 早就把每张卡算成了
`card:{idx}` 热区，但 `mouseReleaseEvent()` 里只分支了 `collapse:` /
`refresh:` / `bar:` —— **`card:` 没有对应处理**。表现就是「点卡片按下去、
抬起来、什么都没发生」，用户直接理解成「这个浮窗点不动」。

同时数据侧 `getPair(..., limit=5)` 把每列截断在 5 条，第 6 名以后根本
没进内存，就算想做也看不到。

这次两头一起改：数据取全量、卡片内翻页。这个文件守住三件事：

  1. `_slice(items, limit)` 的 **limit ≤ 0 = 不限量**（0 和 None 都不能切成空）
  2. `__paintColumn` 按页切片，第 2 页画的确实是第 6~10 个，第 1 页不在
  3. 点击 / 热区 / 页号三者对齐 —— 画了页码的地方才认热区，没画的地方
     不许变成「点了没反应的死区」（这正是这次要修的病）

## 注意（踩过的坑）

`__paintChevron` 的 docstring 里记着：分页箭头**不能**用 `‹` `›` 字符，
字体链里没字形时 Qt 会回退成两根竖线。这里一律走自绘折线，别改回字符。

运行: python _dev_tests/test_bp_pager.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt5.QtGui import QMouseEvent, QPainter, QPixmap  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.lol.bp_counters import _slice  # noqa: E402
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
    """只认浮窗用得到的那几项，绝不读写用户真实的 config.json"""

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


ROSTER = [{'id': 64, 'name': '千珏', 'lane': 'JUNGLE', 'mine': False}]

# 11 条 = 3 页（5 + 5 + 1），刚好能把「最后一页只有一条」也覆盖到
LONG = [{'championId': 1 + i, 'winRate': 0.40 + i * 0.01} for i in range(11)]


def rowsOf(count):
    return [{'championId': 1 + i, 'winRate': 0.40 + i * 0.01}
            for i in range(count)]


def makeOverlay(weak=5, strong=5, state='ready'):
    """造一个不跟随真实客户端的浮窗（不 mock 会把窗口 hide 掉）"""
    w = BpOverlay()
    w.k = 1.0
    w._BpOverlay__follow = lambda *a, **k: None
    w._BpOverlay__offset = None
    w.setRoster(ROSTER)
    w.setEnemies([{'id': 64, 'weak': rowsOf(weak), 'strong': rowsOf(strong)}])

    if state != 'ready':
        w.enemies[0]['state'] = state

    w.resizeToFit()
    _widgets.append(w)

    return w


# ------------------------------------------------------------------ 数据层
def testSlice():
    """limit 的三种语义挤在 0 / None / 正数上，先把它钉死"""
    items = list(range(12))

    check('limit=0 不限量', len(_slice(items, 0)) == 12, len(_slice(items, 0)))
    check('limit=None 不限量', len(_slice(items, None)) == 12,
          len(_slice(items, None)))
    check('limit=5 取前 5 个', _slice(items, 5) == [0, 1, 2, 3, 4],
          _slice(items, 5))
    check('limit 超长也不报错', len(_slice(items, 99)) == 12,
          len(_slice(items, 99)))
    check('空列表不为 None 时也安全', _slice(None, 5) == [], _slice(None, 5))


def testPagerEndpoint():
    """controller 里对 getPair 的调用必须是「不限量」

    这条是**源码审计**而不是行为断言：controller 那两处在协程里，mock 掉
    就等于把被检查的那层换掉了（2.2.57 的教训）。用 ast 取最后一个位置实参，
    别用正则 —— 参数里有 `cfg.get(...)` / `s.get(...)`，嵌套括号会把正则
    截断在第一个 `)` 上。
    """
    import ast

    path = os.path.join(ROOT, 'app', 'view', 'bp_overlay_controller.py')

    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read())

    limits = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        func = node.func
        name = getattr(func, 'attr', None) or getattr(func, 'id', None)

        if name != 'getPair':
            continue

        # 最后一个位置实参就是 limit
        if node.args and isinstance(node.args[-1], ast.Constant):
            limits.append(node.args[-1].value)
        else:
            limits.append('<非常量>')

    check('找到 getPair 调用点', len(limits) == 2, len(limits))

    for i, value in enumerate(limits):
        check(f'第 {i + 1} 处 limit = 0（不限量）', value == 0, value)


# ------------------------------------------------------------------ 页数
def testPagesFor():
    check('0 条 = 1 页', BpOverlay.pagesFor([]) == 1)
    check('1 条 = 1 页', BpOverlay.pagesFor(rowsOf(1)) == 1)
    check('5 条 = 1 页', BpOverlay.pagesFor(rowsOf(5)) == 1)
    check('6 条 = 2 页', BpOverlay.pagesFor(rowsOf(6)) == 2)
    check('10 条 = 2 页', BpOverlay.pagesFor(rowsOf(10)) == 2)
    check('11 条 = 3 页', BpOverlay.pagesFor(rowsOf(11)) == 3)


def testCardPages():
    w = makeOverlay(weak=11, strong=3)
    slot = w.enemies[0]

    check('整卡页数取两列的 max', w.cardPages(slot) == 3, w.cardPages(slot))
    check('空 slot 也算 1 页', w.cardPages(None) == 1)
    check('两列都空 = 1 页', w.cardPages({'weak': [], 'strong': []}) == 1)

    w2 = makeOverlay(weak=7, strong=9)
    check('右列更长时跟着右列', w2.cardPages(w2.enemies[0]) == 2,
          w2.cardPages(w2.enemies[0]))


# ------------------------------------------------------------------ 切片绘制
def testColumnSlices():
    """第 2 页必须真的画第 6~10 个，不是重复第 1 页

    `__icon` 是唯一逐行必经的调用点，把它换成记录器就等于拿到了「这一页
    到底遍历了哪些英雄」，比逐像素猜名字可靠。
    """
    w = makeOverlay(weak=11, strong=11)
    calls = []
    w._BpOverlay__icon = lambda cid: (calls.append(int(cid)), QPixmap())[1]

    def pageIds(page):
        calls.clear()
        pm = QPixmap(O.CARD_W, O.PANEL_H)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        w._BpOverlay__paintColumn(p, 0, 0, '他打不过', O.OK,
                                  w.enemies[0]['weak'], page)
        p.end()
        return list(calls)

    first = pageIds(0)
    check('第 1 页 = 第 1~5 个', first == [1, 2, 3, 4, 5], first)

    second = pageIds(1)
    check('第 2 页 = 第 6~10 个', second == [6, 7, 8, 9, 10], second)

    third = pageIds(2)
    check('第 3 页只剩 1 个', third == [11], third)

    fourth = pageIds(3)
    check('越界页画空（不报错、不重复）', fourth == [], fourth)


# ------------------------------------------------------------------ 交互
def testTurnPage():
    w = makeOverlay(weak=11, strong=11)

    check('初始在第 1 页', w.page[0] == 0, w.page[0])

    w._BpOverlay__turnPage(0, 1)
    check('下一页', w.page[0] == 1, w.page[0])

    w._BpOverlay__turnPage(0, 1)
    check('再下一页', w.page[0] == 2, w.page[0])

    w._BpOverlay__turnPage(0, 1)
    check('末页再往后回到第 1 页（循环）', w.page[0] == 0, w.page[0])

    w._BpOverlay__turnPage(0, -1)
    check('首页往前跳到最后页（循环）', w.page[0] == 2, w.page[0])

    w._BpOverlay__turnPage(99, 1)
    check('越界卡号不动', w.page[0] == 2, w.page[0])


def testSinglePageNotClickable():
    """只有一页时点卡片不该改页号 —— 否则点一下页码显示「2/1」"""
    w = makeOverlay(weak=5, strong=5)

    w._BpOverlay__turnPage(0, 1)
    check('一页时下一页无效', w.page[0] == 0, w.page[0])

    w._BpOverlay__turnPage(0, -1)
    check('一页时上一页无效', w.page[0] == 0, w.page[0])


def testHitTest():
    w = makeOverlay(weak=11, strong=11)

    def hit(x, y):
        return w._BpOverlay__hitTest(QPoint(x, y))

    midY = O.PAGER_Y + O.PAGER_H // 2

    check('分页器左端 = 上一页',
          hit(O.PAGER_X + 4, midY) == 'pagePrev:0',
          hit(O.PAGER_X + 4, midY))
    check('分页器右端 = 下一页',
          hit(O.PAGER_X + O.PAGER_W - 4, midY) == 'pageNext:0',
          hit(O.PAGER_X + O.PAGER_W - 4, midY))
    check('分页器中间（页码本身）= 整卡',
          hit(O.PAGER_X + O.PAGER_PREV_W + 4, midY) == 'card:0',
          hit(O.PAGER_X + O.PAGER_PREV_W + 4, midY))
    check('正文区的点 = 整卡', hit(150, 120) == 'card:0', hit(150, 120))
    check('表头的收起键没被分页器抢走',
          hit(O.CARD_W - 18, 12) == 'collapse:0',
          hit(O.CARD_W - 18, 12))
    check('表头的刷新键没被分页器抢走',
          hit(O.CARD_W - 48, 12) == 'refresh:0',
          hit(O.CARD_W - 48, 12))


def testHitTestHiddenPager():
    """分页器没画出来的时候，那块地方不许变成死区"""
    for state, label in (('ready-single', '只有一页'),
                         ('loading', '正在拉取'),
                         ('empty', '没有数据')):
        if state == 'ready-single':
            w = makeOverlay(weak=5, strong=5)
        elif state == 'loading':
            w = makeOverlay(weak=11, strong=11, state='loading')
        else:
            w = makeOverlay(weak=0, strong=0)

        midY = O.PAGER_Y + O.PAGER_H // 2
        prev = w._BpOverlay__hitTest(QPoint(O.PAGER_X + 4, midY))
        nxt = w._BpOverlay__hitTest(
            QPoint(O.PAGER_X + O.PAGER_W - 4, midY))

        check(f'{label}：分页器不可见', not w._BpOverlay__pagerVisible(0))
        check(f'{label}：原分页器位置落到整卡', prev == 'card:0'
              and nxt == 'card:0', f'{prev} / {nxt}')


def testPagerInk():
    """单页不画、多页才画 —— 用像素说话，不只看「没抛异常」"""
    def ink(w):
        pm = QPixmap(O.CARD_W, O.PANEL_H)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        w._BpOverlay__paintCard(p, 0, 0)
        p.end()

        img = pm.toImage()
        count = 0

        for y in range(O.PAGER_Y, O.PAGER_Y + O.PAGER_H):
            for x in range(O.PAGER_X, O.PAGER_X + O.PAGER_W):
                c = img.pixelColor(x, y)

                # 卡片底色 SURFACE(#101215)，任何偏离都是画上去的东西
                if (abs(c.red() - 0x10) + abs(c.green() - 0x12)
                        + abs(c.blue() - 0x15)) > 12:
                    count += 1

        return count

    single = makeOverlay(weak=5, strong=5)
    check('只有一页：分页器区域一个像素都不画', ink(single) == 0, ink(single))

    multi = makeOverlay(weak=11, strong=11)
    check('有多页：分页器区域确实画了东西', ink(multi) > 40, ink(multi))


# ------------------------------------------------------------------ 状态同步
def testPageReset():
    w = makeOverlay(weak=11, strong=11)
    w._BpOverlay__turnPage(0, 1)
    check('先翻到第 2 页', w.page[0] == 1, w.page[0])

    # 换人 → 必须回第 1 页：新英雄的条数和上一个无关，留在旧页号会翻出界
    w.setRoster([{'id': 103, 'name': '九尾妖狐', 'lane': 'MIDDLE',
                  'mine': False}])
    check('换了人回到第 1 页', w.page[0] == 0, w.page[0])

    w2 = makeOverlay(weak=11, strong=11)
    w2._BpOverlay__turnPage(0, 1)
    w2.setEnemies([{'id': 64, 'weak': rowsOf(3), 'strong': rowsOf(3)}])
    check('数据变短时页号收回到最后一页', w2.page[0] == 0, w2.page[0])

    w3 = makeOverlay(weak=11, strong=11)
    w3._BpOverlay__turnPage(0, 1)
    w3._BpOverlay__turnPage(0, 1)
    w3.clearAll()
    check('跨局清理把页号也清掉', w3.page[0] == 0, w3.page[0])


def mouseEvent(kind, localX, localY, screenX=None, screenY=None,
               button=Qt.NoButton, buttons=Qt.NoButton):
    """合成一个鼠标事件，屏幕坐标必须显式给

    `QMouseEvent(type, localPos, button, buttons, modifiers)` 这个 5 参数
    重载里 `globalPos()` 是 Qt 内部的 (10, 10)，**不是** localPos —— 直接用它
    造出来的事件，拖动阈值 `delta.manhattanLength() < 4` 永远成立，测试会
    看见「怎么拖都不动」。所以一律走 6 参数版本，把屏幕坐标写死进去。
    """
    local = QPointF(localX, localY)
    screen = QPointF(localX if screenX is None else screenX,
                     localY if screenY is None else screenY)

    return QMouseEvent(kind, local, screen, button, buttons, Qt.NoModifier)


def testReleaseApplies():
    """从「按下卡片」到「页号变了」这一整条，中间不许有断点

    直接调 `mouseReleaseEvent` 而不是只调 `__turnPage` —— 这次的 bug 正是
    「热区算对了，release 里没有分支」，只测 `__turnPage` 是测不出来的。
    """
    w = makeOverlay(weak=11, strong=11)

    def click(localX, localY):
        w.mousePressEvent(mouseEvent(QEvent.MouseButtonPress, localX, localY,
                                     button=Qt.LeftButton,
                                     buttons=Qt.LeftButton))
        w.mouseReleaseEvent(mouseEvent(QEvent.MouseButtonRelease, localX,
                                       localY, button=Qt.LeftButton))

    click(150, 120)
    check('点卡片正文 → 翻到第 2 页', w.page[0] == 1, w.page[0])

    click(O.PAGER_X + O.PAGER_W - 4, O.PAGER_Y + 9)
    check('点右箭头 → 第 3 页', w.page[0] == 2, w.page[0])

    click(O.PAGER_X + 4, O.PAGER_Y + 9)
    check('点左箭头 → 回第 2 页', w.page[0] == 1, w.page[0])


def testDragDoesNotTurn():
    """按下后拖动超过阈值就是拖窗口，不能顺手翻一页"""
    w = makeOverlay(weak=11, strong=11)
    w.move(0, 0)

    w.mousePressEvent(mouseEvent(QEvent.MouseButtonPress, 150, 120,
                                 screenX=1150, screenY=1120,
                                 button=Qt.LeftButton,
                                 buttons=Qt.LeftButton))
    w.mouseMoveEvent(mouseEvent(QEvent.MouseMove, 200, 160,
                                screenX=1200, screenY=1160,
                                buttons=Qt.LeftButton))
    w.mouseReleaseEvent(mouseEvent(QEvent.MouseButtonRelease, 200, 160,
                                   screenX=1200, screenY=1160,
                                   button=Qt.LeftButton))

    check('拖动之后不翻页', w.page[0] == 0, w.page[0])


def main():
    testSlice()
    testPagerEndpoint()
    testPagesFor()
    testCardPages()
    testColumnSlices()
    testTurnPage()
    testSinglePageNotClickable()
    testHitTest()
    testHitTestHiddenPager()
    testPagerInk()
    testPageReset()
    testReleaseApplies()
    testDragDoesNotTurn()

    for w in _widgets:
        try:
            w.deleteLater()
        except RuntimeError:
            pass

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('分页全部通过')


if __name__ == '__main__':
    main()
