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

    check('十人表点行发 careerRequested', 'widget.picked.connect(self.__onRowPicked)' in page
          and 'careerRequested = pyqtSignal(str)' in page, '')
    check('主窗口把 careerRequested 接到生涯页',
          'self.reviewInterface.careerRequested.connect(' in main
          and 'self.__switchToCareerInterface)' in main, '')

    # 行为测试：点行只发一次信号，puuid 为空时不发
    from types import SimpleNamespace

    from app.view.review_interface import ReviewInterface

    calls = []
    stub = SimpleNamespace(careerRequested=SimpleNamespace(emit=calls.append))
    ReviewInterface._ReviewInterface__onRowPicked(stub, ' p-abc ')
    ReviewInterface._ReviewInterface__onRowPicked(stub, '   ')
    ReviewInterface._ReviewInterface__onRowPicked(stub, '')
    check('点行只发一次信号，空 puuid 不发', calls == ['p-abc'], calls)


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
    # 悬停联动：曲线节点/卡片/小地图三处互指同一条事件
    check('曲线节点悬停接上页面',
          'self.chart.eventHovered.connect(self.__onHoverEvent)' in popup)
    check('卡片悬停接上页面',
          'self.strip.hovered.connect(self.__onHoverEvent)' in popup)
    check('小地图悬停接上页面',
          'self.minimapWindow.hovered.connect(self.__onHoverEvent)' in popup
          and 'self.panel.hovered.connect(self.hovered.emit)' in popup)
    check('页面有统一悬停处理',
          'def __onHoverEvent' in popup and '__hoverEventId' in popup
          and 'self.strip.setHighlight(eventId)' in popup
          and 'self.chart.setHoverEvent(eventId)' in popup)
    check('悬停不会滚动卡片', 'center=True' not in popup.split(
        'def __onHoverEvent', 1)[-1].split('def ', 1)[0])
    check('悬停信号由曲线发出',
          'eventHovered = pyqtSignal(str)' in chart
          and 'def setHoverEvent' in chart)
    check('时间显示到秒', 'def __clock' in chart
          and 'formatClock(row.get' in chart)
    config_src = io.open(os.path.join(ROOT, 'app', 'common', 'config.py'),
                         encoding='utf-8').read()
    check('位置存相对偏移',
          'reviewMapOffset' in config_src
          and 'cfg.reviewMapOffset' in popup
          and 'base.x() + dx' in popup
          and "rect.x() - base.x()" in popup)


def testComparisonSeries():
    print('[5] 过滤后坐标系换数据')
    from app.view.review_interface import comparisonSeries

    review = {
        'blue': [
            {'puuid': 'bj', 'participantId': 2, 'teamId': 100,
             'position': 'JUNGLE'},
            {'puuid': 'bm', 'participantId': 3, 'teamId': 100,
             'position': 'MIDDLE'},
        ],
        'red': [
            {'puuid': 'rj', 'participantId': 7, 'teamId': 200,
             'position': 'JUNGLE'},
            {'puuid': 'rm', 'participantId': 8, 'teamId': 200,
             'position': 'MIDDLE'},
        ],
        'playerSeries': {
            2: [{'minute': 0, 'gold': 500, 'xp': 0},
                {'minute': 1, 'gold': 900, 'xp': 700}],
            7: [{'minute': 0, 'gold': 500, 'xp': 0},
                {'minute': 1, 'gold': 800, 'xp': 600}],
            3: [{'minute': 0, 'gold': 500, 'xp': 0},
                {'minute': 1, 'gold': 1500, 'xp': 900}],
            8: [{'minute': 0, 'gold': 500, 'xp': 0},
                {'minute': 1, 'gold': 600, 'xp': 400}],
        },
    }

    series, caption = comparisonSeries(review, {'bj'}, {'JUNGLE'})
    check('对位标题是「打野对位」', caption == '打野对位', caption)
    check('对位取双方打野，不是全队',
          len(series or []) == 2 and series[1]['delta'] == 100
          and series[1]['xpDelta'] == 100, series)
    check('只看某人：带上同分路对手',
          (lambda r: r[1]['delta'] == 100 and r[1]['xpDelta'] == 100)(
              comparisonSeries(review, {'bj'}, (), '打野A')[0] or [{}]),
          )
    check('只看某人：标题带路线',
          comparisonSeries(review, {'bj'}, (), '打野A')[1] == '打野A · 打野对位',
          comparisonSeries(review, {'bj'}, (), '打野A')[1])
    # 没有对面同分路（只有蓝方打野）→ 不换曲线
    lone = dict(review, red=[
        {'puuid': 'rm', 'participantId': 8, 'teamId': 200, 'position': 'MIDDLE'}])
    series2, caption2 = comparisonSeries(lone, {'bj'}, {'JUNGLE'})
    check('找不到对手就不换曲线',
          series2 is None and caption2 == '', (series2, caption2))
    check('没分路时算不出对位，不换曲线',
          comparisonSeries(dict(review, blue=[{'puuid': 'x',
                                               'participantId': 2,
                                               'teamId': 100}],
                                red=[{'puuid': 'y',
                                      'participantId': 7,
                                      'teamId': 200}]),
                           {'x'}, (), 'X') == (None, ''), '')


