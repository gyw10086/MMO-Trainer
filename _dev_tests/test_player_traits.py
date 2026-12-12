# coding:utf-8
"""对局画像标签：补位 / 当前英雄 / 闪现异位 / 场均单杀 / 生涯隐藏

这些标签都必须满足两件事：

1. **有样本门槛**：三五场就给人扣「补位」「闪现异位」的帽子，比不标更糟
2. **只陈述证据**：闪现异位只说明 D/F 习惯不一致，不能写成「不是本人」

运行：cd F:\\code\\MMO-Trainer\\source
      D:\\ANACONDA\\python.exe _dev_tests/test_player_traits.py
"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# 必须先于 import app.*：config 在模块加载时就会读 APPDATA
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='seraphine_traits_')

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication(sys.argv)

from app.components.player_card import Chip  # noqa: E402
from app.lol import player_stats as S  # noqa: E402
from app.lol import tools as T  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.lol.game_data import buildBadges, cardFromSummoner  # noqa: E402
from app.view import game_info_interface as G  # noqa: E402


def row(win=True, position='MIDDLE', championId=103, queueId=420,
        flashSlot='D', soloKills=1, remake=False):
    return {
        'win': win,
        'position': position,
        'championId': championId,
        'queueId': queueId,
        'flashSlot': flashSlot,
        'soloKills': soloKills,
        'remake': remake,
    }


def traitMap(traits):
    return {item['key']: item for item in traits}


class TraitRulesTest(unittest.TestCase):

    def test_role_tag_needs_role_rows(self):
        rows = [row(position='MIDDLE') for _ in range(10)]
        traits = traitMap(S.scoutTraits(rows, position='JUNGLE'))

        self.assertEqual(traits['role']['text'], '补位')
        self.assertIn('近10场', traits['role']['detail'])

        # 大乱斗没有分路，不能把它们当分母：3/10 打野本来不该标补位，
        # 混进 10 场空位置后会变成 3/20，错误地跨过阈值
        mixed = [row(position='MIDDLE') for _ in range(7)]
        mixed += [row(position='JUNGLE') for _ in range(3)]
        mixed += [row(position='', queueId=450) for _ in range(10)]
        self.assertNotIn('role', traitMap(
            S.scoutTraits(mixed, position='JUNGLE')))

    def test_role_tag_does_not_flag_secondary_role(self):
        rows = [row(position='MIDDLE') for _ in range(7)]
        rows += [row(position='UTILITY') for _ in range(3)]

        self.assertNotIn('role', traitMap(
            S.scoutTraits(rows, position='UTILITY')))
        self.assertIn('role', traitMap(
            S.scoutTraits(rows, position='JUNGLE')))

    def test_champion_tag_and_recently_unplayed(self):
        rows = [row(championId=103) for _ in range(4)]
        rows += [row(championId=64) for _ in range(6)]

        trait = traitMap(S.scoutTraits(rows, championId=103))['champion']
        self.assertEqual(trait['text'], '绝活 4场')
        self.assertIn('胜率 100%', trait['detail'])

        never = traitMap(S.scoutTraits(rows, championId=202))['champion']
        self.assertEqual(never['text'], '近期未玩')

    def test_champion_sample_thresholds(self):
        rows = [row(championId=103) for _ in range(2)]
        rows += [row(championId=64) for _ in range(8)]

        self.assertNotIn('champion', traitMap(
            S.scoutTraits(rows, championId=103)))

        seven = [row(championId=103) for _ in range(7)]
        self.assertNotIn('champion', traitMap(
            S.scoutTraits(seven, championId=103)))

    def test_flash_anomaly(self):
        rows = [row(flashSlot='D') for _ in range(7)]
        rows += [row(flashSlot='F') for _ in range(3)]
        trait = traitMap(S.scoutTraits(rows))['flash']

        self.assertEqual(trait['text'], '闪现异位')
        self.assertIn('D 7 / F 3', trait['detail'])
        self.assertEqual(trait['tone'], 'lose')

    def test_flash_needs_both_slots_and_samples(self):
        rows = [row(flashSlot='D') for _ in range(9)]
        rows += [row(flashSlot='F') for _ in range(2)]
        self.assertNotIn('flash', traitMap(S.scoutTraits(rows)))

        onlySeven = [row(flashSlot='D') for _ in range(4)]
        onlySeven += [row(flashSlot='F') for _ in range(3)]
        self.assertNotIn('flash', traitMap(S.scoutTraits(onlySeven)))

        twoEight = [row(flashSlot='D') for _ in range(2)]
        twoEight += [row(flashSlot='F') for _ in range(8)]
        self.assertNotIn('flash', traitMap(S.scoutTraits(twoEight)))

    def test_solo_kills_are_detail_only_and_skip_aram(self):
        rows = [row(soloKills=2) for _ in range(10)]
        trait = traitMap(S.scoutTraits(rows, queueId=420))['solo']

        self.assertEqual(trait['text'], '场均单杀 2.0')
        self.assertFalse(trait['badge'])

        aram = [row(soloKills=2, queueId=450) for _ in range(10)]
        self.assertNotIn('solo', traitMap(
            S.scoutTraits(aram, queueId=450)))

    def test_solo_kills_missing_is_not_zero(self):
        rows = [row(soloKills=None) for _ in range(10)]
        self.assertNotIn('solo', traitMap(S.scoutTraits(rows)))

    def test_private_and_small_sample(self):
        rows = [row() for _ in range(7)]
        traits = traitMap(S.scoutTraits(rows, position='JUNGLE',
                                        championId=103, isPublic=False))

        self.assertNotIn('role', traits)
        self.assertNotIn('champion', traits)
        self.assertNotIn('flash', traits)
        self.assertNotIn('solo', traits)
        self.assertEqual(traits['private']['text'], '生涯隐藏')


class BadgePriorityTest(unittest.TestCase):

    def test_role_and_champion_fill_card(self):
        card = {
            'winRate': 55, 'kdaValue': 3.0, 'streak': ('win', 2),
            'premade': 0, 'userTags': [],
            'scout': {'traits': [
                {'key': 'role', 'text': '补位', 'tone': 'brand'},
                {'key': 'champion', 'text': '绝活 4场', 'tone': 'gold'},
                {'key': 'flash', 'text': '闪现异位', 'tone': 'lose'},
            ]},
        }

        self.assertEqual([b[0] for b in buildBadges(card)],
                         ['补位', '绝活 4场'])

    def test_smurf_still_beats_scouting_traits(self):
        card = {
            'winRate': 65, 'kdaValue': 3.0, 'premade': 0, 'userTags': [],
            'smurf': {'kind': 'smurf', 'text': '疑似小号'},
            'scout': {'traits': [
                {'key': 'role', 'text': '补位', 'tone': 'brand'},
                {'key': 'flash', 'text': '闪现异位', 'tone': 'lose'},
            ]},
        }

        self.assertEqual([b[0] for b in buildBadges(card)],
                         ['疑似小号', '补位'])

    def test_user_tags_still_win_and_solo_is_not_a_badge(self):
        card = {
            'winRate': 55, 'kdaValue': 3.0, 'premade': 0,
            'userTags': ['朋友', '老板'],
            'scout': {'traits': [
                {'key': 'solo', 'text': '场均单杀 2.0', 'tone': 'violet',
                 'badge': False},
            ]},
        }

        self.assertEqual([b[0] for b in buildBadges(card)], ['朋友', '老板'])
        self.assertNotIn('场均单杀 2.0', [b[0] for b in buildBadges(card)])

    def test_private_is_a_fallback_badge(self):
        card = {
            'winRate': None, 'kdaValue': 0, 'premade': 0, 'userTags': [],
            'scout': {'traits': [
                {'key': 'private', 'text': '生涯隐藏', 'tone': 'muted'},
            ]},
        }

        self.assertEqual([b[0] for b in buildBadges(card)], ['生涯隐藏'])


class CardTraitsTest(unittest.TestCase):

    def info(self, games, championId=103, position='JUNGLE', isPublic=True,
             anonymous=False):
        info = {
            'name': '测试', 'puuid': 'P', 'championId': championId,
            'selectedPosition': position, 'isPublic': isPublic,
            'isAnonymous': anonymous,
            'gamesInfo': games,
        }
        info['summary'] = T.buildGameSummary(games)
        return info

    def test_card_carries_traits(self):
        games = [row(win=i < 4, championId=103, soloKills=1)
                 for i in range(4)]
        games += [row(win=False, championId=64, soloKills=2)
                  for _ in range(6)]
        games[0]['flashSlot'] = 'F'
        games[1]['flashSlot'] = 'F'
        games[2]['flashSlot'] = 'F'

        # 场均单杀在设置里默认关（只当详情里的一行），这条用例验证「开起来
        # 之后四类标签都进 card」，所以临时把开关打开再还原。
        from app.common.config import cfg

        saved = cfg.get(cfg.showSoloTag)
        cfg.set(cfg.showSoloTag, True)

        try:
            card = cardFromSummoner(self.info(games), 'blue')
        finally:
            cfg.set(cfg.showSoloTag, saved)

        traits = traitMap(card['scout']['traits'])

        self.assertIn('role', traits)
        self.assertIn('champion', traits)
        self.assertIn('flash', traits)
        self.assertIn('solo', traits)
        # 卡片只放两个角标，但详情里这四类标签都在
        self.assertGreaterEqual(len(traits), 4)

    def test_private_and_anonymous(self):
        games = [row() for _ in range(10)]
        private = cardFromSummoner(
            self.info(games, isPublic=False), 'blue')
        self.assertIn('private', traitMap(private['scout']['traits']))

        anonymous = cardFromSummoner(
            self.info([], isPublic=False, anonymous=True), 'blue')
        self.assertEqual(anonymous['scout']['traits'], [])

    def test_no_games_has_empty_traits(self):
        card = cardFromSummoner(self.info([]), 'blue')
        self.assertEqual(card['scout']['traits'], [])


class ParserFieldTest(unittest.TestCase):
    """两条解析链都要把 D/F 槽和单杀数带出来，否则标签永远没有数据"""

    RAW_STATS = {
        'champLevel': 18, 'kills': 5, 'deaths': 2, 'assists': 7,
        'item0': 1001, 'item1': 3006, 'item2': 6672,
        'item3': 0, 'item4': 0, 'item5': 0, 'item6': 3340,
        'perk0': 8214,
        'totalMinionsKilled': 180, 'neutralMinionsKilled': 20,
        'goldEarned': 12000, 'totalDamageDealtToChampions': 25000,
        'gameEndedInEarlySurrender': False, 'win': True,
    }

    def participant(self, sgp=False):
        item = {
            'puuid': 'P', 'championId': 103,
            'spell1Id': 4, 'spell2Id': 12,
            'teamPosition': 'MIDDLE',
            'challenges': {'soloKills': 3},
        }

        if sgp:
            item.update({
                'champLevel': 18, 'kills': 5, 'deaths': 2, 'assists': 7,
                'item0': 1001, 'item1': 3006, 'item2': 6672,
                'item3': 0, 'item4': 0, 'item5': 0, 'item6': 3340,
                'perks': {'styles': [{'selections': [{'perk': 8214}]}]},
                'totalMinionsKilled': 180, 'neutralMinionsKilled': 20,
                'goldEarned': 12000,
                'totalDamageDealtToChampions': 25000,
                'gameEndedInEarlySurrender': False, 'win': True,
            })
        else:
            item['stats'] = dict(self.RAW_STATS)

        return item

    def rawGame(self, sgp=False):
        payload = {
            'gameId': 9001, 'gameCreation': 1700000000000,
            'gameDuration': 1800, 'queueId': 420, 'mapId': 11,
            'participants': [self.participant(sgp)],
        }

        return {'json': payload} if sgp else payload

    class FakeManager:
        def getNameMapByQueueId(self, queueId):
            return {'name': '单双排', 'map': '召唤师峡谷'}

        def getMapNameById(self, mapId):
            return '召唤师峡谷'

        def getChampionNameById(self, championId):
            return '九尾妖狐'

    async def noIcon(self, *args, **kwargs):
        return ''

    def test_lcu_parser_carries_traits(self):
        with mock.patch.object(connector, 'manager', self.FakeManager()), \
                mock.patch.object(connector, 'getChampionIcon', self.noIcon), \
                mock.patch.object(connector, 'getSummonerSpellIcon', self.noIcon), \
                mock.patch.object(connector, 'getItemIcon', self.noIcon), \
                mock.patch.object(connector, 'getRuneIcon', self.noIcon):
            game = asyncio.run(T.parseGameData(self.rawGame(), {9001: 'MIDDLE'}))

        self.assertEqual(game['spellSlot'], 'D')
        self.assertEqual(game['soloKills'], 3)

    def test_sgp_parser_carries_traits(self):
        with mock.patch.object(connector, 'manager', self.FakeManager()), \
                mock.patch.object(connector, 'getChampionIcon', self.noIcon), \
                mock.patch.object(connector, 'getSummonerSpellIcon', self.noIcon), \
                mock.patch.object(connector, 'getItemIcon', self.noIcon), \
                mock.patch.object(connector, 'getRuneIcon', self.noIcon):
            game = asyncio.run(
                T.parseGamesDataFromSGP(self.rawGame(sgp=True), 'P'))

        self.assertEqual(game['spellSlot'], 'D')
        self.assertEqual(game['soloKills'], 3)


class FlyoutTraitsTest(unittest.TestCase):

    class FakeManager:
        NAMES = {103: '九尾妖狐'}

        def getChampionNameById(self, championId):
            return self.NAMES.get(int(championId or 0), '')

    def test_flyout_shows_trait_chips_and_tooltips(self):
        original = G.connector.manager
        G.connector.manager = self.FakeManager()

        try:
            card = {
                'name': '测试', 'rank': {}, 'winRate': 55, 'kdaValue': 3.0,
                'meta': {}, 'games': [],
                'scout': {
                    'positions': [], 'champions': [],
                    'traits': [
                        {'key': 'role', 'text': '补位',
                         'detail': '近10场打野0场（0%）', 'tone': 'brand'},
                        {'key': 'flash', 'text': '闪现异位',
                         'detail': '近10场 D 7 / F 3', 'tone': 'lose'},
                        {'key': 'solo', 'text': '场均单杀 1.4',
                         'detail': '近10场平均单杀 1.4 次',
                         'tone': 'violet', 'badge': False},
                    ],
                },
            }

            flyout = G.GamesFlyout(card, None)
            texts = [label.text() for label in flyout.findChildren(QLabel)
                     if label.text()]

            self.assertTrue(any('对局画像' in text for text in texts))
            self.assertTrue(any('补位' == text for text in texts))
            self.assertTrue(any('闪现异位' == text for text in texts))
            self.assertTrue(any('场均单杀 1.4' == text for text in texts))

            chips = {chip.text(): chip
                     for chip in flyout.findChildren(Chip)}
            self.assertIn('D 7 / F 3', chips['闪现异位'].toolTip())

            flyout.deleteLater()
        finally:
            G.connector.manager = original


if __name__ == '__main__':
    unittest.main(verbosity=2)
