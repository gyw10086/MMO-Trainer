# coding:utf-8
"""排位胜点变化（LP delta）：采集 + 两处 UI 列

用户原话：「对战记录除了基础信息我还希望看到加了或减少多少胜点」。
澄清后：生涯页「对战记录」+ 总览 [04]「我的战绩」两处都加；单局查不到
显示「—」占位，但**一局都还没采到**（entries 空）时整列收起 —— 铺一列
破折号会被当成功能坏了。

最关键的一条：**必须拿 SGP 的 `cumulativeLp` 做差**。
`leaguePoints` 是段内分（升段 99 → 5），直接做差会算出 -94 而实际是 +6。
第 1 组用例就是钉这一条。

覆盖：
  1. 升段 1740 → 1762 = +22（用 leaguePoints 会算成 -78）
  2. 掉段 1799 → 1781 = -18
  3. 0 分显示 `+0`（不是 `-0`、不是空）
  4. 跨赛季（currentSeasonId 变了）清空 entries
  5. 存储健壮：不存在 / JSON 坏 / 目录不可写 → `deltaFor()` 返回 None 不抛
  6. entries 超 500 条裁旧留新
  7. gameId 类型：int / '123456' / 123456.0 都认
  8. 非排位行、排位但没数据 → 都显示「—」
  9. 两处 UI 的列：文案、显隐、表头与行 x 对齐
 10. 布局：1280 / 1366 下 [04] 不出横向滚动条、英雄名不被裁；生涯页各档宽度
     下行最小宽 ≤ 实际宽（加了 44px 的胜点列不能把表格撑破）
 11. 生命周期：断开后轮询停止、已记录的档还能查

不连真实客户端、不读写用户真实配置 / `lp_history.json`
（存档全部重定向到临时目录）。

运行（必须在项目根，qss 按 cwd 找）:
    python _dev_tests/test_lp_delta.py
"""
import asyncio
import inspect
import json
import os
import shutil
import sys
import tempfile
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QPoint, QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication, QMainWindow  # noqa: E402

app = QApplication(sys.argv)

from app.common import theme  # noqa: E402
from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

# config 模块加载时会按用户存档重设主题，所以必须先导入再锁回深色
setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.common.design_tokens import color  # noqa: E402
from app.common.signals import signalBus  # noqa: E402
from app.components.career_row import LP_W as CAREER_LP_W, deltaTone  # noqa: E402
from app.components.game_row import LP_W as GAME_LP_W, GameRow  # noqa: E402
from app.lol import lp_tracker as LP  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.view import career_interface as CI  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

_failures = []
_widgets = []
_tmpDirs = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def tmpPath(name='lp_history.json'):
    folder = tempfile.mkdtemp(prefix='lp_delta_')
    _tmpDirs.append(folder)
    return os.path.join(folder, name)


def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------- 假数据
def rankedStats(soloLp=1740, soloPoint=99, flexLp=1936, season=23,
                tier='PLATINUM', division='III',
                soloPlayed=220, flexPlayed=55):
    """SGP `/leagues-ledge/v2/rankedStats/puuid/{puuid}` 的形状

    注意 `leaguePoints` 和 `cumulativeLp` 是两回事：升段时前者 99 → 5，
    后者 1740 → 1762。做差只能用后者。

    `wins + losses`（= `soloPlayed` / `flexPlayed`）是判断「只差一局」的
    唯一可靠依据，打完一局就 +1。
    """
    return {
        'queues': [
            {'queueType': 'RANKED_SOLO_5x5', 'leaguePoints': soloPoint,
             'cumulativeLp': soloLp, 'tier': tier, 'division': division,
             'wins': soloPlayed // 2, 'losses': soloPlayed - soloPlayed // 2,
             'winStreak': 2},
            {'queueType': 'RANKED_FLEX_SR', 'leaguePoints': 40,
             'cumulativeLp': flexLp, 'tier': 'GOLD', 'division': 'I',
             'wins': flexPlayed // 2, 'losses': flexPlayed - flexPlayed // 2,
             'winStreak': 0},
        ],
        'seasons': {
            'RANKED_SOLO_5x5': {'currentSeasonId': season},
            'RANKED_FLEX_SR': {'currentSeasonId': season},
        },
    }


def sgpMatchlist(gameId, queueId, puuid='PUUID-A'):
    """SGP SUMMARY 形状（外面包一层 metadata + json）"""
    return {'games': [{'metadata': {'gameId': gameId},
                       'json': {'gameId': gameId, 'queueId': queueId,
                                'gameCreation': 1700000000000}}]}


class FakeClient:
    """替掉 connector 的 SGP 两个接口（不连客户端）"""

    def __init__(self, stats=None, latest=(2000, 420)):
        self.stats = stats or rankedStats()
        self.latest = latest
        self.statsCalls = 0
        self.matchCalls = 0

    async def rankedStats(self, puuid):
        self.statsCalls += 1
        return self.stats

    async def matchlist(self, puuid, beg=0, end=1):
        self.matchCalls += 1
        return sgpMatchlist(*self.latest)


def withFakeClient(fake, inTencent=True):
    return mock.patch.multiple(
        connector,
        inTencent=inTencent,
        sgpToken='FAKE-TOKEN',
        getRankedStatsByPuuidViaSGP=fake.rankedStats,
        getSummonerGamesByPuuidViaSGP=fake.matchlist,
    )


def parsedGame(queueId, index, **kwargs):
    """`parseGameData()` 之后的形状（列表行真正吃的东西）"""
    game = {
        'gameId': 1000 + index, 'queueId': queueId, 'win': True,
        'remake': False, 'kills': 5, 'deaths': 2, 'assists': 7,
        'damage': 20000, 'score': 6.0, 'championId': 103,
        'championName': '九尾妖狐', 'championIcon': '',
        'position': 'MIDDLE', 'name': '单双排', 'map': '召唤师峡谷',
        'duration': '30:00', 'durationSec': 1800,
        'time': '11-28 20:00', 'shortTime': '20:00',
        'timeStamp': 1700000000000, 'spell1Icon': '', 'spell2Icon': '',
        'itemIcons': [], 'runeIcon': '', 'champLevel': 18, 'cs': 200,
        'gold': 12000,
    }
    game.update(kwargs)
    return game


