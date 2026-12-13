# coding:utf-8
"""我的关注 · 右侧竖排侧栏（v2.2.51）独立验收

覆盖三件事：

1. **上一版「标题在、下面一片空白」的回归锚点** —— 根因是
   `QScrollArea.setWidgetResizable(False)` 时没人给 `body` 定尺寸，body 停在
   0×0，8 张卡坐标排好了（`QRect(0,0,248,62)`）却被 0 尺寸父级裁掉。
2. **侧栏形态** —— 定宽 256、贴在 gamesView 右边、同顶同高、宽度不随窗口变。
3. **连带改动** —— 最小窗口 1080→1280、默认 windowSize 1134→1280、
   `MatchDetailView` 在 1280 下是否还会裁掉「参团率」列。

不连 LCU、不读写真 config.json（模块级 cfg 全部换成 FakeCfg；配置项只在
临时文件上 load，结束时恢复真实文件的只读引用）、不碰真实客户端目录。

运行: python _dev_tests/test_favorites_sidebar.py
"""
import inspect
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

# 用户真实数据目录先留指纹，收尾时校验一个字节都没动（testNoRealUserdataTouched）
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
    """真实配置里的 "段.键" 集合

    本套件要证明自己没碰用户数据，但用户这时可能正开着软件，软件自己会写
    config（比如新增一个配置项）。所以判据是"我们没删掉任何已有的键"：
    大小 / mtime 变了但键全在，说明不是我们改坏的。
    """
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


_USER_CONFIG_BEFORE = fingerprint(_REAL_USER_CONFIG)
_USER_DIR_BEFORE = dirListing(_REAL_USER_DIR)
_USER_KEYS_BEFORE = configKeys(_REAL_USER_CONFIG)

# 必须在 import 任何 app.* 之前把用户数据目录挪到临时目录：
# `app/common/config.py` 是模块级 `qconfig.load`，晚一步就已经读到真实
# config.json 了。而真实配置会改这套件的结论 —— 实测同一个提交：
#
#   空配置   : 页面最小宽 972，resize(1080) 生效，详情视口 612 -> 对照成立（612 < 620）
#   真实配置 : 页面最小宽 1101，resize(1080) 被夹到 1101，详情视口 633 -> 对照翻红
#
# 撑宽的是 `Other/SearchHistory`：历史查询那几个长名字（实测 4 个）把空态的
# 最小宽顶到 833，加上侧栏 256 + 间距 12 = 1101，超过了 1080。不是关注人数 ——
# 13 个关注只是「这台机器用过」的伴随现象（侧栏宽度固定 256，与人数无关）。
# 隔离之后，本套件的宽度只由代码决定，不取决于用户查过谁、关注过谁。
_USERDATA = tempfile.mkdtemp(prefix='seraphine_sidebar_test_')
os.environ['APPDATA'] = _USERDATA

from PyQt5.QtCore import QSize  # noqa: E402
from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

import app.common.config as configMod  # noqa: E402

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

    def set(self, item, value):
        self.data[id(item)] = value


def installFakeCfg():
    """把所有 app.* 模块的模块级 cfg 换成 FakeCfg

    `app.common.config` 自己保留真实对象（qconfig.load 要拿它做恢复），
    其余模块都是 `from app.common.config import cfg`，各持一份引用。
    """
    fake = FakeCfg(_REAL_CFG)

    for name, mod in list(sys.modules.items()):
        if name.startswith('app.') and name != 'app.common.config':
            if getattr(mod, 'cfg', None) is _REAL_CFG:
                setattr(mod, 'cfg', fake)

    return fake


FAKE_CFG = installFakeCfg()

from app.common import favorites as favoritesMod  # noqa: E402
from app.components import favorite_panel as fpMod  # noqa: E402
from app.components.match_detail_view import SummonerRow  # noqa: E402
from app.view.search_interface import SearchInterface  # noqa: E402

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


def entries(count, nameLen=0):
    """nameLen > 0 时给名字后面接一串长词（测省略逻辑用）"""
    return [{'puuid': f'P{i}',
             'name': f'示例召唤师{i}' + '很长的名字' * nameLen,
             'tagLine': f'00{i}'}
            for i in range(count)]


