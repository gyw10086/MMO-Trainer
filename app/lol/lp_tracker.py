# coding:utf-8
"""排位胜点变化（LP delta）采集

用户需求：「对战记录除了基础信息我还希望看到加了或减少多少胜点」。

**为什么不能算 `leaguePoints` 的差**
`/lol-ranked/v1/ranked-stats/{puuid}`（LCU）和 SGP 的 `leaguePoints` 都是
**段内分**：0~100 的循环值。升段时 99 → 5，直接做差得到 -94，而实际是 +6。
SGP 的 `/leagues-ledge/v2/rankedStats/puuid/{puuid}` 里有一个赛季累计胜点
`cumulativeLp`，跨段位单调（实测单双 1740、灵活 1936），只有它能做差。
拿不到 `cumulativeLp` 就退回「—」，绝不用 `leaguePoints` 凑。

`cumulativeLp` 的语义已按实测反推验算过（黑铁 IV 起算、每小段 100）：
  铂金 III = 1600（到铂金 IV）+ 100（IV→III）+ 40（段内分）= 1740 ✓
  铂金 I   = 1600 + 300 + 36 = 1936 ✓
两处都对得上，所以它就是「从最低段位起算的总胜点」，**做差就是真实 LP 变化，
升段也不会跳变**。主路径只用它。

**为什么还要用 `wins + losses` 判「只打了一局」**
只看 `gameId` 不够。用户关掉工具去打三局再回来，`cumulativeLp` 已经涨了
一大截，把总差值算到最新那一局头上就是 +60 这种假数字。可靠判据是 SGP
每个队列里的 `wins` / `losses`：
  * 存档里记下 `played = wins + losses`
  * 采样时再读一次 `played`
  * `played` 比上次 **多 1** 才允许写 delta
  * 多了 **0**（还没结算）→ 继续轮询
  * 多了 **≥2**（中间漏了局）→ 不写 delta，只把基线更新成当前值后收工

**采集时序**（只在应用运行期间，不回溯历史）
  1. 订阅 `signalBus.gameStatusChanged`，记住上一帧 phase；
  2. 上一帧是 `InProgress`，新一帧落进结算 / 回大厅那几个 phase → 刚打完一局，
     进入「待采样」；
  3. 待采样期间每 3 秒轮询一次（最多 120 秒）：
     - SGP 拿 `cumulativeLp` + `played`（单双 / 灵活分开）
     - 拿最新一局的 `gameId` + `queueId`
     - 420 比单双、440 比灵活的；
  4. 同时满足才写档：队列是 420/440、`played` 正好 +1、`cumulativeLp` 与
     上次快照不相等、这个 `gameId` 没记过；
  5. 120 秒没变化 → 只写一条 debug 日志，**不写 0**（写 0 等于撒谎）；
  6. 赛季号变了 → 清空 entries 重新开始，跨赛季做差没有意义。

**外服降级**：`connector.inTencent` 为假时没有 SGP（也就没有 `cumulativeLp`），
直接不采集，`deltaFor()` 恒 `None`，UI 显示「—」。

存储：`%APPDATA%\\Seraphine\\lp_history.json`（可用 `LpTracker(path)` /
`setPath()` 重定向，测试必须重定向到临时目录，不许碰用户真实目录）。

    {
      "schema": 1,
      "season": {"RANKED_SOLO_5x5": 23, "RANKED_FLEX_SR": 23},
      "last":   {"RANKED_SOLO_5x5": {"cumulativeLp": 1740, "played": 220,
                                      "gameId": 123, "at": 1700000000}},
      "entries": {"123456": {"queueType": "RANKED_SOLO_5x5", "delta": 22, "lp": 40,
                             "tier": "PLATINUM", "division": "III",
                             "cumulativeLp": 1762, "at": 1700000000}}
    }

所有读写都容错：文件不存在 / JSON 坏 / 目录不可写 → 一律当空档，
不抛、不影响主流程。
"""
import asyncio
import json
import os
import time