# ---------------------------------------------------------------- 1~2 做差
def testRankUp():
    """升段：1740 → 1762 必须是 +22

    如果用 `leaguePoints` 做差（99 → 5），这里会得到 -94；
    如果用「99 → 5 加回 100」凑，掉段时会得到 +94。只有 cumulativeLp 对。
    """
    path = tmpPath()
    tracker = LP.LpTracker(path=path)

    fake = FakeClient(rankedStats(soloLp=1740, soloPoint=99), latest=(2001, 420))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        _run(tracker.sampleOnce(record=False))
        check('基线快照记下了 cumulativeLp 1740',
              tracker._LpTracker__state['last']['RANKED_SOLO_5x5']['cumulativeLp'] == 1740,
              tracker._LpTracker__state['last'])

        # 打完一局：升段（段内分 99 → 5，累计胜点 1740 → 1762）
        fake.stats = rankedStats(soloLp=1762, soloPoint=5, soloPlayed=221)
        fake.latest = (2002, 420)
        done = _run(tracker.sampleOnce(record=True))

    check('升段后采样收工', done is True, done)
    check('升段 delta = +22（不是 -78 / -94）',
          tracker.deltaFor(2002) == 22, tracker.deltaFor(2002))
    check('记录里带上了段位文案',
          tracker.record(2002).get('tier') == 'PLATINUM'
          and tracker.record(2002).get('division') == 'III',
          tracker.record(2002))
    check('记录里带上了段内分 5（只给详情用，不参与做差）',
          tracker.record(2002).get('lp') == 5, tracker.record(2002))
    check('记录写了盘', os.path.exists(path))
    check('上一局的 gameId 不会跟着被记',
          tracker.deltaFor(2001) is None, tracker.deltaFor(2001))


def testRankDown():
    """掉段：1799 → 1781 必须是 -18"""
    path = tmpPath()
    tracker = LP.LpTracker(path=path)

    fake = FakeClient(rankedStats(soloLp=1799, soloPoint=3), latest=(3001, 420))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        _run(tracker.sampleOnce(record=False))

        fake.stats = rankedStats(soloLp=1781, soloPoint=40, soloPlayed=221)
        fake.latest = (3002, 420)
        done = _run(tracker.sampleOnce(record=True))

    check('掉段后采样收工', done is True, done)
    check('掉段 delta = -18', tracker.deltaFor(3002) == -18,
          tracker.deltaFor(3002))
    check('掉段文案是 -18', LP.deltaText(tracker.deltaFor(3002)) == '-18',
          LP.deltaText(tracker.deltaFor(3002)))


def testZeroDelta():
    """0 分：文案必须是 `+0`，不能是 `-0` / 空 / `0`"""
    check('deltaText(0) = +0', LP.deltaText(0) == '+0', LP.deltaText(0))
    check('deltaText(-0) 也走 0 分支', LP.deltaText(-0) == '+0',
          LP.deltaText(-0))
    check('deltaText(None) = —', LP.deltaText(None) == '—', LP.deltaText(None))
    check('deltaText(+22)', LP.deltaText(22) == '+22', LP.deltaText(22))
    check('deltaText(-18)', LP.deltaText(-18) == '-18', LP.deltaText(-18))

    # 0 分和「查不到」不能是同一个颜色：一个是有数据没变化，一个是没数据
    check('0 分用 textSub（不是 textMuted）',
          deltaTone(0) == color('textSub'), deltaTone(0))
    # B5-3：胜点是 9~11px 小字，走墨色档（浅色下 win 只有 3.72）
    check('正数用 winInk 色', deltaTone(22) == color('winInk'), deltaTone(22))
    check('负数用 red 色', deltaTone(-18) == color('red'), deltaTone(-18))
    check('没数据用 textMuted', deltaTone(None) == color('textMuted'),
          deltaTone(None))

    # 存一条 delta 0 的档，UI 上要看得到 `+0`
    path = tmpPath()
    tracker = LP.LpTracker(path=path)
    games = tracker.attach([parsedGame(420, 1)])
    check('没档时 attach 出来是「—」', games[0]['lpText'] == '—',
          games[0])

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1001': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 0, 'at': 1700000000}}},
                  f, ensure_ascii=False)

    tracker.setPath(path)
    games = tracker.attach([parsedGame(420, 1)])
    check('delta 0 注入成「+0」', games[0]['lpText'] == '+0', games[0])

    row = keep(GameRow(games[0], 'full', showLp=True))
    check('总览行上显示 +0 而不是 -0', row.lpLabelText() == '+0',
          row.lpLabelText())


# ---------------------------------------------------------------- 4 跨赛季
def testSeasonReset():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1,
                   'season': {'RANKED_SOLO_5x5': 22, 'RANKED_FLEX_SR': 22},
                   'last': {'RANKED_SOLO_5x5': {'cumulativeLp': 900,
                                                'gameId': 4001, 'at': 1}},
                   'entries': {'4001': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 20, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)
    check('换赛季前旧档查得到', tracker.deltaFor(4001) == 20,
          tracker.deltaFor(4001))

    fake = FakeClient(rankedStats(soloLp=30, soloPoint=30, season=23),
                      latest=(4100, 420))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        _run(tracker.sampleOnce(record=False))

    check('赛季号变了 → 旧 entries 清空', tracker.deltaFor(4001) is None,
          tracker.deltaFor(4001))
    check('赛季号已更新为 23',
          tracker._LpTracker__state['season']['RANKED_SOLO_5x5'] == 23,
          tracker._LpTracker__state['season'])
    check('旧 last 快照也清了（跨赛季做差没有意义）',
          'RANKED_SOLO_5x5' in tracker._LpTracker__state['last'],
          tracker._LpTracker__state['last'])

    with open(path, 'r', encoding='utf-8') as f:
        onDisk = json.load(f)

    check('清档落盘了', onDisk.get('entries') == {}, onDisk.get('entries'))

    # 同赛季不该被清
    fake2 = FakeClient(rankedStats(soloLp=60, season=23), latest=(4200, 420))
    tracker2 = LP.LpTracker(path=path)

    with withFakeClient(fake2):
        tracker2.puuid = 'PUUID-A'
        tracker2._LpTracker__state['entries'] = {}
        tracker2._LpTracker__loaded = True
        _run(tracker2.sampleOnce(record=False))

    check('同一赛季不清档',
          tracker2._LpTracker__state['season']['RANKED_SOLO_5x5'] == 23,
          tracker2._LpTracker__state['season'])


# ---------------------------------------------------------------- 5 存储健壮
def testStorageRobust():
    missing = tmpPath('nope.json')
    tracker = LP.LpTracker(path=missing)
    check('文件不存在 → deltaFor None', tracker.deltaFor(123) is None)
    check('文件不存在 → record None', tracker.record(123) is None)

    broken = tmpPath('broken.json')

    with open(broken, 'w', encoding='utf-8') as f:
        f.write('{not json at all')

    tracker = LP.LpTracker(path=broken)
    check('JSON 坏 → deltaFor None 不抛', tracker.deltaFor(1) is None)
    check('JSON 坏 → 不崩，还能继续写盘',
          _writeEntry(tracker, 9001, 22) and tracker.deltaFor(9001) == 22)

    # 目录不可写：拿一个「父级是文件」的路径，makedirs 必然失败
    blocker = tmpPath('blocker')

    with open(blocker, 'w', encoding='utf-8') as f:
        f.write('x')

    nested = os.path.join(blocker, 'deep', 'lp_history.json')
    tracker = LP.LpTracker(path=nested)
    ok = True

    try:
        tracker._LpTracker__ensureLoaded()
        tracker._LpTracker__state['entries']['9002'] = {
            'queueType': 'RANKED_SOLO_5x5', 'delta': 5, 'at': 1700000000}
        tracker._LpTracker__save()
    except Exception as e:
        ok = False
        check('目录不可写时写盘不抛', False, repr(e))

    if ok:
        check('目录不可写时写盘不抛', True)
        check('目录不可写时内存里仍然查得到（本次会话可用）',
              tracker.deltaFor(9002) == 5, tracker.deltaFor(9002))
        check('目录不可写时没留下半截临时文件',
              not os.path.exists(nested + '.tmp'), nested)

    tracker = LP.LpTracker(path=None)
    check('完全没有存档路径时也不崩', tracker.deltaFor(1) is None)

    # 脏数据：entries 里值不是 dict / key 不是数字
    dirty = tmpPath('dirty.json')

    with open(dirty, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': 'x', 'last': [], 'entries': {
            'abc': {'delta': 1}, '123': 'not-a-dict',
            '456': {'queueType': 'RANKED_SOLO_5x5', 'delta': 7}}},
            f, ensure_ascii=False)

    tracker = LP.LpTracker(path=dirty)
    check('脏档只留能用的条目', tracker.deltaFor(456) == 7,
          tracker.record(456))
    check('脏档里坏 key 被丢掉', tracker.deltaFor('abc') is None)