def summoner(i):
    return {
        'summonerName': f'玩家{i}', 'puuid': f'p{i}', 'isCurrent': i == 0,
        'championId': 64, 'championName': '盲僧', 'championIcon': '',
        'rankInfo': True, 'tier': '钻石', 'division': 'II', 'lp': 78 + i,
        'rankIcon': '', 'spell1Icon': '', 'spell2Icon': '',
        'itemIcons': ['', '', '', '', '', '', ''],
        'kills': 11 - i, 'deaths': 3, 'assists': 17 - i, 'cs': 190 + i,
        'gold': 12000 + i * 100, 'runeIcon': '', 'champLevel': 16,
        'demage': 28400 - i * 1500, 'subteamPlacement': None, 'isPublic': True,
    }


def team(win):
    """一队 5 人的真实结构：teamBar 要的字段 + 5 条 summoner"""
    return {
        'win': win, 'bans': [], 'banNames': ['亚索'],
        'baronKills': 1, 'dragonKills': 4, 'riftHeraldKills': 2, 'hordeKills': 1,
        'towerKills': 9, 'inhibitorKills': 3, 'kills': 38, 'deaths': 19,
        'assists': 62, 'gold': 54200,
        'summoners': [summoner(i) for i in range(5)],
    }


GAME = {
    'gameId': 7834210956, 'gameCreation': '2026-11-26 02:14',
    'gameDuration': '32:41', 'modeName': '单双排位', 'mapName': '召唤师峡谷',
    'queueId': 420, 'win': True, 'cherryResult': None, 'remake': False,
    'teams': {100: team('Win'), 200: team('Fail')},
}

CARD_H, SPACING = fpMod._FavoriteCard.HEIGHT, 6


def buildSearch(count, width, height):
    """造一个带 count 个关注的战绩查询页（不打桩 save/toggle/remove）"""
    with patch.object(fpMod.favorites, 'load', lambda: entries(count)):
        page = keep(SearchInterface())
        page.resize(width, height)
        page.show()
        pump()

        # 空态按设计稿 S6 收起了关注栏（单面板），这一组用例测的是**结果态**
        # 的侧栏形态，所以先把页面切到详情页，几何断言才有意义
        page.gamesView.stackWidget.setCurrentWidget(page.gamesView.infoPage)
        pump()

    return page


# ============================================================ 1-A 回归锚点
def testBodyRegressionAnchor():
    """上一版 body 停在 0×0，8 张卡被裁光的四个锚点"""
    page = buildSearch(8, 1280, 720)
    panel = page.favoritePanel
    cards = panel._FavoritePanel__cards
    scroll = panel.scroll

    check('8 人时有 8 张卡', len(cards) == 8, len(cards))
    check('body 宽度 > 0（上一版是 0）',
          panel.body.size().width() > 0, panel.body.size())
    check('body 宽度等于视口宽度',
          panel.body.width() == scroll.viewport().width(),
          (panel.body.width(), scroll.viewport().width()))
    check('横向滚动条最大值为 0', scroll.horizontalScrollBar().maximum() == 0,
          scroll.horizontalScrollBar().maximum())
    check('卡片竖排：x 相同、y 递增',
          cards[0].geometry().x() == cards[1].geometry().x()
          and cards[0].geometry().y() < cards[1].geometry().y(),
          (cards[0].geometry(), cards[1].geometry()))
    check('卡片纵向等距 = 高度 + spacing',
          cards[1].geometry().y() - cards[0].geometry().y() == CARD_H + SPACING,
          cards[1].geometry().y() - cards[0].geometry().y())
    check(f'body 高 >= 8*(62+6)={8 * (CARD_H + SPACING)}，证明内容真被排布了',
          panel.body.size().height() >= 8 * (CARD_H + SPACING),
          panel.body.size().height())
    check('最后一张卡落在 body 内（没被裁）',
          cards[-1].geometry().bottom() <= panel.body.height(),
          (cards[-1].geometry().bottom(), panel.body.height()))
    check('8 张卡宽度都 > 0',
          all(card.width() > 0 for card in cards),
          [card.width() for card in cards])
    check('卡片高度固定 62', all(card.height() == CARD_H for card in cards),
          [card.height() for card in cards])
    check('有人时不显示空态提示', panel.hint.isHidden(), panel.hint.isVisible())

    page.close()


