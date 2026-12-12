# coding:utf-8
"""空状态占位：面板不许「塌下去」

用户报的是「空状态这里会垮下去，有很多地方都是这样」：总览页右侧
`[04] 我的战绩` 有数据时约 318px、数据为空时整块塌到 113px，比同列的
`[05] 常用英雄` 矮一大截，下面的空白全跑到面板外面；左侧 `[03] 好友动态`
空时只有一行 60px 的文案。

根因：空状态原来是一个**固定高度**的 `QLabel`，直接 `addWidget` 进列表区，
而且空分支里没有 `addStretch` —— 面板被拉伸时它不长高，空文案贴在顶部。
现在统一换成 `components/states.py` 的三态控件（`expanding=True`），
用 `addWidget(state, 1)` 吃掉整个列表区。

这个文件锁死四件事：
  1. 空数据与有数据时，[03] / [04] / [05] 面板高度一致（±2px）
  2. 三态控件自己会「长高」（纵向 Expanding），文字落在正中
  3. 好友动态的 loading / 失败态存在且能被重试（不能显示成「还没有关注的人」）
  4. 生涯页逐场记录面板同样不塌

运行: python _dev_tests/test_empty_states.py
"""
import asyncio
import os
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QLabel,  # noqa: E402
                             QSizePolicy, QVBoxLayout, QWidget)

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402
from app.common.design_tokens import CARD_HEIGHT  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components import favorite_panel as FP  # noqa: E402
from app.components import player_card as PC  # noqa: E402
from app.components.states import (EmptyState, ErrorState,  # noqa: E402
                                   LoadingState)
from app.view import career_interface as CI  # noqa: E402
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
    """不读写用户真实 config.json。属性要缓存，否则 `get(cfg.x)` 和 connect
    拿到的不是同一个对象。"""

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


FAKE_NOTES = {
    'version': '26.23', 'date': '2026-11-18', 'url': '', 'fetchedAt': 0,
    'stale': False,
    'items': [{'kind': '英雄', 'name': '安妮', 'title': '安妮：t',
               'date': '2026-11-18', 'url': ''}] * 5,
}


def games(count):
    return [{'gameId': index, 'win': index % 2 == 0, 'remake': False,
             'kills': 3, 'deaths': 2, 'assists': 8, 'cs': 180, 'score': 6.5,
             'name': '经典', 'position': '中单', 'championName': '暗裔剑魔',
             'time': '2026-11-26 20:15',
             'timeStamp': 1764000000000 + index, 'queueId': 420}
            for index in range(count)]


def champions(count):
    return [{'name': f'英雄{index}', 'icon': '', 'total': 5, 'wins': 3}
            for index in range(count)]


def activity(count):
    return [{'puuid': f'P{index}', 'name': f'人{index}', 'tagLine': '1',
             'rankText': '黄金 Ⅰ 20LP', 'soloWins': 3, 'soloGames': 5,
             'kda': 3.0,
             'games': 10, 'streak': 2, 'queueLabel': '单双',
             'lastGameAt': 1764000000000 + index, 'recent': [], 'mate': None}
            for index in range(count)]


def friendEntries(count):
    return [{'puuid': f'P{index}', 'name': f'人{index}', 'tagLine': '1',
             'addedAt': 0} for index in range(count)]


# 整个模块都用假配置：这些用例会构造真正带信号的控件，绝不能让 `cfg.set`
# 落到用户真实的 config.json 上
CFG = FakeCfg(autoFollowGame=True, activitySortMode='auto')
mock.patch.object(OV, 'cfg', CFG).start()


def buildOverview(width=1280, height=826, full=False, friends=0,
                  withInfo=True):
    """造总览页：公告走假数据，关注名单走假数据，绝不联网 / 不碰真配置"""
    with mock.patch.object(OV, 'loadPatchNotes', return_value=FAKE_NOTES), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
            mock.patch('app.common.favorites.load',
                       return_value=friendEntries(friends)):
        view = OV.OverviewInterface()
        _widgets.append(view)
        view.resize(width, height)
        view.show()
        pump()

        if withInfo:
            view.updateInfo({
                'name': 'T', 'tagLine': '1',
                'games': {'games': games(20) if full else []},
                'champions': champions(8) if full else [],
                'rankTable': [],
            })
        pump()
    return view


def pump(times=8):
    for _ in range(times):
        app.processEvents()


