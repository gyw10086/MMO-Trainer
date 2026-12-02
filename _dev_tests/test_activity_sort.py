# coding:utf-8
"""好友动态：手动排序 / 自动排序

需求原话：「好友动态我希望可以给他做一个手动排序和自动排序功能。」

三块要锁死的东西：

1. **聚合口径给排序用的字段** —— `summarizeActivity()` 要带 `lastGameAt`
   （最近一局的毫秒时间戳），而且 SGP（int `gameCreation`）与 LCU
   （ISO 字符串 `gameCreationDate`）混在一起时不能抛 TypeError。
2. **自动排序的次序** —— 最近一局 → 连胜/连败绝对值 → KDA → 名字，
   而且**只影响显示**，不许动 favorites 文件。
3. **手动排序的写回** —— 写回的是跨页的**全量**顺序；未知 puuid 忽略、
   名单里没提到的追加在末尾（宁可顺序不完美，不能把人弄丢）。
4. **交互不许被破坏** —— 点整行进他的生涯、点小棋看那一局，两个动作不能
   因为加了 ↑↓ 而打架。

运行: python _dev_tests/test_activity_sort.py
"""
import os
import sys
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QPoint, Qt  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.common import favorites as favoritesMod  # noqa: E402
from app.components.friend_activity import summarizeActivity  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402

