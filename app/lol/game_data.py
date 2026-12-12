"""对局信息的数据归一化

三个数据源的结构完全不同:

1. `parseAllyGameInfo()` / `parseGameInfoByGameflowSession()` —— 选人与对局加载阶段的 LCU 数据
2. `live_client` —— 对局中 / 观战时的 2999 Live Client Data
3. `spectator` —— 把 2 组装成双方 10 人

UI 只认识本模块输出的 "卡片数据", 这样 `PlayerCard` 不必关心数据从哪来。
本模块保持纯函数 (除 `cardFromLive` 需要取图标), 方便单测。
"""

import re
from collections import Counter

from app.common.config import cfg
from app.lol.connector import connector
from app.lol.player_db import TAG_TONES, playerDB
from app.lol.player_stats import metricSummary, scoutTraits, smurfHint

POSITION_ORDER = ['TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY']

# 数据源里分路字段的别名
POSITION_ALIAS = {
    'MID': 'MIDDLE',
    'ADC': 'BOTTOM',
    'SUPPORT': 'UTILITY',
    'JUG': 'JUNGLE',
}


def normalizePosition(value) -> str:
    if not value:
        return ''

    value = str(value).upper().strip()
    value = POSITION_ALIAS.get(value, value)

    return value if value in POSITION_ORDER else ''


def normalizeAlias(name: str) -> str:
    """英雄别名归一化

    Live Client Data 给的 `championName` 在不同版本里出现过 `K'Sante` / `KSante` /
    `Nunu & Willump` 等写法, 去掉非字母数字后比较最稳。
    """
    return re.sub(r'[^a-z0-9]', '', (name or '').lower())


def resolveChampionId(championName: str) -> int:
    """英雄名 -> id, 同时兼容英文别名与国服中文名

    英文: 2999 在外服给 "Malzahar" / "K'Sante"
    中文: 国服 2999 直接给 "虚空先知"
    """
    if not championName:
        return 0

    manager = connector.manager

    if manager is None:
        return 0

    name = str(championName).strip()

    championId = getattr(manager, 'championNames', {}).get(name)

    if championId:
        return championId

    return getattr(manager, 'championAlias', {}).get(
        normalizeAlias(name), 0)


def _ratio(kda) -> float:
    if not kda:
        return 0.0

    kills, deaths, assists = (list(kda) + [0, 0, 0])[:3]
    return (kills + assists) / max(deaths, 1)


def topChampions(games, count=3):
    """从最近的对局里统计常用英雄, 返回图标路径列表

    比额外查 10 次英雄精通接口便宜得多, 语义上也够用 ("近期常用")。
    """
    counter = Counter()
    icons = {}

    for game in games or []:
        championId = game.get('championId') or 0
        icon = game.get('championIcon')

        if not championId or not icon:
            continue

        counter[championId] += 1
        icons[championId] = icon

    return [icons[cid] for cid, _ in counter.most_common(count)]


def enrichWithPlayerMeta(card: dict) -> dict:
    """挂上本地库里的标签 / 备注 / 遇见次数

    没有 puuid 的卡 (例如还没补全身份的观战卡) 原样返回。
    """
    puuid = card.get('puuid')

    if not puuid:
        return card

    meta = playerDB.summary(puuid)
    card['meta'] = meta
    card['userTags'] = meta.get('tags') or []

    return card


def _localSummoner() -> dict:
    """本地登录账号的召唤师信息；未登录 / 还没拉到就返回空

    `connector.manager` 在刚启动、LCU 断开时可能是 None，直接取属性会炸在
    整个对局信息刷新链路上，所以这里一律吞掉。
    """
    try:
        return connector.manager.summoner or {}
    except Exception:
        return {}


def _isSelf(puuid='', name='', tagLine='') -> bool:
    """这张卡是不是本地账号

    选人 / 结算阶段按 puuid 比；对局中（Live Client Data）拿不到 puuid，
    只能按「名字#编号」比。任一条件不成立就返回 False —— 宁可少标一个
    「我」，也别把别人标成自己。
    """
    local = _localSummoner()

    if puuid and local.get('puuid'):
        return puuid == local.get('puuid')

    if name and local.get('gameName'):
        return (name == local.get('gameName')
                and (not tagLine or tagLine == (local.get('tagLine') or '')))

    return False


