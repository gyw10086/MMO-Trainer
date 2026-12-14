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


def formatClock(ms) -> str:
    """毫秒时间戳 -> `mm:ss`

    时间轴里的**事件**带的是毫秒时间戳，能精确到秒；但**曲线**（经济 / 经验）
    只有客户端每分钟一帧的采样点，别再拿它假装秒级 —— 所以秒只在事件上用。
    """
    total = max(0, int((ms or 0) // 1000))
    return f'{total // 60:02d}:{total % 60:02d}'


# 地图空间的边长：LCU 的 position 是 0–15000 的方形坐标
MAP_SPAN = 15000.0


def mapPoint(x, y):
    """游戏坐标 -> 图上的归一化坐标（u 向右、v 向下）

    蓝方基地在左下、红方在右上，所以 y 要翻过来；越界一律返回 None，
    让调用方把人头记进 unknown，而不是钉到边角上。
    """
    if x is None or y is None:
        return None

    if not (0 <= x < MAP_SPAN and 0 <= y < MAP_SPAN):
        return None

    return {'u': x / MAP_SPAN, 'v': 1.0 - y / MAP_SPAN}


def _positionOf(participant) -> str:
    """这一局的真实分路（TOP/JUNGLE/MIDDLE/BOTTOM/UTILITY）

    `timeline.lane/role` 是 S5 时代字段，实测大量 NONE / 错标（红方辅助被标成
    JUNGLE）。所以复用 `positions` 那套判路：惩戒=打野、辅助装=辅助、再退回
    lane+role；不猜上单/中单。判定不了返回 ''。
    """
    try:
        from app.lol.positions import resolveOne
        return resolveOne(participant)
    except Exception:
        return ''


def sgpPositions(game) -> dict:
    """从 SGP 原始对局里取十人的官方分路，返回 `{puuid: position}`

    LCU 结算接口的 `timeline.lane/role` 是废弃字段，实测同一边能出现两个
    中单、辅助被标成打野。SGP 的 `teamPosition` 才是官方口径（`positions`
    模块也拿它当权威值），但复盘要的是**十个人**的分路，不能只用已缓存
    的那一条 —— 所以由调用方把这一局的 SGP 原始数据交给这里。
    """
    try:
        from app.lol.positions import fromSGP
    except Exception:
        return {}

    result = {}

    for participant in (game or {}).get('participants') or []:
        if not isinstance(participant, dict):
            continue

        puuid = participant.get('puuid') or ''

        if not puuid:
            continue

        lane = fromSGP(participant)

        if lane:
            result[puuid] = lane

    return result


def flattenParticipants(detail, durationSec: int = 0, positions=None) -> list:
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
    known = positions or {}

    rows = []
    fallback = max(1, int(durationSec or 0))

    for participant in detail.get('participants') or []:
        stats = participant.get('stats') or {}
        player = identities.get(participant.get('participantId')) or {}
        lane = participant.get('timeline') or {}
        puuid = player.get('puuid') or ''

        row = {
            'participantId': participant.get('participantId'),
            'teamId': participant.get('teamId') or 0,
            'championId': participant.get('championId') or 0,
            'spell1Id': participant.get('spell1Id') or 0,
            'spell2Id': participant.get('spell2Id') or 0,
            'lane': lane.get('lane') or '',
            'role': lane.get('role') or '',
            'position': known.get(puuid) or _positionOf(participant),
            'puuid': puuid,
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


# 龙种：16.24 有六种，海克斯/化学龙是这两年新加的，别漏
DRAGON_NAMES = {
    'AIR': '风龙',
    'EARTH': '地龙',
    'FIRE': '火龙',
    'WATER': '水龙',
    'HEXTECH': '海克斯龙',
    'CHEMTECH': '化学龙',
    'ELDER': '远古龙',
}

MONSTER_NAMES = {
    'RIFTHERALD': '先锋',
    'BARON_NASHOR': '大龙',
    'HORDE': '虚空巢虫',
}

TOWER_NAMES = {
    'OUTER_TURRET': '外塔',
    'INNER_TURRET': '二塔',
    'BASE_TURRET': '高地塔',
    'NEXUS_TURRET': '门牙',
}

LANE_NAMES = {'TOP_LANE': '上', 'MID_LANE': '中', 'BOT_LANE': '下'}


def _opposite(teamId) -> int:
    return RED_TEAM if teamId == BLUE_TEAM else BLUE_TEAM


def _monsterText(event) -> str:
    """一条史诗野怪的短文案：龙给龙种，其它给名字"""
    monster = event.get('monsterType') or ''
    subType = event.get('monsterSubType') or ''

    if monster == 'DRAGON':
        # LCU 的 monsterSubType 是「EARTH_DRAGON」这种，表里存的是「EARTH」
        return DRAGON_NAMES.get(subType.replace('_DRAGON', ''), '龙')

    return MONSTER_NAMES.get(monster, '野怪')


def _buildingText(event) -> str:
    """建筑被推：塔给「中二塔」这种，水晶单说"""
    if event.get('buildingType') == 'INHIBITOR_BUILDING':
        return LANE_NAMES.get(event.get('laneType') or '', '') + '水晶'

    lane = LANE_NAMES.get(event.get('laneType') or '', '')
    tower = TOWER_NAMES.get(event.get('towerType') or '', '塔')

    return f'{lane}{tower}'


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
                't': found,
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
        return {'series': [], 'players': {}, 'marks': [],
                'available': False}

    events = []
    series = []
    # 逐人的每分钟经济/经验：过滤到「打野对位」「只看某人」时曲线要换成
    # 这几个人的差，而不是继续画两队总量（帧里本来就有每个 pid 的数）
    players = {}

    for frame in frames:
        events.extend(frame.get('events') or [])

        blue = 0
        red = 0
        xpBlue = 0
        xpRed = 0

        for pid, state in (frame.get('participantFrames') or {}).items():
            try:
                participantId = int(pid)
            except (TypeError, ValueError):
                participantId = int(state.get('participantId') or 0)

            gold = state.get('totalGold') or 0
            xp = state.get('xp') or 0

            if 1 <= participantId <= 10:
                players.setdefault(participantId, []).append({
                    'minute': int(round((frame.get('timestamp') or 0) / 60_000)),
                    't': frame.get('timestamp') or 0,
                    'gold': gold,
                    'xp': xp,
                })

            if 1 <= participantId <= 5:
                blue += gold
                xpBlue += xp
            elif 6 <= participantId <= 10:
                red += gold
                xpRed += xp

        minute = int(round((frame.get('timestamp') or 0) / 60_000))
        series.append({'minute': minute, 't': frame.get('timestamp') or 0,
                       'blue': blue, 'red': red,
                       'delta': blue - red, 'xpBlue': xpBlue, 'xpRed': xpRed,
                       'xpDelta': xpBlue - xpRed})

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
            't': event.get('timestamp') or 0,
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
    marks.sort(key=lambda mark: (mark.get('t') or mark['minute'] * 60_000))

    # 时间树要两类条目：谁杀了谁（带坐标，能画人头分布），以及拿到了什么
    kills = []
    objectives = []

    for event in events:
        etype = event.get('type')
        minute = int((event.get('timestamp') or 0) // 60_000)

        if etype == 'CHAMPION_KILL':
            position = event.get('position') or {}
            assists = list(event.get('assistingParticipantIds') or [])

            kills.append({
                'id': f'k{len(kills)}',
                't': event.get('timestamp') or 0,
                'minute': minute,
                'x': position.get('x') or 0,
                'y': position.get('y') or 0,
                'killerId': event.get('killerId') or 0,
                'victimId': event.get('victimId') or 0,
                'assists': assists,
                'teamId': _killTeam(event),
                # 单杀：没有助攻，也不是野怪/塔补的刀（killerId 为 0 是处决）
                'solo': not assists and bool(event.get('killerId')),
            })
        elif etype == 'ELITE_MONSTER_KILL':
            teamId = event.get('killerTeamId') or event.get('teamId') or BLUE_TEAM
            position = event.get('position') or {}

            objectives.append({
                'id': f'o{len(objectives)}',
                't': event.get('timestamp') or 0,
                'minute': minute,
                'kind': 'monster',
                'side': _sideOf(teamId),
                'text': _monsterText(event),
                'monster': event.get('monsterType') or '',
                'subType': event.get('monsterSubType') or '',
                'x': position.get('x') or 0,
                'y': position.get('y') or 0,
                'killerId': event.get('killerId') or 0,
            })
        elif etype == 'BUILDING_KILL':
            # teamId 是「被推的一方」，所以归属是它的反面
            position = event.get('position') or {}

            objectives.append({
                'id': f'o{len(objectives)}',
                't': event.get('timestamp') or 0,
                'minute': minute,
                'kind': 'building',
                'side': _sideOf(_opposite(event.get('teamId'))),
                'text': _buildingText(event),
                'building': event.get('buildingType') or '',
                'tower': event.get('towerType') or '',
                'lane': event.get('laneType') or '',
                'x': position.get('x') or 0,
                'y': position.get('y') or 0,
                'killerId': event.get('killerId') or 0,
                'victimTeamId': event.get('teamId') or 0,
            })

    return {
        'series': series,
        'players': players,
        'marks': marks,
        'kills': kills,
        'objectives': objectives,
        'available': True,
    }


def buildEvents(parsed, rows) -> tuple:
    """时间轴 -> 一条条「可点的事件」+ 按玩家反查的索引

    UI 那边是四处联动（小地图 / 曲线 / 事件条 / 表格），所以事件必须带上
    三样东西：归一化坐标、参与者的 puuid、以及稳定的 id。
    """
    players = {row.get('participantId'): row for row in rows}
    events = []

    for kill in parsed.get('kills') or []:
        killer = players.get(kill.get('killerId')) or {}
        victim = players.get(kill.get('victimId')) or {}
        participants = []

        for pid in [kill.get('killerId'), kill.get('victimId')] + list(
                kill.get('assists') or []):
            row = players.get(pid) or {}
            puuid = row.get('puuid')

            if puuid and puuid not in participants:
                participants.append(puuid)

        events.append({
            'id': kill.get('id'),
            'kind': 'kill',
            'minute': kill.get('minute') or 0,
            't': kill.get('t') or 0,
            'side': _sideOf(kill.get('teamId')),
            'text': f"{killer.get('name') or '?'} → {victim.get('name') or '?'}",
            'solo': bool(kill.get('solo')),
            'map': mapPoint(kill.get('x'), kill.get('y')),
            'participants': participants,
            'killer': killer.get('puuid') or '',
            'victim': victim.get('puuid') or '',
        })

    for objective in parsed.get('objectives') or []:
        killer = players.get(objective.get('killerId')) or {}
        participants = [killer['puuid']] if killer.get('puuid') else []

        events.append({
            'id': objective.get('id'),
            'kind': 'objective',
            'sub': 'monster' if objective.get('kind') == 'monster' else 'building',
            'minute': objective.get('minute') or 0,
            't': objective.get('t') or 0,
            'side': objective.get('side'),
            'text': objective.get('text') or '',
            'solo': False,
            'map': mapPoint(objective.get('x'), objective.get('y')),
            'participants': participants,
            'killer': killer.get('puuid') or '',
            'victim': '',
        })

    events.sort(key=lambda item: (item['t'], item['kind'] != 'objective'))

    byPlayer = {}

    for event in events:
        for puuid in event['participants']:
            byPlayer.setdefault(puuid, []).append(event['id'])

    return events, byPlayer


def buildReview(detail, timeline, puuid='', positions=None) -> dict:
    """复盘卡的全部数据

    `puuid` 用来标记「我」在哪一行；传空也能出卡，只是没有「你」这个高亮。
    """
    rows = flattenParticipants(detail or {},
                               durationSec=(detail or {}).get('gameDuration') or 0,
                               positions=positions)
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

    events, byPlayer = buildEvents(parsed, rows)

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
        'playerSeries': parsed.get('players') or {},
        'marks': parsed['marks'],
        'timelineAvailable': parsed['available'],
        'phases': phaseBuckets(parsed, parsed['series']),
        'killMap': killDistribution(parsed.get('kills') or []),
        'fights': fightBands(parsed.get('kills') or []),
        'events': events,
        'byPlayer': byPlayer,
        'firstBlood': bool(me.get('firstBloodKill')) if me else False,
    }


PHASE_LABELS = ('0–10 分', '10–20 分', '20 分以后')
PHASE_EDGES = (0, 10, 20, 10_000)


def phaseBuckets(parsed, series) -> list:
    """时间树：把击杀与目标按早中晚三段归一

    「时间树」看的不是流水账，而是「哪一段开始崩」：每段给出条目和段末经济差，
    三段一比就知道是十分钟就落后、还是二十分钟被翻。
    """
    kills = parsed.get('kills') or []
    objectives = parsed.get('objectives') or []
    phases = []

    # 一局有二十多个击杀，全铺出来就是流水账。时间树只留「值得看一眼」的：
    # 单杀、同一分钟三杀以上的团战、以及所有目标事件。总量还是放在段头。
    perMinute = {}

    for kill in kills:
        perMinute[kill['minute']] = perMinute.get(kill['minute'], 0) + 1

    for index, label in enumerate(PHASE_LABELS):
        start, end = PHASE_EDGES[index], PHASE_EDGES[index + 1]
        entries = []

        for kill in kills:
            if start <= kill['minute'] < end:
                if not kill['solo'] and perMinute.get(kill['minute'], 0) < 3:
                    continue

                entries.append({
                    'kind': 'kill',
                    'minute': kill['minute'],
                    'side': _sideOf(kill['teamId']),
                    'solo': kill['solo'],
                    'killerId': kill['killerId'],
                    'victimId': kill['victimId'],
                })

        for obj in objectives:
            if start <= obj['minute'] < end:
                entries.append({
                    'kind': obj['kind'],
                    'minute': obj['minute'],
                    'side': obj['side'],
                    'text': obj['text'],
                })

        entries.sort(key=lambda item: item['minute'])

        delta = 0

        for point in series or []:
            if point.get('minute', 0) <= end:
                delta = point.get('delta') or 0

        phases.append({
            'label': label,
            'start': start,
            'end': end,
            'entries': entries,
            'delta': delta,
            # 段头的「N 个人头」是这一段的总量，不是过滤后剩几条
            'killCount': sum(1 for k in kills if start <= k['minute'] < end),
        })

    return phases


def killDistribution(kills) -> dict:
    """人头分布：把击杀坐标摊到 3x3 的九个区域

    没有小地图底图也能看出「上半区还是下半区更惨」—— 坐标按 5000 一格切，
    蓝方基地在左下、红方在右上，所以九宫格的方向和地图一致。
    """
    cells = [{'count': 0, 'blue': 0, 'red': 0, 'row': index // 3,
              'col': index % 3} for index in range(9)]
    unknown = 0

    for kill in kills:
        x = kill.get('x')
        y = kill.get('y')

        # 坐标是 0–15000 的地图空间；(0, 0) 是左下角，是合法点
        if x is None or y is None or not (0 <= x < 15000 and 0 <= y < 15000):
            unknown += 1
            continue

        col = 0 if x < 5000 else (1 if x < 10000 else 2)
        # y 越大越靠上，画出来的九宫格第一行才是「上」
        row = 2 - (0 if y < 5000 else (1 if y < 10000 else 2))
        cell = cells[row * 3 + col]
        cell['count'] += 1
        cell[_sideOf(kill.get('teamId'))] += 1

    return {'cells': cells, 'total': len(kills), 'unknown': unknown}


def fightBands(kills, window: int = 2, threshold: int = 4) -> list:
    """团战窗口：每 window 分钟内掉的人头明显多于平时，就算一波

    一开始用「≥3 就算」，30 分钟 59 人头的局几乎每个窗口都过线，
    曲线底下会连成一条实线，反而看不出哪几波才是真的打团。
    现在按「均值 + 半倍标准差」抬门槛，至少 4 个、最多留 6 波。
    """
    kills = kills or []

    if not kills:
        return []

    buckets = {}

    for kill in kills:
        minute = int(kill.get('minute') or 0)
        start = minute - minute % window
        buckets[start] = buckets.get(start, 0) + 1

    counts = list(buckets.values())
    mean = sum(counts) / len(counts)
    spread = (sum((count - mean) ** 2 for count in counts) / len(counts)) ** 0.5
    cut = max(threshold, mean + spread * 0.5)

    picked = [(start, count) for start, count in sorted(buckets.items())
              if count >= cut]

    if not picked:
        # 一场打完都没打出「比平时更密」的窗口就别硬凑：宁可空着，
        # 也别把两分钟 2 个人的对拼说成团战
        start, count = max(buckets.items(), key=lambda item: item[1])

        if count >= threshold:
            picked = [(start, count)]

    return [{'minute': start, 'count': count}
            for start, count in picked[:6]]
