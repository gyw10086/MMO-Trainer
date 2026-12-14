# coding:utf-8
"""生涯页「按队列取 20 场」+ 我的关注

三块：

1. **切单双 / 灵活换的是一整批数据** —— 以前只在最近 20 场里筛，单双最多
   剩七八场，近况 / 胜率 / 常用英雄却还按 20 场说，数字对不上。
2. **胜负色块跟着队列走** —— 它和列表是同一批数据，不能一个换一个不换。
3. **关注列表** —— 名单存 JSON 字符串，坏了大不了空表；卡片只读最近 20 场
   + 一次段位，单人失败不影响其他人。形态是战绩查询页右侧的竖排侧栏
   （像客户端好友栏），body 的宽高交给 QScrollArea 分配 —— 上一版
   `setWidgetResizable(False)` + 没人定尺寸，body 停在 0×0，8 张卡全被裁掉。

运行: python _dev_tests/test_career_modes.py
"""
import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest.mock import patch

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import QApplication, QWidget

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.common import favorites as favoritesMod  # noqa: E402
from app.components import favorite_panel as fpMod  # noqa: E402
from app.lol.connector import connector, LolClientConnector  # noqa: E402
from app.view import career_interface as careerMod  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402

_failures = []
_widgets = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


class FakeCfg:
    """只认 get/set，不落盘；其它属性透传给真实 cfg（拿到的是 ConfigItem 对象）"""

    def __init__(self):
        self.data = {}

    def __getattr__(self, name):
        import app.common.config as configMod
        return getattr(configMod.cfg, name)

    def get(self, item):
        if id(item) in self.data:
            return self.data[id(item)]

        return getattr(item, 'value', None)

    def set(self, item, value):
        self.data[id(item)] = value


class DummyRow(QWidget):
    clicked = pyqtSignal(dict)
    # 页面现在还会连右键菜单信号（复盘/回放），假行也得有
    menuRequested = pyqtSignal(dict)
    # 行内「复盘」胶囊也走信号，缺了这里页面一连就 AttributeError
    reviewRequested = pyqtSignal(dict)

    def __init__(self, game=None, parent=None, showLp=True):
        # CareerRow(game) 把对局当第一个参数传，不是 parent；
        # showLp 是「这一行有没有胜点列」，这里不需要画，收下就行
        super().__init__(parent)
        self.showLp = showLp

    def setCompact(self, compact):
        pass


def rawGame(queueId, index, win=True):
    return {
        'gameId': 1000 + index,
        'gameCreation': 1700000000000 + index,
        'queueId': queueId,
        'participants': [{
            'puuid': 'PUUID-A',
            'championId': 103 + index % 3,
            'stats': {'kills': 5, 'deaths': 2, 'assists': 7, 'win': win,
                      'gameEndedInEarlySurrender': False},
        }],
    }


def parsedGame(queueId, index, win=True):
    return {
        'gameId': 1000 + index,
        'queueId': queueId,
        'win': win,
        'remake': False,
        'kills': 5, 'deaths': 2, 'assists': 7,
        'damage': 20000, 'score': 6.0,
        'championId': 103, 'championName': '九尾妖狐',
        'championIcon': '', 'position': 'MIDDLE',
        'name': '单双排', 'map': '召唤师峡谷',
        'duration': '30:00', 'durationSec': 1800,
        'time': '11-28 20:00', 'shortTime': '20:00',
        'timeStamp': 1700000000000,
        'spell1Icon': '', 'spell2Icon': '', 'itemIcons': [],
        'runeIcon': '', 'champLevel': 18, 'cs': 200, 'gold': 12000,
    }