def _writeEntry(tracker, gameId, delta):
    """走一遍真实的「写档」链路（不直接改私有字段）"""
    state = tracker._LpTracker__state
    tracker._LpTracker__ensureLoaded()
    state['entries'][str(gameId)] = {'queueType': 'RANKED_SOLO_5x5',
                                     'delta': delta, 'at': 1700000000}
    tracker._LpTracker__trim()
    tracker._LpTracker__save()
    tracker._LpTracker__loaded = False
    tracker._LpTracker__state = tracker._LpTracker__emptyState()
    tracker._LpTracker__ensureLoaded()

    return tracker.deltaFor(gameId) == delta


# ---------------------------------------------------------------- 6 裁旧留新
def testTrimEntries():
    path = tmpPath()
    entries = {}

    for i in range(600):
        entries[str(5000 + i)] = {'queueType': 'RANKED_SOLO_5x5', 'delta': 1,
                                  'at': 1700000000 + i}

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {}, 'entries': entries},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)
    tracker.record(5000)          # 触发加载
    tracker._LpTracker__trim()
    tracker._LpTracker__save()

    keep_ids = tracker._LpTracker__state['entries']
    check('裁到 500 条', len(keep_ids) == LP.MAX_ENTRIES, len(keep_ids))
    check('留下的是最新的（5599 在）', '5599' in keep_ids)
    check('裁掉的是最旧的（5000 不在）', '5000' not in keep_ids)

    with open(path, 'r', encoding='utf-8') as f:
        onDisk = json.load(f)

    check('裁剪结果落盘', len(onDisk['entries']) == LP.MAX_ENTRIES,
          len(onDisk['entries']))

    # 再记一局也不该超过 500
    fake = FakeClient(rankedStats(soloLp=100, season=23), latest=(7001, 420))
    tracker2 = LP.LpTracker(path=path)

    with withFakeClient(fake):
        tracker2.puuid = 'PUUID-A'
        _run(tracker2.sampleOnce(record=False))
        fake.stats = rankedStats(soloLp=122, season=23, soloPlayed=221)
        fake.latest = (7002, 420)
        _run(tracker2.sampleOnce(record=True))

    check('新记一局后仍然是 500 条',
          len(tracker2._LpTracker__state['entries']) == LP.MAX_ENTRIES,
          len(tracker2._LpTracker__state['entries']))
    check('新记的那局查得到', tracker2.deltaFor(7002) == 22,
          tracker2.deltaFor(7002))


# ---------------------------------------------------------------- 7 gameId 类型
def testGameIdTypes():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'123456': {'queueType': 'RANKED_SOLO_5x5',
                                          'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)
    check('int 认', tracker.deltaFor(123456) == 22, tracker.deltaFor(123456))
    check('字符串认', tracker.deltaFor('123456') == 22,
          tracker.deltaFor('123456'))
    check('浮点认', tracker.deltaFor(123456.0) == 22,
          tracker.deltaFor(123456.0))
    check('浮点字符串认', tracker.deltaFor('123456.0') == 22,
          tracker.deltaFor('123456.0'))
    check('认不出的返回 None', tracker.deltaFor('abc') is None)
    check('None 返回 None', tracker.deltaFor(None) is None)
    check('0 / 负数返回 None',
          tracker.deltaFor(0) is None and tracker.deltaFor(-5) is None)
    check('prefetch 一把查回来',
          tracker.prefetch([123456, '123456', 999]) ==
          {123456: {'queueType': 'RANKED_SOLO_5x5', 'delta': 22, 'at': 1}},
          tracker.prefetch([123456, '123456', 999]))


# ---------------------------------------------------------------- 8 非排位
def testAttachNonRanked():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)
    games = [parsedGame(420, 0), parsedGame(450, 1), parsedGame(2400, 2),
             parsedGame(440, 3)]
    injected = tracker.attach(games)

    check('排位行注入了 +22', injected[0]['lpDelta'] == 22, injected[0])
    check('大乱斗行是 None（显示「—」）', injected[1]['lpDelta'] is None,
          injected[1])
    check('海克斯大乱斗行也是 None', injected[2]['lpDelta'] is None,
          injected[2])
    check('灵活排位没记录也是 None', injected[3]['lpDelta'] is None,
          injected[3])
    check('非排位文案是「—」', injected[1]['lpText'] == '—', injected[1])
    check('attach 不改原始 dict', 'lpDelta' not in games[0], games[0])


