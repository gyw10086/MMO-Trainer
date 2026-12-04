# coding:utf-8
"""好友动态小格上的「游戏模式」一行

需求：总览 [03] 每人右侧那 5 个小格是**混着队列**的（刚打完单双又去乱斗，
回头看只分得清英雄，分不清哪局是哪局）。现在每格三行：英雄头像 / 模式 /
战损。

这里锁四件事：

1. **文案不许自己再抄一张表** —— 模式缩写必须来自 `career_row.queueShort()`，
   和总览 [04] 的模式列、对局信息页共用一份（2400 / 2450 这类同图不同号的
   乱斗队列要对齐；各写一套就是「一个页面查得到、另一个页面查不到」的老坑）。
   断言用 `is` 比函数对象，不是比字符串 —— 比字符串的话另抄一份同义表也能过。
2. **三种数据形状都要认** —— SGP 给 `420`、LCU 偶尔给 `'420'` / `420.0`、
   认不出给 `None`。认不出退「其他」，不能空白也不能崩。
3. **不许裁切** —— 格子是固定尺寸的，多一行最容易把战损那一行挤出边界。
   用真实字体量 QFontMetrics：模式与战损的文字宽度 ≤ 格子内容宽、三行
   高度之和 ≤ 格子高（`sizeHint().height() <= HEIGHT`）。
4. **行高不变** —— [03] 一屏显示几个人是按 `FriendActivityRow.HEIGHT` 反推的，
   格子长高不能把行顶高，否则 1280×826 掉到 2 个人。

硬规范：不读写用户 `%APPDATA%\\Seraphine`（APPDATA 先指到临时目录再 import
app）；不连客户端；不 mock 被测层。

运行: cd F:\\code\\MMO-Trainer\\source && D:\\ANACONDA\\python.exe _dev_tests\\test_friend_mode.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
# 这个文件要量**真实字体**的文字宽度（离屏平台没有字体，8px 等宽会被换成
# 一个宽得多的兜底字体，量出来 56px > 格子宽 38px —— 假红）。所以不设
# QT_QPA_PLATFORM，改用 WA_DontShowOnScreen 让它不上屏。
os.environ.pop('QT_QPA_PLATFORM', None)
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-fm-')

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtGui import QFontDatabase, QFontMetrics  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.components import career_row  # noqa: E402
from app.components import friend_activity as faMod  # noqa: E402
from app.components.friend_activity import (FriendActivityRow,  # noqa: E402
                                            _MiniGame)

_failures = []
_widgets = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def game(queueId, kills=5, deaths=2, assists=7, win=True, icon=''):
    return {
        'gameId': 1, 'queueId': queueId, 'championId': 103,
        'championName': '九尾妖狐', 'win': win, 'remake': False,
        'kills': kills, 'deaths': deaths, 'assists': assists, 'icon': icon,
    }


def cell(**kwargs):
    widget = keep(_MiniGame(game(kwargs.pop('queueId', 420), **kwargs)))
    widget.setAttribute(Qt.WA_DontShowOnScreen, True)
    widget.show()
    app.processEvents()
    return widget


def modeOf(widget) -> str:
    return widget._MiniGame__mode.text()


def kdaOf(widget) -> str:
    return widget._MiniGame__kda.text()


print('1. 模式文案和 [04] / 对局信息共用一张表')

check('用的是 career_row.queueShort（同一个函数对象，不是另抄一份）',
      faMod.queueShort is career_row.queueShort,
      getattr(faMod.queueShort, '__module__', '?'))

CASES = [
    (420, '单双'), (440, '灵活'), (400, '匹配'), (430, '匹配'),
    (450, '乱斗'), (2400, '乱斗'), (2450, '乱斗'), (490, '快速'),
    (720, '斗魂'), (1700, '斗魂'), (1900, '无限'), (0, '自定'),
    (99999, '其他'), (None, '其他'),
]

for queueId, expect in CASES:
    widget = cell(queueId=queueId)
    check(f'queueId={queueId!r} -> {expect}', modeOf(widget) == expect,
          modeOf(widget))

for raw, expect in (('420', '单双'), (420.0, '单双')):
    widget = cell(queueId=raw)
    check(f'队列号 {raw!r}（LCU 偶尔给字符串 / 浮点）-> {expect}',
          modeOf(widget) == expect, modeOf(widget))


print('\n2. 三种数据形状不影响另外两行')

STRINGY = cell(queueId='440')
check('字符串队列号照样有模式', modeOf(STRINGY) == '灵活', modeOf(STRINGY))
check('战损不受模式影响', kdaOf(STRINGY) == '5/2/7', kdaOf(STRINGY))

check('tooltip 里带模式（悬停也能确认这局是什么队列）',
      '单双' in cell(queueId=420).toolTip(),
      cell(queueId=420).toolTip())


print('\n3. 固定尺寸下不许裁切（真实字体量宽度/高度）')

check('跑在真实字体环境里（没有字体时下面的宽度断言全是假的）',
      len(QFontDatabase().families()) > 0,
      len(QFontDatabase().families()))

contentWidth = _MiniGame.WIDTH - 2          # 1px 边框各一条

# 「12/13/45」是 8px 等宽下最宽的常见形状（三位两数字，大乱斗的两位数死亡
# 就长这样）。原来的 36 宽内容区只有 34px，这种局会裁掉最后一位 —— 所以
# 这条断言必须用最宽的那一局量，不能拿「5/2/7」这种短文本糊过去
WORST = cell(queueId=450, kills=12, deaths=13, assists=45)
modeLabel = WORST._MiniGame__mode
kdaLabel = WORST._MiniGame__kda

check('最宽的战损形状（8 字符）', kdaLabel.text() == '12/13/45',
      kdaLabel.text())

modeW = QFontMetrics(modeLabel.font()).width(modeLabel.text())
kdaW = QFontMetrics(kdaLabel.font()).width(kdaLabel.text())

check(f'模式文字不超宽（{modeW}px ≤ 内容宽 {contentWidth}px）',
      modeW <= contentWidth, (modeW, contentWidth))
check(f'战损文字不超宽（{kdaW}px ≤ 内容宽 {contentWidth}px）',
      kdaW <= contentWidth, (kdaW, contentWidth))
check('模式行没被压扁（label 高 >= 字体行高）',
      modeLabel.height() >= QFontMetrics(modeLabel.font()).height(),
      (modeLabel.height(), QFontMetrics(modeLabel.font()).height()))
check('战损行没被压扁（label 高 >= 字体行高）',
      kdaLabel.height() >= QFontMetrics(kdaLabel.font()).height(),
      (kdaLabel.height(), QFontMetrics(kdaLabel.font()).height()))

widget = WORST
check(f'三行总高装得下（sizeHint {widget.sizeHint().height()} ≤ '
      f'格子高 {_MiniGame.HEIGHT}）',
      widget.sizeHint().height() <= _MiniGame.HEIGHT,
      (widget.sizeHint().height(), _MiniGame.HEIGHT))
check('格子是固定尺寸（布局改不动它）',
      widget.minimumSize() == widget.maximumSize() == widget.size(),
      (widget.minimumSize(), widget.maximumSize(), widget.size()))


print('\n4. 行高不变、5 格在窄面板里也放得下')

summary = {
    'puuid': 'P-1', 'name': '景严严严', 'tagLine': '29950', 'rankText': '未定级',
    'soloWins': 1, 'soloGames': 2, 'kda': 2.7, 'games': 10, 'streak': 0,
    'queueLabel': '单双', 'lastGameAt': 1, 'mate': None,
    'recent': [game(q) for q in (420, 440, 450, 430, 2400)],
}

row = keep(FriendActivityRow(summary))
row.setAttribute(Qt.WA_DontShowOnScreen, True)

# 470 是 1280 宽屏时 [03] 面板分给一行的实际宽度（窄于设计稿）
row.resize(470, FriendActivityRow.HEIGHT)
row.show()
app.processEvents()

check('行高仍是 58（一屏人数按它反推）',
      FriendActivityRow.HEIGHT == 58 and row.height() == 58,
      (FriendActivityRow.HEIGHT, row.height()))

cells = row.findChildren(_MiniGame)
check('5 个小格', len(cells) == 5, len(cells))
check('每格都有模式', [modeOf(c) for c in cells]
      == ['单双', '灵活', '乱斗', '匹配', '乱斗'],
      [modeOf(c) for c in cells])

# 小格比原来宽 4px（36 -> 40），左侧文字列少 20px：确认没把说明行挤到裁切
meta = row._FriendActivityRow__meta
check('说明行没被挤到裁切（470 宽下）',
      meta.width() >= meta.sizeHint().width(),
      (meta.width(), meta.sizeHint().width()))

cellsRight = cells[-1].geometry().right()
check('小格组没越出行的内容区',
      cellsRight <= row.width() - 10 + 1, (cellsRight, row.width()))


print('\n5. 空态 / 重开')


empty = keep(FriendActivityRow({**summary, 'recent': []}))
empty.setAttribute(Qt.WA_DontShowOnScreen, True)
empty.show()
app.processEvents()
check('没有最近对局时仍然不建小格',
      len(empty.findChildren(_MiniGame)) == 0)

remake = cell(queueId=450, win=False, kills=0, deaths=0, assists=0)
check('重开那局模式照常显示', modeOf(remake) == '乱斗', modeOf(remake))
check('重开那局战损照常显示', kdaOf(remake) == '0/0/0', kdaOf(remake))

for widget in _widgets:
    try:
        widget.close()
    except Exception:
        pass

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
