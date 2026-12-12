# coding:utf-8
"""对局信息页「按队列过滤战绩」的回归

覆盖：
  - `resolveQueueIds` 五种模式 + 边界（本局队列认不出 / 自定义没配）
  - `filterGames` 同时认 LCU（顶层 queueId）和 SGP（包在 json 里）两种结构
  - 空态文案（「最近无 X 记录」里的 X）
  - 页面下拉：默认跟随本局、切换写配置、本局队列名回填
  - 卡片在过滤后为空时显示「最近无 X 记录 · 看全部」，且点击会请求切回全部
  - 跑完 config.json 不受影响（本文件把 APPDATA 切到临时目录）

运行: python _dev_tests/test_queue_filter.py
"""
import os
import sys
import tempfile

# 必须在 import app.* 之前切 APPDATA：config.py 的 LOCAL_PATH 是 import
# 时求值的。这个文件会调 cfg.set（验证切换写配置），不隔离就会把一堆
# 默认配置项写进用户真实的 config.json
_TMP_APPDATA = os.path.join(tempfile.gettempdir(), 'mmo_qf_test_appdata')
os.makedirs(os.path.join(_TMP_APPDATA, 'Seraphine'), exist_ok=True)
os.environ['APPDATA'] = _TMP_APPDATA

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme, setThemeColor  # noqa: E402

setTheme(Theme.DARK, save=False)
from app.common.design_tokens import color  # noqa: E402
setThemeColor(color('accent'), save=False)

from app.common import skin  # noqa: E402

skin.install()

from app.common.config import cfg  # noqa: E402
from app.lol.queue_filter import (ARAM_FAMILY, MODE_ALL, MODE_AUTO,  # noqa: E402
                                  MODE_ARAM, MODE_CUSTOM, MODE_RANKED,
                                  emptyHint, filterGames, gameQueueId,
                                  modeLabel, normalizeMode, queueLabel,
                                  resolveQueueIds)
from app.view.game_info_interface import GameInfoInterface  # noqa: E402

FAILURES = []


def check(name, cond, detail=''):
    if cond:
        print(f'  ok   {name}')
    else:
        print(f'  FAIL {name} {detail}')
        FAILURES.append(name)


# ---------------------------------------------------------------- 1. 队列规则

print('resolveQueueIds：跟随本局')
check('本局单双 → 只看单双', resolveQueueIds(420, MODE_AUTO) == {420},
      resolveQueueIds(420, MODE_AUTO))
check('本局灵活 → 只看灵活', resolveQueueIds(440, MODE_AUTO) == {440})
check('本局大乱斗 → 带上同族',
      resolveQueueIds(450, MODE_AUTO) == set(ARAM_FAMILY),
      resolveQueueIds(450, MODE_AUTO))
check('本局乱斗变体（2400）也认同一族',
      resolveQueueIds(2400, MODE_AUTO) == set(ARAM_FAMILY))
check('本局队列认不出（0）→ 不过滤',
      resolveQueueIds(0, MODE_AUTO) is None)
check('本局队列认不出（None）→ 不过滤',
      resolveQueueIds(None, MODE_AUTO) is None)

print('resolveQueueIds：其它模式')
check('全部 → 不过滤', resolveQueueIds(420, MODE_ALL) is None)
check('只看排位 = 单双 + 灵活', resolveQueueIds(450, MODE_RANKED) == {420, 440},
      resolveQueueIds(450, MODE_RANKED))
check('只看大乱斗 = 同族', resolveQueueIds(420, MODE_ARAM) == set(ARAM_FAMILY))
check('自定义没配 → 不过滤（不能变成空集合）',
      resolveQueueIds(420, MODE_CUSTOM) is None)

# 自定义配了才生效
_originalQueueFilter = cfg.get(cfg.queueFilter)
cfg.set(cfg.queueFilter, {**(_originalQueueFilter or {}), '420': [420, 440]})

check('自定义配了 → 按配置走',
      resolveQueueIds(420, MODE_CUSTOM) == {420, 440},
      resolveQueueIds(420, MODE_CUSTOM))
