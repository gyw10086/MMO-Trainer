# coding:utf-8
"""赛后复盘：结算/时间轴解析、经济曲线、关键节点、降级

覆盖这些行为：
  - LCU 的 participant.stats 没有 timePlayed，时长只能吃根上的 gameDuration
  - 摊平后的十人一行一个，占比按本队算（每队加起来是 1.0）
  - 评分与名次：分高的排前面，rank 从 1 连续
  - 时间轴 → 每分钟经济序列；缺帧时只降级曲线，不抛异常
  - 关键节点：首杀/首塔/首龙/首先锋/首水晶各只记第一次
  - 团灭：同一边 45 秒内死满 5 人才算，且只记第一波
  - MVP 是十个人里分最高的（不是蓝方第一）

运行: python _dev_tests/test_match_review.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from app.lol.review import (buildEvents, buildReview,  # noqa: E402
                            flattenParticipants, formatClock,
                            parseTimeline, scoredRows, teamOf)

_failures = []


def check(name, ok, detail=''):
    if ok:
        print(f'  ok    {name}')
    else:
        print(f'  FAIL  {name}  {detail}')
        _failures.append(name)


def makeDetail():
    """一局 30 分钟、蓝方大优的结算数据（照 LCU 的嵌套结构造）"""
    participants = []
    identities = []

    for pid in range(1, 11):
        blue = pid <= 5
        index = pid if blue else pid - 5
        stats = {
            'kills': 12 - index if blue else 1,
            'deaths': index if blue else 9,
            'assists': 8 + index if blue else 3,
            'goldEarned': 16000 - index * 900 if blue else 9000 + index * 200,
            'totalMinionsKilled': 200 - index * 10,
            'neutralMinionsKilled': 20,
            'totalDamageDealtToChampions': 30000 - index * 2000 if blue else 12000,
            'totalDamageTaken': 25000 - index * 1500 if blue else 20000,
            'visionScore': 30 - index,
            'champLevel': 16 - index // 2,
            'win': blue,
            'gameEndedInEarlySurrender': False,
        }
        participants.append({
            'participantId': pid,
            'teamId': 100 if blue else 200,
            'championId': 100 + pid,
            'spell1Id': 4,
            'spell2Id': 11,
            'timeline': {'lane': 'JUNGLE' if index == 2 else 'MIDDLE',
                         'role': 'NONE'},
            'stats': stats,
        })
        identities.append({
            'participantId': pid,
            'player': {'puuid': f'puuid-{pid}', 'summonerName': f'P{pid}',
                       'tagLine': 'T'},
        })

    return {
        'gameId': 42,
        'gameDuration': 1800,
        'gameMode': 'CLASSIC',
        'queueId': 420,
        'participants': participants,
        'participantIdentities': identities,
        'teams': [
            {'teamId': 100, 'win': 'Win', 'towerKills': 11, 'dragonKills': 3,
             'baronKills': 1, 'inhibitorKills': 2},
            {'teamId': 200, 'win': 'Fail', 'towerKills': 2, 'dragonKills': 0,
             'baronKills': 0, 'inhibitorKills': 0},
        ],
    }


def makeTimeline():
    """32 帧不够用，这里 5 帧 + 几条事件就够验逻辑"""
    frames = []

    for minute in (0, 1, 9, 15, 26):
        frames.append({
            'timestamp': minute * 60000,
            'participantFrames': {
                str(pid): {
                    'totalGold': (600 + minute * 300) if pid <= 5 else (600 + minute * 200),
                    'level': 3 + minute // 3,
                    'minionsKilled': minute * 6,
                    'jungleMinionsKilled': 0,
                    'xp': minute * 100,
                }
                for pid in range(1, 11)
            },
            'events': [],
        })

    kills = [
        {'type': 'CHAMPION_KILL', 'timestamp': 60000, 'killerId': 1, 'victimId': 6},
        # 团灭：300~320 秒内红方死满 5 人
        {'type': 'CHAMPION_KILL', 'timestamp': 300000, 'killerId': 1, 'victimId': 6},
        {'type': 'CHAMPION_KILL', 'timestamp': 304000, 'killerId': 2, 'victimId': 7},
        {'type': 'CHAMPION_KILL', 'timestamp': 308000, 'killerId': 3, 'victimId': 8},
        {'type': 'CHAMPION_KILL', 'timestamp': 312000, 'killerId': 4, 'victimId': 9},
        {'type': 'CHAMPION_KILL', 'timestamp': 316000, 'killerId': 5, 'victimId': 10},
    ]

    objectives = [
        {'type': 'BUILDING_KILL', 'timestamp': 540000, 'killerId': 3,
         'teamId': 200, 'buildingType': 'TOWER_BUILDING', 'laneType': 'TOP_LANE',
         'towerType': 'OUTER_TURRET'},
        {'type': 'ELITE_MONSTER_KILL', 'timestamp': 900000, 'killerId': 2,
         'monsterType': 'DRAGON'},
        {'type': 'ELITE_MONSTER_KILL', 'timestamp': 1560000, 'killerId': 2,
         'monsterType': 'INHIBITOR'},
    ]

    frames[-1]['events'] = kills + objectives

    return {'frames': frames}


def testDuration():
    detail = makeDetail()
    # 故意不带 timePlayed：这正是 LCU 的实际形态
    rows = flattenParticipants(detail, detail['gameDuration'])

    check('摊平出十个人', len(rows) == 10, len(rows))
    check('时长取根上的 gameDuration',
          all(row['durationSec'] == 1800 for row in rows),
          [row['durationSec'] for row in rows][:3])
    check('分路跟着 timeline 走',
          any(row['lane'] == 'JUNGLE' for row in rows))
    check('玩家信息从 participantIdentities 并进来',
          rows[0].get('puuid') == 'puuid-1' and rows[0].get('name') == 'P1')

    # 换成 stats 里自带 timePlayed 的旧数据，也要认
    detail2 = makeDetail()
    detail2['participants'][0]['stats']['timePlayed'] = 900
    rows2 = flattenParticipants(detail2, 1800)
    check('stats 自带 timePlayed 时优先用它',
          rows2[0]['durationSec'] == 900, rows2[0]['durationSec'])


def testShares():
    # 占比是「占本队」的，跟 buildReview 一样必须先按队拆开再各算各的
    rows = flattenParticipants(makeDetail(), 1800)
    blue = scoredRows(teamOf(rows, 100))
    red = scoredRows(teamOf(rows, 200))
    rows = blue + red

    check('每队五人', len(blue) == 5 and len(red) == 5)
    check('伤害占比每队合计为 1',
          abs(sum(row['damageShare'] for row in blue) - 1.0) < 1e-6
          and abs(sum(row['damageShare'] for row in red) - 1.0) < 1e-6,
          [row['damageShare'] for row in blue])
    check('承伤/经济占比也在 0~1',
          all(0.0 <= row['takenShare'] <= 1.0
              and 0.0 <= row['goldShare'] <= 1.0 for row in rows))
    check('参团率按全队击杀算',
          all(0.0 <= row['killParticipation'] <= 1.0 for row in rows))
    check('评分不为 0（时长没丢就不会早退）',
          all(row['score'] > 0 for row in rows),
          [row['score'] for row in rows[:3]])

    for team, label in ((blue, '蓝'), (red, '红')):
        scores = [row['score'] for row in team]
        check(f'{label}方按评分降序', scores == sorted(scores, reverse=True),
              scores[:5])
    check('rank 每队各自从 1 连续',
          [row['rank'] for row in blue] == [1, 2, 3, 4, 5]
          and [row['rank'] for row in red] == [1, 2, 3, 4, 5],
          ([row['rank'] for row in blue], [row['rank'] for row in red]))


def testSeconds():
    """时间轴事件是毫秒级的，要能出到秒；曲线只有每分钟一帧，别假装秒级"""
    check('0 -> 00:00', formatClock(0) == '00:00', formatClock(0))
    check('59999 -> 00:59（向下取整，跟游戏内时钟一致）',
          formatClock(59999) == '00:59', formatClock(59999))
    check('60000 -> 01:00', formatClock(60000) == '01:00', formatClock(60000))
    check('140817 -> 02:20', formatClock(140817) == '02:20', formatClock(140817))
    check('None -> 00:00', formatClock(None) == '00:00', formatClock(None))

    # 首杀放在 137.5 秒：节点与事件都要带上精确时间戳
    timeline = {'frames': [{
        'timestamp': 0,
        'participantFrames': {},
        'events': [{'type': 'CHAMPION_KILL', 'timestamp': 137500,
                    'killerId': 1, 'victimId': 6}],
    }]}

    parsed = parseTimeline(timeline)
    first = parsed['marks'][0] if parsed['marks'] else {}
    check('首杀节点带毫秒时间戳', first.get('t') == 137500, first)
    check('首杀节点显示 02:17', formatClock(first.get('t')) == '02:17',
          formatClock(first.get('t')))

    rows = [{'participantId': 1, 'puuid': 'p1', 'name': 'A'},
            {'participantId': 6, 'puuid': 'p6', 'name': 'B'}]
    events, _ = buildEvents(parsed, rows)
    check('事件带毫秒时间戳', bool(events) and events[0].get('t') == 137500,
          events[:1])

    from app.components.review_widgets import _clockOf

    check('有 t 用 mm:ss', _clockOf(events[0]) == '02:17',
          _clockOf(events[0]))
    check('没 t 退回 N′', _clockOf({'minute': 3}) == '3′',
          _clockOf({'minute': 3}))

    series = parsed['series']
    check('曲线帧间隔说明：每帧只有分钟级（series 点按分钟编号）',
          all('minute' in point for point in series))


def testTimeline():
    parsed = parseTimeline(makeTimeline())

    check('时间轴可用', parsed['available'] is True)
    check('每分钟一个点', len(parsed['series']) == 5, len(parsed['series']))

    first = parsed['series'][0]
    check('每个点有双边经济与差值',
          {'minute', 'blue', 'red', 'delta'} <= set(first), sorted(first))
    check('蓝方经济领先时 delta > 0', parsed['series'][-1]['delta'] > 0,
          parsed['series'][-1])

    labels = {mark['label']: mark for mark in parsed['marks']}
    check('记到首杀', labels.get('首杀', {}).get('minute') == 1, labels.keys())
    check('首杀在蓝方',
          labels.get('首杀', {}).get('side') == 'blue' or
          labels.get('首杀', {}).get('teamId') == 100)
    check('记到首塔', labels.get('首塔', {}).get('minute') == 9)
    check('记到首龙', labels.get('首龙', {}).get('minute') == 15)
    check('记到团灭', '团灭' in labels, sorted(labels))
    check('团灭只记第一波', len([m for m in parsed['marks']
                                 if m['label'] == '团灭']) == 1)

    empty = parseTimeline(None)
    check('没有时间轴时不抛异常', empty['available'] is False
          and empty['series'] == [] and empty['marks'] == [])


def testReview():
    review = buildReview(makeDetail(), makeTimeline(), 'puuid-2')

    check('局号带过来', review['gameId'] == 42)
    check('时长按分钟', review['minutes'] == 30, review['minutes'])
    check('胜负读 teams', review['win'] is True)
    check('击杀双边都有',
          review['kills']['blue'] > 0 and review['kills']['red'] > 0,
          review['kills'])
    check('经济双边都有',
          review['gold']['blue'] > review['gold']['red'], review['gold'])
    check('目标物有塔/龙', review['objectives']['blue'].get('tower', 0) >= 1
          and review['objectives']['blue'].get('dragon', 0) >= 1,
          review['objectives'])
    check('认出我在哪一行', (review['me'] or {}).get('puuid') == 'puuid-2',
          review['me'])

    mvp = review['mvp'] or ''
    best = max(review['blue'] + review['red'], key=lambda r: r['score'])
    check('MVP 是十个人里分最高的', mvp == best.get('puuid'),
          (mvp, best.get('puuid')))
    check('每队都标了名次', all(row['rank'] >= 1 for row in review['blue']))
    check('时间轴到位', review['timelineAvailable'] is True)

    # 缺时间轴：只降级曲线，表格照出
    fallback = buildReview(makeDetail(), None, 'puuid-1')
    check('没时间轴也能出复盘', fallback['timelineAvailable'] is False
          and len(fallback['blue']) == 5 and fallback['series'] == [])
    check('没时间轴时胜负/击杀还在',
          fallback['win'] is True and fallback['kills']['blue'] > 0)


def testPhases():
    """时间树：三段齐全、段头人头数是全量、目标事件不被击杀挤掉"""
    review = buildReview(makeDetail(), makeTimeline(), 'puuid-2')
    phases = review.get('phases') or []

    check('时间树分三段', len(phases) == 3, [p['label'] for p in phases])
    check('段标签是三段式',
          [p['label'] for p in phases] == ['0–10 分', '10–20 分', '20 分以后'],
          [p['label'] for p in phases])

    from app.lol.review import parseTimeline

    parsedKills = parseTimeline(makeTimeline())['kills']
    totalKills = sum(p['killCount'] for p in phases)
    check('段头人头数加起来等于时间轴里的击杀',
          totalKills == len(parsedKills),
          (totalKills, len(parsedKills)))

    check('每段都有条目', all(p['entries'] for p in phases),
          [len(p['entries']) for p in phases])

    # 目标事件必须能出现在时间树里（被逐条截断时优先保留）
    kinds = {e['kind'] for p in phases for e in p['entries']}
    check('目标事件进了时间树', bool(kinds & {'building', 'monster'}), kinds)

    # 普通击杀压缩：同一分钟不到三个人头的普通击杀不进时间树
    from app.lol.review import phaseBuckets

    fake = {
        'kills': [
            {'minute': 3, 'x': 0, 'y': 0, 'killerId': 1, 'victimId': 2,
             'assists': [], 'teamId': 100, 'solo': False},
            {'minute': 3, 'x': 0, 'y': 0, 'killerId': 1, 'victimId': 3,
             'assists': [], 'teamId': 100, 'solo': False},
            {'minute': 5, 'x': 0, 'y': 0, 'killerId': 4, 'victimId': 5,
             'assists': [], 'teamId': 100, 'solo': True},
        ],
        'objectives': [],
    }

    buckets = phaseBuckets(fake, [])
    entries = buckets[0]['entries']
    check('两个人头的一分钟不算团战',
          all(e['minute'] != 3 for e in entries), entries)
    check('单杀照常保留',
          any(e['minute'] == 5 and e['solo'] for e in entries), entries)
    check('过滤不影响段头人头数', buckets[0]['killCount'] == 3,
          buckets[0]['killCount'])


def testKillMap():
    """人头分布：九宫格、总量对得上、越界点位进 unknown"""
    review = buildReview(makeDetail(), makeTimeline(), 'puuid-2')
    heat = review.get('killMap') or {}

    check('九宫格齐', len(heat.get('cells') or []) == 9, len(heat.get('cells')))
    from app.lol.review import parseTimeline

    parsedKills = parseTimeline(makeTimeline())['kills']
    check('总人头对得上',
          heat.get('total') == len(parsedKills),
          (heat.get('total'), len(parsedKills)))

    cells = heat.get('cells') or []
    check('格内 blue + red 之和等于 count',
          all(c['blue'] + c['red'] == c['count'] for c in cells), cells)
    check('格子数加起来等于总量',
          sum(c['count'] for c in cells) + heat.get('unknown', 0)
          == heat.get('total'))

    from app.lol.review import killDistribution

    edge = killDistribution([
        {'x': 0, 'y': 0, 'teamId': 100},
        {'x': 14999, 'y': 14999, 'teamId': 200},
        {'x': -1, 'y': 0, 'teamId': 100},
    ])
    check('越界点位进 unknown',
          edge['total'] == 3 and edge['unknown'] == 1,
          (edge['total'], edge['unknown']))
    # (0, 0) 是左下角 → 第一列最后一行
    check('左下角那格归蓝方', edge['cells'][6]['blue'] == 1, edge['cells'][6])
    # (14999, 14999) 是右上角 → 最后一列第一行
    check('右上角那格归红方', edge['cells'][2]['red'] == 1, edge['cells'][2])


def testMonsterNames():
    """LCU 的龙种带 _DRAGON 后缀（EARTH_DRAGON），以前直接查表查不到 → 只显示「龙」"""
    from app.lol.review import _monsterText

    check('地龙', _monsterText({'monsterType': 'DRAGON',
                                 'monsterSubType': 'EARTH_DRAGON'}) == '地龙',
          _monsterText({'monsterType': 'DRAGON',
                        'monsterSubType': 'EARTH_DRAGON'}))
    check('海克斯龙', _monsterText({'monsterType': 'DRAGON',
                                    'monsterSubType': 'HEXTECH_DRAGON'})
          == '海克斯龙', '')
    check('不带后缀的老数据仍认',
          _monsterText({'monsterType': 'DRAGON',
                        'monsterSubType': 'FIRE'}) == '火龙', '')
    check('未知龙种回落为「龙」',
          _monsterText({'monsterType': 'DRAGON',
                        'monsterSubType': 'MYSTERY'}) == '龙', '')

    # 曲线要带每一帧真实时间戳（悬停显示 mm:ss，帧只有分钟级时也给整分）
    parsed = parseTimeline(makeTimeline())
    check('曲线带帧时间戳', parsed['series'][0].get('t') == 0
          and parsed['series'][1].get('t') == 60000,
          parsed['series'][:2])
    check('逐人帧也带时间戳',
          any(point.get('t') == 60000
              for point in (parsed.get('players') or {}).get(1) or []),
          (parsed.get('players') or {}).get(1))


def main():
    print('== 时长与摊平 ==')
    testDuration()
    print('== 占比与评分 ==')
    testShares()
    print('== 时间轴与节点 ==')
    testSeconds()
    testMonsterNames()
    testTimeline()
    print('== 复盘整体 ==')
    testReview()
    print('== 时间树 ==')
    testPhases()
    print('== 人头分布 ==')
    testKillMap()

    print()
    if _failures:
        print(f'{len(_failures)} 项失败: {_failures}')
        sys.exit(1)

    print('赛后复盘回归全部通过')


if __name__ == '__main__':
    main()
