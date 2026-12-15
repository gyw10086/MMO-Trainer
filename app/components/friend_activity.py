# -*- coding: utf-8 -*-
"""好友动态（总览页 [03]）

回答「我关注的人最近在干什么」：连胜 / 连败、最近和谁一起玩、段位、
KDA、最近几局的英雄与战损。

为什么数据走 SGP 而不是 LCU matchlist
------------------------------------
LCU 的 `/lol-match-history/v1/products/lol/{puuid}/matches` 每场只返回
**本人一个** participant —— 另外九个人根本不在里面（`summonerName` 也是
null），所以「最近和谁一起玩」拿不到。SGP SUMMARY 的每场带 10 个
participant（`puuid` / `teamId` / `kills` / `win` 都有），一次请求就能算。

SGP 用不了时（外服 / 没拿到 entitlements token）退回 LCU：段位、连胜、
英雄、战损照常，「和谁玩」留空 —— 比编一个出来强。
"""
import asyncio
import datetime
import json
import time

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QVBoxLayout,
                             QWidget)

from app.common import favorites, theme
from app.common.design_tokens import color, font, mono
from app.common.logger import logger
from app.common.motion import HoverFade
from app.components.career_row import queueShort
from app.components.champion_icon_widget import RoundIcon
from app.components.glyph_button import ChevronButton
from app.components.rank_card import isApex
from app.components.streak_badge import streakBadge
from app.lol.connector import connector
from app.lol.queue_filter import QUEUE_SOLO, queueIdOf
from app.lol.tools import translateTier

TAG = 'FriendActivity'

RECENT_COUNT = 5     # 每人显示最近几局
SAMPLE_SIZE = 10     # 拉多少场用来算连胜与队友
MATE_MIN = 2         # 同队至少几场才算「一起玩」
TTL = 120            # 秒；来回切页不重复拉
FRIEND_CACHE_MAX = 200   # 关注列表再长，内存里的近况最多留这么多份

_cache = {}

# 队列号 → 短名。只列常见几种，其余走 manager 或直接写「对局」
QUEUE_NAMES = {
    400: '匹配', 420: '单双', 430: '匹配', 440: '灵活',
    450: '大乱斗', 490: '快速匹配', 700: '斗魂', 720: '斗魂',
    1700: '斗魂', 1900: '无限火力', 2400: '大乱斗',
}

# ISO8601 的几种常见写法。LCU 给的是第三种（带毫秒 + Z），SGP 偶尔给纯日期
_STAMP_FORMATS = ('%Y-%m-%dT%H:%M:%S.%fZ', '%Y-%m-%dT%H:%M:%SZ',
                  '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S')


def _gameStamp(game: dict) -> int:
    """一局的开始时间（毫秒时间戳），认不出返回 0

    SGP 给的是 `gameCreation`（int 毫秒），LCU 给的是 `gameCreationDate`
    （ISO8601 字符串）。原来直接 `game.get('gameCreation') or
    game.get('gameCreationDate') or 0` 当排序键 —— 两种数据混在一起时
    int 和 str 比较会抛 `TypeError: '<' not supported`，整块好友动态直接空白。
    这里统一收敛成 int，排序和「最近一局」都用它。
    """
    value = game.get('gameCreation')

    if not value:
        value = game.get('gameCreationDate')

    if isinstance(value, bool):
        return 0

    if isinstance(value, (int, float)):
        return int(value)

    text = str(value or '').strip()

    if not text:
        return 0

    try:
        return int(float(text))
    except (TypeError, ValueError):
        pass

    for pattern in _STAMP_FORMATS:
        try:
            moment = datetime.datetime.strptime(text, pattern)
        except ValueError:
            continue

        # 字符串里没写时区，按本地时间解释：SGP/LCU 都给 UTC，但只用来排序和
        # 「最近一局」排序键，差几个时区不影响先后关系
        return int(moment.timestamp() * 1000)

    return 0



def _value(participant: dict, key: str):
    """SGP 是扁平结构，LCU 是 `stats` 里套一层，这里统一取"""
    stats = participant.get('stats')

    if isinstance(stats, dict) and key in stats:
        return stats.get(key)

    return participant.get(key)


def _participantName(participant: dict) -> str:
    """SGP 用 riotIdGameName，LCU 用 summonerName；老接口两种都可能缺"""
    for key in ('riotIdGameName', 'gameName', 'summonerName', 'displayName'):
        value = participant.get(key)

        if value:
            return value

    return ''


