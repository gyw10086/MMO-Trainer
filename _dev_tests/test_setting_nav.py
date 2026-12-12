# coding:utf-8
"""B5-6 设置页骨架：六组导航的胶囊 + 编号进 accessibleName + 路径行高

拍板项（lead）：
  1. `navBox` 按规范 160，按钮随之 128×32（内边距 16）；
  2. 选中态改成**胶囊** `bgSelected` + `accent` 文字，和主侧栏同一语言
     （B2 已经把主侧栏的左竖条拆了，这里还留着就是两套）；
  3. `01~06` 编号不画、进 `accessibleName`；
  4. 路径选择弹窗的行高 40（原来 44）。

运行: python _dev_tests/test_setting_nav.py
"""
import os
import re
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_nav_')

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PyQt5.QtCore import QPoint                                        # noqa: E402
from PyQt5.QtWidgets import QApplication                               # noqa: E402

app = QApplication(sys.argv)

from app.common import qss_tokens, skin, theme                         # noqa: E402
from app.common.design_tokens import RADIUS, color                     # noqa: E402
from app.common.qfluentwidgets import Theme                            # noqa: E402

skin.install()
skin.applyGlobal(app)
theme.applyTheme(Theme.DARK)

import app.view.setting_interface as SI                                # noqa: E402
from app.components.multi_lol_path_setting import PathTabItem          # noqa: E402

_failures = []
_passed = 0


def check(name, ok, detail=''):
    global _passed

    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail != '' else ''))

    if ok:
        _passed += 1
    else:
        _failures.append(name)


def pump(n=16):
    for _ in range(n):
        app.processEvents()


def main():
    view = SI.SettingInterface()
    view.resize(1094, 820)
    view.show()
    pump(24)

    # ---- 1. 骨架尺寸 ----
    nav = view.navBox
    check('navBox 按规范 160 宽', nav.width() == SI.NAV_WIDTH,
          f'{nav.width()} vs {SI.NAV_WIDTH}')

    buttons = view.navButtons
    check('六个导航按钮', len(buttons) == 6, len(buttons))
    check('按钮 128 = 160 - 左右各 16',
          all(b.width() == 128 for b in buttons),
          [b.width() for b in buttons])
    check('按钮高 32', all(b.height() == 32 for b in buttons),
          [b.height() for b in buttons])

    # ---- 2. 选中态 = 胶囊 ----
    style = buttons[0].styleSheet()
    checked = style.split('QPushButton:checked')[1].split('}')[0]

    check('选中底走 bgSelected 令牌', color('bgSelected') in checked, checked)
    check('选中字用正文墨色（accent 压不住这个底，见样式注释）',
          f'color: {color("text")}' in checked, checked)
    check('胶囊圆角 = radiusMd',
          f'border-radius: {RADIUS["md"]}px' in style, style)
    check('不再有左竖条（border-left 已删）', 'border-left' not in style, style)

    # 选中态真的画出来了：取选中按钮右侧空白处的像素，必须不是页底
    view._SettingInterface__switchGroup(0)
    pump(10)
    pixmap = view.widget().grab()
    image = pixmap.toImage()
    pos = buttons[0].mapTo(view.widget(),
                           QPoint(buttons[0].width() - 10, buttons[0].height() // 2))
    pixel = image.pixel(pos)
    hexPixel = '#%02X%02X%02X' % ((pixel >> 16) & 0xFF, (pixel >> 8) & 0xFF,
                                  pixel & 0xFF)
    check('选中底不是透明（真的铺了色）', hexPixel.lower() != color('bgWindow').lower(),
          f'{hexPixel} vs bgWindow {color("bgWindow")}')

    # 文字压在这个**实测底色**上必须过 4.5（12px 小字）。WCAG 公式就地实现，
    # 不和 `design/_qa/ink_audit.py` 互相 import（测试要能独立跑）
    def luminance(hexColor: str) -> float:
        value = hexColor.lstrip('#')[-6:]
        channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]

        def linear(c):
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        r, g, b = (linear(c) for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((luminance(color('text')), luminance(hexPixel)), reverse=True)
    ratio = (hi + 0.05) / (lo + 0.05)
    check('选中字在实测底色上过 4.5', ratio >= 4.5,
          f'{color("text")} on {hexPixel} = {ratio:.2f}')

    # ---- 3. 编号进 accessibleName ----
    codes = ['01', '02', '03', '04', '05', '06']

    for btn, code in zip(buttons, codes):
        check(f'「{btn.text()}」的 accessibleName 带 {code}',
              btn.accessibleName() == f'{code} {btn.text()}',
              btn.accessibleName())

    check('可见文本里没有编号',
          all(not b.text().startswith(('01', '02', '03', '04', '05', '06'))
              for b in buttons),
          [b.text() for b in buttons])

    # ---- 4. 切组：只有一个是选中的，页头跟着变 ----
    view._SettingInterface__switchGroup(3)
    pump(10)

    checkedNow = [i for i, b in enumerate(buttons) if b.isChecked()]
    check('切组后只有一个是选中态', checkedNow == [3], checkedNow)
    # 页头只暴露 setTitle/setSec，标题与编号都落在 accessibleName 上（编号不画）
    check('页头跟着换（窗口与外观）',
          view.pageHead.accessibleName().startswith('窗口与外观'),
          view.pageHead.accessibleName())
    check('页头编号跟着换（SEC-04）',
          view.pageHead.property('section') == 'SEC-04',
          view.pageHead.property('section'))

    # ---- 5. 换主题：胶囊跟着换色（不是写死的） ----
    darkStyle = buttons[0].styleSheet()
    theme.applyTheme(Theme.LIGHT)
    skin.applyGlobal(app)
    pump(14)

    lightStyle = buttons[0].styleSheet()
    check('换主题后导航样式被重铺', lightStyle != darkStyle,
          f'dark={color("accent")}')
    lightChecked = lightStyle.split('QPushButton:checked')[1].split('}')[0]
    check('浅色选中底也跟着换成浅色 bgSelected',
          color('bgSelected') in lightChecked, lightChecked)
    check('浅色选中字仍是正文墨色',
          f'color: {color("text")}' in lightChecked, lightChecked)

    theme.applyTheme(Theme.DARK)
    skin.applyGlobal(app)
    pump(14)

    # ---- 6. 路径行高 40 ----
    item = PathTabItem('D:/Games/League of Legends')
    check('路径行高 40（规范值）', item.height() == 40, item.height())
    check('路径行宽 400', item.width() == 400, item.width())
    check('sizeHint 也跟着是 40', item.sizeHint().height() == 40,
          item.sizeHint().height())

    # 圆角：qss 里必须是 `@r-md@`（解析成 8），不能被全局 `DraggableItem` 的 r-lg 带走
    qssFile = skin.qssFileFor('draggable_widget')
    raw = open(qssFile, encoding='utf-8').read()
    resolved = qss_tokens.resolve(raw)

    check('路径行在 qss 里单独写了 PathTabItem 规则',
          'PathTabItem' in raw, raw.strip().splitlines()[:6])
    rule = re.search(r'PathTabItem\s*\{([^}]*)\}', resolved)
    body = rule.group(1).strip() if rule else ''

    check('它的圆角解析成 radiusMd（8px，不是 r-lg 的 12）',
          f'border-radius: {RADIUS["md"]}px' in body, body or resolved[:80])

    item.deleteLater()
    view.close()
    view.deleteLater()
    pump(8)

    print()

    if _failures:
        print(f'断言 {len(_failures)} 条失败: {_failures}')
        return 1

    print(f'设置页导航与路径行高全部通过（{_passed} 条）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
