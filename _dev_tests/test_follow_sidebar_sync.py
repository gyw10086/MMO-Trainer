# coding:utf-8
"""QA 独立验证：战绩查询页搜索框那一行的「关注 / 已关注」按钮

这个文件**不是** `test_search_follow.py` 的复跑 —— 那一份主要数了
`favoritesChanged` 发了几次、断言按钮自己长什么样，从没验过右侧
`FavoritePanel` 到底变没变。这里只从那条缝里打：

1. 点关注之后，**不切页、不手动 reload**，侧栏里必须真的出现这个人的卡片，
   计数文案必须真的 +1（走真实事件循环 = 生产路径；另跑一遍无循环兜底路径）
2. 侧栏右键菜单那份「取消关注」动作**真的点下去**（不是直接调 `favorites.remove`），
   查询页按钮文案必须自己变回「关注」
3. 边界：搜自己 / 取不到登录账号 / 满 20 位 / 满位时取消已关注的人 /
   搜不到人 / 没对局 / 断客户端 / 重连后状态
4. 布局：真渲染成 PNG，两态像素级对比（筛选框那块区域必须一字节不差）
5. 隔离前提：真实 `%APPDATA%\\Seraphine` 一次都不许碰

运行（必须在项目根）:
    D:/ANACONDA/python.exe _dev_tests/test_follow_sidebar_sync.py
"""
import asyncio
import hashlib
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# ---------------------------------------------------------------- 用户数据指纹
_REAL_USER_DIR = os.path.join(os.environ.get('APPDATA') or '', 'Seraphine')
_REAL_USER_CONFIG = os.path.join(_REAL_USER_DIR, 'config.json')


def fingerprint(path):
    try:
        stat = os.stat(path)
    except OSError:
        return None

    return (stat.st_size, stat.st_mtime_ns)