def testChartNodesAndStrip():
    print('[6] 曲线事件节点与过滤变灰')
    import io

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent

    from app.components.review_chart import ReviewChart
    from app.components.review_widgets import EventStrip

    rows = [{'minute': m, 't': m * 60000 + 3000,
             'blue': 1000 + m * 300, 'red': 1000 + m * 200,
             'delta': m * 100, 'xpBlue': m * 200, 'xpRed': m * 100,
             'xpDelta': m * 100} for m in range(0, 11)]
    events = [
        {'id': 'e1', 'kind': 'kill', 'minute': 4, 't': 240000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        {'id': 'e2', 'kind': 'objective', 'minute': 7, 't': 420000,
         'side': 'red', 'text': '火龙', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    picked = []
    events_out = []
    hover_out = []
    chart.picked.connect(picked.append)
    chart.eventPicked.connect(events_out.append)
    chart.eventHovered.connect(hover_out.append)
    check('悬停能显示到秒（帧时间戳）',
          chart._ReviewChart__clock(4) == '04:03',
          chart._ReviewChart__clock(4))
    check('没有帧时间戳时退回整分钟',
          chart._ReviewChart__clock(99) == '99:00',
          chart._ReviewChart__clock(99))

    low, high = chart._ReviewChart__bounds()
    ev = events[0]
    x = chart._ReviewChart__toX(chart._ReviewChart__minuteOf(ev))
    y = chart._ReviewChart__eventY(ev, chart._ReviewChart__rows(), low, high)
    pos = QPoint(int(round(x)), int(round(y)))

    move = QMouseEvent(QEvent.MouseMove, QPointF(pos), Qt.NoButton,
                       Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(chart, move)
    check('悬停节点会记住是哪一条', chart.hoverEvent == 'e1', chart.hoverEvent)
    check('悬停节点会通知外面', hover_out == ['e1'], hover_out)

    blank_hover = QPoint(int(chart.width() - 60), int(chart.height() / 2))
    move2 = QMouseEvent(QEvent.MouseMove, QPointF(blank_hover), Qt.NoButton,
                        Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(chart, move2)
    check('离开节点会通知清空', hover_out == ['e1', ''], hover_out)

    # 外部（卡片/小地图）指过来：只改高亮，不再往外发信号（否则两边兜圈）
    chart.setHoverEvent('e2')
    check('外部指定事件高亮曲线节点',
          chart.hoverEvent == 'e2' and hover_out == ['e1', ''], hover_out)
    chart.setHoverEvent('')

    # 磁吸：鼠标不必压在点上，靠近就会吸到最近的事件
    near = QPoint(pos.x() + 14, pos.y() + 8)
    move3 = QMouseEvent(QEvent.MouseMove, QPointF(near), Qt.NoButton,
                        Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(chart, move3)
    check('靠近节点就吸附下来',
          chart.hoverEvent == 'e1' and chart.hover == 4,
          (chart.hoverEvent, chart.hover))

    far = QPoint(2, 2)
    move4 = QMouseEvent(QEvent.MouseMove, QPointF(far), Qt.NoButton,
                        Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(chart, move4)
    check('离所有点都远就不吸附', chart.hoverEvent == '', chart.hoverEvent)

    press = QMouseEvent(QEvent.MouseButtonPress, QPointF(pos),
                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(chart, press)
    check('点节点发的是事件选中', events_out == ['e1'], events_out)
    check('点节点同时选中那一分钟', chart.selectedMinute() == 4,
          chart.selectedMinute())
    check('不再退化成按分钟的 picked', picked == [], picked)

    blank = QPoint(int(chart.width() - 60), int(chart.height() / 2))
    press2 = QMouseEvent(QEvent.MouseButtonPress, QPointF(blank),
                         Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(chart, press2)
    check('没点中节点仍按分钟选', len(picked) == 1, picked)

    # 对位曲线：换成所选两人的数据，标题加前缀
    compare = [dict(row, delta=row['delta'] - 500) for row in rows]
    chart.setFiltered(events, [], [], series=compare, caption='打野对位')
    check('过滤后曲线换成对位数据',
          chart._ReviewChart__rows() is compare
          and all(r['delta'] < 0 for r in
                  [chart._ReviewChart__rows()[2]]),
          '')
    check('过滤后标题带对位说明', chart.scope == '打野对位', chart.scope)
    chart.setFiltered(None, None, None)
    check('清掉过滤恢复全队曲线',
          chart._ReviewChart__rows() == rows and chart.compare is None
          and chart.scope == '', '')

    # 事件卡：过滤掉的变灰但还在、还能点
    strip = EventStrip()
    strip.setData(events, {}, focus={'e1'})
    cards = strip._EventStrip__cards
    check('事件卡全都在（不删）', len(cards) == 2, len(cards))
    check('命中的不灰', cards['e1'].graphicsEffect() is None)
    check('没命中的变灰', cards['e2'].graphicsEffect() is not None
          and abs(cards['e2'].graphicsEffect().opacity() - 0.38) < 1e-6)
    out = []
    strip.picked.connect(out.append)
    cards['e2'].picked.emit('e2')
    check('灰掉的卡片仍能点开', out == ['e2'], out)

    source = io.open(os.path.join(ROOT, 'app', 'view', 'review_interface.py'),
                     encoding='utf-8').read()
    check('过滤里给曲线传对位序列',
          'comparisonSeries(review, targets' in source
          and 'series=series, caption=caption' in source)
    check('过滤里给卡片传 focus',
          'setData(events, players, focus=keep)' in source)
    check('曲线点击优先命中节点',
          'chart.eventPicked.connect(self.__syncSelection)' in source)
    check('过滤时曲线点击只看过滤后的事件',
          'self.__filteredEvents if self.__filterPuuids()' in source)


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


def testChartEventAnchor():
    print('[9] 十字线与选中竖线按事件真实时刻对齐')

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000 + 3000,
             'blue': 1000 + m * 300, 'red': 1000 + m * 200,
             'delta': m * 100, 'xpBlue': m * 200, 'xpRed': m * 100,
             'xpDelta': m * 100} for m in range(0, 11)]
    events = [
        # 4 分 15 秒：节点在 4.25 分钟处，而整分钟刻度在 4.0
        {'id': 'e1', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        {'id': 'e2', 'kind': 'objective', 'minute': 7, 't': 7 * 60000 + 40000,
         'side': 'red', 'text': '火龙', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    minuteOf = chart._ReviewChart__minuteOf
    toX = chart._ReviewChart__toX
    check('事件的落点是小数分钟', abs(minuteOf(events[0]) - 4.25) < 1e-6,
          minuteOf(events[0]))
    check('节点 x 与整分钟刻度错开',
          abs(toX(minuteOf(events[0])) - toX(4)) > 1.0,
          (toX(minuteOf(events[0])), toX(4)))

    chart.selectEvent('e1')
    check('按事件选：记住事件并落在它那一分钟',
          (chart.selectedMinute(), chart.selectedEvent)
          == (4, 'e1'),
          chart.selectedEvent)
    chart.selectEvent('nope')
    check('未知事件不改变选中',
          chart.selectedEvent == 'e1',
          chart.selectedEvent)
    chart.setSelection(4)
    check('按分钟选会清掉事件锚点',
          chart.selectedMinute() == 4
          and chart.selectedEvent == '',
          chart.selectedEvent)

    # 吸附到事件后画一帧：十字线站到 4.25 分钟上，不叠旧断点圆
    chart.selectEvent('e1')
    low, high = chart._ReviewChart__bounds()
    x = toX(minuteOf(events[0]))
    y = chart._ReviewChart__eventY(events[0], chart._ReviewChart__rows(),
                                   low, high)
    pos = QPoint(int(round(x)), int(round(y)))
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(pos), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    check('鼠标吸到节点时记住事件', chart.hoverEvent == 'e1', chart.hoverEvent)
    check('hover 落点用事件真实时刻（不是整分钟）',
          abs(minuteOf(events[0]) - 4.25) < 1e-6, minuteOf(events[0]))
    chart.grab()

    import io

    source = io.open('app/components/review_chart.py', encoding='utf-8').read()
    check('十字线取事件时刻',
          'self.__minuteOf(event) if event is not None else self.hover'
          in source)
    check('事件节点有光晕', 'halo.setAlpha(0x33)' in source)
    check('按事件选有独立入口', 'def selectEvent(self, eventId: str):' in source)
    check('页面用 selectEvent 定位事件',
          'self.chart.selectEvent(eventId)' in io.open(
              'app/view/review_interface.py', encoding='utf-8').read())


def testChartOverlapCycle():
    print('[10] 同一像素列叠了多条事件：提示框各给一个框，点击轮换')

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent, QWheelEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000 + 3000,
             'blue': 1000 + m * 300, 'red': 1000 + m * 200,
             'delta': m * 100, 'xpBlue': m * 200, 'xpRed': m * 100,
             'xpDelta': m * 100} for m in range(0, 11)]
    events = [
        {'id': 'k1', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        # 同一时刻的双杀：横坐标一模一样
        {'id': 'k2', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15000,
         'side': 'blue', 'text': 'C → D', 'participants': []},
        {'id': 'k3', 'kind': 'objective', 'minute': 9, 't': 9 * 60000 + 15000,
         'side': 'red', 'text': '火龙', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    picked = []
    chart.eventPicked.connect(picked.append)

    low, high = chart._ReviewChart__bounds()
    first = events[0]
    x = chart._ReviewChart__toX(chart._ReviewChart__minuteOf(first))
    y = chart._ReviewChart__eventY(first, chart._ReviewChart__rows(),
                                   low, high)
    pos = QPoint(int(round(x)), int(round(y)))
    check('同一像素列叠了两条',
          len(chart._ReviewChart__stackEvents(first)) == 2)
    check('落单的事件不算叠',
          len(chart._ReviewChart__stackEvents(events[2])) == 1)
    cards = chart._ReviewChart__hoverCards(first,
                                           chart._ReviewChart__rows())
    check('同一处每条各画一个框', len(cards) == 2, len(cards))
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(pos), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    check('横向吸中这一列', chart.hoverEvent == 'k1', chart.hoverEvent)

    # 只看横坐标：鼠标在图表顶部/底部也吸得到同一事件
    farY = QPoint(pos.x(), int(chart._ReviewChart__plot().top()) + 2)
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(farY), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    check('纵向不参与判断（顶部也吸同一事件）',
          chart.hoverEvent == 'k1', chart.hoverEvent)
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(pos), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))

    def press():
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseButtonPress, QPointF(pos), Qt.LeftButton,
            Qt.LeftButton, Qt.NoModifier))

    press()
    check('第一下点中最近的一条', chart.selectedEvent == 'k1',
          chart.selectedEvent)
    press()
    check('同一处再点一下换下一条', chart.selectedEvent == 'k2',
          chart.selectedEvent)
    press()
    check('轮到下一条后循环回第一条', chart.selectedEvent == 'k1',
          chart.selectedEvent)

    # 滚轮不再被图表截走（同一处已经同时列出，不需要轮换）
    chart.selectEvent('k1')
    before = chart.selectedEvent
    wheel = QWheelEvent(QPointF(pos), QPointF(pos), QPoint(0, 0),
                        QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    QApplication.sendEvent(chart, wheel)
    check('滚轮不再改动选中事件', chart.selectedEvent == before,
          chart.selectedEvent)
    check('点击轮换会发通知', 'k1' in picked, picked)

    import io

    source = io.open('app/components/review_chart.py', encoding='utf-8').read()
    check('有重叠轮换实现', 'def __stepEvent(self, event, step):' in source)
    check('滚轮直接缩放，不再要求 Ctrl',
          'def wheelEvent' in source
          and 'Qt.ControlModifier' not in source
          and 'factor = 1.25 if delta > 0 else 0.8' in source)
    check('同处多条各画一个框', 'for lines in cards:' in source)
    check('吸附只看横坐标', 'dx = abs(pos.x() - x)' in source)


def testChartZoom():
    print('[12] 折线图缩放与拖动：滚轮放大、拖动平移、双击复位、同秒才合并')

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent, QWheelEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000 + 3000,
             'blue': 1000 + m * 300, 'red': 1000 + m * 200,
             'delta': m * 100, 'xpBlue': m * 200, 'xpRed': m * 100,
             'xpDelta': m * 100} for m in range(0, 11)]
    events = [
        {'id': 'e1', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        # 同一秒里的第二条：提示框要合并
        {'id': 'e2', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15600,
         'side': 'red', 'text': 'C → D', 'participants': []},
        # 只差 1 秒的另一条：不再合并，靠放大分开
        {'id': 'e3', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 16900,
         'side': 'blue', 'text': 'E → F', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)
    plot = chart._ReviewChart__plot()

    start, end = chart.viewRange()
    check('初始是完整范围', chart.zoomLevel() == 1.0
          and start == 0.0 and end >= 10.0, chart.viewRange())
    check('同秒两条合并', len(chart._ReviewChart__stackEvents(events[0])) == 2)
    check('不同秒不合并', len(chart._ReviewChart__stackEvents(events[2])) == 1)

    mid = QPoint(int(plot.center().x()), int(plot.center().y()))

    def ctrl_wheel(delta):
        wheel = QWheelEvent(QPointF(mid), QPointF(mid), QPoint(0, 0),
                            QPoint(0, delta), Qt.NoButton,
                            Qt.ControlModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(chart, wheel)

    def plain_wheel():
        wheel = QWheelEvent(QPointF(mid), QPointF(mid), QPoint(0, 0),
                            QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                            Qt.NoScrollPhase, False)
        QApplication.sendEvent(chart, wheel)

    def click(point):
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseButtonPress, QPointF(point), Qt.LeftButton,
            Qt.LeftButton, Qt.NoModifier))
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseButtonRelease, QPointF(point), Qt.LeftButton,
            Qt.NoButton, Qt.NoModifier))

    plain_wheel()
    check('普通滚轮直接放大', chart.zoomLevel() > 1.0, chart.zoomLevel())
    before = chart.zoomLevel()
    ctrl_wheel(120)
    check('Ctrl+滚轮也能放大', chart.zoomLevel() > before, chart.zoomLevel())

    for _ in range(8):
        ctrl_wheel(120)

    start, end = chart.viewRange()
    check('放大后时间窗口变窄', chart.zoomLevel() > 2.0 and end - start < 5,
          (chart.zoomLevel(), start, end))

    # 缩放按钮：+ 继续放大、− 缩小、点百分比复位
    buttons = chart._ReviewChart__zoomButtonsRect()
    before = chart.zoomLevel()
    click(buttons['in'].center().toPoint())
    check('点 + 按钮放大', chart.zoomLevel() > before, chart.zoomLevel())
    before = chart.zoomLevel()
    click(buttons['out'].center().toPoint())
    check('点 − 按钮缩小', chart.zoomLevel() < before, chart.zoomLevel())
    click(buttons['reset'].center().toPoint())
    check('点百分比复位', chart.zoomLevel() == 1.0, chart.zoomLevel())

    # 放大后拖动平移：按下 → 移动 → 松开，只平移、不选中
    for _ in range(8):
        ctrl_wheel(120)

    start, end = chart.viewRange()

    if start > 0.5:
        leftward = QPoint(int(plot.center().x()), int(plot.center().y()))

        for _ in range(4):
            ctrl_wheel(-120)

        start, end = chart.viewRange()

    chart.selectEvent('')
    start, end = chart.viewRange()
    pressAt = QPoint(int(plot.center().x()), int(plot.center().y()))
    moveTo = QPoint(pressAt.x() + 60, pressAt.y())
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseButtonPress, QPointF(pressAt), Qt.LeftButton,
        Qt.LeftButton, Qt.NoModifier))
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(moveTo), Qt.NoButton, Qt.LeftButton,
        Qt.NoModifier))
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseButtonRelease, QPointF(moveTo), Qt.LeftButton,
        Qt.NoButton, Qt.NoModifier))
    moved = chart.viewRange()
    check('拖动后时间窗口平移了', moved != (start, end), (start, end, moved))
    check('拖动不会误选中事件', chart.selectedEvent == '', chart.selectedEvent)

    # 放大后单击事件节点：按下时只记录，松手才选中
    x = chart._ReviewChart__toX(chart._ReviewChart__minuteOf(events[0]))

    if plot.left() <= x <= plot.right():
        click(QPoint(int(round(x)), int(round(plot.center().y()))))
        check('放大后单击能选中事件', chart.selectedEvent in ('e1', 'e2'),
              chart.selectedEvent)

    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseButtonDblClick, QPointF(mid), Qt.LeftButton,
        Qt.LeftButton, Qt.NoModifier))
    check('双击复位', chart.zoomLevel() == 1.0, chart.zoomLevel())


