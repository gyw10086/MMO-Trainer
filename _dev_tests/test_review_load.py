# coding:utf-8
"""赛后复盘：加载链路的重试与降级

钉的是「第一次点进去没数据、退出再进就有」这件事：
客户端还没备好分钟数据时先 GET 会 404，隔一会儿再来就 200。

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

from app.lol import connector as connector_module  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.lol.review import buildReview  # noqa: E402
from app.view.dialogs.review import ReviewDialog  # noqa: E402

FAILED = []


def check(name, ok, detail=''):
    if ok:
        print(f'  ok    {name}')
    else:
        print(f'  FAIL  {name} {detail}')
        FAILED.append(name)


class FakeTimeline:
    def __init__(self, fails):
        self.fails = fails
        self.calls = 0

    async def __call__(self, gameId):
        self.calls += 1

        if self.calls <= self.fails:
            raise RuntimeError('404 Not Found')

        return {'frames': [{'timestamp': 0, 'participantFrames': {},
                            'events': []}]}


def makeDialog():
    dialog = ReviewDialog()
    dialog._ReviewDialog__gameId = 500975082039

    return dialog


def patchTimeline(fake):
    original = connector.getGameTimeline
    connector.getGameTimeline = fake

    return original


def testRetrySucceeds():
    fake = FakeTimeline(fails=2)
    original = patchTimeline(fake)

    try:
        dialog = makeDialog()
        result = asyncio.run(dialog._ReviewDialog__fetchTimeline())
    finally:
        connector.getGameTimeline = original

    check('前两次 404 后能拿到时间轴', result is not None, result)
    check('总共尝试 3 次', fake.calls == 3, fake.calls)


def testRetryGivesUp():
    fake = FakeTimeline(fails=99)
    original = patchTimeline(fake)

    try:
        dialog = makeDialog()
        result = asyncio.run(dialog._ReviewDialog__fetchTimeline())
    finally:
        connector.getGameTimeline = original

    check('一直失败时返回 None（不抛给上层）', result is None, result)
    check('失败时不无限重试', fake.calls == ReviewDialog.TIMELINE_ATTEMPTS,
          fake.calls)


def testOwnerPuuidFallback():
    async def fakeSummoner():
        return {'puuid': 'own-puuid', 'displayName': 'me'}

    original = connector.getCurrentSummoner
    connector.getCurrentSummoner = fakeSummoner

    try:
        dialog = makeDialog()
        puuid = asyncio.run(dialog._ReviewDialog__ownerPuuid())
    finally:
        connector.getCurrentSummoner = original

    check('调用方没给 puuid 时去问客户端', puuid == 'own-puuid', puuid)

    async def boom():
        raise RuntimeError('lcu down')

    original = connector.getCurrentSummoner
    connector.getCurrentSummoner = boom

    try:
        dialog = makeDialog()
        puuid = asyncio.run(dialog._ReviewDialog__ownerPuuid())
    finally:
        connector.getCurrentSummoner = original

    check('问不到时返回空串而不是炸掉', puuid == '', puuid)


def testMissingTimelineStillHasRows():
    detail = {
        'gameId': 1,
        'gameDuration': 1800,
        'teams': [
            {'teamId': 100, 'win': True, 'towerKills': 9, 'dragonKills': 2,
             'baronKills': 1, 'inhibitorKills': 2},
            {'teamId': 200, 'win': False, 'towerKills': 2, 'dragonKills': 0,
             'baronKills': 0, 'inhibitorKills': 0},
        ],
        'participants': [
            {'participantId': i, 'teamId': 100 if i <= 5 else 200,
             'puuid': f'p{i}', 'championId': 1,
             'stats': {'kills': 3, 'deaths': 2, 'assists': 5,
                       'totalDamageDealtToChampions': 15000,
                       'totalDamageTaken': 12000, 'goldEarned': 9000,
                       'totalMinionsKilled': 120, 'visionScore': 20},
             'timeline': {'lane': 'MIDDLE', 'role': 'SOLO'}}
            for i in range(1, 11)
        ],
    }

    review = buildReview(detail, None, 'p1')

    check('没有时间轴也照样出十人表',
          len(review['blue']) == 5 and len(review['red']) == 5,
          (len(review['blue']), len(review['red'])))
    check('没有时间轴时 timelineAvailable 为 False',
          review['timelineAvailable'] is False, review.get('timelineAvailable'))
    check('没有时间轴时 series 为空', review['series'] == [], review['series'])
    check('目标数走 teams 字段（不依赖 firstDargon）',
          review['objectives']['blue']['tower'] == 9, review['objectives'])


def testRetryRowVisibility():
    dialog = makeDialog()

    dialog._ReviewDialog__review = {
        'win': True, 'minutes': 30, 'kills': {'blue': 1, 'red': 0},
        'gold': {'blue': 1, 'red': 0}, 'objectives': {}, 'series': [],
        'marks': [], 'blue': [], 'red': [], 'timelineAvailable': False,
    }
    dialog._ReviewDialog__render()

    check('缺时间轴时露出重试行', dialog._ReviewDialog__retryRow.isVisibleTo(dialog)
          or not dialog._ReviewDialog__retryRow.isHidden(),
          dialog._ReviewDialog__retryRow.isHidden())

    dialog._ReviewDialog__review = dict(
        dialog._ReviewDialog__review,
        series=[{'minute': 0, 'blue': 1, 'red': 1, 'delta': 0},
                {'minute': 1, 'blue': 2, 'red': 2, 'delta': 0}],
        timelineAvailable=True)
    dialog._ReviewDialog__render()

    check('有曲线时收起重试行',
          dialog._ReviewDialog__retryRow.isHidden(),
          dialog._ReviewDialog__retryRow.isHidden())


def testLinkage():
    """四处联动：点事件 → 曲线定位 + 事件条选中 + 表格高亮当事人"""
    blue = [{
        'puuid': 'p1', 'name': 'Me', 'championId': 64, 'teamId': 100,
        'kills': 2, 'deaths': 1, 'assists': 3, 'kda': 5.0,
        'damageShare': 0.3, 'takenShare': 0.2, 'killParticipation': 0.6,
        'score': 8.0, 'goldEarned': 12000, 'position': 'JUNGLE',
        'goldShare': 0.2, 'damage': 20000, 'taken': 15000, 'cs': 120,
    }]
    red = [{
        'puuid': 'p2', 'name': 'Rival', 'championId': 103, 'teamId': 200,
        'kills': 1, 'deaths': 2, 'assists': 1, 'kda': 1.0,
        'damageShare': 0.25, 'takenShare': 0.3, 'killParticipation': 0.5,
        'score': 4.0, 'goldEarned': 11000, 'position': 'MIDDLE',
        'goldShare': 0.2, 'damage': 15000, 'taken': 18000, 'cs': 130,
    }]
    events = [{
        'id': 'ev-1', 'kind': 'kill', 'minute': 5, 't': 300, 'side': 'blue',
        'text': 'Me → Rival', 'solo': True, 'map': (0.25, 0.3),
        'participants': ['p1', 'p2'], 'killer': 'p1', 'victim': 'p2',
    }, {
        'id': 'ev-2', 'kind': 'objective', 'sub': 'monster', 'minute': 9,
        't': 540, 'side': 'red', 'text': '首龙', 'solo': False,
        'map': (0.6, 0.55), 'participants': ['p2'], 'killer': 'p2', 'victim': '',
    }]

    dialog = makeDialog()
    dialog._ReviewDialog__review = {
        'win': True, 'minutes': 20,
        'kills': {'blue': 2, 'red': 1},
        'gold': {'blue': 30000, 'red': 28000},
        'objectives': {'blue': {'tower': 1, 'dragon': 1, 'baron': 0},
                       'red': {'tower': 0, 'dragon': 0, 'baron': 0}},
        'series': [{'minute': 0, 'blue': 0, 'red': 0, 'delta': 0},
                   {'minute': 20, 'blue': 30000, 'red': 28000, 'delta': 2000}],
        'marks': [{'minute': 9, 'side': 'red', 'teamId': 200, 'label': '首龙'}],
        'phases': [{'label': '0–10 分', 'start': 0, 'end': 10, 'entries': [],
                    'delta': 1000, 'killCount': 2}],
        'events': events, 'blue': blue, 'red': red, 'me': {'puuid': 'p1'},
        'timelineAvailable': True, 'mvp': 'p1',
    }
    dialog._ReviewDialog__render()

    check('两个事件都进了联动表', set(dialog._ReviewDialog__events) == {'ev-1', 'ev-2'},
          dialog._ReviewDialog__events.keys())

    dialog._ReviewDialog__selectEvent('ev-1')
    check('点事件后曲线标到那一分钟',
          dialog._ReviewDialog__chart.selectedMinute == 5,
          dialog._ReviewDialog__chart.selectedMinute)
    check('点事件后事件条选中同一张卡',
          dialog._ReviewDialog__strip._EventStrip__cards['ev-1']._EventCard__selected,
          '')
    rows = dialog._ReviewDialog__rows
    selectedRows = [row for row in rows if row._ReviewRow__selected]
    check('点事件后高亮当事人那行', len(selectedRows) == 2, len(selectedRows))

    dialog._ReviewDialog__selectPlayer('p2')
    check('点表格行后小地图只留这个人',
          dialog._ReviewDialog__minimap._MinimapPanel__player == 'p2',
          dialog._ReviewDialog__minimap._MinimapPanel__player)
    check('点表格行不残留事件选中',
          dialog._ReviewDialog__strip._EventStrip__cards['ev-1']._EventCard__selected
          is False, '')

    dialog._ReviewDialog__clearSelection()
    check('点空白处清空选中',
          dialog._ReviewDialog__chart.selectedMinute is None
          and dialog._ReviewDialog__minimap._MinimapPanel__selected == '',
          dialog._ReviewDialog__chart.selectedMinute)


if __name__ == '__main__':
    testRetrySucceeds()
    testRetryGivesUp()
    testOwnerPuuidFallback()
    testMissingTimelineStillHasRows()
    testRetryRowVisibility()
    testLinkage()

    print()

    if FAILED:
        print(f'失败 {len(FAILED)} 项: {FAILED}')
        sys.exit(1)

    print('复盘加载链路回归全部通过')
    os._exit(0)