def stateOf(layout):
    """列表区里的三态控件（没有就返回 None）"""
    for index in range(layout.count()):
        widget = layout.itemAt(index).widget()

        if isinstance(widget, (EmptyState, LoadingState, ErrorState)):
            return widget

    return None


print('三态控件的尺寸策略')
plain = EmptyState('空', '说明', height=0)
_widgets.append(plain)
check('默认纵向 Expanding', plain.sizePolicy().verticalPolicy()
      == QSizePolicy.Expanding,
      plain.sizePolicy().verticalPolicy())
fixed = EmptyState('空', '说明', height=0, expanding=False)
_widgets.append(fixed)
check('expanding=False 时是 Preferred', fixed.sizePolicy().verticalPolicy()
      == QSizePolicy.Preferred, fixed.sizePolicy().verticalPolicy())
check('height=0 不设最小高', plain.minimumHeight() == 0, plain.minimumHeight())

print('\n总览页：空 / 有数据面板高度一致')
for width, height in ((1280, 826), (1280, 720), (1440, 900), (1100, 700)):
    empty = buildOverview(width, height, full=False)
    full = buildOverview(width, height, full=True)

    for name, attr in (('[04] 我的战绩', '__recordsPanel'),
                       ('[03] 好友动态', '__todayPanel'),
                       ('[05] 常用英雄', '__champPanel')):
        emptyPanel = getattr(empty, f'_OverviewInterface{attr}')
        fullPanel = getattr(full, f'_OverviewInterface{attr}')
        check(f'{width}x{height} {name} 空态不塌（{emptyPanel.height()} vs '
              f'{fullPanel.height()}）',
              abs(emptyPanel.height() - fullPanel.height()) <= 2,
              f'{emptyPanel.height()} / {fullPanel.height()}')
        check(f'{width}x{height} {name} 空态高于最小高',
              emptyPanel.height() >= emptyPanel.minimumHeight(),
              emptyPanel.height())

print('\n总览页：空态内容占满列表区且居中')
view = buildOverview(1280, 826, full=False)
recordsPanel = view._OverviewInterface__recordsPanel
recordsBox = view._OverviewInterface__recordsBox
state = stateOf(recordsBox)
check('我的战绩空态是 EmptyState', isinstance(state, EmptyState),
      type(state).__name__)
check('空态文案沿用原来的话',
      state is not None and '这个模式下还没有对局记录' in state.title(),
      state.title() if state else None)

if state is not None:
    # 列表区可用高度 = 面板 - 标题行 30 - 底边 1 - 列表头 20 - 分页条 24
    available = recordsPanel.height() - 30 - 1 - 20 - 24
    check('空态吃掉整个列表区（不留死白）', state.height() >= available - 4,
          f'{state.height()} / {available}')
    def groupCenter(node):
        """「图标 + 标题 + 说明」整组的中线

        B5-4b 起状态可能带 64 圆图标：**居中说的是整组**，不是文字块。
        只量标题+说明会在有图标时偏下 38px（曾经的失败）。
        """
        labels = [node.findChild(QLabel, n) for n in
                  ('stateGlyph', 'stateTitle', 'stateHint')]
        shown = [l for l in labels if l is not None and l.isVisible()]

        if not shown:
            return node.height() / 2

        top = min(l.geometry().top() for l in shown)
        bottom = max(l.geometry().bottom() for l in shown)

        return (top + bottom) / 2

    center = groupCenter(state)
    check('空态整组（图标+文案）垂直居中',
          abs(center - state.height() / 2) <= 12,
          f'{center} vs {state.height() / 2}')
    check('空态没有固定高度（能被拉伸）', state.maximumHeight() != state.height(),
          f'max={state.maximumHeight()} h={state.height()}')

champBox = view._OverviewInterface__champBox
champState = stateOf(champBox)
check('[05] 常用英雄空态是 EmptyState', isinstance(champState, EmptyState),
      type(champState).__name__)
todayBox = view._OverviewInterface__todayBox
activityState = stateOf(todayBox)
check('[03] 好友动态空态是 EmptyState（没关注任何人）',
      isinstance(activityState, EmptyState), type(activityState).__name__)
view.close()

print('\n好友动态：loading / 失败 / 有数据 三态')


def buildActivityView(friends=3):
    with mock.patch.object(OV, 'loadPatchNotes', return_value=FAKE_NOTES), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
            mock.patch('app.common.favorites.load',
                       return_value=friendEntries(friends)):
        view = OV.OverviewInterface()
        _widgets.append(view)
        view.resize(1280, 826)
        view.show()
        pump()
    return view


