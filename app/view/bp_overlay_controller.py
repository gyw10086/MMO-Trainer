# coding: utf-8
"""BP 对位浮窗的调度器

把选人会话的变化翻译成浮窗的更新。

跨局清理是这里的重点：`gameId` 一变就把目标、对位、阵容全清，并且把
正在飞的请求作废（token 自增）—— 否则上一局慢半拍回来的响应会盖到
新一局的面板上，看起来就是「下一把还显示上一把」。
"""
import asyncio
import time

from PyQt5.QtCore import QObject

from app.common.config import cfg
from app.common.logger import logger
from app.common.signals import signalBus
from app.lol.bp_counters import bpCounters
from app.lol.connector import connector
from app.lol.queue_filter import ARAM_FAMILY
from app.view.bp_overlay import BpOverlay, lane101

TAG = 'BpOverlay'


# ---------------------------------------------------------------- 纯逻辑
# 抽成模块级函数，测试不用起窗口

# LCU 认的五个分路写法（它用 UTILITY 而不是 SUPPORT）
LCU_LANES = ('TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY')

# 选人阶段根本没有 BP 的队列。
# 大乱斗家族（450 / 2400 / 2450）是系统发牌，只有换牌没有禁选；斗魂竞技场、
# 无限火力、云顶这些同样没有 ban。这些队列的 session 里只有 pick 动作，
# 敌方阵容在选人阶段根本看不到 —— 浮窗挂出来就是 5 个空位。
NO_BP_QUEUES = ARAM_FAMILY | frozenset({
    720, 1700,            # 斗魂竞技场（含旧号）
    1090, 1100, 1110, 1130, 1160,  # 云顶之弈（没有选人阶段，兜底）
    1900,                 # 无限火力
})

# 一定带禁选的队列（征召 / 排位 / 快速匹配）。
# 兜底用：个别客户端版本第一帧的 `actions` 还没把 ban 动作下发全，
# 光看动作会把排位浮窗误藏；有队列号就以队列号为准。
DRAFT_QUEUES = frozenset({400, 420, 440, 480, 490})


def banPhaseState(data):
    """→ `(known, allowed)`

    * `known=False`  ：这一帧还看不出有没有 BP（刚进选人，`actions` 和队列号
                      都还没下发）。此时别急着下结论，等下一帧
    * `known=True`   ：已经确定，`allowed` 就是这局要不要显示浮窗

    判据是 `actions` 里有没有 `type == 'ban'` 的动作：
    征召 / 排位 / 快速匹配有 ban；大乱斗 / 斗魂 / 无限火力只有 pick（大乱斗
    甚至是系统发牌），自然就是 False。以后新模式只要带 ban 就自动显示，
    不用再维护白名单。
    """
    if not isinstance(data, dict):
        return True, False

    queueId = data.get('queueId')

    if isinstance(queueId, int) and queueId in NO_BP_QUEUES:
        return True, False

    if isinstance(queueId, int) and queueId in DRAFT_QUEUES:
        return True, True

    groups = [group for group in (data.get('actions') or []) if group]

    if not groups:
        return False, False

    for group in groups:
        for action in group or []:
            if (isinstance(action, dict)
                    and str(action.get('type') or '').lower() == 'ban'):
                return True, True

    return True, False


def hasBanPhase(data) -> bool:
    """这局选人有没有 BP（禁选）阶段（未知时按「没有」处理）"""
    return banPhaseState(data)[1]


def laneOfPlayer(player):
    """玩家的实际分路，优先 `selectedPosition`

    LCU 给两个字段，语义不一样：`assignedPosition` 是系统分配位，玩家跟
    队友换位之后不一定会跟着变；`selectedPosition` 才是当前实际位置。
    补位到辅助、再跟队友换去中路时，只读 assignedPosition 会一直显示「辅助」。
    """
    for key in ('selectedPosition', 'assignedPosition'):
        value = str(player.get(key) or '').strip().upper()

        if value in LCU_LANES:
            return value

    return ''


def sessionKeyOf(data):
    """一局的身份：优先 gameId，没有就用我方 cellId 拼"""
    gameId = data.get('gameId') or 0

    if gameId:
        return str(gameId)

    ids = sorted((p.get('cellId') or 0) for p in data.get('myTeam') or [])

    return 'cells:' + ','.join(str(i) for i in ids) if any(ids) else ''


