# coding:utf-8
"""战绩查询页 · 搜索框那一行的「关注 / 已关注」按钮

关注体系（`app/common/favorites.py` + 右侧 `FavoritePanel` + 生涯页那个按钮）
本来就在，这一版只在搜索框上加了一个入口。这个文件守的是那条入口：

* 没查过人时不该有按钮；查到人之后才出现，文案跟着名单走
* 点一下真的落进 `config.json` 的 `FavoritePlayers`（**去 `favorites.load()`
  里读回来**，不是只看文案 —— 项目有过「mock 掉被检查的那层 = 没测」的教训）
* 自己搜自己不给按钮
* 满 20 人时不许 `toggle()`（`save()` 会把最早那个人静默挤掉）
* 侧栏右键取消关注后，按钮文案要自己变回去
* 文案在「关注 / 已关注」之间切换时，右边那条模式筛选框不许左右位移

不连 LCU、不读写真 userdata（`APPDATA` 在 import 之前就改到临时目录，
模块级 cfg 再换成 FakeCfg）。

运行: python _dev_tests/test_search_follow.py
"""
import asyncio
import os
import sys
import tempfile
from contextlib import contextmanager
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# 用户真实数据目录先留个指纹，收尾时校验一个字节都没动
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


_USER_CONFIG_BEFORE = fingerprint(_REAL_USER_CONFIG)
_USER_DIR_BEFORE = dirListing(_REAL_USER_DIR)

# 必须在任何 app.* 被 import 之前：config.py 在模块级就 qconfig.load 了
# `%APPDATA%\Seraphine\config.json`，晚一步就已经读到真实用户数据了
_USERDATA = tempfile.mkdtemp(prefix='seraphine_search_follow_')
os.environ['APPDATA'] = _USERDATA

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

import app.common.config as configMod  # noqa: E402
# 必须在 installFakeCfg 之前 import：`from .config import cfg` 是在导入那一刻
# 绑定的，晚于替换就会一直拿着真 cfg，于是名单读写全部落到盘上
from app.common import favorites as favoritesMod  # noqa: E402

_REAL_CFG = configMod.cfg
_REAL_CONFIG_FILE = str(_REAL_CFG.file)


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
        # `cfg.set(item, value, True)` 的第三个参数是「立刻存盘」，
        # 这里不存盘，但签名要认得，否则搜索收尾的写历史会 TypeError
        self.data[id(item)] = value


def installFakeCfg():
    """把所有 app.* 模块的模块级 cfg 换成 FakeCfg（config 自己保留真实对象）"""
    fake = FakeCfg(_REAL_CFG)

    for name, mod in list(sys.modules.items()):
        if name.startswith('app.') and name != 'app.common.config':
            if getattr(mod, 'cfg', None) is _REAL_CFG:
                setattr(mod, 'cfg', fake)

    return fake


FAKE_CFG = installFakeCfg()

from app.common.signals import signalBus  # noqa: E402
from app.components import favorite_panel as fpMod  # noqa: E402
from app.common import theme as themeMod  # noqa: E402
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


def pump(times=5):
    for _ in range(times):
        app.processEvents()


# ---------------------------------------------------------------- 假 LCU
class FakeInfoBar:
    """只记录不弹窗：InfoBar 要动画和事件循环，测试里没有意义"""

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
    """只替换 LCU 这一层：召唤师 / 战绩 / 关注侧栏要的段位都喂固定数据"""

    # login=None 表示「未登录」（和「没传这个参数」要分得开）
    DEFAULT_LOGIN = {
        'puuid': 'MY-OWN-PUUID', 'gameName': '我自己', 'tagLine': '8888',
        'displayName': '我自己#8888', 'profileIconId': 1, 'summonerLevel': 300,
    }
    NO_LOGIN = object()

    def __init__(self, login=DEFAULT_LOGIN):
        self.login = None if login is self.NO_LOGIN else login
        self.summoners = {}     # searchLineEdit 里的名字 -> summoner 字典
        self.games = []         # getSummonerGamesByPuuid 返回的原始对局

    async def getCurrentSummoner(self):
        if self.login is None:
            # 未登录时真实实现会抛（ReferenceError / 连接错误）
            raise ReferenceError('未登录')
        return dict(self.login)

    async def getSummonerByName(self, name):
        return dict(self.summoners.get(name) or {'errorCode': 'NOT_FOUND'})

    async def getSummonerByPuuid(self, puuid):
        for info in self.summoners.values():
            if info.get('puuid') == puuid:
                return dict(info)
        return {'errorCode': 'NOT_FOUND'}

    async def getSummonerGamesByPuuid(self, puuid, begIndex=0, endIndex=19):
        return {'games': [dict(game) for game in self.games]}

    async def getRankedStatsByPuuid(self, puuid):
        return None

    async def getChampionIcon(self, championId):
        return ''


