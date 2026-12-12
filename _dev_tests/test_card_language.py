# coding:utf-8
"""B5-5 卡片语言回归：两页同一套卡（标题 13 / 行高 56 / 开关 40×24 无文字）

这里锁的是**跨页一致**和「切主题不会把字号抹掉」这两件事 —— 它们是这一批
最容易悄悄退化的地方：

* `setting_interface.__refreshThemeStyles()` 曾经用整段 `setStyleSheet`
  重铺标题，把 `setting_skin` 的 13px 抹掉 → 设置页 14 / 其他功能页 13；
* 开关那圈「开/关」文字是从库的 `onText/offText` 来的，改尺寸时容易漏删。

运行: python _dev_tests/test_card_language.py
"""
import asyncio
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_card_')

from PyQt5.QtWidgets import QApplication                             # noqa: E402

app = QApplication(sys.argv)

from app.common import skin, theme                                    # noqa: E402
from app.common import setting_skin as SS                             # noqa: E402
from app.common.qfluentwidgets import (ExpandGroupSettingCard,        # noqa: E402
                                       SettingCard, SwitchButton,
                                       Theme)

skin.install()
skin.applyGlobal(app)
theme.applyTheme(Theme.DARK)

import app.view.auxiliary_interface as AU                             # noqa: E402
import app.view.setting_interface as SI                               # noqa: E402

_failures = []
_widgets = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail != '' else ''))

    if not ok:
        _failures.append(name)


def keep(widget):
    _widgets.append(widget)
    return widget


def pump(times=12):
    for _ in range(times):
        app.processEvents()


def build(cls, width=1094, height=1421):
    page = keep(cls())
    page.resize(width, height)
    page.show()
    pump(20)
    return page


def titles(page):
    rows = [c for c in page.findChildren(SettingCard) if c.isVisibleTo(page)]
    out = []

    for card in rows:
        label = getattr(card, 'titleLabel', None)

        if label is None:
            continue

        label.ensurePolished()
        out.append(label.font().pixelSize())

    return out


print('1) 两页卡片标题同一字号（13）')

auxPage = build(AU.AuxiliaryInterface)
settingPage = build(SI.SettingInterface)

auxSizes = titles(auxPage)
settingSizes = titles(settingPage)

check('其他功能页标题全是 13', set(auxSizes) == {13}, sorted(set(auxSizes)))
check('设置页标题全是 13', set(settingSizes) == {13}, sorted(set(settingSizes)))
check('两页字号一致', set(auxSizes) == set(settingSizes),
      (sorted(set(auxSizes)), sorted(set(settingSizes))))

print('\n2) 切主题不抹字号（`__refreshThemeStyles` 走同一 builder）')

for name, page in (('设置页', settingPage), ('其他功能页', auxPage)):
    before = set(titles(page))

    theme.applyTheme(Theme.LIGHT)

    if hasattr(page, 'applyTheme'):
        page.applyTheme()

    pump(8)

    after = set(titles(page))

    theme.applyTheme(Theme.DARK)

    if hasattr(page, 'applyTheme'):
        page.applyTheme()

    pump(8)

    back = set(titles(page))

    check(f'{name} 浅色下仍是 13', after == before, (sorted(before), sorted(after)))
    check(f'{name} 切回深色仍是 13', back == before, (sorted(before), sorted(back)))

print('\n3) 行高 56 / 开关 40×24 且无文字')

rows = [c for c in auxPage.findChildren(SettingCard)
        if c.isVisibleTo(auxPage) and not isinstance(c, ExpandGroupSettingCard)]
check(f'普通行高全为 {SS.ROW_H}', {c.height() for c in rows} == {SS.ROW_H},
      sorted({c.height() for c in rows}))

switches = [s for s in auxPage.findChildren(SwitchButton)
            if s.isVisibleTo(auxPage)]
check(f'{len(switches)} 个开关尺寸 {SS.SWITCH_W}×{SS.SWITCH_H}',
      {(s.width(), s.height()) for s in switches}
      == {(SS.SWITCH_W, SS.SWITCH_H)},
      sorted({(s.width(), s.height()) for s in switches}))
check('开关文本为空', all((s.text or '') == '' for s in switches),
      sorted({(s.text or '') for s in switches}))
check('开关 label 不可见', all(not s.label.isVisible() for s in switches),
      [s.label.isVisible() for s in switches][:3])

print('\n4) 分组编号只在 accessibleName')

for serial, group in zip(('01', '02', '03', '04'),
                         (auxPage.bpGroup, auxPage.gameGroup,
                          auxPage.clientGroup, auxPage.profileGroup)):
    title = group.titleLabel.text()
    check(f'组标题无编号（{title}）', serial not in title, title)
    check(f'accessibleName 带 {serial}',
          group.accessibleName().startswith(serial), group.accessibleName())

print()

if _failures:
    print(f'断言 {len(_failures)} 条失败: {_failures}')
    sys.exit(1)

print('卡片语言回归全部通过')