# ---------------------------------------------------------------- summarize
def testSummarize():
    from app.components.favorite_panel import summarize

    # 4 连胜 -> 4
    games = [rawGame(420, i, win=True) for i in range(4)]
    summary = summarize(games)
    check('连胜：4 场全胜 = 4 连胜', summary['streak'] == 4, summary['streak'])

    # 最新一场是胜、往前一场是负 -> 1 连胜（下标大的更新）
    games = [rawGame(420, 0, False), rawGame(420, 1, True)]
    check('一胜一负 = 1 连胜',
          summarize(games)['streak'] == 1, summarize(games)['streak'])

    # 两负 -> -2
    games = [rawGame(420, 0, False), rawGame(420, 1, False)]
    check('两负 = 2 连败', summarize(games)['streak'] == -2,
          summarize(games)['streak'])

    # 重开不算，也不能打断连胜
    games = [rawGame(420, 0, True), rawGame(420, 1, True)]
    games[0]['participants'][0]['stats']['gameEndedInEarlySurrender'] = True
    # 重开那场被跳过，只剩 1 场胜利
    check('重开局不计入场次', summarize(games)['games'] == 1,
          summarize(games)['games'])

    summary = summarize([rawGame(420, i) for i in range(3)])
    check('KDA = (5+7)/2 = 6.0', abs(summary['kda'] - 6.0) < 1e-6, summary['kda'])

    # 单双战绩取自**样本对局**：段位接口对别人只给胜场、负场恒为 0，
    # `wins / (wins + 0)` 永远是 100% —— 那个百分比是假的，不能再显示
    rank = {'queueMap': {'RANKED_SOLO_5x5': {'wins': 58, 'losses': 42}}}
    sample = [rawGame(420, 0, True), rawGame(420, 1, True),
              rawGame(420, 2, False), rawGame(450, 3, True)]
    summary = summarize(sample)
    check('单双战绩取自样本：2 胜 1 负',
          summary['soloWins'] == 2 and summary['soloGames'] == 3, summary)
    check('段位数据不再参与胜率（也不再有 soloRate）',
          'soloRate' not in summarize(sample, rank),
          summarize(sample, rank))

    summary = summarize([rawGame(440, 0), rawGame(450, 1), rawGame(2400, 2)])
    check('样本里没有 420 → soloGames 是 0',
          summary['soloGames'] == 0 and summary['soloWins'] == 0, summary)

    summary = summarize([rawGame(420, i) for i in range(5)])
    check('常用英雄最多 3 个', len(summary['champions']) <= 3,
          len(summary['champions']))
    check('空数据不炸', summarize([])['games'] == 0)


# ---------------------------------------------------------------- favorites
def testFavoritesStore():
    import app.common.config as configMod

    item = configMod.cfg.favoritePlayers
    fake = FakeCfg()
    entry = {'puuid': 'PUUID-A', 'name': '示例召唤师', 'tagLine': '0001'}

    fake.data[id(item)] = '[]'

    with patch.object(favoritesMod, 'cfg', fake):
        favoritesMod.save([])
        check('空表读出来是空', favoritesMod.load() == [])

        check('关注成功', favoritesMod.toggle(entry) is True)
        check('名单里有了', favoritesMod.has('PUUID-A'))
        check('名字与编号都存住',
              favoritesMod.load()[0]['name'] == '示例召唤师'
              and favoritesMod.load()[0]['tagLine'] == '0001')

        check('再点一次是取消', favoritesMod.toggle(entry) is False)
        check('取消后查不到', not favoritesMod.has('PUUID-A'))

        favoritesMod.toggle(entry)
        favoritesMod.remove('PUUID-A')
        check('remove 之后是空表', favoritesMod.load() == [])

        # 坏 JSON / 非数组 / 脏条目都不能抛
        fake.data[id(item)] = '{坏掉的'
        check('坏 JSON 当空表', favoritesMod.load() == [])

        fake.data[id(item)] = '{"a": 1}'
        check('非数组当空表', favoritesMod.load() == [])

        fake.data[id(item)] = json.dumps([
            {'puuid': '', 'name': 'x'},
            {'puuid': '00000000-0000-0000-0000-000000000000'},
            {'puuid': 'P1', 'name': 'A'},
            {'puuid': 'P1', 'name': '重复'},
        ])
        items = favoritesMod.load()
        check('脏条目被过滤，重复 puuid 只留一条',
              len(items) == 1 and items[0]['name'] == 'A', items)


