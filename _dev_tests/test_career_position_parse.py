# coding:utf-8
"""按队列战绩的「分路」解析回归 —— `parseGameRows` 真的会补分路

## 回归背景

把 `career_interface.__parseGames` 提到 `tools.parseGameRows` 时，分路那行
写成了 `resolvePositions(...)` —— 那是 `career_interface` 里
`from app.lol.positions import resolve as resolvePositions` 的**别名**，
而 `tools.py` 顶部导入的就是原名 `resolve`。于是：

* `NameError` 被同一个函数的 `except Exception` 吞掉 → `positions` 恒为 `{}`
* `parseGameData()` 只能走兜底链（惩戒 = 打野 / 辅助装 = 辅助 / 老 lane+role）
* SGP 的权威 `teamPosition` 一次都没用上 → 生涯页切单双 / 灵活 / 大乱斗，
  20 行的分路**全空白**；总览 [04] 按模式页签同样

## 为什么原来的 46 个测试全绿也没抓住

`test_career_modes` 把 `CareerInterface.__parseGames` 换成了 fake，
`test_career_queue_deep` 把 `OV.parseGameRows` 换成了 fake ——
谁都没真跑过这一段。所以这个文件**不 mock `resolve` / `parseGameData`**，
只桩掉 LCU/SGP 传输层（`manager` / 图标 / `getSummonerGamesByPuuidViaSGP`）
和 `positions` 的落盘（绝不写用户的 `%APPDATA%\\Seraphine\\positions.json`）。

## 断言怎么才有区分度

测试里那一场：本人 `teamPosition='JUNGLE'`，但**不带惩戒、不带辅助装、
`lane/role` 都是 `NONE`** —— 兜底链认不出来。所以：

* SGP 没给数据 → 分路必须是空（证明兜底链确实认不出这场）
* SGP 给了 `teamPosition` → 分路必须是 `JUNGLE`（证明走的是 resolve 那条路）

只要 `parseGameRows` 里再把 `resolve` 写错名字，第一条断言立刻红。

运行: python _dev_tests/test_career_position_parse.py
"""
import asyncio
import os
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.components.career_row import positionText  # noqa: E402
from app.lol import positions as posMod  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.lol.positions import resolveOne  # noqa: E402
from app.lol.tools import parseGameRows  # noqa: E402

_failures = []

PUUID = 'PUUID-POS-A'
OTHER = 'PUUID-POS-B'

# 闪现 + 传送：不带惩戒（11），兜底链判不出打野
SPELL_FLASH = 4
SPELL_TELEPORT = 12


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def mine(teamPosition, lane='NONE', role='NONE'):
    """本人 participant：官方位置有，但兜底链认不出来"""
    return {
        'puuid': PUUID,
        'championId': 64,
        'spell1Id': SPELL_FLASH,
        'spell2Id': SPELL_TELEPORT,
        'teamPosition': teamPosition,
        'individualPosition': 'Invalid',
        'lane': lane,
        'role': role,
        'stats': {
            'champLevel': 18, 'kills': 5, 'deaths': 2, 'assists': 7,
            'item0': 1001, 'item1': 3006, 'item2': 6672,
            'item3': 0, 'item4': 0, 'item5': 0, 'item6': 3340,
            'perk0': 8214,
            'totalMinionsKilled': 180, 'neutralMinionsKilled': 20,
            'goldEarned': 12000, 'totalDamageDealtToChampions': 25000,
            'gameEndedInEarlySurrender': False, 'win': True,
        },
    }


def rawGame(gameId, teamPosition, queueId=420):
    """`getRecentGamesByQueues()` 交给 `parseGameRows` 的那种形状

    本人已经在 `participants[0]`（`__sgpGameToLcu` 会挪过去）。
    """
    return {
        'gameId': gameId,
        'gameCreation': 1700000000000,
        'gameDuration': 1800,
        'queueId': queueId,
        'mapId': 11,
        'participants': [mine(teamPosition)],
    }


class FakeManager:
    """只提供 `parseGameData` 要的那几个查表方法"""

    queues = {420: {'mapId': 11, 'name': '排位'}}

    def getNameMapByQueueId(self, queueId):
        return {'name': '单双排', 'map': '召唤师峡谷'}

    def getMapNameById(self, mapId):
        return '召唤师峡谷'

    def getChampionNameById(self, championId):
        return '盲僧'


def sgpPayload(gameId, teamPosition):
    """SGP SUMMARY：`_fillFromSGP` 从这里读 teamPosition"""
    me = mine(teamPosition)
    teammate = dict(me, puuid=OTHER, teamPosition='TOP')

    return {'games': [{'metadata': {'gameId': gameId},
                       'json': {'gameId': gameId, 'queueId': 420,
                                'participants': [teammate, me]}}]}


