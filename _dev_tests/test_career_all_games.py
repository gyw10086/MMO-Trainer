# coding:utf-8
"""生涯页「全部」页签只显示 6 场（实际 20 场）的回归

现象：用户看自己的生涯页，`全部` 页签写着「共 6 场」，6 行全是最近的灵活；
实际最近 20 场里还有单双 / 斗魂 / 大乱斗。另外三个页签（单双 / 灵活 / 大乱斗）
都是 20 场，只有「全部」少。

根因：`career_interface.updateInterface()` 里「全部」直接调
`connector.getSummonerGamesByPuuid()`，也就是 LCU 的
`/lol-match-history/v1/products/lol/{puuid}/matches`。那个接口读客户端**本地
缓存**，刚启动 / 刚换号时历史还没同步完，实测只回最新 6 场；它返回的还是**一层
包裹字典**（`gameCount` / `games` / `gameIndexBegin` ...），旧代码靠
`gamesInfo.get("games")` 恰好穿透过去，形状一变整页就空。

修法（与另外三个页签同源）：

* `connector.getRecentGames()` —— 最近 N 场、**不限队列**，SGP SUMMARY 优先，
  SGP 一场都拿不到才退回 LCU、并且会把包裹字典拆开。
* `career_interface.__loadAllGames()` —— 「全部」也走它，返回体保留
  `gameCount`（`search_interface` 在读那个键）。
* 总览 `[04]` 吃的是同一份 `info['games']['games']`，所以一起变成 20 行。

不连真实客户端、不读写用户配置（cfg 用 FakeCfg）。
运行: python _dev_tests/test_career_all_games.py
"""
import asyncio
import json
import os
import sys
import time
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

import app.common.config as configMod  # noqa: E402
from app.lol import tools as toolsMod  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.view import career_interface as careerMod  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

_failures = []
_widgets = []

# 复现账号的真实分布：12 灵活 / 6 单双 / 1 斗魂 / 1 海克斯大乱斗
MIXED_QUEUES = [440] * 12 + [420] * 6 + [3100] + [2400]

# 对局时间必须落在「一年以内」：`parseSummonerData()` 会把超过一年的对局丢掉
# （`time.time() - timeStamp / 1000 > 60 * 60 * 24 * 365`）。写死 2023 年的话
# 解析结果必然是空的 —— 那是测试自己的坑，不是被测代码的问题
NOW_MS = int(time.time() * 1000)


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def _run(coro):
    """跑完协程，顺带把 updateInterface 里 create_task 出的小任务排空

    不排空的话关 loop 时会报「Task was destroyed but it is pending」，
    噪音会盖住真正的失败。
    """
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


class sgpOn:
    """临时打开国服 + SGP token，退出时还原（别污染别的用例）"""

    def __enter__(self):
        self.tencent = connector.inTencent
        self.token = connector.sgpToken
        connector.inTencent = True
        connector.sgpToken = 'FAKE-TOKEN'
        return self

    def __exit__(self, *exc):
        connector.inTencent = self.tencent
        connector.sgpToken = self.token
        return False


class FakeCfg:
    """只认 get/set，不落盘；其它属性透传给真实 cfg"""

    def __init__(self):
        self.data = {}

    def __getattr__(self, name):
        return getattr(configMod.cfg, name)

    def get(self, item):
        if id(item) in self.data:
            return self.data[id(item)]

        return getattr(item, 'value', None)

    def set(self, item, value):
        self.data[id(item)] = value


# ---------------------------------------------------------------- 造数据
def sgpGame(gameId, queueId, puuid='PUUID-A', championId=103):
    """SGP SUMMARY 形状的一场（外面包一层 metadata + json）"""
    return {
        'metadata': {'gameId': gameId},
        'json': {
            'gameId': gameId,
            'queueId': queueId,
            'gameCreation': NOW_MS - (gameId % 1000) * 3600000,
            'gameDuration': 1800,
            'mapId': 11,
            'participants': [
                {'puuid': 'OTHER', 'championId': 1, 'kills': 0, 'win': False},
                {'puuid': puuid, 'championId': championId,
                 'kills': 5, 'deaths': 2, 'assists': 7, 'win': True,
                 'gameEndedInEarlySurrender': False, 'teamPosition': 'MIDDLE',
                 'spell1Id': 4, 'spell2Id': 14,
                 'totalMinionsKilled': 180, 'neutralMinionsKilled': 20,
                 'goldEarned': 12000, 'champLevel': 18,
                 'totalDamageDealtToChampions': 25000},
            ],
        },
    }


