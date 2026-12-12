# coding:utf-8
"""页面永不出滚动条的回归（总览 12px 溢出修复 + 全页面审计）

背景：总览页右缘永远挂着一条垂直滚动条 —— `__applyResponsive` 里
`todayH` 公式的间距账比 Qt 实际生效的间距少一档 12px（0 高 spacer 会和
相邻 spacing 合并，5 项只收 3 档），文档因此恒比视口高 12px。
修法：[03] 改用 stretch=1 吃掉左列剩余高度（外加纵向 Ignored，
行内容再重也不会把文档顶高），删掉 `left.addStretch(1)` 与 `todayH` 公式。

「满数据」= **每一列都真的塞满**（含右栏常用英雄 / 最近队友、含胜点列）。
曾经这里 `fakeTeammates` 返回空、`loginSummonerPuuid=None`（不建胜点列），
于是"满数据"只满了左列：右栏最小高度只有空态的 381，1280×720 上真塞满
5+5 行时会溢出 50px 出滚动条，而这里一直是绿的。**"满数据"不是形容词，
是清单**：左列 20 场、右栏 9 英雄 + 8 队友、胜点列建出来，缺一项就不算满。

覆盖（不许 mock 被测层，数据层用假 connector / 假图标）：
  1. 总览页 6 档尺寸 × 空/满数据：Vmax == 0 且 Hmax == 0（12 条）
     满数据 = [04] 12 场（混队列）/ [05] 4 行 / [02] 5 条 / [03] 4 人
  2. 生涯页 6 档尺寸 × 满数据（20 场）：同上
  3. 对局信息 2 档（1280×720 / 1920×1080）× 满数据（10 人）：同上
  4. 布局不变性：1495×881 下 todayPanel.height() 落在旧公式值 ±12 内
  5. 变异自证见汇报（改回旧写法必须红 ≥3 条，复原后全绿）

硬规范：不读写用户 %APPDATA%\\Seraphine（APPDATA 先指到临时目录再 import
app；lpTracker.setPath(None) 双保险）；不连真实客户端；cfg 用 FakeCfg。

运行: cd F:\code\MMO-Trainer\source && D:\ANACONDA\python.exe _dev_tests\test_no_scrollbar.py
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# 必须在 import app.* 之前指走 APPDATA：app.common.config 在 import 时就会
# qconfig.load(f"{APPDATA}\\Seraphine\\config.json")，lpTracker 的默认档也在
# 那里。指到空临时目录后两处都只读到「不存在 → 默认值」，用户档零读写。
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-nsc-')

from PyQt5.QtCore import QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.lol import tools as toolsMod  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.lol.lp_tracker import lpTracker  # noqa: E402
from app.lol.tools import getRecentChampions  # noqa: E402
from app.view import career_interface as careerMod  # noqa: E402
from app.view import game_info_interface as gameInfoMod  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402
from app.view.game_info_interface import GameInfoInterface  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

# 双保险：即便哪天有人把默认档改回 %APPDATA%，这里也不落盘不读档
lpTracker.setPath(None)

_failures = []
_widgets = []

# 6 档验收尺寸（含用户截图的 1495×881）
SIZES = [(1280, 720), (1280, 800), (1366, 768),
         (1440, 900), (1495, 881), (1920, 1080)]


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def _run(coro):
    """跑完协程并排空 create_task 出来的小任务，免得关 loop 时报噪音"""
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


class _Signal:
    def connect(self, *args, **kwargs):
        pass

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, value=None):
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    """只认 get/set，不落盘、不读用户 config.json

    属性缓存（同 test_bp_cards）：否则 `get(cfg.x)` 每次拿到新对象。
    """

    def __init__(self, **values):
        self._values = values

    def __getattr__(self, name):
        item = _Item(self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        item.value = value


CFG_VALUES = {
    'careerGamesNumber': 20,
    'activitySortMode': 'auto',
    'gameInfoAutoDensity': True,
    'gameInfoCompact': False,
    'gameInfoSort': 'order',
    'enableChampionCounter': False,
    'favoritePlayers': '[]',
}

OV.cfg = FakeCfg(**CFG_VALUES)
careerMod.cfg = FakeCfg(**CFG_VALUES)
gameInfoMod.cfg = FakeCfg(**CFG_VALUES)


# ---------------------------------------------------------------- 造数据
NOW_MS = int(time.time() * 1000)


class FakeManager:
    """只提供解析对局要用的查询，不碰真实 gameData 文件"""

    def getNameMapByQueueId(self, queueId):
        return {'name': '灵活排位', 'map': '召唤师峡谷'}

    def getChampionNameById(self, championId):
        return '九尾妖狐'

    def getMapNameById(self, mapId):
        return '召唤师峡谷'


async def fakeIcon(*args, **kwargs):
    return ''


def lcuGame(queueId, index, puuid='PUUID-A', championId=103):
    """LCU matchlist 形状的一场（同 test_career_all_games）"""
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


# 生涯页满数据：20 场混合队列（同 test_career_all_games 的 MIXED_QUEUES）
MIXED_QUEUES = [440] * 12 + [420] * 6 + [3100] + [2400]

#: 生涯页"满数据"的常用英雄：**9 个不同英雄**。
#: 原来 20 场全用 103，`getRecentChampions()` 只返回 1 个 → 右栏上半只有 1 行，
#: 右栏最小高度根本顶不到可用高度，1280×720 的溢出就永远测不出来。
MIXED_CHAMPS = [103, 22, 64, 99, 517, 21, 1, 7, 105]

# 总览 [04] 满数据：12 场混队列、4 个英雄（→ [05] 4 行）
OV_QUEUES = [440, 440, 420, 420, 440, 3100, 2400, 450, 440, 420, 420, 440]
OV_CHAMPS = [103, 22, 64, 99] * 3     # 12 场轮换 4 个英雄


def parsedGames(queues, champions=None):
    """走真实 parseGameRows 链路把原始对局解析成列表行"""
    if champions is None:
        champions = [103] * len(queues)
    else:
        champions = list(champions)[:len(queues)]
        champions += [champions[-1]] * (len(queues) - len(champions))
    raw = [lcuGame(q, i, championId=c)
           for i, (q, c) in enumerate(zip(queues, champions))]

    async def fakeResolve(puuid, games):
        return {}

    with patch.object(connector, 'manager', FakeManager()), \
            patch.object(connector, 'getChampionIcon', fakeIcon), \
            patch.object(connector, 'getSummonerSpellIcon', fakeIcon), \
            patch.object(connector, 'getItemIcon', fakeIcon), \
            patch.object(connector, 'getRuneIcon', fakeIcon), \
            patch.object(toolsMod, 'resolve', fakeResolve):
        return _run(toolsMod.parseGameRows(raw, 'PUUID-A'))


def activitySummary(i: int) -> dict:
    """好友动态一行（FriendActivityRow / _MiniGame 用到的键）"""
    recent = [
        {'gameId': 100 + i * 10 + k, 'queueId': 440, 'championId': 103,
         'championName': '九尾妖狐', 'win': k % 2 == 0, 'remake': False,
         'kills': 5, 'deaths': 2, 'assists': 7, 'icon': ''}
        for k in range(3)
    ]
    return {
        'puuid': f'PUUID-{i}', 'name': f'好友{i}', 'tagLine': '0001',
        'profileIconId': 0, 'avatar': '', 'rankText': '黄金 Ⅱ',
        'soloWins': 5, 'soloGames': 10, 'kda': 2.5, 'games': 8,
        'streak': 3 if i % 2 == 0 else -2, 'queueLabel': '灵活组排',
        'lastGameAt': NOW_MS - i * 3600000,
        'recent': recent,
        'mate': {'name': '路人', 'count': 2} if i == 0 else {},
    }


RANK_ROW = ['单双排', '118', '56 %', '62', '56', '璀璨钻石 II', '78',
            '华贵铂金 I', '不屈白银 III']


class QuietPatchLoader(QThread):
    """公告线程替身：不联网、不起真线程"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


