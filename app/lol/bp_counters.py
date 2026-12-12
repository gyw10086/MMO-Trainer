# coding: utf-8
"""BP 浮窗用的国服对位数据（双向全量，由浮窗自己分页）

和 OP.GG 出装页共用 `lol_101strategy_confront`，区别有两点：

1. 一次把 `low_op_details`（他打不过）和 `high_op_details`（他压制）都取出来；
2. 缓存按英雄单独失效 —— 浮窗上的 ⟳ 只刷当前这一个，不连累别人。

`limit` 的语义：**≤ 0 表示不限量**。浮窗每张卡只有 5 行，翻页看后面的名次，
所以默认取全量；出装页那种只想要头几个的调用方才传具体数字。

101 新版本刚上线常常还没统计，这里和它自己页面一样，退到上一版兜底。
"""
import time

from app.common.config import cfg
from app.common.logger import logger
from app.lol.cn_strategy import (CnStrategy, CONFRONT_PATH, cnStrategy,
                                 extractRaw, parseConfrontBoth)
from app.lol.opgg import opgg

TAG = 'BpCounters'

# 有数据缓存 30 分钟，空结果只缓存 3 分钟（接口抽风时别一直打）
CACHE_TTL = 30 * 60
EMPTY_TTL = 3 * 60

# 101 的分路写法 -> OP.GG 的写法
OPGG_POSITION = {
    'TOP': 'TOP',
    'JUNGLE': 'JUNGLE',
    'MIDDLE': 'MID',
    'BOTTOM': 'ADC',
    'SUPPORT': 'SUPPORT',
}

# 数据源在界面上怎么称呼。浮窗的空态文案要靠它 —— 写死「国服」就会在
# 切成韩服以后继续说国服，那正是「切了数据源但提示还留在国服」的来源。
SOURCE_NAMES = {
    'cn': '国服 101',
    'kr': 'OP.GG 外服',
    'global': 'OP.GG 外服',
}

# 外服对位的样本下限。op.gg 的 counters 里混着个位数场次的对位，1 场 1 胜
# 就是 100%，直接铺进「他打不过 / 他压制」等于造谣。出装页（opgg.py）取的
# 是 200；BP 阶段的对位样本本来就少，这里只拦掉个位数噪声，别把钻石以上的
# 真实数据（往往只有十几场）当噪声丢掉。
MIN_OPGG_PLAY = 10


def _slice(items, limit):
    """按 limit 截断；limit ≤ 0 时原样返回

    不能直接写 `items[:limit]` —— limit=0 会切出空列表，而那正是「不限量」
    传进来的值，两个语义撞在同一个数字上。`None` 也一并当不限量。
    """
    items = items or []

    if not limit or limit <= 0:
        return items

    return items[:limit]


