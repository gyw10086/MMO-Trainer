# coding:utf-8
"""侦查卡接入：位置偏好 + 英雄熟练度

## 已经有了什么、这次补什么

`buildGameSummary()` 早就在算连胜连败，`buildBadges()` 也早就把它做成卡片
上的徽章。英雄熟练度的数据（`card['mains']`）同样一直在算 —— 但
`player_card` 里有一句刻意的 `icon.setVisible(False)`，因为那排头像和「最近
几场」那排撞在一起，根本分不清谁是谁。

所以这次的活不是「从零做侦查卡」，而是**把已经算出来、却没地方显示的
那两样东西**放到详情窗里：

* 位置偏好 —— 新算的（`positionPref`）
* 英雄熟练度 —— 早就算过，只是没显示

## 为什么位置偏好只统计排位

`parseGameData()` 只给 420 / 440 解析分路（大乱斗的分路字段是空的）。
所以不用额外过滤，位置偏好天然只有排位场次 —— 这一点要测出来，
不然有人给大乱斗补上分路之后，这里会悄悄混进一堆 `Invalid`。

运行: python _dev_tests/test_scout_view.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.lol import tools as T  # noqa: E402
from app.lol.game_data import cardFromSummoner  # noqa: E402
from app.view import game_info_interface as G  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def game(win=True, position='MIDDLE', championId=103, remake=False,
         queueId=420):
    return {'win': win, 'position': position, 'championId': championId,
            'queueId': queueId, 'remake': remake, 'name': '单双排'}


# ------------------------------------------------------------------ 汇总
def testSummaryCarriesScout():
    games = [game(win=True, position='MIDDLE', championId=103)] * 6 \
        + [game(win=False, position='UTILITY', championId=64)] * 2

    summary = T.buildGameSummary(games)

    check('原有字段还在',
          summary['winRate'] == 75 and summary['streak'] == ('win', 5),
          f"{summary['winRate']}% / {summary['streak']}")
    check('带上 positions', bool(summary.get('positions')),
          summary.get('positions'))
    check('位置按场次排序',
          summary['positions'][0]['position'] == 'MIDDLE',
          summary['positions'][0])
    check('位置占比', summary['positions'][0]['count'] == 6,
          summary['positions'][0]['count'])
    check('带上 champions', bool(summary.get('champions')))
    check('熟练英雄按场次排序',
          summary['champions'][0]['championId'] == 103,
          summary['champions'][0])


def testSummaryIgnoresRemakeAndEmpty():
    games = [game(win=True), game(win=False, remake=True),
             game(win=True, position='')]

    summary = T.buildGameSummary(games)

    check('重开不计入', summary['wins'] + summary['losses'] == 2,
          f"{summary['wins']}/{summary['losses']}")
    # 剩下的两场里有一场分路是空的（大乱斗 / 老记录），只有一场能算进位置偏好
    check('空位置不参与位置偏好',
          sum(item['count'] for item in summary['positions']) == 1,
          summary['positions'])

    empty = T.buildGameSummary([])

    check('空战绩不炸', empty['winRate'] is None and empty['positions'] == []
          and empty['champions'] == [], empty)


# ------------------------------------------------------------------ 卡片
def testCardCarriesScout():
    info = {
        'name': '测试', 'puuid': 'P1', 'championId': 103,
        'rankInfo': {'solo': {'tier': 'EMERALD', 'division': 'II'}},
        'gamesInfo': [game(win=True), game(win=True),
                      game(win=True), game(win=False),
                      game(win=True, position='UTILITY')],
    }
    info['summary'] = T.buildGameSummary(info['gamesInfo'])

    card = cardFromSummoner(info, 'blue')

    check('card 带 scout', isinstance(card.get('scout'), dict), card.get('scout'))
    check('scout.positions 透传', bool(card['scout'].get('positions')))
    check('scout.champions 透传', bool(card['scout'].get('champions')))

    noData = cardFromSummoner({'name': 'X', 'puuid': 'P2',
                               'summary': T.buildGameSummary([])}, 'blue')
    # metrics 是这一版新加的字段，值是 {'games': 0}（浮层据此决定画不画指标块）
    check('没战绩时 scout 只有空列表 + 空指标',
          {key: value for key, value in noData['scout'].items()
           if key != 'metrics'}
          == {'positions': [], 'champions': [], 'traits': []}
          and noData['scout'].get('metrics', {}).get('games') == 0,
          noData['scout'])


def testSmurfBadge():
    """小号痕迹：红色警示，且顶掉「大腿」

    `cardFromSummoner` 收到的 `summary['winRate']` 是**百分比整数**，而
    `smurfHint` 的阈值按 0~1 写。不除 100 的话 65% 会被当成 6500%，
    所有人都被标成小号 —— 这条断言就是防这个的。
    """
    games = [game(win=True)] * 13 + [game(win=False)] * 7

    def card(level, wins, losses):
        info = {'name': 'T', 'puuid': 'P', 'level': level, 'championId': 103,
                'rankInfo': {'solo': {'tier': 'EMERALD', 'division': 'II',
                                      'wins': wins, 'losses': losses}},
                'gamesInfo': games}
        info['summary'] = T.buildGameSummary(games)
        return cardFromSummoner(info, 'blue')

    suspect = card(45, 12, 8)
    check('低等级 + 少场次 + 高胜率 = 疑似小号',
          suspect['smurf']['kind'] == 'smurf', suspect['smurf'])
    check('小号徽章排在第一位',
          G.buildBadges(suspect)[0][0] == '疑似小号',
          G.buildBadges(suspect))
    check('小号徽章是红色警示',
          G.buildBadges(suspect)[0][1] == 'lose',
          G.buildBadges(suspect))

    veteran = card(320, 220, 180)
    check('老玩家不误报', veteran['smurf']['kind'] == '',
          veteran['smurf'])
    check('老玩家不会出现小号徽章',
          '疑似小号' not in [b[0] for b in G.buildBadges(veteran)],
          G.buildBadges(veteran))

    unknown = card(45, 0, 0)
    check('拿不到排位场次时不误报', unknown['smurf']['kind'] == '',
          unknown['smurf'])

    # 低胜率必须不报。这条专防「百分比没换算」：40%（整数）拿去和 0.58 比
    # 是成立的，只有拿 0.40 去比才不成立 —— 少了这条，上面几条全绿
    lowGames = [game(win=True)] * 8 + [game(win=False)] * 12
    lowInfo = {'name': 'T', 'puuid': 'P', 'level': 45, 'championId': 103,
               'rankInfo': {'solo': {'wins': 8, 'losses': 12}},
               'gamesInfo': lowGames}
    lowInfo['summary'] = T.buildGameSummary(lowGames)
    lowCard = cardFromSummoner(lowInfo, 'blue')

    check('低胜率不误判小号（百分比换算对不对看这条）',
          lowCard['smurf']['kind'] == '',
          f"{lowCard['winRate']}% -> {lowCard['smurf']}")



# ------------------------------------------------------------------ 详情窗
class FakeManager:
    """`getChampionNameById` 的最小替身 —— 真实 manager 要连客户端"""

    NAMES = {103: '九尾妖狐', 64: '千珏', 202: '复仇之矛'}

    def getChampionNameById(self, championId):
        return self.NAMES.get(int(championId or 0), '')


def buildFlyout(card):
    """不带 puuid 的卡片：可跳过 TagEditor（它会读写本地 playerDB）"""
    return G.GamesFlyout(card, None)


def labelsOf(widget):
    return [label.text() for label in widget.findChildren(QLabel)
            if label.text()]


def testFlyoutRendersScout():
    original = G.connector.manager
    G.connector.manager = FakeManager()

    try:
        card = {
            'name': '测试', 'rank': {'tier': 'EMERALD', 'division': 'II'},
            'winRate': 60, 'kdaValue': 3.2, 'meta': {}, 'games': [],
            'scout': {
                'positions': [
                    {'position': 'MIDDLE', 'label': '中路', 'count': 12,
                     'share': 0.6},
                    {'position': 'UTILITY', 'label': '辅助', 'count': 8,
                     'share': 0.4},
                ],
                'champions': [
                    {'championId': 103, 'games': 12, 'winRate': 0.58},
                    {'championId': 64, 'games': 4, 'winRate': 0.5},
                ],
            },
        }

        flyout = buildFlyout(card)
        texts = labelsOf(flyout)

        joined = '\n'.join(texts)

        check('详情窗出现位置偏好', any('位置偏好' in t for t in texts), texts)
        check('位置偏好带中文分路',
              any('中路' in t and '12场' in t for t in texts), texts)
        check('位置偏好带占比', any('60%' in t for t in texts), texts)
        check('详情窗出现熟练英雄', any('熟练英雄' in t for t in texts), texts)
        check('熟练英雄带场次与胜率',
              any('九尾妖狐' in t and '12场' in t and '58%' in t
                  for t in texts), texts)
        check('只列前三个位置', joined.count('场 ') <= 6, joined)

        flyout.deleteLater()
    finally:
        G.connector.manager = original


def testFlyoutWithoutScout():
    original = G.connector.manager
    G.connector.manager = FakeManager()

    try:
        card = {'name': '空', 'rank': {}, 'meta': {}, 'games': [],
                'scout': {'positions': [], 'champions': []}}
        flyout = buildFlyout(card)
        texts = labelsOf(flyout)

        check('没有侦查数据时不画这两行',
              not any('位置偏好' in t or '熟练英雄' in t for t in texts),
              texts)
        flyout.deleteLater()

        # 卡片里压根没有 scout 这个键（老缓存 / 别处构造的卡片）
        card2 = {'name': '老卡', 'rank': {}, 'meta': {}, 'games': []}
        flyout2 = buildFlyout(card2)
        texts2 = labelsOf(flyout2)

        check('没有 scout 键也不炸',
              not any('位置偏好' in t for t in texts2), texts2)
        flyout2.deleteLater()
    finally:
        G.connector.manager = original


def testFlyoutSurvivesUnknownChampion():
    """国服接口偶尔查不到英雄名 —— 那一项跳过，不能让整块消失"""
    original = G.connector.manager
    G.connector.manager = FakeManager()

    try:
        card = {'name': '怪', 'rank': {}, 'meta': {}, 'games': [],
                'scout': {'positions': [],
                          'champions': [{'championId': 9999, 'games': 3,
                                         'winRate': 0.5},
                                        {'championId': 103, 'games': 2,
                                         'winRate': 0.5}]}}
        flyout = buildFlyout(card)
        texts = labelsOf(flyout)

        check('查不到名字的英雄被跳过',
              any('熟练英雄' in t and '九尾妖狐' in t for t in texts), texts)

        flyout.deleteLater()
    finally:
        G.connector.manager = original


def main():
    testSummaryCarriesScout()
    testSummaryIgnoresRemakeAndEmpty()
    testCardCarriesScout()
    testSmurfBadge()
    testFlyoutRendersScout()
    testFlyoutWithoutScout()
    testFlyoutSurvivesUnknownChampion()

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('侦查卡接入全部通过')


if __name__ == '__main__':
    main()