def _queueLabel(queueId) -> str:
    if queueId in QUEUE_NAMES:
        return QUEUE_NAMES[queueId]

    try:
        name = connector.manager.getQueueNameById(queueId) or ''
    except Exception:
        name = ''

    return name or '对局'


def _rankText(rankInfo) -> str:
    """段位文字：'钻石 III 78LP' / '大师 177LP' / '未定级'

    这里**不再出胜率**。`queueMap.RANKED_SOLO_5x5` 是赛季累计数据，而
    LCU / SGP 对「别人」只给胜场、负场恒为 0（实测 39 个好友无一例外），
    `wins / (wins + 0)` 永远等于 100% —— 那个百分比是假的。单双战绩改成
    按样本对局统计（见 `summarizeActivity()` 的 `soloWins` / `soloGames`）。

    判断顺序有讲究，别随手调换
    --------------------------
    大师 / 宗师 / 王者没有分段，LCU 的 `division` 恒给 `'NA'`。原来写成

        if tier in ('', '--') or division == 'NA': return '未定级'

    后面那半个条件把三个 apex 段位全拦成了「未定级」—— 总览 [03] 里
    **所有**大师以上好友都显示未定级，点进生涯页段位卡却是对的（那边走
    `parseDetailRankInfo()`，压根不拼 division）。所以顺序必须是：
    apex 先接走 → 再看 division 缺不缺 → 最后才拼分段。

    apex 判据与对局详情同源：`rank_card.isApex()`（那边 `rankText()` 也调
    它）。和 `career_row.queueShort()` 一样，这类映射只许有一份。
    """
    queues = (rankInfo or {}).get('queueMap') or {}
    solo = queues.get('RANKED_SOLO_5x5') or {}
    tier = translateTier(solo.get('tier') or '', short=True)
    points = solo.get('leaguePoints') or 0

    # 真没打过排位：queueMap 里没有这一项 / tier 为空。
    # `translateTier('')` 给的是 '--'，两个都算未定级
    if tier in ('', '--'):
        return '未定级'

    # 大师 / 宗师 / 王者：只有 LP，没有分段 —— 必须排在 division 判定前面，
    # 否则 'NA' 会把它们判成未定级
    if isApex(tier):
        return f'{tier} {points}LP'

    division = (solo.get('division') or '').strip()

    # 有 tier 却没有分段：只可能是数据残了（apex 已在上面接走），不敢瞎拼
    if not division or division == 'NA':
        return '未定级'

    return f'{tier} {division} {points}LP'