def localLaneOf(data):
    """我的分路，LCU 写法（TOP/JUNGLE/MIDDLE/BOTTOM/UTILITY）"""
    cellId = data.get('localPlayerCellId')

    for player in data.get('myTeam') or []:
        if player.get('cellId') == cellId:
            return laneOfPlayer(player)

    return ''


def buildRoster(team, lane):
    """敌方的格子（只放已锁的），顺带算出我的对位是哪个

    @return: (roster, mineChampionId)
    """
    myLane = lane101(lane)
    roster = []
    mineId = 0

    for player in team or []:
        championId = player.get('championId') or 0

        if not championId:
            continue

        position = laneOfPlayer(player)
        mine = bool(myLane) and lane101(position) == myLane

        if mine and not mineId:
            mineId = championId

        roster.append({'id': championId, 'lane': position, 'mine': mine})

    return roster[:5], mineId


def pickTarget(current, previous, currentTarget, mineId):
    """这轮该看谁：新锁的优先，其中我的对位最优先

    @param current:       这一帧敌方已锁的 championId 集合
    @param previous:      上一帧的集合
    @param currentTarget: 面板当前显示的目标
    @param mineId:        我对位的敌方英雄 id（没有传 0）
    """
    if not current:
        return 0

    newIds = set(current) - set(previous)

    if newIds:
        return mineId if mineId in newIds else max(newIds)

    if currentTarget in current:
        return currentTarget

    if mineId in current:
        return mineId

    return next(iter(current))