# ---------------------------------------------------------------- 生涯切模式
def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def testModeSwitch():
    page = keep(CareerInterface())
    page._CareerInterface__allChampions = []
    page.puuid = 'PUUID-A'
    page.loginSummonerPuuid = 'LOGIN'
    page.allGames = [parsedGame(420, i) for i in range(3)] + \
                    [parsedGame(440, i + 10) for i in range(2)]

    calls = []

    async def fakeFetch(puuid, queueIds, count):
        calls.append((puuid, tuple(queueIds), count))
        return [rawGame(queueIds[0], i) for i in range(20)]

    async def fakeParse(puuid, rawGames):
        return [parsedGame(queueIds[0], i) for i in range(len(rawGames))]

    queueIds = (420,)
    page._CareerInterface__parseGames = fakeParse

    tasks = []

    def fakeCreateTask(coro):
        tasks.append(coro)
        return None

    with patch.object(connector, 'getRecentGamesByQueues', fakeFetch), \
            patch('asyncio.create_task', fakeCreateTask), \
            patch.object(careerMod, 'CareerRow', DummyRow):
        page._CareerInterface__onModeChanged(1)

        check('切单双会去拉 20 场', len(tasks) == 1, len(tasks))
        check('先显示加载中，不留上一批行',
              page.currentGames == [])

        for coro in tasks:
            _run(coro)

    check('单双拿到 20 场', len(page.currentGames) == 20,
          len(page.currentGames))
    check('拉的是单双队列', calls and calls[0][1] == (420,), calls)
    check('列表里是这 20 场', len(page.filtered) == 20, len(page.filtered))
    from app.view.career_interface import ResultStrip

    check('胜负色块跟到 20 格',
          page.strip.width() == page.strip.widthForCells(20)
          == 20 * (ResultStrip.CELL_W + ResultStrip.GAP)
          - ResultStrip.GAP + ResultStrip.PAD * 2,
          page.strip.width())
    check('近况文案是近 20 场',
          page.statRecent.label.text() == '近 20 场',
          page.statRecent.label.text())

    # 再切回「全部」用 allGames（5 场），再切单双走缓存不重复请求
    tasks.clear()

    with patch.object(connector, 'getRecentGamesByQueues', fakeFetch), \
            patch('asyncio.create_task', fakeCreateTask), \
            patch.object(careerMod, 'CareerRow', DummyRow):
        page._CareerInterface__onModeChanged(0)

        check('全部 = allGames（5 场）', len(page.currentGames) == 5,
              len(page.currentGames))

        page._CareerInterface__onModeChanged(1)

    check('切回单双命中缓存，不再请求', len(tasks) == 0, len(tasks))
    check('缓存命中后仍是 20 场', len(page.currentGames) == 20,
          len(page.currentGames))

    # 趟号：慢的那一趟回来时不能把新的盖掉
    page._CareerInterface__modeToken = 5
    _run(page._CareerInterface__loadModeGames(1, (420,), 4))
    check('过期的趟不落地', page._CareerInterface__modeToken == 5)


def testAramQueues():
    page = keep(CareerInterface())

    with patch.object(connector, 'manager', None):
        check('没有 manager 时大乱斗至少含 450',
              450 in page._CareerInterface__modeQueueIds(3))

    class FakeManager:
        queues = {
            420: {'mapId': 11, 'name': '排位'},
            450: {'mapId': 12, 'name': '极地大乱斗'},
            2400: {'mapId': 12, 'name': '海克斯大乱斗'},
            3270: {'mapId': 12, 'name': '海克斯大乱斗'},
        }

    with patch.object(connector, 'manager', FakeManager()):
        ids = page._CareerInterface__modeQueueIds(3)
        check('海克斯大乱斗（2400）算进大乱斗', 2400 in ids, ids)
        check('同图新队列也自动带上（3270）', 3270 in ids, ids)
        check('不误收召唤师峡谷队列', 420 not in ids, ids)
        check('单双不受影响',
              page._CareerInterface__modeQueueIds(1) == (420,),
              page._CareerInterface__modeQueueIds(1))


# ---------------------------------------------------------------- 关注面板
def makeEntries(count):
    return [{'puuid': f'P{i}', 'name': f'示例召唤师{i}', 'tagLine': f'00{i}'}
            for i in range(count)]