#: 每个画像标签归哪个设置开关管
#:
#: 「生涯隐藏」不在表里：它不是「要不要看」的提示，而是「这人根本没法判断」
#: 的前提，关掉会让浮层看起来像什么都没查出来。
TRAIT_GATES = {
    'role': 'showRoleTag',
    'champion': 'showChampionTag',
    'flash': 'showFlashTag',
    'solo': 'showSoloTag',
}


def filterTraits(traits) -> list:
    """按设置筛掉用户不想看的画像标签

    过滤放在数据组装处，而不是浮层 / 卡片各判一次：两处各自判的话，很容易
    出现「卡片上关掉了、浮层里还在」这种前后不一致。
    """
    kept = []

    for trait in traits or []:
        gate = TRAIT_GATES.get((trait or {}).get('key'))

        if gate and not cfg.get(getattr(cfg, gate)):
            continue

        kept.append(trait)

    return kept


def buildBadges(card) -> list:
    """按设计稿的标签体系生成胶囊, 最多两个

    只有两个位置, 所以按"信息价值"排优先级:
    自己打的标签 > 开黑 > 大腿 > 连胜/连败 > 上局对手 > 上局队友 > 高胜率
    —— 开黑是本局信息, 比"历史战绩好不好看"更值得占位置: 对面两人同排
    意味着他们的节奏是配合过的, 这直接影响要不要针对。
    「开黑 N」原来排在大腿后面, 常常被挤掉, 现在提前。
    """
    badges = []

    if card.get('isAnonymous'):
        return [('匿名', 'muted')]

    # 「我」永远排第一：自己那张卡第一眼要认出自己，不跟别人抢语义。
    # `isSelf` 由 `cardFromSummoner` 比对本地账号 puuid 得到。
    if card.get('isSelf') and cfg.get(cfg.showSelfTag):
        badges.append(('我', 'muted'))

    # 用户自己标的优先, 因为那是他专门记下来的
    for tag in (card.get('userTags') or [])[:2]:
        badges.append((tag, TAG_TONES.get(tag, 'violet')))

    if len(badges) >= 2:
        return badges[:2]

    premade = card.get('premade') or 0

    if premade >= 2 and cfg.get(cfg.showPremadeTag):
        badges.append((card.get('premadeLabel') or f"开黑 {premade}", 'premade'))

    winRate = card.get('winRate')
    kda = card.get('kdaValue') or 0

    # 「疑似小号」和「大腿」是同一个信号的两种说法（低场次高胜率 ≈ 高胜率高
    # KDA），二选一 —— 小号更具体：说了就知道该用什么心态看待他这局的水平。
    #
    # 用红色（lose）而不是金色：这是一个「小心」的提示，不是一个夸奖。
    smurf = card.get('smurf') or {}

    if cfg.get(cfg.showSmurfTag):
        if smurf.get('kind') == 'smurf':
            badges.append((smurf.get('text') or '疑似小号', 'lose'))
        elif winRate is not None and winRate >= 60 and kda >= 4.5:
            badges.append(('大腿', 'gold'))

    # 评分角标：8.x 的分数看着像官方评价，其实是本地自算的，所以默认关着，
    # 而且只在真的打得好（≥7）时才亮 —— 一个「这局他状态在线」的提示。
    metrics = (card.get('scout') or {}).get('metrics') or {}

    if cfg.get(cfg.showScoreTag) and (metrics.get('score') or 0) >= 7:
        badges.append((f"评分 {metrics['score']:.1f}", 'gold'))

    # 对局画像：补位 / 当前英雄 / 闪现异位 / 生涯隐藏。
    # 「场均单杀」在 scoutTraits 里是 badge=False，只进详情窗 ——
    # 它有价值，但不如「补位」「绝活」那样能直接改变这一局的打法。
    traits = {item.get('key'): item
              for item in (card.get('scout') or {}).get('traits') or []}
    gates = {
        'role': cfg.showRoleTag,
        'champion': cfg.showChampionTag,
        'flash': cfg.showFlashTag,
        # 生涯隐藏不是一个「可以关掉的提示」：它决定了这个人能不能被判断
        'private': None,
    }

    for key in ('role', 'champion', 'flash', 'private'):
        trait = traits.get(key)
        gate = gates.get(key)

        if trait and (gate is None or cfg.get(gate)):
            badges.append((trait.get('text') or '',
                           trait.get('tone') or 'default'))

        if len(badges) >= 2:
            return badges[:2]

    streakType, streakCount = card.get('streak') or ('', 0)
    if streakCount >= 2 and cfg.get(cfg.showStreakTag):
        badges.append((f"{'连胜' if streakType == 'win' else '连败'} {streakCount}",
                       'win' if streakType == 'win' else 'lose'))

    fateFlag = card.get('fateFlag')

    if cfg.get(cfg.showFateTag):
        if fateFlag == 'enemy':
            badges.append(('上局对手', 'lose'))
        elif fateFlag == 'ally':
            badges.append(('上局队友', 'muted'))

    if winRate is not None and winRate >= 60 and cfg.get(cfg.showHighWinRateTag):
        badges.append(('高胜率', 'brand'))

    return badges[:2]


