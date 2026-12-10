# coding: utf-8
"""设置页「立即检查」的状态回归

背景：检查更新要连两个源（各 8~12 秒超时），旧实现只弹一个 3 秒就消失的
InfoBar，3 秒后还把按钮重新点亮 —— 用户看到的是「点了没反应 / 点第二次
更没反应」。现在改成按钮文字 + 转圈 + 副标题一起变，主窗口检查收尾
（成功/失败/发现新版）才恢复。

覆盖：
  - 点击后按钮变「检查中…」、禁用、转圈出现、watchdog 启动
  - 检查没结束前重复触发：不会再发一次请求，也不会静默
  - 主窗口发 checkUpdateFinished：状态恢复，按钮可再点
  - 主窗口拒收（上一次还在跑）：不把按钮卡在「检查中」
  - 超时兜底：网络卡死时状态自己收回
  - MainWindow.requestCheckUpdate 的返回值与收尾信号（正常/异常/并发）

运行: python _dev_tests/test_update_check_state.py
"""
import os
import sys
import tempfile
import threading
import time

# 必须在 import app.* 之前隔离 APPDATA（配置、缓存都不碰真实用户目录）
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmo_update_state_')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5.QtCore import QCoreApplication, QEvent, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import setTheme, setThemeColor, Theme  # noqa: E402
setTheme(Theme.DARK, save=False)
setThemeColor('#E3B23C', save=False)

from app.common import skin  # noqa: E402
skin.install()
skin.applyGlobal(app)

from app.view.setting_interface import SettingInterface  # noqa: E402
from app.view.main_window import MainWindow  # noqa: E402

passed = failed = 0


def check(name, ok, detail=None):
    global passed, failed

    if ok:
        passed += 1
        print(f'  ok   {name}')
    else:
        failed += 1
        print(f'  FAIL {name}  {detail}')


def settle():
    for _ in range(3):
        app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


# ---------------------------------------------------------------- 页面状态机
class Host(QWidget):
    """最小主窗口替身：只需要收尾信号 + 检查入口"""

    checkUpdateFinished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.calls = 0
        self.answer = True

    def requestCheckUpdate(self):
        self.calls += 1
        return self.answer


def testPageState():
    print('设置页状态机')

    host = Host()
    page = SettingInterface(host)
    page.resize(1100, 800)
    host.show()
    page.show()
    settle()
    page._SettingInterface__switchGroup(4)
    settle()

    card = page.updateCheckCard
    button = card.button
    ringHost = page._SettingInterface__updateRingHost
    watchdog = page._SettingInterface__updateWatchdog
    idleText = button.text()
    idleContent = card.contentLabel.text()

    check('初始按钮可点', button.isEnabled(), button.isEnabled())
    check('初始没有转圈', ringHost.isHidden(), ringHost.isHidden())
    check('初始没有计时器', not watchdog.isActive(), watchdog.isActive())

    # 1) 点击 -> 进入检查中
    button.click()
    settle()

    check('点击后请求发出一次', host.calls == 1, host.calls)
    check('按钮文案变成检查中', button.text() == '检查中…', button.text())
    check('按钮被禁用', not button.isEnabled(), button.isEnabled())
    check('转圈出现', not ringHost.isHidden(), ringHost.isHidden())
    check('副标题说明正在做什么',
          'GitHub' in card.contentLabel.text(), card.contentLabel.text())
    check('超时兜底已启动', watchdog.isActive(), watchdog.isActive())

    # 2) 检查没结束前再触发：不能重复发请求
    page._SettingInterface__onCheckUpdateOnline()
    settle()
    check('重复点击不再发请求', host.calls == 1, host.calls)
    check('重复点击仍在检查态', button.text() == '检查中…', button.text())

    # 3) 主窗口收尾 -> 恢复
    host.checkUpdateFinished.emit()
    settle()

    check('收尾后按钮文案恢复', button.text() == idleText, button.text())
    check('收尾后按钮可点', button.isEnabled(), button.isEnabled())
    check('收尾后转圈收起', ringHost.isHidden(), ringHost.isHidden())
    check('收尾后副标题恢复',
          card.contentLabel.text() == idleContent, card.contentLabel.text())
    check('收尾后计时器停止', not watchdog.isActive(), watchdog.isActive())

    # 4) 主窗口说「上一次还在跑」：不能把按钮卡住
    host.answer = False
    button.click()
    settle()

    check('拒收时也算点过', host.calls == 2, host.calls)
    check('拒收后按钮不卡检查中', button.text() == idleText, button.text())
    check('拒收后按钮仍可点', button.isEnabled(), button.isEnabled())
    check('拒收后没有转圈', ringHost.isHidden(), ringHost.isHidden())
    check('拒收后计时器没留下', not watchdog.isActive(), watchdog.isActive())

    # 5) 超时兜底
    host.answer = True
    button.click()
    settle()
    check('超时前是检查态', button.text() == '检查中…', button.text())

    watchdog.timeout.emit()
    settle()

    check('超时后按钮恢复', button.text() == idleText, button.text())
    check('超时后按钮可点', button.isEnabled(), button.isEnabled())
    check('超时后转圈收起', ringHost.isHidden(), ringHost.isHidden())

    # 6) 按钮内边距：100px 宽时四个汉字必须放得下（旧样式只剩 26px）
    check('按钮自带收窄后的内边距',
          'padding-left: 12px' in button.styleSheet(), button.styleSheet())
    check('按钮最小宽度小于实际宽度',
          button.minimumSizeHint().width() <= button.width(),
          (button.minimumSizeHint().width(), button.width()))

    page.deleteLater()
    host.deleteLater()
    settle()