def testFavoritePanel():
    entry = {'puuid': 'P1', 'name': '示例召唤师', 'tagLine': '0001'}

    async def fakeGames(puuid, beg, end):
        # 下标越大越新：最近 3 场胜、再往前 2 场负 -> 3 连胜
        return {'games': [rawGame(420, i, win=(i >= 2)) for i in range(5)]}

    async def fakeRank(puuid):
        return {'queueMap': {'RANKED_SOLO_5x5': {'wins': 6, 'losses': 4}}}

    async def fakeIcon(championId):
        return ''

    with patch.object(fpMod.favorites, 'load', lambda: [entry]), \
            patch.object(fpMod.favorites, 'save', lambda items: None), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeGames), \
            patch.object(connector, 'getRankedStatsByPuuid', fakeRank), \
            patch.object(connector, 'getChampionIcon', fakeIcon):
        panel = keep(fpMod.FavoritePanel())
        check('初始按缓存画出一张卡',
              len(panel._FavoritePanel__cards) == 1,
              len(panel._FavoritePanel__cards))
        check('有人时不显示空态提示', panel.hint.isHidden())

        _run(panel._FavoritePanel__loadAll(False))

        cards = panel._FavoritePanel__cards
        check('加载后还是一张卡', len(cards) == 1, len(cards))

        summary = panel._FavoritePanel__cache['P1'][1]
        check('卡片数据：5 场 / 3 连胜 / 单双 3胜2负',
              summary['games'] == 5 and summary['streak'] == 3
              and summary['soloWins'] == 3 and summary['soloGames'] == 5,
              summary)

    with patch.object(fpMod.favorites, 'load', lambda: []):
        empty = keep(fpMod.FavoritePanel())
        check('没人时显示引导语', not empty.hint.isHidden())
        check('没人时不放卡片', len(empty._FavoritePanel__cards) == 0)
        check('没人时藏起列表体', empty.scroll.isHidden())

    # 点卡片 -> 冒泡出 openCareer
    got = []
    panel = keep(fpMod.FavoritePanel())

    with patch.object(fpMod.favorites, 'load', lambda: [entry]), \
            patch.object(connector, 'getSummonerGamesByPuuid', fakeGames), \
            patch.object(connector, 'getRankedStatsByPuuid', fakeRank), \
            patch.object(connector, 'getChampionIcon', fakeIcon):
        panel.reload()
        _run(panel._FavoritePanel__loadAll(False))
        panel.openCareer.connect(got.append)

        if panel._FavoritePanel__cards:
            panel._FavoritePanel__cards[0].opened.emit('P1')

    check('点卡片能拿到 puuid', got == ['P1'], got)


def testFavoritePanelLayout():
    """竖排侧栏的排版：上一版「标题在、下面一片空白」的回归点

    根因是 `QScrollArea.setWidgetResizable(False)` 时没人给 body 定尺寸，body 停在
    0×0，父级 0 宽高把 8 张卡全裁掉。现在 body 的宽高都由 QScrollArea 分配，
    所以这里必须盯住「body 有宽度」和「卡片是竖着排的」。
    """
    with patch.object(fpMod.favorites, 'load', lambda: makeEntries(8)):
        panel = keep(fpMod.FavoritePanel())
        panel.resize(fpMod.FavoritePanel.WIDTH, 400)
        panel.show()
        app.processEvents()

        cards = panel._FavoritePanel__cards
        scroll = panel.scroll

        check('侧栏宽度在 200~300 之间',
              200 <= panel.width() <= 300, panel.width())
        check('侧栏宽度是固定的（min == max）',
              panel.minimumWidth() == panel.maximumWidth() == panel.width(),
              (panel.minimumWidth(), panel.maximumWidth()))
        check('列表体有宽度（上一版是 0×0）',
              panel.body.size().width() > 0, panel.body.size())
        check('8 个人 8 张卡', len(cards) == 8, len(cards))
        check('不出横向滚动条', scroll.horizontalScrollBar().maximum() == 0,
              scroll.horizontalScrollBar().maximum())
        check('超过一屏能竖向滚动', scroll.verticalScrollBar().maximum() > 0,
              scroll.verticalScrollBar().maximum())
        check('卡片竖排：x 相同、y 递增',
              cards[0].geometry().x() == cards[1].geometry().x()
              and cards[0].geometry().y() < cards[1].geometry().y(),
              (cards[0].geometry(), cards[1].geometry()))
        check('卡片高度固定 62', cards[0].height() == 62, cards[0].height())
        check('卡片宽度跟着栏宽走',
              cards[0].width() == scroll.viewport().width(),
              (cards[0].width(), scroll.viewport().width()))
        check('有人时不显示空态提示', panel.hint.isHidden())

    with patch.object(fpMod.favorites, 'load', lambda: makeEntries(1)):
        single = keep(fpMod.FavoritePanel())
        single.resize(fpMod.FavoritePanel.WIDTH, 400)
        single.show()
        app.processEvents()

        check('只有一个人时不出竖向滚动条',
              single.scroll.verticalScrollBar().maximum() == 0,
              single.scroll.verticalScrollBar().maximum())


