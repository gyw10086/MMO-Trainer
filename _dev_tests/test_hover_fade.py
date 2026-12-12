# coding:utf-8
"""悬停渐变回归（场景 05：列表 / 卡片悬停 100ms）

跑法：
    python _dev_tests/test_hover_fade.py

这组用例守三件事：
1. 移入会**渐变**上去，移出会渐变回来（不是瞬变）；
2. 关掉动效时是瞬时到位（不建动画对象）；
3. 样式表里不能又写回 `:hover { background-color }` —— 那会盖在渐变上面，
   变成「先瞬变、再叠一层」，等于动效白做。
"""

import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtCore import QEvent                                 # noqa: E402
from PyQt5.QtWidgets import QApplication, QWidget               # noqa: E402

app = QApplication(sys.argv)

from app.common import motion, theme                            # noqa: E402
from app.common.design_tokens import color                      # noqa: E402
from app.common.qfluentwidgets import setThemeColor             # noqa: E402

theme.applyTheme(theme.Theme.DARK)
setThemeColor(color('accent'), save=False)

FAILED = []


def check(name, ok, detail=''):
    print(('  ok  ' if ok else '  FAIL') + f'  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        FAILED.append(name)


def pump(ms):
    import time

    end = time.time() + ms / 1000.0

    while time.time() < end:
        app.processEvents()
        time.sleep(0.004)


def testGeometry():
    print('\n== 基础 ==')

    from app.components.patch_news import PatchNewsRow

    row = PatchNewsRow({'kind': '英雄', 'title': '阿克尚：E 伤害 8 → 12',
                        'date': '2026-12-09'})
    row.show()
    app.processEvents()

    check('行上挂了 HoverFade', isinstance(row.hover, motion.HoverFade))
    check('初始进度为 0', abs(row.hover._getValue()) < 1e-6, row.hover._getValue())

    row.hover.paint()          # 进度 0 时什么都不画，也不该崩
    check('进度 0 时 paint 不崩', True)

    row.close()


def testFadeInOut():
    print('\n== 移入渐变 / 移出渐变 ==')

    from app.components.patch_news import PatchNewsRow

    motion.setMotionEnabled(True)

    row = PatchNewsRow({'kind': '英雄', 'title': '测试行', 'date': '2026-12-09'})
    row.resize(400, 44)
    # 挪离原点：移出判定要看全局指针位置，离屏平台下指针默认在 (0,0)，
    # 如果行正好摆在 (0,0)，会被误判成「指针还在行内」而不淡出。
    row.move(300, 300)
    row.show()
    app.processEvents()

    app.sendEvent(row, QEvent(QEvent.Enter))
    pump(30)
    mid = row.hover._getValue()
    check('移入 30ms 时在中间态（不是瞬变到 1）', 0.0 < mid < 1.0, round(mid, 3))
    check('移入时开了动画', row.hover.isActive())

    pump(200)
    check('150ms 后到 1.0', abs(row.hover._getValue() - 1.0) < 0.02,
          round(row.hover._getValue(), 3))

    app.sendEvent(row, QEvent(QEvent.Leave))
    pump(30)
    outMid = row.hover._getValue()
    check('移出 30ms 时在中间态', 0.0 < outMid < 1.0, round(outMid, 3))

    pump(220)
    check('移出后回到 0', abs(row.hover._getValue()) < 0.02,
          round(row.hover._getValue(), 3))

    row.close()


def testMotionOff():
    print('\n== 关掉动效时瞬时到位 ==')

    from app.components.patch_news import PatchNewsRow

    motion.setMotionEnabled(False)

    try:
        row = PatchNewsRow({'kind': '装备', 'title': '测试行', 'date': '2026-12-09'})
        row.move(300, 300)
        row.show()
        app.processEvents()

        app.sendEvent(row, QEvent(QEvent.Enter))
        app.processEvents()
        check('移入立刻是 1.0', abs(row.hover._getValue() - 1.0) < 1e-6,
              row.hover._getValue())
        check('没有创建动画对象', not row.hover.isActive())

        app.sendEvent(row, QEvent(QEvent.Leave))
        pump(20)
        check('移出立刻是 0', abs(row.hover._getValue()) < 1e-6,
              row.hover._getValue())

        row.close()
    finally:
        motion.setMotionEnabled(None)


def testQuickItemColour():
    print('\n== 快捷入口用的是 bg2（底色会真的变亮） ==')

    from app.view.overview_interface import _QuickItem

    card = _QuickItem('查战绩', 'CTRL + 4')
    card.show()
    app.processEvents()

    check('挂的是 bg2 而不是半透明 hover',
          card.hover._colorName == 'bg2', card.hover._colorName)
    check('圆角跟卡片一致（12）', card.hover._radius == 12, card.hover._radius)
    value = color('bg2')
    opaque = value.startswith('#') and (len(value) == 7 or (
        len(value) == 9 and value[1:3].upper() == 'FF'))
    check('bg2 两个主题都不透明（透明色叠上去会看不出变化）', opaque, value)

    card.close()


def testStylesheetGuard():
    print("\n== 样式表里不能写回悬停底色 ==")

    qss = {}
    for name in ('components.qss', 'overview_interface.qss'):
        qss[name] = io.open(os.path.join('app', 'resource', 'qss', name),
                            encoding='utf-8').read()

    # 四类列表行：任何一份 qss 里都不能再有它们的 background-color 悬停块
    for selector in ('gameRow', 'careerRow', 'patchRow', 'quickItem',
                     'teammateRow'):
        for name, raw in qss.items():
            marker = f'{selector}="true"]:hover'
            start = raw.find(marker)
            if start < 0:
                continue
            block = raw[start:raw.find('}', start) + 1]
            check(f'{name} 的 {selector} :hover 不再写 background-color',
                  'background-color' not in block,
                  block.replace('\n', ' ')[:70])

    for selector in ('champCell', 'PlayerCard'):
        for name, raw in qss.items():
            marker = f'#{selector}:hover'
            start = raw.find(marker)
            if start < 0:
                continue
            block = raw[start:raw.find('}', start) + 1]
            check(f'{name} 的 {selector} :hover 不再写 background-color',
                  'background-color' not in block,
                  block.replace('\n', ' ')[:70])

    # PlayerCard 的样式是内联在 py 里的，单独查一遍
    card = io.open(os.path.join('app', 'components', 'player_card.py'),
                   encoding='utf-8').read()
    check('PlayerCard 内联样式里没有 :hover 底色',
          'PlayerCard:hover' not in card)
    check('PlayerCard 用的是 bg3 渐变',
          "color_name='bg3'" in card)


def testAllRowsWired():
    print('\n== 几个列表容器都接上了 ==')

    from app.components.career_row import CareerRow
    from app.components.game_row import GameRow
    from app.components.patch_news import PatchNewsRow
    from app.view.dialogs.champions import _ChampionCell
    from app.components.friend_activity import FriendActivityRow, _MiniGame
    from app.components.player_card import PlayerCard
    from app.view.dialogs.teammates import TeammateRow
    from app.view.overview_interface import _QuickItem

    for cls in (CareerRow, GameRow, PatchNewsRow, TeammateRow, PlayerCard,
                FriendActivityRow, _MiniGame, _ChampionCell, _QuickItem):
        signature = getattr(cls.__init__, '__code__', None)
        source = io.open(os.path.join(*cls.__module__.split('.')).replace(
            os.sep, os.sep) + '.py', encoding='utf-8').read()
        check(f'{cls.__name__} 里有 HoverFade', 'HoverFade(' in source,
              cls.__module__)


def main():
    testGeometry()
    testFadeInOut()
    testMotionOff()
    testQuickItemColour()
    testStylesheetGuard()
    testAllRowsWired()

    print()

    if FAILED:
        print('失败 %d 项: %s' % (len(FAILED), FAILED))
        sys.exit(1)

    print('悬停渐变回归全部通过')


main()