async def scenario():
    view = buildActivityView(3)
    box = view._OverviewInterface__todayBox

    async def slowLoad(force=False):
        await asyncio.sleep(0.05)
        return activity(3)

    with mock.patch.object(OV, 'loadFriendActivities', slowLoad), \
            mock.patch('app.common.favorites.load',
                       return_value=friendEntries(3)):
        # 有名单 → 立刻是 loading 态，而不是「还没有关注的人」
        view._OverviewInterface__reloadActivity(force=True)
        pump(2)
        state = stateOf(box)
        check('首次加载显示 LoadingState', isinstance(state, LoadingState),
              type(state).__name__)
        check('loading 文案是「正在加载好友动态…」',
              state is not None and '正在加载好友动态' in state.title(),
              state.title() if state else None)
        panel = view._OverviewInterface__todayPanel
        check('loading 态吃掉整个列表区',
              state is not None
              and state.height() >= panel.height() - 30 - 1 - 24 - 4,
              f'{state.height()} / {panel.height()}')
        check('loading 纵向 Expanding',
              state is not None
              and state.sizePolicy().verticalPolicy() == QSizePolicy.Expanding)

        for _ in range(10):
            await asyncio.sleep(0.02)

        pump()
        rows = view._OverviewInterface__activityRows
        check('加载完成后是真实行', len(rows) == 3, len(rows))
        check('加载完成后不再是 loading',
              not isinstance(stateOf(box), LoadingState))

    # 失败路径：ErrorState + 重试
    async def boom(force=False):
        raise RuntimeError('LCU offline')

    view2 = buildActivityView(2)
    box2 = view2._OverviewInterface__todayBox

    with mock.patch.object(OV, 'loadFriendActivities', boom), \
            mock.patch('app.common.favorites.load',
                       return_value=friendEntries(2)):
        view2._OverviewInterface__reloadActivity(force=True)
        for _ in range(6):
            await asyncio.sleep(0.02)

        pump()
        error = stateOf(box2)
        check('拉失败时显示 ErrorState', isinstance(error, ErrorState),
              type(error).__name__)
        check('失败文案不是「还没有关注的人」',
              error is not None and '还没有关注' not in error.title(),
              error.title() if error else None)
        check('失败态带重试按钮',
              error is not None and error.retryButton().isVisible())
        check('失败态记录到 __activityError',
              bool(view2._OverviewInterface__activityError))

    # 没关注任何人：不发请求、不转圈
    view3 = buildActivityView(0)
    box3 = view3._OverviewInterface__todayBox
    called = []

    async def shouldNotRun(force=False):
        called.append(force)
        return []

    with mock.patch.object(OV, 'loadFriendActivities', shouldNotRun), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view3._OverviewInterface__reloadActivity(force=True)
        for _ in range(4):
            await asyncio.sleep(0.02)

        pump()
        check('没有关注的人时不发请求', not called, called)
        check('没有关注的人时是空态',
              isinstance(stateOf(box3), EmptyState),
              type(stateOf(box3)).__name__)
        check('空态不显示人数角标',
              not view3._OverviewInterface__activityCount.isVisible())


loop = asyncio.new_event_loop()
try:
    loop.run_until_complete(scenario())
finally:
    loop.close()

print('\n总览 [04]/[05]：未连接 / 加载中 / 真的没有 三态')
# 刚打开软件：数据还没到，客户端状态也还不知道 —— 不能直接说「没有对局记录」
bare = buildOverview(1280, 826, withInfo=False)
check('数据没到时不认为已加载', bare._OverviewInterface__infoLoaded is False)
recordsState = stateOf(bare._OverviewInterface__recordsBox)
check('[04] 未连接时是「还没连上客户端」',
      isinstance(recordsState, EmptyState)
      and '还没连上客户端' in recordsState.title(),
      recordsState.title() if recordsState else type(recordsState).__name__)
champState = stateOf(bare._OverviewInterface__champBox)
check('[05] 未连接时是「还没连上客户端」',
      isinstance(champState, EmptyState)
      and '还没连上客户端' in champState.title(),
      champState.title() if champState else type(champState).__name__)
check('[04] 未连接时不是转圈（没开客户端转圈是骗人的）',
      not isinstance(recordsState, LoadingState)
      and not isinstance(recordsState, ErrorState))

