# coding:utf-8
"""总览 [04] 按队列真查 + 深翻页 + 「全部」的模式列

用户原话：「我的战绩里，我切换单双也应该查询近 20 把的单双，灵活同理，
然后在全部里加一个游戏模式展示，单双 灵活 乱斗等」

三块：

1. **切单双 / 灵活 / 乱斗是去查，不是在最近 20 场里做减法**
   旧实现 `[g for g in games if g['queueId'] in queueIds]` 只在生涯页送来
   的那 20 场里筛。实测的复现账号近 20 场是 19 场海克斯大乱斗 + 1 场灵活，
   切「单双」必然是 0 条 —— 这不是「他没打过单双」，是「这 20 场里没有」。
   现在走 `connector.getRecentGamesByQueues()` 按队列单独拉，
   并且带趟号（连点只让最后一趟落地）、按模式缓存（切回来不重拉）、
   三态（加载中 / 拉失败可重试 / 真的没有，且说明翻了多深）。

2. **深翻页**：一页 20 场、凑够 `count` 就停，上限 25 页（500 场）。
   同时修 LCU 兜底：`/lol-match-history/v1/products/lol/{puuid}/matches` 的
   `games` 在本机实测是 **dict**（value 还是 JSON 字符串），旧代码直接遍历
   就是遍历 str 的 key，`AttributeError` 被上层 `except` 吞掉，表现成
   「0 条、日志里什么都没有」。

3. **「全部」每行显示模式**：全部页签队列是混的，一行 2400 大乱斗挨着一行
   420 单双，光看英雄分不出来。其它页签本身已按队列筛过，不显示。
   文案复用 `career_row.QUEUE_SHORT`（必须含 2400 / 2450 = 海克斯大乱斗），
   9px 单行，20px 宽，不能把英雄名挤没、不能撑出横向滚动条。

不连真实客户端、不写用户配置。
运行: python _dev_tests/test_career_queue_deep.py
"""
import asyncio
import json
import os
import sys
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components.career_row import QUEUE_SHORT, queueShort  # noqa: E402
from app.components.game_row import MODE_W, GameRow  # noqa: E402
from app.lol.connector import connector  # noqa: E402
from app.lol.queue_filter import ARAM_FAMILY, expandQueues  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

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


def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------- 造数据
def rawGame(queueId, index, puuid='PUUID-A', championId=103):
    """LCU matchlist 形状的一场（participants[0].stats 那一套）"""
    return {
        'gameId': 1000 + index,
        'gameCreation': 1700000000000 + index,
        'queueId': queueId,
        'participants': [{
            'puuid': puuid,
            'championId': championId,
            'stats': {'kills': 5, 'deaths': 2, 'assists': 7, 'win': True,
                      'gameEndedInEarlySurrender': False},
        }],
    }


def sgpGame(gameId, queueId, puuid='PUUID-A', championId=103):
    """SGP SUMMARY 形状的一场（外面包一层 metadata + json）"""
    return {
        'metadata': {'gameId': gameId},
        'json': {
            'gameId': gameId,
            'queueId': queueId,
            'gameCreation': 1700000000000 + gameId,
            'participants': [
                {'puuid': 'OTHER', 'championId': 1, 'kills': 0,
                 'win': False},
                {'puuid': puuid, 'championId': championId,
                 'kills': 5, 'deaths': 2, 'assists': 7, 'win': True,
                 'gameEndedInEarlySurrender': False, 'teamPosition': 'MIDDLE',
                 'totalMinionsKilled': 180, 'neutralMinionsKilled': 20,
                 'goldEarned': 12000,
                 'totalDamageDealtToChampions': 25000, 'champLevel': 18},
            ],
        },
    }


def parsedGame(queueId, index, win=True, championId=103,
               championName='九尾妖狐'):
    """`parseGameData()` 之后的形状（列表行真正吃的东西）"""
    return {
        'gameId': 1000 + index,
        'queueId': queueId,
        'win': win,
        'remake': False,
        'kills': 5, 'deaths': 2, 'assists': 7,
        'damage': 20000, 'score': 6.0,
        'championId': championId, 'championName': championName,
        'championIcon': '',
        'position': 'MIDDLE', 'name': '单双排', 'map': '召唤师峡谷',
        'duration': '30:00', 'durationSec': 1800,
        'time': '11-28 20:00', 'shortTime': '20:00',
        'timeStamp': 1700000000000,
        'spell1Icon': '', 'spell2Icon': '', 'itemIcons': [],
        'runeIcon': '', 'champLevel': 18, 'cs': 200, 'gold': 12000,
    }


