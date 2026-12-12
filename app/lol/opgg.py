import asyncio

import aiohttp
from async_lru import alru_cache

from app.lol.connector import connector
from app.common.config import cfg
from app.common.logger import logger

TAG = "opgg"

#: 一次请求最多试几次（含首次）。op.gg 在连续切换数据源 / 段位 / 英雄时
#: 会丢 429，网络抖动也会偶发超时，重试两次基本都能过去。
REQUEST_ATTEMPTS = 3

#: 第 2、3 次尝试前的等待（秒）
REQUEST_BACKOFF = (0.4, 1.0)


class HttpRetryable(Exception):
    """限流 / 服务端错误：等一会儿再试有意义"""


class HttpError(Exception):
    """其它非 200：参数或路径不对，重试没有用，直接抛给上层"""


async def safeIcon(getter, *args):
    """取图标失败就返回空串，不往外抛

    出装页的每一个格子都能容下空图标（`QPixmap('')` 画不出东西而已）；但整份
    payload 不能因为一个图标失败就作废 —— BP 浮窗为了拿一条对位数据，要顺带
    解析上百个图标（英雄 / 召唤师技能 / 装备 / 符文），其中任何一个取不到
    （客户端断开、新英雄还没缓存、semaphore 排队超时）都会让对位列表一起
    变成「暂无」，用户看到的就是「有些数据拿不到」。
    """
    try:
        return await getter(*args)
    except Exception:
        return ''


def safeName(championId):
    """英雄名取不到就给 id 的字符串，别让一次查表失败把整页拖垮"""
    try:
        return connector.manager.getChampionNameById(championId)
    except Exception:
        return str(championId)


def safeAugmentName(augId):
    """海克斯强化名，同上"""
    try:
        return connector.manager.getAugmentsName(augId)
    except Exception:
        return str(augId)