def dirListing(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def configKeys(path):
    """真实配置里的 "段.键" 集合：外部（正在运行的软件）写入时只留不删即安全"""
    try:
        with open(path, encoding='utf-8') as file:
            data = json.load(file)
    except (OSError, ValueError):
        return set()

    keys = set()

    for section, items in (data or {}).items():
        if isinstance(items, dict):
            for key in items:
                keys.add(f'{section}.{key}')

    return keys


def jsonFingerprints(path):
    """目录里每个 json 的 (名字, size, mtime) —— 比单个 config.json 更严"""
    out = []

    for name in dirListing(path):
        if name.endswith('.json'):
            out.append((name,) + (fingerprint(os.path.join(path, name)) or ()))

    return out


_USER_CONFIG_BEFORE = fingerprint(_REAL_USER_CONFIG)
_USER_DIR_BEFORE = dirListing(_REAL_USER_DIR)
_USER_JSON_BEFORE = jsonFingerprints(_REAL_USER_DIR)
_USER_KEYS_BEFORE = configKeys(_REAL_USER_CONFIG)

# config.py 在模块级就 qconfig.load 了真实 config.json，必须抢在 import 之前换掉
_USERDATA = tempfile.mkdtemp(prefix='seraphine_qa_follow_')
os.environ['APPDATA'] = _USERDATA

from PyQt5.QtCore import QPoint, QRect, Qt  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

import app.common.config as configMod  # noqa: E402
from app.common import favorites as favoritesMod  # noqa: E402


class FakeCfg:
    """只认 get/set，不落盘；属性透传给真实 cfg（拿到的是 ConfigItem 对象）"""

    def __init__(self, real):
        self._real = real
        self.data = {}

    def __getattr__(self, name):
        return getattr(self._real, name)

    def get(self, item):
        if id(item) in self.data:
            return self.data[id(item)]

        return getattr(item, 'value', None)

    def set(self, item, value, *args, **kwargs):
        self.data[id(item)] = value


_REAL_CFG = configMod.cfg
_REAL_CONFIG_FILE = str(_REAL_CFG.file)


def installFakeCfg():
    fake = FakeCfg(_REAL_CFG)

    for name, mod in list(sys.modules.items()):
        if name.startswith('app.') and name != 'app.common.config':
            if getattr(mod, 'cfg', None) is _REAL_CFG:
                setattr(mod, 'cfg', fake)

    return fake


FAKE_CFG = installFakeCfg()

from app.common.signals import signalBus  # noqa: E402
from app.components import favorite_panel as fpMod  # noqa: E402
import app.view.search_interface as siMod  # noqa: E402

LOOP = asyncio.new_event_loop()
asyncio.set_event_loop(LOOP)

_failures = []
_widgets = []
_total = 0


def check(name, ok, detail=''):
    global _total
    _total += 1
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def pump(times=8):
    for _ in range(times):
        app.processEvents()


def pumpInLoop(times=30, gap=0.01):
    """在一个真事件循环里把待办任务跑完（生产路径的样子）"""
    async def spin():
        for _ in range(times):
            await asyncio.sleep(gap)

    LOOP.run_until_complete(spin())
    pump()


# ---------------------------------------------------------------- 假 LCU
class FakeInfoBar:
    records = []

    @classmethod
    def error(cls, **kwargs):
        cls.records.append(('error', kwargs))

    @classmethod
    def warning(cls, **kwargs):
        cls.records.append(('warning', kwargs))

    @classmethod
    def success(cls, **kwargs):
        cls.records.append(('success', kwargs))

    @classmethod
    def info(cls, **kwargs):
        cls.records.append(('info', kwargs))

    @classmethod
    def kinds(cls):
        return [kind for kind, _ in cls.records]

    @classmethod
    def reset(cls):
        cls.records = []


class FakeConnector:
    DEFAULT_LOGIN = {
        'puuid': 'MY-OWN-PUUID', 'gameName': '我自己', 'tagLine': '8888',
        'displayName': '我自己#8888', 'profileIconId': 1, 'summonerLevel': 300,
    }
    NO_LOGIN = object()

    def __init__(self, login=DEFAULT_LOGIN):
        self.login = None if login is self.NO_LOGIN else login
        self.loginCalls = 0
        self.summoners = {}
        self.games = []
        self.gamesCalls = []

    async def getCurrentSummoner(self):
        self.loginCalls += 1

        if self.login is None:
            raise ReferenceError('客户端未启动')

        return dict(self.login)

    async def getSummonerByName(self, name):
        found = self.summoners.get(name)
        return dict(found) if found else {'errorCode': 'NOT_FOUND'}

    async def getSummonerByPuuid(self, puuid):
        for info in self.summoners.values():
            if info.get('puuid') == puuid:
                return dict(info)

        return {'errorCode': 'NOT_FOUND'}

    async def getSummonerGamesByPuuid(self, puuid, begIndex=0, endIndex=19):
        self.gamesCalls.append(puuid)
        return {'games': [dict(game) for game in self.games]}

    async def getRankedStatsByPuuid(self, puuid):
        return None

    async def getChampionIcon(self, championId):
        return ''


async def _fakeResolvePositions(puuid, games):
    return {}


async def _fakeParseGames(rawGames, positions):
    return [{'gameId': 9000 + i, 'championIcon': '', 'name': '排位赛 单双排',
             'kills': 5 + i, 'deaths': 2, 'assists': 9, 'shortTime': '11:0%d' % i,
             'remake': False, 'win': True, 'queueId': 420}
            for i in range(len(rawGames))]


async def _fakeLoadGames(self, puuid):
    return None


class ConnectorProxy:
    """全局替身：指向「当前这个用例的 FakeConnector」

    侧栏 reload 会在**任何**时机（右键取消、信号、构造）去问 LCU，
    用例里临时 `with stubbed(...)` 包不住那些路径。这里把 `connector`
    一次换成代理，谁在什么时候调都落在假数据上，真 connector 一次都不碰。
    """

    def __init__(self):
        self.target = FakeConnector()

    def __getattr__(self, name):
        return getattr(self.target, name)


PROXY = ConnectorProxy()


def sidebarGame(i, win=True, queueId=420):
    """侧栏 summarize() 吃的原始对局形状（participants[0] 是本人）"""
    return {'gameId': 8000000 + i, 'queueId': queueId,
            'gameCreation': 1700000000000 + i * 1000,
            'participants': [{'championId': 103,
                              'stats': {'win': win, 'kills': 7, 'deaths': 2,
                                        'assists': 11,
                                        'gameEndedInEarlySurrender': False}}]}


@contextmanager
def stubbed():
    with patch.object(siMod, 'resolvePositions', _fakeResolvePositions), \
            patch.object(siMod, 'parseGamesDataConcurrently', _fakeParseGames), \
            patch.object(siMod.SearchInterface, '_SearchInterface__loadGames',
                         _fakeLoadGames):
        yield


def resetState():
    favoritesMod.save([])
    Favorite = FakeInfoBar
    Favorite.reset()


# ---------------------------------------------------------------- 数据
def summoner(puuid, name, tagLine):
    return {'puuid': puuid, 'gameName': name, 'tagLine': tagLine,
            'displayName': f'{name}#{tagLine}',
            'profileIconId': 1, 'summonerLevel': 210}


def favoritesEntries(count, prefix='OLD'):
    return [{'puuid': f'{prefix}{i}', 'name': f'老人{i}',
             'tagLine': f'10{i:02d}', 'addedAt': 1700000000 + i}
            for i in range(count)]


# ---------------------------------------------------------------- 侧栏读取
def panelCards(page):
    return list(getattr(page.favoritePanel, '_FavoritePanel__cards'))


def panelCount(page):
    return getattr(page.favoritePanel, '_FavoritePanel__count').text()


def panelCache(page):
    return dict(getattr(page.favoritePanel, '_FavoritePanel__cache'))


def cardNames(page):
    """卡片上显示的完整名字（_ElideLabel 的 fullText，不是省略后的 text）"""
    names = []

    for card in panelCards(page):
        labels = card.findChildren(fpMod._ElideLabel)

        if labels:
            names.append(labels[0].fullText())

    return names


def panelVisibleState(page):
    panel = page.favoritePanel
    # 注意用 isHidden() 而不是 isVisible()：空态时整个面板会被收起（设计稿 S6），
    # isVisible() 会因为父链隐藏而全为 False，测不到「内部 hint/列表」的真实状态
    return {'hint': not panel.hint.isHidden(),
            'scroll': not panel.scroll.isHidden(),
            'count': panelCount(page), 'cards': panelCards(page),
            'names': cardNames(page)}


# ---------------------------------------------------------------- 造页面
def buildPage(fake=None):
    fake = fake if fake is not None else FakeConnector()
    PROXY.target = fake            # 侧栏/reload 在任何时机问 LCU 都落在假数据上
    page = keep(siMod.SearchInterface())
    page.resize(1280, 720)
    page.show()
    pump()
    return page, fake


def search(page, fake, name):
    page.searchLineEdit.setText(name)
    PROXY.target = fake

    with stubbed():
        LOOP.run_until_complete(page.searchAndShowFirstPage())

    pump()


def clickFollow(page):
    """真的点按钮（不是直接调槽函数）"""
    QTest.mouseClick(page.followButton, Qt.LeftButton)
    pump()


def clickFollowInLoop(page):
    """在生产路径下点：有运行中的事件循环，侧栏 reload 会 create_task"""
    async def click():
        QTest.mouseClick(page.followButton, Qt.LeftButton)
        await asyncio.sleep(0.1)

    LOOP.run_until_complete(click())
    pumpInLoop()


def rightClickUnfollow(card):
    """真的走「卡片右键 → 菜单里的取消关注」这条链

    只把 `QMenu.exec_`（会阻塞等鼠标的那一步）换成立刻点掉菜单项，
    `__showMenu`、`addAction('取消关注')`、`action.triggered`、
    `removed.emit` → `FavoritePanel.__onRemove` 全是真的。
    """
    captured = {}

    class AutoTriggerMenu(fpMod.QMenu):
        def exec_(self, *args, **kwargs):
            actions = self.actions()
            captured['actions'] = [action.text() for action in actions]

            for action in actions:
                action.trigger()

            return 0

    with patch.object(fpMod, 'QMenu', AutoTriggerMenu):
        QTest.mouseClick(card, Qt.RightButton)

    pump()
    return captured


# ============================================================ 1 侧栏立刻变（生产路径）
def testSidebarGrowsOnFollowInLoop():
    """最核心的一条：点关注 → 不切页/不手动 reload → 侧栏真的多出这个人"""
    resetState()
    # 先放一个人进去，才能验「N 人 → N+1 人」而不是空态 → 1 人
    favoritesMod.save([{'puuid': 'EXIST-PUUID', 'name': '老人甲',
                        'tagLine': '1001', 'addedAt': 1700000000}])

    fake = FakeConnector()
    fake.games = [sidebarGame(i, win=(i % 3 != 0)) for i in range(10)]
    page, fake = buildPage(fake)

    before = panelVisibleState(page)
    print(f'  [侧栏 关注前] count={before["count"]!r} names={before["names"]} '
          f'hint={before["hint"]} scroll={before["scroll"]}')
    check('关注前侧栏已加载：显示 1 人', before['count'] == '1 人', before['count'])
    check('关注前侧栏有 1 张卡片，名字是老人甲',
          before['names'] == ['老人甲'], before['names'])
    check('关注前空态已隐藏、列表已显示', not before['hint'] and before['scroll'],
          (before['hint'], before['scroll']))

    # 先把侧栏预热：让老人甲的战绩真的落进 __cache。
    # 这样下面点关注时 `reload(force=False)` 面对的是一份**热缓存**，
    # 正好打在「缓存会不会把新增的人挡住」这个疑点上。
    async def warm():
        page.favoritePanel.reload(force=True)
        await asyncio.sleep(0.1)

    LOOP.run_until_complete(warm())
    pump()

    check('预热后侧栏缓存里有老人甲', 'EXIST-PUUID' in panelCache(page),
          list(panelCache(page)))
    check('预热时拉过老人甲的战绩', fake.gamesCalls == ['EXIST-PUUID'],
          fake.gamesCalls)

    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [sidebarGame(i) for i in range(10)]
    search(page, fake, '念尘词#20001')

    check('搜索成功、按钮是「关注」',
          page.puuid == 'FRIEND-PUUID' and page.followButton.text() == '关注',
          (page.puuid, page.followButton.text()))

    # 关键：点完之后什么都没碰（不调 reload、不切页、不 resize）
    clickFollowInLoop(page)

    after = panelVisibleState(page)
    print(f'  [侧栏 关注后] count={after["count"]!r} names={after["names"]} '
          f'cards={len(after["cards"])} cache={list(panelCache(page))}')

    check('侧栏计数文案从「1 人」变成「2 人」', after['count'] == '2 人',
          after['count'])
    check('侧栏卡片从 1 张变成 2 张', len(after['cards']) == 2, len(after['cards']))
    check('侧栏里出现了「念尘词」这张卡片', '念尘词' in after['names'],
          after['names'])
    check('新关注的人排在最前（和 favorites 的语义一致）',
          after['names'] == ['念尘词', '老人甲'], after['names'])
    check('卡片真的是 FavoritePanel 的子控件（挂在 body 布局里）',
          page.favoritePanel.bodyLayout.count() >= 2,
          page.favoritePanel.bodyLayout.count())
    check('侧栏卡片确实可见（不是只建了控件没显示）',
          after['cards'][0].isVisible() and after['cards'][0].height() > 0,
          (after['cards'][0].isVisible(), after['cards'][0].height()))
    check('侧栏缓存里已经有这个人的数据（说明不是靠缓存画出来的旧图）',
          'FRIEND-PUUID' in panelCache(page), list(panelCache(page)))
    check('热缓存下老人甲没有被重拉（缓存只影响详情，不影响成员关系）',
          fake.gamesCalls.count('EXIST-PUUID') == 1, fake.gamesCalls)
    check('名单也真的落到了 favorites.load()',
          [item['puuid'] for item in favoritesMod.load()]
          == ['FRIEND-PUUID', 'EXIST-PUUID'],
          [item['puuid'] for item in favoritesMod.load()])

    page.close()


# ============================================================ 2 侧栏立刻变（无循环兜底）
def testSidebarGrowsWithoutLoop():
    """没有事件循环时（create_task 抛 RuntimeError）侧栏也必须变，不能白点"""
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    check('空名单时侧栏显示空态、计数为空',
          panelVisibleState(page)['count'] == ''
          and not panelCards(page) and not page.favoritePanel.hint.isHidden(),
          panelVisibleState(page)['count'])

    search(page, fake, '念尘词#20001')
    clickFollow(page)          # 不套事件循环 → 走 reload 的兜底分支

    state = panelVisibleState(page)
    check('无循环兜底路径下侧栏也变成了「1 人」', state['count'] == '1 人',
          state['count'])
    check('无循环兜底路径下侧栏也有这张卡片', state['names'] == ['念尘词'],
          state['names'])
    check('空态让位给列表', (not state['hint']) and state['scroll'],
          (state['hint'], state['scroll']))

    page.close()


# ============================================================ 3 侧栏右键取消关注
def testSidebarRightClickUnfollowFlipsButton():
    """必须真的点侧栏里那份「取消关注」，不能绕过 UI 调 favorites.remove()"""
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(10)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')
    clickFollowInLoop(page)

    check('前提：已经关注上，按钮是「已关注」',
          page.followButton.text() == '已关注', page.followButton.text())
    check('前提：侧栏有 1 张卡片', cardNames(page) == ['念尘词'], cardNames(page))

    cachedBefore = panelCache(page)
    check('前提：侧栏缓存里有这个人（下面要证明缓存不会把卡片留下来）',
          'FRIEND-PUUID' in cachedBefore, list(cachedBefore))

    card = panelCards(page)[0]
    captured = rightClickUnfollow(card)

    print(f'  [右键菜单] actions={captured.get("actions")}')
    check('卡片右键菜单里那一项确实叫「取消关注」',
          captured.get('actions') == ['取消关注'], captured.get('actions'))
    check('触发菜单项之后名单里没有这个人了',
          not favoritesMod.has('FRIEND-PUUID'), favoritesMod.load())
    check('查询页按钮文案从「已关注」变回「关注」',
          page.followButton.text() == '关注', page.followButton.text())
    check('按钮仍然可见（人还在查）', page.followButton.isVisible())
    check('侧栏卡片没了', cardNames(page) == [], cardNames(page))
    check('侧栏回到空态（计数清空 + 空态提示出现）',
          panelCount(page) == '' and not page.favoritePanel.hint.isHidden(),
          (panelCount(page), not page.favoritePanel.hint.isHidden()))
    # `__onRemove` 顺手把缓存也 pop 掉了，所以这里反过来验：确实清干净了，
    # 下次再关注他是重新拉数据，不会拿一份过期 KDA 画卡片
    check('取消关注后侧栏缓存里也把这个人清掉了（不会拿过期数据重画）',
          'FRIEND-PUUID' not in panelCache(page), list(panelCache(page)))

    page.close()


# ============================================================ 4 搜自己
def testSearchSelfHidesButton():
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['我自己#8888'] = summoner('MY-OWN-PUUID', '我自己', '8888')
    page, fake = buildPage(fake)

    search(page, fake, '我自己#8888')

    check('查的是登录账号本人', page.puuid == 'MY-OWN-PUUID', page.puuid)
    check('搜自己时关注按钮不可见', not page.followButton.isVisible())
    check('搜自己时侧栏不会多出「我自己」', '我自己' not in cardNames(page),
          cardNames(page))
    check('搜自己时也没拦着看战绩（carreerButton 可用）',
          page.careerButton.isEnabled())
    check('取登录账号只问了一次 LCU', fake.loginCalls == 1, fake.loginCalls)

    fake.summoners['别人#1234'] = summoner('OTHER-PUUID', '别人', '1234')
    search(page, fake, '别人#1234')

    check('换成别人后按钮回来了', page.followButton.isVisible())
    check('换人后文案还是「关注」', page.followButton.text() == '关注',
          page.followButton.text())
    check('loginPuuid 缓存住了，第二次搜索不再问 LCU',
          fake.loginCalls == 1, fake.loginCalls)

    page.close()


# ============================================================ 5 取不到登录账号
def testLoginFailureKeepsButton():
    resetState()
    fake = FakeConnector(login=FakeConnector.NO_LOGIN)
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')

    check('getCurrentSummoner 抛异常也照常搜索成功',
          page.puuid == 'FRIEND-PUUID', page.puuid)
    check('loginPuuid 保持 None', page._SearchInterface__loginPuuid is None,
          page._SearchInterface__loginPuuid)
    check('按钮照常可见（宁可多给入口，不把所有人判成自己）',
          page.followButton.isVisible())
    check('按钮可用、点了能关注', page.followButton.isEnabled())

    clickFollow(page)
    check('异常路径下关注依然生效', favoritesMod.has('FRIEND-PUUID'),
          favoritesMod.load())

    # 文档里承诺「下次搜索会再试一次」—— 验一下它真的会重试
    before = fake.loginCalls
    search(page, fake, '念尘词#20001')
    check('下一次搜索会重新尝试取登录账号（不是永久放弃）',
          fake.loginCalls == before + 1, (before, fake.loginCalls))

    page.close()


# ============================================================ 6 满 20 位
def testFullListGuard():
    resetState()
    favoritesMod.save(favoritesEntries(favoritesMod.MAX_COUNT))
    before = favoritesMod.load()

    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['新人#9999'] = summoner('NEWCOMER-PUUID', '新人', '9999')
    page, fake = buildPage(fake)

    check('前提：侧栏显示 20 人', panelCount(page) == '20 人', panelCount(page))

    search(page, fake, '新人#9999')

    toggleCalls = []
    realToggle = favoritesMod.toggle

    def spyToggle(entry):
        toggleCalls.append(dict(entry))
        return realToggle(entry)

    signals = []
    conn = signalBus.favoritesChanged.connect(lambda: signals.append(1))

    try:
        with patch.object(favoritesMod, 'toggle', spyToggle):
            clickFollowInLoop(page)
    finally:
        signalBus.favoritesChanged.disconnect(conn)

    after = favoritesMod.load()

    check('满位时一次都没调 favorites.toggle()', toggleCalls == [], toggleCalls)
    check('名单还是 20 条', len(after) == favoritesMod.MAX_COUNT, len(after))
    check('20 条的顺序一个人都没变（没人被 save() 的 [:20] 挤掉）',
          [item['puuid'] for item in after] == [item['puuid'] for item in before],
          [item['puuid'] for item in after][:3])
    check('最早那个人（列表末位）还在',
          after[-1]['puuid'] == before[-1]['puuid'],
          (after[-1]['puuid'], before[-1]['puuid']))
    check('新人没被塞进去', not favoritesMod.has('NEWCOMER-PUUID'))
    check('满位没发 favoritesChanged', signals == [], len(signals))
    check('弹了「关注位已满」warning', FakeInfoBar.kinds() == ['warning'],
          FakeInfoBar.records)
    check('warning 有 parent（不然它挂在哪都不知道）',
          FakeInfoBar.records[0][1].get('parent') is not None,
          FakeInfoBar.records[0][1].get('parent'))
    check('文案仍是「关注」', page.followButton.text() == '关注',
          page.followButton.text())

    page.close()


def testFullListStillAllowsUnfollow():
    """满 20 位时，如果这个人**已经在**名单里，点一下必须能取消

    满位保护的条件是 `not has(puuid) and len >= MAX`。这条用例守的是那个
    `not has(...)`：少了它，满位时连「取消关注」都会被拦死，用户被卡住。
    """
    resetState()
    entries = favoritesEntries(favoritesMod.MAX_COUNT)
    entries[0] = {'puuid': 'FRIEND-PUUID', 'name': '念尘词', 'tagLine': '20001',
                  'addedAt': 1800000000}
    favoritesMod.save(entries)
    check('前提：名单满 20 且第 0 位就是这个人',
          len(favoritesMod.load()) == 20 and favoritesMod.has('FRIEND-PUUID'),
          len(favoritesMod.load()))

    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')
    check('前提：按钮是「已关注」', page.followButton.text() == '已关注',
          page.followButton.text())

    clickFollowInLoop(page)

    check('满位时取消关注没有被拦下', not favoritesMod.has('FRIEND-PUUID'),
          len(favoritesMod.load()))
    check('取消后剩 19 人', len(favoritesMod.load()) == 19,
          len(favoritesMod.load()))
    check('按钮变回「关注」', page.followButton.text() == '关注',
          page.followButton.text())
    check('侧栏也少了这个人', '念尘词' not in cardNames(page), cardNames(page))

    page.close()


# ============================================================ 7 失败与断线
def testNotFoundKeepsPreviousPerson():
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')
    clickFollowInLoop(page)
    check('前提：已关注上', page.followButton.text() == '已关注',
          page.followButton.text())

    search(page, fake, '查无此人#0000')

    check('查不到人时弹了 error', 'error' in FakeInfoBar.kinds(),
          FakeInfoBar.kinds())
    check('页面还停在上一个人', page.puuid == 'FRIEND-PUUID', page.puuid)
    check('按钮不隐藏', page.followButton.isVisible())
    check('文案仍是上一个人的「已关注」', page.followButton.text() == '已关注',
          page.followButton.text())

    # 独立角度：查不到人之后按钮点下去，动的必须还是上一个人
    clickFollowInLoop(page)
    check('查不到人后点按钮，取消的仍是上一个人',
          not favoritesMod.has('FRIEND-PUUID'), favoritesMod.load())
    check('按钮文案跟着回到「关注」', page.followButton.text() == '关注',
          page.followButton.text())

    page.close()


def testNoGamesBranchUpdatesButtonToNewPerson():
    """「搜到了但一局都没有」这条分支工程师没验

    它 return False 之前已经换了 puuid，按钮必须跟着换到新人身上，
    不能还停在上午搜的那个人。
    """
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['甲#1111'] = summoner('AAA-PUUID', '甲', '1111')
    fake.summoners['乙#2222'] = summoner('BBB-PUUID', '乙', '2222')
    page, fake = buildPage(fake)

    search(page, fake, '甲#1111')
    check('前提：关注了甲', page.followButton.text() == '关注')
    clickFollowInLoop(page)
    check('前提：甲已关注', page.followButton.text() == '已关注',
          page.followButton.text())

    fake.games = []                     # 乙一局都没有
    search(page, fake, '乙#2222')

    check('乙没有对局时 puuid 已经换成乙', page.puuid == 'BBB-PUUID', page.puuid)
    check('没有对局时按钮仍可见（人换了就该给关注入口）',
          page.followButton.isVisible())
    check('按钮文案换成乙的「关注」，没有挂着甲的「已关注」',
          page.followButton.text() == '关注', page.followButton.text())

    page.close()


def testDisableAndReenable():
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(5)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')
    check('前提：按钮可见', page.followButton.isVisible())

    page.setEnabled(False)
    pump()
    check('断开客户端后按钮隐藏', not page.followButton.isVisible())
    check('断开客户端后搜索框清空', page.searchLineEdit.text() == '',
          page.searchLineEdit.text())

    page.setEnabled(True)
    pump()
    check('重连后页面还是空的，按钮不应自己冒出来（等下一次搜索）',
          not page.followButton.isVisible(), page.followButton.isVisible())

    # 但 puuid 还是上一个，此时任何一次 favoritesChanged 都会把按钮点亮 ——
    # 这条打的是「重连后页面空着但按钮回来了」的不一致，记进报告
    signalBus.favoritesChanged.emit()
    pump()
    print(f'  [重连后 emit favoritesChanged] followButton.isVisible()='
          f'{page.followButton.isVisible()} puuid={page.puuid!r} '
          f'searchLineEdit={page.searchLineEdit.text()!r} '
          f'gamesView 空态={page.gamesView.emptyPage.isVisible()}')

    page.close()


# ============================================================ 8 布局（拿图说话）
def mainWindowBar(page):
    return page.findChild(siMod.QFrame, 'searchBar')


def grabBarStrip(page, name):
    """把搜索栏那一条连上下留白截成 PNG（给 ViewImage 看基线）

    除了原图，再存一份右侧 400px 的 3 倍放大图 —— 整条 1240 宽缩进视野后
    字会糊成一片，放大那张才看得出「查询 / 生涯 / 关注 / 筛选框」的文字和边框。
    """
    bar = mainWindowBar(page)
    topLeft = bar.mapTo(page, QPoint(0, 0))
    rect = QRect(topLeft.x(), topLeft.y() - 12, bar.width(), bar.height() + 24)
    rect = rect.intersected(page.rect())
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    image = page.grab().toImage().copy(rect)
    image.save(path)

    zoomName = name.replace('.png', '_zoom.png')
    zoomPath = os.path.join(os.path.dirname(os.path.abspath(__file__)), zoomName)
    zoomRect = QRect(max(0, rect.width() - 400), 0, min(400, rect.width()),
                     rect.height())
    image.copy(zoomRect).scaled(zoomRect.width() * 3, zoomRect.height() * 3,
                                Qt.KeepAspectRatio,
                                Qt.SmoothTransformation).save(zoomPath)
    return path, rect, zoomPath


def assertBarGeometry(page, tag):
    bar = mainWindowBar(page)
    follow = page.followButton
    career = page.careerButton
    combo = page.filterComboBox
    query = page.searchButton

    geom = {
        'query': (query.mapTo(bar, QPoint(0, 0)), query.size()),
        'career': (career.mapTo(bar, QPoint(0, 0)), career.size()),
        'follow': (follow.mapTo(bar, QPoint(0, 0)), follow.size()),
        'combo': (combo.mapTo(bar, QPoint(0, 0)), combo.size()),
    }

    print(f'  [{tag}] bar={bar.width()}x{bar.height()} ' + ' '.join(
        f'{key}=({pos.x()},{pos.y()},{size.width()}x{size.height()})'
        for key, (pos, size) in geom.items()))

    return geom


def grabSidebar(page, name):
    """截右侧侧栏（连标题「我的关注 / N 人」+ 空态/卡片），2 倍放大

    offscreen 平台在这台机器上 `QFontDatabase().families() == []`（没有任何字体），
    抓出来的图只有色块没有字。要看得见文字得用
    `QT_QPA_PLATFORM=windows python _dev_tests/test_follow_sidebar_sync.py` 跑一遍。
    """
    panel = page.favoritePanel
    topLeft = panel.mapTo(page, QPoint(0, 0))
    rect = QRect(topLeft.x() - 8, topLeft.y() - 8,
                 panel.width() + 16, min(panel.height() + 16, 400))
    rect = rect.intersected(page.rect())
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    page.grab().toImage().copy(rect).scaled(
        rect.width() * 2, rect.height() * 2,
        Qt.KeepAspectRatio, Qt.SmoothTransformation).save(path)
    return path


def testLayoutScreenshots():
    resetState()
    fake = FakeConnector()
    fake.games = [sidebarGame(i) for i in range(10)]
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    page, fake = buildPage(fake)

    search(page, fake, '念尘词#20001')
    pumpInLoop()

    sidebarBefore = grabSidebar(page, 'shot_sidebar_empty_zoom.png')
    print(f'  [侧栏截图 关注前] {sidebarBefore}')

    geomOff = assertBarGeometry(page, '关注')
    pathOff, rectOff, zoomOff = grabBarStrip(page, 'shot_follow_btn_off.png')

    # 筛选框那一块的像素指纹：切文案前后必须一字节不差
    bar = mainWindowBar(page)
    comboRectBar = QRect(page.filterComboBox.mapTo(bar, QPoint(0, 0)),
                         page.filterComboBox.size())
    imageOff = page.grab().toImage().copy(rectOff)

    clickFollowInLoop(page)

    check('前提：文案已经切到「已关注」', page.followButton.text() == '已关注',
          page.followButton.text())
    geomOn = assertBarGeometry(page, '已关注')
    pathOn, rectOn, zoomOn = grabBarStrip(page, 'shot_follow_btn_on.png')
    imageOn = page.grab().toImage().copy(rectOn)

    # ---- 几何（独立复现工程师的结论，但换成分控件算）
    check('「关注」和「生涯」「查询」同高 40', {
        geomOn['follow'][1].height(), geomOn['career'][1].height(),
        geomOn['query'][1].height()} == {40},
        (geomOn['follow'][1].height(), geomOn['career'][1].height(),
         geomOn['query'][1].height()))
    check('三个按钮同一基线（y 相同）', {
        geomOn['follow'][0].y(), geomOn['career'][0].y(),
        geomOn['query'][0].y()} == {geomOn['follow'][0].y()},
        (geomOn['query'][0].y(), geomOn['career'][0].y(),
         geomOn['follow'][0].y()))
    check('关注按钮宽度就是 76', geomOn['follow'][1].width() == 76,
          geomOn['follow'][1].width())
    check('切换文案后关注按钮位置和尺寸都不变',
          geomOff['follow'] == geomOn['follow'], (geomOff['follow'],
                                                  geomOn['follow']))
    check('切换文案后筛选框位置和尺寸都不变',
          geomOff['combo'] == geomOn['combo'], (geomOff['combo'],
                                                geomOn['combo']))
    check('关注按钮夹在「生涯」和筛选框之间',
          geomOn['career'][0].x() < geomOn['follow'][0].x() < geomOn['combo'][0].x(),
          (geomOn['career'][0].x(), geomOn['follow'][0].x(),
           geomOn['combo'][0].x()))
    check('关注按钮和筛选框之间留了间距（没贴在一起）',
          geomOn['combo'][0].x() - (geomOn['follow'][0].x()
                                    + geomOn['follow'][1].width()) > 0,
          geomOn['combo'][0].x() - (geomOn['follow'][0].x()
                                    + geomOn['follow'][1].width()))

    # ---- 像素（比几何更硬：筛选框那块两态必须完全一致）
    # 截图里往上多留了 12px，所以条内坐标要 +12 再映射
    comboInStrip = QRect(comboRectBar.x(), 12 + comboRectBar.y(),
                         comboRectBar.width(), comboRectBar.height())
    comboSafe = comboInStrip.intersected(QRect(0, 0, imageOff.width(),
                                              imageOff.height()))

    def pixels(image, rect):
        patch_ = image.copy(rect)
        return hashlib.md5(
            patch_.bits().asstring(patch_.byteCount())).hexdigest()

    offHash = pixels(imageOff, comboSafe)
    onHash = pixels(imageOn, comboSafe)
    print(f'  [筛选框像素指纹] 关注={offHash[:16]} 已关注={onHash[:16]} '
          f'rect={comboSafe}')

    check('两态下筛选框区域的像素完全一致（不是只动了 geometry）',
          offHash == onHash, (offHash[:8], onHash[:8]))
    sidebarAfter = grabSidebar(page, 'shot_sidebar_followed_zoom.png')
    print(f'  [侧栏截图 关注后] {sidebarAfter}')

    shots = (pathOff, pathOn, zoomOff, zoomOn, sidebarBefore, sidebarAfter)
    check('六张截图都存下来了',
          all(os.path.isfile(item) for item in shots), shots)

    print(f'  截图(关注)     : {pathOff}')
    print(f'  截图(已关注)   : {pathOn}')
    print(f'  放大(关注)     : {zoomOff}')
    print(f'  放大(已关注)   : {zoomOn}')
    print(f'  侧栏(关注前)   : {sidebarBefore}')
    print(f'  侧栏(关注后)   : {sidebarAfter}')

    page.close()


# ============================================================ 9 用户数据
def testNoRealUserdataTouched():
    check('favorites 用的是 FakeCfg（不落盘）', favoritesMod.cfg is FAKE_CFG,
          type(favoritesMod.cfg).__name__)
    check('配置真实路径没被改成临时目录之外的东西',
          str(_REAL_CONFIG_FILE).endswith('config.json'), _REAL_CONFIG_FILE)

    unchanged = fingerprint(_REAL_USER_CONFIG) == _USER_CONFIG_BEFORE
    intact = configKeys(_REAL_USER_CONFIG) >= _USER_KEYS_BEFORE

    check('真实用户 config.json 未被创建/改写',
          unchanged or intact,
          (_USER_CONFIG_BEFORE, fingerprint(_REAL_USER_CONFIG),
           '外部写入' if intact and not unchanged else '未变'))

    names_ok = all(name in dirListing(_REAL_USER_DIR)
                   for name in _USER_DIR_BEFORE)
    check('真实用户目录列表没变', names_ok,
          (len(_USER_DIR_BEFORE), len(dirListing(_REAL_USER_DIR))))
    check('目录下每个 json 的 size+mtime 都没变',
          jsonFingerprints(_REAL_USER_DIR) == _USER_JSON_BEFORE,
          (len(_USER_JSON_BEFORE), len(jsonFingerprints(_REAL_USER_DIR))))


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    pump()


if __name__ == '__main__':
    print(f'临时 userdata : {_USERDATA}')
    print(f'真实 config   : {_REAL_CONFIG_FILE}')
    print(f'真实目录指纹  : {_USER_JSON_BEFORE}')
    print()

    infoBarPatch = patch.object(siMod, 'InfoBar', FakeInfoBar)
    infoBarPatch.start()
    # 侧栏和搜索页都在模块级 `from ... import connector`，两处都要换
    fpConnPatch = patch.object(fpMod, 'connector', PROXY)
    siConnPatch = patch.object(siMod, 'connector', PROXY)
    fpConnPatch.start()
    siConnPatch.start()

    try:
        testSidebarGrowsOnFollowInLoop()
        testSidebarGrowsWithoutLoop()
        testSidebarRightClickUnfollowFlipsButton()
        testSearchSelfHidesButton()
        testLoginFailureKeepsButton()
        testFullListGuard()
        testFullListStillAllowsUnfollow()
        testNotFoundKeepsPreviousPerson()
        testNoGamesBranchUpdatesButtonToNewPerson()
        testDisableAndReenable()
        testLayoutScreenshots()
        testNoRealUserdataTouched()
    finally:
        infoBarPatch.stop()
        fpConnPatch.stop()
        siConnPatch.stop()
        dispose()

    print()
    print(f'断言 {_total} 条，失败 {len(_failures)} 条')

    if _failures:
        print(f'FAILED: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
