# coding:utf-8
"""connector.getRawGames：直出「每局十人」的原始对局

`getRecentGames` 会把每局裁剪成只剩本人一条 participant（`__sgpGameToLcu`
只保留 `participants[0]`），所以侦查卡看别人、复盘算队内占比，都拿不到数据。
这个读法专门解决这件事，测试要钉住三点：

1. **形状**：SGP 的一页有三种形态（list / dict / 元素是 JSON 字符串，
   外面可能还套一层 `{'metadata', 'json'}`），全部要收
2. **限速**：侦查卡一局查 10 个人，不排队就是 10 个并发。SGP 被限流时
   **不报错**，返回 `{"games": []}` —— 表现是「查了但什么都没有」
3. **空结果不缓存**：把限流产生的空页缓存 10 分钟，等于连续十分钟都
   显示「这个人没有战绩」

全部离线，不发真实请求。

运行: python _dev_tests/test_raw_games.py
"""
import asyncio
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.lol import connector as C  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def game(gameId=1, queueId=420):
    return {'gameId': gameId, 'queueId': queueId,
            'participants': [{'puuid': 'A', 'win': True}]}


def makeConnector(sgpToken='token', inTencent=True):
    """不跑 __init__：那里会碰 cfg / 信号，测试只要一个空壳"""
    obj = C.LolClientConnector.__new__(C.LolClientConnector)
    obj.inTencent = inTencent
    obj.sgpToken = sgpToken
    obj._LolClientConnector__rawGames = {}
    obj._LolClientConnector__sgpPositions = {}
    obj._LolClientConnector__rawGameAt = 0.0
    obj.calls = []

    async def fakeSgp(puuid, beg, end):
        obj.calls.append((puuid, beg, end))

        if obj.responder:
            return obj.responder(puuid, beg, end)

        return {'games': [game(1), game(2)]}

    obj.getSummonerGamesByPuuidViaSGP = fakeSgp
    obj.responder = None

    return obj


def testUnwrap():
    unwrap = C.LolClientConnector._LolClientConnector__unwrapGames

    def ids(payload):
        """取 gameId 列表而不是直接下标

        直接 `[0]` 的话，解包逻辑一旦坏掉就是 IndexError 把整个套件崩掉，
        看到的是 traceback 而不是「哪一条不对」—— 崩溃不算测出来。
        """
        return [g.get('gameId') for g in unwrap(payload)]

    check('list[dict]', ids({'games': [game(1), game(2)]}) == [1, 2])
    check('dict 按下标做 key', ids({'games': {'0': game(1), '1': game(2)}}) == [1, 2])
    check('元素套一层 json',
          ids({'games': [{'metadata': {}, 'json': game(3)}]}) == [3])
    check('json 是字符串',
          ids({'games': [{'json': json.dumps(game(4))}]}) == [4])
    check('坏 JSON 被跳过',
          ids({'games': [{'json': '{bad'}, game(5)]}) == [5])
    check('没有 participants 的被跳过',
          ids({'games': [{'gameId': 9}, game(6)]}) == [6])
    check('空输入返回空',
          unwrap({}) == [] and unwrap(None) == [])


def testGuards():
    async def run():
        obj = makeConnector()

        empty = await obj.getRawGames('', 20)
        check('空 puuid 直接返回 []', empty == [])

        foreign = makeConnector(inTencent=False)
        check('非国服返回 []', await foreign.getRawGames('A', 20) == [])
        check('非国服不发请求', foreign.calls == [], foreign.calls)

        noToken = makeConnector(sgpToken=None)
        check('没 token 返回 []', await noToken.getRawGames('A', 20) == [])
        check('没 token 不发请求', noToken.calls == [], noToken.calls)

    asyncio.run(run())


def testFetchAndCache():
    async def run():
        old = C.RAW_GAME_GAP
        C.RAW_GAME_GAP = 0.01

        try:
            obj = makeConnector()

            games = await obj.getRawGames('A', 20)
            check('拿到两场', len(games) == 2, len(games))
            check('每场都是解包后的 game dict',
                  games[0].get('participants') is not None)
            check('请求参数是 0..count-1', obj.calls == [('A', 0, 19)],
                  obj.calls)

            before = len(obj.calls)
            again = await obj.getRawGames('A', 20)
            check('同一份走缓存', len(obj.calls) == before, len(obj.calls))
            check('缓存返回同样场次', len(again) == 2)

            await obj.getRawGames('B', 20)
            check('换个人重新请求', len(obj.calls) == before + 1, len(obj.calls))
        finally:
            C.RAW_GAME_GAP = old

    asyncio.run(run())