# ---------------------------------------------------------------- 主窗口入口
class FakeSignal:
    def __init__(self):
        self.count = 0
        self.onEmit = None

    def emit(self, *args):
        self.count += 1

        if self.onEmit is not None:
            self.onEmit()


def makeHost(behaviour):
    host = type('Host', (), {})()
    host._checkingUpdate = False
    host.checkUpdateFinished = FakeSignal()
    host.checkUpdateFailed = FakeSignal()
    host.runs = 0
    host.checkUpdate = lambda force=False: behaviour(host)
    return host


def waitUntil(predicate, timeout=5.0):
    end = time.time() + timeout

    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.02)

    return predicate()


def testRequestContract():
    print('主窗口 requestCheckUpdate')

    # 正常收尾
    host = makeHost(lambda h: None)
    done = threading.Event()
    host.checkUpdateFinished.onEmit = done.set

    check('受理返回 True', MainWindow.requestCheckUpdate(host) is True)
    check('检查线程跑到了', waitUntil(lambda: done.is_set(), 3))
    check('成功只发收尾、不发失败',
          host.checkUpdateFinished.count == 1 and host.checkUpdateFailed.count == 0,
          (host.checkUpdateFinished.count, host.checkUpdateFailed.count))
    check('收尾后解除占用', host._checkingUpdate is False, host._checkingUpdate)

    # 检查本身抛异常：失败 + 收尾都要发，否则按钮停在检查中
    def boom(h):
        h.runs += 1
        raise RuntimeError('boom')

    host = makeHost(boom)
    done = threading.Event()
    host.checkUpdateFinished.onEmit = done.set

    MainWindow.requestCheckUpdate(host)
    check('异常也有收尾', waitUntil(lambda: done.is_set(), 3))
    check('异常发失败信号', host.checkUpdateFailed.count == 1, host.checkUpdateFailed.count)
    check('异常后解除占用', host._checkingUpdate is False, host._checkingUpdate)

    # 并发：第二次直接拒收，且不会重跑
    gate = threading.Event()

    def slow(h):
        h.runs += 1
        gate.wait(3)

    host = makeHost(slow)
    done = threading.Event()
    host.checkUpdateFinished.onEmit = done.set

    first = MainWindow.requestCheckUpdate(host)
    second = MainWindow.requestCheckUpdate(host)
    check('第一次受理', first is True, first)
    check('第二次拒收', second is False, second)
    check('检查只跑一次', host.runs == 1, host.runs)

    gate.set()
    check('慢检查也能收尾', waitUntil(lambda: done.is_set(), 3))
    check('收尾后可以再点', MainWindow.requestCheckUpdate(host) is True)

    # 收尾第二次留下的线程
    waitUntil(lambda: not host._checkingUpdate, 3)


def main():
    testPageState()
    testRequestContract()

    print(f'\n{passed} passed, {failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