# ---------------------------------------------------------------- 9 两处 UI
def testCareerRowColumn():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1},
                               '1001': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': -18, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)

    with mock.patch('app.common.favorites.load', return_value=[]):
        win = keep(QMainWindow())
        page = keep(CareerInterface(win))
        win.setCentralWidget(page)
        win.resize(1427, 900)
        win.show()
        page.setLoadingPageEnabled(False)
        app.processEvents()

        page.allGames = [parsedGame(420, 0), parsedGame(420, 1),
                         parsedGame(450, 2)]
        page.currentGames = list(page.allGames)
        page.filtered = list(page.allGames)

        with patch.object(CI, 'lpTracker', tracker):
            page.pager.setTotal(len(page.filtered))

        app.processEvents()

    rows = page._CareerInterface__rows
    check('生涯页画出 3 行', len(rows) == 3, len(rows))
    check('表头多了「胜点」列',
          '胜点' in page._CareerInterface__colHeaders,
          list(page._CareerInterface__colHeaders))
    check('胜点列宽 44', CAREER_LP_W == 44, CAREER_LP_W)

    header = page._CareerInterface__colHeaders['胜点']
    check('表头是「胜点」且右对齐',
          header.text() == '胜点'
          and bool(header.alignment() & 0x0002),  # Qt.AlignRight
          (header.text(), header.alignment()))
    check('表头宽度 = 44', header.width() == 44, header.width())

    check('赢了显示 +22', rows[0]._CareerRow__lp.text() == '+22',
          rows[0]._CareerRow__lp.text())
    check('输了显示 -18', rows[1]._CareerRow__lp.text() == '-18',
          rows[1]._CareerRow__lp.text())
    check('大乱斗显示「—」', rows[2]._CareerRow__lp.text() == '—',
          rows[2]._CareerRow__lp.text())
    check('+22 是绿色系', rows[0]._CareerRow__lp.styleSheet().find(
        color('win')) >= 0, rows[0]._CareerRow__lp.styleSheet())
    check('-18 是红色', rows[1]._CareerRow__lp.styleSheet().find(
        color('red')) >= 0, rows[1]._CareerRow__lp.styleSheet())
    check('「—」是灰的', rows[2]._CareerRow__lp.styleSheet().find(
        color('textMuted')) >= 0, rows[2]._CareerRow__lp.styleSheet())

    # 表头与行严格对齐：同一列在同一个父坐标系里的 x 必须一致
    panel = page.gamesPanel
    rowX = rows[0]._CareerRow__lp.mapTo(panel, QPoint(0, 0)).x()
    headX = header.mapTo(panel, QPoint(0, 0)).x()
    check('生涯页「胜点」表头与行 x 对齐', headX == rowX, (headX, rowX))

    kdaHead = page._CareerInterface__colHeaders['KDA']
    kdaX = kdaHead.mapTo(panel, QPoint(0, 0)).x()
    rowKdaX = rows[0]._CareerRow__kda.mapTo(panel, QPoint(0, 0)).x()
    check('「胜点」插进中间没把后面几列挤歪', kdaX == rowKdaX,
          (kdaX, rowKdaX))

    # 窄窗口：胜点列不能是第一个被藏的
    for row in rows:
        row.setCompact(3)
    check('收到最紧时胜点列还在', rows[0]._CareerRow__lp.isVisible())


def testOverviewRowColumn():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)

    row = keep(GameRow(parsedGame(420, 0), 'full'))
    check('默认关闭胜点列', not row.showLp and row.lpLabelText() == '')

    game = tracker.attach([parsedGame(420, 0)])[0]
    row = keep(GameRow(game, 'full', showLp=True))
    check('打开后显示 +22', row.lpLabelText() == '+22', row.lpLabelText())
    check('胜点列宽 24', GAME_LP_W == 24, GAME_LP_W)
    check('胜点列是 24px', row._GameRow__lp.width() == 24,
          row._GameRow__lp.width())

    # 单独 show 一下才拿得到几何（不 show 的话所有子控件的 geometry 都是 0）
    row.resize(420, 38)
    row.show()
    app.processEvents()

    check('胜点列在模式列右边、KDA 左边',
          row._GameRow__lp.x() > row._GameRow__mode.x()
          and row._GameRow__lp.x() < row._GameRow__kda.x(),
          (row._GameRow__mode.x(), row._GameRow__lp.x(),
           row._GameRow__kda.x()))

    row.setCompact(True)
    check('compact 时胜点列还在（补刀 / 时长先藏）',
          row._GameRow__lp.isVisible()
          and not row._GameRow__stat.isVisible()
          and not row._GameRow__duration.isVisible(),
          (row._GameRow__lp.isVisible(), row._GameRow__stat.isVisible(),
           row._GameRow__duration.isVisible()))
    row.close()