async def _fakeResolvePositions(puuid, games):
    return {}


async def _fakeParseGames(rawGames, positions):
    """解析后的平铺游戏（GameTab 要的那几个字段）"""
    return [{'gameId': 9000 + i, 'championIcon': '', 'name': '排位赛 单双排',
             'kills': 5 + i, 'deaths': 2, 'assists': 9, 'shortTime': '11:0%d' % i,
             'remake': False, 'win': True, 'queueId': 420}
            for i in range(len(rawGames))]


async def _fakeLoadGames(self, puuid):
    """后台翻页任务：测试里不需要真的去拉 20-29 局"""
    return None


@contextmanager
def stubbed(fake):
    """换掉 LCU 与「加载下一批对局」的后台任务，其余全走真实代码

    被检查的那一层（`favorites` / `followButton` / `favoritePanel`）一律不打桩。
    """
    with patch.object(siMod, 'connector', fake), \
            patch.object(fpMod, 'connector', fake), \
            patch.object(siMod, 'resolvePositions', _fakeResolvePositions), \
            patch.object(siMod, 'parseGamesDataConcurrently', _fakeParseGames), \
            patch.object(siMod.SearchInterface, '_SearchInterface__loadGames',
                         _fakeLoadGames):
        yield


def resetState():
    """每个用例从「名单空、没弹过窗」开始（FakeCfg 是模块级共享的）"""
    favoritesMod.save([])
    FakeInfoBar.reset()


# ---------------------------------------------------------------- 数据
def summoner(puuid, name, tagLine):
    return {'puuid': puuid, 'gameName': name, 'tagLine': tagLine,
            'displayName': f'{name}#{tagLine}',
            'profileIconId': 1, 'summonerLevel': 210}


def rawGame(i):
    return {'gameId': 7000000 + i, 'queueId': 420}


def favoritesEntries(count):
    return [{'puuid': f'OLD{i}', 'name': f'老人{i}', 'tagLine': f'10{i:02d}',
             'addedAt': 1700000000 + i} for i in range(count)]


# ---------------------------------------------------------------- 造页面
def buildPage(fake=None):
    """真的构造一个战绩查询页；构造时不进事件循环（侧栏走缓存分支）"""
    fake = fake if fake is not None else FakeConnector()
    page = keep(siMod.SearchInterface())
    page.resize(1280, 720)
    page.show()
    pump()
    return page, fake


def runSearch(page, fake, name):
    """真的走一遍 searchAndShowFirstPage"""
    page.searchLineEdit.setText(name)

    with stubbed(fake):
        LOOP.run_until_complete(page.searchAndShowFirstPage())

    pump()


def clickFollow(page):
    """真的点按钮（不是直接调槽函数）"""
    QTest.mouseClick(page.followButton, Qt.LeftButton)
    pump()


def watchSignal():
    """signal.spy 式计数：连一个收集器上去，返回 (计数器, 断开函数)"""
    hits = []
    conn = signalBus.favoritesChanged.connect(lambda: hits.append(1))
    return hits, lambda: signalBus.favoritesChanged.disconnect(conn)


# ============================================================ 1 未搜索：没有按钮
def testHiddenBeforeSearch():
    resetState()
    page, _ = buildPage()

    check('页面构造出来了', isinstance(page, siMod.SearchInterface))
    check('没查过人时关注按钮不可见', not page.followButton.isVisible(),
          page.followButton.isVisible())
    check('按钮宽度固定 76（文案切换不顶动筛选框）',
          page.followButton.minimumWidth() == 76
          and page.followButton.maximumWidth() == 76,
          (page.followButton.minimumWidth(), page.followButton.maximumWidth()))
    check('初始文案是「关注」', page.followButton.text() == '关注',
          page.followButton.text())

    page.close()


