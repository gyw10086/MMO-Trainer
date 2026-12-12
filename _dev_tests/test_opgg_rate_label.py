# coding:utf-8
"""OP.GG 构建页的比率列：定宽 43 会把 "100.00%" 裁成 "00.00%"

op.gg 的 pick_rate 是**按列表归一化**的：一种组合占满时就是 1 → 显示 "100.00%"。
Spell / ChampionSkills / Items / PerksSummary / SynergyItem 这几处的比率标签原来
是 `setFixedWidth(43)`，43px 只放得下 "44.37%"，于是：
  * "100.00%" 右对齐、首位的 1 被裁掉，看起来就是 "00.00%"（用户报的就是这个）；
  * 1 场 1 胜的组合同理，胜率也会被裁。
另外 `SummonerSpellsWidget.updateWidget` 直接取 `data[1]`，而 op.gg 只有一种
召唤师技能组合时只回一条 → IndexError；101 国服链路没有 pickRate → 现在写 "--"。

运行: python _dev_tests/test_opgg_rate_label.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_opgg_')

from PyQt5.QtCore import Qt                                          # noqa: E402
from PyQt5.QtGui import QPixmap                                      # noqa: E402
from PyQt5.QtWidgets import QApplication                             # noqa: E402

app = QApplication(sys.argv)

from app.common import skin                                          # noqa: E402

skin.install()
skin.applyGlobal(app)

import app.view.opgg_build_interface as O                            # noqa: E402

_failures = []
_icon = QPixmap(32, 32)
_icon.fill(Qt.black)


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}' + (f'  {detail}' if detail else ''))
    if not ok:
        _failures.append(name)


def spell(pickRate=1, win=197, play=359):
    s = O.Spell()
    data = {'icons': [_icon, _icon], 'win': win, 'play': play}
    if pickRate is not None:
        data['pickRate'] = pickRate
    s.updateSpell(data)
    return s


print('比率列宽度')
s = spell(1)
s.show()
app.processEvents()
text = s.pickRateLabel.text()
need = s.pickRateLabel.fontMetrics().horizontalAdvance(text)
check('只有一种组合时显示完整的 100.00%', text == '100.00%', repr(text))
check('标签不窄于文字（不会被裁）',
      s.pickRateLabel.width() >= need,
      f'width={s.pickRateLabel.width()} need={need}')
check('43px 只是下限，不是定宽',
      s.pickRateLabel.minimumWidth() == 43
      and s.pickRateLabel.maximumWidth() > 43,
      f'min={s.pickRateLabel.minimumWidth()} max={s.pickRateLabel.maximumWidth()}')

s2 = spell(0.4437)
s2.show()
app.processEvents()
check('常规比率照旧右对齐显示 44.37%', s2.pickRateLabel.text() == '44.37%')

print('缺值')
s3 = spell(None)
check('没有 pickRate 时写 --，不留 0.00%', s3.pickRateLabel.text() == '--',
      s3.pickRateLabel.text())

print('召唤师技能只有一条')
w = O.SummonerSpellsWidget()
w.show()
app.processEvents()
try:
    w.updateWidget([{'icons': [_icon, _icon], 'win': 197, 'play': 359,
                     'pickRate': 1}])
    ok = True
except IndexError:
    ok = False
check('单条数据不抛 IndexError', ok)
check('第二条与分隔线一起隐藏', not w.spell2.isVisible() and not w.vLine.isVisible())

w2 = O.SummonerSpellsWidget()
w2.show()
app.processEvents()
w2.updateWidget([
    {'icons': [_icon, _icon], 'win': 197, 'play': 359, 'pickRate': 1},
    {'icons': [_icon, _icon], 'win': 0, 'play': 1, 'pickRate': 0.0008},
])
check('两条数据时第二条照常显示',
      w2.spell2.isVisible() and w2.vLine.isVisible())
check('第二条的 0.08% 不被裁', w2.spell2.pickRateLabel.text() == '0.08%')

print()
if _failures:
    print(f'{len(_failures)} 项失败: ' + ', '.join(_failures))
    sys.exit(1)
print('比率列回归全部通过')