# 客户端连上了、数据还在路上 → 转圈
bare.setClientOnline(True)
pump()
recordsState = stateOf(bare._OverviewInterface__recordsBox)
champState = stateOf(bare._OverviewInterface__champBox)
check('[04] 已连接未加载时是 LoadingState',
      isinstance(recordsState, LoadingState),
      type(recordsState).__name__)
check('[04] 加载文案', recordsState is not None
      and '正在加载对局记录' in recordsState.title(),
      recordsState.title() if recordsState else None)
check('[05] 已连接未加载时是 LoadingState',
      isinstance(champState, LoadingState),
      type(champState).__name__)
check('[05] 加载文案', champState is not None
      and '正在加载常用英雄' in champState.title(),
      champState.title() if champState else None)
panel = bare._OverviewInterface__recordsPanel
check('loading 态吃掉整个列表区',
      recordsState is not None
      and recordsState.height() >= panel.height() - 30 - 1 - 20 - 24 - 4,
      f'{recordsState.height() if recordsState else 0} / {panel.height()}')

# 数据到了但确实没有对局 → 真空态（原来那句）
bare.updateInfo({'name': 'T', 'tagLine': '1', 'games': {'games': []},
                 'champions': [], 'rankTable': []})
pump()
recordsState = stateOf(bare._OverviewInterface__recordsBox)
check('数据到了但为空时是真空态',
      isinstance(recordsState, EmptyState)
      and '这个模式下还没有对局记录' in recordsState.title(),
      recordsState.title() if recordsState else None)
champState = stateOf(bare._OverviewInterface__champBox)
check('[05] 真空态', isinstance(champState, EmptyState)
      and '还没有英雄记录' in champState.title(),
      champState.title() if champState else None)

# 客户端中途断开 → 回到「还没连上」，数据也清掉（不能「未连接」配上一整套战绩）
# 先塞 3 行好友动态，验证断开时 [03] 也一起被清掉（只清 [04]/[05] 就会留下一列
# 「别人上一条连接时的近况」，看着像这些人在线）
bare._OverviewInterface__activity = activity(3)
bare._OverviewInterface__activityPager.setTotal(3)
pump()
check('断开前 [03] 有 3 行',
      len(bare._OverviewInterface__activityRows) == 3,
      len(bare._OverviewInterface__activityRows))

bare.setClientOnline(False)
pump()
recordsState = stateOf(bare._OverviewInterface__recordsBox)
check('断开后 [04] 回到「还没连上客户端」',
      isinstance(recordsState, EmptyState)
      and '还没连上客户端' in recordsState.title(),
      recordsState.title() if recordsState else type(recordsState).__name__)
check('断开后不再认为已加载',
      bare._OverviewInterface__infoLoaded is False)
check('断开后清掉了旧数据',
      not bare._OverviewInterface__games
      and not bare._OverviewInterface__records)

activityState = stateOf(bare._OverviewInterface__todayBox)
check('断开后 [03] 行清空',
      bare._OverviewInterface__activityRows == []
      and not bare._OverviewInterface__activity,
      len(bare._OverviewInterface__activityRows))
check('断开后 [03] 是 EmptyState（不是 loading、不是残留数据）',
      isinstance(activityState, EmptyState),
      type(activityState).__name__)
check('断开后 [03] 显示「还没连上客户端」',
      activityState is not None
      and '还没连上客户端' in activityState.title(),
      activityState.title() if activityState else None)
check('断开后 [03] 不是「还没有关注的人」（那是在说没关注）',
      activityState is not None and '还没有关注' not in activityState.title(),
      activityState.title() if activityState else None)
check('断开后 [03] 分页条回到 1 页',
      bare._OverviewInterface__activityPager.pageCount() == 1,
      bare._OverviewInterface__activityPager.pageCount())
check('断开不影响排序方式（本地配置）',
      bare.activitySortMode() in ('auto', 'manual'),
      bare.activitySortMode())

print('\n总览 [01] 我的生涯：断开归零 / 重连恢复')


def statValue(view, name):
    cell = getattr(view, f'_OverviewInterface{name}')
    label = cell.findChild(QLabel, 'statValue')
    return label.text() if label is not None else ''


def statHint(view, name):
    cell = getattr(view, f'_OverviewInterface{name}')
    label = cell.findChild(QLabel, 'statLabel')
    return label.text() if label is not None else ''


