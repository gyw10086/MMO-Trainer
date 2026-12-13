# coding:utf-8
"""赛后复盘一级页的回归：团战窗口、序列定义、入口接线

不建窗口（窗口在 `_dev_tests/test_review_load.py` 里覆盖），这里只钉
「数据判定」和「接线有没有漏」，跑得飞快。

运行: python _dev_tests/test_review_page.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

# 有一项要真的造 QWidget（详情弹窗找宿主窗口），先备好 QApplication
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication   # noqa: E402

_APP = QApplication.instance() or QApplication(sys.argv)

PASSED = 0
FAILED = []


def check(label, ok, detail=''):
    global PASSED

    if ok:
        PASSED += 1
        print(f'  ok    {label}')
    else:
        FAILED.append(f'{label} {detail}')
        print(f'  FAIL  {label} {detail}')


def testFightBands():
    print('[1] 团战窗口')
    from app.lol.review import fightBands

    # 均匀分布（每分钟 1 个人头，也就是每 2 分钟 2 个）：一波都不该亮
    even = [{'minute': minute} for minute in range(0, 30)]
    check('均匀分布不误报', fightBands(even) == [], fightBands(even))

    # 15 分钟一口气 6 个人头：只有那一窗过线
    mixed = [{'minute': minute} for minute in range(0, 30)] + \
            [{'minute': 15} for _ in range(5)]
    bands = fightBands(mixed)
    check('爆发窗被挑出来', any(band['minute'] == 14 for band in bands), bands)
    check('窗口数有上限', len(bands) <= 6, len(bands))

    # 一场屠杀：到处都在打，最多给 6 波，不能铺满整条轴
    bloody = [{'minute': minute} for minute in range(0, 30) for _ in range(5)]
    check('大屠杀也只留 6 波', len(fightBands(bloody)) <= 6,
          len(fightBands(bloody)))

    check('空输入不炸', fightBands([]) == [])


def testSeries():
    print('[2] 序列定义')
    from app.components.review_chart import SERIES

    keys = [key for key, _ in SERIES]
    check('三序列齐全', keys == ['diff', 'gold', 'xp'], keys)


def testEntryPoints():
    print('[3] 入口接线')
    import io

    main = io.open(os.path.join(ROOT, 'app', 'view', 'main_window.py'),
                   encoding='utf-8').read()
    check('主窗口注册了复盘页', 'ReviewInterface(self)' in main)
    check('导航项带图标', 'Icon.TROPHY' in main)
    check('有 showReview 入口', 'def showReview' in main)
    check('首连才抢焦点', '__connectSwitched' in main)

    career = io.open(os.path.join(ROOT, 'app', 'view', 'career_interface.py'),
                     encoding='utf-8').read()
    check('生涯右键走一级页', '__openReviewPage' in career)

    row = io.open(os.path.join(ROOT, 'app', 'components', 'career_row.py'),
                  encoding='utf-8').read()
    check('生涯行有复盘信号', 'reviewRequested' in row)
    check('悬停才显示按钮', 'self.__review.hide()' in row)

    page = io.open(os.path.join(ROOT, 'app', 'view', 'review_interface.py'),
                   encoding='utf-8').read()
    check('页面用 SGP 同源的解析', 'parseGameRows' in page)
    check('连接器没起来时不硬问', "getattr(connector, 'session', None)" in page)
    check('登录后主动推 puuid', 'def setSelfSummoner' in page)

    check('详情弹窗不再开旧浮层', 'ReviewDialog' not in page
          and 'ReviewDialog' not in io.open(
              os.path.join(ROOT, 'app', 'view', 'match_detail_dialog.py'),
              encoding='utf-8').read())
    check('旧浮层文件已搬走', not os.path.exists(
        os.path.join(ROOT, 'app', 'view', 'dialogs', 'review.py')))
    check('控件搬到 components', os.path.exists(
        os.path.join(ROOT, 'app', 'components', 'review_widgets.py')))


def testFilterAndFloat():
    print('[4] 过滤与浮窗')
    import io

    page = io.open(os.path.join(ROOT, 'app', 'view', 'review_interface.py'),
                   encoding='utf-8').read()
    check('对位过滤是五路', "('打野', 'JUNGLE')" in page)
    check('只看人/对位互斥', 'self.__lanes = set()' in page and '__focusPuuid' in page)
    check('浮窗是独立窗口', 'Qt.Tool' in page and 'FramelessWindowHint' in page)
    check('位置记进配置', 'reviewMapGeometry' in page)
    check('最小化跟着收', 'WindowStateChange' in page)

    chart = io.open(os.path.join(ROOT, 'app', 'components', 'review_chart.py'),
                    encoding='utf-8').read()
    check('曲线支持过滤', 'def setFiltered' in chart)

    strip = io.open(os.path.join(ROOT, 'app', 'components', 'review_widgets.py'),
                    encoding='utf-8').read()
    check('滚轮转横向', 'def wheelEvent' in strip)
    check('选中才滚到中间', 'def setSelection(self, eventId: str, center: bool = False)'
          in strip)

    config = io.open(os.path.join(ROOT, 'app', 'common', 'config.py'),
                     encoding='utf-8').read()
    check('配置项已声明', 'reviewMapGeometry' in config)

    popup = io.open(os.path.join(ROOT, 'app', 'view', 'review_interface.py'),
                    encoding='utf-8').read()
    check('切换弹层有搜索', 'searchRequested' in popup and '要带编号' in popup)
    check('弹层限高滚动', 'LIST_HEIGHT' in popup)
    check('弹层能回到我', '回到我（' in popup and 'selfIsCurrent' in popup)
    check('本局十人可折叠且默认收起',
          'collapsible=True' in popup and 'body.hide()' in popup
          and '本局十人' in popup)
    check('页头有刷新', 'def refresh(self)' in popup
          and 'self.refreshButton' in popup)
    check('刷新不动当前曲线', '只清列表不动曲线' in popup)
    # 曲线/地图选中要把卡片滚到正中；只有自己点卡片才不滚
    check('曲线选中走居中同步', 'self.__syncSelection(same[0].get' in popup)
    check('地图选中走居中同步',
          'minimapWindow.picked.connect(self.__syncSelection)' in popup)
    check('卡片自身点击不滚', 'strip.picked.connect(self.__onPickEvent)' in popup)
    # 拖动主窗口时小地图跟着平移（相对偏移量不变）
    check('主窗口移动带动浮窗',
          'event.type() == QEvent.Move' in popup
          and 'floater.move(floater.pos() + delta)' in popup
          and '__ownerPos' in popup)
    # 事件卡里名字与头像边框按阵营分红蓝
    widgets = io.open(os.path.join(ROOT, 'app', 'components',
                                   'review_widgets.py'), encoding='utf-8').read()
    check('卡片按阵营给名字上色',
          'def _sideColor' in widgets
          and "color(row.get('name')" not in widgets
          and '_sideColor(row)' in widgets)
    check('头像边框 2px 阵营色', 'border: 2px solid' in widgets)
    # 小地图位置记忆：页面显示时用 showAtDefault 还原，而不是 setVisible
    check('进页面就还原地图位置',
          'if hasMap:' in popup
          and popup.count('showAtDefault()') >= 2
          and 'setVisible(hasMap)' not in popup)
    check('不再引用已删除的页内小地图',
          "getattr(self, 'minimap', None)" not in popup)
    # 位置记「相对主窗口的偏移」，主窗口自己换位置时地图跟着走
    config_src = io.open(os.path.join(ROOT, 'app', 'common', 'config.py'),
                         encoding='utf-8').read()
    check('位置存相对偏移',
          'reviewMapOffset' in config_src
          and 'cfg.reviewMapOffset' in popup
          and 'base.x() + dx' in popup
          and "rect.x() - base.x()" in popup)


def testDetailDialogHost():
    """详情弹窗要能沿 parent 链找到宿主窗口

    曾经的 bug：弹窗自己是顶层窗口，`self.window()` 返回它自己，
    `getattr(..., 'showReview')` 拿不到 → 点「复盘」静默无反应。
    """
    from PyQt5.QtWidgets import QWidget

    from app.view.match_detail_dialog import MatchDetailDialog

    class Host(QWidget):
        def __init__(self):
            super().__init__()
            self.calls = []

        def showReview(self, puuid='', gameId=None, turn=False):
            self.calls.append((puuid, gameId, turn))

    host = Host()
    host.resize(1200, 800)
    dialog = MatchDetailDialog(host)
    dialog._MatchDetailDialog__rawDetail = {'gameId': 42}
    dialog._MatchDetailDialog__puuid = 'P'
    dialog._MatchDetailDialog__openReview()

    check('详情弹窗能找到宿主窗口并跳复盘', host.calls == [('P', 42, False)],
          host.calls)
    check('跳转后详情弹窗已关闭', not dialog.isVisible())


def main():
    testFightBands()
    testSeries()
    testEntryPoints()
    testFilterAndFloat()
    testDetailDialogHost()

    print()

    if FAILED:
        print(f'断言 {PASSED} 条，失败 {len(FAILED)} 条')

        for item in FAILED:
            print('  -', item)

        sys.exit(1)

    print(f'断言 {PASSED} 条，失败 0 条，复盘页回归全部通过')


if __name__ == '__main__':
    main()
