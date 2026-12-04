# coding:utf-8
"""用户数据放哪：绿色版（解压即用）不碰 C 盘

用户问的：「作为打开即用不需要安装的软件，需要跟 c 盘有关联吗」。
以前有三处落 C 盘：

  1. `%APPDATA%\\Seraphine`（config.json / lp_history.json / log / 补丁缓存）
  2. `%TEMP%\\_MEIxxxx`（启动器是 PyInstaller onefile，每次启动解包 ~30MB）
  3. `%TEMP%\\mmo_trainer_update.ps1` + `%APPDATA%\\Seraphine\\temp`（更新临时文件）

现在：
  * `config.LOCAL_PATH` = `<程序目录>\\data\\`（发布版），写不了才退回
    `%APPDATA%\\Seraphine`；源码工作副本（有 .git）仍然用 `%APPDATA%` —— 开发机
    不能往仓库里写用户数据。
  * 启动器改成 onedir（exe + `_internal\\`），不再解包到 `%TEMP%`。
  * 更新脚本写在 `LOCAL_PATH` 里，不再进 `%TEMP%`。

另外锁两件事，都是「做错了会伤到用户」的那种：
  * 第一次切绿色版要把老位置的数据搬过来（否则用户以为配置丢了）；
  * `data/` **绝不能进更新包**，否则一次更新就把用户配置覆盖成默认值。

运行: cd F:\\code\\MMO-Trainer\\source && python _dev_tests/test_portable_data.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-port-')

import app.common.config as C  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def newDir(prefix, withGit=False, withExe=False):
    path = Path(tempfile.mkdtemp(prefix=prefix))

    if withGit:
        (path / '.git').mkdir()

    if withExe:
        (path / 'MMO-Trainer.exe').write_bytes(b'MZ')

    return path


print('1. 源码工作副本：绝不往仓库里写用户数据')
check('当前仓库有 .git（这条断言的前提）', (ROOT / '.git').is_dir())
check('LOCAL_PATH 落在 %APPDATA%\\Seraphine',
      C.LOCAL_PATH.lower().endswith('seraphine'), C.LOCAL_PATH)
check('没有在仓库里建 userdata/', not (ROOT / 'userdata').exists())
check('仓库里那个 data/（数据仓文件）没被动过',
      (ROOT / 'data' / 'update.json').is_file())

# 名字不能撞：data/ 是数据仓（被 git 跟踪），userdata/ 才是用户配置
ignore = (ROOT / '.gitignore').read_text(encoding='utf-8', errors='ignore')
bareData = any(line.strip() == 'data/' for line in ignore.splitlines())
check('.gitignore 只忽略 userdata/，别把数据仓的 data/ 也忽略了',
      'userdata/' in ignore and not bareData)

print('\n2. 发布版（没有 .git）：数据跟着程序走')
program = newDir('mmot-rel-', withExe=True)
legacy = Path(tempfile.mkdtemp(prefix='mmot-leg-'))
got = C._localPath(program=str(program), legacy=str(legacy))

check('落在 <程序目录>\\userdata', got == str(program / 'userdata'), got)
check('目录真的建出来了', (program / 'userdata').is_dir())
check('一个字节都没往 C 盘（legacy）写',
      not any(legacy.iterdir()) if legacy.is_dir() else True,
      sorted(p.name for p in legacy.iterdir()))

print('\n3. 程序目录写不了 → 退回 %APPDATA%')
blocked = newDir('mmot-ro-', withExe=True)
# 用一个同名文件把 data 这个位置占住，makedirs 必定失败 —— 等价于只读目录
(blocked / 'userdata').write_text('not a dir', encoding='utf-8')
legacy2 = Path(tempfile.mkdtemp(prefix='mmot-leg2-'))
got = C._localPath(program=str(blocked), legacy=str(legacy2))

check('退回 legacy 路径', got == str(legacy2), got)

print('\n4. 第一次切绿色版：老数据要搬过来')
program = newDir('mmot-mig-', withExe=True)
legacy = newDir('mmot-old-')
(legacy / 'config.json').write_text('{"themeMode": "dark"}', encoding='utf-8')
(legacy / 'lp_history.json').write_text('{"entries": {"1": {}}}', encoding='utf-8')
(legacy / 'AramBuff.json').write_text('{}', encoding='utf-8')
(legacy / 'log').mkdir()
(legacy / 'log' / 'Seraphine.log').write_text('x', encoding='utf-8')
(legacy / 'temp').mkdir()
(legacy / 'temp' / 'update.zip').write_bytes(b'PK')
(legacy / 'update.zip').write_bytes(b'PK-old')

got = C._localPath(program=str(program), legacy=str(legacy))
data = program / 'userdata'

check('配置搬过来了', (data / 'config.json').is_file())
check('内容没变',
      (data / 'config.json').read_text(encoding='utf-8') == '{"themeMode": "dark"}')
check('胜点档案搬过来了', (data / 'lp_history.json').is_file())
check('英雄别名一类的也搬', (data / 'AramBuff.json').is_file())
check('log/ 不搬（日志没必要跟过来）', not (data / 'log').exists())
check('temp/ 不搬（下载缓存）', not (data / 'temp').exists())
check('update.zip 这种临时文件也不搬', not (data / 'update.zip').exists())

print('\n5. 已经有 data\\config.json 就不覆盖（别把在用的配置冲掉）')
program = newDir('mmot-exist-', withExe=True)
legacy = newDir('mmot-old2-')
(legacy / 'config.json').write_text('OLD', encoding='utf-8')
(program / 'userdata').mkdir()
(program / 'userdata' / 'config.json').write_text('NEW', encoding='utf-8')

C._localPath(program=str(program), legacy=str(legacy))
check('保留程序目录里那份',
      (program / 'userdata' / 'config.json').read_text(encoding='utf-8') == 'NEW')

print('\n6. 老位置不存在时不出错（全新用户）')
program = newDir('mmot-new-', withExe=True)
got = C._localPath(program=str(program),
                   legacy=str(Path(tempfile.gettempdir()) / 'mmot-nothing-here'))

check('照样给 userdata 目录', got == str(program / 'userdata'), got)

print('\n7. 胜点档案跟着 LOCAL_PATH 走（别一个在程序目录、一个还在 C 盘）')
from app.lol import lp_tracker as LP  # noqa: E402

check('lp_tracker.defaultPath 和配置同一个目录',
      LP.defaultPath() == os.path.join(C.LOCAL_PATH, 'lp_history.json'),
      LP.defaultPath())
_savedLocal = C.LOCAL_PATH

try:
    C.LOCAL_PATH = ''
    check('LOCAL_PATH 为空时给 None（等于不落盘）', LP.defaultPath() is None,
          LP.defaultPath())
finally:
    C.LOCAL_PATH = _savedLocal          # 别把这个模块属性改坏了，下面还要用

print('\n8. 日志也进 userdata（别一半在 userdata、一半在程序根，用户得找两处）')
from unittest import mock  # noqa: E402

from app.common import logger as L  # noqa: E402

check('源码运行：PORTABLE 为假（日志用当前目录/log）', L.PORTABLE is False, L.PORTABLE)
check('源码运行：日志落在 当前目录/log',
      L.Logger._resolve_log_dir() == os.path.join(os.getcwd(), 'log'),
      L.Logger._resolve_log_dir())

with mock.patch.object(L, 'PORTABLE', True):
    check('绿色版：日志落在 LOCAL_PATH\\log',
          L.Logger._resolve_log_dir() == os.path.join(C.LOCAL_PATH, 'log'),
          L.Logger._resolve_log_dir())

print('\n9. data/ 绝不能进更新包（否则一次更新冲掉用户配置）')
release = ROOT.parent / 'release'

if (release / 'pack_release.py').is_file():
    sys.path.insert(0, str(release))

    try:
        import pack_release as P

        # 造一个「程序目录里既有程序文件又有 data/」的假项目
        fake = newDir('mmot-pack-')
        (fake / 'app').mkdir()
        (fake / 'app' / 'x.py').write_text('', encoding='utf-8')
        (fake / 'main.py').write_text('', encoding='utf-8')
        (fake / 'data').mkdir()
        (fake / 'data' / 'update.json').write_text('{}', encoding='utf-8')
        (fake / 'userdata').mkdir()
        (fake / 'userdata' / 'config.json').write_text('SECRET', encoding='utf-8')

        files = [f.as_posix() for f in P.collect(fake, True)]

        check('app/ 进包了', any(f.startswith('app/') for f in files), files[:3])
        check('data/ 没进包', not any(f.startswith('data/') for f in files), files)
        check('userdata/ 没进包（一次更新就会冲掉用户配置）',
              not any(f.startswith('userdata/') for f in files), files)
        check('config.json 没漏进去',
              not any('config.json' in f for f in files), files)
    finally:
        try:
            sys.path.remove(str(release))
        except ValueError:
            pass
else:
    print('SKIP  没有同级 release/ 目录')

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
