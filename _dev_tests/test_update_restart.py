# coding:utf-8
"""更新后重启这一段脚本（离线）

用户拖 zip 更新时报过：`Failed to load Python DLL
'C:\\Users\\...\\Temp\\_MEI000008a42\\python311.dll'`。

更新本身是成功的（文件已经是新版本），挂在**重启**那一下：`MMO-Trainer.exe`
是 PyInstaller onefile，启动时要把 python311.dll 解包到 %TEMP%；而它刚被
robocopy 覆盖、杀软正在扫这个 8MB 的文件，解包被打断就是那句
「找不到指定的模块」。旧脚本 `Start-Process` 一发了事，没等也没兜底。

现在脚本做三件事（本文件锁这三件事）：
  1. 覆盖完成后先等 `RESTART_DELAY_MS` 再启动（别跟杀软抢）
  2. 启动后等 `RESTART_CHECK_SECONDS`，看的是 **pythonw main.py** 在不在
     （启动器 2.5 秒后就把进程交了，看 exe 会把成功判成失败 → 开出第二个实例）
  3. 没起来就退回 `pythonw main.py`，用的是**刚刚还在跑的那个解释器**
     （不经过解包），而不是猜 PATH 上的 pythonw.exe

另外用 PowerShell 真解析一遍：模板里有大量 `{{ }}` 转义，少一个就整段跑不了，
而这种错只有等用户更新完才会暴露。

运行: cd F:\\code\\MMO-Trainer\\source && python _dev_tests/test_update_restart.py
"""
import os
import subprocess
import sys
import tempfile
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


print('1. 渲染出来的脚本')
script = U.buildScript(4321)

placeholders = [t for t in ('{pid}', '{src}', '{dest}', '{exe}', '{pythonw}',
                            '{delay}', '{check}') if t in script]
check('没有漏渲染的占位符', not placeholders, placeholders)
check('带上了要等的 pid', '4321' in script)
check('目标目录是程序根', str(U.appDir()) in script)
check('启动前有延迟', f'Start-Sleep -Milliseconds {U.RESTART_DELAY_MS}' in script,
      U.RESTART_DELAY_MS)
check('启动后有观察窗口',
      f'Start-Sleep -Seconds {U.RESTART_CHECK_SECONDS}' in script,
      U.RESTART_CHECK_SECONDS)
check('先等旧进程退出再覆盖',
      script.index('while (Get-Process -Id $targetPid') < script.index('robocopy'))

print('\n2. 起来没起来的判定：看 pythonw，不看 exe')
check('查的是 pythonw 进程里带 main.py 的那个',
      "Name='pythonw.exe'" in script and "*main.py*" in script)
check('没有把 exe 进程当成功判据',
      'Get-Process -Name "MMO-Trainer"' not in script)

print('\n3. 没起来时的兜底')
check('兜底直接跑 main.py（不再解包）',
      '-ArgumentList "main.py"' in script)
check('兜底用的是绝对路径的解释器，不靠 PATH 猜',
      '$pyw = "' in script and 'if (-not (Test-Path $pyw)) { $pyw = "pythonw.exe" }'
      not in script)
check('pythonw 路径确实渲染进脚本了',
      (U.pythonwPath() or 'N/A') in script,
      U.pythonwPath())

print('\n4. pythonwPath() 的取值')
real = U.pythonwPath()
check('当前环境能定位到 pythonw.exe（测试机上必须能）',
      real.endswith('pythonw.exe') and Path(real).is_file(), real)

with mock.patch.object(U.sys, 'executable', r'C:\nowhere\pythonw.exe'):
    check('本身就是 pythonw 时原样返回',
          U.pythonwPath() == r'C:\nowhere\pythonw.exe', U.pythonwPath())

with mock.patch.object(U.sys, 'executable', r'C:\nowhere\python.exe'):
    check('旁边没有 pythonw 时给空串（调用方跳过兜底）',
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
    print('SKIP 这台机器没有 PowerShell.exe')

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