check('自定义：别的本局队列没配 → 不过滤',
      resolveQueueIds(430, MODE_CUSTOM) is None)
cfg.set(cfg.queueFilter, _originalQueueFilter)

print('normalizeMode / modeLabel / queueLabel')
check('认不出的模式回 auto', normalizeMode('乱写') == MODE_AUTO)
check('大小写归一', normalizeMode('RANKED') == MODE_RANKED)
check('模式文案', modeLabel(MODE_RANKED) == '只看排位', modeLabel(MODE_RANKED))
check('队列名：420', queueLabel(420) == '单双排', queueLabel(420))
check('队列名：乱斗变体', queueLabel(2450) == '大乱斗')
check('队列名：认不出返回空串', queueLabel(99999) == '')

print('空态文案')
check('排位 → 排位', emptyHint(MODE_RANKED, 420) == '排位')
check('乱斗 → 大乱斗', emptyHint(MODE_ARAM, 420) == '大乱斗')
check('跟随本局 → 用本局队列名', emptyHint(MODE_AUTO, 420) == '单双排',
      emptyHint(MODE_AUTO, 420))

# ---------------------------------------------------------------- 2. 过滤

print('filterGames：两种数据源结构')
lcu = [{'queueId': 420, 'gameId': 1}, {'queueId': 450, 'gameId': 2}]
sgp = [{'json': {'queueId': 420}, 'gameId': 3},
       {'json': {'queueId': 450}, 'gameId': 4}]

check('LCU 结构取到 queueId', gameQueueId(lcu[0]) == 420)
check('SGP 结构取到 queueId', gameQueueId(sgp[0]) == 420)
check('LCU 过滤只剩排位', [g['gameId'] for g in filterGames(lcu, {420})] == [1])
check('SGP 过滤只剩排位', [g['gameId'] for g in filterGames(sgp, {420})] == [3])
check('不过滤（None）原样返回', filterGames(lcu, None) == lcu)
check('空集合 → 过滤成空', filterGames(lcu, set()) == [])

# ---------------------------------------------------------------- 3. 页面下拉

print('页面：下拉默认值与选项')
page = GameInfoInterface()

cfg.set(cfg.gameInfoQueueFilter, MODE_AUTO)
page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_AUTO))

check('下拉有 5 个模式',
      [page.filterCombo.itemData(i) for i in range(page.filterCombo.count())]
      == [MODE_AUTO, MODE_ALL, MODE_RANKED, MODE_ARAM, MODE_CUSTOM],
      [page.filterCombo.itemData(i) for i in range(page.filterCombo.count())])
check('默认选中跟随本局',
      page.filterCombo.currentData() == MODE_AUTO,
      page.filterCombo.currentData())
check('未拿到本局队列时「跟随本局」不带后缀',
      '·' not in page.filterCombo.itemText(0), page.filterCombo.itemText(0))

print('页面：切换模式写配置')


def summoner(sid, name, games=None, gamesTotal=None):
    games = games or []

    return {
        'summonerId': sid, 'name': name, 'tagLine': '', 'puuid': f'p-{name}',
        'icon': '', 'championId': 1, 'selectedPosition': 'TOP',
        'kda': [0, 0, 0], 'summary': {}, 'gamesInfo': games,
        # 过滤前的场次：None 表示和 games 一样（没被筛过）
        'gamesTotal': len(games) if gamesTotal is None else gamesTotal,
        'rankInfo': {}, 'isPublic': True, 'isAnonymous': False,
    }


def info(items, queueId=420):
    return {
        'summoners': items,
        'champions': {s['summonerId']: s['championId'] for s in items},
        'order': [s['summonerId'] for s in items],
        'isAram': False,
        'queueId': queueId,
    }


page.updateAllySummoners(info([summoner(i, n) for i, n in
                               zip(range(1, 6), 'ABCDE')], queueId=420))

check('本局队列回填到页面', page.queueId == 420, page.queueId)
check('「跟随本局」补上队列名',
      '单双排' in page.filterCombo.itemText(0), page.filterCombo.itemText(0))