FAKE_NOTES = {
    'version': '26.23', 'date': '2026-11-18', 'url': '',
    'fetchedAt': 0, 'stale': False,
    'items': [
        {'kind': '英雄', 'name': f'英雄{i}',
         'title': f'改动条目 {i}：数值调整说明文案',
         'date': '2026-11-18', 'url': 'https://x'}
        for i in range(5)
    ],
}


# ---------------------------------------------------------------- 量尺寸
def settle(page, rounds=4):
    """让 singleShot(0) 的行数自适应与布局都落定"""
    for _ in range(rounds):
        if isinstance(page, OverviewInterface):
            page._OverviewInterface__applyResponsive()
        app.processEvents()


def measure(page):
    return (page.verticalScrollBar().maximum(),
            page.horizontalScrollBar().maximum())


def buildOverview(size, full: bool):
    """总览页：full=True 喂满数据（[02]5 条 [03]4 人 [04]12 场 [05]4 行）"""
    notes = dict(FAKE_NOTES) if full else None
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=notes), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view = keep(OverviewInterface())

    width, height = size
    view.resize(width, height)
    view.show()
    settle(view)

    if full:
        games = parsedGames(OV_QUEUES, OV_CHAMPS)
        champs = getRecentChampions(games)

        async def fakeActs(force=False):
            return [activitySummary(i) for i in range(4)]

        # 在运行中的事件循环里喂数据：走的是生产同一条
        # updateInfo → __reloadActivity → create_task(__loadActivity) 链路，
        # 不在循环里调 create_task 会抛 RuntimeError 并留下「coroutine 未
        # await」的告警噪音
        with mock.patch('app.common.favorites.load',
                        return_value=[{'puuid': f'PUUID-{i}'}
                                      for i in range(4)]), \
                mock.patch.object(OV, 'loadFriendActivities', fakeActs):
            async def feed():
                view.updateInfo({
                    'name': '测试召唤师', 'tagLine': '0001',
                    'puuid': 'PUUID-A',
                    'games': {'games': games},
                    'champions': champs,
                    'rankTable': [RANK_ROW],
                })

            _run(feed())

        settle(view)

    return view


