# coding:utf-8
"""把一批原始对局聚合成「一个人的画像」

两个功能共用这一个模块：

* **赛后复盘** —— N = 1，算这一局的四维指标，再跟自己的历史基线比
* **侦查卡** —— N = 20，算连胜连败、位置偏好、英雄熟练度、小号痕迹

所以指标口径只写一遍：同样是「补刀 / 分钟」，赛后和侦查取到的必须是同一个数，
不然同一个人在两处显示两个水平。

## 为什么全部按「每分钟」

一局 18 分钟和一局 42 分钟直接比补刀没有意义。时长差异在两个地方都会害人：
大乱斗本来就比峡谷短一半，被翻盘的长局又天然堆高所有累计值。除掉时长之后
才剩下「这个人的节奏」。

视野维度例外地看 `visionScore / 分钟` 而不是真眼数：`visionScore` 已经把
饰品、控制守卫、排眼都折算进去了，单看 `wardsPlaced` 会漏掉不插眼但一直
排眼的辅助。

## 必须按队列过滤

实测本人最近 20 场是「9 场大乱斗 + 8 场灵活 + 3 场斗魂」，这是常态，不是
个案。大乱斗里 `visionScore` **恒为 0**、`timePlayed` 只有峡谷的一半左右，
混进基线会把视野维直接压到接近 0，然后所有峡谷对局都显示「视野优秀」。

所以 `baselineOf()` 一定带 queue 过滤，`dimsFor()` 也会去掉该队列下无意义的
维度（大乱斗不比视野）。

## 小号判定的尺度

`smurfHint()` 只给「证据 + 可能的解释」，不给「他就是小号」这种结论 ——
一个 30 级胜率 60% 的号，既可能是小号，也可能是一个老玩家换区重开。
判错的代价是冤枉人，所以宁可漏报。

数据来源：SGP SUMMARY 的 participant（156 个字段），**不需要额外请求**。
"""

# 注意：这里**不能**在模块顶层 `from app.lol.positions import fromSGP`。
# 导入链是 `positions → game_data → player_stats → positions`，顶层导入会在
# positions 还没初始化完的时候回头找它，直接 ImportError。所以两个用到
# positions 的地方都改成函数内延迟导入（和 queue_filter 一个路数）。

TAG = 'PlayerStats'

# 四维：键 -> 中文名。顺序就是 UI 里的显示顺序（发育 / 团战 / 视野 / 生存）
DIMENSIONS = (
    ('farm', '发育'),
    ('fight', '团战'),
    ('vision', '视野'),
    ('survive', '生存'),
)

DIM_KEYS = tuple(key for key, _ in DIMENSIONS)
DIM_NAMES = dict(DIMENSIONS)

# 大乱斗家族没有视野可言（visionScore 恒 0），也不存在分路
ARAM_QUEUES = frozenset({450, 2400, 2450})

# 基线窗口：同一队列 + 同一位置取最近多少场
BASELINE_WINDOW = 30

# 算基线至少要几场，低于这个数就不显示「跟历史比」，免得拿 2 场当基准
MIN_BASELINE = 5

# 侦查卡默认看多少场
SCOUT_WINDOW = 20

# 浮层指标块看多少场。比基线窗口小：指标块是「这个人最近什么样」，
# 20 场已经能抹平一两局送人头，再多会让「最近状态」变成「历史平均」
METRIC_WINDOW = 20

# 对局画像标签的最低样本量。卡片最多只放两个角标，宁可少报也不能拿
# 三五场就给人扣「补位 / 绝活 / 闪现异位」的帽子。
TRAIT_MIN_GAMES = 8
ROLE_MAX_SHARE = 0.20
CHAMPION_MIN_GAMES = 3
CHAMPION_MIN_SHARE = 0.30
FLASH_MIN_EACH = 3
FLASH_MIN_MINORITY = 0.20
SOLO_MIN_AVG = 1.2