def lcuGame(queueId, index, puuid='PUUID-A', championId=103):
    """LCU matchlist 形状的一场（`participants[0].stats` 那一套）"""
    return {
        'gameId': 1000 + index,
        'gameCreation': NOW_MS - index * 3600000,
        'gameDuration': 1800,
        'queueId': queueId,
        'mapId': 11,
        'participants': [{
            'puuid': puuid,
            'championId': championId,
            'spell1Id': 4,
            'spell2Id': 14,
            'stats': {
                'kills': 5, 'deaths': 2, 'assists': 7, 'win': True,
                'gameEndedInEarlySurrender': False, 'champLevel': 18,
                'goldEarned': 12000, 'totalMinionsKilled': 180,
                'neutralMinionsKilled': 20,
                'totalDamageDealtToChampions': 25000, 'perk0': 8214,
                'item0': 1001, 'item1': 3006, 'item2': 0, 'item3': 0,
                'item4': 0, 'item5': 0, 'item6': 3340,
            },
        }],
    }


def mixedLcuGames(puuid='PUUID-A'):
    return [lcuGame(queueId, i, puuid) for i, queueId in enumerate(MIXED_QUEUES)]


# ---------------------------------------------------------------- 1~3 SGP
def testSgpPreferred():
    """SGP 一次给满 20 场 → 原样返回，且**不按队列过滤**"""
    games = [sgpGame(4000 + i, queueId)
             for i, queueId in enumerate(MIXED_QUEUES)]
    calls = []
    lcuCalls = []

    async def fakeSGP(puuid, beg, end):
        calls.append((beg, end))
        return {'games': games if beg == 0 else []}

    async def fakeLcu(puuid, beg, end):
        lcuCalls.append((beg, end))
        return {'gameCount': 0, 'games': []}

    stats = {}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', fakeSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20, stats=stats))

    check('SGP 给 20 场 → 返回 20 条', len(got) == 20, len(got))
    check('顺序不变（新的在前）',
          [g['gameId'] for g in got] == [4000 + i for i in range(20)],
          [g['gameId'] for g in got][:5])
    check('凑够即停：只请求 1 页', calls == [(0, 19)], calls)
    check('一页都没退到 LCU', lcuCalls == [], lcuCalls)
    check('不按队列过滤（12 灵活 / 6 单双 / 1 斗魂 / 1 乱斗全在）',
          [g['queueId'] for g in got] == MIXED_QUEUES,
          sorted({g['queueId'] for g in got}))
    check('stats 记翻页 1 / 扫描 20',
          stats.get('pages') == 1 and stats.get('scanned') == 20, stats)
    check('SGP 的扁平 participant 被转成 LCU 形状',
          bool(got) and got[0]['participants'][0]['stats']['kills'] == 5
          and got[0]['participants'][0]['puuid'] == 'PUUID-A',
          got[0]['participants'][0].get('stats') if got else '空表')

    # count 比一页小：只回 count 条，不多翻页
    calls.clear()
    stats2 = {}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', fakeSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got6 = _run(connector.getRecentGames('PUUID-A', 6, stats=stats2))

    check('count=6 时只返回前 6 条', len(got6) == 6, len(got6))
    check('count=6 时取的是最新的 6 场',
          [g['gameId'] for g in got6] == [4000 + i for i in range(6)],
          [g['gameId'] for g in got6])
    check('count=6 时仍然只请求 1 页', calls == [(0, 19)], calls)
    check('count=6 时 stats.pages = 1', stats2.get('pages') == 1, stats2)

    # 历史不够一页：第 1 页 10 场、第 2 页空 -> 返回 10，不抛
    short = [sgpGame(5000 + i, 440) for i in range(10)]
    visited = []

    async def shortSGP(puuid, beg, end):
        visited.append(beg)
        return {'games': short if beg == 0 else []}

    stats3 = {}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', shortSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got10 = _run(connector.getRecentGames('PUUID-A', 20, stats=stats3))

    check('历史只有 10 场时返回 10 条、不抛', len(got10) == 10, len(got10))
    check('翻到空页就收工（请求 2 页）', visited == [0, 20], visited)
    check('stats 的 pages 只算有数据的页（和按队列那条口径一致）',
          stats3.get('pages') == 1 and stats3.get('scanned') == 10, stats3)