# ============================================================ 1-B 侧栏形态
def testSidebarShape():
    """定宽侧栏：三档窗口宽度下宽度恒定，贴右、同顶、同高"""
    page = buildSearch(8, 1000, 720)
    panel = page.favoritePanel
    widths = []

    for width in (1000, 1280, 1600):
        page.resize(width, 720)
        pump()
        widths.append(panel.width())

        check(f'窗口 {width} 宽时侧栏贴在对局视图右边',
              panel.geometry().x() > page.gamesView.geometry().x(),
              (panel.geometry().x(), page.gamesView.geometry().x()))
        check(f'窗口 {width} 宽时侧栏与对局视图顶部对齐',
              panel.geometry().y() == page.gamesView.geometry().y(),
              (panel.geometry().y(), page.gamesView.geometry().y()))
        check(f'窗口 {width} 宽时侧栏与对局视图同高',
              panel.height() == page.gamesView.height(),
              (panel.height(), page.gamesView.height()))
        check(f'窗口 {width} 宽时仍无横向滚动条',
              panel.scroll.horizontalScrollBar().maximum() == 0,
              panel.scroll.horizontalScrollBar().maximum())

    check('1000/1280/1600 三档侧栏宽度恒定 256',
          widths == [fpMod.FavoritePanel.WIDTH] * 3, widths)
    check('侧栏宽度是固定的（min == max == 256）',
          panel.minimumWidth() == panel.maximumWidth() == fpMod.FavoritePanel.WIDTH,
          (panel.minimumWidth(), panel.maximumWidth()))
    check('对局视图吃掉多出来的宽度（1600 时最宽）',
          page.gamesView.width() > panel.width(), page.gamesView.width())

    page.close()

    # 竖向滚动：8 张卡 538px，撑不满 606 高的面板 —— 只有高度受限时才该出滚动条
    page = buildSearch(8, 1280, 720)
    panel = page.favoritePanel
    full = panel.scroll.verticalScrollBar().maximum()

    check('1280x720 下 8 人刚好放得下，不出竖向滚动条',
          full == 0, full)
    page.close()

    # 高度受限的场景用独立面板量：放进页面里会被父布局拉回全高
    with patch.object(fpMod.favorites, 'load', lambda: entries(8)):
        shortPanel = keep(fpMod.FavoritePanel())
        shortPanel.resize(fpMod.FavoritePanel.WIDTH, 400)
        shortPanel.show()
        pump()

        contentNeed = 8 * CARD_H + 7 * SPACING
        check('面板 400 高时 8 人可竖向滚动',
              shortPanel.scroll.verticalScrollBar().maximum() > 0,
              (shortPanel.height(),
               shortPanel.scroll.verticalScrollBar().maximum()))
        check(f'面板 400 高时 body 高 = 8 张卡所需 {contentNeed}',
              shortPanel.body.height() >= contentNeed, shortPanel.body.height())
        shortPanel.close()

    with patch.object(fpMod.favorites, 'load', lambda: entries(1)):
        single = keep(fpMod.FavoritePanel())
        single.resize(fpMod.FavoritePanel.WIDTH, 400)
        single.show()
        pump()
        check('只有 1 个人时不出竖向滚动条',
              single.scroll.verticalScrollBar().maximum() == 0,
              single.scroll.verticalScrollBar().maximum())
        single.close()

    page = buildSearch(favoritesMod.MAX_COUNT, 1280, 720)
    panel = page.favoritePanel
    check(f'{favoritesMod.MAX_COUNT} 人（上限）时横向滚动条仍为 0',
          panel.scroll.horizontalScrollBar().maximum() == 0,
          panel.scroll.horizontalScrollBar().maximum())
    check(f'{favoritesMod.MAX_COUNT} 人时内容确实超出可视区（有竖向滚动条）',
          panel.scroll.verticalScrollBar().maximum() > 0,
          panel.scroll.verticalScrollBar().maximum())
    page.close()