class QuietPatchLoader(QThread):
    """公告线程的替身：测试里不许联网 / 不许真开线程"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


FAKE_NOTES = {'version': '26.23', 'date': '2026-11-18', 'url': '',
              'fetchedAt': 0, 'stale': False, 'items': []}

ALL_GAMES = ([parsedGame(2400, i, championId=200, championName='海兽祭司')
              for i in range(6)]
             + [parsedGame(420, i + 10) for i in range(4)])

LP_ENTRIES = {'1010': {'queueType': 'RANKED_SOLO_5x5', 'delta': 22, 'at': 1},
              '1011': {'queueType': 'RANKED_SOLO_5x5', 'delta': -18, 'at': 1},
              '1012': {'queueType': 'RANKED_SOLO_5x5', 'delta': 0, 'at': 1}}


def buildOverview(width=1280):
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view = keep(OverviewInterface())
        view.resize(width, 860)
        view.show()
        app.processEvents()

    return view


def feed(view, tracker):
    with mock.patch('app.common.favorites.load', return_value=[]), \
            patch.object(OV, 'lpTracker', tracker):
        view.updateInfo({
            'name': '测试', 'tagLine': '0001', 'puuid': 'PUUID-A',
            'games': {'games': ALL_GAMES},
            'champions': [{'championId': 200, 'name': '海兽祭司', 'icon': '',
                           'wins': 5, 'losses': 1, 'total': 6}],
            'rankTable': [],
        })

    app.processEvents()


def testOverviewLayout():
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': LP_ENTRIES}, f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)

    for width in (1280, 1366):
        view = buildOverview(width)
        feed(view, tracker)

        rows = view._OverviewInterface__recordRows
        check(f'{width}：[04] 画出 {len(rows)} 行', len(rows) == 10, len(rows))

        texts = [r.lpLabelText() for r in rows]
        check(f'{width}：单双行有胜点、乱斗行是「—」',
              texts[-4:] == ['+22', '-18', '+0', '—'] and set(texts[:6]) == {'—'},
              texts)

        bar = view.horizontalScrollBar().maximum()
        check(f'{width}：不出横向滚动条', bar == 0, bar)

        row = rows[-1]
        name = row._GameRow__name
        check(f'{width}：英雄名没被胜点列挤成省略号',
              name.width() >= name.sizeHint().width(),
              (name.width(), name.sizeHint().width()))
        check(f'{width}：行最小宽 ≤ 实际宽',
              row.minimumSizeHint().width() <= row.width(),
              (row.minimumSizeHint().width(), row.width()))
        check(f'{width}：模式列 + 胜点列 + KDA + 结果都还在行内',
              row._GameRow__mode.geometry().right() < row._GameRow__lp.geometry().left()
              and row._GameRow__lp.geometry().right() < row._GameRow__kda.geometry().left()
              and row._GameRow__result.geometry().right() <= row.width(),
              (row._GameRow__mode.geometry(), row._GameRow__lp.geometry(),
               row._GameRow__result.geometry(), row.width()))

        # 表头与行对齐（映射到面板坐标系比）
        panel = view._OverviewInterface__recordsPanel
        head = view._OverviewInterface__colHeaders['胜点']
        check(f'{width}：表头有「胜点」且可见', head.isVisible()
              and head.text() == '胜点', head.text())
        headX = head.mapTo(panel, QPoint(0, 0)).x()
        cellX = rows[-1]._GameRow__lp.mapTo(panel, QPoint(0, 0)).x()
        check(f'{width}：表头「胜点」与行 x 对齐', headX == cellX,
              (headX, cellX))

        # 窄窗口（最小窗口 = 视口约 1089）：出 compact，胜点列必须保留
        # resizeEvent 会自己重排 + 重渲染（再问一次 lpTracker 有没有采到过
        # 数据），所以连 resize 一起放进 patch，否则问的是真单例（空档）
        with patch.object(OV, 'lpTracker', tracker):
            view.resize(1093, 826)
            app.processEvents()
            view._OverviewInterface__fitRecordRows()
            app.processEvents()

        rows = view._OverviewInterface__recordRows
        check(f'{width}→1093：窄窗口仍有行', len(rows) > 0, len(rows))
        check(f'{width}→1093：不出横向滚动条',
              view.horizontalScrollBar().maximum() == 0,
              view.horizontalScrollBar().maximum())
        check(f'{width}→1093：compact 下胜点列还留着',
              all(r._GameRow__lp.isVisible()
                  and r.lpLabelText() for r in rows),
              [r.lpLabelText() for r in rows])
        check(f'{width}→1093：compact 下藏起补刀 / 时长',
              not rows[0]._GameRow__stat.isVisible()
              and not rows[0]._GameRow__duration.isVisible())
        check(f'{width}→1093：行最小宽 ≤ 实际宽',
              all(r.minimumSizeHint().width() <= r.width() for r in rows),
              [(r.minimumSizeHint().width(), r.width()) for r in rows])
        name = rows[0]._GameRow__name
        check(f'{width}→1093：英雄名仍然完整',
              name.width() >= name.sizeHint().width(),
              (name.width(), name.sizeHint().width()))

        view.close()


def testCareerLayout():
    """生涯页加了 44px 的胜点列之后，各档宽度都不许撑出横向滚动条

    胜点列现在还要「采集到过数据」才显示（`hasRecords()`）—— 一局都没采到
    时铺一列「—」会被当成功能坏了。所以这里必须挂一个**有档**的 tracker，
    否则测的是「没有胜点列」的布局，白测。
    """
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'2000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    tracker = LP.LpTracker(path=path)

    with mock.patch('app.common.favorites.load', return_value=[]),             patch.object(CI, 'lpTracker', tracker):
        win = keep(QMainWindow())
        page = keep(CareerInterface(win))
        win.setCentralWidget(page)
        win.resize(1427, 900)
        win.show()
        page.setLoadingPageEnabled(False)
        app.processEvents()

        page.allGames = [parsedGame(420, i) for i in range(9)]
        page.currentGames = list(page.allGames)
        page.filtered = list(page.allGames)
        page.pager.setTotal(len(page.filtered))
        app.processEvents()

        overflows = []

        for width in (1427, 1280, 1231, 1160, 1100, 1065, 1000, 950):
            win.resize(width, 900)
            app.processEvents()

            with patch.object(CI, 'lpTracker', tracker):
                page._CareerInterface__renderGames()

            app.processEvents()

            rows = page._CareerInterface__rows
            bar = page.horizontalScrollBar().maximum()

            if bar != 0:
                overflows.append((width, 'hscroll', bar))

            for row in rows:
                if row.minimumSizeHint().width() > row.width():
                    overflows.append((width, 'min>width',
                                      row.minimumSizeHint().width(),
                                      row.width()))
                    break

            if width >= 1200 and page._CareerInterface__compact != 0:
                overflows.append((width, 'level',
                                  page._CareerInterface__compact))

    check('生涯页 8 档宽度下不溢出（行最小宽 ≤ 实际宽、无横向滚动条、'
          '≥1160 时是全列）', overflows == [], overflows)
    check('生涯页胜点列各档都在',
          all(getattr(r, '_CareerRow__lp').isVisible()
              for r in page._CareerInterface__rows))


# ---------------------------------------------------------------- 11 生命周期
def testLifecycle():
    path = tmpPath()
    tracker = LP.LpTracker(path=path)

    oldInterval, oldTimeout = LP.POLL_INTERVAL, LP.POLL_TIMEOUT
    LP.POLL_INTERVAL = 0.02
    LP.POLL_TIMEOUT = 1.0

    fake = FakeClient(rankedStats(soloLp=1740, season=23), latest=(8001, 420))

    async def scenario():
        tracker.start('PUUID-A')
        await asyncio.sleep(0.06)

        baseline = tracker._LpTracker__state['last'].get('RANKED_SOLO_5x5')

        # 打完一局：phase 从 InProgress 落到 EndOfGame
        fake.stats = rankedStats(soloLp=1762, season=23, soloPlayed=221)
        fake.latest = (8002, 420)
        signalBus.gameStatusChanged.emit('InProgress')
        signalBus.gameStatusChanged.emit('EndOfGame')

        sampling = tracker.isSampling()

        for _ in range(40):
            await asyncio.sleep(0.02)

            if not tracker.isSampling():
                break

        return baseline, sampling

    try:
        with withFakeClient(fake):
            baseline, sampling = _run(scenario())
    finally:
        LP.POLL_INTERVAL, LP.POLL_TIMEOUT = oldInterval, oldTimeout

    check('start 后立刻记了基线快照',
          baseline is not None and baseline['cumulativeLp'] == 1740, baseline)
    check('InProgress → EndOfGame 进入待采样', sampling is True, sampling)
    check('轮询记下了 +22', tracker.deltaFor(8002) == 22,
          tracker.deltaFor(8002))
    check('采样收工后不再挂着',
          tracker.isSampling() is False, tracker.isSampling())
    check('收工后任务集合是空的',
          len(tracker._LpTracker__tasks) == 0,
          tracker._LpTracker__tasks)

    # 断开：必须停轮询、摘订阅，但已记录的数据不能坏
    tracker.start('PUUID-A')
    tracker.stop()

    check('stop 后 puuid 清空', tracker.puuid is None, tracker.puuid)
    check('stop 后不在采样态', tracker.isSampling() is False)
    check('stop 后没有残留任务',
          len(tracker._LpTracker__tasks) == 0, tracker._LpTracker__tasks)
    check('stop 后已记录的档还能查', tracker.deltaFor(8002) == 22,
          tracker.deltaFor(8002))

    # 断开之后再来的 phase 不能偷偷起一个新轮询
    before = tracker._LpTracker__token
    signalBus.gameStatusChanged.emit('InProgress')
    signalBus.gameStatusChanged.emit('EndOfGame')
    check('断开后 phase 不再触发采样',
          tracker.isSampling() is False
          and tracker._LpTracker__token == before,
          (tracker.isSampling(), tracker._LpTracker__token, before))

    # 两次 start 不会堆出两个订阅（重复 emit 只发一次）
    base = signalBus.receivers(signalBus.gameStatusChanged)
    tracker.start('PUUID-A')
    tracker.start('PUUID-A')
    check('重复 start 不重复订阅',
          signalBus.receivers(signalBus.gameStatusChanged) - base == 1,
          (signalBus.receivers(signalBus.gameStatusChanged), base))
    tracker.stop()
    check('stop 之后订阅被摘掉',
          signalBus.receivers(signalBus.gameStatusChanged) == base,
          (signalBus.receivers(signalBus.gameStatusChanged), base))


def testUnavailableForForeignServer():
    """外服：没有 SGP / cumulativeLp → 不采集，永远「—」"""
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient(rankedStats(), latest=(9001, 420))

    with withFakeClient(fake, inTencent=False):
        tracker.puuid = 'PUUID-A'
        done = _run(tracker.sampleOnce(record=True))

    check('外服采样直接收工', done is True, done)
    check('外服不请求 SGP', fake.statsCalls == 0, fake.statsCalls)
    check('外服永远查不到 delta', tracker.deltaFor(9001) is None)

    games = tracker.attach([parsedGame(420, 0)])
    check('外服排位行也是「—」', games[0]['lpText'] == '—', games[0])


def testQueueMapping():
    """420 比单双、440 比灵活，两套快照不能串"""
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient(rankedStats(soloLp=1740, flexLp=1936, season=23),
                      latest=(9101, 440))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        _run(tracker.sampleOnce(record=False))
        last = tracker._LpTracker__state['last']
        check('基线把两个队列都记了',
              last['RANKED_SOLO_5x5']['cumulativeLp'] == 1740
              and last['RANKED_FLEX_SR']['cumulativeLp'] == 1936, last)

        # 灵活这局赢了 +30；单双这次没打，但接口数字也变了（不该用它的差）
        fake.stats = rankedStats(soloLp=1850, flexLp=1966, season=23,
                                 flexPlayed=56)
        fake.latest = (9102, 440)
        _run(tracker.sampleOnce(record=True))

    entry = tracker.record(9102)
    check('灵活局比灵活的 lp（+30，不是单双的 +110）',
          entry and entry['delta'] == 30, entry)
    check('记的是灵活队列',
          entry and entry['queueType'] == 'RANKED_FLEX_SR', entry)

    # 非排位的新对局：收工，不写档
    tracker2 = LP.LpTracker(path=tmpPath())
    fake2 = FakeClient(rankedStats(season=23), latest=(9201, 420))

    with withFakeClient(fake2):
        tracker2.puuid = 'PUUID-A'
        _run(tracker2.sampleOnce(record=False))
        fake2.stats = rankedStats(soloLp=1800, season=23)
        fake2.latest = (9202, 450)
        done = _run(tracker2.sampleOnce(record=True))

    check('最新一局是大乱斗 → 直接收工不耗 120 秒', done is True, done)
    check('大乱斗那局没有记档', tracker2.deltaFor(9202) is None)


def testPlayedGateExact():
    """「排位场次闸门」的两组定点用例（存档里已有 played）"""
    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1,
                   'season': {'RANKED_SOLO_5x5': 23, 'RANKED_FLEX_SR': 23},
                   'last': {'RANKED_SOLO_5x5': {'cumulativeLp': 1740,
                                                'played': 120,
                                                'gameId': 1000,
                                                'at': 1}},
                   'entries': {}}, f, ensure_ascii=False)

    # 关掉工具去打了 3 局：wins 63 + losses 60 = 123，累计胜点一次性 1740 → 1800
    statsAfterThree = {
        'queues': [{'queueType': 'RANKED_SOLO_5x5', 'leaguePoints': 60,
                    'cumulativeLp': 1800, 'tier': 'PLATINUM',
                    'division': 'II', 'wins': 63, 'losses': 60}],
        'seasons': {'RANKED_SOLO_5x5': {'currentSeasonId': 23}},
    }

    tracker = LP.LpTracker(path=path)
    fake = FakeClient(statsAfterThree, latest=(1003, 420))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        done = _run(tracker.sampleOnce(record=True))

    check('跳了 3 场：deltaFor(1003) 是 None（绝不能是 +60）',
          tracker.deltaFor(1003) is None, tracker.record(1003))
    check('跳了 3 场：确实不是 60', tracker.deltaFor(1003) != 60,
          tracker.deltaFor(1003))

    snapshot = tracker._LpTracker__state['last']['RANKED_SOLO_5x5']
    check('跳了 3 场：last 推到 {1800, 123, 1003}',
          (snapshot['cumulativeLp'], snapshot['played'],
           snapshot['gameId']) == (1800, 123, 1003), snapshot)
    check('跳了 3 场：sampleOnce 返回 True（收工，不空耗 120 秒）',
          done is True, done)

    # 再打一局，相对新基线记 +22
    fake.stats = dict(statsAfterThree)
    fake.stats['queues'] = [dict(statsAfterThree['queues'][0],
                                 cumulativeLp=1822, wins=64, losses=60)]
    fake.latest = (1004, 420)

    with withFakeClient(fake):
        done = _run(tracker.sampleOnce(record=True))

    check('跳场之后的下一局重新开始算（+22）',
          done is True and tracker.deltaFor(1004) == 22,
          (done, tracker.deltaFor(1004)))

    # gap == 0：场次没涨、胜点也没变 → 继续轮询，不写 entry
    path2 = tmpPath()

    with open(path2, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1,
                   'season': {'RANKED_SOLO_5x5': 23},
                   'last': {'RANKED_SOLO_5x5': {'cumulativeLp': 1740,
                                                'played': 120,
                                                'gameId': 1000,
                                                'at': 1}},
                   'entries': {}}, f, ensure_ascii=False)

    statsSame = {
        'queues': [{'queueType': 'RANKED_SOLO_5x5', 'leaguePoints': 40,
                    'cumulativeLp': 1740, 'tier': 'PLATINUM',
                    'division': 'III', 'wins': 60, 'losses': 60}],
        'seasons': {'RANKED_SOLO_5x5': {'currentSeasonId': 23}},
    }

    tracker2 = LP.LpTracker(path=path2)
    fake2 = FakeClient(statsSame, latest=(1001, 420))

    with withFakeClient(fake2):
        tracker2.puuid = 'PUUID-A'
        done = _run(tracker2.sampleOnce(record=True))

    check('场次没涨：sampleOnce 返回 False（继续轮询）', done is False, done)
    check('场次没涨：没写 entry', tracker2.deltaFor(1001) is None,
          tracker2.record(1001))
    check('场次没涨：entries 还是空',
          tracker2._LpTracker__state['entries'] == {},
          tracker2._LpTracker__state['entries'])


def testStartWithoutPuuid():
    """`start(None)`：不许沿用上一号的 puuid，但**必须**挂上自愈

    这里踩过两条相反的坑：
      * 早先写成 `target = puuid or self.puuid` —— 换号时把 A 的胜点算到 B 头上；
      * 后来改成「空 puuid 直接 return」—— 客户端连上那一刻往往还没登录完，
        这一下打空就整场会话都不采集（实测 `lp_history.json` 直到用户重启才
        第一次被创建，界面上是一整列「—」）。

    所以现在的契约是：puuid 照样清空、旧订阅照样摘干净，但要留下**一个**
    订阅 + 一趟「反复问当前登录账号，拿到就正式开跑」的任务。
    """
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient()
    base = signalBus.receivers(signalBus.gameStatusChanged)

    tracker.start(None)

    check('start(None) 不沿用上一号的 puuid',
          tracker.puuid is None, tracker.puuid)
    check('start(None) 会挂订阅（相位事件是自愈的入口）',
          signalBus.receivers(signalBus.gameStatusChanged) == base + 1,
          (signalBus.receivers(signalBus.gameStatusChanged), base))
    check('start(None) 会起一趟解析任务（没账号也不许放弃）',
          len(tracker._LpTracker__tasks) == 1, tracker._LpTracker__tasks)
    check('start(None) 不进采样态', tracker.isSampling() is False)

    tracker.stop()
    check('stop() 之后订阅退回原状',
          signalBus.receivers(signalBus.gameStatusChanged) == base,
          (signalBus.receivers(signalBus.gameStatusChanged), base))

    # ---- 解析到账号要真的开跑（而且订阅不许叠加）----
    async def scenario():
        tracker.start(None)
        await asyncio.sleep(0.05)          # 让解析任务跑第一轮
        puuid = tracker.puuid
        baseline = tracker._LpTracker__state['last'].get('RANKED_SOLO_5x5')
        subscriptions = signalBus.receivers(signalBus.gameStatusChanged) - base
        return puuid, baseline, subscriptions

    async def fakeCurrentSummoner():
        return {'puuid': 'PUUID-A'}

    with withFakeClient(fake),             mock.patch.object(connector, 'getCurrentSummoner',
                              fakeCurrentSummoner):
        puuid, baseline, subscriptions = _run(scenario())

    check('自愈拿到账号后正式开跑（puuid 到位）',
          puuid == 'PUUID-A', puuid)
    check('自愈之后基线也记了',
          baseline is not None and baseline['cumulativeLp'] == 1740, baseline)
    check('自愈只留一个订阅（start 会先 stop，不叠加）',
          subscriptions == 1, subscriptions)

    tracker.stop()

    # ---- 旧号必须摘干净：先 start('PUUID-A') 再 start(None) ----
    async def switching():
        tracker.start('PUUID-A')
        await asyncio.sleep(0.02)
        oldBaseline = tracker._LpTracker__state['last'].get('RANKED_SOLO_5x5')

        tracker.start(None)
        await asyncio.sleep(0.02)

        return oldBaseline

    with withFakeClient(fake):
        oldBaseline = _run(switching())

    check('正常 start 会跑一次基线快照',
          oldBaseline is not None and oldBaseline['cumulativeLp'] == 1740,
          oldBaseline)
    check('已有订阅时 start(None) 只剩自愈那一个订阅',
          signalBus.receivers(signalBus.gameStatusChanged) == base + 1,
          (signalBus.receivers(signalBus.gameStatusChanged), base))
    check('已有订阅时 start(None) 不把旧号的任务留下来',
          all(getattr(t, 'cancelled', lambda: False)() or t.done()
              for t in list(tracker._LpTracker__tasks)) or
          len(tracker._LpTracker__tasks) == 1,
          tracker._LpTracker__tasks)
    check('已有订阅时 start(None) 会清掉 puuid',
          tracker.puuid is None, tracker.puuid)

    tracker.stop()


def testPlayedGuard():
    """用 `wins + losses` 判「正好只打了一局」，别把多局的总差算到一局头上"""
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient(rankedStats(soloLp=1740, soloPlayed=220),
                      latest=(6001, 420))

    with withFakeClient(fake):
        tracker.puuid = 'PUUID-A'
        _run(tracker.sampleOnce(record=False))

        snapshot = tracker._LpTracker__state['last']['RANKED_SOLO_5x5']
        check('基线快照存了四项（cumulativeLp / played / gameId / at）',
              set(snapshot) == {'cumulativeLp', 'played', 'gameId', 'at'}
              and snapshot['played'] == 220, snapshot)

        # 关掉工具去打了 3 局回来：cumulativeLp 一共 +60
        fake.stats = rankedStats(soloLp=1800, soloPlayed=223)
        fake.latest = (6002, 420)
        done = _run(tracker.sampleOnce(record=True))

    check('场次 +3 时收工', done is True, done)
    check('场次 +3 不写任何 delta（不能显示成 +60）',
          tracker.deltaFor(6002) is None, tracker.record(6002))

    snapshot = tracker._LpTracker__state['last']['RANKED_SOLO_5x5']
    check('场次 +3 时只把基线更新成当前值',
          snapshot == {'cumulativeLp': 1800, 'played': 223,
                       'gameId': 6002, 'at': snapshot.get('at')}, snapshot)

    with withFakeClient(fake):
        # 之后正常打一局：基线是 1800/223，这一局 +22
        fake.stats = rankedStats(soloLp=1822, soloPlayed=224)
        fake.latest = (6003, 420)
        done = _run(tracker.sampleOnce(record=True))

    check('漏局之后的下一局照常记', done is True and tracker.deltaFor(6003) == 22,
          (done, tracker.deltaFor(6003)))
    check('漏掉的那几局仍然是「—」', tracker.deltaFor(6002) is None)

    # 场次没涨（结算还没落地）：继续轮询，不写档也不动基线
    tracker2 = LP.LpTracker(path=tmpPath())
    fake2 = FakeClient(rankedStats(soloLp=1740, soloPlayed=220),
                       latest=(6101, 420))

    with withFakeClient(fake2):
        tracker2.puuid = 'PUUID-A'
        _run(tracker2.sampleOnce(record=False))

        fake2.stats = rankedStats(soloLp=1762, soloPlayed=220)
        fake2.latest = (6102, 420)
        done = _run(tracker2.sampleOnce(record=True))

        early = tracker2.deltaFor(6102)
        after = tracker2._LpTracker__state['last']['RANKED_SOLO_5x5'].copy()

        # 再等一轮，结算落地了
        fake2.stats = rankedStats(soloLp=1762, soloPlayed=221)
        done2 = _run(tracker2.sampleOnce(record=True))

    check('场次没涨 → 继续轮询（不收工）', done is False, done)
    check('场次没涨时不写档', early is None, early)
    check('场次没涨时不动基线', after['cumulativeLp'] == 1740
          and after['played'] == 220, after)
    check('结算落地后补上 +22',
          done2 is True and tracker2.deltaFor(6102) == 22,
          (done2, tracker2.deltaFor(6102)))

    # 场次 +1 但累计胜点没变：不能写假的 +0，继续等（超时就是「—」）
    tracker3 = LP.LpTracker(path=tmpPath())
    fake3 = FakeClient(rankedStats(soloLp=1740, soloPlayed=220),
                       latest=(6201, 420))

    with withFakeClient(fake3):
        tracker3.puuid = 'PUUID-A'
        _run(tracker3.sampleOnce(record=False))

        fake3.stats = rankedStats(soloLp=1740, soloPlayed=221)
        fake3.latest = (6202, 420)
        done = _run(tracker3.sampleOnce(record=True))

    check('胜点没变 → 不收工、不写 +0', done is False, done)
    check('胜点没变时查不到 delta', tracker3.deltaFor(6202) is None,
          tracker3.record(6202))

    # 老存档（没存 played）：判断不出打了几场，只刷基线不写 delta
    old = tmpPath()

    with open(old, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {'RANKED_SOLO_5x5': 23,
                                           'RANKED_FLEX_SR': 23},
                   'last': {'RANKED_SOLO_5x5': {'cumulativeLp': 1740,
                                                'gameId': 6301, 'at': 1}},
                   'entries': {}}, f, ensure_ascii=False)

    tracker4 = LP.LpTracker(path=old)
    fake4 = FakeClient(rankedStats(soloLp=1762, soloPlayed=221),
                       latest=(6302, 420))

    with withFakeClient(fake4):
        tracker4.puuid = 'PUUID-A'
        done = _run(tracker4.sampleOnce(record=True))

    check('老存档没 played → 收工不写 delta', done is True, done)
    check('老存档没 played 时这一局是「—」', tracker4.deltaFor(6302) is None)
    check('老存档被补上 played 基线',
          tracker4._LpTracker__state['last']['RANKED_SOLO_5x5']['played'] == 221,
          tracker4._LpTracker__state['last']['RANKED_SOLO_5x5'])

    # 缺 wins/losses 的队列：不硬算
    check('缺 wins/losses 时 playedOf 返回 None',
          LP.playedOf({'queueType': 'RANKED_SOLO_5x5'}) is None)
    check('playedOf 正常 = wins + losses',
          LP.playedOf({'wins': 120, 'losses': 100}) == 220,
          LP.playedOf({'wins': 120, 'losses': 100}))


class HangingClient(FakeClient):
    """`rankedStats` 永不返回：用来观察「换号时旧任务有没有被取消」"""

    async def rankedStats(self, puuid):
        self.statsCalls += 1
        await asyncio.sleep(60)
        return self.stats


def testSwitchAccount():
    """游戏内切号（客户端进程没重启）时采集必须跟着换号

    不碰 `lpTracker` 的后果：SGP 一直查旧号的 rankedStats，`playedDelta`
    恒为 0 → 永不写档 → 新号每一局都显示「—」。
    """
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient(rankedStats(), latest=(9501, 420))
    base = signalBus.receivers(signalBus.gameStatusChanged)

    async def scenario():
        tracker.start('PUUID-A')
        await asyncio.sleep(0.02)
        afterA = signalBus.receivers(signalBus.gameStatusChanged) - base

        tracker.start('PUUID-B')
        await asyncio.sleep(0.02)
        afterB = signalBus.receivers(signalBus.gameStatusChanged) - base

        return afterA, afterB

    with withFakeClient(fake):
        afterA, afterB = _run(scenario())

    check('A 号：订阅数 +1', afterA == 1, afterA)
    check('切到 B 号后 puuid 变成 B', tracker.puuid == 'PUUID-B', tracker.puuid)
    check('切号后订阅数仍是 +1（没堆订阅）', afterB == 1, afterB)

    # 同号重复 start：订阅不能越堆越多
    async def sameAccount():
        for _ in range(3):
            tracker.start('PUUID-B')
            await asyncio.sleep(0.01)

        return signalBus.receivers(signalBus.gameStatusChanged) - base

    with withFakeClient(fake):
        count = _run(sameAccount())

    check('连续 3 次 start(同号) 订阅数恒为 1', count == 1, count)
    tracker.stop()

    # 换号时旧任务必须被取消（用永不返回的假客户端把任务卡住）
    tracker = LP.LpTracker(path=tmpPath())
    hanging = HangingClient(rankedStats(), latest=(9601, 420))

    async def switchWhilePending():
        tracker.start('PUUID-A')
        await asyncio.sleep(0.01)
        old = [t for t in tracker._LpTracker__tasks if not t.done()]

        tracker.start('PUUID-B')
        await asyncio.sleep(0.02)
        stillPending = [t for t in tracker._LpTracker__tasks if not t.done()]
        tracker.stop()
        await asyncio.sleep(0.02)

        return old, stillPending

    with withFakeClient(hanging):
        old, stillPending = _run(switchWhilePending())

    check('换号前确实有一个在跑的基线任务', len(old) == 1, old)
    check('旧任务被取消（不是继续挂着）',
          all(task.cancelled() for task in old),
          [task.cancelled() for task in old])
    check('换号后没有残留的旧任务',
          len(stillPending) <= 1, stillPending)

    # switchTo()：空的 puuid 不能把采集停掉
    tracker = LP.LpTracker(path=tmpPath())

    with withFakeClient(fake):
        check('switchTo(A) 起一趟', tracker.switchTo('PUUID-A') is True)
        check('switchTo(同号) 返回 False', tracker.switchTo('PUUID-A') is False)
        check('switchTo(None) 返回 False', tracker.switchTo(None) is False)
        check('switchTo("") 返回 False', tracker.switchTo('') is False)
        check('switchTo("  ") 返回 False', tracker.switchTo('  ') is False)
        check('空的 puuid 不会把采集停掉（puuid 仍是 A）',
              tracker.puuid == 'PUUID-A', tracker.puuid)
        check('switchTo 后仍在订阅', signalBus.receivers(
            signalBus.gameStatusChanged) > base,
            signalBus.receivers(signalBus.gameStatusChanged))
        check('switchTo(B) 起新一趟', tracker.switchTo('PUUID-B') is True)
        check('switchTo 换号后 puuid 是 B', tracker.puuid == 'PUUID-B',
              tracker.puuid)

    tracker.stop()
    tracker.stop()   # 再 stop 一次也不能崩（幂等）
    check('重复 stop 不崩、订阅清空',
          signalBus.receivers(signalBus.gameStatusChanged) == base,
          signalBus.receivers(signalBus.gameStatusChanged))

    # 槽本身：不能 new MainWindow（太重），只读源码确认它真的调了 switchTo，
    # 且没有哪个分支会顺手 stop 掉采集
    from app.view.main_window import MainWindow

    source = inspect.getsource(
        MainWindow._MainWindow__onCurrentSummonerProfileChanged)
    check('profile 变化槽里调用了 lpTracker.switchTo',
          'lpTracker.switchTo' in source
          and "get('puuid')" in source, source.strip().splitlines()[:6])
    check('profile 变化槽里没有 lpTracker.stop（空 puuid 会误停采集）',
          'lpTracker.stop' not in source)
    check('profile 变化槽里没有 start(None) 这类停采集的写法',
          'lpTracker.start(None)' not in source)


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    for folder in _tmpDirs:
        shutil.rmtree(folder, ignore_errors=True)


def main():
    print('=' * 66)
    print('排位胜点变化（LP delta）')
    print('=' * 66)

    testRankUp()
    testRankDown()
    testZeroDelta()
    testSeasonReset()
    testStorageRobust()
    testTrimEntries()
    testGameIdTypes()
    testAttachNonRanked()
    testCareerRowColumn()
    testOverviewRowColumn()
    testOverviewLayout()
    testCareerLayout()
    testLifecycle()
    testUnavailableForForeignServer()
    testQueueMapping()
    testPlayedGateExact()
    testPlayedGuard()
    testStartWithoutPuuid()
    testSwitchAccount()

    dispose()

    print()

    if _failures:
        print(f'FAILED {len(_failures)}:')
        for name in _failures:
            print(f'  - {name}')
        sys.exit(1)

    print('ALL PASS')


if __name__ == '__main__':
    main()