# ---------------------------------------------------------------- 4 包裹字典
def testLcuWrapperFallback():
    """SGP 挂掉 → LCU 兜底，且必须拆开「包裹字典」这一层

    本机实测 `/lol-match-history/v1/products/lol/{puuid}/matches` 回的是
    `{"gameBeginDate": "", "gameCount": 20, ..., "games": [20 场]}`。旧代码
    在解析层用 `gamesInfo.get("games")` 恰好穿透，形状一变就整页空白。
    """
    lcuGames = mixedLcuGames()
    calls = []

    async def boomSGP(puuid, beg, end):
        raise RuntimeError('SGP 401')

    async def fakeLcu(puuid, beg, end):
        calls.append((beg, end))
        return {
            'gameBeginDate': '', 'gameEndDate': '',
            'gameCount': 20, 'gameIndexBegin': 0, 'gameIndexEnd': 19,
            'games': lcuGames,
        }

    stats = {}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', boomSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20, stats=stats))

    check('包裹字典 → 20 条（没把 dict 当 list 用）', len(got) == 20, len(got))
    check('包裹字典 → 顺序不变',
          [g['gameId'] for g in got] == [1000 + i for i in range(20)],
          [g['gameId'] for g in got][:5])
    check('包裹字典 → 队列没被筛掉',
          [g['queueId'] for g in got] == MIXED_QUEUES,
          sorted({g['queueId'] for g in got}))
    check('兜底只问一次 LCU（begIndex 0 / endIndex 19）',
          calls == [(0, 19)], calls)
    check('兜底 stats 记 pages 1 / scanned 20',
          stats.get('pages') == 1 and stats.get('scanned') == 20, stats)

    # SGP 一场都没拿到（空页而不是抛异常）也要继续走 LCU，不能直接返回空
    async def emptySGP(puuid, beg, end):
        return {'games': []}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', emptySGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20))

    check('SGP 空页时继续走 LCU 兜底', len(got) == 20, len(got))

    # LCU 直接给裸 list / 下标字典（历史版本见过）也要能用
    shapes = {
        'list[dict]': lcuGames,
        'dict（下标 -> JSON 字符串）':
            {str(i): json.dumps(g) for i, g in enumerate(lcuGames)},
    }

    for name, payload in shapes.items():
        async def fakeLcuShape(puuid, beg, end, _payload=payload):
            return _payload

        with sgpOn(), \
                patch.object(connector,
                             'getSummonerGamesByPuuidViaSGP', boomSGP), \
                patch.object(connector, 'getSummonerGamesByPuuid',
                             fakeLcuShape):
            got = _run(connector.getRecentGames('PUUID-A', 20))

        check(f'LCU 形状 {name} → 也能返回 20 条', len(got) == 20, len(got))


# ---------------------------------------------------------------- 5 不发 SGP
def testNoSgpWhenUnavailable():
    """外服 / 没拿到 token：直接走 LCU，一个 SGP 请求都不发"""
    lcuGames = mixedLcuGames()
    sgpCalls = []
    lcuCalls = []

    async def mustNotRun(puuid, beg, end):
        sgpCalls.append((beg, end))
        return {'games': []}

    async def fakeLcu(puuid, beg, end):
        lcuCalls.append((beg, end))
        return {'gameCount': 20, 'games': lcuGames}

    cases = (('inTencent=False', False, 'FAKE-TOKEN'),
             ('sgpToken=None', True, None))

    for label, tencent, token in cases:
        sgpCalls.clear()
        lcuCalls.clear()
        connector.inTencent = tencent
        connector.sgpToken = token

        with patch.object(connector, 'getSummonerGamesByPuuidViaSGP',
                          mustNotRun), \
                patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
            got = _run(connector.getRecentGames('PUUID-A', 20))

        check(f'{label}：不发 SGP 请求', sgpCalls == [], sgpCalls)
        check(f'{label}：走 LCU 拿到 20 场', len(got) == 20, len(got))
        check(f'{label}：只问一次 LCU', lcuCalls == [(0, 19)], lcuCalls)

    # 用完整还原，别把开关留给后面的用例
    connector.inTencent = False
    connector.sgpToken = None


