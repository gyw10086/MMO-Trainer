# coding:utf-8
"""BP 浮窗：5 个格子每一个都得能画 —— 有人 / 没人 / 折叠，全组合扫一遍

## 为什么单独开一个文件

2.2.55 给卡片头部加「收起键」时，`__paintIconButton` 的签名从
`(self, p, x, hit, kind)` 改成了 `(self, p, rect, hit, kind)`（收 QRect）。
`__paintCardHead` 里那两处调用跟着改了，**`__paintPending` 里那处漏了**，
还在传 `x + w - HEAD_BTN - HEAD_BTN_INSET` 这个 int：

    AttributeError: 'int' object has no attribute 'adjusted'

`__paintPending` 画的是「等待敌方锁定」的空格子。**选人一开始 5 个格子全是
空的**，所以浮窗一弹出来就必崩；而 `paintEvent` 里的异常被 PyQt 直接 abort，
不留任何日志 —— 用户那边看到的就是「装上新版，选人一开始就闪退」。

为什么当时没测出来：`test_bp_collapse.py` 的绘制测试只画了**有人的卡**
（`ROSTER` 5 个人全 active），`__paintPending` 那条分支一次都没跑到。

所以这个文件的核心不是「修好了」，而是**把 5 个格子的所有组合都画一遍**：
以后谁再改绘制签名、漏改任何一个分支，这里立刻红。

## 覆盖

  - 复现崩溃那条路径：只有 2 人时 idx=4 的 pending 卡，整卡画一遍
  - 阵容 0 / 1 / 3 / 5 人 × 5 个格子，展开态全部整卡画一遍
  - 阵容 0 / 1 / 3 / 5 人 × 5 个格子，折叠态全部整条画一遍
  - 有人的卡三种内容态（loading / ready / empty）各画一遍
  - 静态签名审计：所有 `self.__x(...)` 的位置参数个数与 `rect` 形参类型
  - 逐像素断言：不只看「没抛异常」，还要确认该画的真画出来了

## 注意（踩过的坑）

`paintEvent` 里的异常在 PyQt 里是**静默 abort**，不会抛到调用方，所以不能
靠「调 paintEvent 看看有没有 traceback」。这里一律直接调绘制函数、把外部
painter 画到独立 QPixmap 上。**不要**改用 `grab()` / `render()` —— offscreen
平台下它们会让进程静默死掉（无输出、无 traceback、EXIT=127）。

运行: python _dev_tests/test_bp_paint_all_slots.py
"""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QRect, Qt  # noqa: E402
from PyQt5.QtGui import QColor, QPainter, QPixmap  # noqa: E402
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


ROSTER = [
    {'id': 64, 'name': '千珏', 'lane': 'JUNGLE', 'mine': False},
    {'id': 103, 'name': '九尾妖狐', 'lane': 'MIDDLE', 'mine': True},
    {'id': 202, 'name': '复仇之矛', 'lane': 'BOTTOM', 'mine': False},
    {'id': 412, 'name': '魂锁典狱长', 'lane': 'UTILITY', 'mine': False},
    {'id': 86, 'name': '圣锤之毅', 'lane': 'TOP', 'mine': False},
]

# 「他打不过」/「他压制」两列塞满的样子 —— 用来画 ready 态
WEAK_ROWS = [{'championId': 24 + i, 'winRate': 0.52 + i * 0.01}
             for i in range(O.ROWS_PER_SIDE)]
STRONG_ROWS = [{'championId': 90 + i, 'winRate': 0.44 + i * 0.01}
               for i in range(O.ROWS_PER_SIDE)]


def makeOverlay(count=0, collapsed=False):
    """造一个不跟随真实客户端的浮窗

    不 mock `__follow` 的话它会去查 LoL 窗口，查不到就把自己 hide，
    后面的绘制断言就全在画一个隐藏窗口。
    """
    w = BpOverlay()
    w.k = 1.0
    w._BpOverlay__follow = lambda *a, **k: None
    w._BpOverlay__offset = None
    w.setRoster(ROSTER[:count])
    w.setEnemies([])
    w.collapsed = bool(collapsed)
    w.resizeToFit()
    _widgets.append(w)

    return w


