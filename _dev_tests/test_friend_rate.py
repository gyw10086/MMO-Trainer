# coding:utf-8
"""好友「单双战绩」口径 + 别人生涯页的「胜点」列

两处都是**用户看得见的假数据 / 噪音**：

1. 总览 `[03] 好友动态` 每行「近 10 场 · KDA 3.6 · 单双 100%」，
   「我的关注」卡片「KDA 2.8 · 单双58%」——
   LCU / SGP 对**别人**只给胜场、负场恒为 0（实测 39 个好友无一例外，
   易安宁 207 胜 0 负；换国服 SGP `rankedStats` 和 `lol-chat/v1/friends`
   都是同一个结果），`wins / (wins + 0)` 永远是 100%。
   改成**样本对局里 420 的胜负**：数据本来就在手上，不多发一次请求。
2. 别人生涯页「逐场记录」的「胜点」列恒为「—」——
   胜点只采集**本机登录账号**打完的排位，别人的对局永远采不到。
   看别人时整列（表头 + 单元格）都不出现。

运行（必须在项目根，qss 按 cwd 找）:
    python _dev_tests/test_friend_rate.py
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
from unittest import mock
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QPoint  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QMainWindow  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components import favorite_panel as fpMod  # noqa: E402
from app.components.career_row import LP_W, CareerRow  # noqa: E402
from app.components.friend_activity import (FriendActivityRow,  # noqa: E402
                                           _rankText, summarizeActivity)
from app.lol import lp_tracker as LP  # noqa: E402
from app.view import career_interface as CI  # noqa: E402
from app.view.career_interface import CareerInterface  # noqa: E402

_failures = []
_widgets = []
_tmpDirs = []

ME = 'PUUID-ME'


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def dispose():
    for widget in _widgets:
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            pass

    for folder in _tmpDirs:
        shutil.rmtree(folder, ignore_errors=True)


def _run(coro):
    loop = asyncio.new_event_loop()

    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------- 假数据
def makeGame(gameId, win=True, queueId=420, remake=False, championId=103):
    """SGP 形状：participant 扁平、带 10 个人（这里只需要本人）"""
    return {
        'gameId': gameId,
        'gameCreation': 10_000 - gameId,   # 下标越大越旧
        'queueId': queueId,
        'participants': [{
            'puuid': ME, 'teamId': 100, 'championId': championId,
            'championName': f'英雄{championId}', 'win': win,
            'kills': 5, 'deaths': 2, 'assists': 7,
            'gameEndedInEarlySurrender': remake, 'profileIcon': 4568,
        }],
    }


def wrap(games):
    return [{'json': game} for game in games]


def rank(tier='Gold', division='II', points=51, wins=7, losses=0):
    return {'queueMap': {'RANKED_SOLO_5x5': {
        'tier': tier, 'division': division, 'leaguePoints': points,
        'wins': wins, 'losses': losses}}}


def lcuGame(queueId, index, win=True, remake=False):
    """LCU matchlist 形状：`participants[0]` 是本人，数据套在 `stats` 里"""
    return {
        'gameId': 5000 + index,
        'gameCreation': 1700000000000 + index,
        'queueId': queueId,
        'participants': [{
            'championId': 103,
            'stats': {'kills': 5, 'deaths': 2, 'assists': 7, 'win': win,
                      'gameEndedInEarlySurrender': remake},
        }],
    }


def metaOf(row) -> str:
    """好友动态行里那句「近 N 场 · KDA x · 单双 a胜b负」"""
    for label in row.findChildren(QLabel):
        text = label.text() or ''

        if text.startswith('近 '):
            return text

    return ''


# ---------------------------------------------------------------- 1 样本口径
print('\n1. 单双战绩 = 样本里 420 的胜负')

SAMPLE = [makeGame(0, win=True, queueId=420),     # 单双胜
          makeGame(1, win=False, queueId=420),    # 单双负
          makeGame(2, win=True, queueId=440),     # 灵活（不算）
          makeGame(3, win=True, queueId=450),     # 大乱斗（不算）
          makeGame(4, win=False, queueId=2400)]   # 海克斯乱斗（不算）
summary = summarizeActivity(wrap(SAMPLE), rank(), ME)

check('5 场样本里 420 是 1 胜 1 负',
      (summary['soloWins'], summary['soloGames']) == (1, 2),
      (summary['soloWins'], summary['soloGames']))
check('不再有 soloRate 这个键', 'soloRate' not in summary, sorted(summary))
check('总场次照旧 5 场', summary['games'] == 5, summary['games'])

row = keep(FriendActivityRow(summary))
meta = metaOf(row)
check('行文案含「单双 1胜1负」', '单双 1胜1负' in meta, meta)
check('行文案不再出现百分比', '100%' not in meta and '%' not in meta, meta)

allTexts = [label.text() for label in row.findChildren(QLabel) if label.text()]
check('整行任何标签都不含 100%',
      not any('100%' in text for text in allTexts), allTexts)

# 段位里的赛季胜率（别人永远 100%）不再漏到界面上
ranked = summarizeActivity(wrap(SAMPLE), rank(wins=207, losses=0), ME)
check('207 胜 0 负的段位数据不影响文案',
      '100%' not in metaOf(keep(FriendActivityRow(ranked))),
      metaOf(keep(FriendActivityRow(ranked))))


# ---------------------------------------------------------------- 2 没有 420
print('\n2. 样本里没有单双 → 整段不拼')

noSolo = summarizeActivity(wrap([makeGame(0, queueId=440),
                                 makeGame(1, queueId=450),
                                 makeGame(2, queueId=2400)]), rank(), ME)
check('soloGames == 0', (noSolo['soloWins'], noSolo['soloGames']) == (0, 0),
      (noSolo['soloWins'], noSolo['soloGames']))

noSoloMeta = metaOf(keep(FriendActivityRow(noSolo)))
check('文案里不含「单双」二字', '单双' not in noSoloMeta, noSoloMeta)
check('也不再出现「单双未定级」', '未定级' not in noSoloMeta, noSoloMeta)
check('近况 / KDA 照旧', noSoloMeta.startswith('近 3 场 · KDA'), noSoloMeta)


# ---------------------------------------------------------------- 3 remake
print('\n3. 重开不算样本')

remake = summarizeActivity(wrap([makeGame(0, win=True, queueId=420),
                                 makeGame(1, win=False, queueId=420,
                                          remake=True),
                                 makeGame(2, win=True, queueId=420)]), rank(), ME)
check('420 的重开不计入 soloGames',
      (remake['soloWins'], remake['soloGames']) == (2, 2),
      (remake['soloWins'], remake['soloGames']))
check('重开也不计入总场次', remake['games'] == 2, remake['games'])
check('文案是 2胜0负', '单双 2胜0负' in metaOf(keep(FriendActivityRow(remake))),
      metaOf(keep(FriendActivityRow(remake))))


# ---------------------------------------------------------------- 4 队列号类型
print('\n4. queueId 是字符串 / None / 缺字段')

typed = summarizeActivity(wrap([
    makeGame(0, win=True, queueId='420'),    # SGP 偶尔给字符串
    makeGame(1, win=False, queueId=420.0),   # 浮点
    makeGame(2, win=True, queueId=None),     # None：不算，也不崩
    makeGame(3, win=True, queueId='abc'),    # 认不出：不算
]), rank(), ME)
check('字符串 / 浮点的 420 都算进样本',
      (typed['soloWins'], typed['soloGames']) == (1, 2),
      (typed['soloWins'], typed['soloGames']))
check('总场次仍然 4 场（None 只影响单双口径）',
      typed['games'] == 4, typed['games'])

# 同一行里三处队列号必须同一套口径：单双口径认得出 '420'，队列标签和
# 小格子的 queueId 也得认出（以前各取各的，会出现「单双 1胜0负」配「对局」）
strQueue = summarizeActivity(wrap([makeGame(0, win=True, queueId='420')]),
                             rank(), ME)
check("字符串 '420'：队列标签也是「单双」",
      strQueue['queueLabel'] == '单双', strQueue['queueLabel'])
check("字符串 '420'：小格子的 queueId 归一化成 int 420",
      strQueue['recent'][0]['queueId'] == 420, strQueue['recent'][0]['queueId'])
check("字符串 '420'：单双口径与队列标签一致",
      (strQueue['soloWins'], strQueue['soloGames']) == (1, 1)
      and strQueue['queueLabel'] == '单双', strQueue)

floatQueue = summarizeActivity(wrap([makeGame(0, win=True, queueId=420.0)]),
                               rank(), ME)
check('浮点 420.0：队列标签「单双」+ 小格子 420',
      floatQueue['queueLabel'] == '单双'
      and floatQueue['recent'][0]['queueId'] == 420,
      (floatQueue['queueLabel'], floatQueue['recent'][0]['queueId']))

noneQueue = summarizeActivity(wrap([makeGame(0, win=True, queueId=None)]),
                              rank(), ME)
check('queueId=None：队列标签不为空、小格子是 0、不崩',
      bool(noneQueue['queueLabel'])
      and noneQueue['recent'][0]['queueId'] == 0,
      (noneQueue['queueLabel'], noneQueue['recent'][0]['queueId']))

missing = makeGame(0, win=True)
missing.pop('queueId')
noKey = summarizeActivity(wrap([missing, makeGame(1)]), rank(), ME)
check('缺 queueId 不崩、不误计',
      (noKey['soloWins'], noKey['soloGames']) == (1, 1),
      (noKey['soloWins'], noKey['soloGames']))

check('空输入不崩', summarizeActivity([], None, ME)['soloGames'] == 0)


# ---------------------------------------------------------------- 5 段位文字
print('\n5. 段位文字不受影响')

check('_rankText 只返回文字（str）', isinstance(_rankText(None), str),
      type(_rankText(None)))
check('黄金 II 51LP',
      summarizeActivity(wrap([makeGame(0)]), rank(), ME)['rankText']
      == '黄金 II 51LP')
check('大师 300LP',
      summarizeActivity(wrap([makeGame(0)]),
                        rank(tier='Master', division='I', points=300),
                        ME)['rankText'] == '大师 300LP')
check('未定级',
      summarizeActivity(wrap([makeGame(0)]), None, ME)['rankText'] == '未定级')
check('定级了但样本里没有 420：段位照旧、单双不拼',
      summarizeActivity(wrap([makeGame(0, queueId=450)]),
                        rank(), ME)['rankText'] == '黄金 II 51LP')


# ---------------------------------------------------------------- 6 关注卡
print('\n6. 「我的关注」卡片同口径')

card_games = ([lcuGame(420, 0, True), lcuGame(420, 1, True),
               lcuGame(420, 2, True), lcuGame(420, 3, False)]
              + [lcuGame(450, 10 + i, True) for i in range(16)])
cardSummary = fpMod.summarize(card_games)

check('20 场样本里 420 是 3 胜 1 负',
      (cardSummary['soloWins'], cardSummary['soloGames']) == (3, 4),
      (cardSummary['soloWins'], cardSummary['soloGames']))
check('卡片 summary 不再有 soloRate', 'soloRate' not in cardSummary,
      sorted(cardSummary))

card = keep(fpMod._FavoriteCard(
    {'puuid': 'P1', 'name': '示例召唤师', 'tagLine': '0001'}, cardSummary))
metas = [label for label in card.findChildren(fpMod._ElideLabel)
         if label.fullText().startswith('KDA')]

check('卡片文案是「KDA 6.0 · 单双3胜1负」',
      bool(metas) and metas[0].fullText() == 'KDA 6.0 · 单双3胜1负',
      [m.fullText() for m in metas])

# 重开不进样本
withRemake = fpMod.summarize([lcuGame(420, 0, True),
                              lcuGame(420, 1, False, remake=True)])
check('关注卡：420 的重开不计入',
      (withRemake['soloWins'], withRemake['soloGames']) == (1, 1),
      (withRemake['soloWins'], withRemake['soloGames']))

# 字符串队列号
check('关注卡：queueId 是字符串 "420" 也认',
      fpMod.summarize([lcuGame('420', 0, True)])['soloGames'] == 1)

# 一场单双都没有：整段不拼
onlyAram = keep(fpMod._FavoriteCard(
    {'puuid': 'P2', 'name': '乙', 'tagLine': '0002'},
    fpMod.summarize([lcuGame(450, i) for i in range(5)])))
aramMetas = [label for label in onlyAram.findChildren(fpMod._ElideLabel)
             if label.fullText().startswith('KDA')]
check('没有 420 时卡片只有 KDA',
      bool(aramMetas) and aramMetas[0].fullText() == 'KDA 6.0',
      [m.fullText() for m in aramMetas])


# ---------------------------------------------------------------- 7 行级单测
print('\n7. CareerRow(showLp=...)')

def parsedGame(queueId, index, **kwargs):
    game = {'gameId': 1000 + index, 'queueId': queueId, 'win': True,
            'remake': False, 'kills': 5, 'deaths': 2, 'assists': 7,
            'damage': 20000, 'score': 6.0, 'championId': 103,
            'championName': '九尾妖狐', 'championIcon': '',
            'position': 'MIDDLE', 'name': '单双排', 'map': '召唤师峡谷',
            'duration': '30:00', 'durationSec': 1800,
            'time': '11-28 20:00', 'shortTime': '20:00',
            'timeStamp': 1700000000000, 'cs': 200, 'gold': 12000,
            'lpDelta': 22, 'lpText': '+22'}
    game.update(kwargs)
    return game


rowWithLp = keep(CareerRow(parsedGame(420, 0), showLp=True))
rowNoLp = keep(CareerRow(parsedGame(420, 0), showLp=False))

check('默认 showLp=True（老调用不变）',
      keep(CareerRow(parsedGame(420, 0))).lpLabelText() == '+22')
check('showLp=False 时不建胜点单元格',
      getattr(rowNoLp, '_CareerRow__lp') is None, rowNoLp.showLp)
check('showLp=False 时 lpLabelText() 是空串', rowNoLp.lpLabelText() == '',
      rowNoLp.lpLabelText())
check('showLp=True 时照常显示 +22', rowWithLp.lpLabelText() == '+22',
      rowWithLp.lpLabelText())

check('showLp=False 的 tooltip 里没有胜点',
      '胜点' not in rowNoLp.toolTip(), rowNoLp.toolTip())
check('showLp=True 的 tooltip 里有胜点',
      '胜点' in rowWithLp.toolTip(), rowWithLp.toolTip())

rowWithLp.setCompact(3)
rowNoLp.setCompact(3)
check('showLp=False 时 setCompact(3) 不崩、lpLabelText 仍为空',
      rowNoLp.lpLabelText() == '', rowNoLp.lpLabelText())
check('没有胜点列的行少一个单元格',
      rowWithLp.layout().count() == rowNoLp.layout().count() + 1,
      (rowWithLp.layout().count(), rowNoLp.layout().count()))


# ---------------------------------------------------------------- 8 别人生涯
print('\n8. 别人生涯页没有「胜点」列')


def tmpTracker():
    folder = tempfile.mkdtemp(prefix='friend_rate_')
    _tmpDirs.append(folder)
    path = os.path.join(folder, 'lp_history.json')

    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'season': {}, 'last': {},
                   'entries': {'1000': {'queueType': 'RANKED_SOLO_5x5',
                                        'delta': 22, 'at': 1}}},
                  f, ensure_ascii=False)

    return LP.LpTracker(path=path)


def buildPage(tracker):
    with mock.patch('app.common.favorites.load', return_value=[]), \
            patch.object(CI.favorites, 'has', lambda puuid: False), \
            patch.object(CI, 'lpTracker', tracker):
        win = keep(QMainWindow())
        page = keep(CareerInterface(win))
        win.setCentralWidget(page)
        win.resize(1427, 900)
        win.show()
        page.setLoadingPageEnabled(False)
        app.processEvents()

    return page


def feedGames(page, games):
    page.allGames = list(games)
    page.currentGames = list(games)
    page.filtered = list(games)
    page._CareerInterface__renderGames()
    app.processEvents()


PAGE_GAMES = [parsedGame(420, 0), parsedGame(420, 1), parsedGame(450, 2)]

tracker = tmpTracker()
page = buildPage(tracker)
page.setLoginSummonerPuuid(ME)
head = page._CareerInterface__colHeaders['胜点']

# --- 看别人 ---
page.puuid = 'PUUID-OTHER'

with patch.object(CI, 'lpTracker', tracker):
    feedGames(page, PAGE_GAMES)

otherRows = page._CareerInterface__rows
otherMin = otherRows[0].minimumSizeHint().width() if otherRows else -1

check('看别人：画出 3 行', len(otherRows) == 3, len(otherRows))
check('看别人：「胜点」表头隐藏', head.isHidden(), head.isVisible())
check('看别人：行里没有胜点单元格',
      all(getattr(r, '_CareerRow__lp') is None for r in otherRows),
      [getattr(r, '_CareerRow__lp') for r in otherRows])
check('看别人：lpLabelText() 全是空串',
      [r.lpLabelText() for r in otherRows] == ['', '', ''],
      [r.lpLabelText() for r in otherRows])
check('看别人：不出横向滚动条',
      page.horizontalScrollBar().maximum() == 0,
      page.horizontalScrollBar().maximum())

kdaHead = page._CareerInterface__colHeaders['KDA']
check('看别人：后面几列仍然逐列对齐',
      kdaHead.mapTo(page.gamesPanel, QPoint(0, 0)).x()
      == otherRows[0]._CareerRow__kda.mapTo(page.gamesPanel,
                                           QPoint(0, 0)).x(),
      (kdaHead.mapTo(page.gamesPanel, QPoint(0, 0)).x(),
       otherRows[0]._CareerRow__kda.mapTo(page.gamesPanel, QPoint(0, 0)).x()))

# --- 切回自己 ---
page.puuid = ME

with patch.object(CI, 'lpTracker', tracker):
    feedGames(page, PAGE_GAMES)

selfRows = page._CareerInterface__rows
selfMin = selfRows[0].minimumSizeHint().width() if selfRows else -1

check('看自己：画出 3 行', len(selfRows) == 3, len(selfRows))
check('看自己：「胜点」表头可见', not head.isHidden(), head.isVisible())
check('看自己：表头宽度仍然是 44', head.width() == LP_W, head.width())
check('看自己：表头 tooltip 说清了「—」的原因',
      '只记录开启工具后打完的排位对局' in head.toolTip(), head.toolTip())
check('看自己：行里有胜点单元格',
      all(getattr(r, '_CareerRow__lp') is not None for r in selfRows))
check('看自己：1000 那局显示 +22', selfRows[0].lpLabelText() == '+22',
      selfRows[0].lpLabelText())
check('看自己：大乱斗那局是「—」', selfRows[2].lpLabelText() == '—',
      selfRows[2].lpLabelText())
check('看自己：不出横向滚动条',
      page.horizontalScrollBar().maximum() == 0,
      page.horizontalScrollBar().maximum())
check('看自己：表头「胜点」与行内 x 对齐',
      head.mapTo(page.gamesPanel, QPoint(0, 0)).x()
      == selfRows[0]._CareerRow__lp.mapTo(page.gamesPanel, QPoint(0, 0)).x(),
      (head.mapTo(page.gamesPanel, QPoint(0, 0)).x(),
       selfRows[0]._CareerRow__lp.mapTo(page.gamesPanel, QPoint(0, 0)).x()))
check('别人的行正好窄「胜点列 + 间距」',
      selfMin - otherMin == LP_W + selfRows[0].layout().spacing(),
      (selfMin, otherMin, LP_W, selfRows[0].layout().spacing()))

# --- 再切回别人（来回都要跟得上）---
page.puuid = 'PUUID-OTHER'

with patch.object(CI, 'lpTracker', tracker):
    feedGames(page, PAGE_GAMES)

check('再切回别人：表头又隐藏了', head.isHidden())
check('再切回别人：行里又没有胜点列',
      all(getattr(r, '_CareerRow__lp') is None
          for r in page._CareerInterface__rows))


# ---------------------------------------------------------------- 9 换人入口
print('\n9. repaintInterface（真正的换人入口）也联动')

tracker2 = tmpTracker()
page2 = buildPage(tracker2)
page2.setLoginSummonerPuuid(ME)
head2 = page2._CareerInterface__colHeaders['胜点']


def info(puuid, name='示例'):
    return {'name': name, 'isPublic': True, 'puuid': puuid, 'level': 100,
            'icon': '', 'xpSinceLastLevel': 0, 'xpUntilNextLevel': 1,
            'tagLine': '', 'rankInfo': {}, 'games': {}, 'champions': []}


# repaintInterface 里会重新问一次 lpTracker（本人 + 采到过数据才显示胜点列），
# 所以整个换人流程都得在 patch 下跑，否则问的是真单例（空档）→ 表头永远隐藏
with patch.object(CI.favorites, 'has', lambda puuid: False),         patch.object(CI, 'lpTracker', tracker2):
    _run(page2.repaintInterface(info('PUUID-OTHER', '别人')))
    check('看别人：表头隐藏', head2.isHidden(), head2.isVisible())
    check('看别人：pageHead 不挂「本人」标签',
          '本人' not in [label.text()
                         for label in page2.pageHead.findChildren(QLabel)],
          [label.text() for label in page2.pageHead.findChildren(QLabel)])

    _run(page2.repaintInterface(info(ME, '我自己')))
    check('切回自己：表头可见', not head2.isHidden(), head2.isVisible())
    check('切回自己：tooltip 恢复',
          '更早的对局显示' in head2.toolTip(), head2.toolTip())

    _run(page2.repaintInterface(info('PUUID-OTHER', '别人')))
    check('再切走：表头又隐藏', head2.isHidden(), head2.isVisible())


dispose()

print()
if _failures:
    print(f'断言 {len(_failures)} 条失败:')
    for name in _failures:
        print('  -', name)
    sys.exit(1)

print('ALL PASS')