def summarizeActivity(rawGames, rankInfo, puuid: str, entry: dict = None) -> dict:
    """把「一个人最近若干场」压成一块要显示的东西

    输入可以是 SGP 原始场次（`{'json': {...}}` 或已解析的 dict），
    也可以是 LCU matchlist 的 `games`（`participants` 只有本人）。
    """
    games = []

    for item in rawGames or []:
        game = item

        if isinstance(item, dict) and 'json' in item:
            game = item.get('json') or {}

        if isinstance(game, str):
            try:
                game = json.loads(game)
            except ValueError:
                continue

        if isinstance(game, dict) and game.get('participants'):
            games.append(game)

    # 统一用 _gameStamp 取时间：`gameCreation` 是 int 毫秒、
    # `gameCreationDate` 是 ISO 字符串，直接比较会 TypeError
    games.sort(key=_gameStamp, reverse=True)

    recent = []
    mates = {}
    streak = 0
    streakStarted = False
    streakDone = False
    kills = deaths = assists = 0
    counted = 0
    # 单双（420）在**这批样本**里的胜负。段位接口只给胜场，别人的负场恒为 0，
    # 没法算胜率；样本里的胜负是实打实的
    soloWins = 0
    soloGames = 0
    profileIconId = 0
    lastQueue = 0

    for game in games:
        participants = game.get('participants') or []
        me = None

        for participant in participants:
            if participant.get('puuid') == puuid:
                me = participant
                break

        if me is None and len(participants) == 1:
            # LCU matchlist 只给本人，没 puuid 字段可比
            me = participants[0]

        if me is None:
            continue

        win = bool(_value(me, 'win'))
        remake = bool(_value(me, 'gameEndedInEarlySurrender'))
        championId = me.get('championId') or 0
        # 队列号只归一化一次，下面三处（队列标签 / 单双口径 / 小格子的
        # queueId）全用它。以前这里各取各的：SGP 给字符串 `'420'` 时，
        # 单双口径认得出、`queueLabel` 却是「对局」，同一行自相矛盾
        queueId = queueIdOf(game.get('queueId')) or 0

        if not profileIconId:
            profileIconId = me.get('profileIcon') or 0

        if not lastQueue:
            lastQueue = queueId

        if not remake:
            counted += 1
            kills += _value(me, 'kills') or 0
            deaths += _value(me, 'deaths') or 0
            assists += _value(me, 'assists') or 0

            # 单双战绩：只看这批样本、只算非重开，别写字面量 420
            if queueId == QUEUE_SOLO:
                soloGames += 1
                soloWins += 1 if win else 0

        if len(recent) < RECENT_COUNT and championId:
            recent.append({
                'gameId': game.get('gameId'),
                'queueId': queueId,
                'championId': championId,
                'championName': me.get('championName') or '',
                'win': win,
                'remake': remake,
                'kills': _value(me, 'kills') or 0,
                'deaths': _value(me, 'deaths') or 0,
                'assists': _value(me, 'assists') or 0,
            })

        # 队友：同 teamId、非本人。重开不算
        if not remake:
            myTeam = me.get('teamId')

            for participant in participants:
                if participant is me:
                    continue

                if participant.get('teamId') != myTeam:
                    continue

                otherPuuid = participant.get('puuid')

                if not otherPuuid or otherPuuid == puuid:
                    continue

                mate = mates.setdefault(otherPuuid, {
                    'puuid': otherPuuid, 'name': _participantName(participant),
                    'count': 0})

                mate['count'] += 1

                if not mate['name']:
                    mate['name'] = _participantName(participant)

        if remake or streakDone:
            continue

        if not streakStarted:
            streakStarted = True
            streak = 1 if win else -1
        elif win and streak > 0:
            streak += 1
        elif not win and streak < 0:
            streak -= 1
        else:
            streakDone = True

    mate = None
    best = MATE_MIN - 1

    for item in mates.values():
        if item['count'] > best:
            best = item['count']
            mate = item

    entry = entry or {}
    rankText = _rankText(rankInfo)

    return {
        'puuid': puuid,
        'name': entry.get('name') or '',
        'tagLine': entry.get('tagLine') or '',
        'profileIconId': profileIconId,
        'avatar': '',
        'rankText': rankText,
        # 单双战绩 = 样本里 420 的胜负（不是赛季胜率，那个永远算不出来）
        'soloWins': soloWins,
        'soloGames': soloGames,
        'kda': (kills + assists) / max(1, deaths),
        'games': counted,
        'streak': streak,
        'queueLabel': _queueLabel(lastQueue),
        # 最近一局的时间戳（毫秒），「自动排序」第一关键字；没有对局就是 0
        'lastGameAt': _gameStamp(games[0]) if games else 0,
        'recent': recent,
        'mate': mate,
    }


async def _fetchOne(entry: dict, force: bool) -> dict:
    puuid = entry['puuid']
    cached = _cache.get(puuid)

    if cached and not force and time.time() - cached[0] < TTL:
        return cached[1]

    rawGames = []

    if getattr(connector, 'inTencent', False) and getattr(connector, 'sgpToken', None):
        try:
            data = await connector.getSummonerGamesByPuuidViaSGP(
                puuid, 0, SAMPLE_SIZE - 1)
            rawGames = (data or {}).get('games') or []
        except Exception as e:
            logger.warning(f'SGP 拉取关注对象失败，退回 LCU: {e}', TAG)

    if not rawGames:
        try:
            data = await connector.getSummonerGamesByPuuid(
                puuid, 0, SAMPLE_SIZE - 1)
            rawGames = (data or {}).get('games') or []
        except Exception as e:
            logger.warning(f'LCU 拉取关注对象失败: {e}', TAG)

    rankInfo = None

    try:
        rankInfo = await connector.getRankedStatsByPuuidQuiet(puuid)
    except Exception:
        pass

    summary = summarizeActivity(rawGames, rankInfo, puuid, entry)

    for game in summary['recent']:
        try:
            game['icon'] = await connector.getChampionIcon(game['championId'])
        except Exception:
            game['icon'] = ''

    if summary['profileIconId']:
        try:
            summary['avatar'] = await connector.getProfileIcon(
                summary['profileIconId'])
        except Exception:
            summary['avatar'] = ''

    _cache[puuid] = (time.time(), summary)

    if len(_cache) > FRIEND_CACHE_MAX:
        now = time.time()
        expire = [k for k, (stamp, _s) in _cache.items()
                  if now - stamp >= TTL]

        for key in expire:
            _cache.pop(key, None)

        while len(_cache) > FRIEND_CACHE_MAX:
            _cache.pop(next(iter(_cache)))

    return summary