def step(i):
    return i * (O.CARD_W + O.CARD_GAP)


# ------------------------------------------------------------ 画到 pixmap
def _paintInto(w, width, height, fn):
    """把绘制函数画到独立 pixmap 上，返回 QImage

    直接喂外部 painter 最稳，测的也正是那段绘制代码；`grab()` / `render()`
    在 offscreen 下会静默 abort 整个进程，不能用。
    """
    pm = QPixmap(max(1, width), max(1, height))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    try:
        fn(w, p)
    finally:
        # 画到一半抛异常也必须收尾，否则 QPainter 析构时又是一次 abort
        p.end()

    return pm.toImage()


def _tryPaint(w, width, height, fn):
    """画一次，把异常转成字符串返回 —— 一条分支炸了不能挡住后面几条"""
    try:
        _paintInto(w, width, height, fn)

        return None
    except Exception as e:                       # noqa: BLE001
        return f'{type(e).__name__}: {e}'


def _cardImage(w, idx, x=0):
    # pixmap 宽度要含上横向偏移，卡片画在 x 处而不是 0 处
    return _paintInto(w, x + O.CARD_W, O.PANEL_H,
                      lambda win, p: win._BpOverlay__paintCard(p, x, idx))


def _barImage(w, idx, x=0):
    return _paintInto(w, x + O.BAR_W, O.BAR_H,
                      lambda win, p: win._BpOverlay__paintBar(p, x, idx))


def _tryCard(w, idx, x=0):
    return _tryPaint(w, x + O.CARD_W, O.PANEL_H,
                     lambda win, p: win._BpOverlay__paintCard(p, x, idx))


def _tryBar(w, idx, x=0):
    return _tryPaint(w, x + O.BAR_W, O.BAR_H,
                     lambda win, p: win._BpOverlay__paintBar(p, x, idx))


# ------------------------------------------------------------ 像素度量
def _ink(image, rect, minLight=100, minAlpha=40):
    """一块区域里亮到能看见的像素有几个

    offscreen 下字体库是空的、文字一个都画不出来，所以这里数到的只可能是
    自绘的线条（折线、圆环、色块）。
    """
    count = 0

    for y in range(max(0, rect.top()),
                   min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()),
                       min(image.width(), rect.right() + 1)):
            c = image.pixelColor(x, y)

            if c.alpha() > minAlpha and c.lightness() > minLight:
                count += 1

    return count


def _countColor(image, rect, color, tol=14):
    """区域里有多少像素接近某个令牌色

    比 `_ink` 精确：能区分「两条竖列的表头小方块（OK 绿 / DAN 红）画没画」，
    也能确认「empty 态不该有绿方块」。
    """
    n = 0

    for y in range(max(0, rect.top()),
                   min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()),
                       min(image.width(), rect.right() + 1)):
            c = image.pixelColor(x, y)

            if c.alpha() < 200:
                continue

            if (abs(c.red() - color.red()) <= tol
                    and abs(c.green() - color.green()) <= tol
                    and abs(c.blue() - color.blue()) <= tol):
                n += 1

    return n


def _penColor(image, rect):
    """区域里那颗笔芯（alpha 满覆盖、最亮的像素）

    抗锯齿边缘会往背景色靠，只有 100% 覆盖的像素才是真正的线色。
    """
    best = None

    for y in range(max(0, rect.top()),
                   min(image.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()),
                       min(image.width(), rect.right() + 1)):
            c = image.pixelColor(x, y)

            if c.alpha() < 200:
                continue

            if best is None or c.lightness() > best.lightness():
                best = c

    return best or QColor(0, 0, 0, 0)


# 收起键热区：和 `__paintCardHead` / `__hitTest` / `__paintPending` 三处
# 必须完全一致，这里按同一套常量算
COLLAPSE_RECT = QRect(O.CARD_W - O.HEAD_BTN - O.HEAD_BTN_INSET, 2,
                      O.HEAD_BTN, O.CARD_HEAD_H - 4)