# ============================================================ 2 搜索后 / 关注 / 取消
def testFollowAndUnfollow():
    resetState()
    page, fake = buildPage()
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]

    runSearch(page, fake, '念尘词#20001')

    check('搜索成功（puuid 落到页面上）', page.puuid == 'FRIEND-PUUID', page.puuid)
    check('搜索成功后关注按钮可见', page.followButton.isVisible(),
          page.followButton.isVisible())
    check('还没关注时文案是「关注」', page.followButton.text() == '关注',
          page.followButton.text())
    check('还没关注时 tooltip 是「加入我的关注」',
          '加入「我的关注」' in page.followButton.toolTip(),
          page.followButton.toolTip())

    hits, unwatch = watchSignal()

    try:
        clickFollow(page)
    finally:
        unwatch()

    items = favoritesMod.load()
    check('点一下之后 favorites.has(puuid) 为真',
          favoritesMod.has('FRIEND-PUUID'), items)
    check('名单里真的多了一条（从 favorites.load() 读回来）',
          len(items) == 1 and items[0]['puuid'] == 'FRIEND-PUUID', items)
    check('名字取 gameName', items[0]['name'] == '念尘词', items[0]['name'])
    check('tagLine 取 summoner 的 tagLine',
          items[0]['tagLine'] == '20001', items[0]['tagLine'])
    check('按钮文案变成「已关注」', page.followButton.text() == '已关注',
          page.followButton.text())
    check('已关注时 tooltip 变成「点一下取消」',
          '点一下取消' in page.followButton.toolTip(),
          page.followButton.toolTip())
    check('favoritesChanged 恰好发了一次', len(hits) == 1, len(hits))

    # 再点一次 = 取消关注
    hits2, unwatch = watchSignal()

    try:
        clickFollow(page)
    finally:
        unwatch()

    check('再点一次后 favorites.has(puuid) 为假',
          not favoritesMod.has('FRIEND-PUUID'), favoritesMod.load())
    check('名单里没有这个人了', favoritesMod.load() == [], favoritesMod.load())
    check('文案回到「关注」', page.followButton.text() == '关注',
          page.followButton.text())
    check('取消关注也发了一次 favoritesChanged', len(hits2) == 1, len(hits2))
    check('按钮仍然可见（人还在查）', page.followButton.isVisible())

    page.close()


def testFollowButtonKeepsFilterInPlace():
    """文案在「关注 / 已关注」之间切换时，右边的模式筛选框不许位移"""
    resetState()
    page, fake = buildPage()
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]
    runSearch(page, fake, '念尘词#20001')

    before = page.filterComboBox.geometry()
    followBefore = page.followButton.geometry()

    clickFollow(page)

    after = page.filterComboBox.geometry()
    followAfter = page.followButton.geometry()

    check('切到「已关注」后筛选框坐标不变', before == after, (before, after))
    check('按钮自己的位置也不变', followBefore == followAfter,
          (followBefore, followAfter))
    check('按钮宽度切换文案后仍是 76', page.followButton.width() == 76,
          page.followButton.width())
    check('按钮夹在「生涯」和筛选框之间',
          page.careerButton.geometry().x() < page.followButton.geometry().x()
          < page.filterComboBox.geometry().x(),
          (page.careerButton.geometry().x(),
           page.followButton.geometry().x(),
           page.filterComboBox.geometry().x()))

    page.close()


# ============================================================ 3 自己
def testSearchSelfHasNoButton():
    resetState()
    page, fake = buildPage()
    fake.summoners['我自己#8888'] = summoner('MY-OWN-PUUID', '我自己', '8888')
    fake.games = [rawGame(i) for i in range(10)]

    runSearch(page, fake, '我自己#8888')

    check('查的是登录账号本人', page.puuid == 'MY-OWN-PUUID', page.puuid)
    check('搜自己时关注按钮不可见', not page.followButton.isVisible(),
          page.followButton.isVisible())
    check('搜自己也没有往名单里塞东西', favoritesMod.load() == [],
          favoritesMod.load())

    # 换一个人再查，按钮该回来
    fake.summoners['别人#1234'] = summoner('OTHER-PUUID', '别人', '1234')
    runSearch(page, fake, '别人#1234')
    check('再查别人时按钮又出现', page.followButton.isVisible(),
          page.followButton.isVisible())

    page.close()