# ------------------------------------------------------------------ 解包
def innerGame(raw) -> dict:
    """SGP 的一页里每项是 `{'metadata': ..., 'json': <dict 或 str>}`

    三层都可能出现：直接是 dict、外面套一层 `json`、`json` 本身是字符串。
    项目里 `__normalizeMatchlist` 处理过同样的形状，这里再收一遍是因为
    本模块的入口可能是调用方直接塞进来的原始数组（不走那个归一化）。
    """
    game = raw

    if isinstance(game, str):
        try:
            import json
            game = json.loads(game)
        except ValueError:
            return {}

    if isinstance(game, dict) and 'json' in game:
        inner = game['json']

        if isinstance(inner, str):
            try:
                import json
                inner = json.loads(inner)
            except ValueError:
                return {}

        if isinstance(inner, dict):
            game = inner

    return game if isinstance(game, dict) else {}


def participantOf(game, puuid) -> dict:
    """这局里属于 `puuid` 的那一条；不在局里返回 {}

    找不到就返回空是刻意的 —— SGP 的 SUMMARY 偶尔会带上别人的场次
    （观战 / 重连残留），把别人的数据当他的会直接污染基线。
    """
    if not puuid:
        return {}

    for participant in game.get('participants') or []:
        if participant.get('puuid') == puuid:
            return participant

    return {}


# ------------------------------------------------------------------ 指标
def minutesOf(participant) -> float:
    """对局时长（分钟），至少 1 分钟

    投降局可能只有几分钟，除零会把整个基线变成 inf。
    """
    return max(1.0, float((participant or {}).get('timePlayed') or 0) / 60.0)


def metricsOf(participant) -> dict:
    """一局的四维指标 + KDA

    全部是「每分钟」或「比率」，可以跨时长直接比较。
    """
    participant = participant or {}
    minutes = minutesOf(participant)
    played = max(1.0, float(participant.get('timePlayed') or 0))

    farm = ((participant.get('totalMinionsKilled') or 0)
            + (participant.get('neutralMinionsKilled') or 0))
    kills = participant.get('kills') or 0
    deaths = participant.get('deaths') or 0
    assists = participant.get('assists') or 0

    return {
        'farm': farm / minutes,
        'fight': (participant.get('totalDamageDealtToChampions') or 0) / minutes,
        'vision': (participant.get('visionScore') or 0) / minutes,
        'survive': 1.0 - min(1.0, (participant.get('totalTimeSpentDead') or 0)
                             / played),
        'kda': (kills + assists) / max(1, deaths),
        'kills': kills,
        'deaths': deaths,
        'assists': assists,
        'cs': farm,
        'visionScore': participant.get('visionScore') or 0,
        'timePlayed': int(participant.get('timePlayed') or 0),
        'level': int(participant.get('summonerLevel') or 0),
    }


def dimsFor(queueId) -> tuple:
    """这个队列下哪些维度有意义

    大乱斗不算视野：那张图 `visionScore` 恒为 0，不是「视野差」，是「没有视野
    这回事」。把它算进去，所有大乱斗对局都会显示「视野崩盘」。
    """
    if (queueId or 0) in ARAM_QUEUES:
        return tuple(key for key in DIM_KEYS if key != 'vision')

    return DIM_KEYS


def rowsOf(rawGames, puuid, limit=0) -> list:
    """把原始对局数组摊成「这个人的每一局」

    @param limit: 最多取几场；≤ 0 不限量
    @return: [{'gameId', 'queueId', 'win', 'position', 'championId',
               'metrics', 'level'}]，**保持入参顺序**（SGP 是最新在前）
    """
    rows = []

    # 延迟导入，理由见文件头
    from app.lol.positions import fromSGP

    for raw in rawGames or []:
        game = innerGame(raw)

        if not game:
            continue

        me = participantOf(game, puuid)

        if not me:
            continue

        rows.append({
            'gameId': game.get('gameId'),
            'queueId': game.get('queueId') or 0,
            'win': bool(me.get('win')),
            'position': fromSGP(me),
            'championId': int(me.get('championId') or 0),
            'metrics': metricsOf(me),
            'at': game.get('gameCreation') or 0,
        })

        if limit and limit > 0 and len(rows) >= limit:
            break

    return rows


# ------------------------------------------------------------ 浮层指标块
def _teamOf(game, participant) -> list:
    """这局的同一队 5 人

    算不了占比时返回空列表而不是整局：拿整局当分母会把每个人的占比都压到
    「十人份」，比不显示更糟。
    """
    teamId = (participant or {}).get('teamId')

    if teamId is None:
        return []

    return [mate for mate in game.get('participants') or []
            if mate.get('teamId') == teamId]