from app.common.logger import logger
from app.common.signals import signalBus
from app.lol.connector import connector

TAG = 'LpTracker'

SCHEMA = 1

#: 只有这两个队列的胜点变化有意义（420 单双 / 440 灵活）
RANKED_QUEUES = (420, 440)

#: queueId → SGP `queueType`
QUEUE_TYPE_BY_QUEUE = {420: 'RANKED_SOLO_5x5', 440: 'RANKED_FLEX_SR'}

#: 跟踪顺序固定，写档 / 日志才稳定
QUEUE_TYPES = ('RANKED_SOLO_5x5', 'RANKED_FLEX_SR')

#: 一局正在打
GAME_PHASE = 'InProgress'

#: 打完之后的 phase：结算 / 等结算 / 回大厅 / 重新排 / 选人
RESAMPLE_PHASES = frozenset((
    'EndOfGame', 'WaitingForStats', 'PreEndOfGame',
    'Lobby', 'Matchmaking', 'ChampSelect',
))

POLL_INTERVAL = 3.0      # 秒
# 基线采样最多重试几次（3 秒一次 ≈ 30 秒）：SGP token 一般几秒内就到
PRIME_ATTEMPTS = 10
PRIME_INTERVAL = 3.0
# 「当前登录账号」还没解析出来时，多久问一次
RESOLVE_ATTEMPTS = 40
RESOLVE_INTERVAL = 3.0
POLL_TIMEOUT = 120.0     # 秒：超过就收工，别无限跑
MAX_ENTRIES = 500        # 只留最近 500 条

#: 查不到的占位符（不要隐藏整列，也不要用平均值估算）
PLACEHOLDER = '—'


def normalizeGameId(gameId):
    """gameId → int；认不出返回 None

    `parseGameData()` 给的是 int，但从 JSON / UI 传过来时可能是
    `'123456'` 甚至 `123456.0`，三种都得认。
    """
    if gameId is None or isinstance(gameId, bool):
        return None

    try:
        # 先 float 再 int：'123456.0' 也能过
        value = int(float(gameId))
    except (TypeError, ValueError, OverflowError):
        return None

    return value if value > 0 else None


def toInt(value, default=None):
    """容错取整（LP / 时长这类字段偶尔是字符串）"""
    if value is None or isinstance(value, bool):
        return default

    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def deltaText(delta) -> str:
    """胜点差 → 行内文案

    正数 `+22`、负数 `-18`、0 是 `+0`（不是 `-0`，也不是空）、
    查不到是 `—` 占位。
    """
    value = toInt(delta)

    if value is None:
        return PLACEHOLDER

    if value > 0:
        return f'+{value}'

    if value < 0:
        return f'{value}'

    return '+0'


def parseQueues(stats) -> dict:
    """SGP rankedStats → `{queueType: 该项原始 dict}`

    形状：`{"queues": [{...}, ...], "seasons": {...}}`。`queues` 有的版本是
    list、有的版本是 dict（key 是 queueType），两种都收。
    """
    raw = (stats or {})
    queues = raw.get('queues') if isinstance(raw, dict) else None

    if isinstance(queues, dict):
        queues = list(queues.values())

    if not isinstance(queues, (list, tuple)):
        return {}

    result = {}

    for item in queues:
        if not isinstance(item, dict):
            continue

        queueType = item.get('queueType')

        if isinstance(queueType, str) and queueType:
            result[queueType] = item

    return result


def playedOf(queue):
    """SGP 单个队列的「排位总场次」= `wins + losses`；缺字段返回 None

    这是判断「这一局到底打了几场」的唯一可靠依据。只看 `gameId` 不够：
    用户关掉工具去打三局再回来，`cumulativeLp` 已经涨了一大截，
    把总差值算到最新那一局头上就是 +60 这种假数字。
    """
    if not isinstance(queue, dict):
        return None

    wins = toInt(queue.get('wins'))
    losses = toInt(queue.get('losses'))

    if wins is None or losses is None:
        return None

    return wins + losses