class QuietPatchLoader(QThread):
    """公告线程的替身：测试里不许联网，也不许真开线程去拉 lo.qq.com"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


FAKE_NOTES = {'version': '26.23', 'date': '2026-11-18', 'url': '',
              'fetchedAt': 0, 'stale': False, 'items': []}


# ---------------------------------------------------------------- 1. 深翻页
def testDeepPaging():
    """前 2 页都没有 420，第 3 页有 20 场 → 拿满 20 场、只翻 3 页、命中即停"""
    pages = [
        [sgpGame(i, 2400) for i in range(20)],       # 第 1 页：全海克斯大乱斗
        [sgpGame(100 + i, 440) for i in range(20)],  # 第 2 页：全灵活
        [sgpGame(200 + i, 420) for i in range(20)],  # 第 3 页：全单双
        [sgpGame(300 + i, 420) for i in range(20)],  # 第 4 页：不该被翻到
    ]
    calls = []

    async def fakeSGP(puuid, beg, end):
        calls.append((beg, end))
        page = beg // 20
        return {'games': pages[page] if page < len(pages) else []}

    connector.inTencent = True
    connector.sgpToken = 'FAKE-TOKEN'

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', fakeSGP):
        stats = {}
        got = _run(connector.getRecentGamesByQueues(
            'PUUID-A', (420,), 20, stats=stats))

    check('深翻页凑满 20 场单双', len(got) == 20, len(got))
    check('拿到的是单双队列', all(g.get('queueId') == 420 for g in got))
    check('命中即停：只请求了 3 页', len(calls) == 3, calls)
    check('stats 记录翻页数 3 / 扫描 60 场',
          stats.get('pages') == 3 and stats.get('scanned') == 60, stats)
    check('SGP 的扁平 participant 被转成 LCU 形状',
          got[0]['participants'][0]['stats']['kills'] == 5,
          got[0]['participants'][0]['stats'].get('kills'))

    # 上限就是 25 页：一直查不到也不能无休止翻下去
    check('深翻页上限 25 页（500 场）',
          connector.MAX_QUEUE_SCAN_PAGES == 25, connector.MAX_QUEUE_SCAN_PAGES)

    # 复现账号的真实分布：单双只占一成多，凑 20 场要翻十来页
    # （旧上限 6 页 = 120 场，正是「切单双永远凑不满」的原因）
    mixed = []

    async def thinPages(puuid, beg, end):
        page = beg // 20
        mixed.append(page)
        # 每页 20 场里只有 2 场单双，其余是海克斯大乱斗 / 灵活
        # gameId 从 1 起：0 在真实数据里表示「还没写完」，会被去重逻辑丢掉
        return {'games': [sgpGame(page * 100 + 1 + i, 420) for i in range(2)]
                + [sgpGame(page * 100 + 50 + i, 2400) for i in range(18)]}

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', thinPages):
        stats3 = {}
        got = _run(connector.getRecentGamesByQueues(
            'PUUID-A', (420,), 20, stats=stats3))

    check('稀薄分布（每页 2 场单双）也能凑满 20 场', len(got) == 20, len(got))
    check('翻到第 10 页才凑够（旧上限 6 页做不到）',
          stats3.get('pages') == 10, stats3)
    check('扫描 200 场', stats3.get('scanned') == 200, stats3)

    forever = []

    async def neverFound(puuid, beg, end):
        forever.append(beg)
        return {'games': [sgpGame(beg + i, 2400) for i in range(20)]}

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', neverFound):
        stats2 = {}
        none = _run(connector.getRecentGamesByQueues(
            'PUUID-A', (420,), 20, stats=stats2))

    check('一直查不到时按上限收工', len(forever) == 25, len(forever))
    check('一直查不到时返回空表、不抛', none == [], none)
    check('一直查不到时扫描 500 场', stats2.get('scanned') == 500, stats2)

    # 某页空 → 收工返回已经拿到的，不要把整块清空
    async def shortHistory(puuid, beg, end):
        page = beg // 20

        if page == 0:
            return {'games': [sgpGame(i, 2400) for i in range(20)]}

        if page == 1:
            return {'games': [sgpGame(500, 420)]}

        return {'games': []}

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', shortHistory):
        got = _run(connector.getRecentGamesByQueues('PUUID-A', (420,), 20))

    check('某页空时返回已拿到的 1 场', len(got) == 1, len(got))

    # 某页抛异常 → 同上，不往外抛
    async def boom(puuid, beg, end):
        if beg == 0:
            return {'games': [sgpGame(600, 420)]}

        raise RuntimeError('SGP 401')

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', boom):
        got = _run(connector.getRecentGamesByQueues('PUUID-A', (420,), 20))

    check('某页抛异常时不往外抛，返回已拿到的', len(got) == 1, len(got))

    # 空队列集合直接返回，不发请求
    called = []

    async def shouldNotRun(puuid, beg, end):
        called.append(beg)
        return {'games': []}

    with patch.object(connector, 'getSummonerGamesByPuuidViaSGP', shouldNotRun):
        check('队列集合为空时直接返回空', _run(
            connector.getRecentGamesByQueues('PUUID-A', (), 20)) == [])


# ---------------------------------------------------------------- 2. 兜底形状
def testFallbackShapes():
    """LCU 兜底：`games` 是 list / dict / 元素为 JSON 字符串，三种都要能筛

    本机实测 `/lol-match-history/v1/products/lol/{puuid}/matches` 返回
    `{"games": {"0": "{...}", "1": "{...}"}}`，旧代码在这儿 `AttributeError`，
    被上层 `except` 吞掉，用户看到的就是「0 条、没有日志」。
    """
    games = [rawGame(420, i) for i in range(3)] + \
            [rawGame(440, i + 10) for i in range(2)]

    connector.inTencent = False

    shapes = {
        'list[dict]': games,
        'dict（本机实测）': {str(i): json.dumps(g) for i, g in enumerate(games)},
        'list[json 字符串]': [json.dumps(g) for g in games],
        'dict 里再包一层 games': {'games': games},
        'list 里混脏数据': games + [None, 42, '{坏掉的'],
    }

    for name, payload in shapes.items():
        async def fakeLcu(puuid, beg, end, _payload=payload):
            return _payload

        with patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
            stats = {}
            got = _run(connector.getRecentGamesByQueues(
                'PUUID-A', (420,), 20, stats=stats))

        check(f'兜底形状 {name}：筛出 3 场单双', len(got) == 3, len(got))
        check(f'兜底形状 {name}：只留 420',
              all(g.get('queueId') == 420 for g in got))

    for name, payload in (('None', None), ('空 dict', {}),
                          ('整数', 123), ('空 list', [])):
        async def fakeLcu(puuid, beg, end, _payload=payload):
            return _payload

        with patch.object(connector, 'getSummonerGamesByPuuid', fakeLcu):
            got = _run(connector.getRecentGamesByQueues('PUUID-A', (420,), 20))

        check(f'兜底形状 {name}：返回空表不抛', got == [], got)


# ---------------------------------------------------------------- 3. 模式文案
def testModeLabels():
    cases = ((420, '单双'), (440, '灵活'), (2400, '乱斗'), (2450, '乱斗'),
             (450, '乱斗'), (430, '匹配'), (400, '匹配'), (490, '快速'),
             (720, '斗魂'), (1900, '无限'),
             # 「自定义」三个字在 20px 的模式列里放不下（9px 等宽下 3 字 27px
             # 会被裁），压成两字
             (0, '自定'),
             (9999, '其他'))

    for queueId, expected in cases:
        got = queueShort(queueId)
        check(f'{queueId} -> {expected}', got == expected, got)

    check('字符串队列号也认', queueShort('420') == '单双', queueShort('420'))
    check('None 退到「其他」', queueShort(None) == '其他', queueShort(None))
    check('坏值退到「其他」', queueShort('abc') == '其他', queueShort('abc'))
    check('缩写最多两个字（20px 列放得下）',
          all(len(text) <= 2 for text in QUEUE_SHORT.values()),
          {k: v for k, v in QUEUE_SHORT.items() if len(v) > 2})
    check('海克斯大乱斗 2400 / 2450 都在缩写表里',
          2400 in QUEUE_SHORT and 2450 in QUEUE_SHORT, sorted(QUEUE_SHORT))
    check('ARAM_FAMILY 整族都有缩写',
          set(ARAM_FAMILY) <= set(QUEUE_SHORT), sorted(ARAM_FAMILY))

    # 队列集合扩展：乱斗要把同图队列带上，单双不能被污染
    aram = expandQueues((450,))
    check('乱斗页签含 2400 / 2450',
          2400 in aram and 2450 in aram, aram)
    check('单双页签不受影响', expandQueues((420,)) == (420,),
          expandQueues((420,)))
    check('None 透传（「全部」不按队列查）', expandQueues(None) == (),
          expandQueues(None))


# ---------------------------------------------------------------- 4. 行组件
def testGameRowMode():
    game2400 = parsedGame(2400, 1, championId=200, championName='海兽祭司')

    plain = keep(GameRow(game2400, 'full'))
    plain.resize(330, 38)
    plain.show()
    app.processEvents()
    check('默认不显示模式列', plain.modeLabelText() == ''
          and not plain._GameRow__mode.isVisible(), plain.modeLabelText())

    row = keep(GameRow(game2400, 'full', showMode=True))
    row.resize(330, 38)
    row.show()
    app.processEvents()
    check('showMode=True 时显示「乱斗」', row.modeLabelText() == '乱斗',
          row.modeLabelText())
    check('模式列 9px（这套界面的最小字号）',
          'font-size: 9px' in row._GameRow__mode.styleSheet(),
          row._GameRow__mode.styleSheet())
    check('模式列单行不换行', row._GameRow__mode.wordWrap() is False)
    check(f'模式列宽 {MODE_W}px（不超过 22）', MODE_W <= 22, MODE_W)

    row.setCompact(True)
    app.processEvents()
    check('窄屏优先保留模式列', row._GameRow__mode.isVisible())
    check('窄屏先藏补刀 / 时长',
          not row._GameRow__stat.isVisible()
          and not row._GameRow__duration.isVisible())

    # 认不出的队列也要有字，不能空着一列
    odd = keep(GameRow(parsedGame(9999, 2), 'full', showMode=True))
    odd.show()
    app.processEvents()
    check('认不出的队列显示「其他」', odd.modeLabelText() == '其他',
          odd.modeLabelText())

    plain.close()
    row.close()
    odd.close()


# ---------------------------------------------------------------- 5. 总览 [04]
def buildView():
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view = OverviewInterface()
        view.resize(1280, 860)
        view.show()
        app.processEvents()

    return keep(view)


ALL_GAMES = (
    [parsedGame(2400, i, championId=200, championName='海兽祭司')
     for i in range(6)] +
    [parsedGame(420, i + 10, championId=103, championName='九尾妖狐')
     for i in range(4)]
)


def feed(view):
    with mock.patch('app.common.favorites.load', return_value=[]):
        view.updateInfo({
            'name': '测试', 'tagLine': '0001', 'puuid': 'PUUID-A',
            'games': {'games': ALL_GAMES},
            'champions': [{'championId': 200, 'name': '海兽祭司', 'icon': '',
                           'wins': 5, 'losses': 1, 'total': 6}],
            'rankTable': [],
        })

    app.processEvents()


def testOverviewAllTab():
    view = buildView()
    feed(view)

    rows = view._OverviewInterface__recordRows
    check('[04] 全部页签渲染出行', len(rows) >= 4, len(rows))
    check('全部页签每行都带模式标签',
          all(r.modeLabelText() for r in rows),
          [r.modeLabelText() for r in rows])
    check('海克斯大乱斗（2400）显示「乱斗」',
          rows[0].modeLabelText() == '乱斗', rows[0].modeLabelText())
    check('单双（420）显示「单双」',
          rows[-1].modeLabelText() == '单双', rows[-1].modeLabelText())
    check('表头也显示「模式」列',
          view._OverviewInterface__colHeaders['模式'].isVisible())

    # 行宽不能溢出：不能出横向滚动条，也不能把英雄名挤没
    bar = view.horizontalScrollBar().maximum()
    check('1280 窗口下不出横向滚动条', bar == 0, bar)

    row = rows[0]
    name = row._GameRow__name
    check('英雄名没被挤成省略号 / 截断',
          name.width() >= name.sizeHint().width(),
          (name.width(), name.sizeHint().width()))
    # 这条是真正防溢出的：行的最小宽度（各列固定宽 + 英雄名全宽的总和）
    # 必须小于拿到的宽度，否则布局会把面板撑宽、挤出横向滚动条
    check('行最小宽度不超过实际宽度（加模式列也没撑破）',
          row.minimumSizeHint().width() <= row.width(),
          (row.minimumSizeHint().width(), row.width()))
    check('整行宽度不超过列表区宽度',
          row.width() <= view._OverviewInterface__recordsBox.geometry().width()
          or row.width() <= view._OverviewInterface__recordsPanel.width(),
          (row.width(), view._OverviewInterface__recordsPanel.width()))
    check('模式列 + KDA + 结果都还在行内',
          row._GameRow__mode.geometry().right() < row._GameRow__kda.geometry().left()
          and row._GameRow__result.geometry().right() <= row.width(),
          (row._GameRow__mode.geometry(), row._GameRow__result.geometry(),
           row.width()))

    # 「全部」的常用英雄来自生涯页，口径就是那 N 场
    check('[05] 全部：近 N 场 = 全部场次',
          view._OverviewInterface__champCount.text() == f'近 {len(ALL_GAMES)} 场',
          view._OverviewInterface__champCount.text())

    # 最小窗口（1280 + 导航展开，视口约 1089）也要放得下：
    # 那时会进 compact（补刀 / 时长先藏），模式列必须还在
    view.resize(1089, 826)
    app.processEvents()
    view._OverviewInterface__fitRecordRows()
    app.processEvents()

    rows = view._OverviewInterface__recordRows
    check('窄窗口下仍有行', len(rows) > 0, len(rows))
    check('窄窗口不出横向滚动条',
          view.horizontalScrollBar().maximum() == 0,
          view.horizontalScrollBar().maximum())
    check('窄窗口下模式列还留着（compact 优先保留它）',
          all(r.modeLabelText() for r in rows),
          [r.modeLabelText() for r in rows])
    check('窄窗口藏起补刀 / 时长',
          not rows[0]._GameRow__stat.isVisible()
          and not rows[0]._GameRow__duration.isVisible())
    name = rows[0]._GameRow__name
    check('窄窗口下英雄名仍然完整',
          name.width() >= name.sizeHint().width(),
          (name.width(), name.sizeHint().width()))
    check('窄窗口下行的最小宽度也放得下',
          rows[0].minimumSizeHint().width() <= rows[0].width(),
          (rows[0].minimumSizeHint().width(), rows[0].width()))

    view.close()


async def scenarioModes(view):
    """切「单双」→ 走 connector 按队列查，不是本地过滤"""
    calls = []

    async def fakeFetch(puuid, queueIds, count, stats=None):
        calls.append((puuid, tuple(queueIds), count))

        if stats is not None:
            stats['pages'] = 3
            stats['scanned'] = 60

        return [rawGame(420, i) for i in range(count)]

    async def fakeParse(rawGames, puuid=''):
        return [parsedGame(420, i, championId=103, championName='九尾妖狐')
                for i in range(len(rawGames))]

    with patch.object(connector, 'getRecentGamesByQueues', fakeFetch), \
            mock.patch.object(OV, 'parseGameRows', fakeParse), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view._OverviewInterface__onModeChanged(1)
        app.processEvents()

        check('切到单双立刻进 loading 态（不留上一个模式的行）',
              view._OverviewInterface__modeLoading is True
              and view._OverviewInterface__recordRows == [],
              view._OverviewInterface__modeLoading)

        for _ in range(6):
            await asyncio.sleep(0.01)

        app.processEvents()

        check('去拉的是单双队列', calls and calls[0][1] == (420,), calls)
        check('拉的条数 = cfg.careerGamesNumber（20）',
              calls and calls[0][2] == 20, calls)
        check('拿到 20 场单双', len(view._OverviewInterface__records) == 20,
              len(view._OverviewInterface__records))
        check('拉完退出 loading 态',
              view._OverviewInterface__modeLoading is False)
        check('列表里画出行',
              len(view._OverviewInterface__recordRows) > 0,
              len(view._OverviewInterface__recordRows))
        check('单双页签不显示模式标签',
              all(r.modeLabelText() == ''
                  for r in view._OverviewInterface__recordRows),
              [r.modeLabelText() for r in view._OverviewInterface__recordRows])
        check('单双页签也不显示表头的「模式」列',
              not view._OverviewInterface__colHeaders['模式'].isVisible())
        check('[05] 跟着切到单双口径（近 20 场）',
              view._OverviewInterface__champCount.text() == '近 20 场',
              view._OverviewInterface__champCount.text())
        check('[05] 英雄列表也换成单双的',
              [c.get('championId') for c in
               view._OverviewInterface__champions] == [103],
              view._OverviewInterface__champions)

        # 切回「全部」：恢复生涯页那份，不能是刚才那 20 场单双
        view._OverviewInterface__onModeChanged(0)
        app.processEvents()
        check('切回全部用生涯页那份（10 场）',
              len(view._OverviewInterface__records) == len(ALL_GAMES),
              len(view._OverviewInterface__records))
        check('全部页签又显示模式标签',
              all(r.modeLabelText() for r in
                  view._OverviewInterface__recordRows))
        check('全部页签常用英雄也还原',
              view._OverviewInterface__champCount.text()
              == f'近 {len(ALL_GAMES)} 场',
              view._OverviewInterface__champCount.text())

        # 切回单双命中缓存，不再请求
        calls.clear()
        view._OverviewInterface__onModeChanged(1)
        app.processEvents()
        check('切回单双命中缓存，不再请求', calls == [], calls)
        check('缓存命中后仍是 20 场',
              len(view._OverviewInterface__records) == 20,
              len(view._OverviewInterface__records))

        # 空结果：要说明「翻了多深」，不能只说「没有」
        async def emptyFetch(puuid, queueIds, count, stats=None):
            if stats is not None:
                stats['pages'] = 12
                stats['scanned'] = 240

            return []

        with patch.object(connector, 'getRecentGamesByQueues', emptyFetch):
            view._OverviewInterface__onModeChanged(2)
            app.processEvents()

            for _ in range(6):
                await asyncio.sleep(0.01)

            app.processEvents()

        box = view._OverviewInterface__recordsBox
        texts = []
        for i in range(box.count()):
            widget = box.itemAt(i).widget()

            if widget is not None:
                texts += [label.text() for label in widget.findChildren(OV.QLabel)]

        check('空态说明扫描深度（最近 240 场里没有灵活对局）',
              any('最近 240 场里没有灵活' in t for t in texts), texts)
        check('空态不是「这个模式下还没有对局记录」那种笼统说法',
              not any('这个模式下还没有对局记录' in t for t in texts), texts)

        # 拉失败：ErrorState + 重试，和「确实没打过」分开
        async def boomFetch(puuid, queueIds, count, stats=None):
            raise RuntimeError('LCU offline')

        # 先清缓存，否则会命中刚才那 20 场，根本走不到请求
        view._OverviewInterface__modeCache.clear()

        with patch.object(connector, 'getRecentGamesByQueues', boomFetch):
            view._OverviewInterface__onModeChanged(1)
            app.processEvents()

            for _ in range(6):
                await asyncio.sleep(0.01)

            app.processEvents()

        check('拉失败时记下错误', bool(view._OverviewInterface__modeError),
              view._OverviewInterface__modeError)

        texts = []
        box = view._OverviewInterface__recordsBox
        for i in range(box.count()):
            widget = box.itemAt(i).widget()

            if widget is not None:
                texts += [label.text() for label in widget.findChildren(OV.QLabel)]

        check('拉失败显示「没加载出来」而不是「没有对局」',
              any('没加载出来' in t for t in texts)
              and not any('没有单双对局' in t for t in texts), texts)

        # 重试成功
        with patch.object(connector, 'getRecentGamesByQueues', fakeFetch):
            view._OverviewInterface__retryMode()
            app.processEvents()

            for _ in range(6):
                await asyncio.sleep(0.01)

            app.processEvents()

        check('重试后错误清空', not view._OverviewInterface__modeError,
              view._OverviewInterface__modeError)
        check('重试后拿到 20 场',
              len(view._OverviewInterface__records) == 20,
              len(view._OverviewInterface__records))


async def scenarioIdentitySwitch(view):
    """换人：[04] 不许挂着上一个人的行

    `updateInfo` 之前把 refresh 同时当成 keepRows 传下去，换人瞬间
    loading=False、上一个人的 20 行还在屏上；新请求再失败（`if self.__records:
    error=''`）就把错误也吞了 → 上一个人的战绩永久停在新名字下，无错误、
    无重试入口。现在「换人」和「同一个人定时刷新」分开。
    """
    async def fakeFetch(puuid, queueIds, count, stats=None):
        if stats is not None:
            stats['pages'] = 1
            stats['scanned'] = count

        return [rawGame(420, i) for i in range(count)]

    async def fakeParse(rawGames, puuid=''):
        return [parsedGame(420, i, championId=103, championName='九尾妖狐')
                for i in range(len(rawGames))]

    with patch.object(connector, 'getRecentGamesByQueues', fakeFetch), \
            mock.patch.object(OV, 'parseGameRows', fakeParse), \
            mock.patch('app.common.favorites.load', return_value=[]):
        view._OverviewInterface__onModeChanged(1)

        for _ in range(6):
            await asyncio.sleep(0.01)

        app.processEvents()

        check('换人前：单双拿到 20 场',
              len(view._OverviewInterface__records) == 20,
              len(view._OverviewInterface__records))

        # 换人 + 新请求失败：最坏组合
        async def boomFetch(puuid, queueIds, count, stats=None):
            raise RuntimeError('offline')

        with patch.object(connector, 'getRecentGamesByQueues', boomFetch):
            with mock.patch('app.common.favorites.load', return_value=[]):
                view.updateInfo({
                    'name': '别人', 'tagLine': '0002', 'puuid': 'PUUID-B',
                    'games': {'games': [parsedGame(440, 99)]},
                    'champions': [], 'rankTable': [],
                })

            app.processEvents()

            check('换人瞬间就清掉上一个人的行',
                  view._OverviewInterface__records == [],
                  len(view._OverviewInterface__records))
            check('换人瞬间进 loading（不是留着旧行假装刷新完）',
                  view._OverviewInterface__modeLoading is True)
            check('换人后按模式的缓存清空',
                  view._OverviewInterface__modeCache == {},
                  view._OverviewInterface__modeCache)

            for _ in range(6):
                await asyncio.sleep(0.01)

            app.processEvents()

        check('新请求失败时有错误可看（没被「保留旧行」吞掉）',
              bool(view._OverviewInterface__modeError),
              view._OverviewInterface__modeError)

        box = view._OverviewInterface__recordsBox
        texts = []

        for i in range(box.count()):
            widget = box.itemAt(i).widget()

            if widget is not None:
                texts += [label.text() for label in widget.findChildren(OV.QLabel)]

        check('换人失败显示错误态（含重试入口）',
              any('没加载出来' in t for t in texts), texts)
        check('不会有上一个人的 20 行留在屏上',
              not any('九尾妖狐' in t for t in texts), texts[:6])


def testOverviewIdentitySwitch():
    view = buildView()
    feed(view)

    loop = asyncio.new_event_loop()

    try:
        loop.run_until_complete(scenarioIdentitySwitch(view))
    finally:
        loop.close()

    view.close()


def testOverviewModeTabs():
    view = buildView()
    feed(view)

    # 乱斗页签的队列集合必须是整族，不能只写 450
    view._OverviewInterface__mode = 3
    ids = view._OverviewInterface__modeQueueIds()
    check('乱斗页签查 2400 / 2450 / 450',
          {450, 2400, 2450} <= set(ids), ids)

    view._OverviewInterface__mode = 1
    check('单双页签只查 420',
          tuple(view._OverviewInterface__modeQueueIds()) == (420,),
          view._OverviewInterface__modeQueueIds())

    view._OverviewInterface__mode = 0
    check('全部页签不按队列查',
          view._OverviewInterface__modeQueueIds() is None)

    loop = asyncio.new_event_loop()

    try:
        loop.run_until_complete(scenarioModes(view))
    finally:
        loop.close()

    # 断开连接：按模式的缓存 / 加载态 / 错误一起清，别留着上一条连接的单双战绩
    view.setClientOnline(False)
    app.processEvents()
    check('断开后清掉按模式的缓存',
          view._OverviewInterface__modeCache == {},
          view._OverviewInterface__modeCache)
    check('断开后不再处于加载态',
          view._OverviewInterface__modeLoading is False)
    check('断开后清掉错误文案',
          view._OverviewInterface__modeError == '',
          view._OverviewInterface__modeError)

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
    testDeepPaging()
    testFallbackShapes()
    testModeLabels()
    testGameRowMode()
    testOverviewAllTab()
    testOverviewIdentitySwitch()
    testOverviewModeTabs()

    dispose()

    print()

    if _failures:
        print(f'FAILED {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('ALL PASS')
    sys.exit(0)