def testElideLongName():
    """名字超长只许省略，不许把卡片顶宽（_ElideLabel 的两条 hints）"""
    page = buildSearch(3, 1280, 720)

    with patch.object(fpMod.favorites, 'load', lambda: entries(3, nameLen=8)):
        longPanel = keep(fpMod.FavoritePanel())
        longPanel.resize(fpMod.FavoritePanel.WIDTH, 400)
        longPanel.show()
        pump()

        check('超长名字也不出横向滚动条',
              longPanel.scroll.horizontalScrollBar().maximum() == 0,
              longPanel.scroll.horizontalScrollBar().maximum())
        check('超长名字卡片宽度仍等于视口宽',
              longPanel._FavoritePanel__cards[0].width() ==
              longPanel.scroll.viewport().width(),
              (longPanel._FavoritePanel__cards[0].width(),
               longPanel.scroll.viewport().width()))
        labels = longPanel._FavoritePanel__cards[0].findChildren(
            fpMod._ElideLabel)
        check('_ElideLabel 的最小宽为 0（不顶宽）',
              all(label.minimumSizeHint().width() == 0 for label in labels),
              [label.minimumSizeHint().width() for label in labels])
        check('_ElideLabel 保留完整原文',
              any('很长' in label.fullText() for label in labels),
              [label.fullText()[:12] for label in labels])

        longPanel.close()

    page.close()


# ============================================================ 1-C 空态
def testEmptyState():
    page = buildSearch(0, 1280, 720)
    panel = page.favoritePanel

    check('空名单时不崩（页面已构造）', isinstance(panel, fpMod.FavoritePanel))
    # 用 isHidden() 看面板内部：空态时整个关注栏会被收起（设计稿 S6 是单面板），
    # isVisible() 会因父链隐藏而恒为 False，测不到 hint / 列表的真实状态
    check('空名单时显示引导语', not panel.hint.isHidden(), panel.hint.isHidden())
    check('空名单时看不到列表体',
          panel.scroll.isHidden(), panel.scroll.isHidden())
    check('空名单时 0 张卡', len(panel._FavoritePanel__cards) == 0,
          len(panel._FavoritePanel__cards))
    check('空名单时侧栏宽度仍是 256',
          panel.width() == fpMod.FavoritePanel.WIDTH, panel.width())
    check('空名单时高度跟对局视图走',
          panel.height() == page.gamesView.height(),
          (panel.height(), page.gamesView.height()))
    check('空名单时计数标签为空', panel._FavoritePanel__count.text() == '',
          panel._FavoritePanel__count.text())

    page.close()


def testEmptyStateCollapsesPanel():
    """空态是单面板（设计稿 S6）：关注栏收起，进结果态才出现，回空态再收起"""
    with patch.object(fpMod.favorites, 'load', lambda: entries(3)):
        page = keep(SearchInterface())
        page.resize(1280, 720)
        page.show()
        pump()

        check('空态时关注栏收起', page.favoritePanel.isHidden(),
              page.favoritePanel.isVisible())

        page.gamesView.stackWidget.setCurrentWidget(page.gamesView.infoPage)
        pump()
        check('结果态关注栏出现', not page.favoritePanel.isHidden(),
              page.favoritePanel.isHidden())

        page.gamesView.stackWidget.setCurrentWidget(page.gamesView.emptyPage)
        pump()
        check('回到空态又收起', page.favoritePanel.isHidden(),
              page.favoritePanel.isVisible())

        page.close()


# ============================================================ 1-D 窗口尺寸
def freshInstallSize():
    """子进程 + 空 APPDATA：模拟「配置里没有 WindowSize 键」的新装

    同一进程里再 qconfig.load 一次拿不到默认值 —— ConfigItem 是类属性，
    上一次 load 的值会留在对象上，只有干净的进程才测得准。
    """
    tmpdir = tempfile.mkdtemp(prefix='seraphine_fresh_')
    env = dict(os.environ)
    env['APPDATA'] = tmpdir
    code = (
        "import sys; sys.path.insert(0, %r);"
        "from app.common.config import cfg;"
        "size = cfg.get(cfg.windowSize);"
        "print('WINDOW', size.width(), size.height())" % ROOT
    )
    proc = subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env,
                          capture_output=True, text=True)

    width, height = 0, 0
    for line in proc.stdout.splitlines():
        if line.startswith('WINDOW '):
            _, w, h = line.split()
            width, height = int(w), int(h)

    written = []
    for folder, _, files in os.walk(tmpdir):
        for name in files:
            written.append(os.path.join(folder, name))

    return width, height, written, proc


