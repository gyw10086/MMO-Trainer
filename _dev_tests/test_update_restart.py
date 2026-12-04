# coding:utf-8
"""更新后「重启」这一段脚本

用户两次报同一个错（2.2.59、2.2.60 各一次）：

    Failed to load Python DLL
    'C:\\Users\\...\\Temp\\_MEI00007af82\\python311.dll'
    LoadLibrary: 找不到指定的模块。

更新本身是成功的（文件已经是新版本、exe 哈希也对），挂在**重启**这一下：
`MMO-Trainer.exe` 是 PyInstaller onefile，启动时要把内嵌的 python311.dll
解包到 `%TEMP%\\_MEIxxxx`；而它刚被 robocopy 覆盖，读自己内嵌载荷那一步撞上
「还没彻底落盘 / 杀软正在扫这个 8MB 文件」，解出来是半个 DLL。

2.2.60 的修法是「等 2 秒 + 起来就查，没起来退回 pythonw」—— 还在赌启动器。
用户 2.2.60 更新完照样弹了，因为**那次更新跑的是 2.2.59 里的旧脚本**，而
「每次都赌一次启动器」这个设计本身就是脆的。

现在反过来：**重启一律先用 pythonw main.py**（就是刚刚还在跑本程序的那个
解释器），完全不碰 onefile 启动器，所以不可能产生 `_MEI` 目录、也就不可能
出那句 DLL 错误。启动器只在「解释器起不来」（典型是这一版换了依赖）时兜底。

本文件锁四件事：
  1. 脚本里 pythonw 的启动位置必须**早于** exe（顺序即优先级）
  2. 判定用 -PassThru 拿到的进程本身，活过 RESTART_CHECK_SECONDS 才收工
  3. 真把脚本跑一遍（假的 dest + 假的 main.py）：新进程确实起来了、
     **%TEMP% 下没有多出任何 _MEI 目录**、脚本自删
  4. 解释器缺失时才退到启动器，且不再靠 PATH 猜 pythonw.exe

运行: cd F:\\code\\MMO-Trainer\\source && python _dev_tests/test_update_restart.py
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-urs-')

from app.common import update as U  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def meiDirs():
    """%TEMP% 下的 PyInstaller 解包目录 —— 就是报错里那个 _MEI00007af82"""
    temp = Path(os.environ.get('TEMP') or tempfile.gettempdir())

    return {p.name for p in temp.glob('_MEI*')}


def alive(pid):
    """进程还活着吗

    不用 tasklist：它输出的是 GBK 文本，`text=True` 会按 UTF-8 解码直接炸
    （实测 stdout 变 None）。用 launcher.py 同一个办法 —— OpenProcess 问退出码。
    """
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x1000, False, pid)      # QUERY_LIMITED_INFORMATION

    if not handle:
        return False

    try:
        code = ctypes.c_ulong()

        if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False

        return code.value == 259                      # STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


print('1. 渲染出来的脚本')
script = U.buildScript(4321)

placeholders = [t for t in ('{pid}', '{src}', '{dest}', '{exe}', '{pythonw}',
                            '{check}', '{delay}') if t in script]
check('没有漏渲染的占位符', not placeholders, placeholders)
check('带上了要等的 pid', '4321' in script)
check('目标目录是程序根', str(U.appDir()) in script)
check('启动后有观察窗口',
      f'Start-Sleep -Seconds {U.RESTART_CHECK_SECONDS}' in script,
      U.RESTART_CHECK_SECONDS)
check('先等旧进程退出再覆盖',
      script.index('while (Get-Process -Id $targetPid') < script.index('robocopy'))

print('\n2. 重启顺序：pythonw 在前，启动器 exe 只在后面兜底')
pywAt = script.index('-ArgumentList "main.py"')
exeAt = script.index('Start-Process -FilePath $exe')

check('第一处启动的是 pythonw main.py，不是 exe', pywAt < exeAt,
      f'pythonw@{pywAt} exe@{exeAt}')
check('pythonw 那一段带 -PassThru（要拿进程句柄判活）',
      '-PassThru' in script)
check('不靠进程名猜活没活',
      "Get-CimInstance Win32_Process" not in script)
check('exe 那段在 pythonw 判死之后（顺序即优先级）',
      script.index('$proc.HasExited') < exeAt)
check('pythonw 起来了就立刻收工，不再去开启动器',
      'exit 0' in script and script.index('exit 0') < exeAt)

print('\n3. 解释器缺失时的兜底')
check('启动器用的是程序目录里的那个 exe', '$exe = Join-Path $dest' in script)
check('不再赌 PATH 上的 pythonw.exe',
      '$pyw = "pythonw.exe"' not in script)
check('pythonw 路径确实渲染进脚本了',
      (U.pythonwPath() or 'N/A') in script, U.pythonwPath())

print('\n4. pythonwPath() 的取值')
real = U.pythonwPath()
check('当前环境能定位到 pythonw.exe（测试机上必须能）',
      real.endswith('pythonw.exe') and Path(real).is_file(), real)

with mock.patch.object(U.sys, 'executable', r'C:\nowhere\pythonw.exe'):
    check('本身就是 pythonw 时原样返回',
          U.pythonwPath() == r'C:\nowhere\pythonw.exe', U.pythonwPath())

with mock.patch.object(U.sys, 'executable', r'C:\nowhere\python.exe'):
    check('旁边没有 pythonw 时给空串（调用方跳过、直接退启动器）',
          U.pythonwPath() == '', U.pythonwPath())

print('\n5. PowerShell 真解析一遍（{{ }} 转义错会在这里炸）')
scriptPath = Path(tempfile.gettempdir()) / 'mmot_test_update_script.ps1'

# utf-8-sig: PS 5.1 只认 BOM，脚本里有中文注释
scriptPath.write_text(script, encoding='utf-8-sig')

try:
    result = subprocess.run(
        ['PowerShell.exe', '-NoProfile', '-NonInteractive', '-Command',
         f'[void][scriptblock]::Create([IO.File]::ReadAllText('
         f"'{scriptPath}')); 'PARSE_OK'"],
        capture_output=True, text=True, timeout=60)
    out = (result.stdout or '') + (result.stderr or '')
    check('脚本语法能被 PowerShell 解析', 'PARSE_OK' in out, out.strip()[:200])
except FileNotFoundError:
    print('SKIP  这台机器没有 PowerShell.exe')

print('\n6. 端到端：真把脚本跑一遍（假 dest + 假 main.py）')

# 假程序：起来就把自己的 pid 写进 dest，然后赖着不走 —— 这样脚本的
# 「活过 6 秒」判据会成立，等于模拟一次成功的重启。
#
# 注意这里只用真实的 pythonw.exe 跑一个假 main.py，不碰本项目的 app/，
# 也不碰真实的安装目录。
FAKE_MAIN = '''\
import os
import pathlib
import time

pathlib.Path('e2e-alive.txt').write_text(str(os.getpid()), encoding='utf-8')
time.sleep(30)
'''

before = meiDirs()
base = Path(tempfile.mkdtemp(prefix='mmot-e2e-'))
src = base / 'temp'
dest = base / 'dest'
src.mkdir()
dest.mkdir()
(src / 'main.py').write_text(FAKE_MAIN, encoding='utf-8')
(src / 'requirements.txt').write_text('', encoding='utf-8')

alivePid = None


def cleanup():
    if alivePid:
        subprocess.run(['taskkill', '/F', '/PID', str(alivePid)],
                       capture_output=True)


try:
    with mock.patch.object(U, 'LOCAL_PATH', str(base)), \
            mock.patch.object(U, 'appDir', lambda *a, **k: dest), \
            mock.patch.object(U, 'RESTART_CHECK_SECONDS', 2):
        # buildScript 自己会去读 appDir() 与 LOCAL_PATH，所以补丁要包住它
        e2eScript = U.buildScript(999999)          # 这个 pid 不存在 → 不等待

    e2ePath = base / 'update-e2e.ps1'
    e2ePath.write_text(e2eScript, encoding='utf-8-sig')

    started = time.time()
    run = subprocess.run(
        ['PowerShell.exe', '-ExecutionPolicy', 'Bypass', '-NoProfile',
         '-NonInteractive', '-File', str(e2ePath)],
        capture_output=True, text=True, timeout=120)
    spent = time.time() - started

    marker = dest / 'e2e-alive.txt'

    if marker.is_file():
        try:
            alivePid = int(marker.read_text(encoding='utf-8').strip())
        except Exception:
            alivePid = None

    check('覆盖：假程序的 main.py 真被 robocopy 搬过去了',
          (dest / 'main.py').is_file(), run.returncode)
    check('重启：新进程真的起来了（marker 写出来了）', marker.is_file(), spent)
    check('新进程用的是 pythonw（pid 有效且还活着）',
          bool(alivePid) and alive(alivePid), alivePid)

    after = meiDirs()
    leaked = after - before
    check('全过程没有产生任何 %TEMP%\\_MEI 目录（这正是那句报错的来源）',
          not leaked, sorted(leaked))

    check('临时解压目录被清掉了', not src.exists())
    check('脚本自删了', not e2ePath.exists())
    check('没有去启动启动器（dest 里本来就没有那个 exe，也没报错）',
          run.returncode in (0, None), run.returncode)
finally:
    cleanup()
    import shutil

    shutil.rmtree(base, ignore_errors=True)


print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