def testChartHorizontalSweep():
    print('[11] 鼠标左右横移：每个事件节点都轮得到，不跳过中间的点')

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000 + 3000,
             'blue': 1000 + m * 300, 'red': 1000 + m * 200,
             'delta': m * 100, 'xpBlue': m * 200, 'xpRed': m * 100,
             'xpDelta': m * 100} for m in range(0, 11)]
    events = [
        {'id': 'e1', 'kind': 'kill', 'minute': 2, 't': 2 * 60000 + 28000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        {'id': 'e2', 'kind': 'kill', 'minute': 4, 't': 4 * 60000 + 15000,
         'side': 'red', 'text': 'C → D', 'participants': []},
        {'id': 'e3', 'kind': 'objective', 'minute': 6, 't': 6 * 60000 + 40000,
         'side': 'blue', 'text': '火龙', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    plot = chart._ReviewChart__plot()
    # 固定一条横向扫描线（故意取曲线中间，不贴着任何节点的高度）
    y = int(round(plot.center().y()))
    seen = []

    for x in range(int(plot.left()) + 2, int(plot.right()) - 1):
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseMove, QPointF(x, y), Qt.NoButton, Qt.NoButton,
            Qt.NoModifier))

        if chart.hoverEvent and (
                not seen or seen[-1] != chart.hoverEvent):
            seen.append(chart.hoverEvent)

    # 只保留按时间先后首次出现的顺序
    order = []

    for eventId in seen:
        if eventId not in order:
            order.append(eventId)

    check('横移经过时三个事件都轮得到', order == ['e1', 'e2', 'e3'], order)
    check('横向扫过不会把纵向远的事件跳过',
          set(order) == {'e1', 'e2', 'e3'}, seen)

    # 同一事件 x 处、离曲线很远（贴着绘图区底部）也吸得到
    x1 = int(round(chart._ReviewChart__toX(
        chart._ReviewChart__minuteOf(events[0]))))
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(x1, int(plot.bottom()) - 6),
        Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    check('纵向偏远也能吸到同一时刻的事件', chart.hoverEvent == 'e1',
          chart.hoverEvent)

    # 空白处的 hover 是连续小数分钟，不再取整跳到整分钟刻度
    # （挑 8.8 分钟附近：离最近的事件超过 1.6 分钟吸附半径，确实是空白）
    blank = int(plot.left() + plot.width() * 0.88)
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(blank, y), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    check('空白处按光标连续时间走（带小数）',
          isinstance(chart.hover, float) and chart.hover != int(chart.hover),
          chart.hover)
    blank_cards = chart._ReviewChart__hoverCards(
        None, chart._ReviewChart__rows(), chart.hover)
    check('空白处提示框仍有时间与蓝红经济',
          chart.hoverEvent == '' and len(blank_cards) == 1
          and len(blank_cards[0]) == 2, blank_cards)


def testSameMinuteHoverRepaint():
    print('[12] 同一分钟里的两条事件之间移动：hover 切换必须重绘')

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000, 'blue': 1000 + m * 100,
             'red': 1000 + m * 100, 'delta': 0, 'xpBlue': m * 100,
             'xpRed': m * 100, 'xpDelta': 0} for m in range(0, 11)]
    events = [
        {'id': 'e1', 'kind': 'kill', 'minute': 2, 't': 2 * 60000 + 5000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        {'id': 'e2', 'kind': 'kill', 'minute': 2, 't': 2 * 60000 + 45000,
         'side': 'red', 'text': 'C → D', 'participants': []},
    ]
    review = {'series': rows, 'events': events, 'marks': [], 'fights': [],
              'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    plot = chart._ReviewChart__plot()
    y = int(round(plot.center().y()))
    x1 = int(round(chart._ReviewChart__toX(
        chart._ReviewChart__minuteOf(events[0]))))
    x2 = int(round(chart._ReviewChart__toX(
        chart._ReviewChart__minuteOf(events[1]))))

    calls = {'count': 0}
    original = chart.update

    def counted(*args, **kwargs):
        calls['count'] += 1
        return original(*args, **kwargs)

    chart.update = counted

    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(x1, y), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    first = chart.hoverEvent
    base = calls['count']

    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseMove, QPointF(x2, y), Qt.NoButton, Qt.NoButton,
        Qt.NoModifier))
    check('先停在第一条事件上', first == 'e1', first)
    check('同分钟后换到第二条事件', chart.hoverEvent == 'e2', chart.hoverEvent)
    check('两条事件分钟数相同（所以只能靠重绘触发）',
          int(events[0]['minute']) == int(events[1]['minute']))
    check('分钟数没变也必须重绘（否则十字线停在旧点）',
          calls['count'] > base, calls['count'])


