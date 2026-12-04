# coding:utf-8
"""胜点采集的「自愈」+ 一局都没采到时的空列收起

背景（用户报的）：「胜点显示有问题」—— 总览 [04] 的胜点整列都是「—」。
查下去发现两层：

1. **采集压根没启动过**：`%APPDATA%\\Seraphine\\lp_history.json` 直到用户
   重启才第一次被创建，`entries` 是空的。原因是采集的生命周期只押在一次
   调用上 —— `main_window.__onLolClientStarted()` 末尾的
   `lpTracker.start(puuid)`。那一刻客户端常常还没登录完（`puuid` 为空），
   旧代码直接 `return`；就算拿到了 puuid，`__primeSnapshot()` 在 SGP token
   还没推过来时（`isAvailable()` 为假）也只跑一次，不重试。一枪打空，整场
   会话（可能是好几天）都不采集，而界面上没有任何提示。
2. **铺一列「—」等于把「没有数据」显示成「数据坏了」**。设计上不回溯历史
   （打完之后 `cumulativeLp` 的差是累计值，回填不了），所以刚装新版/换号
   时必然一局都采不到 —— 这时候整列收起比铺一列破折号干净，和「看别人的
   生涯不显示胜点列」同一个道理。

这里锁死两件事：
  A. 拿不到 puuid / SGP token 没就绪 / 相位事件到来时，采集都**必须自己
     补上**，且订阅与任务不许叠加、换号不许串数据。
  B. `entries` 为空时，生涯页与总览 [04] 的胜点列（表头 + 行内单元格）
     一起收起；采到第一局之后再出现。

不连真实客户端、不读写用户 `%APPDATA%\\Seraphine`（存档全部重定向到临时目录）。

运行: cd F:\\code\\MMO-Trainer\\source && D:\\ANACONDA\\python.exe _dev_tests\\test_lp_selfheal.py
"""
import asyncio
import json
import os
import sys
import tempfile
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-lpsh-')

from PyQt5.QtCore import QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication, QMainWindow  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.common.signals import signalBus  # noqa: E402
from app.components.game_row import GameRow  # noqa: E402
from app.lol import lp_tracker as LP  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.view import career_interface as CI  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402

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


def tmpPath():
    folder = tempfile.mkdtemp(prefix='lp_selfheal_')
    _tmpDirs.append(folder)
    return os.path.join(folder, 'lp_history.json')


def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        result = loop.run_until_complete(coro)
        pending = [t for t in asyncio.all_tasks(loop) if not t.done()]

        if pending:
            loop.run_until_complete(
                asyncio.gather(*pending, return_exceptions=True))

        return result
    finally:
        loop.close()