# ---------------------------------------------------------------- 6 LCU 也炸
def testBothTransportsFail():
    """SGP 抛异常 + LCU 抛异常 → 返回空表，不往外抛"""
    async def boomSGP(puuid, beg, end):
        raise RuntimeError('SGP 401')

    async def boomLcu(puuid, beg, end):
        raise RuntimeError('LCU offline')

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', boomSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', boomLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20))

    check('两条传输都炸时返回空表、不抛', got == [], got)

    connector.inTencent = False
    connector.sgpToken = None

    with patch.object(connector, 'getSummonerGamesByPuuid', boomLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20))

    check('非国服 + LCU 炸时也返回空表', got == [], got)


# ---------------------------------------------------------------- C 未结算局
def testUnsettledGamesSkipped():
    """`gameId` 缺失 / 为 0（刚结束还没结算完）直接跳过，不塞进列表"""
    valid = sgpGame(6001, 420)
    asString = {'json': json.dumps(sgpGame(6002, 440)['json'])}
    unsettled = sgpGame(0, 2400)
    noId = {'metadata': {}, 'json': {
        'queueId': 440, 'gameCreation': 1700000000000, 'participants': [
            {'puuid': 'PUUID-A', 'championId': 103}]}}
    notMine = sgpGame(6003, 420, puuid='SOMEONE-ELSE')

    async def fakeSGP(puuid, beg, end):
        return {'games': [unsettled, noId, valid, asString, notMine]}

    async def fakeLcu(puuid, beg, end):
        return {'gameCount': 0, 'games': []}

    with sgpOn(), \
            patch.object(connector, 'getSummonerGamesByPuuidViaSGP', fakeSGP), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        got = _run(connector.getRecentGames('PUUID-A', 20))

    check('gameId 为 0 / 缺失的对局被跳过', len(got) == 2, len(got))
    check('只留下 gameId 合法的两场',
          [g['gameId'] for g in got] == [6001, 6002],
          [g.get('gameId') for g in got])
    check('json 是字符串时也能解析',
          len(got) > 1 and got[1]['gameId'] == 6002,
          [g.get('gameId') for g in got])
    check('找不到本人的对局被跳过（不把别人的当他的）',
          6003 not in [g['gameId'] for g in got])

    connector.inTencent = False
    connector.sgpToken = None