def testEmptyNotCached():
    async def run():
        old = C.RAW_GAME_GAP
        C.RAW_GAME_GAP = 0.01

        try:
            obj = makeConnector()
            obj.responder = lambda *a: {'games': []}

            first = await obj.getRawGames('A', 20)
            check('空页返回 []', first == [])

            second = await obj.getRawGames('A', 20)
            check('空页也返回 []', second == [])
            check('空页不进缓存（会重新请求）', len(obj.calls) == 2,
                  len(obj.calls))

            # 限流恢复之后应该能拿到数据
            obj.responder = None
            third = await obj.getRawGames('A', 20)
            check('恢复后拿到数据', len(third) == 2, len(third))
        finally:
            C.RAW_GAME_GAP = old

    asyncio.run(run())


def testThrottle():
    async def run():
        old = C.RAW_GAME_GAP
        C.RAW_GAME_GAP = 0.12

        try:
            obj = makeConnector()
            obj  # 防止 lint

            t0 = time.time()
            await obj.getRawGames('A', 20)
            await obj.getRawGames('B', 20)
            await obj.getRawGames('D', 20)
            spent = time.time() - t0

            # 三次请求之间至少隔两档间隔
            check('串行限速生效', spent >= 0.24, f'{spent:.3f}s')
            check('三次都发了', len(obj.calls) == 3, len(obj.calls))
        finally:
            C.RAW_GAME_GAP = old

    asyncio.run(run())


def testErrorSwallowed():
    async def run():
        old = C.RAW_GAME_GAP
        C.RAW_GAME_GAP = 0.01

        try:
            obj = makeConnector()

            def boom(*a):
                raise RuntimeError('sgp down')

            obj.responder = boom
            result = await obj.getRawGames('A', 20)
            check('请求异常返回 []（不把异常抛给 UI）', result == [], result)
        finally:
            C.RAW_GAME_GAP = old

    asyncio.run(run())


def testTrim():
    async def run():
        oldGap = C.RAW_GAME_GAP
        oldMax = C.RAW_GAME_MAX
        C.RAW_GAME_GAP = 0.001
        C.RAW_GAME_MAX = 3

        try:
            obj = makeConnector()

            for i in range(6):
                await obj.getRawGames(f'P{i}', 20)

            cache = obj._LolClientConnector__rawGames
            check('缓存条目被裁到上限', len(cache) <= 3, len(cache))
        finally:
            C.RAW_GAME_GAP = oldGap
            C.RAW_GAME_MAX = oldMax

    asyncio.run(run())


def testPositionsCache():
    """getSgpPositions：只缓存分路表，不缓存整页原始对局"""
    async def run():
        old = C.RAW_GAME_GAP
        C.RAW_GAME_GAP = 0.001

        try:
            obj = makeConnector()
            obj.responder = lambda *a: {'games': [{
                'gameId': 7,
                'participants': [
                    {'puuid': 'A', 'teamPosition': 'JUNGLE'},
                    {'puuid': 'B', 'teamPosition': 'MIDDLE'},
                ],
            }]}

            got = await obj.getSgpPositions('A', 7, 20)
            check('拿到十人分路', got == {'A': 'JUNGLE', 'B': 'MIDDLE'}, got)

            before = len(obj.calls)
            again = await obj.getSgpPositions('A', 7, 20)
            check('同一人同一页走缓存（不再请求）',
                  len(obj.calls) == before and again == got)

            check('不在这一页的局返回空',
                  await obj.getSgpPositions('A', 99, 20) == {})

            table = obj._LolClientConnector__sgpPositions
            check('缓存里存的分路表不含 participants',
                  all('participants' not in str(value)
                      for _expire, value in table.values()))

            obj.responder = lambda *a: {'games': []}
            empty = await obj.getSgpPositions('Z', 1, 20)
            check('空页不写缓存', empty == {} and
                  ('Z', 20) not in obj._LolClientConnector__sgpPositions)
        finally:
            C.RAW_GAME_GAP = old

    asyncio.run(run())


def main():
    testUnwrap()
    testGuards()
    testFetchAndCache()
    testEmptyNotCached()
    testThrottle()
    testErrorSwallowed()
    testTrim()
    testPositionsCache()

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('原始对局读取全部通过')


if __name__ == '__main__':
    main()