class BpCounters:
    def __init__(self):
        self.__cache = {}

    # ---------------------------------------------------------------- 缓存
    def invalidate(self, championId=None):
        """清缓存；给了英雄就只清这个英雄的所有分路/段位"""
        if championId is None:
            self.__cache.clear()
            return

        for key in list(self.__cache):
            if key[1] == int(championId):
                self.__cache.pop(key, None)

    def cachedAt(self, championId, position, tier):
        """返回该英雄这条缓存的写入时间戳，没有返回 0"""
        lane = CnStrategy.laneOf(position)

        if not lane or not championId:
            return 0

        region = cfg.get(cfg.opggRegion) or 'cn'
        key = (region, int(championId), lane, tier)
        item = self.__cache.get(key)

        return item[1] if item else 0

    # ---------------------------------------------------------------- 查询
    async def getPair(self, championId, position, tier, limit=5) -> dict:
        """双向对位，数据源跟着 OP.GG 弹窗的地区下拉走

        @param limit: 每列最多取几条；**≤ 0 = 不限量**（浮窗翻页用这个）
        @return: {'weak': [...], 'strong': [...], 'version': '',
                  'lane': 'MIDDLE', 'at': 时间戳, 'source': '国服 101',
                  'reason': 'ok'}

        `reason` 是给界面用的「为什么是空的」：`ok` 有数据、`no-data`
        数据源确实没统计、`error` 请求/解析失败（可以重试）、`no-lane`
        连分路都没有。以前这四种情况都返回一份空列表，浮窗只能含糊地说
        「暂无」，用户没法判断是没数据还是坏了。
        """
        # 国服走 101，韩服/全部地区走 OP.GG；默认（新装）是国服
        region = cfg.get(cfg.opggRegion) or 'cn'
        source = self.sourceName(region)
        lane = CnStrategy.laneOf(position)

        if not lane or not championId:
            return self.empty('no-lane', source)

        key = (region, int(championId), lane, tier)
        now = time.time()

        hit = self.__cache.get(key)

        if hit and hit[0] > now:
            return hit[2]

        if region == 'cn':
            payload = await self.__fetch(championId, lane, tier, limit)
        else:
            # OP.GG 的 session 平时靠「客户端启动」或「打开 OP.GG 窗口」拉起。
            # BP 期间从国服直接切到韩服时没人调 start()，session 还是 None，
            # 下面 __fetchOpgg 会抛 AttributeError 并被吞成空结果 ——
            # 用户看到的就是「切了数据源，浮窗全变暂无」。start() 是幂等的，放心调。
            await opgg.start()
            payload = await self.__fetchOpgg(region, championId, lane, tier, limit)

        ttl = CACHE_TTL if (payload['weak'] or payload['strong']) else EMPTY_TTL

        self.__cache[key] = (now + ttl, now, payload)

        return payload

    @staticmethod
    def sourceName(region) -> str:
        """数据源的中文名（空态文案 / 菜单标题共用）"""
        return SOURCE_NAMES.get(region or 'cn', 'OP.GG 外服')

    @staticmethod
    def empty(reason: str = '', source: str = '') -> dict:
        return {'weak': [], 'strong': [], 'version': '', 'lane': '',
                'at': 0, 'source': source, 'reason': reason}

    # ------------------------------------------------------------ 国服 101
    async def __fetch(self, championId, lane, tier, limit) -> dict:
        itier = CnStrategy.tierOf(tier)

        try:
            versions = await cnStrategy.getVersionNames()
        except Exception as e:
            logger.warning(f'101 版本列表失败: {e}', TAG)
            versions = ()

        # 有没有任何一版真的回了响应。「所有版本都请求失败」和「接口回了但
        # 没统计」是两件事：前者要提示重试，后者只能等它出数据。
        answered = False
        lastError = None

        for version in versions[:2]:
            params = {
                'championid': championId,
                'lane': lane,
                'itier': itier,
                'version_id': version,
            }

            try:
                raw = extractRaw(await cnStrategy.request(CONFRONT_PATH, params))
            except Exception as e:
                lastError = e
                logger.warning(
                    f'confront {championId} {lane} v{version} failed: {e}', TAG)
                continue

            answered = True
            weak, strong = parseConfrontBoth(raw)

            if weak or strong:
                return {
                    'weak': self.__rows(weak, limit),
                    'strong': self.__rows(strong, limit),
                    'version': version,
                    'lane': lane,
                    'at': time.time(),
                    'source': '国服 101',
                    'reason': 'ok',
                }

        if not answered and lastError:
            logger.warning(f'confront {championId} {lane} 全部版本失败: {lastError}',
                           TAG)

        return {'weak': [], 'strong': [], 'version': '', 'lane': lane,
                'at': time.time(), 'source': '国服 101',
                'reason': 'no-data' if answered else 'error'}

    @staticmethod
    def __rows(items, limit):
        rows = []

        for item in _slice(items, limit):
            championId = item.get('championId') or 0

            if championId:
                rows.append({
                    'championId': int(championId),
                    'winRate': float(item.get('winRate') or 0),
                })

        return rows

    # ------------------------------------------------------------ 外服 OP.GG
    async def __fetchOpgg(self, region, championId, lane, tier, limit) -> dict:
        position = OPGG_POSITION.get(lane, 'MID')

        try:
            raw = await opgg.getChampionBuild(
                region, 'ranked', championId, position, tier)
        except Exception as e:
            logger.warning(
                f'opgg counters {championId} {position} failed: {e}', TAG)
            return {'weak': [], 'strong': [], 'version': '', 'lane': lane,
                    'at': time.time(), 'source': 'OP.GG 外服', 'reason': 'error'}

        data = (raw or {}).get('data') or {}
        counters = data.get('counters') or {}

        weak = self.__opggRows(counters.get('weakAgainst'), limit)
        strong = self.__opggRows(counters.get('strongAgainst'), limit)

        # op.gg 里这个英雄没有这个分路时，getChampionBuild 会悄悄换成它的
        # 第一个分路去查。浮窗的卡片标题写的是这局的分路，数据却是另一个
        # 分路的 —— 至少留一条日志，别让排查时完全看不出来。
        resolved = ((data.get('summary') or {}).get('position')
                    or '')

        if resolved and resolved.upper() != position.upper():
            logger.info(
                f'opgg {region} {championId} 无 {position} 数据，已改用 {resolved}',
                TAG)

        return {
            'weak': weak,
            'strong': strong,
            'version': (raw or {}).get('version') or '',
            'lane': lane,
            'at': time.time(),
            'source': 'OP.GG 外服',
            'reason': 'ok' if (weak or strong) else 'no-data',
        }

    @staticmethod
    def __opggRows(items, limit):
        rows = []
        noise = []

        for item in items or []:
            championId = item.get('championId') or 0

            if not championId:
                continue

            play = int(item.get('play') or 0)
            row = {
                'championId': int(championId),
                'winRate': float(item.get('winRate') or 0),
                'play': play,
            }

            # play 缺失（老格式 / 别的数据源）不当作噪声，一律留下；
            # 只有明确低于下限的才先放一边。
            if play and play < MIN_OPGG_PLAY:
                noise.append(row)
            else:
                rows.append(row)

        # 全是小样本也别返回空 —— 那会让浮窗说「暂无该对位统计」，
        # 而数据其实是有的，只是不够厚。
        return _slice(rows or noise, limit)


bpCounters = BpCounters()
