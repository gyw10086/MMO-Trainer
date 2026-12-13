# coding:utf-8
"""官方小地图：缺失时按需下载一次

「游戏素材不入库」是仓库的既有约定 —— `app/resource/game` 里的英雄头像、
装备图标都是运行时从客户端拉的。小地图同理：第一次看复盘时从 Data Dragon
取一份 512×512 的 map11 落在本地，之后离线也能用；取不到就退化成纯色底，
点位照样能画。
"""
import asyncio
import os

from app.common.logger import logger

TAG = '[MapAsset]'

MINIMAP_DIR = 'app/resource/game/minimap'
MINIMAP_FILE = 'map11.png'

VERSIONS_URL = 'https://ddragon.leagueoflegends.com/api/versions.json'
MAP_URL = 'https://ddragon.leagueoflegends.com/cdn/{version}/img/map/map11.png'

# 拿不到 versions.json 时的兜底版本（地图美术很久才改一次）
FALLBACK_VERSION = '15.1.1'

TIMEOUT = 8


def minimapPath() -> str:
    return os.path.join(MINIMAP_DIR, MINIMAP_FILE)


def hasMinimap() -> bool:
    path = minimapPath()

    return os.path.exists(path) and os.path.getsize(path) > 1024


def __download(url: str) -> bytes:
    import requests

    res = requests.get(url, timeout=TIMEOUT)
    res.raise_for_status()

    return res.content


async def ensureMinimap() -> str:
    """保证本地有底图，返回路径（失败返回空串）

    只在复盘打开时调一次；已经存在就直接返回，不发请求。
    """
    path = minimapPath()

    if hasMinimap():
        return path

    loop = asyncio.get_running_loop()

    try:
        version = FALLBACK_VERSION

        try:
            raw = await loop.run_in_executor(None, __download, VERSIONS_URL)
            import json

            versions = json.loads(raw.decode('utf-8')) or []

            if versions:
                version = versions[0]
        except Exception:                                   # noqa: BLE001
            pass

        data = await loop.run_in_executor(
            None, __download, MAP_URL.format(version=version))
    except Exception as e:                                  # noqa: BLE001
        logger.info(f'{TAG} 小地图下载失败（{e}），先用纯色底', TAG)

        return ''

    os.makedirs(MINIMAP_DIR, exist_ok=True)

    with open(path, 'wb') as fp:
        fp.write(data)

    logger.info(f'{TAG} 小地图已缓存 {path} {len(data)}B', TAG)

    return path
