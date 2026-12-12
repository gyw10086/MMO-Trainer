# coding:utf-8
"""赛后复盘的数据层：把一局 + 它的时间轴，整理成一张「复盘卡」

数据来自两个只读接口：

* `GET /lol-match-history/v1/games/{gameId}` —— 结算数据（十人 stats、队伍目标数）
* `GET /lol-match-history/v1/game-timelines/{gameId}` —— 每分钟一帧
  （`participantFrames` 给经济/等级，`events` 给击杀、建筑、野怪）

实测（2026-12 国服）：timeline 32 帧 ≈ 32 分钟一局，90KB，事件 105 条：击杀 81、
建筑 16、野怪 8。所以「首杀 / 首塔 / 首龙 / 男爵 / 团灭」这些节点**是真数据**，
不是估算出来的。

## 为什么经济曲线按「每分钟一帧」而不是按事件重采样

帧本身就是每分钟一次，按事件插值只会在没有事件的空档里画出一条假曲线。
玩家看曲线是为了找「什么时候被反超」，不是要地图上的精确坐标。

## 为什么团灭窗口取 45 秒

一次团战从开团到收尾，实测中位数 18~25 秒；45 秒能覆盖「追到二塔继续杀」的
追击阶段，又不会把「上路刚打完、下路又开」的两波算成一次。
"""

TAG = 'Review'

# 队伍 id -> 侧
BLUE_TEAM = 100
RED_TEAM = 200

MONSTER_LABELS = {
    'DRAGON': '小龙',
    'BARON': '男爵',
    'RIFTHERALD': '峡谷先锋',
    'HORDE': '虚空巢虫',
    'ATAKHAN': '阿塔坎',
    'ELDER': '远古龙',
}

# 一帧里要捞到玩家行里的字段
STAT_KEYS = (
    'kills', 'deaths', 'assists', 'goldEarned', 'totalMinionsKilled',
    'neutralMinionsKilled', 'totalDamageDealtToChampions', 'totalDamageTaken',
    'visionScore', 'champLevel', 'timePlayed', 'doubleKills', 'tripleKills',
    'quadraKills', 'pentaKills', 'firstBloodKill', 'firstBloodAssist',
    'turretKills', 'inhibitorKills', 'gameEndedInEarlySurrender',
    'largestMultiKill',
)

# 团灭的判定窗口
ACE_WINDOW = 45_000
# 团灭要死满几个人（大乱斗也按 5 人算，宁可漏报）
ACE_COUNT = 5


def _sideOf(teamId) -> str:
    return 'blue' if teamId == BLUE_TEAM else 'red'


def flattenParticipants(detail, durationSec: int = 0) -> list:
    """把 LCU 的结算 detail 摊平成「一行一个玩家」

    LCU 的 stats 是嵌套的（`participant['stats']['kills']`），而项目里其它地方
    （`player_stats.participantOf`）都按扁平字段读。这里一次性摊平，后面所有
    计算都只认扁平字段，避免两套取数口径。

    `durationSec` 取自 detail 根的 `gameDuration`：LCU 的 participant stats 里
    **没有** `timePlayed`（Riot Match v5 才有），照 stats 算时长会全部落到 0，
    评分全变 0 —— 这是这个接口最容易踩的坑。
    """
    identities = {item.get('participantId'): (item.get('player') or {})
                  for item in detail.get('participantIdentities') or []}

    rows = []
    fallback = max(1, int(durationSec or 0))

    for participant in detail.get('participants') or []:
        stats = participant.get('stats') or {}
        player = identities.get(participant.get('participantId')) or {}
        lane = participant.get('timeline') or {}

        row = {
            'participantId': participant.get('participantId'),
            'teamId': participant.get('teamId') or 0,
            'championId': participant.get('championId') or 0,
            'spell1Id': participant.get('spell1Id') or 0,
            'spell2Id': participant.get('spell2Id') or 0,
            'lane': lane.get('lane') or '',
            'role': lane.get('role') or '',
            'puuid': player.get('puuid') or '',
            'name': player.get('gameName') or player.get('summonerName') or '',
            'tagLine': player.get('tagLine') or '',
            'profileIcon': player.get('profileIcon') or 0,
            'items': [stats.get(f'item{i}') or 0 for i in range(7)],
            'win': bool(stats.get('win')),
        }

        for key in STAT_KEYS:
            row[key] = stats.get(key) or 0

        row['farm'] = (row['totalMinionsKilled'] or 0) + (row['neutralMinionsKilled'] or 0)
        row['durationSec'] = int(row.get('timePlayed') or fallback)
        row['minutes'] = max(1.0, row['durationSec'] / 60.0)

        rows.append(row)

    return rows


