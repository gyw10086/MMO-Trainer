"""更新替换脚本

流程:
1. 主程序把新版 zip 解压到 %APPDATA%\\Seraphine\\temp
2. 这里生成一个 PowerShell 脚本, 等主进程退出后把 temp 覆盖到程序目录
3. 重新启动程序, 脚本自删

为什么不用上游那套 filelist.txt + Move-Item:
- Move-Item 往已存在的目录移动时会变成 "app/app" 这种嵌套
- filelist.txt 要手动维护删除清单, 漏一个就留下旧模块
- robocopy /E 是"覆盖 + 新增", 不删除目标目录里多出来的文件,
  用户自己放在程序目录里的东西不会被误删
"""

import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from app.common.config import LOCAL_PATH, cfg

EXE_NAME = 'MMO-Trainer.exe'

# GitHub 上的同一个文件有两套地址，国内的可达性正好互补：
#   jsDelivr 走国内 CDN，但仓库/分支刚推完会有缓存滞后
#   raw.githubusercontent 没有缓存，但部分网络环境直接连不上
# 所以任何一条地址都能推出另一条，下载时轮流试。
RAW_PATTERN = re.compile(
    r'^https?://raw\.githubusercontent\.com/(?P<user>[^/]+)/(?P<repo>[^/]+)'
    r'/(?P<ref>[^/]+)/(?P<path>.+)$')
JSD_PATTERN = re.compile(
    r'^https?://cdn\.jsdelivr\.net/gh/(?P<user>[^/]+)/(?P<repo>[^/]+)'
    r'@(?P<ref>[^/]+)/(?P<path>.+)$')
# Release 页的资产只有 github.com/releases/download 一条直链，国内基本连不上。
# 发版脚本（release/publish_update.py）会把同一个 zip 放到 release 分支根目录，
# 所以能换成 jsDelivr 国内 CDN 地址；分支是每次发版强推出来的，没有 @main 的缓存滞后。
RELEASE_PATTERN = re.compile(
    r'^https?://github\.com/(?P<user>[^/]+)/(?P<repo>[^/]+)'
    r'/releases/download/(?P<tag>[^/]+)/(?P<name>[^?]+)(?:\?.*)?$')


def mirrorOf(url: str) -> str:
    """raw <-> jsDelivr 互换，Release 直链换 jsDelivr，认不出返回空串"""
    url = (url or '').strip()

    match = RAW_PATTERN.match(url)

    if match:
        g = match.groupdict()
        return (f"https://cdn.jsdelivr.net/gh/{g['user']}/{g['repo']}"
                f"@{g['ref']}/{g['path']}")

    match = JSD_PATTERN.match(url)

    if match:
        g = match.groupdict()
        return (f"https://raw.githubusercontent.com/{g['user']}/{g['repo']}"
                f"/{g['ref']}/{g['path']}")

    match = RELEASE_PATTERN.match(url)

    if match:
        g = match.groupdict()
        return (f"https://cdn.jsdelivr.net/gh/{g['user']}/{g['repo']}"
                f"@release/{g['name']}")

    return ''


def candidateUrls(info: dict) -> list:
    """把更新信息里的 assets 展开成候选下载地址

    兼容三种写法，因为清单是手写的、历史上换过形状：
      - `{"assets": [{"browser_download_url": "...", "mirrors": [...]}]}`  Releases 那套
      - `{"assets": ["https://..."]}`                                    纯字符串
      - `"download": "https://..."`                                     早期清单

    每条地址都会补一个镜像，去重后保序 —— 顺序就是下载时的尝试顺序。
    """

    info = info or {}
    raw = []

    for asset in info.get('assets') or []:
        if isinstance(asset, str):
            raw.append(asset)
            continue

        if not isinstance(asset, dict):
            continue

        if asset.get('browser_download_url'):
            raw.append(asset['browser_download_url'])

        for mirror in asset.get('mirrors') or []:
            raw.append(mirror)

    if info.get('download'):
        raw.append(info['download'])

    result = []

    for url in raw:
        url = (url or '').strip()

        if not url:
            continue

        for candidate in (url, mirrorOf(url)):
            if candidate and candidate not in result:
                result.append(candidate)

    return result


# 自动更新包的名字：`MMO-Trainer-2.3.0.zip`，不带 `-bundled` / `-standard`
AUTO_UPDATE_NAME = re.compile(r'^MMO-Trainer-\d+(?:\.\d+)*\.zip$')


def chooseUpdateAsset(info: dict) -> dict:
    """挑出「软件内自动更新」该下载的那个包

    Release 里挂了三个包：`-bundled` / `-standard` 是给手动下载的完整包，
    只有 `MMO-Trainer-<版本>.zip` 是不含 runtime 与英雄图标的更新包。

    以前这里是「取第一个带 size 的资产」，而 Release 的资产顺序取决于上传
    顺序：完整包排在前面时，自动更新会去下 89MB，下载完 `verifyPackage`
    又拿更新包的大小去比 —— 大小不符，更新失败。所以必须按名字挑。
    """
    assets = [a for a in (info or {}).get('assets') or [] if isinstance(a, dict)]

    for asset in assets:
        if AUTO_UPDATE_NAME.match(str(asset.get('name') or '')):
            return asset

    return {}