_failures = []
_widgets = []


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
    """不读写用户真实 config.json（属性必须缓存：`get` 与 `connect` 要拿到
    同一个对象）"""

    def __init__(self, **values):
        self._values = values
        self.written = {}

    def __getattr__(self, name):
        item = _Item(self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        item.value = value
        self.written[item] = value


FAKE_NOTES = {
    'version': '26.23', 'date': '2026-11-18', 'url': '', 'fetchedAt': 0,
    'stale': False,
    'items': [{'kind': '英雄', 'name': '安妮', 'title': 't', 'date': '',
               'url': ''}] * 5,
}


def sgpGame(puuid, stamp, win=True, championId=1):
    """SGP 形状：participant 是扁平的，`gameCreation` 是 int 毫秒"""
    return {
        'gameId': stamp,
        'gameCreation': stamp,
        'queueId': 420,
        'participants': [
            {'puuid': puuid, 'teamId': 100, 'championId': championId,
             'championName': '英雄', 'kills': 5, 'deaths': 2, 'assists': 8,
             'win': win},
            {'puuid': 'OTHER', 'teamId': 100, 'championId': 2,
             'championName': '路人', 'kills': 1, 'deaths': 1, 'assists': 1,
             'win': win},
        ],
    }


def lcuGame(puuid, isoDate, win=True, championId=1):
    """LCU 形状：`stats` 里套一层、`gameCreationDate` 是 ISO 字符串"""
    return {
        'gameId': 1,
        'gameCreationDate': isoDate,
        'queueId': 420,
        'participants': [
            {'puuid': puuid, 'teamId': 100, 'championId': championId,
             'championName': '英雄', 'stats': {'win': win, 'kills': 5,
                                               'deaths': 2, 'assists': 8}},
        ],
    }


print('summarizeActivity：lastGameAt')

# 同一份数据里 SGP 的 int 与 LCU 的 ISO 字符串混在一起：原来直接比较会
# TypeError: '<' not supported between 'int' and 'str'
mixed = summarizeActivity([
    sgpGame('P', 1700000000000),
    lcuGame('P', '2023-11-01T12:00:00.000Z'),
    lcuGame('P', '2023-10-01T12:00:00.000Z'),
], None, 'P', {'name': '甲', 'tagLine': '1'})
check('混着两种时间戳不抛异常', mixed is not None)
check('lastGameAt 取最新一局', mixed['lastGameAt'] == 1700000000000,
      mixed['lastGameAt'])
check('两种时间戳能放在一起比大小',
      mixed['recent'] and len(mixed['recent']) == 3, len(mixed['recent']))

isoOnly = summarizeActivity([
    lcuGame('P', '2026-11-25T12:00:00.000Z'),
    lcuGame('P', '2026-11-26T12:00:00.000Z'),
], None, 'P', {})
check('只有 ISO 字符串时能解析出时间戳', isoOnly['lastGameAt'] > 1764000000000,
      isoOnly['lastGameAt'])

empty = summarizeActivity([], None, 'P', {})
check('没有对局时 lastGameAt = 0', empty['lastGameAt'] == 0,
      empty['lastGameAt'])

print('\nfavorites.reorder：不许弄丢人')
with patch.object(favoritesMod, 'cfg',
                  FakeCfg(favoritePlayers='[]')):
    favoritesMod.save([
        {'puuid': 'A', 'name': '甲', 'tagLine': ''},
        {'puuid': 'B', 'name': '乙', 'tagLine': ''},
        {'puuid': 'C', 'name': '丙', 'tagLine': ''},
    ])
    result = favoritesMod.reorder(['C', 'A', 'B'])
    check('按给定顺序重排',
          [item['puuid'] for item in result] == ['C', 'A', 'B'],
          [item['puuid'] for item in result])
    check('落盘了', [item['puuid'] for item in favoritesMod.load()]
          == ['C', 'A', 'B'],
          [item['puuid'] for item in favoritesMod.load()])

    result = favoritesMod.reorder(['B', 'GHOST', 'A'])
    check('未知 puuid 被忽略（不新增人）',
          [item['puuid'] for item in result] == ['B', 'A', 'C'],
          [item['puuid'] for item in result])
    check('名单里没提到的追加在末尾、没有丢人',
          sorted(item['puuid'] for item in result) == ['A', 'B', 'C'],
          [item['puuid'] for item in result])

    result = favoritesMod.reorder([])
    check('空顺序等于原样返回', len(result) == 3, len(result))


# ---------------------------------------------------------------- 造页面
PEOPLE = [
    {'puuid': 'p1', 'name': '甲', 'lastGameAt': 3000, 'streak': 2, 'kda': 5.0},
    {'puuid': 'p2', 'name': '乙', 'lastGameAt': 2000, 'streak': -3, 'kda': 1.0},
    {'puuid': 'p3', 'name': '丙', 'lastGameAt': 2000, 'streak': 1, 'kda': 9.0},
    {'puuid': 'p4', 'name': '丁', 'lastGameAt': 2000, 'streak': -3, 'kda': 10.0},
    {'puuid': 'p5', 'name': 'Epsilon', 'lastGameAt': 0, 'streak': 0, 'kda': 0.0},
    {'puuid': 'p6', 'name': 'Alpha', 'lastGameAt': 0, 'streak': 0, 'kda': 0.0},
]

# 自动排序的期望次序：
#   最近一局 3000 → p1
#   最近一局 2000 里按 |连胜| 倒序：p4/p2（3）在 p3（1）前面；
#   p4/p2 的 |连胜| 一样，再按 KDA 倒序 → p4(10.0) 在 p2(1.0) 前
#   最近一局 0 的两个按名字 → Alpha 在 Epsilon 前
AUTO_ORDER = ['p1', 'p4', 'p2', 'p3', 'p6', 'p5']
MANUAL_START = ['p5', 'p3', 'p1', 'p6', 'p2', 'p4']


def summary(person):
    return {
        'puuid': person['puuid'], 'name': person['name'], 'tagLine': '1',
        'profileIconId': 0, 'avatar': '', 'rankText': '黄金 Ⅰ 20LP',
        'soloWins': 3, 'soloGames': 5, 'kda': person['kda'], 'games': 10,
        'streak': person['streak'], 'queueLabel': '单双',
        'lastGameAt': person['lastGameAt'], 'recent': [], 'mate': None,
    }


def build(mode='auto'):
    # 假的配置项在整个模块里生效（不是在 with 里临时换一下）：`__setActivitySortMode`
    # 里会 `cfg.set(...)` 落盘，patched 范围一旦结束，那一次 set 就会去写用户真实的
    # config.json —— 这是绝对不能发生的
    CFG.activitySortMode.value = mode
    CFG.written.clear()

    with mock.patch.object(OV, 'loadPatchNotes', return_value=FAKE_NOTES), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)):
        view = OV.OverviewInterface()
        _widgets.append(view)
        view.resize(1280, 826)
        view.show()

        for _ in range(6):
            app.processEvents()

    view.fakeCfg = CFG
    return view


