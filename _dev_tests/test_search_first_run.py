# coding:utf-8
"""战绩查询页「第一次查询」回归

背景（B5-4 抓到的线上 bug）：

    self.games = LifoQueue()        # __init__ 里是 asyncio.LifoQueue
    ...
    index = len(self.games)         # TypeError: 没有 __len__
    self.games.append(game)         # asyncio 队列也没有 append
    ...
    self.games[indices[i]]          # 更不可能下标取值

    clear(): self.games = []        # ← 切一次模式筛选会走到这里

所以症状是**「第一次查不出来，动一下下拉就好了」**：`clear()` 把它换成 list
之后一切正常。这种"自我掩盖"的 bug 比稳定崩溃难查得多。

**这三条必须在 `GamesTab()` 刚构造出来、没经过 `clear()` 的状态下跑** ——
如果用"先 clear 再 update"的顺序，这个 bug 永远测不出来（和 B5-3 那个
"fixture 不满、量出来的余量也是假的"是同一类错误）。

运行: python _dev_tests/test_search_first_run.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-sfr-')

import asyncio                                                  # noqa: E402

from PyQt5.QtWidgets import QApplication                        # noqa: E402

app = QApplication(sys.argv)

from app.common import skin                                     # noqa: E402
from app.common.qfluentwidgets import Theme, setTheme           # noqa: E402

setTheme(Theme.DARK, save=False)

skin.install()
skin.applyGlobal(app)

from app.common.config import cfg                               # noqa: E402
from app.common import favorites as favoritesMod                # noqa: E402
from app.common.design_tokens import color                      # noqa: E402
from app.view.search_interface import (GameTab, GamesTab,       # noqa: E402
                                       SearchInterface)

_failures = []
_widgets = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def game(index, queueId=420, win=True):
    return {
        'gameId': 5000 + index, 'queueId': queueId,
        'name': '单双排', 'win': win, 'remake': False,
        'kills': 3, 'deaths': 2, 'assists': 7,
        'championId': 103, 'championName': '九尾妖狐',
        'championIcon': '', 'position': 'MIDDLE',
        'shortTime': f'1{index}:00', 'time': '11-28 19:00',
        'duration': '30:00', 'durationSec': 1800,
    }


print('1) 刚构造、没经过 clear() 就调 updateQueueIdMap')

tab = keep(GamesTab())
tab.resize(160, 600)
tab.show()
app.processEvents()

check('__init__ 之后 self.games 就是 list（不是队列）',
      isinstance(tab.games, list), type(tab.games).__name__)
check('self.games 有 append', hasattr(tab.games, 'append'),
      [n for n in ('append', 'qsize', 'put_nowait') if hasattr(tab.games, n)])

games = [game(i) for i in range(3)]
raised = None

try:
    tab.updateQueueIdMap(games)
except Exception as e:                       # noqa: BLE001 —— 这里就是要抓它
    raised = e

check('updateQueueIdMap() 不抛（原 bug 就是这里 TypeError）',
      raised is None, repr(raised))

if raised is None:
    check('塞了 3 局之后 games 长度 = 3', len(tab.games) == 3, len(tab.games))
    check('-1 队列下标表 = [0,1,2]', tab.queueIdMap.get(-1) == [0, 1, 2],
          tab.queueIdMap.get(-1))


print('\n2) 连调两次：长度递增，不是覆盖')

before = len(tab.games)
tab.updateQueueIdMap([game(10), game(11)])

check('第二次追加后长度 = 5', len(tab.games) == 5, len(tab.games))
check('长度确实递增（不是每次重置）', len(tab.games) > before,
      f'{before} -> {len(tab.games)}')
check('第二次的两局下标是 3 / 4', tab.queueIdMap.get(-1)[-2:] == [3, 4],
      tab.queueIdMap.get(-1))

check('按下标取得到对象（prepareNextPage 就是这么用的）',
      tab.games[tab.queueIdMap[-1][2]]['gameId'] == 5002,
      tab.games[tab.queueIdMap[-1][2]].get('gameId'))


print('\n3) 一条完整的「首次查询」路径')

fresh = keep(GamesTab())
fresh.resize(160, 600)
fresh.show()
app.processEvents()

fresh.updateQueueIdMap([game(i) for i in range(3)])
app.processEvents()
fresh.showTheFirstPage()
app.processEvents()

check('第一次查询后停在 1 / 页码文案是 1',
      fresh.currentPageNum == 1 and fresh.pageLabel.text() == '1',
      (fresh.currentPageNum, fresh.pageLabel.text()))
cards = fresh.stackWidget.currentWidget().findChildren(GameTab)

check('列表页里真的建出了 3 张卡', len(cards) == 3, len(cards))
check('卡高锁死 54', all(c.height() == 54 for c in cards),
      sorted({c.height() for c in cards}))

print('窄档两行布局：名字 >=78 且两组控件互斥')



def row(width, narrow):
    tab = keep(GameTab({
        'gameId': 7000, 'queueId': 420, 'name': '排位赛 单双', 'win': True,
        'remake': False, 'kills': 3, 'deaths': 2, 'assists': 7,
        'championId': 103, 'championName': '正义巨像',
        'championIcon': '', 'position': 'MIDDLE',
        'shortTime': '18:00',
    }))
    tab.setNarrow(narrow)
    tab.resize(width, 54)
    tab.show()
    app.processEvents()
    return tab


narrow = row(148, True)
wide = row(299, False)

check('窄档名字宽 >= 78（硬指标）', narrow.nameLabel.width() >= 78,
      narrow.nameLabel.width())
check('窄档「正义巨像」不出现省略号', '…' not in narrow.nameLabel.text(),
      narrow.nameLabel.text())
check('窄档：右区隐藏 / 第二行显示 / 副行隐藏',
      (not narrow.rightCol.isVisible()) and narrow.line2.isVisible()
      and not narrow.subLabel.isVisible(),
      (narrow.rightCol.isVisible(), narrow.line2.isVisible(),
       narrow.subLabel.isVisible()))
check('窄档第二行有 KDA 和胜负',
      narrow.kdaText.text() == '3/2/7' and narrow.resultText.text() == '胜',
      (narrow.kdaText.text(), narrow.resultText.text()))

check('宽档：右区显示 / 第二行隐藏 / 副行显示',
      wide.rightCol.isVisible() and not wide.line2.isVisible()
      and wide.subLabel.isVisible(),
      (wide.rightCol.isVisible(), wide.line2.isVisible(),
       wide.subLabel.isVisible()))
check('两组互斥（任何时候只有一组可见）',
      narrow.rightCol.isVisible() != narrow.line2.isVisible()
      and wide.rightCol.isVisible() != wide.line2.isVisible(),
      'narrow/wide 各一组')

# 重开行：行底是中性灰 tint，胜负墨色压上去会变成「灰底上的一抹绿」。
# 文案本身是「重开」，没有胜负，所以这一档必须走中性墨色。
remakeTab = keep(GameTab({
    'gameId': 7001, 'queueId': 420, 'name': '排位赛 单双', 'win': True,
    'remake': True, 'kills': 0, 'deaths': 1, 'assists': 0,
    'championId': 103, 'championName': '正义巨像',
    'championIcon': '', 'position': 'MIDDLE', 'shortTime': '03:00',
}))
remakeSheet = remakeTab.resultLabel.styleSheet()
check('重开行的胜负文字走中性墨色（不是 winOnTint/lossOnTint）',
      remakeTab.resultText.text() == '重开'
      and color('textSub') in remakeSheet
      and color('winOnTint') not in remakeSheet
      and color('lossOnTint') not in remakeSheet,
      remakeSheet)

print('5) 历史查询上限 10 条')

page = keep(SearchInterface())
page.resize(1094, 720)
page.show()
app.processEvents()

for i in range(14):
    page._SearchInterface__addSearchHistroy(f'名字{i}')

raw = cfg.get(cfg.searchHistory) or ''
names = [t for t in raw.split(',') if t]

check('保存的历史最多 10 条', len(names) == 10, len(names))
check('最新的排最前', names[0] == '名字13', names[:2])
check('超出上限时丢的是最旧的', '名字3' not in names and '名字4' in names,
      names)

print('6) 关注满员 20')

entries = [{'puuid': f'PUUID-{i}', 'name': f'关注{i}', 'tagLine': f'000{i}'}
           for i in range(favoritesMod.MAX_COUNT)]
favoritesMod.save(entries)

check('存满 MAX_COUNT 条', len(favoritesMod.load()) == favoritesMod.MAX_COUNT,
      len(favoritesMod.load()))

newest = {'puuid': 'PUUID-NEW', 'name': '第21人', 'tagLine': '9999'}
favoritesMod.toggle(newest)
after = favoritesMod.load()

check('满员后再关注：总数仍是 20（不溢出）',
      len(after) == favoritesMod.MAX_COUNT, len(after))
check('满员后再关注：新的进来了',
      after[0]['puuid'] == 'PUUID-NEW', after[0]['puuid'])
check('满员后再关注：挤掉的是最旧的那条',
      all(item['puuid'] != 'PUUID-19' for item in after),
      [item['puuid'] for item in after[:3]])

print('7) 三处状态视觉统一（图标 64 / 标题 15 / 说明 12）')

from PyQt5.QtWidgets import QLabel                             # noqa: E402
from app.components.states import (EmptyState, ErrorState,     # noqa: E402
                                   LoadingState)
from app.view.search_interface import SearchEmptyState         # noqa: E402

#: 每个状态**该不该有**字形。B5-4b 之前这里只量尺寸：`_glyph` 恒
#: `setFixedSize(64,64)`，即使 `setVisible(False)`、文字为空也照样 64×64，
#: 于是「空/加载/出错」三组 9 条断言量的是隐藏空控件，永远绿。
#: 现在按各自的**设计意图**断言：空/错有字形，加载态反过来 —— 它已经有
#: 24px 转圈环，再有圆就是两个图标打架，所以它**必须是隐形的**。
STATES = [('SearchEmptyState', SearchEmptyState(), '⌕', True),
          ('EmptyState', EmptyState('a', 'b'), 'Ø', True),
          ('ErrorState', ErrorState(), '!', True),
          ('LoadingState', LoadingState(), '', False)]

for name, widget, expectGlyph, expectVisible in STATES:
    # SearchEmptyState 还带 kbd 提示 + 历史胶囊，正常内容要 300+ 才排得开，
    # 在 200 高会被判进紧凑档（那是正确行为）—— 所以按它在页面里的真实高度来量
    widget.resize(400, 520 if name == 'SearchEmptyState' else 200)
    widget.show()
    app.processEvents()

    glyph = widget.findChild(QLabel, 'stateGlyph')
    title = widget.findChild(QLabel, 'stateTitle')
    hint = widget.findChild(QLabel, 'stateHint')

    # QSS 的 font-size 要等 polish 之后才落到 fontInfo 上，不 ensurePolished
    # 读到的是 -1（"没设过字号"），会误判成不达标
    for label in (glyph, title, hint):
        if label is not None:
            label.ensurePolished()

    def sizeOf(label):
        if label is None:
            return None
        size = label.fontInfo().pixelSize()
        return size if size > 0 else label.font().pixelSize()

    if expectVisible:
        check(f'{name}: 字形可见且非空（{expectGlyph}）',
              glyph is not None and glyph.isVisible()
              and glyph.text() == expectGlyph,
              None if glyph is None else (glyph.isVisible(), glyph.text()))
        check(f'{name}: 图标 64x64',
              glyph is not None and (glyph.width(), glyph.height()) == (64, 64),
              None if glyph is None else (glyph.width(), glyph.height()))
    else:
        # 反向断言：这一档**不该**看得见图标
        check(f'{name}: 不给字形（用转圈，不是空图标）',
              glyph is not None and (not glyph.isVisible()) and not glyph.text(),
              None if glyph is None else (glyph.isVisible(), glyph.text()))

    check(f'{name}: 标题 15px', sizeOf(title) == 15, sizeOf(title))
    check(f'{name}: 说明 12px', sizeOf(hint) == 12, sizeOf(hint))

# 两档缩放（B5-4b 返工）：高 ≥170 用 64 圆，<170 缩到 40 —— **不隐藏**。
# 1280×720 是文档里的最小档、也是主流笔记本尺寸，那一档状态区只有 131px，
# 图标整个消失等于「常见分辨率下空态退化成一段文字」。
print()
print('状态图标两档缩放（矮条缩小，不消失）')

#: 每档用**这一页真实会出现的高度**，不是拍一个看着顺眼的数：
#:   EmptyState —— 总览 [05] 在 1280×720 时状态区 131（最矮的一处）；
#:                  [04] 在 1440×900 时 489。
#:   ErrorState —— 正常档内容最小高 191（多一行 24px 重试按钮），所以它
#:                  的「64 档」起点是 191 而不是 170；生产里最矮的一次是
#:                  总览好友动态失败态 168。
#: 三档：正常 64 / 紧凑 40 / 极紧 32（阈值 150 与 `_glyphCut`）
TIERS = {'EmptyState': ((185, 64, 24), (168, 40, 12), (131, 32, 8)),
         'ErrorState': ((191, 64, 24), (168, 40, 12), (131, 32, 8))}

for name, factory in (('EmptyState', lambda: EmptyState('标题', '说明', height=0)),
                      ('ErrorState', lambda: ErrorState('标题', '说明', height=0))):
    for height, size, margin in TIERS[name]:
        widget = factory()
        widget.resize(400, height)
        widget.show()
        app.processEvents()
        glyph = widget.findChild(QLabel, 'stateGlyph')
        glyph.ensurePolished()
        box = (glyph.width(), glyph.height()) if glyph else (0, 0)
        top = widget.layout().contentsMargins().top() if widget.layout() else -1

        check(f'{name} h={height}: 图标 {size} 且**可见**',
              glyph is not None and glyph.isVisible() and box == (size, size),
              (glyph.isVisible() if glyph else None, box))
        check(f'{name} h={height}: 上下留白 {margin}', top == margin, top)

        # `SetNoConstraint` 的代价：控件可以比内容矮，内容会被静默裁掉。
        # 这两条就是兜这个的 —— 判据是布局自己算出来的内容最小高。
        ink = widget.layout().minimumSize().height()
        check(f'{name} h={height}: 内容不溢出（{ink} <= {height}）',
              ink <= widget.height(), f'{ink} vs {widget.height()}')

    # 构造完不 resize：规则只在 resizeEvent 里跑，图标不该被提前藏掉
    fresh = factory()
    glyph = fresh.findChild(QLabel, 'stateGlyph')
    check(f'{name} 未 resize 时图标不被隐藏',
          glyph is not None and not glyph.isHidden() and glyph.width() in (32, 40, 64),
          None if glyph is None else (glyph.isHidden(), glyph.width()))

# 切换点两侧都不许裁：正常档在「刚好到切换点」时放得下，矮一像素切到
# 紧凑档后更放得下。任何一次改字号/加文案都会把这条顶红。
print()
print('切换点两侧都不裁')

for name, factory in (('EmptyState', lambda: EmptyState('标题', '说明', height=0)),
                      ('ErrorState', lambda: ErrorState('标题', '说明', height=0))):
    probe = factory()
    probe.resize(400, 200)
    probe.show()
    app.processEvents()
    cut = probe._glyphCut

    for height, tag in ((cut, '切换点(正常档)'), (cut - 1, '切换点-1(紧凑档)')):
        widget = factory()
        widget.resize(400, height)
        widget.show()

        for _ in range(4):
            app.processEvents()

        ink = widget.layout().minimumSize().height()
        check(f'{name} h={height} {tag}: 内容不溢出（{ink} <= {height}）',
              ink <= height, f'{ink} vs {height}')

    # `_glyphCut` 不能取决于「第一次 resize 时多高」：先量矮的、再量高的，
    # 切换点必须一样（量之前先回正常档，这是实现里的顺序堵法）
    shaky = factory()
    shaky.resize(400, 131)
    shaky.show()

    for _ in range(4):
        app.processEvents()

    lowCut = shaky._glyphCut
    shaky.resize(400, 320)

    for _ in range(4):
        app.processEvents()

    check(f'{name} 切换点不依赖首次 resize（{lowCut} == {shaky._glyphCut}）',
          lowCut == shaky._glyphCut, f'{lowCut} -> {shaky._glyphCut}')

print()

if _failures:
    print(f'断言 {len(_failures)} 条失败: {_failures}')
    sys.exit(1)

print('首次查询路径全部通过')