class Opgg:
    def __init__(self):
        self.session = None
        self.proxy = None

        if cfg.get(cfg.enableOpggProxy):
            self.proxy = f"http://{cfg.get(cfg.opggProxyAddr)}"

    async def start(self):
        # 重复调用是安全的：窗口自己也要能拉起 session，不能只指望主窗口
        if self.session is None:
            self.session = aiohttp.ClientSession(
                "https://lol-api-champion.op.gg",
                # 不给超时的话，一次卡死的连接能让「转圈」页一直转下去
                timeout=aiohttp.ClientTimeout(total=12, connect=6),
                # 打开窗口时梯队列表会并发拉一整批，别一次铺太多连接
                connector=aiohttp.TCPConnector(limit=8))

    async def close(self):
        if self.session:
            await self.session.close()
            # 必须置回 None：开关一次游戏客户端就会走一次 close → start，
            # 留着这个已关闭的对象，start() 里的 `if self.session is None`
            # 就永远为假，session 不会重建，之后每个外服请求都往一个
            # 已关闭的连接池里发，异常又被上层吞成「暂无数据」。
            self.session = None

    async def __get(self, url, params=None):
        """GET 一个 JSON；超时 / 连接错误 / 429 / 5xx 自动重试

        op.gg 对短时间内的连续请求会丢 429（切数据源、切段位、点英雄连着点
        几下很容易踩到），网络抖一下就超时也很常见。以前一次失败就整页
        「获取数据失败」，用户只能自己再点一次；这里退避重试两次，
        仍然失败才抛给上层去显示错误页。
        """
        lastError = None

        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                async with self.session.get(url, params=params, ssl=False,
                                            proxy=self.proxy) as res:
                    # 429 限流和 5xx 是「稍后就好」，值得重试；其它 4xx
                    # 是参数/路径问题，重试三次也只是白等
                    if res.status == 429 or res.status >= 500:
                        raise HttpRetryable(f'HTTP {res.status}')

                    if res.status != 200:
                        raise HttpError(f'HTTP {res.status}')

                    return await res.json(content_type=None)
            except (asyncio.TimeoutError, aiohttp.ClientError,
                    HttpRetryable) as e:
                lastError = e

                if attempt < REQUEST_ATTEMPTS:
                    delay = REQUEST_BACKOFF[attempt - 1]
                    logger.info(
                        f'op.gg 请求失败（{e}），{delay}s 后第 {attempt + 1} 次重试: {url}',
                        TAG)
                    await asyncio.sleep(delay)

        logger.warning(f'op.gg 请求重试 {REQUEST_ATTEMPTS} 次仍失败: {url} {lastError}', TAG)

        raise lastError

    @alru_cache(maxsize=512)
    async def __fetchTierList(self, region, mode, tier):
        url = f"/api/{region}/champions/{mode}"
        params = {"tier": tier}

        return await self.__get(url, params)

    @alru_cache(maxsize=512)
    async def __fetchChampionBuild(self, region, mode, championId, position, tier):
        if mode != 'arena':
            url = f"/api/{region}/champions/{mode}/{championId}/{position}"
        else:
            url = f"/api/{region}/champions/{mode}/{championId}"

        params = {"tier": tier}

        return await self.__get(url, params)

    @alru_cache(maxsize=512)
    async def getChampionBuild(self, region, mode, championId, position, tier):
        positions = await self.getChampionPositions(region, championId, tier)

        # 这个英雄在 op.gg 里没有这个分路时，退回它的第一个分路 —— 但
        # `positions` 本身可能是空的（英雄不在榜上 / tier list 里没有它），
        # 原来直接 positions[0] 会 IndexError，被上层吞成「暂无数据」。
        resolved = position

        if mode == 'ranked' and positions and position not in positions:
            resolved = positions[0]

        raw = await self.__fetchChampionBuild(
            region, mode, championId, resolved, tier)

        if mode != 'arena':
            res = await OpggDataParser.parseOtherChampionBuild(raw, resolved)
        else:
            res = await OpggDataParser.parseArenaChampionBuild(raw)

        return {
            'data': res,
            'version': raw['meta']['version'],
            'mode': mode,
            # 实际用的是哪个分路。浮窗/出装页都是按用户选的分路取数的，
            # 静默换掉时至少要让调用方看得见。
            'position': resolved,
            'requestedPosition': position,
        }

    @alru_cache(maxsize=512)
    async def getTierList(self, region, mode, tier):
        raw = await self.__fetchTierList(region, mode, tier)

        version = raw['meta']['version']

        if mode == 'ranked':
            res = await OpggDataParser.parseRankedTierList(raw)
        else:
            res = await OpggDataParser.parseOtherTierList(raw)

        return {
            'data': res,
            'version': version
        }

    @alru_cache(maxsize=512)
    async def getChampionPositions(self, region, championId, tier):
        # 这个调用因为有 cache，所以还是挺快的
        data = await self.__fetchTierList(region, "ranked", tier)

        for item in data['data']:
            if item['id'] == championId:
                return [p['name'] for p in item['positions']]

        return []

    @alru_cache(maxsize=512)
    async def getChampionCounters(self, region, championId, tier, limit=3):
        """克制该英雄的对手 (对位胜率最低的几个)

        数据就在 build 接口的 `counters` 字段里, 不用另发请求;

        `win / play` 是**该英雄**在这个对位里的胜率, 所以越低说明越打不过,
        升序取前几个就是"最克制他的英雄"。

        注意: OP.GG 是外服数据, 只能作为英雄机制层面的参考, 不代表国服胜率。
        """
        positions = await self.getChampionPositions(region, championId, tier)

        if not positions:
            return []

        raw = await self.__fetchChampionBuild(
            region, 'ranked', championId, positions[0], tier)
        data = raw.get('data') or {}

        result = []

        for item in data.get('counters') or []:
            play = item.get('play') or 0

            # 样本太少的对位胜率没有参考价值
            if play < 200:
                continue

            result.append({
                'championId': item['champion_id'],
                'winRate': item['win'] / play,
                'play': play,
            })

        result.sort(key=lambda x: x['winRate'])

        return result[:limit]