page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_RANKED))

check('切换后写进配置',
      cfg.get(cfg.gameInfoQueueFilter) == MODE_RANKED,
      cfg.get(cfg.gameInfoQueueFilter))
check('filterHint 给出人话', page.filterHint() == '排位', page.filterHint())

# 全部模式下不该提示「最近无 X 记录」
page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_ALL))
check('全部模式 filterHint 为空', page.filterHint() == '', page.filterHint())

# 本局队列认不出时，跟随本局也不该提示（没在过滤）
page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_AUTO))
page.queueId = 0
check('本局队列认不出时不提示', page.filterHint() == '', page.filterHint())
page.queueId = 420

# ---------------------------------------------------------------- 4. 卡片空态

print('卡片：过滤后为空 → 「最近无 X 记录 · 看全部」')
page.clear()
# gamesTotal=15：本来有战绩，被筛选筛空了 —— 这才是要提示的场景
page.updateAllySummoners(info([summoner(i, n, gamesTotal=15) for i, n in
                               zip(range(1, 6), 'FGHIJ')], queueId=420))

card = page.blueBoard.cards[0]
text = card.gamesSummaryLabel.text()

check('卡片上没有「近5场 —」，而是筛掉的说明',
      '最近无' in text and '记录' in text and '看全部' in text, text)
check('带提示时是可点光标',
      card.gamesSummaryLabel.cursor().shape() == Qt.PointingHandCursor)

print('卡片：点「看全部」请求切回全部')


def noop():
    return None


page.reloadRequester = noop
page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_RANKED))

card = page.blueBoard.cards[0]
fired = []
card.filterCleared.connect(lambda: fired.append(1))

QTest.mouseClick(card.gamesSummaryLabel, Qt.LeftButton,
                 pos=card.gamesSummaryLabel.rect().center())

check('点击发出 filterCleared', fired == [1], fired)
check('页面切回全部', page.filterCombo.currentData() == MODE_ALL,
      page.filterCombo.currentData())
check('配置也写成全部', cfg.get(cfg.gameInfoQueueFilter) == MODE_ALL)

print('卡片：真的没战绩（没筛选）时仍是「近5场 —」')
page.updateAllySummoners(info([summoner(i, n) for i, n in
                               zip(range(1, 6), 'KLMNO')], queueId=420))
card = page.blueBoard.cards[0]
text = card.gamesSummaryLabel.text()

check('不筛选时写「近5场 —」', '近5场' in text and '看全部' not in text, text)
check('不带提示时恢复普通光标',
      card.gamesSummaryLabel.cursor().shape() == Qt.ArrowCursor)

print('卡片：本来就没战绩（不是筛出来的）→ 不提示')
page.clear()
page.filterCombo.setCurrentIndex(page.filterCombo.findData(MODE_RANKED))

page.updateEnemySummoners(info(
    [summoner(i, f'敌{i}', [], gamesTotal=0) for i in range(1, 6)],
    queueId=420))

card = page.redBoard.cards[0]
text = card.gamesSummaryLabel.text()

check('敌方没战绩时不写「看全部」', '看全部' not in text, text)
check('也不写「最近无 X 记录」', '最近无' not in text, text)
check('普通光标', card.gamesSummaryLabel.cursor().shape() == Qt.ArrowCursor)

print('卡片：有战绩但全被筛掉 → 仍要提示')
page.clear()
page.updateAllySummoners(info(
    [summoner(i, f'筛{i}', [], gamesTotal=15) for i in range(1, 6)],
    queueId=420))

card = page.blueBoard.cards[0]
check('提示「看全部」', '看全部' in card.gamesSummaryLabel.text(),
      card.gamesSummaryLabel.text())

# ---------------------------------------------------------------- 收尾

page.deleteLater()
app.processEvents()

print()
if FAILURES:
    print(f'FAILED: {len(FAILURES)} 项 -> {FAILURES}')
    sys.exit(1)

print('ALL PASS')
sys.exit(0)