def feed(view, order):
    """把某一份顺序直接灌进去（不联网）"""
    byPuuid = {person['puuid']: summary(person) for person in PEOPLE}
    view._OverviewInterface__activity = [byPuuid[key] for key in order]
    view._OverviewInterface__activityPager.setPerPage(2)
    view._OverviewInterface__activityPager.setTotal(len(order))
    view._OverviewInterface__renderActivity()
    for _ in range(4):
        app.processEvents()


def rowPuuid(row):
    return row.summary.get('puuid')


# 整个模块都用假配置 + 空关注名单：不联网、不读写用户真实 config.json
CFG = FakeCfg(autoFollowGame=True, activitySortMode='auto')
_patchers = [
    mock.patch.object(OV, 'cfg', CFG),
    mock.patch.object(favoritesMod, 'cfg', FakeCfg(favoritePlayers='[]')),
    mock.patch('app.common.favorites.load', return_value=[]),
]

for _patcher in _patchers:
    _patcher.start()


print('\n自动排序')
view = build('auto')
check('默认排序方式是自动', view.activitySortMode() == 'auto',
      view.activitySortMode())

feed(view, ['p5', 'p3', 'p1', 'p6', 'p2', 'p4'])
ordered = [item['puuid'] for item in view._OverviewInterface__orderedActivity()]
check('自动排序次序符合规则', ordered == AUTO_ORDER, ordered)
check('自动排序不改 self.__activity（不动 favorites 顺序）',
      [item['puuid'] for item in view._OverviewInterface__activity]
      == MANUAL_START,
      [item['puuid'] for item in view._OverviewInterface__activity])
check('自动排序后第一页显示前两人',
      [rowPuuid(row) for row in view._OverviewInterface__activityRows]
      == AUTO_ORDER[:2],
      [rowPuuid(row) for row in view._OverviewInterface__activityRows])

rows = view._OverviewInterface__activityRows
check('自动模式下 ↑↓ 列隐藏',
      all(not row.moveColumn().isVisible() for row in rows))
check('自动模式下不显示「手动排序」提示',
      not view._OverviewInterface__sortHint.isVisible())

print('\n手动排序')
view = build('auto')
feed(view, MANUAL_START)
view._OverviewInterface__setActivitySortMode('manual')
for _ in range(4):
    app.processEvents()

check('切到手动后模式生效', view.activitySortMode() == 'manual',
      view.activitySortMode())
check('模式写回配置', view.fakeCfg.written.get(view.fakeCfg.activitySortMode)
      == 'manual', view.fakeCfg.written)
check('手动模式下右上角有「手动排序」提示',
      view._OverviewInterface__sortHint.isVisible())
check('手动排序保持 favorites 顺序',
      [item['puuid'] for item in view._OverviewInterface__orderedActivity()]
      == MANUAL_START,
      [item['puuid'] for item in view._OverviewInterface__orderedActivity()])

rows = view._OverviewInterface__activityRows
check('手动模式下 ↑↓ 列显示',
      all(row.moveColumn().isVisible() for row in rows))
check('第一个人 ↑ 置灰',
      not rows[0].moveColumn().upButton().isEnabled())
check('第二个人 ↑ 可点',
      rows[1].moveColumn().upButton().isEnabled())

# 点「第二个人」的 ↑：应该和第一个换位，并写回全量顺序
saved = []