#: 生涯页"满数据"的右栏：8 个队友 —— 5 行放得下、5 行放不下时都要能测
#: （截断的显示是「4/8 人」，数据本身必须真的有 8 个，不然测不出截断）
TEAMMATE_COUNT = 8


def careerTeammates():
    return {'summoners': [
        {'name': f'队友{i}', 'icon': '', 'puuid': f'PUUID-T{i}',
         'total': 12 - i, 'wins': 7, 'losses': 5 - i % 3,
         'lastStr': '11-28 20:00', 'lastStamp': NOW_MS - i}
        for i in range(TEAMMATE_COUNT)]}


def lpFixture():
    """给 lpTracker 一份**临时档**（不碰用户目录），让胜点列真的建出来

    胜点列只在「看本人 + 本机有采集」时才建。原来自驾 `loginSummonerPuuid
    = None` 走的是"看别人"，这一列从来没被测到过。
    """
    path = os.path.join(tempfile.mkdtemp(prefix='mmot-nsc-lp-'), 'lp.json')
    entries = {}

    for index in range(len(MIXED_QUEUES)):
        entries[str(1000 + index)] = {
            'queueType': 'RANKED_SOLO_5x5',
            'delta': 22 if index % 2 == 0 else -14,
            'lp': 40, 'tier': 'PLATINUM', 'division': 'III',
        }

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'entries': entries}, f, ensure_ascii=False)

    lpTracker.setPath(path)

    return path


def loadCareerPage(size):
    """生涯页满数据：20 场 + 右栏 8 队友 + 胜点列（真实 updateInterface 链路）"""
    page = keep(CareerInterface())
    page.loginSummonerPuuid = 'PUUID-A'   # 本人 → 胜点列才会建
    lpFixture()
    width, height = size
    page.resize(width, height)
    page.show()
    settle(page)

    summary = {'puuid': 'PUUID-A', 'gameName': '测试召唤师',
               'displayName': '测试召唤师', 'tagLine': '0001',
               'profileIconId': 0, 'summonerLevel': 100,
               'xpSinceLastLevel': 10, 'xpUntilNextLevel': 90,
               'privacy': 'PUBLIC'}

    raw = [lcuGame(queueId, i,
                   championId=MIXED_CHAMPS[i % len(MIXED_CHAMPS)])
           for i, queueId in enumerate(MIXED_QUEUES)]

    async def fakeSummoner(puuid):
        return dict(summary)

    async def fakeRecent(puuid, count=20, pageSize=20,
                         maxPages=None, stats=None):
        return list(raw)[:count]

    async def fakeRank(puuid):
        return {}

    async def fakeResolve(puuid, games):
        return {}

    async def fakeTeammates(games, puuid):
        return dict(careerTeammates(), puuid=puuid)

    with patch.object(connector, 'getSummonerByPuuid', fakeSummoner), \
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

    settle(page)
    return page


def summonerCard(sid, name, champion=1):
    """对局信息一张卡（同 test_gameinfo_stale 的 summoner）"""
    return {
        'summonerId': sid,
        'name': name,
        'tagLine': '',
        'puuid': f'puuid-{name}',
        'icon': '',
        'championId': champion,
        'selectedPosition': 'TOP',
        'kda': [0, 0, 0],
        'summary': {},
        'gamesInfo': [],
        'rankInfo': {},
        'isPublic': True,
        'isAnonymous': False,
    }


def teamInfo(items):
    return {
        'summoners': items,
        'champions': {s['summonerId']: s['championId'] for s in items},
        'order': [s['summonerId'] for s in items],
        'isAram': False,
    }


