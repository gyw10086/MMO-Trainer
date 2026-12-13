# coding:utf-8
"""公告小红点回归

跑法：
    python _dev_tests/test_notice_dot.py

守四件事：

1. 什么时候该亮：「有新公告」「有比本地新的版本」「点开过的不再亮」
2. 导航上那颗点真的画出来了（取像素，不是看代码）
3. 公告中心：有更新 / 只有公告 两种形态，且不出现重复的「公告」标题
4. 启动时不再弹模态框打扰人（改成亮点了）
"""

import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication, QLabel                 # noqa: E402

app = QApplication(sys.argv)

from app.common import theme                                     # noqa: E402
from app.common.design_tokens import color                       # noqa: E402
from app.common.qfluentwidgets import setThemeColor              # noqa: E402

theme.applyTheme(theme.Theme.DARK)
setThemeColor(color('accent'), save=False)

FAILED = []


def check(name, ok, detail=''):
    print(('  ok  ' if ok else '  FAIL') + f'  {name}' + (f'  ({detail})' if detail else ''))

    if not ok:
        FAILED.append(name)


def testState():
    print('\n== 状态判定 ==')

    from app.common.notice_state import (dotTip, dotVisible, parseVersion,
                                         unseenNotice, unseenVersion)

    check('v2.4.0 解析', parseVersion('v2.4.0') == (2, 4, 0))
    check('2.5 解析', parseVersion('2.5') == (2, 5))
    check('v2.4.0-full 只取数字段', parseVersion('v2.4.0-full') == (2, 4, 0))
    check('空串解析成 (0,)', parseVersion('') == (0,))

    check('没读过的公告算新', unseenNotice('abc', '') is True)
    check('读过的不算新', unseenNotice('abc', 'abc') is False)
    check('没有公告不亮', unseenNotice('', '') is False)

    check('远端更新且本地旧 → 新版本',
          unseenVersion('2.5.0', '', '2.4.0') is True)
    check('同版本不算', unseenVersion('2.4.0', '', '2.4.0') is False)
    check('点开过就不再算新',
          unseenVersion('2.5.0', '2.5.0', '2.4.0') is False)
    check('远端更旧不算', unseenVersion('2.3.0', '', '2.4.0') is False)

    check('有新版本就亮', dotVisible('', '', '2.5.0', '', '2.4.0') is True)
    check('都读过就不亮',
          dotVisible('sha1', 'sha1', '2.5.0', '2.5.0', '2.4.0') is False)

    tip = dotTip('sha1', '', '2.5.0', '', '2.4.0')
    check('提示同时说版本和公告', 'v2.5.0' in tip and '新公告' in tip, tip)
    check('没内容时提示为空', dotTip('', '', '', '', '2.4.0') == '')


def testConfigKey():
    print('\n== 配置 ==')

    from app.common.config import cfg

    check('lastSeenUpdate 存在', hasattr(cfg, 'lastSeenUpdate'))
    check('默认空串', cfg.get(cfg.lastSeenUpdate) == '')


def testNavDotPaints():
    print('\n== 导航上的点 ==')

    from app.common import nav_skin
    from app.common.icons import Icon
    from app.common.qfluentwidgets import NavigationPushButton

    nav_skin.install()

    button = NavigationPushButton(Icon.ALERT, '公告', True)
    button.resize(120, 36)
    button.show()
    app.processEvents()

    def redPixels(dot):
        """扫全图找「红点」像素：位置随 compacted 布局变，不能写死坐标"""
        button.notifyDot = dot
        button.update()
        app.processEvents()

        img = button.grab().toImage()
        hits = []

        for x in range(img.width()):
            for y in range(img.height()):
                px = img.pixelColor(x, y)

                if px.red() > 150 and px.red() - px.green() > 40:
                    hits.append((x, y, px.name()))

        return hits

    on = redPixels(True)
    off = redPixels(False)

    check('点亮时有红点像素', len(on) >= 9, f'{len(on)} px {on[:3]}')
    check('不亮时没有红点', len(off) == 0, f'{len(off)} px')
    check('红点用的是令牌红', any(p[2].lower().startswith('#e0') for p in on),
          str(on[:3]))

    button.close()


def testDialog():
    print('\n== 公告中心 ==')

    from app.view.dialogs.notice import NoticeCenterDialog

    update = {'tag_name': 'v2.5.0', 'body': '## 本次更新\n\n- 新增赛后复盘\n'}
    notice = '### 标题\n\n正文一行\n'

    withUpdate = NoticeCenterDialog(notice, update)
    withUpdate.show()
    app.processEvents()

    check('有更新时 hasUpdate', withUpdate.hasUpdate() is True)

    texts = [w.text() for w in withUpdate.findChildren(QLabel) if w.text()]
    check('显示「发现新版本」', '发现新版本' in texts, str(texts))
    check('版本文案带箭头',
          any('v2.4.0 → v2.5.0' in t or '→' in t for t in texts))
    check('有更新时出现「公告」小标题', texts.count('公告') == 2, str(texts))

    from app.common.qfluentwidgets import PushButton

    buttons = [b.text() for b in withUpdate.findChildren(PushButton)]
    check('有「查看更新」按钮', '查看更新' in buttons, str(buttons))

    withUpdate.close()

    onlyNotice = NoticeCenterDialog(notice, {})
    onlyNotice.show()
    app.processEvents()

    check('没更新时 hasUpdate', onlyNotice.hasUpdate() is False)
    texts = [w.text() for w in onlyNotice.findChildren(QLabel) if w.text()]
    check('只有公告时不再重复小标题', texts.count('公告') == 1, str(texts))
    check('弹窗比有更新时矮', onlyNotice.height() < 520,
          f'{onlyNotice.height()}')

    onlyNotice.close()


def testNoStartupPopup():
    print('\n== 启动不再弹框 ==')

    src = io.open(os.path.join(ROOT, 'app', 'view', 'main_window.py'),
                  encoding='utf-8').read()
    start = src.find('def checkNotice')
    end = src.find('def __openNoticeCenter')
    body = src[start:end]

    check('checkNotice 里不再 emit 公告弹窗',
          'showNoticeMessageBox.emit' not in body)
    check('checkNotice 走公告中心', 'triggerByUser' in body)
    check('开弹窗走信号（线程里不能 new QDialog）',
          'showNoticeCenter.emit()' in body
          and 'self.__openNoticeCenter()' not in body)
    check('拉公告失败也开中心，不让点击石沉大海',
          body.count('showNoticeCenter.emit()') >= 2)
    check('亮点逻辑聚焦在 itemWidget',
          "getattr(item, 'itemWidget', None)" in src)


def main():
    testState()
    testConfigKey()
    testNavDotPaints()
    testDialog()
    testNoStartupPopup()

    print()

    if FAILED:
        print(f'失败 {len(FAILED)} 项: {FAILED}')
        sys.exit(1)

    print('公告小红点回归全部通过')


if __name__ == '__main__':
    main()