class OpggDataParser:

    @staticmethod
    async def parseRankedTierList(data):
        '''
        召唤师峡谷模式下的原始梯队数据，是所有英雄所有位置一起返回的

        在此函数内按照分路位置将它们分开
        '''

        data = data['data']
        res = {p: []
               for p in ['TOP', 'JUNGLE', 'MID', 'ADC', 'SUPPORT']}

        for item in data:
            championId = item['id']
            name = safeName(championId)
            icon = await safeIcon(connector.getChampionIcon, championId)

            for p in item['positions']:
                position = p['name']

                stats = p['stats']
                tier = stats['tier_data']

                counters = [{
                    'championId': c['champion_id'],
                    'icon': await safeIcon(connector.getChampionIcon,
                                           c['champion_id'])
                } for c in p['counters']]

                res[position].append({
                    'championId': championId,
                    'name': name,
                    'icon': icon,
                    'winRate': stats.get('win_rate'),
                    'pickRate': stats.get('pick_rate'),
                    'banRate': stats.get('ban_rate'),
                    'kda': stats.get('kda'),
                    'tier': tier.get('tier'),
                    'rank': tier.get('rank'),
                    'position': position,
                    'counters': counters,
                })

        # 排名 / 梯队是乱的，所以排个序
        for tier in res.values():
            tier.sort(key=lambda x: x['rank'])

        return res

    @staticmethod
    async def parseOtherTierList(data):
        '''
        处理其他模式下的原始梯队数据
        '''

        data = data['data']
        res = []

        for item in data:
            stats = item['average_stats']

            if stats == None:
                continue

            if stats.get('rank') == None:
                continue

            championId = item['id']
            name = safeName(championId)
            icon = await safeIcon(connector.getChampionIcon, championId)

            res.append({
                'championId': championId,
                'name': name,
                'icon': icon,
                'winRate': stats.get('win_rate'),
                'pickRate': stats.get('pick_rate'),
                'banRate': stats.get('ban_rate'),
                'kda': stats.get('kda'),
                'tier': stats.get('tier'),
                'rank': stats.get('rank'),
                "position": None,
                'counters': [],
            })

        return sorted(res, key=lambda x: x['rank'])

    @staticmethod
    async def parseOtherChampionBuild(data, position):
        data = data['data']

        summary = data['summary']
        championId = summary['id']
        icon = await safeIcon(connector.getChampionIcon, championId)
        name = safeName(championId)

        # 先用平均数据兜底：position 在这个英雄的 positions 里找不到时，
        # 下面的 for 一轮都不进，`stats` 会是 UnboundLocalError。
        stats: dict = summary['average_stats']

        if position != 'none':
            for p in summary['positions']:
                if p['name'] == position:
                    stats = p['stats']
                    break

            winRate = stats.get('win_rate')
            pickRate = stats.get('pick_rate')
            banRate = stats.get('ban_rate')
            kda = stats.get('kda')

            tierData: dict = stats['tier_data']
            tier = tierData.get("tier")
            rank = tierData.get("rank")

        else:
            stats = summary['average_stats']
            winRate = stats.get('win_rate')
            pickRate = stats.get('pick_rate')
            banRate = stats.get('ban_rate')
            kda = stats.get('kda')
            tier = stats.get("tier")
            rank = stats.get("rank")

        summonerSpells = []
        for s in data.get('summoner_spells') or []:
            icons = [await safeIcon(connector.getSummonerSpellIcon, id)
                     for id in s['ids']]

            summonerSpells.append({
                'ids': s['ids'],
                'icons': icons,
                'win': s['win'],
                'play': s['play'],
                'pickRate': s['pick_rate']
            })

        # 这些字段 op.gg 在「新英雄 / 刚上线 / 某分路零样本」时可能整段缺失。
        # 缺一段出装不该让整份 payload 作废 —— 尤其是 BP 浮窗只要 counters。
        skillRows = data.get('skills') or [{}]
        masteryRows = data.get('skill_masteries') or [{}]

        skills = {
            "masteries": masteryRows[0].get('ids') or [],
            "order": skillRows[0].get('order') or [],
            'play': skillRows[0].get('play') or 0,
            'win': skillRows[0].get('win') or 0,
            'pickRate': skillRows[0].get('pick_rate') or 0
        }

        boots = []
        for i in (data.get('boots') or [])[:3]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            boots.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate']
            })

        startItems = []
        for i in (data.get('starter_items') or [])[:3]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            startItems.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate']
            })

        coreItems = []
        for i in (data.get('core_items') or [])[:5]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            coreItems.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate']
            })

        lastItems = []
        for i in (data.get('last_items') or [])[:16]:
            lastItems.append(await safeIcon(connector.getItemIcon, i['ids'][0]))

        strongAgainst = []
        weakAgainst = []

        for c in data.get('counters') or []:
            winRate = c['win'] / c['play']
            arr = strongAgainst if winRate >= 0.5 else weakAgainst

            arr.append({
                'championId': (id := c['champion_id']),
                'name': safeName(id),
                'icon': await safeIcon(connector.getChampionIcon, id),
                'play': c['play'],
                'win': c['win'],
                'winRate': winRate
            })

        strongAgainst.sort(key=lambda x: -x['winRate'])
        weakAgainst.sort(key=lambda x: x['winRate'])

        perks = [{
            'primaryId': (mainId := perk['primary_page_id']),
            "primaryIcon": await safeIcon(connector.getRuneIcon, mainId),
            'secondaryId': (subId := perk['secondary_page_id']),
            "secondaryIcon": await safeIcon(connector.getRuneIcon, subId),
            'perks': (perkIds := perk['primary_rune_ids']+perk['secondary_rune_ids']+perk['stat_mod_ids']),
            "icons": [await safeIcon(connector.getRuneIcon, id) for id in perkIds],
            'play': perk['play'],
            'win': perk['win'],
            'pickRate': perk['pick_rate'],
        } for perk in data.get('runes') or []
        ]

        return {
            "summary": {
                'name': name,
                'championId': championId,
                'icon': icon,
                'position': position,
                'winRate': winRate,
                'pickRate': pickRate,
                'banRate': banRate,
                'kda': kda,
                'tier': tier,
                'rank': rank
            },
            "summonerSpells": summonerSpells,
            "championSkills": skills,
            "items": {
                "boots": boots,
                "startItems": startItems,
                "coreItems": coreItems,
                "lastItems": lastItems,
            },
            "counters": {
                "strongAgainst": strongAgainst,
                "weakAgainst": weakAgainst,
            },
            "perks": perks,
        }

    @staticmethod
    async def parseArenaChampionBuild(data):
        data = data['data']

        summary = data['summary']
        championId = summary['id']
        name = safeName(championId)
        icon = await safeIcon(connector.getChampionIcon, championId)

        stats = summary['average_stats']
        play = stats['play']
        winRate = stats['win'] / play
        firstRate = stats['first_place'] / play
        averagePlace = stats['total_place'] / play
        pickRate = stats['pick_rate']
        banRate = stats['ban_rate']
        tier = stats['tier']

        skills = {
            "masteries": data['skill_masteries'][0]['ids'],
            "order": data['skills'][0]['order'],
            'play': data['skills'][0]['play'],
            'win': data['skills'][0]['win'],
            'pickRate': data['skills'][0]['pick_rate']
        }

        boots = []
        for i in data['boots'][:3]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            boots.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate'],
                "averatePlace": i['total_place'] / i['play'],
                "firstRate": i['first_place'] / i['play']
            })

        startItems = []
        for i in data['starter_items'][:3]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            startItems.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate'],
                "averatePlace": i['total_place'] / i['play'],
                "firstRate": i['first_place'] / i['play']
            })

        coreItems = []
        for i in data['core_items'][:5]:
            icons = [await safeIcon(connector.getItemIcon, id) for id in i['ids']]
            coreItems.append({
                "icons": icons,
                "play": i['play'],
                "win": i['win'],
                'pickRate': i['pick_rate'],
                "averatePlace": i['total_place'] / i['play'],
                "firstRate": i['first_place'] / i['play']
            })

        lastItems = []
        for i in data['last_items'][:16]:
            lastItems.append(await safeIcon(connector.getItemIcon, i['ids'][0]))

        augments = []
        for item in data['augment_group']:
            arr = [{
                "id": (augId := aug['id']),
                "icon": await safeIcon(connector.getAugmentIcon, augId),
                "name": safeAugmentName(augId),
                "win": aug['win'],
                'play': aug['play'],
                "totalPlace": aug['total_place'],
                "firstPlace": aug['first_place'],
                'pickRate': aug['pick_rate']
            }for aug in item['augments']]

            augments.append(arr)

        synergies = [{
            "championId": (chId := syn['champion_id']),
            'icon': await safeIcon(connector.getChampionIcon, chId),
            "name": safeName(chId),
            "win": syn['win'],
            'play': syn['play'],
            "totalPlace": syn['total_place'],
            "firstPlace": syn['first_place'],
            'pickRate': syn['pick_rate']
        }for syn in data['synergies']]

        return {
            "summary": {
                "name": name,
                "icon": icon,
                "championId": championId,
                "play": play,
                "winRate": winRate,
                "firstRate": firstRate,
                "averagePlace": averagePlace,
                "pickRate": pickRate,
                "banRate": banRate,
                "tier": tier,
                "position": "none"
            },
            "championSkills": skills,
            "items": {
                "boots": boots,
                "startItems": startItems,
                "coreItems": coreItems,
                "lastItems": lastItems,
            },
            "augments": augments,
            "synergies": synergies,
        }


opgg = Opgg()