def _share(participant, mates, key) -> float:
    total = sum(float(mate.get(key) or 0) for mate in mates)

    return (float(participant.get(key) or 0) / total) if total > 0 else 0.0


def metricSummary(rawGames, puuid, window=METRIC_WINDOW) -> dict:
    """近 N 场的核心数据，给玩家卡浮层那块 2×4 指标用

    三件事值得说明：

    1. **按局算完再平均**，不是先加总再除。一局 15 分钟的投降局和一局 40 分钟
       的拉锯局放进同一次除法，会把「每分钟」类指标带偏。
    2. **团队占比要整局 10 人的数据**，所以从原始对局算，不能复用 `summary`
       里已经算好的数字（那边只有本人）。
    3. 缺什么返回 0，不返回 None —— 调用方用 `if metrics['vision']` 判空就够。

    @return: {'games', 'winRate', 'score', 'kda', 'farm', 'vision',
              'damageGold', 'killParticipation', 'damageShare',
              'takenShare', 'goldShare'}
    """
    # 延迟导入：tools 在模块顶层依赖本模块，这里再 import 会成环
    from app.lol.tools import gameScore

    samples = []

    for raw in rawGames or []:
        game = innerGame(raw)
        participant = participantOf(game, puuid)

        if not participant:
            continue

        # 重开/秒退局没有参考价值：时长 0、伤害 0，会把每分钟指标拉成 0
        if (participant.get('gameEndedInEarlySurrender')
                or minutesOf(participant) < 5):
            continue

        minutes = minutesOf(participant)
        mates = _teamOf(game, participant)

        kills = participant.get('kills') or 0
        deaths = participant.get('deaths') or 0
        assists = participant.get('assists') or 0
        farm = ((participant.get('totalMinionsKilled') or 0)
                + (participant.get('neutralMinionsKilled') or 0))
        damage = participant.get('totalDamageDealtToChampions') or 0
        gold = participant.get('goldEarned') or 0
        taken = participant.get('totalDamageTaken') or 0
        teamKills = sum(float(mate.get('kills') or 0) for mate in mates)

        samples.append({
            'win': bool(participant.get('win')),
            'score': gameScore(kills, deaths, assists, damage, farm,
                               int(participant.get('timePlayed') or 0)),
            'kda': (kills + assists) / max(1, deaths),
            'farm': farm / minutes,
            'vision': (participant.get('visionScore') or 0) / minutes,
            'damageGold': (damage / gold) if gold > 0 else 0.0,
            'killParticipation': ((kills + assists) / teamKills
                                  if teamKills > 0 else 0.0),
            'damageShare': _share(participant, mates,
                                  'totalDamageDealtToChampions'),
            'takenShare': _share(participant, mates, 'totalDamageTaken'),
            'goldShare': _share(participant, mates, 'goldEarned'),
            'queueId': game.get('queueId') or 0,
        })

        if window and len(samples) >= window:
            break

    if not samples:
        return {'games': 0}

    total = len(samples)

    def mean(key, skip=()):
        values = [sample[key] for sample in samples
                  if not sample.get('queueId') in skip]

        return sum(values) / len(values) if values else 0.0

    def ratio(key):
        """占比类封顶 1.0

        正常一局里队友数据齐全，不会超过 100%；但观战/重连拿到的对局偶尔
        只有半队的人，分母偏小就会算出 150% —— 与其显示一个不可能的数，
        不如按 100% 处理。
        """
        return min(1.0, mean(key))

    # 大乱斗没有视野这回事：`visionScore` 恒为 0，算进去会显示「视野崩盘」
    pve = [sample for sample in samples
           if (sample.get('queueId') or 0) not in ARAM_QUEUES]
    vision = (sum(sample['vision'] for sample in pve) / len(pve)
              if pve else 0.0)

    return {
        'games': total,
        'winRate': sum(1 for sample in samples if sample['win']) / total,
        'score': mean('score'),
        'kda': mean('kda'),
        'farm': mean('farm'),
        'vision': vision,
        'damageGold': mean('damageGold'),
        'killParticipation': ratio('killParticipation'),
        'damageShare': ratio('damageShare'),
        'takenShare': ratio('takenShare'),
        'goldShare': ratio('goldShare'),
    }