def stubs(sgp):
    """桩掉传输层 + 缓存落盘；`sgp` 是 `async (puuid, beg, end) -> dict`"""
    async def noIcon(*args, **kwargs):
        return ''

    return [
        mock.patch.object(connector, 'manager', FakeManager()),
        mock.patch.object(connector, 'getChampionIcon', noIcon),
        mock.patch.object(connector, 'getSummonerSpellIcon', noIcon),
        mock.patch.object(connector, 'getItemIcon', noIcon),
        mock.patch.object(connector, 'getRuneIcon', noIcon),
        mock.patch.object(connector, 'getSummonerGamesByPuuidViaSGP', sgp),
        # 缓存：内存里空表 + 不落盘（绝不碰用户的 positions.json）
        mock.patch.object(posMod, '_cache', {}),
        mock.patch.object(posMod, '_lastFill', {}),
        mock.patch.object(posMod, '_save', lambda: None),
    ]


def parseWith(sgp, teamPosition, gameId=9001, queueId=420):
    game = rawGame(gameId, teamPosition, queueId)
    patches = stubs(sgp)

    for patch in patches:
        patch.start()

    try:
        return _run(parseGameRows([game], PUUID))
    finally:
        for patch in reversed(patches):
            patch.stop()


def testOfficialPositionWins():
    """SGP 的 teamPosition 必须被用上（回归点：写成 resolvePositions 时这里是空）"""
    for teamPosition, expected, text in (
            ('JUNGLE', 'JUNGLE', '打野'),
            ('MIDDLE', 'MIDDLE', '中路'),
            ('UTILITY', 'UTILITY', '辅助'),
            ('TOP', 'TOP', '上单')):

        async def fakeSGP(puuid, beg, end, _pos=teamPosition):
            return sgpPayload(9001, _pos)

        games = parseWith(fakeSGP, teamPosition)

        check(f'解析出这场对局（{teamPosition}）', len(games) == 1, len(games))

        if not games:
            continue

        check(f'SGP teamPosition={teamPosition} 用上了官方分路',
              games[0].get('position') == expected,
              games[0].get('position'))
        check(f'{expected} 渲染成「{text}」',
              positionText(games[0]) == text, positionText(games[0]))


def testFallbackCannotGuess():
    """反向：SGP 什么也没给时，这场必须解析不出分路

    兜底链（惩戒 / 辅助装 / 老 lane+role）对这场无能为力 —— 所以上面那些
    断言的值只可能来自 `resolve()`。`resolve` 名字写错（`positions` 恒为 {}）
    时这里依然为空，而上面会红。
    """
    async def emptySGP(puuid, beg, end):
        return {'games': []}

    for teamPosition in ('JUNGLE', 'MIDDLE'):
        games = parseWith(emptySGP, teamPosition, gameId=9100)

        check(f'没有 SGP 数据时这条也解析出来了（{teamPosition}）',
              len(games) == 1, len(games))

        if not games:
            continue

        check(f'兜底链认不出 {teamPosition}（分路留空，不瞎猜）',
              games[0].get('position') == '', games[0].get('position'))

    # 直接证明兜底链本身：同一份 participant 交给 resolveOne
    for teamPosition in ('JUNGLE', 'MIDDLE', 'UTILITY', 'TOP'):
        check(f'resolveOne 认不出 teamPosition={teamPosition}',
              resolveOne(mine(teamPosition), '') == '',
              resolveOne(mine(teamPosition), ''))


def testSgpFailureDoesNotBreak():
    """SGP 挂了：不能抛，也不能把整块战绩变空"""
    async def boomSGP(puuid, beg, end):
        raise RuntimeError('SGP 401')

    games = parseWith(boomSGP, 'JUNGLE', gameId=9200)

    check('SGP 抛异常时仍然解析出这场对局', len(games) == 1, len(games))
    check('SGP 抛异常时分路留空（不瞎猜、不崩）',
          games and games[0].get('position') == '',
          games[0].get('position') if games else None)


def testAramNoPosition():
    """大乱斗（450）本来就不显示分路：官方也不给，别让算法造一个"""
    async def emptySGP(puuid, beg, end):
        return {'games': []}

    games = parseWith(emptySGP, 'Invalid', gameId=9400, queueId=450)

    check('大乱斗也解析出一行', len(games) == 1, len(games))
    check('大乱斗不显示分路',
          games and games[0].get('position') == '',
          games[0].get('position') if games else None)


if __name__ == '__main__':
    testOfficialPositionWins()
    testFallbackCannotGuess()
    testSgpFailureDoesNotBreak()
    testAramNoPosition()

    print()

    if _failures:
        print(f'FAILED {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
