# coding:utf-8
"""官方段位徽章（Riot 的 ranked-emblem 素材）

设计稿里的段位展示用的是拳头官方的徽章图，不是自己画的色块 + 代号文字。
图来自 `raw.communitydragon.org` 的 `rcp-fe-lol-static-assets`（客户端同款素材），
已经裁到内容边界、缩到最长边 256、透明底，放在
`app/resource/game/ranked emblems/emblem-<tier>.png`，随包分发，不联网。

只负责「中文/英文段位名 -> 图」这一件事；未定级或没收录的段位返回空，
调用方自己决定退回文字块。
"""
import os

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QApplication

#: 中文段位名 / LCU 的英文 tier -> 素材文件名
TIER_SLUG = {
    '黑铁': 'iron', 'IRON': 'iron',
    '黄铜': 'bronze', '青铜': 'bronze', 'BRONZE': 'bronze',
    '白银': 'silver', 'SILVER': 'silver',
    '黄金': 'gold', 'GOLD': 'gold',
    '铂金': 'platinum', 'PLATINUM': 'platinum',
    '翡翠': 'emerald', 'EMERALD': 'emerald',
    '钻石': 'diamond', 'DIAMOND': 'diamond',
    '大师': 'master', 'MASTER': 'master',
    '宗师': 'grandmaster', 'GRANDMASTER': 'grandmaster',
    '王者': 'challenger', 'CHALLENGER': 'challenger',
}

_DIR = os.path.join('app', 'resource', 'game', 'ranked emblems')
_CACHE = {}


def emblemPath(tier: str) -> str:
    """段位名 -> 图片路径，没有对应素材时返回空串

    三种写法都认：中文段位（`铂金`）、LCU 的英文（`PLATINUM` / `platinum`）。
    小写要单独兜一次 —— `tools.py` 里老代码是 `tier.lower()` 拼的图名，
    说明确实有小写来源。
    """
    text = (tier or '').strip()
    slug = TIER_SLUG.get(text) or TIER_SLUG.get(text.upper())
    if not slug:
        return ''

    path = os.path.join(_DIR, f'emblem-{slug}.png')
    return path if os.path.exists(path) else ''


def emblemPixmap(tier: str, size: int) -> QPixmap:
    """按逻辑尺寸取徽章（等比缩进 size 方形内，按屏幕 DPR 取 2x 源）

    没有素材返回空 QPixmap，调用方 `isNull()` 判一下再决定退回文字。
    """
    path = emblemPath(tier)
    if not path:
        return QPixmap()

    app = QApplication.instance()
    dpr = app.devicePixelRatio() if app is not None else 1.0
    key = (path, int(size), float(dpr))
    cached = _CACHE.get(key)
    if cached is not None:
        return cached

    source = QPixmap(path)
    if source.isNull():
        return QPixmap()

    edge = max(1, int(round(size * dpr)))
    pixmap = source.scaled(edge, edge, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
    pixmap.setDevicePixelRatio(dpr)
    _CACHE[key] = pixmap

    return pixmap