def parseSeasons(stats) -> dict:
    """SGP rankedStats → `{queueType: currentSeasonId}`

    顶层 `seasons` 是 `{"RANKED_SOLO_5x5": {"currentSeasonId": 23}}`；
    也见过 list 形状，两种都收。拿不到就是空字典（不清档）。
    """
    raw = (stats or {})
    seasons = raw.get('seasons') if isinstance(raw, dict) else None

    result = {}

    if isinstance(seasons, dict):
        for queueType, info in seasons.items():
            seasonId = info.get('currentSeasonId') if isinstance(info, dict) else info
            seasonId = toInt(seasonId)

            if isinstance(queueType, str) and seasonId is not None:
                result[queueType] = seasonId

    elif isinstance(seasons, (list, tuple)):
        for info in seasons:
            if not isinstance(info, dict):
                continue

            queueType = info.get('queueType')
            seasonId = toInt(info.get('currentSeasonId'))

            if isinstance(queueType, str) and seasonId is not None:
                result[queueType] = seasonId

    return result


def defaultPath():
    """默认存档路径：和配置文件放同一个目录

    以前这里自己拼 `%APPDATA%\\Seraphine`，但用户数据的位置已经归
    `config.LOCAL_PATH` 管（绿色版是 `<程序目录>\\data\\`）—— 自己再拼一份，
    绿色版就会出现「配置在程序目录、胜点档案还在 C 盘」的割裂。
    """
    from app.common.config import LOCAL_PATH

    if not LOCAL_PATH:
        return None

    return os.path.join(LOCAL_PATH, 'lp_history.json')