def cardFromSummoner(info: dict, side: str, phase='select') -> dict:
    """LCU 数据 -> 卡片数据

    @param info: `parseSummonerGameInfo()` 的返回值
    @param side: 'blue' / 'red'
    """
    info = info or {}
    games = info.get('gamesInfo') or []
    kda = info.get('kda') or [0, 0, 0]
    rankInfo = (info.get('rankInfo') or {}).get('solo') or {}
    currentPosition = normalizePosition(info.get('selectedPosition'))

    traits = []
    metrics = {}

    if not info.get('isAnonymous'):
        traits = scoutTraits(
            games,
            championId=info.get('championId') or 0,
            position=currentPosition,
            isPublic=bool(info.get('isPublic', True)),
            queueId=(games[0].get('queueId') if games else 0),
        )
        traits = filterTraits(traits)
        # 浮层指标块要的团队占比得看整局 10 人，所以从原始对局重算一遍。
        # 这里不担心开销：20 场 × 10 人的整数加法，比一次 LCU 请求便宜得多。
        metrics = metricSummary(games, info.get('puuid') or '')

    card = {
        'side': side,
        'phase': phase,
        # summonerId 在新版 LCU 里会缺失（一律 0），直接拿来当 key 会让
        # 五张卡互相覆盖，最后只剩一张；按 puuid -> 名字逐级兜底
        'key': (info.get('summonerId') or info.get('puuid')
                or info.get('name') or 0),
        # 同队开黑要以 summonerId 对齐 LCU 的 teamParticipantId, key 万一
        # 退化成了名字, 没有这个字段就再也匹配不上了
        'summonerId': info.get('summonerId') or 0,
        'name': info.get('name') or '',
        'tagLine': info.get('tagLine') or '',
        'puuid': info.get('puuid') or '',
        'isAnonymous': bool(info.get('isAnonymous')),
        'isSelf': _isSelf(info.get('puuid')),
        'isPublic': info.get('isPublic', True),
        'championId': info.get('championId') or 0,
        'championIcon': info.get('championIcon') or info.get('icon'),
        'position': currentPosition,
        'rank': rankInfo,
        'kda': list(kda),
        'kdaValue': _ratio(kda),
        'winRate': (info.get('summary') or {}).get('winRate'),
        'recent': (info.get('summary') or {}).get('recent') or [],
        'streak': (info.get('summary') or {}).get('streak') or ('', 0),
        # 小号痕迹：给的是「证据 + 一种解释」，不是结论。
        #
        # `winRate` 在这条链路上是**百分比整数**（buildGameSummary 里
        # `round(wins/total*100)`），而 `smurfHint` 的阈值是按 0~1 写的 ——
        # 不除 100 的话 58% 会被当成 5800%，人人都是小号。
        'smurf': smurfHint(
            info.get('level'),
            (rankInfo.get('wins') or 0) + (rankInfo.get('losses') or 0),
            ((info.get('summary') or {}).get('winRate') or 0) / 100.0),
        'premade': info.get('premade') or 0,
        'fateFlag': info.get('fateFlag'),
        'mains': topChampions(games),
        'games': games,
        # 侦查卡：位置偏好 + 英雄熟练度。`mains` 只有图标（早期用来画一排
        # 小头像，2.2.5x 因为和「最近几场」撞车被主动关掉了），这里额外给
        # 带场次和胜率的结构，详情窗才有东西可写
        'scout': {
            'positions': (info.get('summary') or {}).get('positions') or [],
            'champions': (info.get('summary') or {}).get('champions') or [],
            'traits': traits,
            'metrics': metrics,
        },
        # 过滤前的总场次（0 = 这个人本来就没战绩，不是被筛掉的）
        'gamesTotal': (info.get('gamesTotal')
                       if info.get('gamesTotal') is not None else len(games)),
        'pickState': info.get('pickState') or '',
    }

    enrichWithPlayerMeta(card)
    card['badges'] = buildBadges(card)

    return card


