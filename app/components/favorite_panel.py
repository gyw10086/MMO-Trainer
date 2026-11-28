# -*- coding: utf-8 -*-
"""我的关注（战绩查询页顶部那一条）

只做「一眼看近况」：最近在玩什么英雄、战损、单双胜率、几连胜。点卡片进
他的生涯页看具体对局 —— 这里再摊开 20 场会和下面的战绩查询撞在一起。

数据每条 20 场（LCU 本地缓存，一次请求）+ 一次段位。某个人拉失败只让那张
卡片显示 `--`，不影响其他人；结果在内存里缓存 `TTL` 秒，来回切页不会重复拉。
"""
import asyncio
import time
from collections import OrderedDict

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QScrollArea, QVBoxLayout, QWidget)

from app.common import favorites, theme
from app.common.design_tokens import color, font, mono
from app.common.logger import logger
from app.common.signals import signalBus
from app.components.champion_icon_widget import RoundIcon
from app.lol.connector import connector

TAG = 'Favorites'


def summarize(rawGames, rankInfo=None) -> dict:
    """把原始对局压成一张卡片要的几个数

    输入是 LCU matchlist 的 `games`（`participants[0]` 是本人），不依赖
    `parseGameData` —— 那边会为了图标把每场都翻一遍，10 个人 × 20 场没必要。
    """
    games = [game for game in (rawGames or []) if isinstance(game, dict)]
    games.sort(key=lambda game: game.get('gameCreation') or 0, reverse=True)

    champions = OrderedDict()
    kills = deaths = assists = 0
    counted = 0

    # 连胜 / 连败：正数是连胜，负数是连败。重开不算，也不打断。
    # 注意 streak_done 只是「不再更新连胜」，不能 break —— 一 break 后面的
    # 场次、KDA、英雄统计全被截断，卡片会显示成另一个人的数据
    streak = 0
    streak_started = False
    streak_done = False

    for game in games:
        participants = game.get('participants') or []

        if not participants:
            continue

        me = participants[0] or {}
        stats = me.get('stats') or {}

        if not stats:
            continue

        remake = bool(stats.get('gameEndedInEarlySurrender'))
        win = bool(stats.get('win'))

        if remake:
            continue

        counted += 1
        kills += stats.get('kills') or 0
        deaths += stats.get('deaths') or 0
        assists += stats.get('assists') or 0

        championId = me.get('championId') or 0

        if championId:
            champ = champions.setdefault(
                championId, {'id': championId, 'games': 0, 'wins': 0})
            champ['games'] += 1
            champ['wins'] += 1 if win else 0

        if streak_done:
            continue

        if not streak_started:
            streak_started = True
            streak = 1 if win else -1
        elif win and streak > 0:
            streak += 1
        elif not win and streak < 0:
            streak -= 1
        else:
            # 连胜被终结（或连败被终结）就定住，后面的场次照常统计
            streak_done = True

    top = sorted(champions.values(),
                 key=lambda item: item['games'], reverse=True)[:3]

    for champ in top:
        champ['name'] = ''

        try:
            if connector.manager:
                champ['name'] = connector.manager.getChampionNameById(
                    champ['id']) or ''
        except Exception:
            pass

    queue = ((rankInfo or {}).get('queueMap') or {}).get('RANKED_SOLO_5x5') or {}
    wins = queue.get('wins') or 0
    losses = queue.get('losses') or 0
    total = wins + losses

    return {
        'games': counted,
        'kills': kills,
        'deaths': deaths,
        'assists': assists,
        'kda': (kills + assists) / max(1, deaths),
        'soloRate': (wins * 100 // total) if total else None,
        'streak': streak,
        'champions': top,
    }


def _streakText(summary) -> tuple:
    """(文字, 语气)：连胜绿 / 连败红 / 没有则空"""
    streak = (summary or {}).get('streak') or 0

    if streak >= 2:
        return f'{streak} 连胜', 'win'
    if streak <= -2:
        return f'{-streak} 连败', 'red'
    if streak == 1:
        return '1 胜', 'textSub'
    if streak == -1:
        return '1 负', 'textMuted'

    return '', 'textMuted'


class _FavoriteCard(QFrame):
    """一张卡：名字 + 连胜徽标 / 三个英雄 + KDA · 单双胜率"""

    opened = pyqtSignal(str)
    removed = pyqtSignal(str)

    WIDTH = 248
    HEIGHT = 62

    def __init__(self, entry: dict, summary: dict = None, parent=None):
        super().__init__(parent)
        self.setObjectName('favoriteCard')
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('点击查看他的生涯 · 右键取消关注')
        self.puuid = entry.get('puuid') or ''
        self.__entry = entry
        self.__summary = summary
        self.__labels = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        name = QLabel(entry.get('name') or '--', self)
        name.setMaximumWidth(150)
        tag = QLabel(f"#{entry['tagLine']}" if entry.get('tagLine') else '', self)

        top.addWidget(name)
        top.addWidget(tag)
        top.addStretch(1)

        streakText, streakTone = _streakText(summary)
        streak = QLabel(streakText, self)
        top.addWidget(streak)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(4)

        icons = QHBoxLayout()
        icons.setContentsMargins(0, 0, 0, 0)
        icons.setSpacing(2)

        if summary is None:
            metaText = '加载中…'
        elif not summary.get('games'):
            metaText = '最近没有对局'
        else:
            kda = summary.get('kda') or 0
            rate = summary.get('soloRate')
            metaText = f'KDA {kda:.1f}'
            metaText += (f' · 单双 {rate}%' if rate is not None
                         else ' · 单双未定级')

        for champ in (summary or {}).get('champions') or []:
            icon = champ.get('icon') or ''

            if not icon:
                continue

            iconWidget = RoundIcon(icon, 18, borderWidth=0)

            if champ.get('name'):
                rate = champ.get('wins', 0) * 100 // max(1, champ.get('games', 0))
                iconWidget.setToolTip(
                    f"{champ['name']} · {champ.get('games', 0)} 场 {rate}%")

            icons.addWidget(iconWidget)
        icons.addStretch(1)

        meta = QLabel(metaText, self)

        bottom.addLayout(icons)
        bottom.addWidget(meta, 1, Qt.AlignRight | Qt.AlignVCenter)

        layout.addLayout(top)
        layout.addLayout(bottom)

        self.__labels = [(name, 'text', 12, True),
                         (tag, 'textMuted', 10, False),
                         (meta, 'textMuted', 10, False)]
        self.__streakLabel = (streak, streakTone)
        self.__applyStyle()

        theme.register(self)

    def applyTheme(self):
        self.__applyStyle()

    def __applyStyle(self, *_):
        self.setStyleSheet(
            f"QFrame#favoriteCard {{ background: {color('bg1')};"
            f"  border: 1px solid {color('line')}; }}"
            f"QFrame#favoriteCard:hover {{ border-color: {color('brand')}; }}")

        for label, tone, size, bold in self.__labels:
            label.setStyleSheet(
                f"color: {color(tone)}; " + font(size, bold=bold))

        label, tone = self.__streakLabel
        label.setStyleSheet(f"color: {color(tone)}; " + mono(9, bold=True))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.puuid:
            self.opened.emit(self.puuid)
        elif e.button() == Qt.RightButton:
            self.__showMenu(e)
        super().mouseReleaseEvent(e)

    def __showMenu(self, e):
        menu = QMenu(self)
        action = menu.addAction('取消关注')
        action.triggered.connect(lambda: self.removed.emit(self.puuid))
        menu.exec_(e.globalPos())


class FavoritePanel(QWidget):
    """搜索页顶部的关注条：没人时只留一句引导"""

    openCareer = pyqtSignal(str)

    TTL = 180
    PREFETCH = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('favoritePanel')

        self.__cache = {}
        self.__token = 0
        self.__cards = []

        self.__title = QLabel('我的关注', self)
        self.__count = QLabel('', self)
        self.refreshButton = QPushButton('刷新', self)
        self.refreshButton.setFixedHeight(22)
        self.refreshButton.setCursor(Qt.PointingHandCursor)
        self.refreshButton.clicked.connect(lambda: self.reload(force=True))

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self.__title)
        head.addWidget(self.__count)
        head.addStretch(1)
        head.addWidget(self.refreshButton)

        self.hint = QLabel(
            '还没有关注的人 · 在任意生涯页点「关注」，这里就能看到他的近况', self)

        self.body = QWidget()
        self.bodyLayout = QHBoxLayout(self.body)
        self.bodyLayout.setContentsMargins(0, 0, 0, 0)
        self.bodyLayout.setSpacing(6)
        self.bodyLayout.addStretch(1)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setFixedHeight(_FavoriteCard.HEIGHT + 4)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll.setWidget(self.body)
        self.scroll.viewport().setStyleSheet('background: transparent;')

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)
        root.addLayout(head)
        root.addWidget(self.hint)
        root.addWidget(self.scroll)

        self.__applyStyle()
        theme.register(self)

        signalBus.favoritesChanged.connect(lambda: self.reload(force=False))

        self.reload()

    # ------------------------------------------------------------------ 样式
    def applyTheme(self):
        self.__applyStyle()

        for card in self.__cards:
            card.applyTheme()

    def __applyStyle(self, *_):
        self.__title.setStyleSheet(f"color: {color('text')}; " + font(12, bold=True))
        self.__count.setStyleSheet(f"color: {color('textMuted')}; " + mono(10))
        self.hint.setStyleSheet(f"color: {color('textMuted')}; " + font(10))
        self.refreshButton.setStyleSheet(
            f"QPushButton {{ color: {color('textMuted')}; background: transparent;"
            f"  border: 1px solid {color('lineStrong')}; padding: 0 8px;"
            f"  {font(10)} }}"
            f"QPushButton:hover {{ color: {color('brand')};"
            f"  border-color: {color('brand')}; }}")

    # ------------------------------------------------------------------ 数据
    def reload(self, force: bool = False):
        """重新读名单并补齐过期数据（`force` 忽略缓存）"""
        self.refreshButton.setEnabled(False)
        coro = self.__loadAll(force)

        try:
            asyncio.create_task(coro)
        except RuntimeError:
            # 没有事件循环（测试 / 退出途中）就只按缓存画
            coro.close()
            self.__rebuild(favorites.load())
            self.refreshButton.setEnabled(True)

    async def __loadAll(self, force: bool):
        self.__token += 1
        token = self.__token

        entries = favorites.load()
        self.__rebuild(entries)

        if not entries:
            self.refreshButton.setEnabled(True)
            return

        semaphore = asyncio.Semaphore(self.PREFETCH)

        async def one(entry):
            async with semaphore:
                return await self.__fetch(entry, force)

        results = await asyncio.gather(
            *(one(entry) for entry in entries), return_exceptions=True)

        if token != self.__token:
            return

        for entry, result in zip(entries, results):
            if isinstance(result, Exception):
                logger.warning(
                    f"关注对象拉取失败 {entry.get('name')}: {result}", TAG)

        self.__rebuild(entries)
        self.refreshButton.setEnabled(True)

    async def __fetch(self, entry: dict, force: bool):
        puuid = entry['puuid']
        cached = self.__cache.get(puuid)

        if cached and not force and time.time() - cached[0] < self.TTL:
            return cached[1]

        rawGames = []
        rankInfo = None

        try:
            data = await connector.getSummonerGamesByPuuid(puuid, 0, 19)
            rawGames = (data or {}).get('games') or []
        except Exception as e:
            logger.warning(f'关注对象战绩拉取失败: {e}', TAG)

        try:
            rankInfo = await connector.getRankedStatsByPuuid(puuid)
        except Exception as e:
            logger.warning(f'关注对象段位拉取失败: {e}', TAG)

        summary = summarize(rawGames, rankInfo)

        for champ in summary['champions']:
            try:
                champ['icon'] = await connector.getChampionIcon(champ['id'])
            except Exception:
                champ['icon'] = ''

        self.__cache[puuid] = (time.time(), summary)
        return summary

    # ------------------------------------------------------------------ 渲染
    def __rebuild(self, entries):
        while self.bodyLayout.count():
            item = self.bodyLayout.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        self.__cards = []
        entries = entries or []

        hasAny = bool(entries)
        self.hint.setVisible(not hasAny)
        self.scroll.setVisible(hasAny)
        self.__count.setText(f'{len(entries)} 人' if entries else '')

        if not hasAny:
            self.body.setMinimumWidth(0)
            return

        for entry in entries:
            cached = self.__cache.get(entry['puuid'])
            summary = cached[1] if cached else None
            card = _FavoriteCard(entry, summary, self.body)
            card.opened.connect(self.openCareer)
            card.removed.connect(self.__onRemove)
            self.bodyLayout.addWidget(card)
            self.__cards.append(card)

        self.bodyLayout.addStretch(1)
        self.body.adjustSize()

    def __onRemove(self, puuid: str):
        favorites.remove(puuid)
        self.__cache.pop(puuid, None)
        signalBus.favoritesChanged.emit()