async def loadFriendActivities(force: bool = False) -> list:
    """并发拉所有人，`PREFETCH` 控制同时在跑几个"""
    entries = favorites.load()

    if not entries:
        return []

    semaphore = asyncio.Semaphore(3)

    async def one(entry):
        async with semaphore:
            return await _fetchOne(entry, force)

    results = await asyncio.gather(
        *(one(entry) for entry in entries), return_exceptions=True)

    rows = []

    for entry, result in zip(entries, results):
        if isinstance(result, Exception):
            logger.warning(
                f"好友动态拉取失败 {entry.get('name')}: {result}", TAG)
            continue

        rows.append(result)

    return rows


class _MiniGame(QFrame):
    """最近一局的小格：英雄头像 + 游戏模式 + 战损，边框按胜负着色

    模式那一行是 2.2.58 加的：这一排 5 局是**混着队列**的（一个人可能刚打完
    单双又去乱斗），只有英雄和战损时分不清哪局是哪局。文案直接用
    `career_row.queueShort()` —— 和总览 [04] 的模式列、对局信息页共用一张表，
    三处不会各写一套（2400 / 2450 这类同图不同号的乱斗队列也一并对齐）。

    格子从 36×40 变成 44×50：高是为了塞进第三行，宽是为了战损 —— 8px 等宽
    下「12/13/45」这种三位两数字要 40px，原来的 36 宽（内容区 34px）本来就
    差 1px、两位数死亡（大乱斗很常见）会被裁掉一位。行高
    `FriendActivityRow.HEIGHT` 仍是 58（内容区 58-4-4=50），所以 [03] 一屏
    能显示的人数不变。
    """

    WIDTH = 44
    HEIGHT = 50
    ICON = 22

    clicked = pyqtSignal()

    def __init__(self, game: dict, parent=None):
        super().__init__(parent)
        self.game = game or {}
        self.setObjectName('miniGame')
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)

        win = bool(self.game.get('win'))
        mode = queueShort(self.game.get('queueId'))
        self.setToolTip(
            f"{self.game.get('championName') or '未知英雄'} · {mode} · "
            f"{self.game.get('kills', 0)}/{self.game.get('deaths', 0)}"
            f"/{self.game.get('assists', 0)} · {'胜' if win else '负'}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 1, 0, 1)
        layout.setSpacing(0)

        icon = self.game.get('icon') or ''
        self.__icon = (RoundIcon(icon, self.ICON, borderWidth=0)
                       if icon else QLabel())
        layout.addWidget(self.__icon, 0, Qt.AlignHCenter)

        self.__mode = QLabel(mode, self)
        self.__mode.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.__mode)

        kda = QLabel(
            f"{self.game.get('kills', 0)}/{self.game.get('deaths', 0)}"
            f"/{self.game.get('assists', 0)}", self)
        kda.setAlignment(Qt.AlignCenter)
        layout.addWidget(kda)

        self.__kda = kda
        # 小格是可点的（点开那一局的详情）：悬停时底色抬一档，给点「按得动」的反馈
        self.hover = HoverFade(self, color_name='hover', radius=6)
        self.__applyStyle()
        theme.register(self)

    def applyTheme(self):
        self.__applyStyle()

    def __applyStyle(self, *_):
        win = bool(self.game.get('win'))
        remake = bool(self.game.get('remake'))
        accent = color('textMuted') if remake else (
            color('win') if win else color('red'))
        # 边框（图形）用原色，边框里那行 8px 战损是**文字** → 墨色档
        ink = color('textMuted') if remake else (
            color('winInk') if win else color('red'))

        # 圆角 6（设计稿 `.champ` 的 `--r-sm`）：只切四个角，不动宽高；
        # 底色继续用 `bg1`(`bgSidebar`) —— 这是**压在卡片上的凹槽**，两套主题里
        # 都比卡片暗一档，方向一致，不是 `_FavoriteCard` 那种"卡片该比窗口亮"
        # 的场景（那边取 bg1 是错的，已改）。描边按胜负着色，色值见上报的
        # `red`/`loss` 语义债（本轮不动）。
        self.setStyleSheet(
            f"QFrame#miniGame {{ background: {color('bg1')};"
            f"  border: 1px solid {accent};"
            f"  border-radius: 6px; }}")
        self.__mode.setStyleSheet(
            f"color: {color('textSub')}; " + font(9))
        self.__kda.setStyleSheet(f"color: {ink}; " + mono(8, bold=True))

    def paintEvent(self, event):
        super().paintEvent(event)
        self.hover.paint()

    def mouseReleaseEvent(self, event):
        # 必须 accept 且不往上传：QWidget 默认会把未处理的鼠标事件冒泡给
        # 父控件，那样点一局小格会同时触发「看详情」和「进生涯」两个动作
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()
            return

        super().mouseReleaseEvent(event)