career = buildOverview(1280, 826, full=True)
check('[01] 有数据时近况不是 --',
      statValue(career, '__statRecent') not in ('', '--'),
      statValue(career, '__statRecent'))
check('[01] 右上角有时间戳',
      bool(career._OverviewInterface__careerMeta.text()),
      career._OverviewInterface__careerMeta.text())
check('[01] 有胜负记录',
      career._OverviewInterface__recentRecord is not None,
      career._OverviewInterface__recentRecord)

career.setClientOnline(False)
pump()
check('[01] 断开后近况回 --',
      statValue(career, '__statRecent') == '--',
      statValue(career, '__statRecent'))
check('[01] 断开后近况标签回「近况」',
      statHint(career, '__statRecent') == '近况',
      statHint(career, '__statRecent'))
for name in ('__statWinRate', '__statKda', '__statMmr'):
    check(f'[01] 断开后 {name} 回 --', statValue(career, name) == '--',
          statValue(career, name))
check('[01] 断开后胜负记录清空',
      career._OverviewInterface__recentRecord is None,
      career._OverviewInterface__recentRecord)
check('[01] 断开后不再显示「N 分钟前更新」',
      not career._OverviewInterface__careerMeta.text(),
      career._OverviewInterface__careerMeta.text())
check('[01] 断开后更新时间戳清空',
      career._OverviewInterface__careerUpdatedAt is None)
check('[05] 断开后标题行的「近 N 场」也清掉',
      not career._OverviewInterface__champCount.text(),
      career._OverviewInterface__champCount.text())

# 重连 + 再灌一次数据：必须能完整恢复（不能因为刚才清空就画不回来了）
career.setClientOnline(True)
career.updateInfo({'name': 'T', 'tagLine': '1',
                   'games': {'games': games(20)},
                   'champions': champions(8), 'rankTable': []})
pump()
check('[01] 重连后近况恢复',
      statValue(career, '__statRecent') not in ('', '--'),
      statValue(career, '__statRecent'))
check('[01] 重连后时间戳恢复',
      bool(career._OverviewInterface__careerMeta.text()),
      career._OverviewInterface__careerMeta.text())
check('[01] 重连后胜负记录恢复',
      career._OverviewInterface__recentRecord is not None,
      career._OverviewInterface__recentRecord)
check('[01] 重连后 [04] 也恢复',
      len(career._OverviewInterface__recordRows) > 0,
      len(career._OverviewInterface__recordRows))

print('\n关注侧栏空态（favorite_panel）')


def favoritesEntries(count):
    return [{'puuid': f'F{index}', 'name': f'人{index}', 'tagLine': '1',
             'addedAt': 0} for index in range(count)]


def buildFavorites(count):
    with mock.patch('app.common.favorites.load',
                    return_value=favoritesEntries(count)), \
            mock.patch.object(FP, 'connector', mock.MagicMock()):
        panel = FP.FavoritePanel()
        _widgets.append(panel)
        host = QWidget()
        _widgets.append(host)
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QWidget(), 1)
        layout.addWidget(panel)
        host.resize(1200, 760)
        host.show()
        pump()
    return panel


emptyPanel = buildFavorites(0)
fullPanel = buildFavorites(8)
check('关注侧栏空态不塌（高度与有人时一致）',
      abs(emptyPanel.height() - fullPanel.height()) <= 2,
      f'{emptyPanel.height()} / {fullPanel.height()}')
emptyHint = emptyPanel.hint
check('空态用的是三态控件', isinstance(emptyHint, EmptyState),
      type(emptyHint).__name__)
check('空态占满侧栏（不再是一行贴顶的文字）',
      emptyHint.height() >= emptyPanel.height() - 40,
      f'{emptyHint.height()} / {emptyPanel.height()}')
labels = [emptyHint.findChild(QLabel, n) for n in
          ('stateGlyph', 'stateTitle', 'stateHint')]
shown = [l for l in labels if l is not None and l.isVisible()]
center = ((min(l.geometry().top() for l in shown)
           + max(l.geometry().bottom() for l in shown)) / 2
          if shown else emptyHint.height() / 2)
check('侧栏空态整组（图标+文案）垂直居中',
      abs(center - emptyHint.height() / 2) <= 14,
      f'{center} vs {emptyHint.height() / 2}')
check('有人时不显示空态', not fullPanel.hint.isVisible())
check('有人时列表可见', fullPanel.scroll.isVisible())