def updateUrls(info: dict) -> list:
    """自动更新用的候选地址：把镜像排在直链前面

    github.com 在不挂代理的网络里要 1~3 分钟才超时，jsDelivr 3 秒就知道
    能不能下；镜像先试，直链兜底。
    """
    asset = chooseUpdateAsset(info)
    urls = candidateUrls({'assets': [asset]} if asset else info)

    return [u for u in urls if 'cdn.jsdelivr.net' in u] + \
           [u for u in urls if 'cdn.jsdelivr.net' not in u]


def proxyUrl() -> str:
    """设置里的 GitHub 代理，补成 aiohttp 认的完整 URL

    设置项默认存的是 `127.0.0.1:10809`（没 scheme），requests 能容忍，
    aiohttp 会直接抛 InvalidURL。所以这里统一补齐。
    """
    if not cfg.get(cfg.enableGithubProxy):
        return ''

    addr = (cfg.get(cfg.githubProxyAddr) or '').strip()

    if not addr:
        return ''

    if '://' not in addr:
        addr = f'http://{addr}'

    return addr


def verifyPackage(path: str, expectedSize: int = 0) -> tuple:
    """下载完整性校验，返回 `(ok, 说明)`

    只校验「能不能用」：大小对得上、zip 目录读得出来、每个成员都能解压。
    不比对哈希 —— 清单是手写的，多一个字段就多一处会写错的地方。

    半个文件最坑：解压到一半才报错，那时主程序已经把旧版本关了。
    """
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return False, f'读不到文件: {e}'

    if size <= 0:
        return False, '文件是空的'

    # 允许 2% 误差：清单里的 size 可能是打包时算的，压缩参数不同会差几 KB
    if expectedSize and abs(size - expectedSize) > max(4096, expectedSize * 0.02):
        return False, f'大小不符: 实际 {size} 字节, 清单写的是 {expectedSize}'

    try:
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()

            if bad:
                return False, f'压缩包内文件损坏: {bad}'

            if not z.namelist():
                return False, '压缩包是空的'
    except zipfile.BadZipFile:
        return False, '不是有效的 zip（可能下载被截断）'
    except Exception as e:
        return False, f'解压校验失败: {e}'

    return True, f'{size / (1024 * 1024):.2f} MB'


# 重启后多久看结果。pythonw 起来后要 import PyQt5、连客户端；「一启动就崩」
# （典型是这一版换了依赖）通常 1 秒内就退，6 秒足够看出差别。
RESTART_CHECK_SECONDS = 6


SCRIPT_TEMPLATE = r'''$ErrorActionPreference = 'SilentlyContinue'
$targetPid = {pid}
$src = "{src}"
$dest = "{dest}"

# 等主进程真的退出, 否则文件还被占用
while (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) {{
    Start-Sleep -Milliseconds 400
}}

# 再给句柄释放留一点时间
Start-Sleep -Milliseconds 900

# /E 遍历子目录(含空目录) /IS 覆盖同名文件 /IT 覆盖内容有变化的文件
# 不加 /MIR —— 镜像会删掉用户自己放在目录里的东西
robocopy $src $dest /E /IS /IT /NFL /NDL /NJH /NJS /R:2 /W:1 | Out-Null

# 清掉解压出来的临时文件
Remove-Item -Path $src -Recurse -Force

$pyw = "{pythonw}"
$exe = Join-Path $dest "{exe}"
$proc = $null

# 首选: 用刚才还在跑的那个解释器直接跑 main.py, **不经过启动器 exe**。
#
# 启动器是 PyInstaller onefile: 每次启动都要把自己内嵌的 python311.dll 解包到
# %TEMP%\_MEIxxxx。而它刚被 robocopy 覆盖完, 读自己内嵌载荷那一步会撞上
# 「文件还没彻底落盘 / 杀软正在扫这个 8MB 文件」, 解出来的就是半个 DLL, 于是弹
#     Failed to load Python DLL '...\_MEIxxxx\python311.dll' 找不到指定的模块
# 那次更新其实是成功的, 挂的只是重启这一步 —— 用户看到这句话会以为更新坏了。
# 这个解释器刚刚就在跑同一份 main.py: 不用解包、不用猜 Python 装在哪, 也不会
# 在 %TEMP% 下产生任何 _MEI 目录, 所以这条路不可能出那个错。
if ($pyw -and (Test-Path $pyw)) {{
    $proc = Start-Process -FilePath $pyw -ArgumentList "main.py" `
        -WorkingDirectory $dest -PassThru
    Start-Sleep -Seconds {check}

    # -PassThru 拿到的就是进程本身 (pythonw main.py 不再转手), 直接问它活没活。
    # 活过 6 秒就收工, 脚本自删; 别再去启动器那里开第二个实例。
    if ($proc -and -not $proc.HasExited) {{
        Remove-Item -Path $MyInvocation.MyCommand.Definition -Force
        exit 0
    }}
}}

# 退到启动器: 解释器没起来 (典型是这一版换了依赖, import 就挂) 才交给它 ——
# 它会检查/安装 requirements, 起不来还会把 stderr 贴进弹窗。
# 此时距覆盖已经过了 {check} 秒以上, 不再和杀软抢那几个毫秒。
if (Test-Path $exe) {{
    Start-Process -FilePath $exe -WorkingDirectory $dest
}} elseif ($pyw -and (Test-Path $pyw)) {{
    Start-Process -FilePath $pyw -ArgumentList "main.py" -WorkingDirectory $dest
}}

# 脚本自删
Remove-Item -Path $MyInvocation.MyCommand.Definition -Force
'''