class BpOverlayController(QObject):
    def __init__(self, window=None):
        super().__init__()
        self.window = window
        self.overlay = BpOverlay()

        self.sessionKey = ''
        self.dismissedKey = ''
        self.seenIds = set()
        self.targetId = 0
        self.lane = ''
        # 请求趟号。每发起一次（整批 / 单卡 / 换局）就 +1，回来时对不上就丢掉。
        # 不用「loading 布尔量」：趟号被更新的那趟取代时布尔量会永远卡在 True，
        # 而唯一读它的地方是「切数据源要不要重拉」—— 一卡死就是切了没反应。
        self.token = 0
        self.phase = ''
        # 已经拉过数据的阵容（id 元组 + 当时的分路）。只有它变了才重拉，
        # 否则每一帧选人事件都要打 5 个请求
        self.loadedIds = ()
        self.loadedLane = ''
        # 每个人的分路快照。以前只记「我的分路」，对面某个人换了位置
        # （换位期间 selectedPosition 会变）根本不触发重拉，卡片就一直
        # 显示旧分路的统计。
        self.loadedLanes = ()
        # 一批里只要有请求失败，就在这个时刻之前不许再拉（下一帧会话事件
        # 会自然重试），不然选人阶段每帧都会重打 5 个请求。
        self.retryAfter = 0.0
        # 这一局有没有 BP。没有（大乱斗之类）就整局不显示浮窗：
        # 光靠 __onSession 第一帧判断不够 —— __onPhase 收到 ChampSelect
        # 也会主动 show，所以把结论记下来，两处都读它。
        # bpKnown=False 表示「还没看清」（刚进选人、actions 没下发），
        # 这时不要拿 bpAllowed 去否决显示，否则中途打开开关会白等一帧
        self.bpAllowed = False
        self.bpKnown = False

        # PyQt5 用 connect 挂 async def 只会生成一个没人 await 的协程,
        # 方法体一行都不跑 —— 所以这里一律经 __spawn 转成 task
        self.overlay.refreshAllRequested.connect(
            lambda: self.__spawn(self.__onRefreshAll()))
        self.overlay.refreshOneRequested.connect(
            lambda championId: self.__spawn(self.__onRefreshOne(championId)))
        self.overlay.dismissRequested.connect(self.__onDismiss)

        signalBus.champSelectChanged.connect(
            lambda event: self.__spawn(self.__onSession(event)))
        signalBus.gameStatusChanged.connect(self.__onPhase)

        # 设置里的总开关: BP 过程中改也要立刻跟随
        cfg.bpOverlayEnabled.valueChanged.connect(self.__onEnabledChanged)

        # 在 OP.GG 弹窗里切了地区，克制数据源跟着变；当前这局的浮窗立刻重拉
        cfg.opggRegion.valueChanged.connect(self.__onRegionChanged)

        # 段位同理：缓存 key 里有段位，改了必须重拉，否则一直吃旧段位的数据
        cfg.opggTier.valueChanged.connect(self.__onTierChanged)

    @staticmethod
    def __spawn(coro):
        """把协程交给事件循环

        事件循环没起来或已经停了（退出瞬间）就丢掉这次更新，
        不能让它变成一个「never awaited」的警告。
        """
        try:
            asyncio.create_task(coro)
        except RuntimeError:
            coro.close()

    # ---------------------------------------------------------------- 生命周期
    def close(self):
        self.token += 1
        self.overlay.hideOverlay()
        self.overlay.close()

    def show(self):
        self.overlay.showOverlay()

    # ---------------------------------------------------------------- 会话
    async def __onSession(self, event):
        data = (event or {}).get('data') or {}
        known, allowed = banPhaseState(data)

        if not cfg.get(cfg.bpOverlayEnabled):
            # 关着开关时进来的会话也要记住「这局有没有 BP」，否则用户中途
            # 打开会先闪一下空面板。注意别在这里改 bpAllowed：开着的时候
            # 下面那段要靠「新旧值不同」判断要不要补 show
            if known:
                self.bpKnown = True
                self.bpAllowed = allowed

            return

        key = sessionKeyOf(data)

        if not key:
            return

        if key != self.sessionKey:
            # 新的一局：先把上一局的东西全清掉，再让旧请求作废
            self.sessionKey = key
            self.token += 1
            self.seenIds = set()
            self.targetId = 0
            self.lane = ''
            self.loadedIds = ()
            self.loadedLane = ''
            self.loadedLanes = ()
            self.retryAfter = 0.0
            self.dismissedKey = ''
            self.bpKnown = known
            self.bpAllowed = allowed
            self.overlay.clearAll()
            # 标题先按当前数据源写好，别等第一批数据回来才改
            self.overlay.setSource(
                bpCounters.sourceName(cfg.get(cfg.opggRegion)))

            if allowed:
                self.overlay.showOverlay()
            else:
                # 大乱斗 / 斗魂 / 无限火力这类没有禁选：窗口根本不露，
                # 否则用户看到的是 5 个永远填不满的空位
                self.overlay.hideOverlay()
        elif known and allowed != self.bpAllowed:
            # 刚进选人时 `actions` 可能还没下发，下一帧才看得出有没有 ban
            self.bpAllowed = allowed

            if allowed and self.dismissedKey != self.sessionKey:
                self.overlay.showOverlay()
            elif not allowed:
                self.overlay.hideOverlay()

        if not self.bpAllowed:
            return

        if self.dismissedKey == self.sessionKey:
            return

        # 1) 我的分路（换位置也跟着变）
        lane = localLaneOf(data)

        if lane != self.lane:
            self.lane = lane
            self.overlay.setLane(lane)
            self.__syncOpggLane(lane)

        # 2) 敌方阵容：5 行都要有，不管锁没锁
        team = data.get('theirTeam') or []
        current = {p.get('championId') or 0 for p in team} - {0}

        roster, mineId = buildRoster(team, lane)

        for slot in roster:
            slot['name'] = self.__championName(slot['id'])

        self.overlay.setRoster(roster)

        if not current:
            if self.targetId or self.loadedIds:
                self.targetId = 0
                self.loadedIds = ()
                self.token += 1
                self.overlay.setWaiting()
            return

        # 3) 记下「这轮最该看的人」：新锁的优先，其中我的对位最优先。
        #    5 张卡是平铺的，这个值不再驱动显示，但要留着给日志和后续排序用
        focusId = pickTarget(current, self.seenIds, self.targetId, mineId)
        self.seenIds = current

        if focusId != self.targetId:
            self.targetId = focusId

        # 4) 阵容变了（又锁了一个 / 有人换分路）就整批重拉；
        #    没变就用缓存，别每帧都打 5 个请求。
        #    分路快照是逐人的：对面两个人互换位置时 ids 和「我的分路」都不变，
        #    只有这里能看出来该重拉。
        ids = tuple(s['id'] for s in roster)
        lanes = tuple((s['id'], s.get('lane') or '') for s in roster)

        if ids != self.loadedIds or lane != self.loadedLane \
                or lanes != self.loadedLanes:
            # 上一批有失败的话，隔 3 秒再试，别把失败当常态一直打
            if time.time() >= self.retryAfter:
                await self.__loadTeam(roster)

    # ---------------------------------------------------------------- 数据
    async def __loadTeam(self, roster, force=False):
        """把敌方已锁的人一次拉齐（最多 5 个）

        每个人用**他自己的分路**去查：101 的 lane 参数决定统计的是哪个位置的
        对位数据，拿我的分路去查对面打野会得到一份不相干的中路统计。
        """
        roster = [s for s in roster or [] if s.get('id')]

        if not roster:
            return

        self.token += 1
        token = self.token
        self.loadedIds = tuple(s['id'] for s in roster)
        self.loadedLane = self.lane
        self.loadedLanes = tuple((s['id'], s.get('lane') or '') for s in roster)

        ids = [s['id'] for s in roster]
        self.overlay.markEnemiesLoading(ids)

        if force:
            for championId in ids:
                bpCounters.invalidate(championId)

        tier = cfg.get(cfg.opggTier)
        self.overlay.setTier(tier)
        # limit=0 = 不限量。浮窗每列只有 5 行，第 6 名以后靠翻页看，
        # 这里截断就没得翻了。
        results = await asyncio.gather(
            *[bpCounters.getPair(s['id'], s.get('lane') or self.lane, tier, 0)
              for s in roster],
            return_exceptions=True)

        # 这一趟已经过期（换局 / 又点了一次刷新），结果直接丢掉
        if token != self.token:
            return

        rows = []
        version = ''
        source = ''
        at = 0
        failed = 0

        for slot, result in zip(roster, results):
            if isinstance(result, Exception):
                logger.warning(f'load counters {slot["id"]} failed: {result}', TAG)
                result = bpCounters.empty('error', '')
            elif not isinstance(result, dict):
                result = bpCounters.empty('error', '')

            if result.get('reason') == 'error':
                failed += 1

            rows.append({'id': slot['id'],
                         'weak': result.get('weak') or [],
                         'strong': result.get('strong') or [],
                         'reason': result.get('reason') or ''})
            version = version or result.get('version') or ''
            source = source or result.get('source') or ''
            at = at or result.get('at') or 0

        self.overlay.setEnemies(rows, version, source)
        self.overlay.setCachedAt(at)

        # 有请求失败就把这一批记成「没拉过」：下一帧会话事件会再试一次。
        # 不重试的话，一次网络抖动就要等对面换人或者手动 ⟳ 才能恢复。
        if failed:
            self.loadedIds = ()
            self.loadedLanes = ()
            self.retryAfter = time.time() + 3
            logger.info(f'{failed} 个对位拉取失败，3 秒后自动重试', TAG)

    def __onRegionChanged(self, value):
        """切了数据源（国服 101 / 韩服 / 全部地区），当前这局的对位立刻换源重拉

        这里**不能**加「上一批还在拉就跳过」的门禁：切过来正好撞上上一批没回来
        时，这次切换会被整个吞掉，之后也没有任何补拉时机，表现就是「切了没反应」。
        并发安全由趟号保证 —— 只有最后发起的那一趟会把结果写进界面。
        """
        logger.info(f'数据源切到 {value}，浮窗对位重拉', TAG)
        bpCounters.invalidate()

        # 先改标题：卡片还在转圈的时候就已经写着新的数据源了
        self.overlay.setSource(bpCounters.sourceName(value))
        self.retryAfter = 0.0
        self.loadedLanes = ()

        if self.overlay.roster:
            self.__spawn(self.__loadTeam(self.overlay.roster, force=True))

    def __onTierChanged(self, value):
        """段位换了，缓存 key 跟着变，但这局的数据还停在旧段位上 —— 主动重拉"""
        if not self.overlay.roster:
            return

        logger.info(f'段位切到 {value}，浮窗对位重拉', TAG)
        self.overlay.setTier(value)
        self.retryAfter = 0.0
        self.loadedLanes = ()
        self.__spawn(self.__loadTeam(self.overlay.roster, force=True))

    @staticmethod
    def __championName(championId):
        try:
            name = connector.manager.getChampionNameById(championId)

            if name:
                return name
        except Exception:
            pass

        return f'英雄 {championId}'

    # ---------------------------------------------------------------- 事件
    async def __onRefreshAll(self):
        """右键菜单：清掉全部缓存，把对面 5 个人重新拉一遍"""
        bpCounters.invalidate()

        if self.overlay.roster:
            await self.__loadTeam(self.overlay.roster, force=True)
        else:
            await self.__resync()

    async def __onRefreshOne(self, championId):
        """单张卡右上角的 ⟳：只重拉这一个人

        5 张卡一起重拉要等最慢的那个，某个人数据不对劲时没必要拖着别人。
        """
        championId = int(championId or 0)
        slot = next((s for s in self.overlay.roster if s['id'] == championId),
                    None)

        if not slot:
            return

        self.token += 1
        token = self.token

        bpCounters.invalidate(championId)
        self.overlay.markEnemiesLoading([championId])

        try:
            payload = await bpCounters.getPair(
                championId, slot.get('lane') or self.lane,
                cfg.get(cfg.opggTier), 0)
        except Exception as e:
            logger.warning(f'refresh counters {championId} failed: {e}', TAG)
            payload = bpCounters.empty('error', '')

        # 这中间换局了（或者整批又拉了一次），单刷的结果就作废
        if token != self.token:
            return

        self.overlay.setEnemies(
            [{'id': championId,
              'weak': payload.get('weak') or [],
              'strong': payload.get('strong') or [],
              'reason': payload.get('reason') or ''}],
            payload.get('version') or '', payload.get('source') or '')
        self.overlay.setCachedAt(payload.get('at') or 0)

    def __onDismiss(self):
        self.dismissedKey = self.sessionKey
        self.overlay.hideOverlay()

    def __onEnabledChanged(self, enabled):
        """设置里的总开关，选人过程中改也要立刻跟着变

        关着的时候 __onSession 第一行就 return，整局的事件全被丢掉了，
        所以重新打开不能只把窗口 show 出来 —— 得自己补一次会话，否则面板是空的。
        """
        if not enabled:
            self.overlay.hideOverlay()
            return

        if self.phase != 'ChampSelect':
            return

        # 这局已经确定没有 BP（大乱斗之类）：打开开关也不显示
        if self.bpKnown and not self.bpAllowed:
            return

        # 用户主动在设置里打开，说明这局还想要：之前手动「关闭本局」不作数了
        self.dismissedKey = ''
        self.overlay.showOverlay()
        self.__spawn(self.__resync())

    async def __resync(self):
        """按当前会话把面板补回来（开关从关变开时用）"""
        try:
            data = await connector.getChampSelectSession()
        except Exception as e:
            logger.warning(f'resync champ select failed: {e}', TAG)
            return

        if data:
            await self.__onSession({'data': data})

    def __onPhase(self, phase):
        self.phase = phase

        if phase == 'ChampSelect':
            if not cfg.get(cfg.bpOverlayEnabled):
                return

            if not self.sessionKey:
                # 程序在 BP 中途启动时，可能只收到阶段、收不到会话事件：
                # 主动补一次，别让它一直空白（拿到会话后 __onSession 会开面板）
                self.__spawn(self.__resync())
                return

            if self.dismissedKey != self.sessionKey and self.bpAllowed:
                self.overlay.showOverlay()
            return

        # 离开选人（进游戏 / 回大厅 / 关客户端）立刻收起来并清空
        self.overlay.hideOverlay()
        self.token += 1
        self.sessionKey = ''
        self.dismissedKey = ''
        self.bpAllowed = False
        self.bpKnown = False
        self.seenIds = set()
        self.targetId = 0
        self.lane = ''
        self.loadedIds = ()
        self.loadedLane = ''
        self.overlay.clearAll()

    def __syncOpggLane(self, lane):
        """把自动识别到的分路同步给 OP.GG 窗口的筛选条"""
        opggWindow = getattr(self.window, 'opggWindow', None)

        if not opggWindow:
            return

        try:
            opggWindow.setPositionByLane(lane)
        except Exception:
            pass