print('\n对局信息页玩家卡（暂无战绩数据）')
cardData = {'name': '测试玩家', 'tagLine': '0001', 'championName': '暗裔剑魔',
            'rank': {'tier': '钻石', 'division': 'Ⅱ'}, 'winRate': 55,
            'kdaValue': 3.2, 'puuid': '', 'meta': {}, 'side': 'blue'}


def buildCard(gameList):
    card = PC.PlayerCard()
    _widgets.append(card)
    card.setData(dict(cardData, games=gameList))
    host = QWidget()
    _widgets.append(host)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(card)
    host.resize(400, 300)
    host.show()
    pump()
    return card


cardEmpty = buildCard([])
cardFull = buildCard([{'gameId': 1, 'win': True, 'kills': 3, 'deaths': 2,
                       'assists': 8, 'cs': 180, 'score': 6.5, 'name': '经典',
                       'position': '中单', 'championName': '暗裔剑魔',
                       'championIcon': '', 'icon': '',
                       'time': '2026-11-26 20:15',
                       'timeStamp': 1764000000000, 'queueId': 420,
                       'remake': False}] * 6)
check('无战绩的玩家卡高度不变（定高卡片，不塌）',
      cardEmpty.height() == cardFull.height(),
      f'{cardEmpty.height()} / {cardFull.height()}')
check('无战绩时卡片仍按设计稿 120 高',
      cardEmpty.height() == CARD_HEIGHT['normal'], cardEmpty.height())

print('\n生涯页：逐场记录空态不塌')
with mock.patch.object(CI, 'cfg', FakeCfg(careerGamesNumber=20)):
    careerEmpty = CI.CareerInterface()
    _widgets.append(careerEmpty)
    careerEmpty.resize(1280, 900)
    careerEmpty.setLoadingPageEnabled(False)
    careerEmpty.show()
    pump()
    careerEmpty._CareerInterface__applyModeGames([], [])
    pump()

    careerFull = CI.CareerInterface()
    _widgets.append(careerFull)
    careerFull.resize(1280, 900)
    careerFull.setLoadingPageEnabled(False)
    careerFull.show()
    pump()
    careerFull._CareerInterface__applyModeGames(games(20), champions(8))
    pump()

emptyPanel = careerEmpty.gamesPanel
fullPanel = careerFull.gamesPanel
check(f'逐场记录面板空态不塌（{emptyPanel.height()} vs {fullPanel.height()}）',
      abs(emptyPanel.height() - fullPanel.height()) <= 2,
      f'{emptyPanel.height()} / {fullPanel.height()}')

careerState = stateOf(careerEmpty.gamesBox)
check('逐场记录空态是 EmptyState', isinstance(careerState, EmptyState),
      type(careerState).__name__)
check('空态吃满面板主体',
      careerState is not None
      and careerState.height() >= emptyPanel.height() - 30 - 1 - 22 - 24 - 4,
      f'{careerState.height() if careerState else 0} / {emptyPanel.height()}')

careerEmpty._CareerInterface__renderChampions()
check('常用英雄空态是 EmptyState',
      isinstance(stateOf(careerEmpty.champBox), EmptyState),
      type(stateOf(careerEmpty.champBox)).__name__)
careerEmpty._CareerInterface__showModeLoading(1)
check('切模式时是 LoadingState',
      isinstance(stateOf(careerEmpty.gamesBox), LoadingState),
      type(stateOf(careerEmpty.gamesBox)).__name__)

print('\n生涯页：最近队友的加载 / 空态')
teamState = stateOf(careerEmpty.teamBox)
check('队友统计还没回来时是 LoadingState',
      isinstance(teamState, LoadingState), type(teamState).__name__)
careerEmpty._CareerInterface__teamLoading = False
careerEmpty._CareerInterface__renderTeammates()
teamState = stateOf(careerEmpty.teamBox)
check('统计完没有队友时是 EmptyState',
      isinstance(teamState, EmptyState), type(teamState).__name__)
check('队友空态文案带场次',
      teamState is not None and '没有重复队友' in teamState.title(),
      teamState.title() if teamState else None)

print('\n清理')
for widget in _widgets:
    widget.close()
    widget.deleteLater()
pump()
del _widgets[:]

print()
if _failures:
    print(f'{len(_failures)} 项失败: {_failures}')
    sys.exit(1)

print('全部通过')