# ------------------------------------------------------------------ 基线
def median(values) -> float:
    """中位数；空列表返回 0

    不用算术平均：一两局送人头或者对面投降的很短的局，会把均值拖走很远，
    中位数对这类异常值不敏感。
    """
    items = sorted(float(v) for v in values or [] if v is not None)

    if not items:
        return 0.0

    mid = len(items) // 2

    if len(items) % 2:
        return items[mid]

    return (items[mid - 1] + items[mid]) / 2.0


def baselineOf(rows, queue=None, position=None, window=BASELINE_WINDOW) -> dict:
    """同队列 + 同位置的历史中位数

    @param queue: 队列号；None = 不按队列筛
    @param position: 'MIDDLE' 这类；None / '' = 不按位置筛
    @return: {'farm': .., 'fight': .., 'vision': .., 'survive': ..,
              'kda': .., 'samples': n, 'dims': (可比的维度键)}
            样本不足时返回 {'samples': n, 'dims': ()}
    """
    picked = []

    for row in rows or []:
        if queue is not None and row.get('queueId') != queue:
            continue

        if position and row.get('position') != position:
            continue

        picked.append(row)

        if len(picked) >= window:
            break

    dims = dimsFor(queue if queue is not None else (picked[0]['queueId']
                                                    if picked else 0))

    if len(picked) < MIN_BASELINE:
        return {'samples': len(picked), 'dims': ()}

    base = {key: median([r['metrics'].get(key) or 0 for r in picked])
            for key in DIM_KEYS}

    base['kda'] = median([r['metrics'].get('kda') or 0 for r in picked])
    base['samples'] = len(picked)
    base['dims'] = dims

    return base


def compareTo(metrics, base) -> dict:
    """本局四维 vs 基线的相对偏差

    @return: {'farm': +0.18, ...}，正值 = 比自己的历史好
             基线不可比（样本不足 / 该维度无意义）的键返回 None
    """
    if not base or not base.get('dims'):
        return {key: None for key in DIM_KEYS}

    result = {}

    for key in DIM_KEYS:
        if key not in base['dims']:
            result[key] = None
            continue

        ref = base.get(key) or 0
        cur = (metrics or {}).get(key) or 0
        result[key] = ((cur - ref) / ref) if ref > 0 else 0.0

    return result


# ------------------------------------------------------------------ 侦查
def streakOf(rows) -> dict:
    """从最新那局往前数连续同胜负的场次

    @return: {'kind': 'win' / 'lose' / '', 'count': n}
    """
    kind = ''
    count = 0

    for row in rows or []:
        current = 'win' if row.get('win') else 'lose'

        if not kind:
            kind, count = current, 1
            continue

        if current != kind:
            break

        count += 1

    return {'kind': kind, 'count': count}


def positionPref(rows) -> list:
    """位置分布，多的在前

    @return: [{'position': 'MIDDLE', 'label': '中路', 'count': 12, 'share': .6}]
    """
    from app.lol.positions import positionLabel

    counts = {}

    for row in rows or []:
        position = row.get('position') or ''

        if position:
            counts[position] = counts.get(position, 0) + 1

    total = sum(counts.values()) or 1

    return [{'position': position,
             'label': positionLabel(position),
             'count': count,
             'share': count / total}
            for position, count in sorted(counts.items(),
                                          key=lambda kv: -kv[1])]


def championMastery(rows, limit=5) -> list:
    """英雄熟练度：场次 + 胜率，场次多的在前

    熟练度的定义就取「打得最多的那几个」—— 不引入 mastery 点数，那个要走
    另一套接口，而且改了版本还会变。
    """
    stats = {}

    for row in rows or []:
        championId = row.get('championId') or 0

        if not championId:
            continue

        item = stats.setdefault(championId, {'championId': championId,
                                             'games': 0, 'wins': 0})
        item['games'] += 1
        item['wins'] += 1 if row.get('win') else 0

    ranked = sorted(stats.values(), key=lambda item: -item['games'])[:limit]

    for item in ranked:
        item['winRate'] = item['wins'] / item['games'] if item['games'] else 0.0

    return ranked


def recentResults(rows, limit=20) -> list:
    """最近几场的胜负，最新在**右**（给 RecentDots 用，它按时间左→右画）

    RecentDots 现有的约定是「最新那场在右边」，所以这里倒一次序 ——
    SGP 给的是最新在前。
    """
    picked = (rows or [])[:limit]

    return [bool(row.get('win')) for row in reversed(picked)]