# ---------------------------------------------------------------- 7 返回体
def testLoadAllGamesBody():
    """`__loadAllGames()` 的返回体：gameCount == len(games)，且不再直连 LCU"""
    page = keep(CareerInterface())
    cfgFake = FakeCfg()
    recentCalls = []
    lcuCalls = []

    async def fakeRecent(puuid, count=20, pageSize=20,
                         maxPages=None, stats=None):
        recentCalls.append((puuid, count))
        return mixedLcuGames(puuid)[:count]

    async def mustNotRun(puuid, beg, end):
        lcuCalls.append((beg, end))
        raise RuntimeError('不该再直连 LCU matchlist')

    cfgFake.set(configMod.cfg.careerGamesNumber, 20)

    with patch.object(careerMod, 'cfg', cfgFake), \
            patch.object(connector, 'getRecentGames', fakeRecent), \
            patch.object(connector, 'getSummonerGamesByPuuid', mustNotRun):
        try:
            data = _run(page._CareerInterface__loadAllGames('PUUID-A'))
        except Exception as e:                     # noqa: BLE001
            data = None
            check('__loadAllGames 不该抛', False, f'{type(e).__name__}: {e}')

    data = data or {}

    check('返回体带 gameCount 键', 'gameCount' in data, sorted(data))
    check('返回体带 games 键', 'games' in data, sorted(data))
    check('gameCount == len(games) == 20',
          data.get('gameCount') == len(data.get('games') or []) == 20,
          (data.get('gameCount'), len(data.get('games') or [])))
    check('不再直连 LCU matchlist（走的是 getRecentGames）',
          lcuCalls == [], lcuCalls)
    check('条数取 cfg.careerGamesNumber',
          recentCalls == [('PUUID-A', 20)], recentCalls)

    # cfg 改成 6 -> 只回 6 场（gameCount 跟着变，不能写死 20）
    recentCalls.clear()
    cfgFake.set(configMod.cfg.careerGamesNumber, 6)

    with patch.object(careerMod, 'cfg', cfgFake), \
            patch.object(connector, 'getRecentGames', fakeRecent), \
            patch.object(connector, 'getSummonerGamesByPuuid', mustNotRun):
        try:
            data6 = _run(page._CareerInterface__loadAllGames('PUUID-A'))
        except Exception as e:                     # noqa: BLE001
            data6 = {}
            check('cfg=6 时也不该抛', False, f'{type(e).__name__}: {e}')

    check('cfg.careerGamesNumber=6 时 gameCount == 6',
          data6.get('gameCount') == 6 == len(data6.get('games') or []),
          data6.get('gameCount'))
    check('条数跟着 cfg 走', recentCalls == [('PUUID-A', 6)], recentCalls)


# ---------------------------------------------------------------- 8 生涯页
class FakeManager:
    """只提供解析对局要用的三个查询，不碰真实 gameData 文件"""

    def getNameMapByQueueId(self, queueId):
        return {'name': '灵活排位', 'map': '召唤师峡谷'}

    def getChampionNameById(self, championId):
        return '九尾妖狐'

    def getMapNameById(self, mapId):
        return '召唤师峡谷'


def loadCareerPage(rawGames):
    """跑一次真实的生涯页加载（只桩掉传输层），返回 page + 调用记录"""
    page = keep(CareerInterface())
    # 看别人 -> isLoginSummoner() 为 False，不去碰 lpTracker 的本地库
    page.loginSummonerPuuid = None
    page.resize(1280, 860)
    page.show()
    app.processEvents()

    cfgFake = FakeCfg()
    cfgFake.set(configMod.cfg.careerGamesNumber, 20)
    summary = {'puuid': 'PUUID-A', 'gameName': '测试召唤师',
               'displayName': '测试召唤师', 'tagLine': '0001',
               'profileIconId': 0, 'summonerLevel': 100,
               'xpSinceLastLevel': 10, 'xpUntilNextLevel': 90,
               'privacy': 'PUBLIC'}
    calls = []

    async def fakeSummoner(puuid):
        return dict(summary)

    async def fakeRecent(puuid, count=20, pageSize=20,
                         maxPages=None, stats=None):
        calls.append(('getRecentGames', puuid, count))
        return list(rawGames)[:count]

    async def fakeRank(puuid):
        return {}

    async def fakeIcon(*args, **kwargs):
        return ''

    async def fakeResolve(puuid, games):
        return {}

    async def fakeTeammates(games, puuid):
        return {'puuid': puuid, 'summoners': []}

    with patch.object(careerMod, 'cfg', cfgFake), \
            patch.object(connector, 'getSummonerByPuuid', fakeSummoner), \
            patch.object(connector, 'getRecentGames', fakeRecent), \
            patch.object(connector, 'getRankedStatsByPuuid', fakeRank), \
            patch.object(connector, 'getProfileIcon', fakeIcon), \
            patch.object(connector, 'getChampionIcon', fakeIcon), \
            patch.object(connector, 'getSummonerSpellIcon', fakeIcon), \
            patch.object(connector, 'getItemIcon', fakeIcon), \
            patch.object(connector, 'getRuneIcon', fakeIcon), \
            patch.object(connector, 'manager', FakeManager()), \
            patch.object(toolsMod, 'resolve', fakeResolve), \
            patch.object(careerMod, 'getRecentTeammates', fakeTeammates):
        _run(page.updateInterface(puuid='PUUID-A'))

    app.processEvents()

    return page, calls