REFRESH_RECT = QRect(O.CARD_W - O.HEAD_BTN * 2 - O.HEAD_BTN_INSET
                     - O.HEAD_BTN_GAP, 2, O.HEAD_BTN, O.CARD_HEAD_H - 4)
EXPAND_RECT = QRect(O.BAR_W - O.HEAD_BTN - 8, 0, O.HEAD_BTN, O.BAR_H)

# 折线只占按钮中间一圈，往里收 2~3px 数墨迹，免得把边框算进去
CHEVRON_CHECK = COLLAPSE_RECT.adjusted(3, 7, -3, -7)
CHEVRON_MIN_INK = 15

# 卡片正文的几何（和 `__paintCardBody` / `__paintColumn` 里的算法一致）
#
# `__paintColumn` 先 `fillRect(x, y + 7, 5, 5, color)` 画色块，然后才
# `y += SEC_H` 排明细 —— 所以色块在 BODY_TOP + 7，**不是**加过 SEC_H 的位置。
BODY_TOP = O.CARD_HEAD_H + 3
BODY_H = O.PANEL_H - BODY_TOP - 2
SPINNER_GROUP_H = 20 + 5 + 16
SPINNER_Y = BODY_TOP + max(0, (BODY_H - SPINNER_GROUP_H) // 2)
SPINNER_RECT = QRect(O.CARD_W // 2 - 10, SPINNER_Y, 20, 20)
WEAK_DOT_RECT = QRect(12, BODY_TOP + 7, 5, 5)
STRONG_DOT_RECT = QRect(160, BODY_TOP + 7, 5, 5)


def isActive(w, idx):
    slot = w.enemies[idx] if idx < len(w.enemies) else None

    return bool(slot and slot.get('id'))


# ------------------------------------------------------- 1. 复现本次崩溃
def testPendingSlotReproducesCrash():
    """只有 2 人时，idx=4 这张卡走 `__paintPending`

    2.2.55 就是在这一条路径上传了个 int 给 `__paintIconButton`，选人一开始
    5 格全空，浮窗一弹就 abort。
    """
    w = makeOverlay(count=2)

    check('2 人时第 3~5 格是空的',
          [isActive(w, i) for i in range(5)]
          == [True, True, False, False, False],
          str([isActive(w, i) for i in range(5)]))

    err = _tryCard(w, 4)
    check('空位格子（idx=4）整卡画一遍不抛异常', err is None, err or '')

    img = _cardImage(w, 4)
    ink = _ink(img, CHEVRON_CHECK)
    check('空位格子的收起键真的画出来了', ink >= CHEVRON_MIN_INK, str(ink))

    pen = _penColor(img, COLLAPSE_RECT)
    # 2.2.53 那个坑是「把令牌名当色值传」，箭头会画成纯黑
    check('空位格子的箭头不是纯黑', pen.lightness() > 100, pen.name())
    check('空位格子的箭头是 TEXT3',
          abs(pen.lightness() - O.TEXT3.lightness()) < 24,
          f'{pen.name()} vs {O.TEXT3.name()}')

    # 空格子没有刷新键（`__hitTest` 里也不给热区），这一带只该有底色
    check('空位格子不画刷新键',
          _countColor(img, REFRESH_RECT, O.SURFACE) > 0,
          str(_countColor(img, REFRESH_RECT, O.SURFACE)))


# ------------------------------------------------- 2. 阵容 0/1/3/5 全画
def testEverySlotEveryRoster():
    """0 / 1 / 3 / 5 人 × 5 个格子，整卡全部画一遍

    这条是给「以后改绘制签名漏改分支」兜底的：任何一个 (阵容, 格子) 组合
    走进没改过的旧调用，这里立刻红。
    """
    for count in (0, 1, 3, 5):
        w = makeOverlay(count=count)
        actives = [isActive(w, i) for i in range(5)]
        pending = [i for i in range(5) if not actives[i]]

        check(f'{count} 人时格子状态是对的',
              sum(actives) == count, str(actives))

        for idx in range(5):
            err = _tryCard(w, idx, step(idx))
            check(f'{count} 人 · 第 {idx + 1} 格整卡绘制', err is None,
                  err or '')

            # 画到该卡片自己的横向位置上，再按同样的偏移取墨迹
            img = _cardImage(w, idx, step(idx))
            shift = step(idx)
            ink = _ink(img, CHEVRON_CHECK.adjusted(shift, 0, shift, 0))

            check(f'{count} 人 · 第 {idx + 1} 格收起键有墨迹',
                  ink >= CHEVRON_MIN_INK, str(ink))

        # 空着的格子必须真的走了 pending 分支：正文区只有「—」，
        # 不会出现「他打不过」那一列的绿方块
        for idx in pending:
            shift = step(idx)
            img = _cardImage(w, idx, shift)
            dot = _countColor(img,
                              WEAK_DOT_RECT.adjusted(shift, 0, shift, 0),
                              O.OK)

            check(f'{count} 人 · 第 {idx + 1} 格是 pending（正文无绿方块）',
                  dot == 0, str(dot))


# --------------------------------------------- 3. 有人的卡三种内容态
def testActiveStates():
    """loading / ready / empty 三种内容态各画一遍

    `__paintCardBody` 三条分支的几何算法各不相同，画错一半不会有异常，
    只会画歪 —— 所以按像素断。
    """
    for count in (1, 3, 5):
        for state in ('loading', 'ready', 'empty'):
            w = makeOverlay(count=count)

            for enemy in w.enemies:
                if not enemy.get('id'):
                    continue

                enemy['state'] = state
                enemy['weak'] = list(WEAK_ROWS if state == 'ready' else [])
                enemy['strong'] = list(STRONG_ROWS if state == 'ready' else [])

            if state == 'loading':
                # 转圈的角度靠 loadingSince 算，固定下来结果才好断言
                import time
                w.loadingSince = time.time() - 0.3

            for idx in range(count):
                err = _tryCard(w, idx, step(idx))
                check(f'{count} 人 · {state} · 第 {idx + 1} 格绘制',
                      err is None, err or '')

            img = _cardImage(w, 0, 0)

            if state == 'ready':
                weakDot = _countColor(img, WEAK_DOT_RECT, O.OK)
                strongDot = _countColor(img, STRONG_DOT_RECT, O.DAN)
                check(f'{count} 人 · ready 画了「他打不过」绿方块',
                      weakDot >= 15, str(weakDot))
                check(f'{count} 人 · ready 画了「他压制」红方块',
                      strongDot >= 15, str(strongDot))
                check(f'{count} 人 · ready 时没有转圈',
                      _countColor(img, SPINNER_RECT, O.ACCENT) < 10,
                      str(_countColor(img, SPINNER_RECT, O.ACCENT)))
            elif state == 'loading':
                spin = _countColor(img, SPINNER_RECT, O.ACCENT)
                check(f'{count} 人 · loading 画了转圈', spin >= 10, str(spin))
                check(f'{count} 人 · loading 时没有表头色块',
                      _countColor(img, WEAK_DOT_RECT, O.OK) == 0,
                      str(_countColor(img, WEAK_DOT_RECT, O.OK)))
            else:
                check(f'{count} 人 · empty 两个色块都不画',
                      _countColor(img, WEAK_DOT_RECT, O.OK) == 0
                      and _countColor(img, STRONG_DOT_RECT, O.DAN) == 0,
                      f'{_countColor(img, WEAK_DOT_RECT, O.OK)} / '
                      f'{_countColor(img, STRONG_DOT_RECT, O.DAN)}')


# ------------------------------------------------------ 4. 折叠态全画
def testEveryBarEveryRoster():
    """折叠态的 pending 分支（`__paintBar` 里 `not active` 那段）

    2.2.55 那处漏改在展开态，但折叠条是同一套「空位也要有入口」的思路，
    一起扫一遍，别等下次才发现。
    """
    for count in (0, 1, 3, 5):
        w = makeOverlay(count=count, collapsed=True)

        for idx in range(5):
            shift = idx * (O.BAR_W + O.CARD_GAP)
            err = _tryBar(w, idx, shift)
            check(f'{count} 人 · 折叠第 {idx + 1} 条绘制', err is None,
                  err or '')

            img = _barImage(w, idx, shift)
            # 折线只占按钮中间一圈：往里收 3px、上下各收 11px
            rect = QRect(shift + EXPAND_RECT.left() + 3,
                         EXPAND_RECT.top() + 11,
                         EXPAND_RECT.width() - 6,
                         EXPAND_RECT.height() - 22)
            ink = _ink(img, rect)

            check(f'{count} 人 · 折叠第 {idx + 1} 条展开箭头有墨迹',
                  ink >= CHEVRON_MIN_INK, str(ink))

        # 空着的那几条：正文区只有「待锁定」，不该出现英雄头像的痕迹。
        # 这里只能弱断言（头像文件可能本来就不存在），所以换个角度：
        # 整条一定能画满底色，说明没画到一半跑掉。
        tail = 4 * (O.BAR_W + O.CARD_GAP)
        img0 = _barImage(w, 4, tail)
        rect = QRect(tail + 2, 2, O.BAR_W - 4, O.BAR_H - 4)
        filled = _countColor(img0, rect, O.SURFACE)
        check(f'{count} 人 · 折叠条底色铺满',
              filled > rect.width() * rect.height() * 0.6, str(filled))


# ------------------------------------------------ 5. paintEvent 的循环体
def testPaintEventLoop():
    """还原 `paintEvent` 的循环，5 张卡一次性画到同一张图上

    为什么不直接调 `w.paintEvent(...)`：它里面 `QPainter(self)` 依赖窗口
    后备缓冲，offscreen 下不稳（同 `grab()` 的坑）。这里复刻它的循环体 ——
    这正是崩溃栈里的 `paintEvent -> __paintCard -> __paintPending` 那条链。
    """
    for count in (0, 1, 3, 5):
        w = makeOverlay(count=count)

        err = _tryPaint(
            w, O.BASE_W, O.PANEL_H,
            lambda win, p: [win._BpOverlay__paintCard(
                p, i * (O.CARD_W + O.CARD_GAP), i)
                for i in range(O.CARD_COUNT)])
        check(f'{count} 人 · 展开态 5 张卡连着画', err is None, err or '')

        c = makeOverlay(count=count, collapsed=True)
        err = _tryPaint(
            c, O.BAR_TOTAL_W, O.BAR_H,
            lambda win, p: [win._BpOverlay__paintBar(
                p, i * (O.BAR_W + O.CARD_GAP), i)
                for i in range(O.CARD_COUNT)])
        check(f'{count} 人 · 折叠态 5 条连着画', err is None, err or '')

    # 5 张卡连画后，每张卡的最右都要有箭头（不能被后画的覆盖掉）
    w = makeOverlay(count=0)
    img = _paintInto(
        w, O.BASE_W, O.PANEL_H,
        lambda win, p: [win._BpOverlay__paintCard(
            p, i * (O.CARD_W + O.CARD_GAP), i) for i in range(O.CARD_COUNT)])

    inked = 0

    for i in range(O.CARD_COUNT):
        shift = i * (O.CARD_W + O.CARD_GAP)
        rect = CHEVRON_CHECK.adjusted(shift, 0, shift, 0)

        if _ink(img, rect) >= CHEVRON_MIN_INK:
            inked += 1

    check('5 个格子全空时 5 个收起键都在', inked == O.CARD_COUNT, str(inked))


# ------------------------------------------- 6. 静态签名审计（防下一次）
_QRECT_METHODS = {'adjusted', 'united', 'intersected', 'translated',
                  'normalized'}


def _looksLikeRect(expr):
    """这个实参能不能是 QRect

    能静态判断的直接判；判断不了的（普通函数调用）放行，只拦「明显是数字」
    的那一类 —— 本次崩溃传的正是 `x + w - HEAD_BTN - HEAD_BTN_INSET`。
    """
    if isinstance(expr, ast.Call):
        f = expr.func

        if isinstance(f, ast.Name):
            return f.id == 'QRect'

        if isinstance(f, ast.Attribute):
            return f.attr in _QRECT_METHODS

        return True

    if isinstance(expr, ast.Name):
        return 'rect' in expr.id.lower()

    if isinstance(expr, ast.Attribute):
        return 'rect' in expr.attr.lower()

    return False


def testSignaturesMatchCallSites():
    """`self.__x(...)` 的调用点和定义签名逐个对一遍

    光靠「画一遍」只能覆盖跑到的分支；签名对不上但分支没被画到，测试还是
    绿的 —— 这次的漏改就是这么活下来的。所以再加一道静态检查。
    """
    path = os.path.join(ROOT, 'app', 'view', 'bp_overlay.py')
    src = open(path, encoding='utf-8').read()
    tree = ast.parse(src)

    defs = {}

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith('__') and not node.name.endswith('__'):
                names = [a.arg for a in node.args.args]
                static = any(isinstance(d, ast.Name) and d.id == 'staticmethod'
                             for d in node.decorator_list)

                if not static and names and names[0] == 'self':
                    names = names[1:]

                defs[node.name] = (names, len(node.args.defaults), node.lineno)

    problems = []
    checked = 0

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        f = node.func

        if not (isinstance(f, ast.Attribute)
                and f.attr.startswith('__') and not f.attr.endswith('__')):
            continue

        if not isinstance(f.value, ast.Name) or f.value.id != 'self':
            continue

        if f.attr not in defs:
            continue

        checked += 1
        names, ndefaults, defline = defs[f.attr]
        total = len(names)
        required = total - ndefaults
        positional = len(node.args)

        if not required <= positional <= total:
            problems.append(
                f'L{node.lineno}: {f.attr} 传了 {positional} 个位置参数，'
                f'定义(L{defline})要 {required}~{total} 个')
            continue

        for i, arg in enumerate(names[:positional]):
            if arg == 'rect' and not _looksLikeRect(node.args[i]):
                problems.append(
                    f'L{node.lineno}: {f.attr} 的 `rect` 形参收到 '
                    f'`{ast.unparse(node.args[i])}`（不是 QRect）')

    check('私有方法调用点全部存在', checked > 40, str(checked))
    check('没有签名 / 类型不一致的调用点', not problems,
          '; '.join(problems))

    # 收起键在展开态有**两处**要画：有人的卡（`__paintCardHead`）和空位格子
    # （`__paintPending`）。2.2.55 只改了前者，后者传了 int。这两处的几何必须
    # 逐字一致 —— 只改一处就是本次崩溃。
    rects = _collapseRects(tree)
    check('收起键的两处绘制都传 QRect', len(rects) == 2, str(len(rects)))
    check('收起键两处用的几何完全一致', len(set(rects)) <= 1,
          ' vs '.join(sorted(set(rects))))


def _collapseRects(tree):
    """把 `__paintIconButton(..., f'collapse:{idx}', 'up')` 的 rect 实参
    源码形式全捞出来（逐字比，不看值）"""
    rects = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        f = node.func

        if not (isinstance(f, ast.Attribute)
                and f.attr == '__paintIconButton'):
            continue

        if not any(isinstance(a, ast.JoinedStr)
                   and 'collapse' in ast.unparse(a) for a in node.args):
            continue

        if len(node.args) < 2:
            rects.append('<缺少 rect 实参>')
            continue

        rects.append(ast.unparse(node.args[1]))

    return rects


def main():
    testPendingSlotReproducesCrash()
    testEverySlotEveryRoster()
    testActiveStates()
    testEveryBarEveryRoster()
    testPaintEventLoop()
    testSignaturesMatchCallSites()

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
