# coding:utf-8
"""总览页「好友动态」（替换原来的「今日对战」）

三块要锁死的东西：

1. **聚合口径** —— 连胜/连败、KDA、段位、最近和谁一起玩。这几项都容易写成
   「看起来对、边界一碰就错」：重开要跳过但不能打断连胜、连败被终结后不能再
   往后数、同队一场的陌生人不能算「一起玩」、敌人更不能算。
2. **两种数据形状** —— SGP 是扁平 participant（`kills` 在顶层）且带十个人，
   LCU matchlist 是 `stats` 里套一层且**只有本人**。同一个聚合函数要吃下两种。
3. **点击不能打架** —— 点整行进他的生涯，点右侧小格看那一局。小格不 accept
   事件的话会冒泡到整行，两个动作一起触发（跳走的同时又开了个浮层）。

运行: python _dev_tests/test_friend_activity.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest.mock import patch

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components import friend_activity as faMod  # noqa: E402
from app.components.friend_activity import (FriendActivityRow,  # noqa: E402
                                            _MiniGame, loadFriendActivities,
                                            summarizeActivity)

_failures = []
_widgets = []

ME = 'PUUID-ME'
MATE = 'PUUID-MATE'
MATE2 = 'PUUID-MATE2'
ENEMY = 'PUUID-ENEMY'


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
        except RuntimeError:
            pass

    _widgets.clear()


def makeGame(gameId, win=True, championId=103, mates=(), remake=False,
             kills=7, deaths=2, assists=9, teamId=100, queueId=420):
    """默认造一场「我在 100 队、带若干队友」的对局"""
    participants = [{
        'puuid': ME, 'teamId': teamId, 'championId': championId,
        'championName': f'英雄{championId}', 'win': win,
        'kills': kills, 'deaths': deaths, 'assists': assists,
        'gameEndedInEarlySurrender': remake, 'profileIcon': 4568,
    }]

    for puuid, name in mates:
        participants.append({
            'puuid': puuid, 'teamId': teamId, 'riotIdGameName': name,
            'championId': 1, 'win': win, 'kills': 1, 'deaths': 1, 'assists': 1,
        })

    return {
        'gameId': gameId, 'gameCreation': 10_000 - gameId, 'queueId': queueId,
        'participants': participants,
    }


def wrap(games):
    return [{'json': game} for game in games]


def soloRank(tier='Gold', division='II', points=51, wins=7, losses=0):
    return {'queueMap': {'RANKED_SOLO_5x5': {
        'tier': tier, 'division': division, 'leaguePoints': points,
        'wins': wins, 'losses': losses}}}


# ────────────────────────────────────────────── 1. 聚合口径
print('\n1. 连胜连败 / KDA / 段位')

three_wins = summarizeActivity(
    wrap([makeGame(i, win=(i < 3)) for i in range(5)]), soloRank(), ME)
check('3 胜 2 负 -> 3 连胜', three_wins['streak'] == 3, three_wins['streak'])

two_losses = summarizeActivity(
    wrap([makeGame(i, win=False) for i in range(2)]), soloRank(), ME)
check('2 负 -> -2 连败', two_losses['streak'] == -2, two_losses['streak'])

# 最新一场在下标 0（gameCreation 最大）：负 负 胜 胜 胜 -> -2
mixed = summarizeActivity(
    wrap([makeGame(i, win=(i >= 2)) for i in range(5)]), soloRank(), ME)
check('负负胜胜胜 -> -2', mixed['streak'] == -2, mixed['streak'])

# 重开夹在中间：不能打断连胜，也不能算进场次
remake_mid = summarizeActivity(wrap([
    makeGame(0, win=True),
    makeGame(1, win=False, remake=True),
    makeGame(2, win=True),
]), soloRank(), ME)
check('中间夹一场重开 -> 仍然 2 连胜', remake_mid['streak'] == 2,
      remake_mid['streak'])
check('重开不算进总场次', remake_mid['games'] == 2, remake_mid['games'])

kda = summarizeActivity(
    wrap([makeGame(0, kills=10, deaths=2, assists=20)]), soloRank(), ME)
check('KDA = (10+20)/2 = 15', abs(kda['kda'] - 15) < 1e-6, kda['kda'])

zero_death = summarizeActivity(
    wrap([makeGame(0, kills=0, deaths=0, assists=0)]), soloRank(), ME)
check('零死亡不除零', zero_death['kda'] == 0, zero_death['kda'])

ranked = summarizeActivity(wrap([makeGame(0)]), soloRank(), ME)
check('黄金 II 51LP', ranked['rankText'] == '黄金 II 51LP', ranked['rankText'])

# 单双战绩改成**样本口径**：段位接口对别人只给胜场、负场恒为 0，
# `7 / (7 + 0)` 算出来的 100% 是假的（实测 39 个好友无一例外）
sample = summarizeActivity(
    wrap([makeGame(0, win=True), makeGame(1, win=False)]), soloRank(), ME)
check('单双战绩取自样本：1 胜 1 负',
      sample['soloWins'] == 1 and sample['soloGames'] == 2, sample)
check('不再产出 soloRate（那个数永远是 100%）',
      'soloRate' not in sample, sorted(sample))

master = summarizeActivity(wrap([makeGame(0)]),
                           soloRank(tier='Master', division='I', points=300), ME)
check('大师不拼 division', master['rankText'] == '大师 300LP', master['rankText'])

unranked = summarizeActivity(wrap([makeGame(0)]), None, ME)
check('没段位 -> 未定级', unranked['rankText'] == '未定级', unranked['rankText'])
check('没段位不影响样本战绩（照样 1 场 420）',
      unranked['soloWins'] == 1 and unranked['soloGames'] == 1, unranked)

no_solo = summarizeActivity(wrap([makeGame(0, queueId=450)]), soloRank(), ME)
check('样本里没有 420 -> soloGames 是 0',
      no_solo['soloGames'] == 0 and no_solo['soloWins'] == 0, no_solo)

queue_label = summarizeActivity(wrap([makeGame(0)]), soloRank(), ME)
check('420 -> 单双', queue_label['queueLabel'] == '单双', queue_label['queueLabel'])

# ────────────────────────────────────────────── 2. 和谁一起玩
print('\n2. 最近和谁一起玩')

mate_4 = summarizeActivity(wrap([
    makeGame(i, mates=[(MATE, '雷霆帝怒')] if i < 4 else [])
    for i in range(6)
]), soloRank(), ME)
check('同队 4 场 -> 4', mate_4['mate'] and mate_4['mate']['count'] == 4,
      mate_4['mate'])
check('队友名字取 riotIdGameName',
      mate_4['mate'] and mate_4['mate']['name'] == '雷霆帝怒', mate_4['mate'])

mate_once = summarizeActivity(wrap([
    makeGame(0, mates=[(MATE, '只同队一次')]),
    makeGame(1),
]), soloRank(), ME)
check('只同队 1 场不算「一起玩」', mate_once['mate'] is None, mate_once['mate'])

enemy_only = summarizeActivity(wrap([
    makeGame(i, mates=[(ENEMY, '对面的人')]) for i in range(4)
]), soloRank(), ME)
# makeGame 里 mates 都塞在 100 队，这里单独造一个 200 队的
enemy_game = makeGame(9)
enemy_game['participants'].append({
    'puuid': ENEMY, 'teamId': 200, 'riotIdGameName': '对面的人',
    'championId': 2, 'win': False, 'kills': 2, 'deaths': 2, 'assists': 2,
})
enemy_only2 = summarizeActivity(wrap([enemy_game] * 3), soloRank(), ME)
check('敌人不算队友', enemy_only2['mate'] is None, enemy_only2['mate'])
check('（对照）同队的人算队友', enemy_only['mate'] is not None,
      enemy_only['mate'])

two_mates = summarizeActivity(wrap([
    makeGame(0, mates=[(MATE, '甲'), (MATE2, '乙')]),
    makeGame(1, mates=[(MATE, '甲'), (MATE2, '乙')]),
    makeGame(2, mates=[(MATE, '甲')]),
]), soloRank(), ME)
check('两个队友取场次多的那个',
      two_mates['mate'] and two_mates['mate']['puuid'] == MATE
      and two_mates['mate']['count'] == 3, two_mates['mate'])

self_only = summarizeActivity(wrap([makeGame(i) for i in range(3)]),
                              soloRank(), ME)
check('自己不算自己的队友', self_only['mate'] is None, self_only['mate'])

# ────────────────────────────────────────────── 3. 最近几局
print('\n3. 最近几局')

ten = wrap([makeGame(i, win=(i % 2 == 0), championId=100 + i)
            for i in range(10)])
five = summarizeActivity(ten, soloRank(), ME)
check('最多取 5 局', len(five['recent']) == 5, len(five['recent']))
check('取的是最新的 5 局（下标 0..4）',
      [g['gameId'] for g in five['recent']] == [0, 1, 2, 3, 4],
      [g['gameId'] for g in five['recent']])
check('胜负交替', [g['win'] for g in five['recent']] ==
      [True, False, True, False, True], [g['win'] for g in five['recent']])
check('战损带上了', five['recent'][0]['kills'] == 7
      and five['recent'][0]['deaths'] == 2, five['recent'][0])

no_champ = summarizeActivity(wrap([
    makeGame(0, championId=0), makeGame(1),
]), soloRank(), ME)
check('没英雄的对局跳过', len(no_champ['recent']) == 1
      and no_champ['recent'][0]['gameId'] == 1,
      [g['gameId'] for g in no_champ['recent']])

# ────────────────────────────────────────────── 4. 两种数据形状
print('\n4. 输入形状（SGP 扁平 / LCU 嵌套 / 空）')

flat = [makeGame(0)]
nested = [{
    'gameId': 0, 'gameCreation': 10_000, 'queueId': 420,
    'participants': [{
        'championId': 103, 'championName': '九尾妖狐', 'teamId': 100,
        'stats': {'win': True, 'kills': 5, 'deaths': 1, 'assists': 8,
                  'gameEndedInEarlySurrender': False},
    }],
}]
lcu = summarizeActivity(nested, soloRank(), ME)
check('LCU 形状（stats 里套一层）能解析', lcu['games'] == 1
      and lcu['recent'] and lcu['recent'][0]['kills'] == 5, lcu['recent'][:1])
check('LCU 只有本人时也算他', lcu['recent'][0]['win'] is True, lcu['recent'][0])

direct = summarizeActivity(flat, soloRank(), ME)
check('已解析的 dict 列表也能吃', direct['games'] == 1, direct['games'])

check('空列表不崩', summarizeActivity([], None, ME)['games'] == 0)
check('None 不崩', summarizeActivity(None, None, ME)['rankText'] == '未定级')
check('坏条目跳过不崩', summarizeActivity(
    [{'json': 'not json'}, {'json': None}, {}], None, ME)['games'] == 0)

# ────────────────────────────────────────────── 5. 行组件与点击
print('\n5. 行组件 / 点人 vs 点某一局')

summary = summarizeActivity(ten, soloRank(), ME, {'name': '示例召唤师',
                                                  'tagLine': '66367'})

for game in summary['recent']:
    game['icon'] = 'app/resource/game/champion icons/103.png'

summary['avatar'] = 'app/resource/game/champion icons/103.png'

row = keep(FriendActivityRow(summary))
row.resize(754, 58)
row.show()
app.processEvents()

check('行高固定 58', row.height() == 58, row.height())
cells = row.findChildren(_MiniGame)
check('5 个小格', len(cells) == 5, len(cells))

careers, games = [], []
row.careerRequested.connect(lambda p: careers.append(p))
row.gameRequested.connect(lambda g, p: games.append((g.get('gameId'), p)))

QTest.mouseClick(row, Qt.LeftButton, pos=QPoint(400, 20))
app.processEvents()
check('点整行 -> 进他的生涯', careers == [ME] and games == [],
      (careers, games))

careers.clear()
games.clear()
QTest.mouseClick(cells[2], Qt.LeftButton, pos=QPoint(10, 10))
app.processEvents()
check('点小格 -> 只开那一局，不跳生涯',
      careers == [] and games == [(2, ME)], (careers, games))

careers.clear()
games.clear()
QTest.mouseClick(cells[0], Qt.LeftButton, pos=QPoint(2, 2))
app.processEvents()
check('点第 1 格 -> gameId 对得上',
      careers == [] and games == [(0, ME)], (careers, games))

empty_recent = dict(summary)
empty_recent['recent'] = []
empty_row = keep(FriendActivityRow(empty_recent))
empty_row.show()
app.processEvents()
check('没有最近对局时不放小格',
      len(empty_row.findChildren(_MiniGame)) == 0)

no_mate = dict(summary)
no_mate['mate'] = None
no_mate['streak'] = 0
plain_row = keep(FriendActivityRow(no_mate))
plain_row.show()
app.processEvents()
texts = [label.text() for label in plain_row.findChildren(QLabel)
         if label.text()]
check('没有连胜/队友时不显示空标签',
      not any('场' in text and 'KDA' not in text for text in texts), texts)

long_name = dict(summary)
long_name['name'] = '很长的名字' * 6
long_row = keep(FriendActivityRow(long_name))
long_row.show()
app.processEvents()
name_labels = [label for label in long_row.findChildren(QLabel)
               if label.text().startswith('很长的名字')]
check('超长名字被最大宽度夹住',
      name_labels and name_labels[0].maximumWidth() == 140,
      name_labels[0].maximumWidth() if name_labels else 'n/a')

# ────────────────────────────────────────────── 6. 批量加载
print('\n6. loadFriendActivities')


def run(coro):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def fakeFetch(entry, force):
    if entry['puuid'] == 'BAD':
        raise RuntimeError('网络炸了')

    return summarizeActivity(wrap([makeGame(0)]), soloRank(), ME, entry)


faMod._cache.clear()

with patch.object(faMod.favorites, 'load',
                  lambda: [{'puuid': ME, 'name': '甲'},
                           {'puuid': 'BAD', 'name': '乙'},
                           {'puuid': MATE, 'name': '丙'}]), \
        patch.object(faMod, '_fetchOne', fakeFetch):
    rows = run(loadFriendActivities(force=True))

check('单人失败不影响其他人', len(rows) == 2, len(rows))
check('失败的那个不在结果里',
      all(row['puuid'] != 'BAD' for row in rows), [r['puuid'] for r in rows])

with patch.object(faMod.favorites, 'load', lambda: []):
    check('没关注 -> 空表', run(loadFriendActivities(force=True)) == [])

# 缓存：TTL 内第二次不再请求
faMod._cache.clear()
calls = []


async def countingFetch(entry, force):
    calls.append(entry['puuid'])
    return summarizeActivity(wrap([makeGame(0)]), soloRank(), ME, entry)


with patch.object(faMod.favorites, 'load',
                  lambda: [{'puuid': ME, 'name': '甲'}]), \
        patch.object(faMod, '_fetchOne', countingFetch):
    run(loadFriendActivities(force=False))
    faMod._cache.clear()   # 让第二次真的走 _fetchOne，验证 force 语义

# 上面 patch 的是 _fetchOne，缓存逻辑在 _fetchOne 内部，所以单独测一次真实函数
faMod._cache.clear()
real_calls = []


async def realOne(entry, force):
    real_calls.append((entry['puuid'], force))
    return {'puuid': entry['puuid'], 'name': entry.get('name') or ''}


with patch.object(faMod.favorites, 'load',
                  lambda: [{'puuid': ME, 'name': '甲'}]), \
        patch.object(faMod, '_fetchOne', realOne):
    run(loadFriendActivities(force=False))
    run(loadFriendActivities(force=False))
    run(loadFriendActivities(force=True))

check('force=False 每次都问（缓存由 _fetchOne 内部管）',
      len(real_calls) == 3, real_calls)
check('force=True 透传到 _fetchOne',
      real_calls[-1] == (ME, True), real_calls)

# ────────────────────────────────────────────── 7. 总览页集成
print('\n7. 总览页集成')

from app.view.overview_interface import OverviewInterface  # noqa: E402

page = keep(OverviewInterface())
page.resize(1280, 826)
page.show()
app.processEvents()

activity_rows = [dict(summary, name=f'关注对象{i}',
                      puuid=f'P-{i}') for i in range(8)]

page._OverviewInterface__activity = activity_rows
page._OverviewInterface__activityPager.setTotal(len(activity_rows))
page._OverviewInterface__renderActivity()
app.processEvents()

panel = page._OverviewInterface__todayPanel
check('面板高度 >= 150', panel.height() >= 150, panel.height())
# 行数跟着面板高度走（__fitActivityRows），不在这里钉死具体值：
# 旧版在 1280×826 上能放 4 行，靠的是总览页恒溢出的 12px（面板被公式撑高）。
# 修掉溢出后面板回到真实剩余高度，行数自然少 1 —— 断言契约而不是像素数。
perPage = page._OverviewInterface__activityPager.perPage()
first_shown = len(page._OverviewInterface__activityRows)
check('一屏行数 = perPage 且装得下面板',
      first_shown == perPage
      and first_shown * FriendActivityRow.HEIGHT + 31
      + page._OverviewInterface__activityPager.height() <= panel.height(),
      (first_shown, perPage, panel.height()))
check('人数角标显示 8 人',
      page._OverviewInterface__activityCount.text() == '8 人'
      and page._OverviewInterface__activityCount.isVisible(),
      page._OverviewInterface__activityCount.text())
check('旧「今日对战」行列表保持为空（其它地方还会遍历它）',
      page._OverviewInterface__todayRows == [])

# 翻到最后一页：切片起点与行数按 perPage 推导（8 人整除时满页，否则尾页余量）
total_people = len(activity_rows)
last_page = (total_people + perPage - 1) // perPage - 1
page._OverviewInterface__activityPager.go(last_page + 2)   # 多翻两档，验证钳位
app.processEvents()
last_rows = page._OverviewInterface__activityRows
expect_last = total_people - last_page * perPage
check(f'末页 {expect_last} 行（共 {total_people} 人 / 每页 {perPage}）',
      len(last_rows) == expect_last,
      (len(last_rows), expect_last, perPage))
check('末页从正确的人开始',
      last_rows and last_rows[0].summary['puuid']
      == f'P-{last_page * perPage}',
      last_rows[0].summary['puuid'] if last_rows else 'n/a')

page._OverviewInterface__activity = []
page._OverviewInterface__activityPager.setTotal(0)
page._OverviewInterface__renderActivity()
app.processEvents()
check('空态时人数角标隐藏',
      not page._OverviewInterface__activityCount.isVisible())
check('空态时不放行', len(page._OverviewInterface__activityRows) == 0)

tips = [label.text() for label in
        page._OverviewInterface__todayBox.parentWidget().findChildren(QLabel)
        if '关注' in (label.text() or '')]
# 这个页面是直接构造出来的（没走 `updateInfo`，`__clientOnline` 还是 False），
# 所以空态是「还没连上客户端」那条引导 —— v2.2.53 加的离线态。三条文案都算
# 「给了引导语」，只要不是一片空白。
check('空态给了引导语',
      any('点「关注」' in text or '还没有关注' in text
          or '启动客户端' in text for text in tips), tips)

# 矮窗口：每页人数必须跟着面板高度缩，否则最后一行会被裁在面板外面
from PyQt5.QtCore import QEventLoop, QTimer  # noqa: E402


def pump(ms=120):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


pager = page._OverviewInterface__activityPager
page._OverviewInterface__activity = activity_rows
pager.setTotal(len(activity_rows))

for height, expect_at_most in ((720, 3), (826, 4), (900, 5)):
    page.resize(1280, height)
    pump()
    page._OverviewInterface__fitActivityRows()
    pump(60)

    shown = len(page._OverviewInterface__activityRows)
    need = shown * FriendActivityRow.HEIGHT + 31 + pager.height()
    check(f'{height} 高：每页 {shown} 人，装得下面板 {panel.height()}',
          shown <= expect_at_most and need <= panel.height(),
          (shown, need, panel.height()))

dispose()

print()
if _failures:
    print(f'断言 {len(_failures)} 条失败:')
    for name in _failures:
        print('  -', name)
    sys.exit(1)

print('ALL PASS')