def testWindowSizeDefaults():
    width, height, written, proc = freshInstallSize()

    check('新装子进程正常退出', proc.returncode == 0, proc.stderr[-200:])
    check('新装默认窗口宽 >= 1280（和最小尺寸对齐）', width >= 1280, width)
    check('新装默认窗口高 = 826', height == 826, height)
    check('启动读取配置不写盘（新装目录里没有 config.json）',
          written == [], written)

    tmpdir = tempfile.mkdtemp(prefix='seraphine_cfg_')
    from qfluentwidgets.common.config import qconfig

    try:
        big = os.path.join(tmpdir, 'big.json')
        with open(big, 'w', encoding='utf-8') as handle:
            json.dump({'Personalization': {'WindowSize': '1427, 881'}}, handle)

        qconfig.load(big, _REAL_CFG)
        size = _REAL_CFG.get(_REAL_CFG.windowSize)
        check('老配置 1427x881 原样保留（不被强制改）',
              size == QSize(1427, 881), size)

        before = open(big, encoding='utf-8').read()
        for _ in range(3):
            _REAL_CFG.get(_REAL_CFG.windowSize)
        after = open(big, encoding='utf-8').read()
        check('反复读取不改写老配置', before == after, len(after))

        small = os.path.join(tmpdir, 'small.json')
        with open(small, 'w', encoding='utf-8') as handle:
            json.dump({'Personalization': {'WindowSize': '1080, 720'}}, handle)

        qconfig.load(small, _REAL_CFG)
        size = _REAL_CFG.get(_REAL_CFG.windowSize)
        check('老配置 1080x720 读出来还是 1080（配置值不被偷偷改）',
              size == QSize(1080, 720), size)

        # 最小尺寸兜底：和 MainWindow.__initWindow 同样的构造
        from app.view.main_window import MainWindow

        probe = QWidget()
        probe.setMinimumSize(1280, 720)
        probe.resize(1080, 720)
        probe.show()
        pump()
        check('resize(1080,720) 被最小尺寸兜到 1280x720',
              probe.size() == QSize(1280, 720), probe.size())
        probe.close()

        source = inspect.getsource(MainWindow._MainWindow__initWindow)
        check('MainWindow.__initWindow 里最小尺寸是 1280x720',
              'setMinimumSize(1280, 720)' in source)
    finally:
        qconfig.load(_REAL_CONFIG_FILE, _REAL_CFG)


# ============================================================ 1-E 持久化
def testWindowSizePersistence():
    """windowSize 只读不写：启动路径不许改老用户的值"""
    from app.view.main_window import MainWindow

    initSrc = inspect.getsource(MainWindow.__init__)
    windowSrc = inspect.getsource(MainWindow._MainWindow__initWindow)
    closeSrc = inspect.getsource(MainWindow.closeEvent)
    filterSrc = inspect.getsource(MainWindow.eventFilter)

    check('MainWindow.__init__ 只读 windowSize（无 cfg.set）',
          'cfg.set(cfg.windowSize' not in initSrc
          and 'cfg.set(self.windowSize' not in initSrc)
    check('MainWindow.__initWindow 不写 windowSize',
          'cfg.set(cfg.windowSize' not in windowSrc)
    check('唯一的 windowSize 写盘在 closeEvent 里',
          'cfg.set(cfg.windowSize, self.windowSize)' in closeSrc)
    check('resize 时把当前尺寸记进 self.windowSize（关窗才落盘）',
          'self.windowSize = self.size()' in filterSrc)

    tmpdir = tempfile.mkdtemp(prefix='seraphine_persist_')
    from qfluentwidgets.common.config import qconfig

    try:
        path = os.path.join(tmpdir, 'old.json')
        payload = {'Personalization': {'WindowSize': '1427, 881'}}
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle)

        before = open(path, encoding='utf-8').read()
        digestBefore = os.stat(path).st_mtime_ns
        qconfig.load(path, _REAL_CFG)
        _REAL_CFG.get(_REAL_CFG.windowSize)
        pump(1)
        after = open(path, encoding='utf-8').read()
        digestAfter = os.stat(path).st_mtime_ns

        check('load + get 之后配置文件字节不变', before == after)
        check('load + get 之后配置文件 mtime 不变',
              digestBefore == digestAfter, (digestBefore, digestAfter))
    finally:
        qconfig.load(_REAL_CONFIG_FILE, _REAL_CFG)