class LpTracker:
    """胜点变化采集器

    一个进程一个（模块底部的 `lpTracker`），生命周期跟着「客户端连上 → 断开」。
    采集在 asyncio 事件循环里（qasync），查询在 UI 线程，两者同线程，不需要锁。
    """

    def __init__(self, path=None):
        self.puuid = None

        # 趟号：start / stop 都 +1，所有异步任务带着自己的趟号，
        # 对不上就立刻收工 —— 不用 loading 布尔量（断开后残留的旧趟会
        # 「补写」一条本不该有的记录）
        self.__token = 0
        self.__lastPhase = ''
        self.__sampling = False
        self.__deadline = 0.0
        self.__tasks = set()
        self.__connected = False
        # 正在解析「当前登录账号」的那趟自愈任务（避免相位事件一帧一起，
        # 堆出几十个并发的 getCurrentSummoner）
        self.__resolving = False

        self.__state = self.__emptyState()
        self.__loaded = False

        self.path = path or defaultPath()

    # ------------------------------------------------------------------ 存储
    @staticmethod
    def __emptyState() -> dict:
        return {'schema': SCHEMA, 'season': {}, 'last': {}, 'entries': {}}

    def setPath(self, path):
        """换存储文件（测试 / 调试用），内存里的旧档一起丢掉"""
        self.path = path or None
        self.__state = self.__emptyState()
        self.__loaded = False

    def __ensureLoaded(self):
        if self.__loaded:
            return

        self.__loaded = True

        if not self.path:
            return

        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            # 文件不存在 / 没权限 / JSON 坏 → 当空档，不抛
            return

        if not isinstance(data, dict):
            return

        state = self.__emptyState()

        season = data.get('season')
        if isinstance(season, dict):
            for queueType, seasonId in season.items():
                seasonId = toInt(seasonId)

                if isinstance(queueType, str) and seasonId is not None:
                    state['season'][queueType] = seasonId

        last = data.get('last')
        if isinstance(last, dict):
            for queueType, snapshot in last.items():
                if not isinstance(queueType, str) or not isinstance(snapshot, dict):
                    continue

                cumulativeLp = toInt(snapshot.get('cumulativeLp'))

                if cumulativeLp is None:
                    continue

                state['last'][queueType] = {
                    'cumulativeLp': cumulativeLp,
                    'played': toInt(snapshot.get('played')),
                    'gameId': normalizeGameId(snapshot.get('gameId')),
                    'at': toInt(snapshot.get('at'), 0),
                }

        entries = data.get('entries')
        if isinstance(entries, dict):
            for key, entry in entries.items():
                gameId = normalizeGameId(key)

                if gameId is None or not isinstance(entry, dict):
                    continue

                state['entries'][str(gameId)] = dict(entry)

        self.__state = state

    def __save(self):
        if not self.path:
            return

        try:
            folder = os.path.dirname(self.path)

            if folder:
                os.makedirs(folder, exist_ok=True)

            # 先写临时文件再换名：写到一半崩掉也不会留下半个 JSON
            tmp = f'{self.path}.tmp'

            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.__state, f, ensure_ascii=False)

            os.replace(tmp, self.path)
        except Exception as e:
            # 目录只读 / 磁盘满 … 一律只记日志，不影响主流程
            logger.debug(f'胜点记录写盘失败（不影响主流程）: {e}', TAG)

    # ------------------------------------------------------------------ 查询
    def record(self, gameId):
        """`gameId` → 记录 dict 副本；没有返回 None"""
        self.__ensureLoaded()

        key = normalizeGameId(gameId)

        if key is None:
            return None

        entry = self.__state['entries'].get(str(key))

        return dict(entry) if isinstance(entry, dict) else None

    def deltaFor(self, gameId):
        """`gameId` → 胜点差 int；没有返回 None（UI 显示「—」）"""
        entry = self.record(gameId)

        if not entry:
            return None

        return toInt(entry.get('delta'))

    def hasRecords(self) -> bool:
        """有没有采集到过任何一局（给 UI 决定「整列要不要显示」）

        刚装上新版 / 换号之后，`entries` 是空的：这时候每一行都只能显示
        「—」。铺一整列破折号既没信息量，又让人以为功能坏了（用户就是这么
        报的）。整列不出现比铺一列「—」干净 —— 和「看别人的生涯不显示胜点
        列」同一个道理，判定放在这里，两个页面共用。
        """
        self.__ensureLoaded()
        return bool(self.__state['entries'])

    def prefetch(self, gameIds) -> dict:
        """批量查，一次把整页要的行取出来（避免每行都读文件）

        @return: `{gameId(int): 记录 dict}`
        """
        self.__ensureLoaded()

        result = {}

        for raw in gameIds or ():
            key = normalizeGameId(raw)

            if key is None or key in result:
                continue

            entry = self.__state['entries'].get(str(key))

            if isinstance(entry, dict):
                result[key] = dict(entry)

        return result

    def attach(self, games) -> list:
        """给一批 game dict 的**副本**注入 `lpDelta` / `lpText`

        生涯页和总览 [04] 共用 `parseGameRows()` 的产出，所以不改那个函数的
        签名 —— 渲染前按当前页的 gameId 批量查一次，把结果注到副本里。
        非排位（大乱斗 / 匹配 / 自定义…）一律 `None`，行内显示「—」。
        """
        games = list(games or [])
        found = self.prefetch([g.get('gameId') for g in games
                               if isinstance(g, dict)])

        result = []

        for game in games:
            if not isinstance(game, dict):
                result.append(game)
                continue

            item = dict(game)
            queueId = toInt(item.get('queueId'))
            delta = None

            if queueId in RANKED_QUEUES:
                entry = found.get(normalizeGameId(item.get('gameId')) or 0)

                if entry:
                    delta = toInt(entry.get('delta'))

            item['lpDelta'] = delta
            item['lpText'] = deltaText(delta)
            result.append(item)

        return result

    # ------------------------------------------------------------------ 采集
    def isAvailable(self) -> bool:
        """国服 + 拿到 SGP token 才采集（外服没有 cumulativeLp）"""
        return bool(getattr(connector, 'inTencent', False)) and \
            bool(getattr(connector, 'sgpToken', None))

    def start(self, puuid=None):
        """客户端连上之后调：挂订阅 + 记一帧基线快照

        `puuid` 拿不到（None / 空串）时**不能就这么算了**：客户端连上那一刻
        往往还没登录完（`getCurrentSummoner()` 直接报错），或者调用它的那条
        启动流程中途抛异常根本没走到。以前这里直接 `return`，结果整场会话
        （可能是好几天）都不采集，用户只看到一列「—」，而且没有任何日志能
        说明原因 —— 实测 `%APPDATA%\\Seraphine\\lp_history.json` 直到用户
        重启才第一次被创建。

        现在空 puuid 也把订阅挂上，并起一趟「拿到账号就正式开跑」的自愈任务；
        相位事件来了也会再踢一次（见 `onPhaseChanged`）。

        注意**不要**退化成 `target = puuid or self.puuid`：换号时那会把
        上一个号的胜点算到新号头上（`stop()` 已经把 puuid 清空了）。
        """
        self.stop()

        self.puuid = puuid
        self.__token += 1
        self.__lastPhase = ''
        self.__sampling = False
        self.__resolving = False
        self.__ensureLoaded()

        try:
            signalBus.gameStatusChanged.connect(self.onPhaseChanged)
            self.__connected = True
        except (TypeError, RuntimeError):
            self.__connected = False

        if not puuid:
            self.__spawn(self.__resolveAndStart(self.__token))
            return

        # 基线：先记下当前 cumulativeLp，否则本次启动后的第一局没有比较基准
        self.__spawn(self.__primeSnapshot(self.__token))

    def switchTo(self, puuid) -> bool:
        """游戏内切号用：`puuid` 非空且与当前不同才重启一趟采集

        客户端进程没重启时（同一次会话里切账号），`__onLolClientStarted`
        不会再跑，采集的 `puuid` 会一直是旧号的 → SGP 查的一直是旧号，
        `playedDelta` 恒为 0，新号打的每一局都显示「—」。

        **`puuid` 为空时什么都不做**（未登录 / 数据不全）：绝不能顺手
        `start(None)` 把采集停掉，那同样会让新号全部变成「—」。

        @return: True 表示真的换了一趟
        """
        if not isinstance(puuid, str):
            return False

        puuid = puuid.strip()

        if not puuid or puuid == self.puuid:
            return False

        self.start(puuid)
        return True

    def stop(self):
        """客户端断开 / 换号时调：摘订阅 + 停轮询（不留空转的定时器）"""
        self.__token += 1
        self.__sampling = False
        self.__resolving = False
        self.__lastPhase = ''
        self.puuid = None

        for task in list(self.__tasks):
            try:
                task.cancel()
            except Exception:
                pass

        self.__tasks.clear()

        if self.__connected:
            self.__connected = False

            try:
                signalBus.gameStatusChanged.disconnect(self.onPhaseChanged)
            except (TypeError, RuntimeError):
                pass

    def isSampling(self) -> bool:
        """是否正在等结算（给测试 / 调试看）"""
        return self.__sampling

    def onPhaseChanged(self, phase):
        """`signalBus.gameStatusChanged` 的槽

        两处自愈都发生在这里 —— 相位事件是「客户端确实在跑」最可靠的信号：

        * 还没拿到 puuid（启动时没登录完 / 启动流程中途抛异常）→ 再解析一次；
        * 拿到了 puuid 但一帧基线都没有（`isAvailable()` 为假时基线采样会
          直接返回，SGP token 是后来才从 websocket 推过来的）→ 补记基线。
          没基线的话这一局只会被记成「缺基线」然后丢掉，白打一局。
        """
        if not self.puuid:
            if not self.__resolving:
                self.__resolving = True
                self.__spawn(self.__resolveAndStart(self.__token))
            return

        if not self.__state['last']:
            self.__spawn(self.__primeSnapshot(self.__token))

        phase = phase if isinstance(phase, str) else ''
        previous = self.__lastPhase
        self.__lastPhase = phase

        if previous != GAME_PHASE or phase not in RESAMPLE_PHASES:
            return

        if self.__sampling:
            return

        self.__sampling = True
        self.__deadline = time.time() + POLL_TIMEOUT
        self.__spawn(self.__poll(self.__token))

    def __spawn(self, coro):
        """把协程挂到当前事件循环；没有循环就丢掉（不抛）"""
        try:
            task = asyncio.ensure_future(coro)
        except RuntimeError:
            coro.close()
            return None

        self.__tasks.add(task)
        task.add_done_callback(self.__tasks.discard)

        return task

    async def __resolveAndStart(self, token):
        """拿不到 puuid 时的自愈：反复问「当前登录的是谁」，拿到就正式开跑

        只在 `start()` 收到的 puuid 为空时用。客户端刚起来那几秒
        `getCurrentSummoner()` 经常报错（还没登录），而这次调用是**一次性**
        的 —— 不重试就等于整场会话都不采集。
        """
        try:
            for _ in range(RESOLVE_ATTEMPTS):
                if token != self.__token or self.puuid:
                    return

                summoner = None

                try:
                    summoner = await connector.getCurrentSummoner()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.debug(f'还拿不到当前登录账号，稍后再试: {e}', TAG)

                puuid = (summoner or {}).get('puuid')

                if puuid:
                    if token == self.__token:
                        logger.info('胜点采集补启动：拿到登录账号', TAG)
                        self.start(puuid)
                    return

                await asyncio.sleep(RESOLVE_INTERVAL)
        finally:
            if token == self.__token:
                self.__resolving = False

    async def __primeSnapshot(self, token):
        """记一帧基线（不写 entries）

        要重试：`sampleOnce()` 在 `isAvailable()` 为假（SGP token 还没从
        websocket 推过来）时直接返回，不写任何快照。只跑一次的话这一整场
        会话都没有基线，之后每打完一局都只能走「缺基线 → 只刷基线」那条
        支路，白丢一局。
        """
        for _ in range(PRIME_ATTEMPTS):
            if token != self.__token:
                return

            try:
                await self.sampleOnce(record=False)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug(f'胜点基线采样失败: {e}', TAG)

            if token != self.__token:
                return

            # 有任一队列的快照就算基线就绪（没打过排位的号可能两个都空）
            if self.__state['last']:
                return

            await asyncio.sleep(PRIME_INTERVAL)

    async def __poll(self, token):
        """待采样期间每 3 秒轮询一次，最多 120 秒"""
        try:
            while token == self.__token and self.__sampling:
                if time.time() >= self.__deadline:
                    # 没看到变化就收工：宁可显示「—」，也不写一个假的 0
                    logger.debug(
                        f'{int(POLL_TIMEOUT)} 秒内没看到胜点变化，本次不记档', TAG)
                    break

                try:
                    done = await self.sampleOnce(record=True)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.debug(f'胜点采样失败: {e}', TAG)
                    done = False

                if done:
                    break

                await asyncio.sleep(POLL_INTERVAL)
        except asyncio.CancelledError:
            raise
        finally:
            if token == self.__token:
                self.__sampling = False

    async def sampleOnce(self, record: bool = True) -> bool:
        """采样一次

        @param record: True = 判定并写档；False = 只更新基线快照
        @return: True 表示这一趟可以收工（记下了 / 确认没有可记的）
        """
        if not self.puuid:
            return True

        # 采样可能早于任何一次查询发生（启动就打完一局），先把盘上的档读进来，
        # 否则这一趟写盘会把历史 entries 用空字典覆盖掉
        self.__ensureLoaded()

        if not self.isAvailable():
            # 外服没有 SGP，也就没有 cumulativeLp：不采集，UI 显示「—」
            return True

        try:
            stats = await connector.getRankedStatsByPuuidViaSGP(self.puuid)
        except Exception as e:
            logger.debug(f'取 rankedStats 失败，继续等: {e}', TAG)
            return False

        self.__applySeasons(parseSeasons(stats))

        queues = parseQueues(stats)
        cumulative = {}

        for queueType in QUEUE_TYPES:
            item = queues.get(queueType)

            if not isinstance(item, dict):
                continue

            value = toInt(item.get('cumulativeLp'))

            if value is not None:
                cumulative[queueType] = (value, item)

        if not cumulative:
            return False

        latest = await self.__latestGame()

        if latest is None:
            return False

        gameId, queueId = latest
        queueType = QUEUE_TYPE_BY_QUEUE.get(queueId)

        if not record:
            # 基线：所有队列的快照都刷一遍（cumulativeLp / played / gameId 三件套）
            for each, (value, item) in cumulative.items():
                self.__setLast(each, value, playedOf(item), gameId)

            return True

        if queueType is None or queueType not in cumulative:
            # 这局不是排位（大乱斗 / 匹配 / 自定义…）：新对局已经出现，
            # 但胜点无从比较，收工。别在这里耗满 120 秒
            if self.__isNewer(gameId):
                logger.debug(f'最新一局 {gameId} 不是排位，不记胜点', TAG)
                return True

            return False

        value, item = cumulative[queueType]
        played = playedOf(item)
        snapshot = self.__state['last'].get(queueType) or {}
        lastLp = toInt(snapshot.get('cumulativeLp'))
        lastPlayed = toInt(snapshot.get('played'))
        lastGameId = normalizeGameId(snapshot.get('gameId'))
        recorded = str(gameId) in self.__state['entries']

        if recorded:
            # 这个 gameId 已经记过了，收工
            return True

        if lastLp is None or lastPlayed is None or played is None:
            # 没有可比基线：本次启动的第一局，或者是升级前写的老存档
            # （没有 played 就判断不出打了几场）。只刷基线，让它显示「—」
            logger.debug(f'{queueType} 缺基线或缺 played，本次不记胜点', TAG)
            self.__setLast(queueType, value, played, gameId)
            return True

        playedDelta = played - lastPlayed

        if playedDelta == 0:
            # 场次还没涨：结算结果还没落地。继续轮询（不要拿 cumulativeLp
            # 的差硬写，那可能是段位衰减 / 掉分局等其他改动）
            return False

        if playedDelta != 1:
            # 一局之内涨了不止一场（关掉工具去打了几局 / 断线 / 跨进程），
            # 或者场次反而变少（统计被重置）：`cumulativeLp` 的差不能算到
            # 最新这一局头上，那是「+60」这种假数字。只更新基线，这局显示「—」
            logger.info(
                f'{queueType} 期间场次变化 {playedDelta:+d}（不是正好一局），'
                f'只更新基线不写 delta', TAG)
            self.__setLast(queueType, value, played, gameId)
            return True

        # 到这里可以确定：正好只差一局
        if value == lastLp:
            # `played` 先落地、`cumulativeLp` 后落地的情况：再等一轮。
            # 真的 0 变动的话会走 120 秒超时，显示「—」——
            # 宁可空着，也不写一个假的 +0
            return False

        if lastGameId is not None and gameId <= lastGameId:
            # 同一局 / 更旧的对局号：不是新的一局，继续等新纪录出现
            return False

        self.__addEntry(gameId, queueType, value - lastLp, value, item)
        self.__setLast(queueType, value, played, gameId)
        return True

    # ------------------------------------------------------------------ 内部
    async def __latestGame(self):
        """最新一局的 `(gameId, queueId)`；拿不到返回 None"""
        data = None

        try:
            data = await connector.getSummonerGamesByPuuidViaSGP(self.puuid, 0, 1)
        except Exception as e:
            logger.debug(f'SGP 取最新对局失败，退回 LCU: {e}', TAG)

        games = connector.normalizeMatchlist(data) if data is not None else []

        if not games:
            try:
                data = await connector.getSummonerGamesByPuuid(self.puuid, 0, 1)
                games = connector.normalizeMatchlist(data)
            except Exception as e:
                logger.debug(f'取最新对局失败: {e}', TAG)
                return None

        for item in games:
            game = item

            if isinstance(item, dict) and 'gameId' not in item:
                # SGP 的 SUMMARY 外面包一层 metadata + json
                game = item.get('json') or {}

                if isinstance(game, str):
                    try:
                        game = json.loads(game)
                    except ValueError:
                        continue

            if not isinstance(game, dict):
                continue

            gameId = normalizeGameId(game.get('gameId'))

            if gameId is None:
                continue

            return gameId, toInt(game.get('queueId'))

        return None

    def __lastGameId(self):
        ids = []

        for snapshot in self.__state['last'].values():
            if not isinstance(snapshot, dict):
                continue

            gameId = normalizeGameId(snapshot.get('gameId'))

            if gameId is not None:
                ids.append(gameId)

        return max(ids) if ids else None

    def __isNewer(self, gameId) -> bool:
        gameId = normalizeGameId(gameId)

        if gameId is None:
            return False

        lastGameId = self.__lastGameId()

        return lastGameId is None or gameId > lastGameId

    def __setLast(self, queueType, cumulativeLp, played, gameId):
        self.__ensureLoaded()
        # 四项都存：事后排查「为什么这局没记上」时，有完整快照才还原得出来
        self.__state['last'][queueType] = {
            'cumulativeLp': cumulativeLp,
            'played': played,
            'gameId': normalizeGameId(gameId),
            'at': int(time.time()),
        }
        self.__save()

    def __addEntry(self, gameId, queueType, delta, cumulativeLp, item):
        self.__ensureLoaded()
        self.__state['entries'][str(gameId)] = {
            'queueType': queueType,
            'delta': int(delta),
            'lp': toInt(item.get('leaguePoints')),
            'tier': item.get('tier') or '',
            'division': item.get('division') or '',
            'cumulativeLp': int(cumulativeLp),
            'at': int(time.time()),
        }

        logger.info(f'记录胜点变化 {gameId} {queueType} {delta:+d}', TAG)

        self.__trim()
        self.__save()

    def __trim(self):
        """只留最近 `MAX_ENTRIES` 条（按 at 裁旧留新）"""
        entries = self.__state['entries']

        if len(entries) <= MAX_ENTRIES:
            return

        ordered = sorted(entries.items(),
                         key=lambda kv: toInt(kv[1].get('at'), 0)
                         if isinstance(kv[1], dict) else 0,
                         reverse=True)
        self.__state['entries'] = dict(ordered[:MAX_ENTRIES])

    def __applySeasons(self, seasons) -> bool:
        """赛季号变了就清档（跨赛季做差没有意义）"""
        seasons = seasons or {}

        if not seasons:
            return False

        self.__ensureLoaded()

        stored = self.__state.get('season') or {}
        changed = False

        for queueType, seasonId in seasons.items():
            if stored.get(queueType) is not None and stored[queueType] != seasonId:
                changed = True
                break

        if changed:
            logger.info(f'赛季变化 {stored} → {seasons}，清空胜点记录', TAG)
            self.__state['season'] = dict(seasons)
            self.__state['last'] = {}
            self.__state['entries'] = {}
            self.__save()
            return True

        merged = dict(stored)
        merged.update(seasons)

        if merged != stored:
            self.__state['season'] = merged
            self.__save()

        return False


#: 进程内单例：生命周期由 `main_window` 的「客户端连上 / 断开」驱动
lpTracker = LpTracker()