def loadGameInfoPage(size):
    """对局信息满数据：蓝红各 5 人"""
    page = keep(GameInfoInterface())
    width, height = size
    page.resize(width, height)
    page.show()
    settle(page)

    page.updateAllySummoners(teamInfo(
        [summonerCard(i, f'蓝{i}', 10 + i) for i in range(5)]))
    page.updateEnemySummoners(teamInfo(
        [summonerCard(i + 5, f'红{i}', 20 + i) for i in range(5)]))
    settle(page)
    return page


# ---------------------------------------------------------------- 1 总览
print('总览页 6 档 × 空/满数据')

for label, full in (('空数据', False), ('满数据', True)):
    for size in SIZES:
        view = buildOverview(size, full)
        vmax, hmax = measure(view)
        tag = f'{label} {size[0]}x{size[1]}'
        check(f'总览 {tag} Vmax==0', vmax == 0, f'Vmax={vmax}')
        check(f'总览 {tag} Hmax==0', hmax == 0, f'Hmax={hmax}')

        if full and size == (1495, 881):
            # 满数据不是「差不多有东西」，四块都要真的喂到设计稿条数
            records = view._OverviewInterface__records
            champs = view._OverviewInterface__champions
            acts = view._OverviewInterface__activity
            notes = view._OverviewInterface__noticeBox
            noteRows = [notes.itemAt(i).widget() for i in range(notes.count())]
            noteRows = [r for r in noteRows
                        if isinstance(r, OV.PatchNewsRow)]
            check('满数据 [04] 12 场混队列', len(records) == 12, len(records))
            check('满数据 [04] 队列混合（≥3 种）',
                  len({g.get('queueId') for g in records}) >= 3,
                  sorted({g.get('queueId') for g in records}))
            check('满数据 [05] 4 个英雄', len(champs) == 4, len(champs))
            check('满数据 [02] 5 条改动', len(noteRows) == 5, len(noteRows))
            check('满数据 [03] 4 人', len(acts) == 4, len(acts))

        view.close()

# ---------------------------------------------------------------- 2 生涯
print('\n生涯页 6 档 × 满数据（20 场）')

for size in SIZES:
    page = loadCareerPage(size)
    total = len(page.allGames)
    vmax, hmax = measure(page)
    print(f'   [{size[0]}x{size[1]}] games={page.gamesPanel.height()} '
          f'champ={page.champPanel.height()} team={page.teamPanel.height()} '
          f'rows={page.pager.perPage()} '
          f'champRows={page._CareerInterface__champRows} '
          f'teamRows={page._CareerInterface__teamRows} '
          f'内容={page.widget().height()} 视口={page.viewport().height()}')
    check(f'生涯 {size[0]}x{size[1]} 满数据 20 场已载入', total == 20, total)
    check(f'生涯 {size[0]}x{size[1]} Vmax==0', vmax == 0, f'Vmax={vmax}')
    check(f'生涯 {size[0]}x{size[1]} Hmax==0', hmax == 0, f'Hmax={hmax}')
    page.close()

# ---------------------------------------------------------------- 3 对局信息
print('\n对局信息 2 档 × 满数据（10 人）')

for size in ((1280, 720), (1920, 1080)):
    page = loadGameInfoPage(size)
    cards = len(page.blueBoard.cards) + len(page.redBoard.cards)
    vmax, hmax = measure(page)
    check(f'对局信息 {size[0]}x{size[1]} 10 张卡已载入', cards == 10, cards)
    check(f'对局信息 {size[0]}x{size[1]} Vmax==0', vmax == 0, f'Vmax={vmax}')
    check(f'对局信息 {size[0]}x{size[1]} Hmax==0', hmax == 0, f'Hmax={hmax}')
    page.close()

# ---------------------------------------------------------------- 4 不变性
print('\n布局不变性（1495×881 today 高度 ≈ 旧公式值）')

view = buildOverview((1495, 881), full=True)
h = view.viewport().height()
career = max(112, min(132, int(h * 0.148)))
rows = max(4, min(7, int(h / 168 + 0.5)))
noticeH = 34 + rows * 44 + 2
# 修复前 __applyResponsive 的 todayH 公式（含它少算的那一档）
formula = h - 32 - 34 - 12 - career - 12 - noticeH - 12 - 56
today = view._OverviewInterface__todayPanel
check(f'today 高度 {today.height()} 落在公式值 {formula} ±12 内',
      abs(today.height() - formula) <= 12,
      f'公式={formula} 实际={today.height()}')
check('today 不低于 150', today.height() >= 150, today.height())
vmax, hmax = measure(view)
check('1495×881 满数据 Vmax==0（不变性同场复验）', vmax == 0, f'Vmax={vmax}')
view.close()


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    app.processEvents()


if __name__ == '__main__':
    dispose()

    print()

    if _failures:
        print(f'FAILED {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
