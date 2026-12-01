# coding:utf-8
"""切页签时闪的白框（标题栏写着 pythonw）

用户原话：「我切换全部 单双 灵活这些会出现一个白色的弹窗然后瞬间消失，
会影响用户体验」，并补充「弹窗名字好像显示了 pythonw」。

## 白框是什么

不是真的弹窗，是**变成顶层窗口的普通控件**。Windows 给没有 parent 的
QWidget 补一个系统标题栏，标题取进程名 —— 所以写着 pythonw。

## 为什么会出现

`__clear()` 原来用 `widget.setParent(None)` 摘控件。断掉父级 = 控件变成
顶层窗口。多数时候没事（`setParent` 会顺手 hide 掉），但有一类控件会漏：

1. `Pager.setTotal()` 无条件 `pageChanged.emit(0)`，同一次数据更新里会
   **重入渲染两遍**（`updateInfo` → `__updateChampions` → `setTotal` →
   emit → `__renderXxx`，外层再 `__renderXxx` 一次）；
2. 第一遍刚 `addWidget` 的控件，`WA_WState_Visible` 已经置上，但布局还没
   activate，`isVisible()` 返回 False；
3. 第二遍清它时 `hide()` 一看 `isVisible()` 已经是 False 就直接返回
   （`QWidget::setVisible` 的早退），标志没清掉；
4. `setParent(None)` 之后没有 parent 了，`isVisible()` 退化成
   `WA_WState_Visible && true` —— 它以顶层窗口身份冒出来，闪一下。

修法：销毁前把控件挪进一个永不显示的垃圾桶容器（`layout_util.py`），
让它始终是「有 parent 的子控件」。

运行: python _dev_tests/test_clear_layout_no_ghost.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest import mock  # noqa: E402

from PyQt5.QtCore import QCoreApplication, QEvent, QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

app = QApplication(sys.argv)

from app.common import skin  # noqa: E402
from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)
skin.install()
skin.applyGlobal(app)

from app.components.layout_util import (clearLayout, discardWidget,  # noqa: E402
                                        trashWidget)
from app.view import overview_interface as OV  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

_failures = []
_views = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(view):
    _views.append(view)
    return view


def drain():
    """把 DeferredDelete 队列排空

    `processEvents()` 不处理它（见项目记忆里的坑），不排空的话上一轮
    待销毁的控件会一直挂在那儿，把下一轮的统计搅乱。
    """
    for _ in range(4):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()


def ghosts():
    """当前所有「可见的、非主窗口」的顶层控件 —— 就是用户看到的白框"""
    result = []

    for widget in app.topLevelWidgets():
        if not widget.isVisible():
            continue

        name = widget.objectName()

        if name in ('overviewInterface', '__discardBin__'):
            continue

        result.append((type(widget).__name__, name,
                       widget.width(), widget.height()))

    return result


class QuietPatchLoader(QThread):
    """公告线程替身：测试里不联网、不开真线程"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


FAKE_NOTES = {'version': '26.23', 'date': '2026-11-18', 'url': '',
              'fetchedAt': 0, 'stale': False, 'items': []}


def parsedGame(queueId, index, championId=103, championName='九尾妖狐'):
    return {
        'gameId': 1000 + index, 'queueId': queueId, 'win': True, 'remake': False,
        'kills': 5, 'deaths': 2, 'assists': 7, 'damage': 20000, 'score': 6.0,
        'championId': championId, 'championName': championName,
        'championIcon': '', 'position': 'MIDDLE', 'name': '单双排',
        'map': '召唤师峡谷', 'duration': '30:00', 'durationSec': 1800,
        'time': '11-28 20:00', 'shortTime': '20:00', 'timeStamp': 1700000000000,
        'spell1Icon': '', 'spell2Icon': '', 'itemIcons': [], 'runeIcon': '',
        'champLevel': 18, 'cs': 200, 'gold': 12000,
    }


ALL_GAMES = ([parsedGame(2400, i, 200, '海兽祭司') for i in range(6)]
             + [parsedGame(420, i + 10) for i in range(4)])


def buildView():
    with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
            mock.patch.object(OV, 'readCache', return_value=dict(FAKE_NOTES)):
        view = OverviewInterface()
        view.resize(1280, 860)
        view.show()
        app.processEvents()

    return keep(view)


def feed(view):
    with mock.patch('app.common.favorites.load', return_value=[]):
        view.updateInfo({
            'name': '测试', 'tagLine': '0001', 'puuid': 'PUUID-A',
            'games': {'games': ALL_GAMES},
            'champions': [{'championId': 200, 'name': '海兽祭司', 'icon': '',
                           'wins': 5, 'losses': 1, 'total': 6}],
            'rankTable': [],
        })

    app.processEvents()