def testFavoriteSidebarPosition():
    """侧栏钉在战绩查询页右侧，和对局视图同高（像客户端的好友栏）"""
    from app.view.search_interface import SearchInterface

    with patch.object(fpMod.favorites, 'load', lambda: makeEntries(8)):
        page = keep(SearchInterface())
        page.resize(1000, 600)
        page.show()
        app.processEvents()

        # 空态收起关注栏（设计稿 S6 是单面板），所以先切到结果态再看几何
        page.gamesView.stackWidget.setCurrentWidget(page.gamesView.infoPage)
        app.processEvents()

        panel = page.favoritePanel

        check('侧栏在对局视图右边',
              panel.geometry().x() > page.gamesView.geometry().x(),
              (panel.geometry().x(), page.gamesView.geometry().x()))
        check('侧栏与对局视图顶部对齐',
              abs(panel.geometry().y() - page.gamesView.geometry().y()) <= 1,
              (panel.geometry().y(), page.gamesView.geometry().y()))
        check('侧栏与对局视图同高',
              abs(panel.height() - page.gamesView.height()) <= 1,
              (panel.height(), page.gamesView.height()))

        before = panel.width()
        gamesBefore = page.gamesView.width()
        page.resize(1600, 600)
        app.processEvents()

        check('窗口 1000 -> 1600 侧栏宽度不变',
              panel.width() == before, (before, panel.width()))
        check('多出来的宽度给对局视图',
              page.gamesView.width() > gamesBefore,
              (gamesBefore, page.gamesView.width()))
        check('仍然不见横向滚动条',
              panel.scroll.horizontalScrollBar().maximum() == 0,
              panel.scroll.horizontalScrollBar().maximum())

        page.close()


def testConnectorConvert():
    """SGP 扁平 participant -> LCU 的 participants[0].stats"""
    game = {
        'gameId': 5009,
        'queueId': 420,
        'gameCreation': 1700000000000,
        'participants': [
            {'puuid': 'OTHER', 'championId': 1, 'kills': 99, 'win': True},
            {'puuid': 'ME', 'championId': 103, 'spell1Id': 4, 'spell2Id': 14,
             'kills': 5, 'deaths': 2, 'assists': 7, 'win': True,
             'gameEndedInEarlySurrender': False, 'item0': 1001,
             'perk0': 8214, 'totalMinionsKilled': 180,
             'neutralMinionsKilled': 20, 'goldEarned': 12000,
             'totalDamageDealtToChampions': 25000, 'champLevel': 18,
             'teamPosition': 'MIDDLE'},
        ],
    }

    convert = LolClientConnector._LolClientConnector__sgpGameToLcu
    normalized = convert(game, 'ME')

    check('本人被挪到第一位',
          normalized['participants'][0]['puuid'] == 'ME')
    check('championId 保留',
          normalized['participants'][0]['championId'] == 103)
    stats = normalized['participants'][0]['stats']
    check('stats 里搬进了 kills', stats['kills'] == 5, stats.get('kills'))
    check('stats 里搬进了 perk0', stats['perk0'] == 8214)
    check('win 保留', stats['win'] is True)
    check('找不到本人返回 None', convert(game, 'NOBODY') is None)


def testFallbackPath():
    """外服 / SGP 不可用：退回 LCU 20 场里筛"""
    games = [rawGame(420, i) for i in range(7)] + \
            [rawGame(440, i + 10) for i in range(13)]

    async def fakeLcu(puuid, beg, end):
        return {'gameCount': 20, 'games': games}

    with patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
        connector.inTencent = False
        got = _run(connector.getRecentGamesByQueues('P', (420,), 20))

    check('SGP 不可用时退回 LCU 并筛出 7 场', len(got) == 7, len(got))
    check('退回时也只留目标队列',
          all(g['queueId'] == 420 for g in got))


def dispose():
    for widget in _widgets:
        try:
            widget.deleteLater()
        except Exception:
            pass

    app.processEvents()


if __name__ == '__main__':
    testSummarize()
    testFavoritesStore()
    testModeSwitch()
    testAramQueues()
    testFavoritePanel()
    testFavoritePanelLayout()
    testFavoriteSidebarPosition()
    testConnectorConvert()
    testFallbackPath()

    dispose()

    print()

    if _failures:
        print(f'FAILED {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