class _MoveColumn(QWidget):
    """手动排序用的 ↑↓ 小列（16px 宽，贴在最近战绩小格左边）

    只在「手动排序」模式下显示；`setVisible(False)` 就够，不用重建整行 ——
    重建行会让已经拿到的头像重新解码，列表还会闪一下。
    """

    WIDTH = 16
    BUTTON = 16

    up = pyqtSignal()
    down = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('moveColumn')
        self.setFixedWidth(self.WIDTH)

        self.__up = ChevronButton('up', self.BUTTON, 2, self)
        self.__up.setToolTip('上移一位')
        self.__down = ChevronButton('down', self.BUTTON, 2, self)
        self.__down.setToolTip('下移一位')

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addStretch(1)
        layout.addWidget(self.__up, 0, Qt.AlignHCenter)
        layout.addWidget(self.__down, 0, Qt.AlignHCenter)
        layout.addStretch(1)

        self.__up.clicked.connect(self.up)
        self.__down.clicked.connect(self.down)

    def setUpEnabled(self, enable: bool):
        self.__up.setEnabled(bool(enable))

    def setDownEnabled(self, enable: bool):
        self.__down.setEnabled(bool(enable))

    def upButton(self) -> ChevronButton:
        return self.__up

    def downButton(self) -> ChevronButton:
        return self.__down


