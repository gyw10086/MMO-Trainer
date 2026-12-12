# -*- coding: utf-8 -*-
"""我的关注（本地名单）

名单存在 `config.json` 的 `Functions/FavoritePlayers` 里，内容是一段 JSON
数组。没用 list 类型的 ConfigItem 有两个原因：

1. qfluentwidgets 的自定义序列化器要求元素可无损往返，改一次格式就得写
   一个 Validator，成本比这里自己 `json.loads` 高；
2. 名单是「坏了大不了空着」的数据，不该因为它解析失败连累整份配置。

关注的是「人」，键用 puuid：同一大区重名的人很多，按名字存会串号。
"""
import json
import time

from .config import cfg
from .logger import logger

TAG = 'Favorites'

# 关注位是给人看的，不是通讯录；超过这个数列表一行放不下，也没有意义
MAX_COUNT = 20


def _normalize(item) -> dict:
    """把一条记录收敛成固定形状，认不出返回 None"""
    if not isinstance(item, dict):
        return None

    puuid = str(item.get('puuid') or '').strip()

    # 空 puuid / 全零占位都不算一个人
    if not puuid or puuid == '00000000-0000-0000-0000-000000000000':
        return None

    return {
        'puuid': puuid,
        'name': str(item.get('name') or '--'),
        'tagLine': str(item.get('tagLine') or ''),
        'addedAt': int(item.get('addedAt') or 0),
    }


def load() -> list:
    raw = cfg.get(cfg.favoritePlayers) or '[]'

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning('favoritePlayers 不是合法 JSON，按空表处理', TAG)
        return []

    if not isinstance(data, list):
        return []

    items = []
    seen = set()

    for item in data:
        entry = _normalize(item)

        if entry and entry['puuid'] not in seen:
            seen.add(entry['puuid'])
            items.append(entry)

    return items


def save(items):
    cleaned = []

    for item in items or []:
        entry = _normalize(item)

        if entry:
            cleaned.append(entry)

    cfg.set(cfg.favoritePlayers,
            json.dumps(cleaned[:MAX_COUNT], ensure_ascii=False))


def has(puuid: str) -> bool:
    return any(item['puuid'] == puuid for item in load())


def toggle(entry: dict) -> bool:
    """关注 / 取消关注，返回操作之后「是否在名单里」

    **满员时静默挤掉最旧的那条，这是兜底语义，不是产品设计。**

    正常路径不会走到这里：`search_interface` 的关注按钮在 `len(load()) >=
    MAX_COUNT` 时直接弹「关注位已满，最多 20 人」并且**根本不调本函数**
    （`test_search_follow.py` 有 5 条断言守着：不调 toggle / 没人被挤掉 /
    最早那位还在 / 弹的是满位警告 / 文案提到 20）。

    留着这个裁剪是为了「绕过 UI 直接写档」时不会撑爆配置（比如手改 JSON、
    或以后新增别的入口忘了判满）。所以**别把「挤掉最旧」当成满员的行为预期**，
    它只是最后一道闸。
    """
    entry = _normalize({**entry, 'addedAt': int(time.time())})

    if entry is None:
        return False

    items = load()
    rest = [item for item in items if item['puuid'] != entry['puuid']]

    if len(rest) == len(items):
        # 新关注的排最前：刚加的人通常就是接下来要看的人
        rest.insert(0, entry)
        save(rest)
        return True

    save(rest)
    return False


def remove(puuid: str):
    save([item for item in load() if item['puuid'] != puuid])


def reorder(puuids) -> list:
    """按给定顺序重排名单，返回重排后的这份（已落盘）

    `puuids` 是总览页 [03] 手动排序算出来的**全量**顺序。两条保护：

    * 名单里没有的 puuid 直接忽略（他可能刚被取消关注）；
    * `puuids` 里没提到的、名单里却有的人都**追加在末尾** —— 宁可顺序不完美，
      也不能因为一次排序把关注的人弄丢。
    """
    items = load()
    byPuuid = {item['puuid']: item for item in items}

    ordered = []
    seen = set()

    for puuid in puuids or []:
        puuid = str(puuid or '').strip()

        if not puuid or puuid in seen:
            continue

        seen.add(puuid)
        entry = byPuuid.get(puuid)

        if entry is not None:
            ordered.append(entry)

    ordered.extend(item for item in items if item['puuid'] not in seen)
    save(ordered)
    return ordered