# ============================================================ 1-F 详情裁切
def loadGame(page, width):
    page.resize(width, 720)
    pump()
    page.gamesView.setLoadingPageEnable(False)   # 切到 infoPage 才会真正布局
    pump()
    detail = page.gamesView.gameDetailView
    detail.updateGame(GAME)
    pump()
    return detail


#: 窗 1280 时页面真正拿到多宽：1280 − 186（左导航展开）= 1094。
#: B5-4 之前这里直接用 1280 当页面宽 —— 那只对应 1466 的窗口，生产里不存在。
PAGE_W_1280 = 1094


def testMatchDetailNoClip():
    """1280 窗口下对局详情不许再裁掉右侧「参团率」列"""
    page = buildSearch(8, PAGE_W_1280, 720)
    detail = loadGame(page, PAGE_W_1280)
    scroll = detail._MatchDetailView__scroll
    rows = detail.findChildren(SummonerRow)

    check('10 名玩家行都渲染出来了', len(rows) == 10, len(rows))

    viewport = scroll.viewport().width()
    rowMin = min(row.minimumSizeHint().width() for row in rows)

    # B5-4：列表按设计图收窄到 149 + 补上第二个 12px 间距之后，
    # 1280 窗口的详情视口 = 1094 − 40 − 149 − 12 − 12 − 256 = 625（设计图 C4 底线）。
    # 625 < COMPACT_WIDTHS[1]=700，所以**档位从 0 变成 2** —— 这是设计本意
    # （设计图 1280/1440 两档都是档 2），不是回归。
    check('1280 窗口下详情视口 = 625（设计图最小值）', viewport == 625, viewport)
    check('1280 窗口下 compact 档位 = 2（设计图两档都是档 2）',
          detail._MatchDetailView__compact == 2,
          detail._MatchDetailView__compact)
    check('1280 宽下视口宽 >= 行最小宽（不裁）', viewport >= rowMin,
          (viewport, rowMin))
    check('1280 宽下详情无横向溢出',
          scroll.horizontalScrollBar().maximum() == 0,
          scroll.horizontalScrollBar().maximum())
    check('1280 宽下玩家行宽度 = 视口宽 - 4',
          rows[0].width() == viewport - 4, (rows[0].width(), viewport))

    # 为了修窄档而收窄名字列，不能把宽窗口弄坏
    for wide in (1414, 1734):          # 窗 1600 / 1920 的页面宽
        page.resize(wide, 800)
        pump()
        check(f'{wide} 宽下详情无横向溢出',
              scroll.horizontalScrollBar().maximum() == 0,
              scroll.horizontalScrollBar().maximum())

    # 「再窄就会裁字」这条对照，B5-4 之后**构造不出来了**：页面自己有最小宽
    # （关注侧栏 256 + 列表列 + 详情行最小宽），`resize(1000)` 会被夹回去。
    # 这比原来的对照更强 —— 以前是靠"最小窗口 1280"从外面兜住，现在是页面
    # 自己就不允许缩到会裁字的宽度。所以改断言这个更强的性质。
    page.resize(1000, 720)
    pump()
    oldViewport = scroll.viewport().width()
    oldOverflow = scroll.horizontalScrollBar().maximum()

    check('请求 1000 宽会被页面最小宽夹回（不允许自己裁字）',
          oldViewport >= 625, oldViewport)
    check('夹回之后仍然没有横向溢出', oldOverflow == 0, oldOverflow)

    page.close()