class FriendActivityRow(QFrame):
    """一个人一块：头像 / 名字+段位+动态标签 / 最近几局 / KDA"""

    HEIGHT = 58

    careerRequested = pyqtSignal(str)
    gameRequested = pyqtSignal(dict, str)
    # 手动排序：(puuid, -1 上移 / +1 下移)
    moveRequested = pyqtSignal(str, int)

    def __init__(self, summary: dict, parent=None):
        super().__init__(parent)
        self.summary = summary or {}
        self.setObjectName('friendActivity')
        self.setFixedHeight(self.HEIGHT)
        # 整行可点（进他的生涯）。子控件 `_MiniGame` 自己 accept 事件，
        # 点小格不会冒泡到这里 —— 所以「点人」和「点某一局」不会打架。
        # 注意别给 QLabel / RoundIcon 的实例赋 mouseReleaseEvent：PyQt 里
        # Qt 调的是 C++ 虚函数，不会查实例字典，赋值了也不触发。
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('点击查看他的生涯 · 点右侧小格看那一局的详情')
        # 整行可点：悬停铺一层淡淡的底（设计稿里列表行都是 .mrow:hover）
        self.hover = HoverFade(self, color_name='hover', radius=8)
        self.__labels = []

        puuid = self.summary.get('puuid') or ''

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(8)

        avatar = self.summary.get('avatar') or ''
        self.__avatar = RoundIcon(avatar, 28, borderWidth=0) if avatar else QLabel()

        layout.addWidget(self.__avatar, 0, Qt.AlignVCenter)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        self.__name = QLabel(self.summary.get('name') or '--', self)
        self.__name.setMaximumWidth(140)
        self.__name.setToolTip(
            f"{self.summary.get('name') or '--'} · 点击查看他的生涯")

        tagText = (f"#{self.summary['tagLine']}"
                   if self.summary.get('tagLine') else '')
        self.__tag = QLabel(tagText, self)
        self.__rank = QLabel(self.summary.get('rankText') or '未定级', self)
        self.__streak = QLabel('', self)
        self.__mate = QLabel('', self)

        # 连胜 / 连败徽标：唯一实现在 `streak_badge`（关注卡也用它）。
        # 这一行 `singles=False` —— ±1 不值得占位
        streakText, streakTone = streakBadge(self.summary)

        if streakText:
            self.__streak.setText(streakText)

        mate = self.summary.get('mate') or {}

        if mate.get('name'):
            # 文案压到「和 某某 4 场」：第一行还要塞名字、编号、段位、
            # 连胜徽标，多两个字就会把段位挤成省略号
            self.__mate.setText(f"和 {mate['name']} {mate['count']} 场")
            self.__mate.setMaximumWidth(130)
            self.__mate.setToolTip(
                f"最近 {self.summary.get('games') or 0} 场里和 "
                f"{mate['name']} 同队 {mate['count']} 场")

        top.addWidget(self.__name)
        top.addWidget(self.__tag)

        if streakText:
            top.addWidget(self.__streak)

        top.addWidget(self.__rank)

        if self.__mate.text():
            top.addWidget(self.__mate)

        top.addStretch(1)

        recent = self.summary.get('recent') or []
        kda = self.summary.get('kda') or 0
        soloGames = self.summary.get('soloGames') or 0
        soloWins = self.summary.get('soloWins') or 0

        if self.summary.get('games'):
            metaText = f"近 {self.summary['games']} 场 · KDA {kda:.1f}"

            # 样本里有单双才拼这段：没见过 420 就说「未定级」是瞎猜
            if soloGames:
                metaText += f' · 单双 {soloWins}胜{soloGames - soloWins}负'
        else:
            metaText = '最近没有对局'

        self.__meta = QLabel(metaText, self)

        left.addLayout(top)
        left.addWidget(self.__meta)
        layout.addLayout(left, 1)

        games = QHBoxLayout()
        games.setContentsMargins(0, 0, 0, 0)
        games.setSpacing(3)

        for game in recent:
            cell = _MiniGame(game, self)
            cell.clicked.connect(
                lambda g=game: self.gameRequested.emit(g, puuid))
            games.addWidget(cell, 0, Qt.AlignVCenter)

        if not recent:
            empty = QLabel('—', self)
            games.addWidget(empty)

        # 手动排序的 ↑↓：贴在最近战绩小格左侧，auto 模式下整列隐藏
        self.__moves = _MoveColumn(self)
        self.__moves.setVisible(False)
        self.__moves.up.connect(lambda: self.moveRequested.emit(puuid, -1))
        self.__moves.down.connect(lambda: self.moveRequested.emit(puuid, 1))

        layout.addWidget(self.__moves, 0, Qt.AlignVCenter)
        layout.addLayout(games)

        self.__labels = [
            (self.__name, 'text', 12, True),
            (self.__tag, 'textMuted', 9, False),
            (self.__rank, 'textSub', 10, True),
            (self.__meta, 'textMuted', 10, False),
            # 10px 的小字 → 墨色档。`brand`(accent) 在浅色卡片底上只有 4.02，
            # 见 design_tokens「语义色 / 墨色」那一节的规则表
            (self.__mate, 'accentInk', 10, False),
        ]
        self.__streakLabel = (self.__streak, streakTone)

        self.__applyStyle()
        theme.register(self)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.summary.get('puuid'):
            self.careerRequested.emit(self.summary['puuid'])

        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.hover.paint()

    # ---- 手动排序 ----
    def setReorderMode(self, manual: bool):
        """切换 ↑↓ 列的可见性（不重建行：重建会让头像重新解码、列表闪一下）"""
        manual = bool(manual)
        self.__moves.setVisible(manual)
        self.setToolTip(
            '点击查看他的生涯 · 点右侧小格看那一局的详情 · ↑↓ 调整顺序'
            if manual
            else '点击查看他的生涯 · 点右侧小格看那一局的详情')

    def setMoveState(self, canUp: bool, canDown: bool):
        """第一个人的 ↑ / 最后一个人的 ↓ 置灰：点了也不会动，别给假反馈"""
        self.__moves.setUpEnabled(canUp)
        self.__moves.setDownEnabled(canDown)

    def moveColumn(self) -> _MoveColumn:
        return self.__moves

    def applyTheme(self):
        self.__applyStyle()

    def __applyStyle(self, *_):
        self.setStyleSheet(
            f"QFrame#friendActivity {{ background: transparent;"
            f"  border-bottom: 1px solid {color('line')}; }}")

        for label, tone, size, bold in self.__labels:
            label.setStyleSheet(
                f"color: {color(tone)}; " + font(size, bold=bold))

        label, tone = self.__streakLabel

        if label.text():
            label.setStyleSheet(f"color: {color(tone)}; " + mono(9, bold=True))