async def cardFromLive(player: dict, side: str, phase='game',
                       itemIcons=None) -> dict:
    """2999 的 playerList 单项 -> 卡片数据

    @param itemIcons: 可选的 {itemId: iconPath} 缓存, 避免每次刷新都查文件
    """
    championName = player.get('championName') or ''
    championId = resolveChampionId(championName)

    if championId:
        championIcon = await connector.getChampionIcon(championId)
    else:
        championIcon = 'app/resource/images/champion-0.png'

    riotId = player.get('riotId') or player.get('summonerName') or ''
    name, _, tagLine = riotId.partition('#')

    scores = player.get('scores') or {}
    items = []

    for item in (player.get('items') or [])[:6]:
        itemId = item.get('itemID') or 0

        if itemIcons is not None and itemId in itemIcons:
            items.append(itemIcons[itemId])
            continue

        icon = await connector.getItemIcon(itemId)

        if itemIcons is not None:
            itemIcons[itemId] = icon

        items.append(icon)

    card = {
        'side': side,
        'phase': phase,
        'key': riotId or f"{side}-{championId}-{player.get('level', 0)}",
        'name': name.strip(),
        'tagLine': tagLine.strip(),
        'puuid': '',
        'isAnonymous': not bool(name.strip()),
        'isSelf': _isSelf(name=name.strip(), tagLine=tagLine.strip()),
        'isPublic': True,
        'championId': championId,
        'championName': championName,
        'championIcon': championIcon,
        'position': normalizePosition(player.get('position')),
        'rank': {},
        'kda': [scores.get('kills', 0), scores.get('deaths', 0),
                scores.get('assists', 0)],
        'kdaValue': 0.0,
        'winRate': None,
        'recent': [],
        'streak': ('', 0),
        'premade': 0,
        'fateFlag': None,
        'mains': [],
        'games': [],
        'pickState': '',
        # ⚠ 阵亡态在 `live['isDead']` 里，**不在** card 顶层。
        # `player_card.__render` 读的是 `live.get('isDead')`，不是 `data['dead']`。
        # 这里曾经害人：写一个顶层 `'dead': True` 的测试数据，卡片依然是全不透明，
        # 排查半天才发现字段在子字典里。往这个 dict 加"看起来该在顶层"的字段时，
        # 请顺手在这里写一句在哪儿。
        'live': {
            'level': player.get('level') or 0,
            'kills': scores.get('kills', 0),
            'deaths': scores.get('deaths', 0),
            'assists': scores.get('assists', 0),
            'cs': scores.get('creepScore', 0),
            'items': items,
            'isDead': bool(player.get('isDead')),
            'respawn': player.get('respawnTimer') or 0,
            'wardScore': scores.get('wardScore', 0),
        },
    }

    card['badges'] = buildBadges(card)

    return card


def averageWinRate(cards) -> float:
    values = [c['winRate'] for c in cards if c.get('winRate') is not None]

    if not values:
        return 0.0

    return round(sum(values) / len(values), 1)


def sortCards(cards, mode='order'):
    """排序: 分路 / 胜率 / KDA

    未知项一律排到最后, 避免出现"没数据的人占了第一行"。
    """
    cards = list(cards)

    if mode == 'winrate':
        return sorted(cards,
                      key=lambda c: (c.get('winRate') is None,
                                     -(c.get('winRate') or 0)))

    if mode == 'kda':
        return sorted(cards,
                      key=lambda c: (not c.get('kdaValue'),
                                     -(c.get('kdaValue') or 0)))

    return alignByPosition(cards)


def alignByPosition(cards):
    """按分路排序, 让两列的上单对得上上单

    分路够用才排。原先是「只要有一张卡没有 position 就整列放弃」, 于是
    对局中只要有一个人的位置数据迟到, 整列立刻退回楼层顺序 —— 这就是
    「楼层对楼层」的来源。现在改成「有分路的按分路排, 没分路的排到最后
    并保持原顺序」, 再要求至少 3 张卡有位置, 免得 BP 阶段敌方一个都没有
    时把楼层顺序搅乱。

    两列各自排, 只要双方都用同一套 `POSITION_ORDER`, 第 N 行就是同一个分路。
    """
    if not cards:
        return []

    known = [c for c in cards if c.get('position') in POSITION_ORDER]

    if len(known) < min(3, len(cards)):
        return list(cards)

    # sorted 是稳定排序: 同样取到 99 的几张卡保持原来的相对顺序
    return sorted(cards,
                  key=lambda c: POSITION_ORDER.index(c['position'])
                  if c.get('position') in POSITION_ORDER else 99)
