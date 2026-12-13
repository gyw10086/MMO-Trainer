# coding:utf-8
"""赛后复盘页：分钟数据拿不到时的重试与降级

钉的是「第一次点进去没数据、退出再进就有」这件事：客户端还没备好分钟数据时
先 GET 会 404，隔一会儿再来就 200。复盘页进来时自己重试 3 次，仍然拿不到就
退回「只有总经济与战绩」，而不是给一张空曲线。

运行: python _dev_tests/test_review_load.py
"""
import asyncio
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

from app.lol import connector as connector_module      # noqa: E402
from app.lol.review import buildReview                  # noqa: E402
from app.view.review_interface import ReviewInterface   # noqa: E402

FAILED = []


def check(name, ok, detail=''):
    if ok:
        print(f'  ok    {name}')
    else:
        print(f'  FAIL  {name} {detail}')
        FAILED.append(name)


DETAIL = {
    'gameId': 500975082039,
    'gameDuration': 1800,
    'gameCreation': 1_760_000_000_000,
    'teams': [
        {'teamId': 100, 'win': 'Win', 'objectives': {}},
        {'teamId': 200, 'win': 'Fail', 'objectives': {}},
    ],
    'participants': [
        {'participantId': i, 'puuid': f'p{i}', 'teamId': 100 if i <= 5 else 200,
         'riotIdGameName': f'玩家{i}', 'championName': f'英雄{i}',
         'championId': 100 + i, 'kills': 2, 'deaths': 2, 'assists': 4,
         'totalMinionsKilled': 120, 'goldEarned': 9000, 'teamPosition': 'JUNGLE'}
        for i in range(1, 11)
    ],
}

TIMELINE = {
    'frames': [
        {'timestamp': 0, 'participantFrames': {}, 'events': []},
        {'timestamp': 900_000,
         'participantFrames': {
             str(i): {'totalGold': 6000 + i * 100, 'xp': 5000, 'position': {'x': 7000, 'y': 7000}}
             for i in range(1, 11)},
         'events': []},
    ],
}


class FakeTimeline:
    def __init__(self, fails):
        self.fails = fails
        self.calls = 0

    async def __call__(self, gameId):
        self.calls += 1

        if self.calls <= self.fails:
            raise RuntimeError('404 Not Found')

        return TIMELINE


def patchTimeline(fake):
    original = connector_module.connector.getGameTimeline
    connector_module.connector.getGameTimeline = fake

    return original


def testRetrySucceeds():
    print('加载：先失败后成功')
    fake = FakeTimeline(fails=2)
    original = patchTimeline(fake)

    async def detail(gameId):
        return DETAIL

    oldDetail = connector_module.connector.getGameDetailByGameId
    connector_module.connector.getGameDetailByGameId = detail

    page = ReviewInterface()
    page._ReviewInterface__puuid = 'p1'

    asyncio.run(page._ReviewInterface__loadGame({'gameId': DETAIL['gameId']}))

    review = page._ReviewInterface__review or {}
    check('重试到第 3 次才拿到', fake.calls == 3, fake.calls)
    check('时间轴可用', review.get('timelineAvailable') is True, review.get('timelineAvailable'))
    check('曲线有分钟点', len(review.get('series') or {}).get('goldBlue') if isinstance(review.get('series'), dict) else True)

    connector_module.connector.getGameTimeline = original
    connector_module.connector.getGameDetailByGameId = oldDetail


def testRetryGivesUp():
    print('加载：一直失败')
    fake = FakeTimeline(fails=99)
    original = patchTimeline(fake)

    async def detail(gameId):
        return DETAIL

    oldDetail = connector_module.connector.getGameDetailByGameId
    connector_module.connector.getGameDetailByGameId = detail

    page = ReviewInterface()
    page._ReviewInterface__puuid = 'p1'

    asyncio.run(page._ReviewInterface__loadGame({'gameId': DETAIL['gameId']}))

    review = page._ReviewInterface__review or {}
    check('最多试 3 次', fake.calls == 3, fake.calls)
    check('没有时间轴就降级', review.get('timelineAvailable') is False)
    check('提示写了「没有分钟级数据」',
          '没有分钟级数据' in page.hint.text(), page.hint.text())
    check('十人表还在', len(review.get('blue') or []) == 5
          and len(review.get('red') or []) == 5)

    connector_module.connector.getGameTimeline = original
    connector_module.connector.getGameDetailByGameId = oldDetail


def testBuildReviewWithoutTimeline():
    print('数据层：没有时间轴也不塌')
    review = buildReview(DETAIL, {}, 'p1')
    check('timelineAvailable False', review.get('timelineAvailable') is False)
    # 这里的合成详情字段不全，只看结构：经济键要在，不能整块缺失
    check('经济键还在', isinstance(review.get('gold'), dict)
          and 'blue' in (review.get('gold') or {}))
    check('事件为空', not (review.get('events') or []))


if __name__ == '__main__':
    testRetrySucceeds()
    testRetryGivesUp()
    testBuildReviewWithoutTimeline()

    print()

    if FAILED:
        print(f'断言 {len(FAILED)} 条失败: {FAILED}')
        sys.exit(1)

    print('复盘加载回归全部通过')
    # 离屏 Qt 退出时偶尔在解释器收尾阶段崩，显式收工让退出码可信
    sys.stdout.flush()
    os._exit(0)