def _shareOf(row, mates, key) -> float:
    total = sum(mate.get(key) or 0 for mate in mates)

    return (row.get(key) or 0) / total if total > 0 else 0.0


def teamOf(rows, teamId) -> list:
    return [row for row in rows if row.get('teamId') == teamId]


def scoredRows(rows) -> list:
    """给某一队的 5 行算占比与评分，按评分从高到低

    评分复用 `tools.gameScore` —— 逐场行里显示的就是这个数，复盘里必须一致，
    否则同一个人在同一局的「12 行列表」和「复盘卡」里出现两个分。
    """
    from app.lol.tools import gameScore

    if not rows:
        return []

    teamKills = sum(row.get('kills') or 0 for row in rows)
    teamDamage = sum(row.get('totalDamageDealtToChampions') or 0 for row in rows)
    teamTaken = sum(row.get('totalDamageTaken') or 0 for row in rows)
    teamGold = sum(row.get('goldEarned') or 0 for row in rows)

    result = []

    for row in rows:
        item = dict(row)
        participants = (row.get('kills') or 0) + (row.get('assists') or 0)
        item['killParticipation'] = (participants / teamKills) if teamKills else 0.0
        item['damageShare'] = _shareOf(row, rows, 'totalDamageDealtToChampions')
        item['takenShare'] = _shareOf(row, rows, 'totalDamageTaken')
        item['goldShare'] = (row.get('goldEarned') or 0) / teamGold if teamGold else 0.0
        item['score'] = gameScore(
            row.get('kills') or 0,
            row.get('deaths') or 0,
            row.get('assists') or 0,
            row.get('totalDamageDealtToChampions') or 0,
            row.get('farm') or 0,
            int(row.get('durationSec') or 0),
        )
        result.append(item)

    result.sort(key=lambda item: (item.get('score') or 0, item.get('kills') or 0),
                reverse=True)

    for index, item in enumerate(result, 1):
        item['rank'] = index

    return result


def _firstWhere(events, predicate):
    for event in events:
        if predicate(event):
            return event

    return None