def testClickStaysOnPointedEvent():
    print('[13] 点击事件：落点在当前指向的那条上，不跳到右边相邻的；点顶部胶囊选自己的事件')

    from PyQt5.QtCore import QEvent, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent

    from app.components.review_chart import ReviewChart

    rows = [{'minute': m, 't': m * 60000, 'blue': 1000 + m * 100,
             'red': 1000 + m * 90, 'delta': m * 10, 'xpBlue': m * 100,
             'xpRed': m * 90, 'xpDelta': m * 10} for m in range(0, 11)]
    events = [
        {'id': 'e1', 'kind': 'kill', 'minute': 2, 't': 2 * 60000,
         'side': 'blue', 'text': 'A → B', 'participants': []},
        {'id': 'e2', 'kind': 'kill', 'minute': 2, 't': 2 * 60000 + 20000,
         'side': 'red', 'text': 'C → D', 'participants': []},
    ]
    marks = [{'minute': 2, 't': 2 * 60000 + 20000, 'side': 'red',
              'label': '首杀', 'heavy': False}]
    review = {'series': rows, 'events': events, 'marks': marks,
              'fights': [], 'minutes': 10, 'playerSeries': {}}

    chart = ReviewChart()
    chart.resize(760, 380)
    chart.setReview(review)

    plot = chart._ReviewChart__plot()
    y = int(round(plot.center().y()))
    x1 = chart._ReviewChart__toX(chart._ReviewChart__minuteOf(events[0]))
    x2 = chart._ReviewChart__toX(chart._ReviewChart__minuteOf(events[1]))
    gap = x2 - x1

    def move(x):
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseMove, QPointF(x, y), Qt.NoButton, Qt.NoButton,
            Qt.NoModifier))

    move(x1)
    check('先停在左边那条上', chart.hoverEvent == 'e1', chart.hoverEvent)

    # 往右走 55% 的间距：虽然已经比 e1 更近 e2，但有滞回，仍留在 e1
    move(x1 + gap * 0.55)
    check('节点右半边范围内不跳到右边那条', chart.hoverEvent == 'e1',
          chart.hoverEvent)

    # 走到 70%：明显靠近 e2 了，才换过去
    move(x1 + gap * 0.70)
    check('明显靠近另一条才切换', chart.hoverEvent == 'e2',
          chart.hoverEvent)

    # 回到 e1 正上方，然后点在「离 e2 更近」的位置：选中的仍是当前指向的 e1
    move(x1)
    QApplication.sendEvent(chart, QMouseEvent(
        QEvent.MouseButtonPress, QPointF(x1 + gap * 0.55, y), Qt.LeftButton,
        Qt.LeftButton, Qt.NoModifier))
    check('点击选定当前指向的 e1，不跳到更近的 e2',
          chart.selectedEvent == 'e1', chart.selectedEvent)

    # 点顶部「首杀」胶囊的右半边：选的是胶囊对应的事件，不是右边最近的事件
    layout = chart._ReviewChart__markLayout()
    check('顶部胶囊有可点区域', len(layout) == 1, len(layout))

    if layout:
        box = layout[0][1]
        QApplication.sendEvent(chart, QMouseEvent(
            QEvent.MouseButtonPress, QPointF(box.right() - 2, box.center().y()),
            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        check('点胶囊选中它自己的事件（e2）', chart.selectedEvent == 'e2',
              chart.selectedEvent)


def testStripDragScroll():
    print('[14] 事件条：按住左右拖动可滚动，松手有惯性，不误触卡片')

    import io
    import time

    from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent, QWheelEvent
    from PyQt5.QtTest import QTest

    from app.components.review_widgets import EventStrip

    events = [{'id': f'e{index}', 'kind': 'kill', 'minute': 3 + index,
               't': (3 + index) * 60000,
               'side': 'blue' if index % 2 else 'red',
               'text': f'{index} → {index + 1}', 'participants': []}
              for index in range(10)]
    strip = EventStrip()
    strip.resize(520, 120)
    strip.setData(events, {})
    strip.show()
    QApplication.processEvents()

    bar = strip.horizontalScrollBar()
    check('事件条可以横向滚动', bar.maximum() > 0, bar.maximum())

    card = strip._EventStrip__cards['e5']
    picked = []
    strip.picked.connect(picked.append)

    def send(kind, x, buttons, button):
        QApplication.sendEvent(card, QMouseEvent(
            kind, QPointF(x, 40), QPointF(x, 40), QPointF(x, 40),
            button, buttons, Qt.NoModifier))

    bar.setValue(0)
    send(QEvent.MouseButtonPress, 60, Qt.LeftButton, Qt.LeftButton)
    send(QEvent.MouseMove, 20, Qt.LeftButton, Qt.NoButton)
    time.sleep(0.02)
    send(QEvent.MouseMove, -40, Qt.LeftButton, Qt.NoButton)
    check('拖动时横条跟着鼠标走', bar.value() >= 90, bar.value())
    check('拖动途中不选中卡片', picked == [], picked)
    send(QEvent.MouseButtonRelease, -40, Qt.NoButton, Qt.LeftButton)
    check('松手不算点击', picked == [], picked)
    check('松手后有惯性动画', strip._EventStrip__scrollAnim is not None
          and strip._EventStrip__scrollAnim.state() ==
          strip._EventStrip__scrollAnim.Running,
          strip._EventStrip__scrollAnim)
    QTest.qWait(400)
    check('惯性滑了一段，没有一路冲到最右',
          100 < bar.value() < bar.maximum(), (bar.value(), bar.maximum()))

    # 只在卡片上按下又原地松开：仍然是一次正常点击
    send(QEvent.MouseButtonPress, 60, Qt.LeftButton, Qt.LeftButton)
    send(QEvent.MouseButtonRelease, 60, Qt.NoButton, Qt.LeftButton)
    check('原地点击仍能选中卡片', picked == ['e5'], picked)

    # 竖直滚轮在卡片上 -> 横向滚一格 120px
    bar.setValue(0)
    wheel = QWheelEvent(QPointF(60, 40), QPointF(60, 40), QPoint(0, 0),
                        QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    QApplication.sendEvent(card, wheel)
    check('卡片上的竖直滚轮转成横向滚动', bar.value() == 120, bar.value())

    source = io.open('app/components/review_widgets.py',
                     encoding='utf-8').read()
    check('拖动滚动有实现', 'def eventFilter(self, obj, event):' in source
          and 'def __fling(self, samples):' in source
          and 'setCursor(Qt.ClosedHandCursor)' in source)


def testReviewRowLane():
    print('[15] 十人表的分路：名字下面显示分路，没分路就不占标签')

    import io

    from PyQt5.QtWidgets import QLabel

    from app.components.review_widgets import LANE_LABELS, ReviewRow

    base = {'puuid': 'p1', 'name': '示例召唤师', 'championId': 1,
            'kills': 1, 'deaths': 0, 'assists': 2, 'score': 5.0, 'rank': 1,
            'damageShare': 0.2, 'takenShare': 0.2,
            'killParticipation': 0.5}

    row = ReviewRow(dict(base, position='JUNGLE'))
    texts = [label.text() for label in row.findChildren(QLabel)]
    check('名字那一列显示分路', '打野' in texts, texts)
    check('名字还在', '示例召唤师' in texts, texts)

    empty = ReviewRow(dict(base, position=''))
    texts = [label.text() for label in empty.findChildren(QLabel)]
    nonEmpty = [text for text in texts if text]
    check('没分路时不塞分路标签',
          nonEmpty == ['示例召唤师', '1/0/2', '20%', '20%', '50%', '5.0', '1'],
          texts)

    check('五个分路都有中文名',
          LANE_LABELS == {'TOP': '上单', 'JUNGLE': '打野', 'MIDDLE': '中单',
                          'BOTTOM': 'AD', 'UTILITY': '辅助'},
          LANE_LABELS)

    from PyQt5.QtWidgets import QFrame

    from app.common.design_tokens import color as tokenColor

    blueRow = ReviewRow(dict(base, side='blue'))
    blueBars = blueRow.findChildren(QFrame, 'reviewRowSide')
    check('蓝方行的阵营色条用品牌蓝',
          len(blueBars) == 1 and tokenColor('brand') in blueBars[0].styleSheet(),
          [bar.styleSheet() for bar in blueBars])

    redRow = ReviewRow(dict(base, side='red'))
    redBars = redRow.findChildren(QFrame, 'reviewRowSide')
    check('红方行的阵营色条用红',
          len(redBars) == 1 and tokenColor('red') in redBars[0].styleSheet(),
          [bar.styleSheet() for bar in redBars])

    check('蓝方 / 红方两个组头用颜色标',
          "title == '蓝方'" in io.open(
              os.path.join(ROOT, 'app/view/review_interface.py'),
              encoding='utf-8').read(), '')


def testReviewPositions():
    print('[16] 复盘分路：官方 SGP 位置优先，老字段兜底不乱标')

    import io

    from app.lol.review import flattenParticipants, sgpPositions

    def participant(pid, puuid, name, lane='MIDDLE', role='SOLO'):
        return {
            'participantId': pid, 'teamId': 100, 'championId': 1,
            'spell1Id': 4, 'spell2Id': 14,
            'timeline': {'lane': lane, 'role': role},
            'stats': {'win': True},
        }, {
            'participantId': pid,
            'player': {'puuid': puuid, 'gameName': name, 'tagLine': '1'},
        }

    pair1 = participant(1, 'p1', '甲')
    pair2 = participant(2, 'p2', '乙')

    detail = {
        'gameDuration': 1800,
        'participants': [pair1[0], pair2[0]],
        'participantIdentities': [pair1[1], pair2[1]],
    }

    rows = flattenParticipants(detail)
    check('老字段会把两个人都标成中单',
          [row['position'] for row in rows] == ['MIDDLE', 'MIDDLE'],
          [row['position'] for row in rows])

    rows = flattenParticipants(detail, positions={'p1': 'TOP', 'p2': 'JUNGLE'})
    check('传了官方分路就按官方的来，不再两个中单',
          [row['position'] for row in rows] == ['TOP', 'JUNGLE'],
          [row['position'] for row in rows])

    rows = flattenParticipants(detail, positions={'p1': 'TOP'})
    check('官方分路里没有的人仍走兜底',
          [row['position'] for row in rows] == ['TOP', 'MIDDLE'],
          [row['position'] for row in rows])

    game = {'participants': [
        {'puuid': 'p1', 'teamPosition': 'MIDDLE'},
        {'puuid': 'p2', 'individualPosition': 'BOTTOM'},
        {'puuid': 'p3', 'teamPosition': 'INVALID'},
        {'teamPosition': 'TOP'},
        'junk',
    ]}
    lanes = sgpPositions(game)
    check('SGP 位置按 puuid 取，teamPosition / individualPosition 都认',
          lanes == {'p1': 'MIDDLE', 'p2': 'BOTTOM'}, lanes)
    check('坏数据不炸也不乱给', sgpPositions(None) == {}, sgpPositions(None))
    check('空对局返回空表', sgpPositions({}) == {}, sgpPositions({}))

    with io.open(os.path.join(ROOT, 'app/view/review_interface.py'),
                 encoding='utf-8') as handle:
        source = handle.read()

    check('页面从 SGP 拿这局的十人分路',
          'getSgpPositions' in source and 'getRawGames' not in source,
          source[:80])
    check('页面把分路传进 buildReview',
          'positions=positions' in source, '')
    check('数据层接受分路参数',
          'def buildReview(detail, timeline, puuid=\'\', positions=None)'
          in io.open(os.path.join(ROOT, 'app/lol/review.py'),
                     encoding='utf-8').read(), '')


def testSwitchPopupCloses():
    print('[17] 切换查看的人：选完收起弹层，不再留一个选择框')

    import io

    from app.view.review_interface import ReviewInterface

    closed = []

    class StubPopup:
        def close(self):
            closed.append(True)

    stub = type('Stub', (), {
        '_ReviewInterface__switchPopup': StubPopup(),
        '_ReviewInterface__puuid': 'p1',
    })()
    ReviewInterface._ReviewInterface__onSwitchPicked(stub, {'puuid': 'p1'})
    check('选到当前这个人也收起弹层', closed == [True], closed)
    check('收起后引用清空',
          getattr(stub, '_ReviewInterface__switchPopup', 'x') is None,
          getattr(stub, '_ReviewInterface__switchPopup', 'x'))

    with io.open(os.path.join(ROOT, 'app/view/review_interface.py'),
                 encoding='utf-8') as handle:
        source = handle.read()

    check('不再用字符串名读 __switchPopup（私有名会被改写，永远读到 None）',
          "getattr(self, '__switchPopup'" not in source
          and "__switchPopup', None" not in source, '')
    check('搜索命中也会收起弹层并清空',
          source.count('self.__switchPopup = None') >= 2, source.count('self.__switchPopup = None'))

    start = source.find('class PlayerSwitchPopup')
    end = source.find('\nclass ', start + 10)
    block = source[start:end]
    check('切换弹层登记为组件 qss 根（切主题后滚动区跟着变）',
          'theme.registerQssRoot(self)' in block, '')


def testPlayerTableSort():
    print('[18] 十人表排序')
    import io

    from app.view.review_interface import (
        LANES, SORT_OPTIONS, sortPlayerRows)

    def row(position, rank, gold, damage, taken, participation, score):
        return {
            'name': f'{position}{rank}',
            'position': position,
            'rank': rank,
            'goldEarned': gold,
            'totalDamageDealtToChampions': damage,
            'totalDamageTaken': taken,
            'killParticipation': participation,
            'score': score,
        }

    rows = [
        row('UTILITY', 1, 9000, 30000, 20000, 0.75, 6.0),
        row('JUNGLE', 2, 12000, 25000, 35000, 0.60, 7.0),
        row('TOP', 3, 14000, 40000, 50000, 0.45, 8.0),
        row('MIDDLE', 4, 11000, 45000, 22000, 0.80, 5.0),
        row('BOTTOM', 5, 13000, 38000, 18000, 0.55, 9.0),
    ]

    lane = [item['name'] for item in sortPlayerRows(rows)]
    check('默认按对位顺序（上野中下辅）排',
          lane == ['TOP3', 'JUNGLE2', 'MIDDLE4', 'BOTTOM5', 'UTILITY1'], lane)
    check('对位排序不改原列表', [item['name'] for item in rows][0] == 'UTILITY1',
          [item['name'] for item in rows][0])
    check('按经济降序',
          [item['name'] for item in sortPlayerRows(rows, 'gold')]
          == ['TOP3', 'BOTTOM5', 'JUNGLE2', 'MIDDLE4', 'UTILITY1'], '')
    check('按输出降序',
          [item['name'] for item in sortPlayerRows(rows, 'damage')]
          == ['MIDDLE4', 'TOP3', 'BOTTOM5', 'UTILITY1', 'JUNGLE2'], '')
    check('按承伤降序',
          [item['name'] for item in sortPlayerRows(rows, 'taken')]
          == ['TOP3', 'JUNGLE2', 'MIDDLE4', 'UTILITY1', 'BOTTOM5'], '')
    check('按参团降序',
          [item['name'] for item in sortPlayerRows(rows, 'participation')]
          == ['MIDDLE4', 'UTILITY1', 'JUNGLE2', 'BOTTOM5', 'TOP3'], '')
    check('按评分降序',
          [item['name'] for item in sortPlayerRows(rows, 'score')]
          == ['BOTTOM5', 'TOP3', 'JUNGLE2', 'UTILITY1', 'MIDDLE4'], '')
    check('未知排序键保持原顺序',
          [item['name'] for item in sortPlayerRows(rows, 'nope')]
          == [item['name'] for item in rows], '')
    check('空输入返回空列表', sortPlayerRows(None) == [], '')
    check('排序菜单含六项（对位/经济/输出/承伤/参团/评分）',
          [label for _key, label in SORT_OPTIONS]
          == ['对位顺序', '经济', '输出', '承伤', '参团', '评分'],
          [label for _key, label in SORT_OPTIONS])
    check('五条分路齐全', len(LANES) == 5, len(LANES))
    check('缺分路的行排到最后',
          [item['name'] for item in sortPlayerRows(
              [{'name': 'X', 'score': 9}, {'name': 'TOP', 'position': 'TOP'}])]
          == ['TOP', 'X'], '')

    from app.components.review_widgets import ReviewRow

    widget = ReviewRow(
        dict(row('JUNGLE', 1, 10000, 20000, 30000, 0.5, 7.0), side='blue'))
    tooltip = widget.toolTip()
    check('行悬停能看到经济/输出/承伤/参团/评分',
          all(word in tooltip for word in ('经济 10.0k', '输出 20,000', '承伤 30,000',
                                           '参团 50%', '评分 7.0')), tooltip)

    with io.open(os.path.join(ROOT, 'app/view/review_interface.py'),
                 encoding='utf-8') as handle:
        source = handle.read()

    check('十人表默认按对位顺序排序',
          "self.__sortKey = 'lane'" in source and 'sortPlayerRows(rows, self.__sortKey)' in source, '')
    check('排序菜单挂在排序按钮上并同步选中态',
          'self.sortButton.setMenu(self.sortMenu)' in source
          and 'def __syncSortMenu' in source, '')


def testMinimapShade():
    print('[19] 小地图压暗层固定深色，浅色主题不发白')
    import io

    with io.open(os.path.join(ROOT, 'app/components/review_widgets.py'),
                 encoding='utf-8') as handle:
        source = handle.read()
    start = source.index('class MinimapPanel')
    end = source.find('\nclass ', start + 10)
    block = source[start:end if end > 0 else len(source)]

    check('底图压暗层固定深色',
          'painter.fillRect(rect, QColor(15, 16, 18, 0x66))' in block, '')
    check('压暗层不跟主题的 bgWindow 走',
          "withAlpha(color('bgWindow'), 0x66)" not in block, '')
    check('目标圈内心固定深色',
          'painter.setBrush(QColor(15, 16, 18, 0xAA))' in block
          and "withAlpha(color('bgWindow'), 0xAA)" not in block, '')


def main():
    testFightBands()
    testSeries()
    testEntryPoints()
    testFilterAndFloat()
    testComparisonSeries()
    testChartNodesAndStrip()
    testChartEventAnchor()
    testChartOverlapCycle()
    testChartZoom()
    testChartHorizontalSweep()
    testSameMinuteHoverRepaint()
    testClickStaysOnPointedEvent()
    testStripDragScroll()
    testReviewRowLane()
    testReviewPositions()
    testSwitchPopupCloses()
    testDetailDialogHost()
    testPlayerTableSort()
    testMinimapShade()

    print()

    if FAILED:
        print(f'断言 {PASSED} 条，失败 {len(FAILED)} 条')

        for item in FAILED:
            print('  -', item)

        sys.exit(1)

    print(f'断言 {PASSED} 条，失败 0 条，复盘页回归全部通过')


if __name__ == '__main__':
    main()