def flashSlotOf(participant) -> str:
    """这一局闪现放在 D 还是 F；没带闪现返回空串

    LCU 的 `spell1Id` 是 D 位、`spell2Id` 是 F 位；SGP 的 participant 也
    沿用这两个字段。只在**确实带了闪现**时返回，没带闪现的局不该被算进
    「D/F 习惯」的分母。
    """
    participant = participant or {}
    spell1 = participant.get('spell1Id')
    spell2 = participant.get('spell2Id')

    if spell1 is None:
        spell1 = participant.get('summoner1Id')
    if spell2 is None:
        spell2 = participant.get('summoner2Id')

    try:
        spell1 = int(spell1 or 0)
        spell2 = int(spell2 or 0)
    except (TypeError, ValueError):
        return ''

    if spell1 == 4:
        return 'D'
    if spell2 == 4:
        return 'F'

    return ''


def soloKillsOf(participant) -> int:
    """单杀数；接口没给就返回 -1，不能拿 0 当「没单杀过」

    国服 SGP 的 participant 有时把 `soloKills` 放在 `challenges`，有时
    放在 `stats`，老接口还可能直接放顶层。这里按三层兜底，避免因为一个
    字段位置变化就让所有人显示「0 单杀」。
    """
    participant = participant or {}

    for source in (participant.get('challenges'),
                   participant.get('stats'), participant):
        if not isinstance(source, dict):
            continue

        value = source.get('soloKills')

        if value is None:
            continue

        try:
            return int(value)
        except (TypeError, ValueError):
            return -1

    return -1


def _roleTrait(rows, position):
    if not position:
        return None

    from app.lol.positions import positionLabel

    # 大乱斗 / 斗魂没有分路，不能拿它们当分母，否则「5 场乱斗 + 1 场中路」
    # 会把一个主玩中单的人算成补位。
    positionRows = [row for row in rows if row.get('position')]
    total = len(positionRows)

    if total < TRAIT_MIN_GAMES:
        return None

    count = sum(1 for row in positionRows if row.get('position') == position)
    share = count / total

    if share > ROLE_MAX_SHARE:
        return None

    label = positionLabel(position)

    if not label:
        return None

    return {'key': 'role',
            'text': '补位',
            'detail': f'近{total}场{label}{count}场（{share * 100:.0f}%）',
            'tone': 'brand',
            'badge': True}


def _championTrait(rows, championId, total):
    if not championId or total < TRAIT_MIN_GAMES:
        return None

    picked = [row for row in rows if row.get('championId') == championId]
    count = len(picked)

    if not count:
        return {'key': 'champion',
                'text': '近期未玩',
                'detail': f'近{total}场没有使用当前英雄',
                'tone': 'muted',
                'badge': True}

    share = count / total

    if count < CHAMPION_MIN_GAMES or share < CHAMPION_MIN_SHARE:
        return None

    wins = sum(1 for row in picked if row.get('win'))

    return {'key': 'champion',
            'text': f'绝活 {count}场',
            'detail': f'近{total}场胜率 {wins / count * 100:.0f}%',
            'tone': 'gold',
            'badge': True}


def _flashTrait(rows):
    slots = [row.get('flashSlot') for row in rows
             if row.get('flashSlot') in ('D', 'F')]
    total = len(slots)

    if total < TRAIT_MIN_GAMES:
        return None

    dCount = slots.count('D')
    fCount = total - dCount

    if dCount < FLASH_MIN_EACH or fCount < FLASH_MIN_EACH:
        return None

    if min(dCount, fCount) / total < FLASH_MIN_MINORITY:
        return None

    return {'key': 'flash',
            'text': '闪现异位',
            'detail': f'近{total}场 D {dCount} / F {fCount}，'
                      f'按键习惯不一致，可能换人，也可能改键',
            'tone': 'lose',
            'badge': True}


def _soloTrait(rows):
    values = [row.get('soloKills') for row in rows
              if row.get('soloKills') is not None
              and row.get('soloKills') >= 0]

    if len(values) < TRAIT_MIN_GAMES:
        return None

    average = sum(values) / len(values)

    if average < SOLO_MIN_AVG:
        return None

    return {'key': 'solo',
            'text': f'场均单杀 {average:.1f}',
            'detail': f'近{len(values)}场平均单杀 {average:.1f} 次',
            'tone': 'violet',
            'badge': False}