# ---------------------------------------------------------------- 1. 基础
def testDiscardWidget():
    """`discardWidget` 之后控件不该再是顶层窗口"""
    parent = keep(QWidget())
    parent.resize(400, 300)
    parent.show()
    app.processEvents()

    layout = QVBoxLayout(parent)
    child = QWidget()
    layout.addWidget(child)
    app.processEvents()

    before = child.isWindow()
    discardWidget(child)

    check('摘掉前是普通子控件', before is False)
    check('摘掉后不是窗口', child.isWindow() is False, child.isWindow())
    check('摘掉后不可见', child.isVisible() is False, child.isVisible())
    check('摘掉后有 parent（垃圾桶）',
          child.parent() is trashWidget(),
          type(child.parent()).__name__)

    parent.close()
    drain()


def testDiscardNone():
    """传 None 不能崩（调用方常直接拿 item.widget() 的结果喂进来）"""
    try:
        discardWidget(None)
        ok = True
    except Exception as e:  # noqa: BLE001
        ok = False
        print('   异常:', e)

    check('discardWidget(None) 不抛', ok)


def testClearLayoutRecursive():
    """嵌套布局里的控件也要被清掉，不能只清最外层"""
    parent = keep(QWidget())
    parent.resize(400, 300)
    parent.show()
    app.processEvents()

    outer = QVBoxLayout(parent)
    inner = QVBoxLayout()
    outer.addLayout(inner)

    leaves = [QWidget() for _ in range(3)]

    for leaf in leaves:
        inner.addWidget(leaf)

    app.processEvents()

    clearLayout(outer)

    check('外层布局被清空', outer.count() == 0, outer.count())
    check('内层布局被清空', inner.count() == 0, inner.count())
    check('三个叶子控件都不再可见',
          all(not leaf.isVisible() for leaf in leaves),
          [leaf.isVisible() for leaf in leaves])
    check('三个叶子控件都不是窗口',
          all(not leaf.isWindow() for leaf in leaves),
          [leaf.isWindow() for leaf in leaves])

    parent.close()
    drain()


# ---------------------------------------------------------------- 2. 真实场景
def testOverviewNoGhost():
    """总览页喂一次数据（会触发 setTotal 重入渲染）后不能留白框"""
    drain()
    view = buildView()
    feed(view)

    left = ghosts()
    check('喂数据后没有可见的顶层白框', not left, left)

    # 切几个页签：用户就是在这一步看到白框的
    seg = view.__dict__.get('_OverviewInterface__modeSegment')

    for index in (1, 2, 3, 0):
        seg.changed.emit(index)
        app.processEvents()

    after = ghosts()
    check('连切页签后也没有白框', not after, after)

    view.close()
    drain()


def testOverviewOldWayLeaks():
    """有牙：把 `__clear` 换回旧写法（setParent(None)），白框必须复现

    没有这一条，上面那个断言绿了也不能说明测试抓得住 bug ——
    可能只是这个场景压根不会触发。
    """
    drain()

    def oldClear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()

            if widget:
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout():
                oldClear(self, item.layout())

    patched = OV.OverviewInterface._OverviewInterface__clear
    OV.OverviewInterface._OverviewInterface__clear = oldClear

    try:
        view = buildView()
        feed(view)
        leaked = ghosts()
    finally:
        OV.OverviewInterface._OverviewInterface__clear = patched
        view.close()
        drain()

    check('旧写法确实会漏出白框（证明本用例有牙）',
          bool(leaked), ['%s %s %dx%d' % item for item in leaked])

    sizes = {(width, height) for _, _, width, height in leaked}
    check('漏出来的尺寸是控件的 sizeHint，不是真实布局尺寸（说明没进过布局）',
          all(width < 800 for _, _, width, _ in leaked), sizes)


def testOtherViewsImport():
    """改了 5 个页面的清空逻辑，别处也得能正常导入"""
    from app.view import (career_interface, game_info_interface,  # noqa: F401
                          opgg_build_interface, opgg_window)

    check('career_interface 导入正常', hasattr(career_interface, 'CareerInterface'))
    check('game_info_interface 导入正常',
          hasattr(game_info_interface, 'GameInfoInterface'))
    check('opgg_build_interface 导入正常',
          hasattr(opgg_build_interface, 'BuildInterface'))
    check('opgg_window 导入正常', hasattr(opgg_window, 'OpggWindow'))


def main():
    print('=== 1. 基础 ===')
    testDiscardWidget()
    testDiscardNone()
    testClearLayoutRecursive()

    print('\n=== 2. 总览页真实场景 ===')
    testOverviewNoGhost()
    testOverviewOldWayLeaks()
    testOtherViewsImport()

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项:')
        for name in _failures:
            print('   -', name)
        return 1

    print('ALL PASS')
    return 0


if __name__ == '__main__':
    code = main()

    for widget in _views:
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:
            pass

    drain()
    sys.exit(code)
