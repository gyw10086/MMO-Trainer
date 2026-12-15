import asyncio
import inspect
import json
import os
import re
import subprocess
import threading
import time
import traceback
from asyncio import CancelledError
from collections import deque

import aiohttp
import requests
from PyQt5.QtCore import QObject

from app.common.config import cfg, Language
from app.common.logger import logger
from app.common.signals import signalBus
from app.common.util import (getPortTokenServerByPid, getTasklistPath, getLolClientPid,
                             LcuCredentialsUnavailable)
from app.lol.exceptions import *

requests.packages.urllib3.disable_warnings()

TAG = "Connector"

# ---------------------------------------------------------------- 原始对局
# 侦查卡和赛后复盘要的是「一局里每一个人」的统计，而 `getRecentGames` 归一化
# 之后只剩本人那一条 participant —— 别人全被 `__sgpGameToLcu` 丢掉了。
# 所以另开一条读法，直出 SGP 的原始对局（每局 10 条 participant，156 个字段）。
#
# 限速是必需的：侦查卡一局要查 10 个人，不排队就是 10 个并发，SGP 会限流。
# 实测连续打十几下就开始返回空 games，且**不报错**（返回 `{"games": []}`），
# 表现是「查了但什么都没有」，比报错更难查。
RAW_GAME_GAP = 0.25        # 两次原始对局请求的最小间隔（秒）
RAW_GAME_TTL = 10 * 60     # 同一份原始对局缓存多久（一局里反复看不会重复拉）
RAW_GAME_MAX = 16          # 缓存最多留几个 (puuid, count)，超了淘汰最旧的
SGP_POSITION_MAX = 12      # 分路表只记最近几个 (puuid, count)，表本身很小


class ReplayUnavailable(Exception):
    """客户端没有这局的回放文件（太旧、换过区、或者根本没有缓存）"""


class PastRequest:
    def __init__(self, func: str, params_dict, kwargs):
        self.func = func  # 此处需要 func.__name__ 而不是 func 本身的 obj
        self.params_dict = params_dict
        self.kwargs = kwargs
        self.response = None
        self.timestamp = time.time()

    def __str__(self):
        # 如果是 None 的成员, 不会被打印; 没打印 response 就是没有响应;
        attrs = [f"{k}={v!r}" for k, v in self.__dict__.items()
                 if v is not None]
        return f"PastRequest({', '.join(attrs)})"


def needLcu():
    def decorator(func):
        async def wrapper(*args, **kwargs):
            if connector.lcuSess is None:
                raise ReferenceError

            return await func(*args, **kwargs)

        return wrapper

    return decorator


def retry(count=5, retry_sep=0):
    def decorator(func):
        async def wrapper(*args, **kwargs):
            logger.info(f"call %s" % func.__name__, TAG)

            # 获取函数的参数信息
            func_params = inspect.signature(func).parameters
            param_names = list(func_params.keys())

            tmp_args = args
            if param_names[0] == "self":
                # args[0] 是 self(connector) 的实例, 兼容静态方法
                param_names = param_names[1:]
                tmp_args = args[1:]

            # 构建参数字典，将参数名与对应的实参值一一对应
            params_dict = {param: arg for param,
                           arg in zip(param_names, tmp_args)}

            logger.debug(f"args = {params_dict}|kwargs = {kwargs}", TAG)
            # logger.debug(f"args = {args[1:]}|kwargs = {kwargs}", TAG)

            with connector.dqLock:
                req_obj = PastRequest(
                    func.__name__,
                    params_dict,
                    kwargs
                )
                connector.callStack.append(req_obj)

            exce = None
            for _ in range(count):
                try:
                    async with connector.semaphore:
                        res = await func(*args, **kwargs)
                except CancelledError:
                    # Fix: 使用 task.cancel() 偶尔会停不下 task -- By Hpero4
                    #   在调用 cancel() 时, 会从调用栈的最底抛出 CancelledError, 最终传递到 loop 终止 task;
                    #   由于 CancelledError 是 BaseException 的子类,
                    #   若 task 恰好跑到被 retry 装饰的函数中, 会被 retry 中的 BaseException 捕获并吞掉, 从而无事发生
                    raise
                except BaseException as e:
                    # 必须用 await, 否则会阻塞 qasync 的 Qt 事件循环导致界面假死
                    await asyncio.sleep(retry_sep)
                    exce = e

                    # SummonerNotFound 再重试会报 429 (限流)
                    if isinstance(e, SummonerNotFound):
                        raise e

                    continue
                else:
                    break
            else:
                # 有异常抛异常, 没异常抛 RetryMaximumAttempts
                exce = exce if exce else RetryMaximumAttempts(
                    "Exceeded maximum retry attempts.")

                # ReferenceError 为 LCU 未就绪仍有请求发送时抛出, 直接吞掉不用提示
                # 其余异常弹一个提示
                if type(exce) is not ReferenceError:
                    signalBus.lcuApiExceptionRaised.emit(
                        func.__name__, exce)

                with connector.dqLock:
                    req_obj.response = exce

                logger.exception(f"exit {func.__name__}", exce, TAG)

                raise exce

            with connector.dqLock:
                req_obj.response = res

            logger.info(f"exit {func.__name__}", TAG)
            logger.debug(f"result = {res}", TAG)

            return res

        return wrapper

    return decorator


class LcuWebSocket():
    def __init__(self, port, token):
        self.port = port
        self.token = token

        self.events = []
        self.subscribes = []

    def subscribe(self, event: str, uri: str = '', type: tuple = ('Update', 'Create', 'Delete')):
        def wrapper(func):
            self.events.append(event)
            self.subscribes.append({
                'uri': uri,
                'type': type,
                'callable': func
            })
            return func

        return wrapper

    def matchUri(self, data):
        for s in self.subscribes:
            # If the 'uri' or 'type' is empty, it matches any event.
            if not (s.get('uri') or s.get('type')) or (
                    data.get('uri') == s['uri'] and data.get('eventType') in s['type']):
                logger.info(s['uri'], TAG)
                logger.debug(data, TAG)
                asyncio.create_task(s['callable'](data))
                # return

    async def runWs(self):
        self.session = aiohttp.ClientSession(
            auth=aiohttp.BasicAuth('riot', self.token),
            headers={
                'Content-type': 'application/json',
                'Accept': 'application/json'
            }
        )
        address = f'wss://127.0.0.1:{self.port}/'
        self.ws = await self.session.ws_connect(address, ssl=False)

        # see: https://hextechdocs.dev/getting-started-with-the-lcu-websocket/
        for event in self.events:
            await self.ws.send_json([5, event])

        while True:
            msg = await self.ws.receive()

            if msg.type == aiohttp.WSMsgType.TEXT and msg.data != '':
                data = json.loads(msg.data)[2]
                self.matchUri(data)
            elif msg.type == aiohttp.WSMsgType.CLOSED:
                logger.info("WebSocket closed", TAG)
                break

        await self.session.close()

    async def start(self):
        if "OnJsonApiEvent" in self.events:
            raise AssertionError(
                "You should not use OnJsonApiEvent to subscribe to all events. If you wish to debug "
                "the program, comment out this line.")
        # 防止阻塞 connector.start()
        self.task = asyncio.create_task(self.runWs())

    async def close(self):
        self.task.cancel()
        await self.session.close()