def testCareerAllTab():
    """「全部」页签按实际拿到的场次展示：20 场就说 20，6 场就说 6"""
    page, calls = loadCareerPage(mixedLcuGames())
    summary = page.pager.summaryText()
    expectPages = -(-20 // page.pager.perPage())

    check('「全部」页签是 20 场', len(page.allGames) == 20, len(page.allGames))
    check('分页器写「共 20 场」', '共 20 场' in summary, summary)
    check(f'分页器总页数跟着算（20 场 / 每页 {page.pager.perPage()}）',
          page.pager.pageCount() == expectPages,
          (page.pager.pageCount(), expectPages))
    check('列表用的也是 20 场', len(page.filtered) == 20, len(page.filtered))
    check('走的是 getRecentGames（不是 LCU matchlist）',
          calls and calls[0][0] == 'getRecentGames', calls)
    check('要的条数 = cfg.careerGamesNumber',
          calls and calls[0][2] == 20, calls)

    queues = {g.get('queueId') for g in page.allGames}
    check('四种队列都还在（全部 = 不限队列）',
          {440, 420, 3100, 2400} <= queues, sorted(queues))

    # 真的只有 6 场时不能说 20（防止把 20 写死）
    page6, _ = loadCareerPage(mixedLcuGames()[:6])
    summary6 = page6.pager.summaryText()

    check('只有 6 场时说「共 6 场」', '共 6 场' in summary6, summary6)
    check('6 场只有 1 页', page6.pager.pageCount() == 1,
          page6.pager.pageCount())


# ---------------------------------------------------------------- 9 总览 [04]
class QuietPatchLoader(QThread):
    """公告线程的替身：测试里不联网，也不真开线程去拉 lo.qq.com"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


FAKE_NOTES = {'version': '26.23', 'date': '2026-11-18', 'url': '',
              'fetchedAt': 0, 'stale': False, 'items': []}


def buildOverview():
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view = OverviewInterface()
        view.resize(1280, 860)
        view.show()
        app.processEvents()

    return keep(view)


def testOverviewAllTabFollowsCareer():
    """总览 [04]「全部」吃的是生涯页那份数据，20 场就是 20 行"""
    page, _ = loadCareerPage(mixedLcuGames())
    view = buildOverview()

    with mock.patch('app.common.favorites.load', return_value=[]):
        view.updateInfo({
            'name': '测试召唤师', 'tagLine': '0001', 'puuid': 'PUUID-A',
            'games': page.games,
            'champions': page.champions,
            'rankTable': [],
        })

    app.processEvents()

    records = view._OverviewInterface__records
    pager = view._OverviewInterface__recordsPager
    rows = view._OverviewInterface__recordRows

    check('[04] 全部页签拿到 20 场', len(records) == 20, len(records))
    check('[04] 分页器写「共 20 场」',
          '共 20 场' in pager.summaryText(), pager.summaryText())
    check(f'[04] 分页器总页数按 20 场算（每页 {pager.perPage()}）',
          pager.pageCount() == -(-20 // pager.perPage()), pager.pageCount())
    check('[04] 一屏画满一页的行数',
          len(rows) == min(pager.perPage(), 20),
          (len(rows), pager.perPage()))
    check('[05] 「近 20 场」跟着一起变',
          view._OverviewInterface__champCount.text() == '近 20 场',
          view._OverviewInterface__champCount.text())

    # 翻到最后一页，行里的 gameId 必须都在那 20 场里（没越界、没重复）
    pager.go(pager.pageCount() - 1)
    app.processEvents()
    ids = {g.get('gameId') for g in records}
    check('[04] 20 场 gameId 都在（无重复 / 无丢失）',
          len(ids) == 20, sorted(ids)[:5])


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    app.processEvents()


if __name__ == '__main__':
    testSgpPreferred()
    testLcuWrapperFallback()
    testNoSgpWhenUnavailable()
    testBothTransportsFail()
    testUnsettledGamesSkipped()
    testLoadAllGamesBody()
    testCareerAllTab()
    testOverviewAllTabFollowsCareer()

    dispose()

    print()

    if _failures:
        print(f'FAILED {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