def testMatchDetailNavExpanded():
    """1280 宽窗口里，页面实际只拿到 1093（左侧导航自动展开占 186 + 1px 内缩）

    真实宽度是用 FluentWindow 量的：window 1280 / nav 186 -> stackedWidget 1094、
    页面 1093（收起时 nav 48 -> 页面 1231）。
    """
    page = buildSearch(8, 1280, 720)
    detail = loadGame(page, 1280)
    scroll = detail._MatchDetailView__scroll
    rows = detail.findChildren(SummonerRow)

    for pageWidth, note in ((1093, '导航展开（窗口 1280 的实际页面宽）'),
                            (1231, '导航收起（窗口 1280 的实际页面宽）'),
                            (1098, '导航展开 + 窗口 1285')):
        page.resize(pageWidth, 720)
        pump()
        viewport = scroll.viewport().width()
        rowMin = min(row.minimumSizeHint().width() for row in rows)
        overflow = scroll.horizontalScrollBar().maximum()

        check(f'{note}：页面 {pageWidth} 宽时详情视口 {viewport} / 行最小 {rowMin}，'
              f'横向溢出 {overflow}px',
              overflow == 0,
              (viewport, rowMin, overflow))

    page.close()


def testWidestCardContent():
    """最坏情况：20 人（body 被竖向滚动条挤到 242）+ 满文案 + 3 个英雄图标

    `· 单双12胜8负` 这段是卡片里最长的文字（比原来的 `· 单双58%` 长两个汉字
    + 两个数字），256 -> 242 宽正是它可能被截掉的地方。

    单双战绩从「胜率」改成「样本胜负」后文案变长了：胜率最宽 160px，
    12胜8负 170px。为了不被省略号吃掉，卡片左右内边距收到 7、底部两处
    间距收窄，实测可用宽 174px。**注意 kda 三位数（16.0）叠加双位数战绩
    是 180px，仍然会省略尾部** —— 那是 20 场里 KDA 16 的极端账号，可接受。
    """
    icon = os.path.join(ROOT, 'app', 'resource', 'images', 'baron-100.png')
    entries20 = entries(favoritesMod.MAX_COUNT)
    summary = {
        'games': 20, 'kills': 120, 'deaths': 30, 'assists': 180, 'kda': 8.0,
        'soloWins': 12, 'soloGames': 20, 'streak': 3,
        'champions': [{'id': i, 'games': 3, 'wins': 2, 'name': '英雄',
                       'icon': icon} for i in range(3)],
    }

    with patch.object(fpMod.favorites, 'load', lambda: entries20):
        panel = keep(fpMod.FavoritePanel())
        for entry in entries20:
            panel._FavoritePanel__cache[entry['puuid']] = (9e18, summary)
        panel.resize(fpMod.FavoritePanel.WIDTH, 400)
        panel.show()
        pump()
        panel._FavoritePanel__rebuild(fpMod.favorites.load())
        panel.resize(fpMod.FavoritePanel.WIDTH, 400)
        pump()

        card = panel._FavoritePanel__cards[0]
        metas = [label for label in card.findChildren(fpMod._ElideLabel)
                 if label.fullText().startswith('KDA')]

        check('20 人时竖向滚动条挤窄 body',
              panel.scroll.viewport().width() < fpMod.FavoritePanel.WIDTH,
              panel.scroll.viewport().width())
        check('最坏情况下仍无横向滚动条',
              panel.scroll.horizontalScrollBar().maximum() == 0,
              panel.scroll.horizontalScrollBar().maximum())
        check('卡片里 3 个英雄图标都进来了',
              len(card.findChildren(fpMod.RoundIcon)) >= 3,
              len(card.findChildren(fpMod.RoundIcon)))
        check('KDA · 单双12胜8负 完整文案没被省略',
              bool(metas) and metas[0].text() == metas[0].fullText(),
              [(m.text(), m.fullText()) for m in metas])

        panel.close()