def record(puuids):
    saved.append(list(puuids))
    return []


with mock.patch.object(OV.favorites, 'reorder', record):
    QTest.mouseClick(rows[1].moveColumn().upButton(), Qt.LeftButton)
    for _ in range(4):
        app.processEvents()

check('写回的是全量顺序（不是当前页）',
      saved and len(saved[0]) == len(MANUAL_START), saved)
check('上移一位生效',
      saved and saved[0][:2] == ['p3', 'p5'], saved[0][:3] if saved else None)
check('重排后第一页跟着变',
      [rowPuuid(row) for row in view._OverviewInterface__activityRows]
      == ['p3', 'p5'],
      [rowPuuid(row) for row in view._OverviewInterface__activityRows])

print('\n跨页手动排序')
view = build('manual')
feed(view, MANUAL_START)
for _ in range(4):
    app.processEvents()

pager = view._OverviewInterface__activityPager
check('每页 2 人', pager.perPage() == 2, pager.perPage())
check('停在第 1 页', pager.currentPage() == 0, pager.currentPage())

rows = view._OverviewInterface__activityRows
saved = []

with mock.patch.object(OV.favorites, 'reorder', record):
    # 第 1 页第 2 个人下移 → 落到第 2 页第 1 位，视图要跟过去
    QTest.mouseClick(rows[1].moveColumn().downButton(), Qt.LeftButton)
    for _ in range(4):
        app.processEvents()

check('跨页移动写回全量顺序',
      saved and saved[0] == ['p5', 'p1', 'p3', 'p6', 'p2', 'p4'],
      saved[0] if saved else None)
check('视图跟到第 2 页', pager.currentPage() == 1, pager.currentPage())
check('移动的那个人在第 2 页第一位',
      rowPuuid(view._OverviewInterface__activityRows[0]) == 'p3',
      rowPuuid(view._OverviewInterface__activityRows[0]))

print('\n排序菜单')
view = build('auto')
feed(view, MANUAL_START)
menu = view._OverviewInterface__buildSortMenu()
actions = [action for action in menu.actions() if not action.isSeparator()]
texts = [action.text() for action in actions]
check('菜单三项（自动 / 手动 / 刷新）', len(actions) == 3, texts)
check('菜单项文案', texts == ['自动排序', '手动排序', '刷新好友动态'],
      texts)
check('自动项勾选（当前 auto）',
      actions[0].isCheckable() and actions[0].isChecked())
check('手动项未勾选', actions[1].isCheckable() and not actions[1].isChecked())

actions[1].trigger()
for _ in range(4):
    app.processEvents()
check('点「手动排序」切换模式', view.activitySortMode() == 'manual',
      view.activitySortMode())

menu = view._OverviewInterface__buildSortMenu()
actions = [action for action in menu.actions() if not action.isSeparator()]
check('切换后勾选态跟着变',
      (not actions[0].isChecked()) and actions[1].isChecked())

print('\n点击不打架')
view = build('manual')
feed(view, MANUAL_START)
rows = view._OverviewInterface__activityRows
career = []
rows[0].careerRequested.connect(career.append)

QTest.mouseClick(rows[0].moveColumn().downButton(), Qt.LeftButton)
for _ in range(4):
    app.processEvents()
check('点 ↑↓ 不会同时进生涯', not career, career)

rows = view._OverviewInterface__activityRows
first = rowPuuid(rows[0])
career = []
rows[0].careerRequested.connect(career.append)
QTest.mouseClick(rows[0], Qt.LeftButton, pos=QPoint(60, 28))
check('点整行仍然进生涯', career == [first], career)

print('\n清理')
for widget in _widgets:
    widget.close()
    widget.deleteLater()
app.processEvents()
del _widgets[:]

print()
if _failures:
    print(f'{len(_failures)} 项失败: {_failures}')
    sys.exit(1)

print('全部通过')