def appDir() -> Path:
    """程序根目录 (main.py 所在处)"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent

    # app/common/update.py -> 上两层就是项目根
    return Path(__file__).resolve().parents[2]


def isReleaseBuild(directory=None) -> bool:
    """当前跑的是不是「解压出来的发布版」（能不能自己覆盖自己）

    判据是**程序目录内容**，不是当前工作目录，也不是 `sys.executable`：

    * 发布版 = 目录里有启动器 `MMO-Trainer.exe`（或随包带的 `pythonw.exe`）
    * 但源码工作副本里同样躺着打包产物 `MMO-Trainer.exe`（`release/pack_release.py`
      就是在源码根上产出的），所以还必须排除 git 工作副本 —— 否则开发机点
      「更新并重启」会拿发布包把自己的 `app/` 覆盖掉。

    原来的写法是 `os.path.exists(os.path.basename(sys.executable))`，本质是
    「当前目录里有没有 pythonw.exe」。可发布包**只带启动器、不带 pythonw.exe**
    （启动器用系统/Anaconda 的 pythonw 去跑 main.py），于是每个正常安装都被
    判成源码运行、「更新并重启」永久置灰，界面上还挂着「只有发布版支持自动更新」
    —— 用户看到的就是一句自相矛盾的提示。
    """
    root = Path(directory) if directory else appDir()

    if (root / '.git').exists():
        return False

    return (root / EXE_NAME).is_file() or (root / 'pythonw.exe').is_file()


def pythonwPath() -> str:
    """当前这套 Python 的无控制台解释器；找不到返回空串

    更新完重启**一律先走这条路**，不再先赌一次启动器 exe：exe 是 PyInstaller
    onefile，启动时得先把 python311.dll 解包到 %TEMP%\\_MEIxxxx，而那一刻它
    刚被 robocopy 覆盖、杀软正在扫这个 8MB 文件 —— 读内嵌载荷读成半个，解包
    出来的 DLL 就不完整，弹「Failed to load Python DLL / 找不到指定的模块」。
    这个解释器是刚刚还在跑本程序的，既没有解包这一步，也不会往 %TEMP% 下写
    任何 _MEI 目录。

    只有「解释器起不来」时才退到启动器（见 SCRIPT_TEMPLATE 里的注释）。
    """
    exe = Path(sys.executable)

    if exe.name.lower() == 'pythonw.exe':
        return str(exe)

    candidate = exe.with_name('pythonw.exe')

    return str(candidate) if candidate.is_file() else ''


def buildScript(pid: int) -> str:
    """渲染更新脚本（拆出来是为了能离线测：语法、占位符、失败回退）"""
    return SCRIPT_TEMPLATE.format(
        pid=pid,
        src=str(Path(LOCAL_PATH) / 'temp'),
        dest=str(appDir()),
        exe=EXE_NAME,
        pythonw=pythonwPath(),
        check=RESTART_CHECK_SECONDS,
    )


def runUpdater() -> bool:
    """生成脚本并后台执行, 调用方随后应立即退出程序"""
    src = Path(LOCAL_PATH) / 'temp'

    if not src.is_dir():
        return False

    script = buildScript(os.getpid())

    # 脚本放程序自己的数据目录（绿色版就在 <程序目录>\data\），不要往 %TEMP% 写 ——
    # 那等于又跟 C 盘绑一次。脚本跑完会自删。
    scriptPath = Path(LOCAL_PATH) / 'update.ps1'

    # utf-8-sig: PowerShell 5.1 只有看到 BOM 才会按 UTF-8 解析,
    # 否则脚本里的中文 exe 名会变成乱码
    with open(scriptPath, 'w', encoding='utf-8-sig') as f:
        f.write(script)

    flags = 0
    if hasattr(subprocess, 'CREATE_NO_WINDOW'):
        flags = subprocess.CREATE_NO_WINDOW

    subprocess.Popen(
        ['PowerShell.exe', '-ExecutionPolicy', 'Bypass', '-NoProfile',
         '-File', str(scriptPath)],
        creationflags=flags)

    return True