# ---------------------------------------------------------------- 假客户端
def rankedStats(soloLp=1740, played=220):
    return {
        'queues': [{'queueType': 'RANKED_SOLO_5x5', 'tier': 'PLATINUM',
                    'rank': 'III', 'leaguePoints': 40,
                    'cumulativeLp': soloLp, 'wins': played // 2,
                    'losses': played // 2}],
        'seasons': {'RANKED_SOLO_5x5': {'currentSeasonId': 23}},
    }


class FakeClient:
    def __init__(self, stats=None, latest=(3001, 420)):
        self.stats = stats or rankedStats()
        self.latest = latest

    async def rankedStatsBySgp(self, puuid):
        return self.stats

    async def matchlist(self, puuid, beg=0, end=1):
        gameId, queueId = self.latest
        return {'games': [{'json': {'gameId': gameId, 'queueId': queueId,
                                    'participants': []}}]}


def withFakeClient(fake, inTencent=True):
    return mock.patch.multiple(
        connector,
        inTencent=inTencent,
        sgpToken='FAKE-TOKEN',
        getRankedStatsByPuuidViaSGP=fake.rankedStatsBySgp,
        getSummonerGamesByPuuidViaSGP=fake.matchlist,
    )


def parsedGame(queueId, index):
    return {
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


print('1. 基线采样会重试（SGP token 晚到也能补上）')


def testPrimeRetry():
    """`start()` 那一刻 `isAvailable()` 还是假，基线必须自己补上来

    旧写法只调一次 `sampleOnce(record=False)`，它在 `isAvailable()` 为假时
    直接返回、什么都不写 —— 这一整场会话都没有基线，之后每打完一局都只能
    走「缺基线 → 只刷基线」那条路，白丢。
    """
    tracker = LP.LpTracker(path=tmpPath())
    fake = FakeClient()
    ready = {'value': False}
    oldInterval = LP.PRIME_INTERVAL
    LP.PRIME_INTERVAL = 0.02

    async def scenario():
        tracker.start('PUUID-A')
        await asyncio.sleep(0.05)          # 前几轮都在「没 token」状态
        early = dict(tracker._LpTracker__state['last'])
        ready['value'] = True
        await asyncio.sleep(0.2)           # 给重试留几轮
        return early, dict(tracker._LpTracker__state['last'])

    try:
        with withFakeClient(fake), mock.patch.object(
                LP.LpTracker, 'isAvailable', lambda self: ready['value']):
            early, late = _run(scenario())
    finally:
        LP.PRIME_INTERVAL = oldInterval
        tracker.stop()

    check('token 没就绪时确实没有基线', early == {}, early)
    check('token 到位后基线自动补上了',
          late.get('RANKED_SOLO_5x5', {}).get('cumulativeLp') == 1740, late)
    check('补上的基线也带 played',
          late.get('RANKED_SOLO_5x5', {}).get('played') == 220, late)


testPrimeRetry()


print('\n2. 相位事件会踢自愈（没账号 / 没基线两种）')


def testPhaseSelfHeal():
    tracker = LP.LpTracker(path=tmpPath())
    base = signalBus.receivers(signalBus.gameStatusChanged)

    async def fakeCurrentSummoner():
        return {'puuid': 'PUUID-A'}

    async def scenario():
        tracker.start(None)                 # 启动时没拿到账号
        await asyncio.sleep(0.02)

        # 相位事件连来 5 帧：解析任务不许堆起来
        for _ in range(5):
            signalBus.gameStatusChanged.emit('InProgress')
            await asyncio.sleep(0.005)

        tasks = len(tracker._LpTracker__tasks)
        await asyncio.sleep(0.1)            # 让解析任务拿到账号
        return tasks, tracker.puuid

    with withFakeClient(FakeClient()), \
            mock.patch.object(connector, 'getCurrentSummoner',
                              fakeCurrentSummoner), \
            mock.patch.object(LP, 'RESOLVE_INTERVAL', 0.02):
        tasks, puuid = _run(scenario())

    check('相位事件没有把解析任务堆起来（≤2）', tasks <= 2, tasks)
    check('相位事件把账号补上了', puuid == 'PUUID-A', puuid)
    tracker.stop()
    check('stop 之后订阅清干净',
          signalBus.receivers(signalBus.gameStatusChanged) == base,
          (signalBus.receivers(signalBus.gameStatusChanged), base))

    # 有 puuid 但没基线：相位事件要补记基线
    tracker2 = LP.LpTracker(path=tmpPath())
    ready = {'value': False}
    oldInterval = LP.PRIME_INTERVAL
    LP.PRIME_INTERVAL = 0.02

    async def scenario2():
        tracker2.start('PUUID-A')
        await asyncio.sleep(0.05)
        missing = dict(tracker2._LpTracker__state['last'])
        ready['value'] = True
        signalBus.gameStatusChanged.emit('Lobby')
        await asyncio.sleep(0.2)
        return missing, dict(tracker2._LpTracker__state['last'])

    try:
        with withFakeClient(FakeClient()), mock.patch.object(
                LP.LpTracker, 'isAvailable', lambda self: ready['value']):
            missing, after = _run(scenario2())
    finally:
        LP.PRIME_INTERVAL = oldInterval
        tracker2.stop()

    check('相位到来前没有基线', missing == {}, missing)
    check('相位事件补记了基线',
          after.get('RANKED_SOLO_5x5', {}).get('cumulativeLp') == 1740, after)


testPhaseSelfHeal()


print('\n3. hasRecords()：一局都没采到就是 False')


def testHasRecords():
    empty = LP.LpTracker(path=tmpPath())
    check('空档 hasRecords() 为假', empty.hasRecords() is False)

    path = tmpPath()

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    seeded = LP.LpTracker(path=path)
    check('有档 hasRecords() 为真', seeded.hasRecords() is True)

    # 只写 last（基线）不算「采到过」—— 用户打完第一局之前一直是空列
    path2 = tmpPath()

    with open(path2, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'entries': {},
                   'last': {'RANKED_SOLO_5x5': {'cumulativeLp': 1740,
                                                'played': 220,
                                                'gameId': 1, 'at': 1}}},
                  f, ensure_ascii=False)

    baselineOnly = LP.LpTracker(path=path2)
    check('只有基线、没有 entries 时仍然算「没采到」',
          baselineOnly.hasRecords() is False)


testHasRecords()


print('\n4. 生涯页：空档时胜点列整列收起')


def buildCareer(tracker):
    with mock.patch('app.common.favorites.load', return_value=[]), \
            patch.object(CI.favorites, 'has', lambda puuid: False), \
            patch.object(CI, 'lpTracker', tracker):
        win = keep(QMainWindow())
        page = keep(CareerInterface(win))
        win.setCentralWidget(page)
        win.resize(1427, 900)
        win.show()
        page.setLoadingPageEnabled(False)
        app.processEvents()

    return page


def feed(page, tracker):
    page.allGames = [parsedGame(420, i) for i in range(3)]
    page.currentGames = list(page.allGames)
    page.filtered = list(page.allGames)

    with patch.object(CI, 'lpTracker', tracker):
        page.pager.setTotal(len(page.filtered))

    app.processEvents()


ME = 'PUUID-ME'
emptyTracker = LP.LpTracker(path=tmpPath())
career = buildCareer(emptyTracker)
career.setLoginSummonerPuuid(ME)
career.puuid = ME
feed(career, emptyTracker)

header = career._CareerInterface__colHeaders['胜点']
rows = career._CareerInterface__rows

check('空档：表头「胜点」藏着', header.isHidden(), header.isVisible())
check('空档：行里不建胜点单元格',
      all(getattr(r, '_CareerRow__lp') is None for r in rows),
      [getattr(r, '_CareerRow__lp') for r in rows])
check('空档：lpLabelText() 全是空串',
      [r.lpLabelText() for r in rows] == ['', '', ''],
      [r.lpLabelText() for r in rows])
check('空档：不出横向滚动条', career.horizontalScrollBar().maximum() == 0,
      career.horizontalScrollBar().maximum())

# 打完第一局之后（entries 非空）再重画：列要自己回来
path = tmpPath()

with open(path, 'w', encoding='utf-8') as f:
    json.dump({'schema': 1, 'season': {}, 'last': {},
               'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                    'delta': 22, 'at': 1}}},
              f, ensure_ascii=False)

seededTracker = LP.LpTracker(path=path)
feed(career, seededTracker)

check('采到第一局后：表头「胜点」出现', not header.isHidden(),
      header.isVisible())
check('采到第一局后：行里又有胜点单元格',
      all(getattr(r, '_CareerRow__lp') is not None
          for r in career._CareerInterface__rows))
check('采到第一局后：1000 那局显示 +22',
      career._CareerInterface__rows[0].lpLabelText() == '+22',
      career._CareerInterface__rows[0].lpLabelText())


print('\n5. 总览 [04]：空档时同样不建胜点列')


class QuietPatchLoader(QThread):
    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


def buildOverview(tracker):
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=None), \
            mock.patch('app.common.favorites.load', return_value=[]), \
            patch.object(OV, 'lpTracker', tracker):
        view = keep(OV.OverviewInterface())
        view.resize(1280, 860)
        view.show()
        app.processEvents()

    return view


def feedOverview(view, tracker):
    with patch.object(OV, 'lpTracker', tracker):
        view.updateInfo({
            'name': '测试', 'tagLine': '0001', 'puuid': 'PUUID-A',
            'games': {'games': [parsedGame(420, i) for i in range(3)]},
            'champions': [], 'rankTable': [],
        })

    app.processEvents()


view = buildOverview(emptyTracker)
feedOverview(view, emptyTracker)

lpHeader = view._OverviewInterface__colHeaders['胜点']
ovRows = view._OverviewInterface__recordRows

check('[04] 空档：表头「胜点」藏着', lpHeader.isHidden(), lpHeader.isVisible())
check('[04] 空档：行里没有胜点列',
      all(not r.showLp for r in ovRows), [r.showLp for r in ovRows])
check('[04] 空档：lpLabelText() 全是空串',
      [r.lpLabelText() for r in ovRows] == ['', '', ''],
      [r.lpLabelText() for r in ovRows])
check('[04] 空档：不出横向滚动条',
      view.horizontalScrollBar().maximum() == 0,
      view.horizontalScrollBar().maximum())

feedOverview(view, seededTracker)

check('[04] 采到第一局后：表头出现', not lpHeader.isHidden(),
      lpHeader.isVisible())
check('[04] 采到第一局后：行里又有胜点列',
      all(r.showLp for r in view._OverviewInterface__recordRows),
      [r.showLp for r in view._OverviewInterface__recordRows])

keep(GameRow(parsedGame(420, 0), 'full', showLp=True))


for widget in _widgets:
    try:
        widget.close()
    except Exception:
        pass

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