def scoutTraits(rows, championId=0, position='', isPublic=True,
                queueId=0) -> list:
    """把近期战绩变成「对局画像」标签

    顺序就是详情窗里的展示顺序：补位 → 当前英雄 → 闪现 → 单杀 → 生涯隐藏。
    卡片只有两个角标位，`badge=False` 的标签只进详情窗，不和「开黑 / 小号」
    争位置。

    这些标签都是**证据**，不是身份结论。「闪现异位」只说明 D/F 习惯不稳定，
    可能换人、也可能只是换键盘或按英雄改键，不能写成「不是本人」。
    """
    rows = [row for row in (rows or []) if row and not row.get('remake')]
    total = len(rows)
    traits = []

    role = _roleTrait(rows, position)
    if role:
        traits.append(role)

    champion = _championTrait(rows, championId, total)
    if champion:
        traits.append(champion)

    flash = _flashTrait(rows)
    if flash:
        traits.append(flash)

    # 大乱斗里几乎没有「对线单杀」这回事，混进来会把人人都标成单杀王。
    if (queueId or 0) not in ARAM_QUEUES:
        soloRows = [row for row in rows
                    if (row.get('queueId') or 0) not in ARAM_QUEUES]
        solo = _soloTrait(soloRows)
        if solo:
            traits.append(solo)

    if isPublic is False:
        traits.append({'key': 'private',
                       'text': '生涯隐藏',
                       'detail': '战绩与成就不公开，无法判断近期状态',
                       'tone': 'muted',
                       'badge': True})

    return traits


def smurfHint(level, rankedGames, winRate, rows=None) -> dict:
    """小号痕迹：只给证据和一种解释，不下结论

    三条都成立才提示，任一条不成立就不说话 —— 误报比漏报难看得多，
    一个换区重开的老玩家被扣上「小号」的帽子是很讨厌的事。

    @return: {'kind': 'smurf' / 'new' / '', 'text': '…', 'detail': '…'}
    """
    level = int(level or 0)
    rankedGames = int(rankedGames or 0)
    winRate = float(winRate or 0)
    samples = len(rows or [])

    if level and level < 25:
        return {'kind': 'new',
                'text': '新号',
                'detail': f'账号等级 {level}'}

    # 等级低 + 排位场次少 + 胜率高，三条同时成立才值得看一眼。
    #
    # `0 < rankedGames` 不是多余的：调用方拿不到排位总场次时只能传 0，
    # 而 `0 < 60` 恒成立 —— 少了这个判断，所有「查不到场次」的卡片
    # 都会被扣上「疑似小号」。
    if level and level < 60 and 0 < rankedGames < 60 and winRate >= 0.58:
        return {'kind': 'smurf',
                'text': '疑似小号',
                'detail': f'等级 {level}、排位 {rankedGames} 场、'
                          f'胜率 {winRate * 100:.0f}%'}

    # 最近的局数很少但胜率极高：可能是刚拿起来的小号
    if samples and samples < 10 and winRate >= 0.7:
        return {'kind': 'smurf',
                'text': '疑似小号',
                'detail': f'近期 {samples} 场胜率 {winRate * 100:.0f}%'}

    return {'kind': '', 'text': '', 'detail': ''}


def scoutOf(rawGames, puuid, window=SCOUT_WINDOW, level=0,
            rankedGames=0, winRate=None) -> dict:
    """侦查卡的完整数据包

    @param winRate: 给了才参与小号判定；不给就用最近这批对局的胜率
    @return: {'rows', 'streak', 'positions', 'champions', 'recent',
              'winRate', 'games', 'smurf'}
    """
    rows = rowsOf(rawGames, puuid, limit=window)
    wins = sum(1 for row in rows if row.get('win'))
    rate = (winRate if winRate is not None
            else (wins / len(rows) if rows else 0.0))

    return {
        'rows': rows,
        'games': len(rows),
        'wins': wins,
        'winRate': rate,
        'streak': streakOf(rows),
        'positions': positionPref(rows),
        'champions': championMastery(rows),
        'recent': recentResults(rows, window),
        'smurf': smurfHint(level, rankedGames, rate, rows),
    }