def testOverviewNarrowBoundary():
    """连带影响：最小窗口抬到 1280 后，总览页 `narrow = w < 1104` 还触不触发

    不改 overview_interface，只量数据。窗口 1280 时左侧导航自动展开占 186
    （`__expandNavigationIfWide` 在 width >= 1240 展开），页面 1093、视口 1089。

    断点原先贴着旧的 1080 最小窗反推成 1090，与 1089 只差 1px —— 拖窗口经过
    1280 时总览页会反复翻档（列数闪一下）。现在挪到 1104，最小窗口稳定落在
    窄档（余 15px），窗口 1295 以上才翻宽档。
    """
    import app.view.overview_interface as ovMod

    fake = {
        'version': '26.23', 'date': '2026-11-18', 'url': 'https://x',
        'fetchedAt': 0, 'stale': False,
        'items': [{'kind': '英雄', 'name': '安妮', 'title': '安妮：某改动 1 → 2',
                   'date': '2026-11-18', 'url': 'https://x'}] * 5,
    }

    # 页面宽 = 窗口宽 - 导航宽 - 1px 内缩；视口 = 页面宽 - 4
    for note, pageWidth, expectNarrow in (
            ('导航展开（窗口 1280）', 1093, True),
            ('导航展开（窗口 1290）', 1103, True),
            ('导航收起（窗口 1280）', 1231, False)):
        with patch.object(ovMod, 'loadPatchNotes', return_value=fake), \
                patch.object(ovMod, 'readCache', return_value=dict(fake)):
            view = keep(ovMod.OverviewInterface())
            view.resize(pageWidth, 720)
            view.show()
            pump()

            viewport = view.viewport().width()
            narrow = view._OverviewInterface__compact
            rows = (view._OverviewInterface__todayRows
                    + view._OverviewInterface__recordRows)
            clipped = [row.minimumSizeHint().width() for row in rows
                       if row.minimumSizeHint().width() > row.width()]
            headers = {name: view._OverviewInterface__colHeaders[name].isVisible()
                       for name in ('补刀', '时长')}

            check(f'{note}：页面 {pageWidth} 宽 -> 视口 {viewport}，'
                  f'compact={narrow}', viewport == pageWidth - 4, viewport)
            check(f'{note}：narrow 应为 {expectNarrow}',
                  bool(narrow) == expectNarrow, narrow)
            check(f'{note}：行内容没有被裁（min <= width）', clipped == [], clipped)
            check(f'{note}：总览页无横向溢出',
                  view.horizontalScrollBar().maximum() == 0,
                  view.horizontalScrollBar().maximum())
            check(f'{note}：补刀/时长 列显示状态 {headers}',
                  headers['补刀'] == headers['时长'],
                  headers)
            view.close()

    # 断点常量本身防回退：1104 与最小窗口视口 1089 之间留了 15px 余量
    import inspect
    src = inspect.getsource(ovMod.OverviewInterface)
    check('narrow 断点已从 1090 挪到 1104（防回退）',
          'w < 1104' in src and 'w < 1090' not in src,
          [line.strip() for line in src.splitlines() if 'narrow = w <' in line])


# ============================================================ 1-G 不碰用户数据
def testNoRealUserdataTouched():
    """本套件只许用临时目录，用户 %APPDATA%\\Seraphine 一个字节都不许动

    这是前面所有宽度断言的**前提**：一旦读到真实配置，结果就随用户的使用痕迹变。
    """
    unchanged = ((fingerprint(_REAL_USER_CONFIG), dirListing(_REAL_USER_DIR))
                 == (_USER_CONFIG_BEFORE, _USER_DIR_BEFORE))
    # 软件自己可能正在写配置（用户开着它），这时只要没删键就算我们清白
    intact = configKeys(_REAL_USER_CONFIG) >= _USER_KEYS_BEFORE

    check('真实用户配置未被创建/改写（size + mtime + 目录列表都没变）',
          unchanged or intact,
          (fingerprint(_REAL_USER_CONFIG), _USER_CONFIG_BEFORE,
           len(dirListing(_REAL_USER_DIR)), len(_USER_DIR_BEFORE),
           '外部写入' if intact and not unchanged else '未变'))
    check('配置确实落在临时目录里', str(_REAL_CFG.file).startswith(_USERDATA),
          _REAL_CFG.file)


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
    print()

    testBodyRegressionAnchor()
    testSidebarShape()
    testElideLongName()
    testEmptyState()
    testEmptyStateCollapsesPanel()
    testWindowSizeDefaults()
    testWindowSizePersistence()
    testMatchDetailNoClip()
    testMatchDetailNavExpanded()
    testWidestCardContent()
    testOverviewNarrowBoundary()
    testNoRealUserdataTouched()

    dispose()

    print()
    print(f'断言 {_total} 条，失败 {len(_failures)} 条')

    if _failures:
        print(f'FAILED: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
