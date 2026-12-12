# coding:utf-8
"""玩家卡标签：角标优先级与开关、浮层指标块、设置页分组

覆盖这些改动：

  - 「我」永远排第一，关掉开关就不出现
  - 每个标签开关都真的能关掉（关掉以后不进角标，但别的还能顶上）
  - 评分角标默认关，开了也只有 ≥ 7 分才亮
  - 场均单杀不进角标（只进浮层）
  - `metricSummary()`：重开局跳过、占比封顶 1.0、缺数据返回 games=0
  - 指标块按开关增减格子（团队三项 8 项 / 关掉 6 项 / 再开经济占比 9 项）
  - 浮层里真的挂上了指标块
  - 设置页有「玩家卡标签」页、四组、十三张卡

运行: python _dev_tests/test_player_tags.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.common.config import cfg                       # noqa: E402
from app.components.metric_block import (MetricBlock,   # noqa: E402
                                         formatMetric, visibleMetrics)
from app.lol import game_data as GD                     # noqa: E402
from app.lol.player_stats import metricSummary          # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


class _Config:
    """临时改配置项，退出时还原"""

    def __init__(self, **values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for name, value in self.values.items():
            item = getattr(cfg, name)
            self.saved[name] = (item, cfg.get(item))
            cfg.set(item, value)
        return self

    def __exit__(self, *args):
        for item, value in self.saved.values():
            cfg.set(item, value)
        return False


def makeGames(count=2):
    """造几局带全队数据对局

    团队占比必须整局 10 人，所以每局都补满 5 个队友。
    """
    games = []

    for index in range(count):
        mates = [
            {'puuid': 'me', 'teamId': 100, 'win': index % 2 == 0,
             'kills': 9, 'deaths': 2, 'assists': 9,
             'totalMinionsKilled': 110, 'neutralMinionsKilled': 20,
             'totalDamageDealtToChampions': 24000, 'goldEarned': 12000,
             'totalDamageTaken': 18000, 'visionScore': 30,
             'timePlayed': 1400},
        ]

        for slot in range(4):
            mates.append({
                'puuid': f'mate{slot}', 'teamId': 100, 'kills': 4,
                'totalDamageDealtToChampions': 15000,
                'totalDamageTaken': 25000, 'goldEarned': 11000,
            })

        games.append({'queueId': 420, 'gameId': index, 'participants': mates})

    return games


def findBadge(badges, text):
    return any(item[0].startswith(text) for item in badges)


def testIsSelf():
    print('\n== 是不是本地账号 ==')

    original = GD._localSummoner
    GD._localSummoner = lambda: {'puuid': 'p1', 'gameName': 'A', 'tagLine': '1234'}

    try:
        check('puuid 对得上', GD._isSelf('p1'))
        check('puuid 对不上', not GD._isSelf('p2'))
        check('没有 puuid 时按名字比', GD._isSelf(name='A', tagLine='1234'))
        check('名字不同不算', not GD._isSelf(name='B', tagLine='1234'))
        check('什么都没给不算', not GD._isSelf())
    finally:
        GD._localSummoner = original

    check('未登录时不误判（本地信息为空）', not GD._isSelf('p1'))


def testBadges():
    print('\n== 角标优先级与开关 ==')

    with _Config(showSelfTag=True, showPremadeTag=True):
        badges = GD.buildBadges({'isSelf': True, 'premade': 3})
        check('「我」排第一', badges[0] == ('我', 'muted'), badges)
        check('第二位留给开黑', badges[1][0] == '开黑 3', badges)

    with _Config(showSelfTag=False):
        badges = GD.buildBadges({'isSelf': True, 'premade': 3})
        check('关掉「我」就不出现', not findBadge(badges, '我'), badges)

    with _Config(showPremadeTag=False):
        badges = GD.buildBadges({'premade': 3})
        check('关掉开黑就不出现', not findBadge(badges, '开黑'), badges)

    with _Config(showStreakTag=False):
        badges = GD.buildBadges({'streak': ('win', 4)})
        check('关掉连胜就不出现', not findBadge(badges, '连胜'), badges)

    with _Config(showFateTag=False):
        badges = GD.buildBadges({'fateFlag': 'enemy'})
        check('关掉上局对手就不出现', not findBadge(badges, '上局'), badges)

    with _Config(showHighWinRateTag=False):
        badges = GD.buildBadges({'winRate': 70})
        check('关掉高胜率就不出现', not findBadge(badges, '高胜率'), badges)

    print('\n== 评分角标与场均单杀 ==')

    card = {'scout': {'metrics': {'games': 20, 'score': 7.6}}}

    with _Config(showScoreTag=False):
        check('默认关着', not findBadge(GD.buildBadges(card), '评分'))

    with _Config(showScoreTag=True):
        badges = GD.buildBadges(card)
        check('开了且 ≥ 7 才亮', findBadge(badges, '评分 7.6'), badges)

        low = {'scout': {'metrics': {'games': 20, 'score': 6.9}}}
        check('不到 7 分不亮', not findBadge(GD.buildBadges(low), '评分'))

    solo = {'scout': {'traits': [{'key': 'solo', 'text': '场均单杀 1.4',
                                  'tone': 'violet'}]}}
    check('场均单杀不进角标', not findBadge(GD.buildBadges(solo), '单杀'))

    with _Config(showRoleTag=False):
        role = {'scout': {'traits': [{'key': 'role', 'text': '补位 2场',
                                      'tone': 'brand'}]}}
        check('关掉补位就不出现', not findBadge(GD.buildBadges(role), '补位'))


def testFilterTraits():
    print('\n== 画像标签跟着开关走 ==')

    traits = [
        {'key': 'role', 'text': '补位 2场'},
        {'key': 'solo', 'text': '场均单杀 1.4'},
        {'key': 'private', 'text': '生涯隐藏'},
    ]

    with _Config(showRoleTag=True, showSoloTag=False):
        keys = [item['key'] for item in GD.filterTraits(traits)]
        check('场均单杀默认被筛掉', 'solo' not in keys, keys)
        check('生涯隐藏不被筛（它不是可选项）', 'private' in keys, keys)

    with _Config(showSoloTag=True):
        keys = [item['key'] for item in GD.filterTraits(traits)]
        check('开起来就回来', 'solo' in keys, keys)

    with _Config(showRoleTag=False):
        keys = [item['key'] for item in GD.filterTraits(traits)]
        check('关掉补位就没了', 'role' not in keys, keys)

    check('空输入不炸', GD.filterTraits(None) == [])


def testMetricSummary():
    print('\n== 近 20 场指标 ==')

    metrics = metricSummary(makeGames(2), 'me')
    check('场次', metrics.get('games') == 2, metrics.get('games'))
    check('胜率 50%', abs(metrics.get('winRate', 0) - 0.5) < 1e-6,
          metrics.get('winRate'))
    check('补刀每分钟有值', metrics.get('farm', 0) > 5, metrics.get('farm'))
    check('视野每分钟有值', metrics.get('vision', 0) > 1, metrics.get('vision'))
    check('伤转比 = 伤害 / 经济',
          abs(metrics.get('damageGold', 0) - 2.0) < 1e-6,
          metrics.get('damageGold'))

    for key in ('damageShare', 'takenShare', 'goldShare',
                'killParticipation'):
        value = metrics.get(key, -1)
        check(f'{key} 在 0~1 之间', 0 <= value <= 1, value)

    empty = metricSummary([], 'me')
    check('没数据时 games=0', empty.get('games') == 0, empty)

    surrender = makeGames(1)

    for participant in surrender[0]['participants']:
        participant['gameEndedInEarlySurrender'] = True

    check('重开局跳过', metricSummary(surrender, 'me').get('games') == 0)

    short = makeGames(1)

    for participant in short[0]['participants']:
        participant['timePlayed'] = 120

    check('太短的局跳过', metricSummary(short, 'me').get('games') == 0)


def testMetricBlock():
    print('\n== 指标块 ==')

    metrics = metricSummary(makeGames(2), 'me')

    with _Config(showShareTag=True, showGoldShareTag=False):
        check('默认 8 格', len(visibleMetrics()) == 8, len(visibleMetrics()))

        block = MetricBlock(metrics)
        check('渲染 8 个数字', len(block.numbers) == 8, len(block.numbers))

        texts = [value.text() for value, _ in block.numbers]
        check('评分一位小数', texts[0] == formatMetric('score',
                                                      metrics['score']), texts[0])
        check('胜率带百分号', texts[1].endswith('%'), texts[1])
        check('每格都有口径说明',
              all(value.toolTip() for value, _ in block.numbers))

    with _Config(showShareTag=False, showGoldShareTag=False):
        check('关掉团队三项剩 6 格', len(visibleMetrics()) == 6,
              len(visibleMetrics()))
        check('渲染 6 个数字', len(MetricBlock(metrics).numbers) == 6)

    with _Config(showShareTag=True, showGoldShareTag=True):
        check('再开经济占比 9 格', len(visibleMetrics()) == 9,
              len(visibleMetrics()))


def testFlyout():
    print('\n== 浮层 ==')

    from app.view.game_info_interface import GamesFlyout

    metrics = metricSummary(makeGames(2), 'me')
    card = {
        'name': '测试', 'tagLine': '1234', 'winRate': 50, 'kdaValue': 4.0,
        'rank': {'tier': '翡翠', 'division': 'II'},
        'meta': {'total': 2, 'ally': 1, 'enemy': 1},
        'scout': {'metrics': metrics, 'traits': [], 'positions': [],
                  'champions': []},
        'games': [],
    }

    flyout = GamesFlyout(card)
    check('浮层里挂了指标块', flyout.findChild(MetricBlock) is not None)

    card['scout']['metrics'] = {'games': 0}
    flyout = GamesFlyout(card)
    check('没数据时不显示指标块', flyout.findChild(MetricBlock) is None)


def testSettings():
    print('\n== 设置页 ==')

    from app.view.setting_interface import SettingInterface

    page = SettingInterface()

    check('有对局关系组', hasattr(page, 'tagRelationGroup'))
    check('有战绩判断组', hasattr(page, 'tagVerdictGroup'))
    check('有对局画像组', hasattr(page, 'tagScoutGroup'))
    check('有核心数据组', hasattr(page, 'tagMetricGroup'))

    cards = [getattr(page, name, None) for name in (
        'tagSelfCard', 'tagPremadeCard', 'tagFateCard', 'tagStreakCard',
        'tagWinRateCard', 'tagSmurfCard', 'tagScoreCard', 'tagRoleCard',
        'tagChampionCard', 'tagFlashCard', 'tagSoloCard', 'tagShareCard',
        'tagGoldShareCard')]

    check('十三张开关卡都在', all(card is not None for card in cards),
          [name for name, card in zip(range(13), cards) if card is None])

    titles = [code for code, title, _ in page._SettingInterface__groups]
    check('导航里有玩家卡标签页', '07' in titles, titles)

    page.close()


def main():
    testIsSelf()
    testFilterTraits()
    testBadges()
    testMetricSummary()
    testMetricBlock()
    testFlyout()
    testSettings()

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('玩家卡标签回归全部通过')
    sys.exit(0)


if __name__ == '__main__':
    main()