def testLoginUnknownStillAllowsFollow():
    """取不到登录账号（未登录 / 接口失败）时不当成「自己」

    按 `visible = bool(puuid) and puuid != loginPuuid` 这条判断，loginPuuid 为
    None 时按钮照常显示 —— 宁可多给一个关注入口，也不要因为一次接口失败把人
    全判成「自己」然后永远看不到按钮。异常在 __ensureLoginPuuid 里吞掉。
    """
    resetState()
    fake = FakeConnector(login=None)
    page, fake = buildPage(fake)
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]

    runSearch(page, fake, '念尘词#20001')

    check('取不到登录账号也不影响搜索', page.puuid == 'FRIEND-PUUID', page.puuid)
    check('loginPuuid 保持 None', page._SearchInterface__loginPuuid is None,
          page._SearchInterface__loginPuuid)
    check('此时按钮可见（无法判定「自己」）', page.followButton.isVisible(),
          page.followButton.isVisible())

    page.close()


# ============================================================ 4 满位保护
def testFullGuardDoesNotDropAnyone():
    resetState()

    # 真名单：20 个人，最早的那个排在最后一个
    favoritesMod.save(favoritesEntries(favoritesMod.MAX_COUNT))
    before = favoritesMod.load()
    check(f'名单已满 {favoritesMod.MAX_COUNT} 人',
          len(before) == favoritesMod.MAX_COUNT, len(before))

    page, fake = buildPage()
    fake.summoners['新人#9999'] = summoner('NEWCOMER-PUUID', '新人', '9999')
    fake.games = [rawGame(i) for i in range(10)]
    runSearch(page, fake, '新人#9999')

    toggleCalls = []
    realToggle = favoritesMod.toggle

    def spyToggle(entry):
        toggleCalls.append(dict(entry))
        return realToggle(entry)

    hits, unwatch = watchSignal()

    try:
        with patch.object(favoritesMod, 'toggle', spyToggle):
            clickFollow(page)
    finally:
        unwatch()

    items = favoritesMod.load()

    check('满位时根本没有调 favorites.toggle()', toggleCalls == [], toggleCalls)
    check(f'名单人数还是 {favoritesMod.MAX_COUNT}',
          len(items) == favoritesMod.MAX_COUNT, len(items))
    check('没有一个人被静默挤掉',
          [item['puuid'] for item in items] == [item['puuid'] for item in before],
          [item['puuid'] for item in items])
    check('最早的那个人（列表末位）还在',
          items[-1]['puuid'] == before[-1]['puuid'],
          (items[-1]['puuid'], before[-1]['puuid']))
    check('新人没被塞进名单', not favoritesMod.has('NEWCOMER-PUUID'))
    check('没有发 favoritesChanged（名单没变）', hits == [], len(hits))
    check('弹的是「关注位已满」警告', FakeInfoBar.kinds() == ['warning'],
          FakeInfoBar.records)
    check('警告文案提了 20 人上限',
          '20' in FakeInfoBar.records[0][1].get('title', '')
          + FakeInfoBar.records[0][1].get('content', ''),
          FakeInfoBar.records[0][1])
    check('文案仍是「关注」（确实没关注上）',
          page.followButton.text() == '关注', page.followButton.text())

    # 取消一个之后就能关注了
    favoritesMod.remove(before[-1]['puuid'])
    FakeInfoBar.reset()
    clickFollow(page)

    check('腾出位置后可以正常关注', favoritesMod.has('NEWCOMER-PUUID'),
          favoritesMod.load())
    check(f'关注后仍是 {favoritesMod.MAX_COUNT} 人（没超）',
          len(favoritesMod.load()) == favoritesMod.MAX_COUNT,
          len(favoritesMod.load()))
    check('这次不弹满位警告', FakeInfoBar.records == [], FakeInfoBar.records)

    page.close()


# ============================================================ 5 侧栏反向同步
# 「侧栏右键取消 → 这里的文案回退」不在本文件测。原来那条是手动
# `favorites.remove() + emit()`，验的是「我自己发信号之后按钮变了」，不是
# 「那个右键菜单真能触发」——把 favorite_panel 的订阅整行改成 pass 它也照样绿，
# 是假测试。真实链路（真右键菜单 → `__onRemove` → 信号 → 按钮文案）由
# `_dev_tests/test_follow_sidebar_sync.py::testSidebarRightClickUnfollowFlipsButton`
# 覆盖，这里不再重复一份。