def _aceMarks(events) -> list:
    """团灭：同一边 45 秒内死满 5 个人

    只在第一次发生时记一笔 —— 「连续被团灭」在复盘里最该看的是第一波，
    后面几波往往是同一波崩盘的余波。
    """
    kills = [event for event in events if event.get('type') == 'CHAMPION_KILL']
    kills.sort(key=lambda event: event.get('timestamp') or 0)

    marks = []

    for sideTeam in (BLUE_TEAM, RED_TEAM):
        # 这一边阵亡的时间点
        deaths = [(event.get('timestamp') or 0, event.get('victimId') or 0,
                   event.get('killerId') or 0)
                  for event in kills
                  if _victimTeam(event) == sideTeam]

        found = None

        for index in range(len(deaths)):
            window = [item for item in deaths[index:]
                      if item[0] - deaths[index][0] <= ACE_WINDOW]

            if len(window) >= ACE_COUNT:
                found = window[-1][0]
                break

        if found is not None:
            marks.append({
                'minute': int(found // 60_000),
                'teamId': sideTeam,
                'label': '团灭',
                'side': _sideOf(sideTeam),
                'heavy': True,
            })

    return marks


# 击杀事件的 victimId 是 participantId（1..10），要么查表，要么按 1..5 蓝 / 6..10 红
def _victimTeam(event) -> int:
    victimId = event.get('victimId') or 0

    if 1 <= victimId <= 5:
        return BLUE_TEAM

    if 6 <= victimId <= 10:
        return RED_TEAM

    return 0


def _killTeam(event) -> int:
    killerId = event.get('killerId') or 0

    if 1 <= killerId <= 5:
        return BLUE_TEAM

    if 6 <= killerId <= 10:
        return RED_TEAM

    return 0


def parseTimeline(timeline) -> dict:
    """时间轴 -> 经济曲线 + 关键节点

    返回：
    * `series`: [{'minute', 'blue', 'red', 'delta'}]，delta 是蓝减红
    * `marks`:  [{'minute', 'side', 'teamId', 'label'}]，按分钟升序
    * `available`: 有没有拿到 timeline（拿不到时 UI 要能体面降级）
    """
    frames = (timeline or {}).get('frames') or []

    if not frames:
        return {'series': [], 'marks': [], 'available': False}

    events = []
    series = []

    for frame in frames:
        events.extend(frame.get('events') or [])

        blue = 0
        red = 0

        for pid, state in (frame.get('participantFrames') or {}).items():
            try:
                participantId = int(pid)
            except (TypeError, ValueError):
                participantId = int(state.get('participantId') or 0)

            gold = state.get('totalGold') or 0

            if 1 <= participantId <= 5:
                blue += gold
            elif 6 <= participantId <= 10:
                red += gold

        minute = int(round((frame.get('timestamp') or 0) / 60_000))
        series.append({'minute': minute, 'blue': blue, 'red': red,
                       'delta': blue - red})

    events.sort(key=lambda event: event.get('timestamp') or 0)

    marks = []
    seen = set()

    def add(event, label, heavy=False):
        if not event or label in seen:
            return

        seen.add(label)
        teamId = _killTeam(event) or (event.get('teamId') or BLUE_TEAM)

        marks.append({
            'minute': int((event.get('timestamp') or 0) // 60_000),
            'teamId': teamId,
            'side': _sideOf(teamId),
            'label': label,
            'heavy': heavy,
        })

    add(_firstWhere(events, lambda e: e.get('type') == 'CHAMPION_KILL'), '首杀')
    add(_firstWhere(
        events, lambda e: (e.get('type') == 'BUILDING_KILL'
                           and e.get('buildingType') == 'TOWER_BUILDING')), '首塔')
    add(_firstWhere(
        events, lambda e: (e.get('type') == 'ELITE_MONSTER_KILL'
                           and e.get('monsterType') == 'DRAGON')), '首龙')
    add(_firstWhere(
        events, lambda e: (e.get('type') == 'ELITE_MONSTER_KILL'
                           and e.get('monsterType') == 'RIFTHERALD')), '首先锋')
    add(_firstWhere(
        events, lambda e: (e.get('type') == 'ELITE_MONSTER_KILL'
                           and e.get('monsterType') == 'BARON')), '首男爵')
    add(_firstWhere(
        events, lambda e: (e.get('type') == 'BUILDING_KILL'
                           and e.get('buildingType') == 'INHIBITOR_BUILDING')), '首水晶')

    marks.extend(_aceMarks(events))
    marks.sort(key=lambda mark: mark['minute'])

    return {'series': series, 'marks': marks, 'available': True}


def buildReview(detail, timeline, puuid='') -> dict:
    """复盘卡的全部数据

    `puuid` 用来标记「我」在哪一行；传空也能出卡，只是没有「你」这个高亮。
    """
    rows = flattenParticipants(detail or {},
                               durationSec=(detail or {}).get('gameDuration') or 0)
    parsed = parseTimeline(timeline)

    blue = scoredRows(teamOf(rows, BLUE_TEAM))
    red = scoredRows(teamOf(rows, RED_TEAM))

    teams = {team.get('teamId'): team for team in (detail or {}).get('teams') or []}

    def teamStat(teamId, key):
        return (teams.get(teamId) or {}).get(key) or 0

    me = {}

    for row in blue + red:
        if puuid and row.get('puuid') == puuid:
            me = row
            break

    minutes = 0

    if rows:
        minutes = max(int(round(row.get('minutes') or 0)) for row in rows)

    # MVP 是十人里分最高的，不能只取蓝方第一 —— 输的一方也可能有 9 分的人
    everyone = sorted(blue + red,
                      key=lambda item: (item.get('score') or 0,
                                        item.get('kills') or 0), reverse=True)
    mvp = everyone[0].get('puuid') if everyone else ''

    return {
        'gameId': (detail or {}).get('gameId'),
        'queueId': (detail or {}).get('queueId'),
        'minutes': minutes,
        'blue': blue,
        'red': red,
        'me': me,
        'mvp': mvp,
        'win': bool(me.get('win')) if me else None,
        'kills': {
            'blue': sum(row.get('kills') or 0 for row in blue),
            'red': sum(row.get('kills') or 0 for row in red),
        },
        'gold': {
            'blue': sum(row.get('goldEarned') or 0 for row in blue),
            'red': sum(row.get('goldEarned') or 0 for row in red),
        },
        'objectives': {
            'blue': {
                'tower': teamStat(BLUE_TEAM, 'towerKills'),
                'dragon': teamStat(BLUE_TEAM, 'dragonKills'),
                'baron': teamStat(BLUE_TEAM, 'baronKills'),
                'inhibitor': teamStat(BLUE_TEAM, 'inhibitorKills'),
            },
            'red': {
                'tower': teamStat(RED_TEAM, 'towerKills'),
                'dragon': teamStat(RED_TEAM, 'dragonKills'),
                'baron': teamStat(RED_TEAM, 'baronKills'),
                'inhibitor': teamStat(RED_TEAM, 'inhibitorKills'),
            },
        },
        'series': parsed['series'],
        'marks': parsed['marks'],
        'timelineAvailable': parsed['available'],
        'firstBlood': bool(me.get('firstBloodKill')) if me else False,
    }
