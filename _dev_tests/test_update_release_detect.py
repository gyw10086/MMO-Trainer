# coding:utf-8
"""更新弹窗的「能不能自己覆盖自己」判定

用户报的现象：弹窗底部挂着「只有发布版支持自动更新」、「更新并重启」是灰的，
而他跑的就是发布版（`release/dist/MMO-Trainer-2.2.56`，由 `MMO-Trainer.exe`
启动器拉起 `pythonw.exe main.py`）。

根因：原判定是 `os.path.exists(os.path.basename(sys.executable))` —— 等价于
「**当前工作目录**里有没有 `pythonw.exe`」。而发布包**只带启动器、不打包
pythonw.exe**（启动器用系统/Anaconda 的 pythonw 跑 main.py），所以每个正常
安装都被判成源码运行，按钮永久置灰。

现在判据收进 `app.common.update.isReleaseBuild(directory)`：看**程序目录**
里有没有启动器 / 随包的 pythonw.exe，并且排除 git 工作副本（源码根上同样
躺着打包产物 MMO-Trainer.exe，不排除的话开发机点更新会把自己的 app/ 覆盖掉）。

覆盖：
  - 真实安装目录形状（启动器 + app/ + main.py + launcher.json，无 pythonw、
    无 .git）-> True；同一目录用旧判据必须为 False（复现原 Bug）
  - 启动器 + .git（源码工作副本，真的存在这种目录）-> False
  - 空目录 / 只有 .git / 只有 pythonw.exe
  - 真项目根（有 .git 又有 MMO-Trainer.exe）-> False
  - 弹窗与 update 模块查的是**同一个函数对象**，不许各判一套
  - 走 appDir() 的默认分支：造一个假的程序根，不传 directory 也能判对

运行: cd F:\code\MMO-Trainer\source && python _dev_tests/test_update_release_detect.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

# 必须在 import app 之前重定向，否则 qconfig 会去读写用户 %APPDATA%\Seraphine
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-urd-')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from app.common import update as U  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def makeDir(files):
    """造一个临时目录，files 里的名字建空文件（'.git' 建目录）"""
    root = Path(tempfile.mkdtemp(prefix='mmot-appdir-'))

    for name in files:
        target = root / name

        if name == '.git':
            target.mkdir()
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'')

    return root


print('1. 真实安装目录：必须认成发布版（原 Bug 就在这里）')
install = makeDir([U.EXE_NAME, 'main.py', 'launcher.json',
                   'app/common/config.py'])

check('发布版目录 -> True', U.isReleaseBuild(install) is True,
      U.isReleaseBuild(install))
check('同一目录里确实没有 pythonw.exe',
      not (install / 'pythonw.exe').exists())

# 旧判据原样复刻：当前目录里有没有 basename(sys.executable)
oldGuess = os.path.exists(os.path.basename(sys.executable))
check('旧判据在同一目录下为 False（复现「按钮永久置灰」）',
      oldGuess is False, oldGuess)

print('\n2. 源码工作副本：有 .git 就不许自更新')
sourceLike = makeDir([U.EXE_NAME, '.git', 'main.py', 'app/common/config.py'])

check('启动器 + .git -> False', U.isReleaseBuild(sourceLike) is False,
      U.isReleaseBuild(sourceLike))
check('真项目根（有 .git、也有打包产物 exe）-> False',
      U.isReleaseBuild(ROOT) is False, U.isReleaseBuild(ROOT))
check('真项目根里确实存在打包产物，所以才必须靠 .git 排除',
      (ROOT / U.EXE_NAME).is_file())

print('\n3. 其它形状')
check('空目录 -> False', U.isReleaseBuild(makeDir([])) is False)
check('只有 .git -> False', U.isReleaseBuild(makeDir(['.git'])) is False)
check('只有随包 pythonw.exe -> True（老式纯源码包）',
      U.isReleaseBuild(makeDir(['pythonw.exe', 'main.py'])) is True)
check('只有 main.py（既无启动器也无 pythonw）-> False',
      U.isReleaseBuild(makeDir(['main.py'])) is False)

print('\n4. 默认参数走 appDir()')
fakeRoot = makeDir([U.EXE_NAME, 'main.py'])
original = U.appDir
U.appDir = lambda: fakeRoot

try:
    check('不传 directory 时按 appDir() 判断（假根 -> True）',
          U.isReleaseBuild() is True, U.isReleaseBuild())
    U.appDir = lambda: sourceLike
    check('不传 directory 时按 appDir() 判断（带 .git -> False）',
          U.isReleaseBuild() is False, U.isReleaseBuild())
finally:
    U.appDir = original

check('还原后 appDir() 仍指向项目根', U.appDir() == ROOT, U.appDir())

print('\n5. 弹窗用的是同一份判据（不许各判一套）')
from app.components import message_box as MB  # noqa: E402

check('message_box.isReleaseBuild is update.isReleaseBuild',
      MB.isReleaseBuild is U.isReleaseBuild)
check('message_box 里不再残留旧的 basename(sys.executable) 判定',
      'basename(sys.executable)' not in Path(MB.__file__).read_text(encoding='utf-8'))

print('\n6. 弹窗实际效果（离屏造一个真的 UpdateMessageBox）')
from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

# MessageBoxBase 会按 parent 的尺寸算遮罩，没有 parent 直接 AttributeError
host = QWidget()
host.resize(1280, 860)

INFO = {
    'tag_name': 'v9.9.9',
    'body': '## 测试\n- 一条',
    'html_url': 'https://github.com/gyw10086/MMO-Trainer',
    'assets': [],
    'forbidden': False,
}


def buildBox():
    return MB.UpdateMessageBox(dict(INFO), parent=host)


def labelsAndButton(box):
    return box.infoLabel.text(), box.infoLabel.isVisibleTo(box),         box.myYesButton.isEnabled()


U_appDir = U.appDir
U.appDir = lambda: install

try:
    box = buildBox()
    text, visible, enabled = labelsAndButton(box)
    check('发布版（安装目录形状）下不显示提示', visible is False, visible)
    check('发布版下「更新并重启」可用', enabled is True, enabled)
    box.deleteLater()
    app.processEvents()
finally:
    U.appDir = U_appDir

U.appDir = lambda: sourceLike

try:
    box = buildBox()
    text, visible, enabled = labelsAndButton(box)
    check('源码运行下提示可见', visible is True, visible)
    check('源码运行下文案不再自相矛盾（不再说「只有发布版支持」）',
          '源码运行' in text and '只有发布版' not in text, text)
    check('源码运行下「更新并重启」置灰', enabled is False, enabled)
    box.deleteLater()

    # deleteLater 的东西要真跑完再退出解释器：留着挂起的删除事件，
    # Qt 在 teardown 时会偶发段错误（本文件跑出过一次 rc=139）
    app.processEvents()
finally:
    U.appDir = U_appDir

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