class LolClientConnector(QObject):

    def __init__(self):
        super().__init__()
        self.maxRefCnt = cfg.get(cfg.apiConcurrencyNumber)

        self.semaphore = None
        self.lcuSess = None
        self.sgpSess = None
        self.port = None
        self.token = None
        self.sgpToken = None
        self.server = None
        self.inTencent = False

        self.manager = None
        self.perksStyleCache = None

        self.dqLock = threading.Lock()
        self.callStack = deque(maxlen=10)

        # 原始对局缓存：(puuid, count) -> (过期时间, [game dict])
        self.__rawGames = {}
        self.__sgpPositions = {}
        self.__rawGameAt = 0.0

        # 对局时间轴缓存：gameId -> dict。一局 90KB 左右，关掉复盘再打开不该
        # 重新请求一遍；只留最近 12 局，够翻一页历史
        self.__timelines = {}

    async def autoStart(self):
        '''
        只是为了 debug 的时候省事罢了
        '''
        path = getTasklistPath()
        pid = getLolClientPid(path)

        await self.start(pid)

    async def start(self, pid):
        self.pid = pid

        try:
            self.port, self.token, self.server = getPortTokenServerByPid(pid)
        except:
            signalBus.getCmdlineError.emit()
            return

        self.semaphore = asyncio.Semaphore(self.maxRefCnt)

        await self.__initSessions()
        self.__initPlatformInfo()
        await self.__initManager()
        self.__initFolder()
        await self.__runListener()
        await self.__initRuneStyle()

        logger.critical(f"connector started, server: {self.server}", TAG)

    async def __runListener(self):
        self.listener = LcuWebSocket(self.port, self.token)

        @self.listener.subscribe(event='OnJsonApiEvent_lol-summoner_v1_current-summoner',
                                 uri='/lol-summoner/v1/current-summoner',
                                 type=('Update',))
        async def onCurrentSummonerProfileChanged(event):
            signalBus.currentSummonerProfileChanged.emit(event['data'])

        @self.listener.subscribe(event='OnJsonApiEvent_lol-gameflow_v1_gameflow-phase',
                                 uri='/lol-gameflow/v1/gameflow-phase',
                                 type=('Update',))
        async def onGameFlowPhaseChanged(event):
            signalBus.gameStatusChanged.emit(event['data'])

        @self.listener.subscribe(event='OnJsonApiEvent_lol-champ-select_v1_session',
                                 uri='/lol-champ-select/v1/session',
                                 type=('Update',))
        async def onChampSelectChanged(event):
            signalBus.champSelectChanged.emit(event)

        @self.listener.subscribe(event="OnJsonApiEvent_entitlements_v1_token",
                                 uri='/entitlements/v1/token',
                                 type=("Update",))
        async def onSGPTokenChanged(event):
            self.sgpToken = event['data']['accessToken']

        # @self.listener.subscribe(event='OnJsonApiEvent', type=())
        # async def onDebugListen(event):
        #     print(event)

        await self.listener.start()

    async def close(self):
        try:
            await self.listener.close()
        except:
            pass

        if self.lcuSess:
            await self.lcuSess.close()

        if self.sgpSess:
            await self.sgpSess.close()

        self.__init__()

    async def __initSessions(self):
        self.lcuSess = aiohttp.ClientSession(
            base_url=f'https://127.0.0.1:{self.port}',
            auth=aiohttp.BasicAuth('riot', self.token)
        )

        if not self.server:
            return

        if self.server.lower() in ('hn1', 'hn10', 'bgp2'):
            url = f'https://{self.server.lower()}-k8s-sgp.lol.qq.com:21019'
        else:
            url = f'https://{self.server.lower()}-sgp.lol.qq.com:21019'

        self.sgpSess = aiohttp.ClientSession(
            base_url=url
        )

        self.sgpToken = await self.getSGPtoken()

    def __initFolder(self):
        if not os.path.exists("app/resource/game"):
            os.mkdir("app/resource/game")

        for folder in [
            "champion icons",
            "item icons",
            "profile icons",
            "rune icons",
            "summoner spell icons",
            "augment icons",
            "splashes",
        ]:
            p = f"app/resource/game/{folder}"
            if not os.path.exists(p):
                os.mkdir(p)

    async def __initManager(self):
        items = await self.__json_retry_get("/lol-game-data/assets/v1/items.json")
        spells = await self.__json_retry_get(
            "/lol-game-data/assets/v1/summoner-spells.json")
        runes = await self.__json_retry_get("/lol-game-data/assets/v1/perks.json")
        perks = await self.__json_retry_get("/lol-game-data/assets/v1/perkstyles.json")
        queues = await self.__json_retry_get("/lol-game-queues/v1/queues")
        champions = await self.__json_retry_get(
            "/lol-game-data/assets/v1/champion-summary.json")
        skins = await self.__json_retry_get("/lol-game-data/assets/v1/skins.json")
        augments = await self.__json_retry_get("/lol-game-data/assets/v1/cherry-augments.json")

        self.manager = JsonManager(
            items, spells, runes, queues, champions, skins, perks, augments)

    def __initPlatformInfo(self):
        if self.server:
            platforms = {'tj100', 'hn1', 'cq100',
                         'gz100', 'nj100', 'hn10', 'tj101', 'bgp2'}

            self.inTencent = self.server.lower() in platforms

    async def __initRuneStyle(self):
        res = {}

        for item in self.manager.perks['styles']:
            id = item['id']
            name = item['name']

            slots = []

            for s in item['slots']:
                perks = [{
                    "runeId": perk,
                    "icon": await self.getRuneIcon(perk),
                    "name": self.manager.getRuneName(perk),
                    "desc": self.manager.getRuneDesc(perk),
                } for perk in s['perks']
                ]

                slots.append(perks)

            res[id] = {
                "name": name,
                "icon": await self.getRuneIcon(id),
                "slots": slots
            }

        self.manager.perkStyles = res

    async def __json_retry_get(self, url, max_retries=5):
        """
        根据 httpStatus 字段值, retry 获取数据

        用于软件初始化阶段

        @param url:
        @param max_retries:
        @return: json
        @rtype: dict
        """
        retries = 0
        while retries < max_retries:
            try:
                result = await self.__get(url)
                result = await result.json()

            # 客户端刚打开, Service 正在初始化
            # 有部分请求可能会 ConnectionError, 直接忽略重试
            except aiohttp.ClientConnectorError:
                retries += 1
                await asyncio.sleep(.5)
                continue

            if type(result) is list:
                return result

            # 如果有才判定, 有部分相应成功时没有 httpStatus
            elif result.get("httpStatus") and result.get("httpStatus") != 200:
                await asyncio.sleep(.5)
                retries += 1
            else:
                return result

        # 最大重试次数, 抛异常
        raise RetryMaximumAttempts("Exceeded maximum retry attempts.")

    @retry()
    async def getRuneIcon(self, runeId):
        if runeId == 0:
            return "app/resource/images/rune-0.png"

        icon = f"app/resource/game/rune icons/{runeId}.png"
        if not os.path.exists(icon):
            path = self.manager.getRuneIconPath(runeId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getCurrentSummoner(self):
        res = await self.__get("/lol-summoner/v1/current-summoner")
        res = await res.json()

        if not "summonerId" in res:
            raise ReferenceError()

        return res

    @retry()
    async def getInstallFolder(self):
        res = await self.__get("/data-store/v1/install-dir")
        return await res.json()

    @retry()
    async def getProfileIcon(self, iconId):
        icon = f"./app/resource/game/profile icons/{iconId}.jpg"

        if not os.path.exists(icon):
            path = self.manager.getSummonerProfileIconPath(iconId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getItemIcon(self, iconId):
        if iconId == 0:
            return "app/resource/images/item-0.png"

        icon = f"app/resource/game/item icons/{iconId}.png"

        if not os.path.exists(icon):
            path = self.manager.getItemIconPath(iconId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getAugmentIcon(self, augmentId):
        icon = f"app/resource/game/augment icons/{augmentId}.png"

        if not os.path.exists(icon):
            path = self.manager.getAugmentsIconPath(augmentId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getChampionSplashes(self, skinInfo, isCentered: bool):
        """
        :param skinInfo:
            {
                'skinId': 9000,
                'splashPath': '/lol-game-data/.../xxxx.jpg',
                'uncenteredSplashPath': '/lol-game-data/.../xxxx.jpg'
            }
        :param isCentered: True or False, 表示是否居中

        注, splashPath获取到的原画是居中的;
        如果你希望获取居中原画(如BP或生涯中看到的样式), 请使用'splashPath'

        反之, 'uncenteredSplashPath'获取到的原画则是非居中的;
        """
        splashesId = skinInfo["skinId"]

        if isCentered:
            image = f"app/resource/game/splashes/{splashesId}_centered.jpg"
            url = skinInfo["splashPath"]
        else:
            image = f"app/resource/game/splashes/{splashesId}_uncentered.jpg"
            url = skinInfo["uncenteredSplashPath"]

        if not os.path.exists(image):
            res = await self.__get(url)

            with open(image, "wb") as f:
                f.write(await res.read())

        return image

    @retry()
    async def getSummonerSpellIcon(self, spellId):
        icon = f"app/resource/game/summoner spell icons/{spellId}.png"

        if not os.path.exists(icon):
            path = self.manager.getSummonerSpellIconPath(spellId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getChampionIcon(self, championId) -> str:
        """
        @param championId:
        @return: path
        @rtype: str
        """

        if championId in [-1, 0]:
            return "app/resource/images/champion-0.png"

        icon = f"app/resource/game/champion icons/{championId}.png"

        if not os.path.exists(icon):
            path = self.manager.getChampionIconPath(championId)
            res = await self.__get(path)

            with open(icon, "wb") as f:
                f.write(await res.read())

        return icon

    @retry()
    async def getSummonerByName(self, name):
        params = {"name": name}
        res = await self.__get(f"/lol-summoner/v1/summoners", params)
        res = await res.json()

        return res

    @needLcu()
    async def getSummonerByNameQuiet(self, name):
        """静默版按名查询 (支持 名字#编号)

        观战面板要一次查 10 个人, 用 `@retry()` 版本失败时会重试 5 次并向界面
        抛 `lcuApiExceptionRaised` (弹 InfoBar), 观战时非常吵。这里只发一次请求,
        查不到就返回 None。
        """
        try:
            res = await self.__get("/lol-summoner/v1/summoners",
                                   {"name": name})

            if res.status != 200:
                return None

            data = await res.json()

            return data if data.get("puuid") else None
        except Exception:
            return None

    @needLcu()
    async def getRankedStatsByPuuidQuiet(self, puuid):
        """静默版段位查询, 失败/未定级一律返回 None"""
        try:
            res = await self.__get(f"/lol-ranked/v1/ranked-stats/{puuid}")

            if res.status != 200:
                return None

            data = await res.json()

            return None if "errorCode" in data else data
        except Exception:
            return None

    @retry()
    async def getSummonerByPuuid(self, puuid):
        res = await self.__get(f"/lol-summoner/v2/summoners/puuid/{puuid}")
        res = await res.json()

        if "errorCode" in res and res["httpStatus"] == 400:
            raise SummonerNotFound()

        return res

    @retry(5, 1)
    async def getSummonerGamesByPuuidSlowly(self, puuid, begIndex=0, endIndex=4):
        """
        Retrieves a list of summoner games by puuid using a slow and retry mechanism.

        Parameters:
            puuid (str): The puuid of the summoner.
            begIndex (int): The beginning index of the games to retrieve. Default is 0.
            endIndex (int): The ending index of the games to retrieve. Default is 4.

        Returns:
            list: A list of summoner games.

        Raises:
            SummonerGamesNotFound: If the summoner games are not found.
        """
        params = {"begIndex": begIndex, "endIndex": endIndex}
        res = await self.__get(
            f"/lol-match-history/v1/products/lol/{puuid}/matches", params
        )
        res = await res.json()

        if "games" not in res:
            raise SummonerGamesNotFound()

        return res["games"]

    @retry()
    async def getSummonerGamesByPuuid(self, puuid, begIndex=0, endIndex=4):
        """
        Retrieves a list of summoner games by PUUID.

        Args:
            puuid (str): The PUUID of the summoner.
            begIndex (int, optional): The starting index of the games to retrieve. Defaults to 0.
            endIndex (int, optional): The ending index of the games to retrieve. Defaults to 4.

        Returns:
            list: A list of summoner games.

        Raises:
            SummonerGamesNotFound: If the summoner games are not found.
        """
        params = {"begIndex": begIndex, "endIndex": endIndex}
        res = await self.__get(
            f"/lol-match-history/v1/products/lol/{puuid}/matches", params
        )
        res = await res.json()

        if "games" not in res:
            raise SummonerGamesNotFound()

        return res["games"]

    # SGP 的 participant 是扁平结构（`kills` 直接在 participant 上），
    # LCU 则是 `participants[i]['stats']['kills']`。解析层只认 LCU 那套，
    # 所以在边界处挑字段转一次，别把两种形状漏进业务层。
    SGP_STAT_KEYS = (
        'champLevel', 'kills', 'deaths', 'assists', 'goldEarned',
        'totalMinionsKilled', 'neutralMinionsKilled',
        'totalDamageDealtToChampions', 'gameEndedInEarlySurrender', 'win',
        'item0', 'item1', 'item2', 'item3', 'item4', 'item5', 'item6',
        'perk0',
    )

    @classmethod
    def __sgpGameToLcu(cls, game, puuid):
        """把 SGP SUMMARY 的一场转成 LCU matchlist 的形状

        只保留「本人」这一个 participant：`parseGameData` 只读
        `participants[0]`，而 SGP 里自己是第几个不固定（实测经常是第 3 个）。
        找不到本人返回 None —— 宁可少一场，也不能把别人的数据当他的。
        """
        if not isinstance(game, dict):
            return None

        participants = game.get('participants') or []

        if not participants:
            return None

        me = None

        for participant in participants:
            if participant.get('puuid') == puuid:
                me = participant
                break

        if me is None:
            return None

        stats = {}

        for key in cls.SGP_STAT_KEYS:
            value = me.get(key)

            if value is None:
                value = False if key in ('win', 'gameEndedInEarlySurrender') else 0

            stats[key] = value

        normalized = dict(game)
        normalized['participants'] = [{
            'puuid': puuid,
            'championId': me.get('championId') or 0,
            'spell1Id': me.get('spell1Id') or 0,
            'spell2Id': me.get('spell2Id') or 0,
            'teamPosition': me.get('teamPosition') or '',
            'individualPosition': me.get('individualPosition') or '',
            'lane': me.get('lane') or '',
            'role': me.get('role') or '',
            'stats': stats,
        }]
        return normalized

    # 深翻页的上限：25 页 × 每页 20 场 = 500 场。
    # 大乱斗 / 特殊模式在最近一两百场里可能一场都没有（实测某个号近 20 场
    # 全是 2400，420 要往前翻 190 场才出现），6 页（120 场）根本凑不满。
    MAX_QUEUE_SCAN_PAGES = 25

    @classmethod
    def __normalizeMatchlist(cls, data):
        """把 matchlist / SGP 的 `games` 归一化成 `list[dict]`

        这个字段的形状不可靠：
          * `list[dict]`         —— 文档写的样子
          * `dict`               —— 本机实测
            `/lol-match-history/v1/products/lol/{puuid}/matches` 返回的就是
            `{"games": {"0": "{...}", "1": "{...}"}}`（key 是下标、value 是
            JSON 字符串）
          * 元素本身是 JSON 字符串 —— SGP 某些版本

        旧代码直接 `[g for g in games if g.get('queueId') in queueIds]`，遇到
        dict 就是在遍历 key（str）→ `AttributeError`，还会被上层的 `except`
        吞掉，用户看到的是「0 条、日志里什么都没有」。所以三种形状全部收，
        解析失败的单场跳过，不抛。
        """
        if isinstance(data, dict):
            # 有 `games` 就取里面那层；没有就当成「下标 → 对局」的容器
            inner = data.get('games') if 'games' in data else data
        else:
            inner = data

        if isinstance(inner, dict):
            inner = list(inner.values())

        if not isinstance(inner, (list, tuple)):
            return []

        result = []

        for item in inner:
            if isinstance(item, str):
                try:
                    item = json.loads(item)
                except (TypeError, ValueError):
                    continue

            if isinstance(item, dict):
                result.append(item)

        return result

    @classmethod
    def normalizeMatchlist(cls, data):
        """`__normalizeMatchlist` 的公开入口

        `lp_tracker` 轮询最新一局时要和这里用**同一套**归一化：dict / JSON
        字符串 / list 三种形状各写一遍的话，同一场比赛在不同路径上解析结果
        就会不一样。
        """
        return cls.__normalizeMatchlist(data)

    async def getRecentGamesByQueues(self, puuid, queueIds, count=20,
                                     pageSize=20, maxPages=None, stats=None):
        """按队列取最近 `count` 场，拿不到就少给（不抛）

        LCU 的 matchlist 只缓存最近 20 场，而且**不支持队列过滤**：实测
        `begIndex=20` 仍然返回同一页，传 `queueId` / `queue` 直接把结果变成空。
        所以「切到单双就要 20 场单双」只能去 SGP 的 SUMMARY 上分页翻，
        一页 20 场，**凑够 `count` 就停**，翻到 `MAX_QUEUE_SCAN_PAGES` 页为止。
        某一页空 / 抛异常就收工，返回已经拿到的（宁可少给，不能把整块清空）。

        SGP 用不了（外服 / 没拿到 token）时退回 LCU：只能在那 20 场里筛，
        结果可能不足 `count`，界面按实际条数展示。

        @param stats: 可选出参 dict，回填 `pages`（翻了几页）和 `scanned`
                      （实际看过多少场）。空态文案要用它说「往前翻了 N 场
                      没有单双」，不传不影响结果。
        """
        queueIds = tuple(queueIds or ())

        if stats is not None:
            stats.setdefault('pages', 0)
            stats.setdefault('scanned', 0)

        if not queueIds:
            return []

        limit = (self.MAX_QUEUE_SCAN_PAGES if maxPages is None
                 else max(1, int(maxPages)))

        if self.inTencent and getattr(self, 'sgpToken', None):
            picked = []
            seen = set()
            pages = scanned = 0

            for page in range(limit):
                beg = page * pageSize

                try:
                    data = await self.getSummonerGamesByPuuidViaSGP(
                        puuid, beg, beg + pageSize - 1)
                except Exception as e:
                    logger.warning(f'按队列拉取第 {page} 页失败: {e}', TAG)
                    break

                games = self.__normalizeMatchlist(data)

                if not games:
                    # 空页 = 没有更早的记录了（也可能是这一页被限流），
                    # 把已经拿到的返回去，别把界面清空
                    break

                pages = page + 1
                scanned += len(games)

                for item in games:
                    game = item.get('json') or {}

                    if isinstance(game, str):
                        try:
                            game = json.loads(game)
                        except ValueError:
                            continue

                    if not isinstance(game, dict):
                        continue

                    gameId = game.get('gameId')

                    if not gameId or gameId in seen:
                        continue

                    seen.add(gameId)

                    if game.get('queueId') not in queueIds:
                        continue

                    normalized = self.__sgpGameToLcu(game, puuid)

                    if normalized is None:
                        continue

                    picked.append(normalized)

                # 命中即停：凑够了就别再翻下一批，实测每页 < 100ms 但没人想等
                if len(picked) >= count:
                    break

            if stats is not None:
                stats['pages'] = pages
                stats['scanned'] = scanned

            return picked[:count]

        try:
            data = await self.getSummonerGamesByPuuid(puuid, 0, pageSize - 1)
        except Exception as e:
            logger.warning(f'队列筛选退回 LCU 失败: {e}', TAG)
            return []

        # 兜底也只能筛这 20 场，形状还可能是 dict，先归一化再筛
        games = self.__normalizeMatchlist(data)
        picked = [g for g in games if g.get('queueId') in queueIds][:count]

        if stats is not None:
            stats['pages'] = 1 if games else 0
            stats['scanned'] = len(games)

        return picked

    async def getRecentGames(self, puuid, count=20, pageSize=20,
                             maxPages=None, stats=None):
        """最近 `count` 场，**不限队列**；SGP 优先、LCU 兜底；返回 list[dict]

        「全部」页签以前直接调 `getSummonerGamesByPuuid()`，也就是 LCU 的
        `/lol-match-history/v1/products/lol/{puuid}/matches`。那个接口读的是
        客户端的**本地缓存**：刚启动 / 刚换号、历史还没同步完时实测只回最新
        6 场，界面就是「共 6 场」，而用户实际近 20 场 —— 另外三个页签
        （单双 / 灵活 / 大乱斗）走 SGP 的 SUMMARY 就没有这个问题。

        所以这里把「全部」也挪到 SGP：一页 `pageSize` 场、凑够 `count` 就停，
        上限 `MAX_QUEUE_SCAN_PAGES` 页。SGP 一场都没拿到（外服 / 没 token /
        接口挂了）再退回 LCU —— 宁可少给几场，也不能把整块清空。

        返回的每一条都是 **LCU matchlist 形状**（`participants[0].stats.*`）：
        解析层（`parseSummonerData` / `parseGameData`）只认这一套，两种形状
        不许漏进业务层。

        @param stats: 可选出参 dict，回填 `pages`（翻了几页）和
                      `scanned`（实际看过多少场），不传不影响结果
        """
        count = max(1, int(count or 1))
        pageSize = max(1, int(pageSize or 1))

        if stats is not None:
            stats.setdefault('pages', 0)
            stats.setdefault('scanned', 0)

        limit = (self.MAX_QUEUE_SCAN_PAGES if maxPages is None
                 else max(1, int(maxPages)))

        if self.inTencent and getattr(self, 'sgpToken', None):
            picked = []
            seen = set()
            pages = scanned = 0

            for page in range(limit):
                beg = page * pageSize

                try:
                    data = await self.getSummonerGamesByPuuidViaSGP(
                        puuid, beg, beg + pageSize - 1)
                except Exception as e:
                    logger.warning(f'最近对局第 {page} 页拉取失败: {e}', TAG)
                    break

                games = self.__normalizeMatchlist(data)

                if not games:
                    # 空页 = 没有更早的记录了（也可能是这一页被限流），
                    # 返回已经拿到的，别把界面清空
                    break

                pages = page + 1
                scanned += len(games)

                for item in games:
                    game = item.get('json') or {}

                    if isinstance(game, str):
                        try:
                            game = json.loads(game)
                        except ValueError:
                            continue

                    if not isinstance(game, dict):
                        continue

                    gameId = game.get('gameId')

                    # `gameId` 缺失 / 为 0 = 刚结束但还没结算完的对局，
                    # 塞进列表只会让解析层拿到一场空
                    if not gameId or gameId in seen:
                        continue

                    seen.add(gameId)

                    normalized = self.__sgpGameToLcu(game, puuid)

                    if normalized is None:
                        continue

                    picked.append(normalized)

                # 命中即停：凑够了就别再翻下一批
                if len(picked) >= count:
                    break

            if stats is not None:
                stats['pages'] = pages
                stats['scanned'] = scanned

            if picked:
                result = picked[:count]

                if len(result) < count:
                    logger.warning(
                        f'最近对局只拿到 {len(result)}/{count} 场'
                        f'（SGP 翻了 {pages} 页）', TAG)

                return result

            logger.warning(
                f'SGP 一场都没拿到（翻了 {pages} 页），退回 LCU 兜底', TAG)

        try:
            data = await self.getSummonerGamesByPuuid(puuid, 0, count - 1)
        except Exception as e:
            logger.warning(f'最近对局退回 LCU 失败: {e}', TAG)
            return []

        # LCU 回的是「包裹字典」（`gameCount` / `games` / `gameIndexBegin` ...），
        # 归一化那层会拆掉它；形状再变也不会在这里炸
        games = self.__normalizeMatchlist(data)[:count]

        if stats is not None:
            stats['pages'] = 1 if games else 0
            stats['scanned'] = len(games)

        if len(games) < count:
            logger.warning(
                f'LCU 只拿到 {len(games)}/{count} 场'
                f'（本地缓存可能还没同步完）', TAG)

        return games

    @retry()
    async def getGameDetailByGameId(self, gameId):
        res = await self.__get(f"/lol-match-history/v1/games/{gameId}")

        return await res.json()

    @retry()
    async def getRankedStatsByPuuid(self, puuid):
        res = await self.__get(f"/lol-ranked/v1/ranked-stats/{puuid}")

        res = await res.json()

        if "errorCode" in res:
            raise SummonerRankInfoNotFound()

        return res

    @retry()
    async def setProfileBackground(self, skinId):
        data = {
            "key": "backgroundSkinId",
            "value": skinId,
        }

        res = await self.__post(
            "/lol-summoner/v1/current-summoner/summoner-profile", data=data
        )

        return await res.json()

    @retry()
    async def setProfileBackgroundAugments(self, contentId):
        data = {
            'key': 'backgroundSkinAugments',
            'value': contentId
        }

        res = await self.__post(
            "/lol-summoner/v1/current-summoner/summoner-profile", data=data
        )

        return await res.json()

    @retry()
    async def setOnlineStatus(self, message):
        data = {"statusMessage": message}
        res = await self.__put("/lol-chat/v1/me", data=data)

        return await res.json()

    @retry()
    async def setTierShowed(self, queue, tier, division):
        data = {
            "lol": {
                "rankedLeagueQueue": queue,
                "rankedLeagueTier": tier,
                "rankedLeagueDivision": division,
            }
        }

        res = await self.__put("/lol-chat/v1/me", data=data)

        return await res.json()

    @retry()
    async def reconnect(self):
        return await self.__post("/lol-gameflow/v1/reconnect")

    @retry()
    async def getChallengeTokenCount(self) -> int:
        """当前挂着的成就代币数量（B5-5：移除前先数，删完就查不到了）

        和 `removeTokens()` 同一个数据源：那边把 `challengeIds` 置空，
        这边就是读它。
        """
        res = await self.__get(
            "/lol-challenges/v1/summary-player-data/local-player")
        data = await res.json()

        return len(data.get("challengeIds") or [])

    @retry()
    async def removeTokens(self):
        reference = await self.__get("/lol-chat/v1/me")
        reference = await reference.json()

        banner = reference['lol'].get('bannerIdSelected')

        data = {
            "challengeIds": [],
            "bannerAccent": banner,
        }

        res = await self.__post(
            "/lol-challenges/v1/update-player-preferences/", data=data
        )

        return await res.read()

    @retry()
    async def setProfileIcon(self, iconId):
        data = {"profileIconId": iconId}
        url = "/lol-summoner/v1/current-summoner/icon"

        res = await self.__put(url, data)
        return await res.json()

    @retry()
    async def getChatMe(self):
        res = await self.__get("/lol-chat/v1/me")
        return await res.json()

    @retry()
    async def getCurrentSummonerProfile(self):
        url = "/lol-summoner/v1/current-summoner/summoner-profile"

        res = await self.__get(url)
        return await res.json()

    @retry()
    async def removePrestigeCrest(self):
        ref = await self.__get('/lol-regalia/v2/current-summoner/regalia')
        ref = await ref.json()
        bannerType = ref.get("preferredBannerType")

        data = {
            "preferredCrestType": "prestige",
            "preferredBannerType": bannerType,
            'selectedPrestigeCrest': 22
        }

        res = await self.__put('/lol-regalia/v2/current-summoner/regalia', data=data)
        return await res.json()

    @retry()
    async def create5v5PracticeLobby(self, lobbyName, password):
        data = {
            "customGameLobby": {
                "configuration": {
                    "gameMode": "PRACTICETOOL",
                    "gameMutator": "",
                    "gameServerRegion": "",
                    "mapId": 11,
                    "mutators": {"id": 1},
                    "spectatorPolicy": "AllAllowed",
                    "teamSize": 5,
                },
                "lobbyName": lobbyName,
                "lobbyPassword": password,
            },
            "isCustom": True,
        }
        res = await self.__post("/lol-lobby/v2/lobby", data=data)
        return await res.json()

    @retry()
    async def setOnlineAvailability(self, availability):
        data = {"availability": availability}

        res = await self.__put("/lol-chat/v1/me", data=data)
        return res

    @retry()
    async def acceptMatchMaking(self):
        res = await self.__post("/lol-matchmaking/v1/ready-check/accept")
        return res

    @retry()
    async def getGameflowSession(self):
        # FIXME
        # 若刚进行完一场对局, 随后开启一盘自定义, 玩家在红色方且蓝色方没人时,
        # 该接口会返回上一局中蓝色方的队员信息 (teamOne or teamTwo)
        res = await self.__get("/lol-gameflow/v1/session")
        return await res.json()

    @retry()
    async def getChampSelectSession(self):
        res = await self.__get("/lol-champ-select/v1/session")
        return await res.json()

    @retry()
    async def getGameQueues(self):
        res = await self.__get("/lol-game-queues/v1/queues")
        return await res.json()

    @retry()
    async def getGameTimeline(self, gameId) -> dict:
        """一局的时间轴（每分钟一帧：经济、等级、事件）

        没打完 / 太老的局这个接口会给 404，调用方按「没有时间轴」降级，
        不要当成错误弹提示 —— 复盘卡的主体（十人数据）仍然是可用的。
        """
        gameId = int(gameId)

        cached = self.__timelines.get(gameId)

        if cached is not None:
            return cached

        res = await self.__get(f"/lol-match-history/v1/game-timelines/{gameId}")

        payload = await res.json()

        # 只留最近 12 局：一局 90KB，翻十来局也才 1MB
        if len(self.__timelines) >= 12:
            self.__timelines.pop(next(iter(self.__timelines)))

        self.__timelines[gameId] = payload

        return payload

    # 回放下载最多等这么久：16.24 国服实测一局 20 分钟的 .rofl 约 24MB，
    # 30 秒内下完；再久就是客户端排队或卡住了，没必要一直转圈
    REPLAY_WAIT = 30

    @retry()
    async def downloadReplay(self, gameId):
        """让客户端准备这一局的回放文件（只是「建任务」，不会起观战端）

        注意：**download 不负责拉起观战端**。16.24 国服实测，只调这个接口
        返回 204、metadata 立刻变成 state=watch，但既没有 .rofl 也没有
        League of Legends.exe；真正开观战端的是 watch。要「看回放」请用
        watchReplay()。
        """
        data = {
            'componentType': 'replay-button_match-history',
            'gameId': int(gameId),
        }

        return await self.__post(f"/lol-replays/v1/rofls/{int(gameId)}/download",
                                 data=data)

    async def watchReplay(self, gameId, onProgress=None) -> dict:
        """下载（没下过的话）并真正拉起观战端

        流程对齐官方战绩页：
        1. metadata 已经是 state=watch（本地下好了）→ 直接看
        2. 否则 download，然后轮询 metadata 的 downloadProgress 直到 watch
        3. watch 才会让客户端启动 League of Legends.exe

        `onProgress(percent)` 可选，给界面上的进度用。
        返回 {'state': 'watch', 'progress': 100, 'downloaded': bool}。

        **这个方法故意没有套 @retry()**：
        * 套了就会 `async with connector.semaphore`（默认容量 1），里面再调
          其它同样套了 @retry() 的方法会死锁 —— 实测点了「看回放」转半分钟
          没有任何反应；
        * ReplayUnavailable 是「这局本来就没有回放」，重试没有意义，套了
          @retry() 会把 20 秒的等待放大成 5 倍（实测 43 秒才报错）。
        内部只调 __get / __post 这两个裸方法。
        """
        gameId = int(gameId)

        async def readMeta():
            try:
                res = await self.__get(f"/lol-replays/v1/metadata/{gameId}")

                return await res.json()
            except Exception as e:
                # 没下过时 LCU 直接 404（"Plugin found no local metadata"），正常
                logger.info(f'no local replay metadata {gameId}: {e}', TAG)

                return {}

        meta = await readMeta()
        state = (meta or {}).get('state') or ''
        progress = int((meta or {}).get('downloadProgress') or 0)
        downloaded = state == 'watch' and progress >= 100

        if not downloaded:
            # 这个 POST 对正常对局是立刻 204；碰上客户端手里没有的 gameId
            # 它会一直挂到内部超时（实测 35 秒+），所以自己兜一个上限
            try:
                await asyncio.wait_for(
                    self.__post(f"/lol-replays/v1/rofls/{gameId}/download",
                                data={'componentType': 'replay-button_match-history',
                                      'gameId': gameId}),
                    timeout=12)
            except asyncio.TimeoutError:
                raise ReplayUnavailable(gameId) from None

            for index in range(self.REPLAY_WAIT):
                await asyncio.sleep(0.5)

                meta = await readMeta()
                state = (meta or {}).get('state') or ''
                progress = int((meta or {}).get('downloadProgress') or 0)

                if onProgress:
                    onProgress(progress)

                if state == 'watch' and progress >= 100:
                    downloaded = True
                    break

                # 8 秒了还 %0 且停在 checking，多半客户端手里根本没有这局 ——
                # 再等下去只是让按钮转圈，直接告诉调用方没回放
                if index >= 16 and progress <= 0:
                    raise ReplayUnavailable(gameId)

        if not downloaded:
            raise ReplayUnavailable(gameId)

        # 走到这里说明文件就绪，watch 才会真正启动观战端
        res = await self.__post(f"/lol-replays/v1/rofls/{gameId}/watch",
                                data={'componentType': 'replay-button_match-history',
                                      'gameId': gameId})

        return {
            'state': state,
            'progress': progress,
            'downloaded': downloaded,
            'status': getattr(res, 'status', None),
        }

    @retry()
    async def getReplayMetadata(self, gameId) -> dict:
        res = await self.__get(f"/lol-replays/v1/metadata/{int(gameId)}")

        return await res.json()

    # 同意交换英雄
    @retry()
    async def acceptTrade(self, id):
        await self.__post(f"/lol-champ-select/v1/session/trades/{id}/accept")
        await self.__post(f"/lol-champ-select/v1/ongoing-trade/{id}/clear")

    # 同意交换楼层
    @retry()
    async def acceptSwap(self, id):
        await self.__post(f"/lol-champ-select/v1/session/swaps/{id}/accept")
        await self.__post(f"/lol-champ-select/v1/ongoing-swap/{id}/clear")

    # 备战席交换
    async def benchSwap(self, championId):
        res = await self.__post(f"/lol-champ-select/v1/session/bench/swap/{championId}")
        return await res.json()

    # 获取当前选择英雄
    @retry()
    async def getCurrentChampion(self):
        res = await self.__get("/lol-champ-select/v1/current-champion")
        return await res.json()

    # 摇骰子
    @retry()
    async def reroll(self):
        res = await self.__post("/lol-champ-select/v1/session/my-selection/reroll")
        return await res.json()

    # 选择英雄
    @retry()
    async def selectChampion(self, actionsId, championId, completed=None):
        data = {
            "championId": championId,
            'type': 'pick',
        }

        if completed:
            data['completed'] = True

        res = await self.__patch(
            f"/lol-champ-select/v1/session/actions/{actionsId}", data=data)

        return await res.read()

    # 禁用英雄
    @retry()
    async def banChampion(self, actionsId, championId, completed=None):
        data = {
            "championId": championId,
            'type': 'ban',
        }

        if completed:
            data['completed'] = completed

        res = await self.__patch(
            f"/lol-champ-select/v1/session/actions/{actionsId}", data=data)

        return await res.read()

    # 获取皮肤轮盘
    @retry()
    async def getSkinCarousel(self):
        # res = await self.__get("/lol-champ-select/v1/pickable-skin-ids") //这个是所有可用的皮肤，不是自己可用的皮肤--!
        res = await self.__get("/lol-champ-select/v1/skin-carousel-skins")
        return await res.json()

    # 选皮肤、召唤师技能
    @retry()
    async def selectConfig(self, skinId, spell1Id=None, spell2Id=None, wardSkinId=None):
        data = {
            "selectedSkinId": skinId
        }

        # 4-点燃 12-闪现 14-传送 **推测未验证**
        if spell1Id:
            data["spell1Id"] = spell1Id
        if spell2Id:
            data["spell2Id"] = spell2Id
        if wardSkinId:
            # 不知道是什么，默认-1
            data["wardSkinId"] = wardSkinId

        res = await self.__patch("/lol-champ-select/v1/session/my-selection", data)
        return await res.json()

    @retry()
    async def getFriends(self):
        """
        获取好友列表
        """
        res = await self.__get("/lol-chat/v1/friends")
        return await res.json()

    async def getSummonerById(self, summonerId):
        res = await self.__get(f"/lol-summoner/v1/summoners/{summonerId}")

        return await res.json()

    # @retry()
    async def getGameStatus(self):
        res = await self.__get("/lol-gameflow/v1/gameflow-phase")
        res = await res.text()

        return res[1:-1]

    @retry()
    async def getMapSide(self):
        res = await self.__get("/lol-champ-select/v1/pin-drop-notification")
        res = await res.json()

        return res.get("mapSide", "")

    @retry()
    async def getReadyCheckStatus(self):
        res = await self.__get("/lol-matchmaking/v1/ready-check")

        return await res.json()

    async def getCurrentRunePage(self):
        res = await self.__get("/lol-perks/v1/currentpage")

        return await res.json()

    @retry()
    async def deleteCurrentRunePage(self):
        try:
            page = await self.getCurrentRunePage()

            res = None
            if page.get('isDeletable'):
                id = page['id']

                res = await self.__delete(f"/lol-perks/v1/pages/{id}")
                res = await res.json()

        except Exception as e:
            stack = traceback.format_exc()
            logger.error(
                f"deleteCurrentRunePage error {stack = }, {e =}", TAG)

    @retry()
    async def createRunePage(self, name, primaryId):
        body = {
            "name": name,
            "primaryStyleId": primaryId,
            "isEditable": True,
            "current": True,
        }

        res = await self.__post("/lol-perks/v1/pages", data=body)
        return await res.json()

    @retry()
    async def putRunePage(self, id, name, primaryId, secondaryId, perks):
        body = {
            "id": id,
            "isRecommendationOverride": False,
            "isTemporary": False,
            "name": name,
            "primaryStyleId": primaryId,
            "subStyleId": secondaryId,
            "selectedPerkIds": perks,
            "current": True,
        }

        res = await self.__put(f"/lol-perks/v1/pages/{id}", data=body)
        res = await res.json()

    @retry()
    async def getRuneInventory(self):
        res = await self.__get("/lol-perks/v1/inventory")
        return await res.json()

    @retry()
    async def getRunePages(self):
        res = await self.__get('/lol-perks/v1/pages')
        return await res.json()

    @retry()
    async def setSummonerSpells(self, spell1Id, spell2Id):
        data = {'spell1Id': spell1Id, 'spell2Id': spell2Id}

        return await self.__patch("/lol-champ-select/v1/session/my-selection", data)

    @retry()
    async def getConversation(self):
        res = await self.__get("/lol-chat/v1/conversations")
        return await res.json()

    @retry()
    async def sendConversationNotify(self, id, message):
        body = {
            "body": message,
            "id": id,
            "type": "celebration"
        }

        res = await self.__post(f"/lol-chat/v1/conversations/{id}/messages", data=body)
        return await res.json()

    async def spectate(self, summonerName):
        info = await self.getSummonerByName(summonerName)
        puuid = info.get('puuid')

        if not puuid:
            raise SummonerNotFound()

        data = {
            'allowObserveMode': 'ALL',
            'dropInSpectateGameId': summonerName,
            'gameQueueType': "",
            'puuid': puuid,
        }

        res = await self.__post(
            f"/lol-spectator/v1/spectate/launch", data=data)

        res = await res.read()

        if res != b'':
            raise SummonerNotInGame()

        return res

    async def spectateDirectly(self, summonerName):
        """
        用命令行唤起客户端，无需等待
        """
        info = await self.getSummonerByName(summonerName)
        puuid = info.get('puuid')

        if not puuid:
            raise SummonerNotFound()

        info = await self.getSummonerGamingInfoByPuuidViaSgp(puuid)

        credentials = info.get('playerCredentials')
        if credentials is None:
            raise SummonerNotInGame()

        credentials = info['playerCredentials']
        params = (f"spectator {credentials['observerServerIp']}"
                  f":{credentials['observerServerPort']}"
                  f" {credentials['observerEncryptionKey']}"
                  f" {credentials['gameId']}"
                  f" {self.server}")

        pwd = os.getcwd()
        os.chdir(f"{cfg.get(cfg.lolFolder)[0]}/../Game")
        subprocess.Popen(['League of Legends.exe', f'{params}'])
        os.chdir(pwd)

    async def dodge(self):
        data = {
            "destination": 'lcdsServiceProxy',
            "method": 'call',
            "args": '["", "teambuilder-draft", "quitV2", ""]'
        }

        res = await self.__post("/lol-login/v1/session/invoke", data=data)

        return await res.json()

    async def getConversations(self):
        res = await self.__get("/lol-chat/v1/conversations")

        return await res.json()

    async def getHelp(self):
        res = await self.__get("/help")

        return await res.json()

    @retry()
    async def sendFriendRequest(self, name):
        summoner = self.getSummonerByName(name)
        summonerId = summoner['summonerId']

        data = {
            "name": name,
        }

        res = await self.__post('/lol-chat/v1/friend-requests', data=data)

    @retry()
    def sendNotificationMsg(self, title, content):
        data = {
            "critical": True,
            "data": {
                "details": content,
                "title": title,
            },
            "detailKey": 'pre_translated_details',
            "dismissible": True,
            "id": 0,
            "state": 'toast',
            "titleKey": 'pre_translated_title',
            "type": 'ranked_summary',
        }

        res = self.__post(
            "/player-notifications/v1/notifications", data=data).json()

        return res

    @retry()
    async def playAgain(self):
        res = await self.__post("/lol-lobby/v2/play-again")

        return await res.read()

    # ---------------------------------------------------------------- 结算后自动化
    #
    # 下面几个接口都是"顺手做一下"的性质:
    # 没有待点赞的对局、自定义房间不能再来一局、结算序列已经播完,
    # 这些都是正常情况而不是错误, 所以一律静默返回, 不重试也不弹提示。

    @needLcu()
    async def getHonorBallot(self):
        """对局结束后的点赞名单, 没有待点赞的对局时返回 None

        @return: {"gameId", "eligibleAllies", "eligibleOpponents",
                  "honoredPlayers", "votePool"}
        """
        try:
            res = await self.__get("/lol-honor-v2/v1/ballot")

            if res.status != 200:
                return None

            data = await res.json()

            return None if "errorCode" in data else data
        except Exception:
            return None

    @needLcu()
    async def honorPlayer(self, puuid, summonerId, gameId, category):
        """给一名玩家点赞

        @param category: HEART / SHOTCALLER / COOL
        @return: 是否成功
        """
        try:
            res = await self.__post("/lol-honor-v2/v1/honor-player", {
                "puuid": puuid,
                "summonerId": summonerId,
                "gameId": gameId,
                "honorCategory": category,
            })

            return res.status in (200, 201, 204)
        except Exception:
            return False

    @needLcu()
    async def playAgainQuiet(self):
        """返回房间 (再来一局), 失败不抛异常

        和 `playAgain()` 的区别是: 那个带 `@retry()`, 自定义房间或已在房间时
        会重试 5 次并弹 InfoBar, 不适合自动化流程。
        """
        try:
            res = await self.__post("/lol-lobby/v2/play-again")

            return res.status in (200, 201, 204)
        except Exception:
            return False

    @needLcu()
    async def completePreEndOfGame(self, sequenceName):
        """跳过结算页的序列动画 (missions-celebration 等)

        不跳过的话结算页会停在任务庆祝上, 自动回房间也会被一起卡住。
        """
        try:
            res = await self.__post(
                f"/lol-pre-end-of-game/v1/complete/{sequenceName}")

            return res.status in (200, 201, 204)
        except Exception:
            return False

    @retry()
    async def getClientZoom(self):
        res = await self.__get("/riotclient/zoom-scale")

        return await res.json()

    @retry()
    async def getFriends(self):
        res = await self.__get("/lol-chat/v1/friends")

        return await res.json()

    async def getReplayPath(self):
        res = await self.__get("/lol-replays/v1/rofls/path")

        return await res.json()

    @retry()
    async def getSGPtoken(self):
        res = await self.__json_retry_get("/entitlements/v1/token")

        if 'accessToken' not in res:
            raise ReferenceError()

        return res['accessToken']

    async def restartClient(self):
        res = await self.__post("/riotclient/kill-and-restart-ux")

        return res

    async def getSummonerGamesByPuuidViaSGP(self, puuid, begIdx, endIdx):
        logger.debug(
            f"getSummonerGamesByPuuidViaSGP called, {puuid = }", TAG)

        url = f"/match-history-query/v1/products/lol/player/{puuid}/SUMMARY"
        params = {
            'startIndex': begIdx,
            'count': endIdx - begIdx + 1,
        }

        res = await self.__sgp__get(url, params)
        return await res.json()

    async def getRawGames(self, puuid, count=20, ttl=None) -> list:
        """最近 `count` 场**原始**对局，每局带全部十人的 participant

        和 `getRecentGames` 只差一处：那个把每局裁剪成「只剩本人」，这个原样
        返回。侦查卡（要看别人）和赛后复盘（要算队内占比）都得用这个。

        非国服 / 没拿到 SGP token 时返回空列表 —— LCU 的 matchlist 同样只有
        本人那一条，拿不到别人，硬凑等于显示错的数据。

        @param count: 要几场
        @param ttl: 缓存秒数，默认 RAW_GAME_TTL
        @return: [game dict]，最新在前；失败或没有记录返回 []
        """
        if not puuid:
            return []

        if not (self.inTencent and getattr(self, 'sgpToken', None)):
            return []

        key = (puuid, int(count))
        now = time.time()
        hit = self.__rawGames.get(key)

        if hit and hit[0] > now:
            return list(hit[1])

        gap = RAW_GAME_GAP - (now - self.__rawGameAt)

        if gap > 0:
            await asyncio.sleep(gap)

        self.__rawGameAt = time.time()

        try:
            data = await self.getSummonerGamesByPuuidViaSGP(
                puuid, 0, max(0, int(count) - 1))
        except Exception as e:
            logger.warning(f'raw games {puuid} failed: {e}', TAG)
            return []

        games = self.__unwrapGames(data)

        # 空结果不写缓存：限流时 SGP 返回的是 `{"games": []}` 且**不报错**，
        # 缓存进去就变成 10 分钟的「查了但什么都没有」
        if games:
            self.__rawGames[key] = (now + (ttl or RAW_GAME_TTL), games)
            self.__trimRawGames()

        return list(games)

    @staticmethod
    def __unwrapGames(data) -> list:
        """把 SGP 的一页拆成 `[game dict]`

        每个元素外面套着 `{'metadata', 'json'}`，`json` 可能是 dict 也可能是
        JSON 字符串；列表本身还可能是按下标做 key 的 dict。形状和
        `__normalizeMatchlist` 遇到的是同一套坑 —— 独立收一遍，是为了让
        「原始读法」不依赖那个已经做过裁剪的归一化。
        """
        games = (data or {}).get('games') or []

        if isinstance(games, dict):
            games = list(games.values())

        result = []

        for item in games:
            game = item

            if isinstance(game, str):
                try:
                    game = json.loads(game)
                except ValueError:
                    continue

            if isinstance(game, dict) and 'json' in game:
                inner = game['json']

                if isinstance(inner, str):
                    try:
                        inner = json.loads(inner)
                    except ValueError:
                        continue

                if isinstance(inner, dict):
                    game = inner

            # 没有 participants 的场次留着没用：本模块的所有消费方都是
            # 按人找数据，空壳只会让「这几场里没有他」和「这几场是坏的」
            # 混成同一种情况
            if isinstance(game, dict) and game.get('participants'):
                result.append(game)

        return result

    def __trimRawGames(self):
        if len(self.__rawGames) <= RAW_GAME_MAX:
            return

        now = time.time()

        for key in [k for k, (expire, _) in self.__rawGames.items()
                    if expire <= now]:
            self.__rawGames.pop(key, None)

        # 还超就先扔最旧的（dict 3.7+ 保序，插入顺序即新旧）
        while len(self.__rawGames) > RAW_GAME_MAX:
            self.__rawGames.pop(next(iter(self.__rawGames)))

    async def getSgpPositions(self, puuid, gameId, count=20, ttl=None) -> dict:
        """某一局的官方分路表 `{puuid: position}`（来自 SGP 的 teamPosition）

        复盘只需要「十个人的分路」，不需要整份原始对局。SGP 一页 20 场的原始
        JSON 约 2.4MB、解成 Python 对象约 3.7MB —— 把整页留在内存里会顺着
        看过的每个人不断累积。这里在拉到的当下就把分路挑出来，缓存只留一张
        几十 KB 的表，原始对局用完即弃。

        没有 token / 请求失败 / 这局不在最近一页里都返回 `{}`，不抛异常。
        """
        if not puuid or not gameId:
            return {}

        if not (self.inTencent and getattr(self, 'sgpToken', None)):
            return {}

        key = (puuid, int(count))
        now = time.time()
        hit = self.__sgpPositions.get(key)

        if hit and hit[0] > now:
            return dict(hit[1].get(str(gameId)) or {})

        gap = RAW_GAME_GAP - (now - self.__rawGameAt)

        if gap > 0:
            await asyncio.sleep(gap)

        self.__rawGameAt = time.time()

        try:
            data = await self.getSummonerGamesByPuuidViaSGP(
                puuid, 0, max(0, int(count) - 1))
        except Exception as e:
            logger.warning(f'sgp positions {puuid} failed: {e}', TAG)
            return {}

        from app.lol.review import sgpPositions

        table = {}

        for game in self.__unwrapGames(data):
            gid = game.get('gameId')

            if gid is None:
                continue

            positions = sgpPositions(game)

            if positions:
                table[str(gid)] = positions

        # 空结果不写缓存（限流时 SGP 返回空页且不报错，缓存等于十分钟没有数据）
        if table:
            self.__sgpPositions[key] = (now + (ttl or RAW_GAME_TTL), table)

            while len(self.__sgpPositions) > SGP_POSITION_MAX:
                self.__sgpPositions.pop(next(iter(self.__sgpPositions)))

            return dict(table.get(str(gameId)) or {})

        return {}

    async def getSummonerGamingInfoByPuuidViaSgp(self, puuid):
        logger.debug(
            f"getSummonerGamingInfoByPuuidViaSgp called, {puuid = }", TAG)

        url = f"/gsm/v1/ledge/spectator/region/{self.server.lower()}/puuid/{puuid}"
        res = await self.__sgp__get(url)
        return await res.json()

    async def getRankedStatsByPuuidViaSGP(self, puuid):
        logger.debug(
            f"getRankedStatsByPuuidViaSGP called, {puuid = }", TAG)

        url = f'/leagues-ledge/v2/rankedStats/puuid/{puuid}'
        res = await self.__sgp__get(url)
        res = await res.json()

        if "errorCode" in res:
            raise SummonerRankInfoNotFound()

        return res

    async def getSummonerByPuuidViaSGP(self, puuid):
        """
        该接口的返回值与 `self.getSummonerByPuuid()` 相比，拿不到召唤师的 `tagLine`
        即数字编号信息
        """
        logger.debug(
            f"getSummonerByPuuidViaSGP called, {puuid = }", TAG)

        url = f"/summoner-ledge/v1/regions/{self.server.lower()}/summoners/puuid/{puuid}"

        res = await self.__sgp__get(url)
        return await res.json()

    def isInTencent(self):
        return self.inTencent

    @needLcu()
    async def __get(self, path, params=None):
        return await self.lcuSess.get(path, params=params, ssl=False)

    @needLcu()
    async def __post(self, path, data=None):
        headers = {"Content-type": "application/json"}
        return await self.lcuSess.post(path, json=data, headers=headers, ssl=False)

    @needLcu()
    async def __put(self, path, data=None):
        return await self.lcuSess.put(path, json=data, ssl=False)

    @needLcu()
    async def __delete(self, path):
        return await self.lcuSess.delete(path, ssl=False)

    @needLcu()
    async def __patch(self, path, data=None):
        return await self.lcuSess.patch(path, json=data, ssl=False)

    async def __sgp__get(self, path, params=None):
        assert self.inTencent

        headers = {
            "Authorization": f"Bearer {self.sgpToken}"
        }

        return await self.sgpSess.get(path, params=params, ssl=False, headers=headers)

    def getLoginSummonerByPid(self, pid):
        '''
        同步读一次「指定进程」当前登录的召唤师

        拿不到客户端凭据或请求失败时返回 None —— 这个方法只用来在多客户端
        场景下列出候选人，拿不到就是把这个人跳过，不该把异常抛给 UI 线程。
        '''
        try:
            port, token, _ = getPortTokenServerByPid(pid)
        except LcuCredentialsUnavailable:
            logger.warning(
                f'no lcu credentials for pid {pid}, skip login summoner', TAG)
            return None

        url = f'https://riot:{token}@127.0.0.1:{port}/lol-summoner/v1/current-summoner'

        try:
            return requests.get(url, verify=False, timeout=5).json()
        except Exception as e:
            logger.warning(
                f'failed to fetch login summoner of pid {pid}: {e}', TAG)
            return None


class JsonManager:
    def __init__(self, itemData, spellData, runeData, queueData, champions, skins, perks, augments):
        self.items = {item["id"]: item["iconPath"] for item in itemData}
        self.spells = {item["id"]: item["iconPath"] for item in spellData[:-3]}
        self.runes = {item["id"]: {"icon": item["iconPath"],
                                   'name': item['name'],
                                   'desc': item['longDesc']
                                   } for item in runeData}

        for item in self.runes.values():
            desc: str = item['desc']

            # 移除除了 <br>、<i>、</i>、<font color='xxx'> 和 </font> 以外的所有 html 标签
            partten = r"(?!<br\s*/?>|<i>|</i>|<b>|</b>|<font color='[^']+'>|</font>)(<[^>]+>)"
            desc = re.sub(partten, '', desc)

            # 移除末尾多余的换行
            item['desc'] = desc.strip().strip("<br>")

        self.champs = {item["id"]: item["name"] for item in champions}

        # Live Client Data (2999) 只给英文别名 (championName), 而 champs 里存的是
        # 本地化名字, 这里额外建一份 alias -> id 索引, 供观战/对局中面板使用。
        # 键做"去符号"处理, 兼容 K'Sante / KSante、Nunu & Willump 之类的写法差异。
        self.championAlias = {}

        # 国服 2999 的 championName 直接给中文 ("虚空先知"), 上面那份索引的键只保留
        # 字母数字, 中文会被整条抹空, 所以再单独建一份本地化名 -> id。
        self.championNames = {}

        for item in champions:
            championId = item.get("id", 0)

            if championId <= 0:
                continue

            name = str(item.get("name") or '').strip()

            if name:
                self.championNames.setdefault(name, championId)

            for raw in (item.get("alias"), item.get("name")):
                key = re.sub(r'[^a-z0-9]', '', str(raw or '').lower())

                if key:
                    self.championAlias.setdefault(key, championId)

        self.champions = {item: {"skins": {}} for item in self.champs.values()}
        self.queues = {
            item["id"]: {"mapId": item["mapId"], "name": item["name"]}
            for item in queueData
        }

        self.perks: dict = perks
        self.perkStyles: dict = None

        # 给高贵的名人堂皮肤一个专属于它们的成员变量（划掉）
        # 名人堂皮肤里有 augments 参数，使用它们可以让召唤师生涯背景带上签名^^_
        # ref: https://github.com/Hanxven/LeagueAkari
        self.skinAugments = {}

        for item in skins.values():
            championId = item["id"] // 1000
            champion = self.champions[self.champs[championId]]

            if 'questSkinInfo' in item:
                for tier in item['questSkinInfo']['tiers']:
                    champion["skins"][tier["name"]] = {
                        "skinId": tier["id"],
                        'splashPath': tier['splashPath'],
                        'uncenteredSplashPath': tier['uncenteredSplashPath']
                    }
                    champion["id"] = championId

                    if 'skinAugments' in tier and 'augments' in tier['skinAugments']:
                        contentId = tier['skinAugments']['augments'][0]['contentId']
                        self.skinAugments[tier['id']] = contentId
            else:
                champion["skins"][item["name"]] = {
                    "skinId": item["id"],
                    'splashPath': item['splashPath'],
                    'uncenteredSplashPath': item['uncenteredSplashPath']
                }
                champion["id"] = championId

                if 'skinAugments' in item and 'augments' in item['skinAugments']:
                    contentId = item['skinAugments']['augments'][0]['contentId']
                    self.skinAugments[item['id']] = contentId

        self.cherryAugments = {
            item['id']: item
            for item in augments}

    def getItemIconPath(self, iconId):
        if iconId != 0:
            try:
                return self.items[iconId]
            except:
                logger.error(f"getItemIconPath, iconId: {iconId}", tag=TAG)

        return "/lol-game-data/assets/ASSETS/Items/Icons2D/gp_ui_placeholder.png"

    def getSummonerSpellIconPath(self, spellId):
        if spellId != 0:
            return self.spells[spellId]
        else:
            return "/lol-game-data/assets/data/spells/icons2d/summoner_empty.png"

    def getRuneIconPath(self, runeId):
        try:
            return self.runes[runeId]['icon']
        except:
            for item in self.perks['styles']:
                if item['id'] == runeId:
                    return item['iconPath']

    def getRuneName(self, runeId):
        return self.runes[runeId]['name']

    def getRuneDesc(self, runeId):
        return self.runes[runeId]['desc']

    def getSummonerProfileIconPath(self, iconId):
        return f"/lol-game-data/assets/v1/profile-icons/{iconId}.jpg"

    def getChampionIconPath(self, championId):
        return f"/lol-game-data/assets/v1/champion-icons/{championId}.png"

    def getMapNameById(self, mapId):
        maps = {
            -1: ("特殊地图", "Special map"),
            11: ("召唤师峡谷", "Summoner's Rift"),
            12: ("嚎哭深渊", "Howling Abyss"),
            21: ("极限闪击", "Nexus Blitz"),
            30: ("斗魂竞技场", "Arena"),
        }

        key = mapId if mapId in maps else -1
        index = 1 if cfg.language.value == Language.ENGLISH else 0

        return maps[key][index]

    def getNameMapByQueueId(self, queueId):
        if queueId == 0:
            return {
                "name": "Custom" if cfg.language.value == Language.ENGLISH else "自定义"
            }

        data = self.queues[queueId]
        mapId = data["mapId"]
        name = data["name"]

        if cfg.language.value == Language.ENGLISH:
            with open("app/resource/i18n/gamemodes.json", encoding="utf-8") as f:
                translate = json.loads(f.read())

                if name in translate:
                    name = translate[name]

        map = self.getMapNameById(mapId)

        return {"map": map, "name": name}

    def getMapIconByMapId(self, mapId, win):
        result = "victory" if win else "defeat"
        if mapId == 11:
            mapName = "sr"
        elif mapId == 12:
            mapName = "ha"
        elif mapId == 30:
            mapName = "arena"
        else:
            mapName = "other"

        return f"app/resource/images/{mapName}-{result}.png"

    def getChampionList(self):
        return [item for item in self.champions.keys()]

    def getChampionIdList(self):
        return list(self.champs.keys())

    def getChampions(self):
        return self.champs

    def getSkinListByChampionName(self, championName):
        try:
            return [item for item in self.champions[championName]["skins"].items()]
        except:
            return []

    def getSkinIdByChampionAndSkinName(self, championName, skinName):
        return self.champions[championName]["skins"][skinName]["skinId"]

    def getChampionIdByName(self, championName):
        return self.champions[championName]["id"]

    def getChampionNameById(self, championId):
        for cid in self.champs.keys():
            if cid == championId:
                return self.champs[cid]

    def getSkinAugments(self, skinId):
        return self.skinAugments.get(skinId)

    def getPerkStyles(self):
        return self.perkStyles

    def getAugmentsIconPath(self, augmentId):
        try:
            return self.cherryAugments[augmentId]['augmentSmallIconPath']

        except:
            return "/lol-game-data/assets/ASSETS/Items/Icons2D/gp_ui_placeholder.png"

    def getAugmentsName(self, augmentId):
        return self.cherryAugments[augmentId]['nameTRA']

    def getSummonerSpellList(self):
        # 没找到 LCU API 返回这个玩意的，硬编码妥了
        # 1  -> 净化
        # 3  -> 虚弱
        # 4  -> 闪现
        # 6  -> 幽灵疾步
        # 7  -> 治疗术
        # 11 -> 惩戒
        # 12 -> 传送
        # 13 -> 清晰术
        # 14 -> 点燃
        # 21 -> 屏障
        # 32 -> 标记（雪球）
        # 54 -> 无（占位图标）
        return [1, 3, 4, 6, 7, 11, 12, 13, 14, 21, 32, 54]


connector = LolClientConnector()