# ============================================================ 6 失败不动按钮 / 断开隐藏
def testNotFoundKeepsButtonState():
    resetState()
    page, fake = buildPage()
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]
    runSearch(page, fake, '念尘词#20001')
    clickFollow(page)
    check('前提：已经关注上，按钮是「已关注」',
          page.followButton.text() == '已关注', page.followButton.text())

    # 查一个不存在的人：页面还留着上一个人的战绩，按钮也该继续反映上一个人
    runSearch(page, fake, '查无此人#0000')

    check('查不到人时弹了 error', 'error' in FakeInfoBar.kinds(),
          FakeInfoBar.kinds())
    check('查不到人时页面仍停在上一个人', page.puuid == 'FRIEND-PUUID',
          page.puuid)
    check('查不到人时按钮不隐藏', page.followButton.isVisible(),
          page.followButton.isVisible())
    check('查不到人时文案仍是上一个人的「已关注」',
          page.followButton.text() == '已关注', page.followButton.text())

    # 断开客户端：整页清空，按钮跟着消失
    page.setEnabled(False)
    pump()
    check('断开客户端后按钮隐藏', not page.followButton.isVisible(),
          page.followButton.isVisible())

    page.close()


def testReconnectDoesNotLightUpButton():
    """P1：断开→重连之后，任何一次 favoritesChanged 都不许把按钮点亮

    只 `setVisible(False)` 而不清 `puuid` 时：重连后页面是空的，但一次全局
    关注变化就会按残留的 puuid 把按钮算成「可见」，指向一个屏幕上已经不存在
    的人（QA 抓到的洞）。
    """
    resetState()
    page, fake = buildPage()
    fake.summoners['念尘词#20001'] = summoner('FRIEND-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]
    runSearch(page, fake, '念尘词#20001')
    check('前提：搜到人时按钮可见', page.followButton.isVisible(),
          page.followButton.isVisible())

    page.setEnabled(False)
    pump()
    check('断开后按钮隐藏', not page.followButton.isVisible(),
          page.followButton.isVisible())
    check('断开后 puuid 被清空（不是只藏按钮）', page.puuid == 0, page.puuid)
    check('断开后缓存的 summoner 也被清空',
          page._SearchInterface__summoner is None,
          page._SearchInterface__summoner)

    page.setEnabled(True)
    pump()
    check('重连后页面是空的、按钮仍隐藏',
          not page.followButton.isVisible(), page.followButton.isVisible())

    signalBus.favoritesChanged.emit()
    pump()
    check('重连后一次 favoritesChanged 也不会点亮按钮（P1）',
          not page.followButton.isVisible(), page.followButton.isVisible())

    # 断开后不留旧人：点「生涯」发出去的是空 puuid（= 看我自己）
    careers = []
    conn = signalBus.toCareerInterface.connect(lambda p: careers.append(p))

    try:
        check('重连后「生涯」仍可点', page.careerButton.isEnabled(),
              page.careerButton.isEnabled())
        QTest.mouseClick(page.careerButton, Qt.LeftButton)
        pump()
    finally:
        signalBus.toCareerInterface.disconnect(conn)

    check('「生涯」发出的是空 puuid（回落到看自己，不是上一个查过的人）',
          careers == [''], careers)

    page.close()


# ============================================================ 7 端到端（不打桩被检查层）
def testEndToEndFollowPersists():
    """整条链路真跑一遍：真 SearchInterface → 真 summoner → 真点击 → load() 读回

    这条里 `favorites` 的 load/save/toggle/has 一个都没打桩，只换了 LCU
    与「加载下一批对局」的后台任务。
    """
    resetState()
    check('开始前名单是空的', favoritesMod.load() == [], favoritesMod.load())

    page, fake = buildPage()
    fake.summoners['念尘词#20001'] = summoner('E2E-PUUID', '念尘词', '20001')
    fake.games = [rawGame(i) for i in range(10)]

    runSearch(page, fake, '念尘词#20001')
    clickFollow(page)

    stored = favoritesMod.load()
    raw = FAKE_CFG.get(_REAL_CFG.favoritePlayers)

    check('落盘后 load() 里有这个人',
          len(stored) == 1 and stored[0]['puuid'] == 'E2E-PUUID', stored)
    check('写下去的确实是 FavoritePlayers 那串 JSON',
          'E2E-PUUID' in (raw or ''), raw)
    check('name / tagLine 都是从 summoner 里取的',
          stored[0]['name'] == '念尘词' and stored[0]['tagLine'] == '20001',
          stored[0])
    check('addedAt 被写上（排序靠它）', stored[0]['addedAt'] > 0,
          stored[0]['addedAt'])
    check('按钮反映的是真实名单', page.followButton.text() == '已关注',
          page.followButton.text())

    # 新建一个页面：状态只能从名单里恢复
    fresh, _ = buildPage(FakeConnector())
    runSearch(fresh, fake, '念尘词#20001')
    check('新页面上这个人已经是「已关注」（名单是唯一真相）',
          fresh.followButton.text() == '已关注', fresh.followButton.text())

    fresh.close()
    page.close()


def testFollowButtonFollowsTheme():
    """换主题时按钮样式要跟着重算 —— 真去换一次调色板看它变不变

    以前这里是对源码做 `'theme.styled(self.followButton' in block` 的字符串
    grep：平时恒绿，真出问题时又和别的断言一起红，等于凑数。行为断言的关键是
    「样式是每次按当前调色板算出来的」，所以直接把 `color()` 换成一个哨兵色，
    跑一次 `theme.refreshStyled()`（切主题走的就是这条路），看按钮的样式串里
    有没有它。用 `setStyleSheet` 写死字面量的写法在这条下面会红。
    """
    resetState()
    page, _ = buildPage()
    original = page.followButton.styleSheet()
    check('按钮有样式（不是空串）', bool(original.strip()), original[:40])

    sentinel = '#123456'

    try:
        with patch.object(siMod, 'color', lambda key: sentinel):
            themeMod.refreshStyled()
        pump()
        themed = page.followButton.styleSheet()
    finally:
        themeMod.refreshStyled()
        pump()

    check('调色板一变，按钮样式跟着重算（走的是 theme.styled）',
          sentinel in themed, themed[:80])
    check('还原调色板后样式回到原样',
          page.followButton.styleSheet() == original,
          page.followButton.styleSheet()[:80])

    page.close()


def testNoRealUserdataTouched():
    """名单读写必须落在 FakeCfg 上，用户 %APPDATA%\\Seraphine 一个字节没动"""
    check('favorites 用的 cfg 是 FakeCfg（不落盘）',
          favoritesMod.cfg is FAKE_CFG, type(favoritesMod.cfg).__name__)
    check('侧栏用的也是同一个 favorites 模块',
          fpMod.favorites is favoritesMod, id(fpMod.favorites))
    check('真实用户 config.json 未被创建/改写',
          fingerprint(_REAL_USER_CONFIG) == _USER_CONFIG_BEFORE,
          (_USER_CONFIG_BEFORE, fingerprint(_REAL_USER_CONFIG)))
    check('真实用户目录里的文件没变（没多出/少掉文件）',
          dirListing(_REAL_USER_DIR) == _USER_DIR_BEFORE,
          (len(_USER_DIR_BEFORE), len(dirListing(_REAL_USER_DIR))))


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    pump()


if __name__ == '__main__':
    print(f'临时 userdata: {_USERDATA}')
    print(f'config 真实路径（不该被写）: {_REAL_CONFIG_FILE}')
    print()

    # InfoBar 全程换掉：它要动画和事件循环，而且我们要记录它弹了什么
    infoBarPatch = patch.object(siMod, 'InfoBar', FakeInfoBar)
    infoBarPatch.start()

    try:
        testHiddenBeforeSearch()
        testFollowAndUnfollow()
        testFollowButtonKeepsFilterInPlace()
        testSearchSelfHasNoButton()
        testLoginUnknownStillAllowsFollow()
        testFullGuardDoesNotDropAnyone()
        testNotFoundKeepsButtonState()
        testReconnectDoesNotLightUpButton()
        testEndToEndFollowPersists()
        testFollowButtonFollowsTheme()
        testNoRealUserdataTouched()
    finally:
        infoBarPatch.stop()
        dispose()

    print()
    print(f'断言 {_total} 条，失败 {len(_failures)} 条')

    if _failures:
        print(f'FAILED: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
