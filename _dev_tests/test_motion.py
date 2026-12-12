# coding:utf-8
"""B0 动效层回归：motion.py 的地基正确性

覆盖（对应架构文档 2.4 的 6 个坑与 R8）：
  - 自带 effect 的控件：动效**整场跳过**，原 effect 对象身份不变、未被销毁
  - 没有 effect 的控件：动画期间挂临时 effect，结束后干净卸掉
  - 重复调用不叠加（同一控件只留 1 个 animation group）
  - `motionEnabled() == False` 时零动画、零 effect
  - `_FadeSlide.draw()` 能真的画出来（抓图不崩）
  - `easePop().amplitude() == 0.5`（过冲 1.2）
  - `DUR` 与 tokens.css 逐项一致

运行: python _dev_tests/test_motion.py
"""
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_motion_')

from PyQt5.QtCore import (QCoreApplication, QEvent,  # noqa: E402
                          QParallelAnimationGroup, Qt)
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import (QApplication, QGraphicsDropShadowEffect,  # noqa: E402
                             QWidget)
from PyQt5 import sip  # noqa: E402

app = QApplication(sys.argv)

from app.common import motion  # noqa: E402
from app.common.design_tokens import DUR  # noqa: E402

failures = []


def check(name, cond, detail=''):
    print(f'{"PASS" if cond else "FAIL"}  {name}'
          + (f'  ({detail})' if detail and not cond else ''))

    if not cond:
        failures.append(name)


def makeWidget(size=(120, 60)):
    w = QWidget()
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.resize(*size)
    w.show()
    app.processEvents()

    return w


def animationCount(widget):
    """只数「动画组」：一个 group 下面挂着 opacity/offset 若干子动画"""
    for _ in range(3):
        app.processEvents()
        # deleteLater 发的是 DeferredDelete 事件，processEvents 默认不处理它
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    return len(widget.findChildren(QParallelAnimationGroup))


print('自带 effect 的控件（R8）')

w = makeWidget()
shadow = QGraphicsDropShadowEffect(w)
shadow.setBlurRadius(12)
w.setGraphicsEffect(shadow)
app.processEvents()

result = motion.fadeIn(w, ms=60)
check('自带 effect 时 fadeIn 直接跳过（返回 None）', result is None, str(result))
check('原 effect 对象身份不变', w.graphicsEffect() is shadow)
check('原 effect 未被销毁', not sip.isdeleted(shadow))
QTest.qWait(120)
check('动画跑完原 effect 还在', w.graphicsEffect() is shadow)
check('没有留下任何动画对象', animationCount(w) == 0, animationCount(w))
w.close()

print('\n普通控件：临时 effect 装上再卸掉')

w = makeWidget()
group = motion.fadeIn(w, ms=80, dy=6)
check('fadeIn 返回动画组', group is not None)
check('动画期间挂了 _FadeSlide', isinstance(w.graphicsEffect(), motion._FadeSlide),
      type(w.graphicsEffect()).__name__)
check('isAnimating 为真', motion.isAnimating(w))
check('动画对象只有 1 组', animationCount(w) == 1, animationCount(w))

# 抓图会走 effect.draw()，这一行不崩就说明 draw 实现是好的
pixmap = w.grab()
check('_FadeSlide.draw 不崩且画得出东西', not pixmap.isNull(),
      f'{pixmap.width()}x{pixmap.height()}')

QTest.qWait(220)
check('结束后临时 effect 被卸掉', w.graphicsEffect() is None,
      type(w.graphicsEffect()).__name__)
check('结束后动画对象被清', animationCount(w) == 0, animationCount(w))
check('结束后 isAnimating 为假', not motion.isAnimating(w))
w.close()

print('\n重复调用不叠加（P2）')

w = makeWidget()
motion.fadeIn(w, ms=200)
motion.fadeIn(w, ms=200)
motion.popIn(w, ms=200)
check('连调 3 次仍只有 1 组动画', animationCount(w) == 1, animationCount(w))
check('仍在播（没有叠加也没有卡死）', motion.isAnimating(w))
motion.stop(w)
check('stop 后 effect 卸掉', w.graphicsEffect() is None)
check('stop 后动画对象清空', animationCount(w) == 0, animationCount(w))
w.close()

print('\n减弱动效（零动画）')

motion.setMotionEnabled(False)
w = makeWidget()
check('关闭后 fadeIn 返回 None', motion.fadeIn(w, ms=200) is None)
check('关闭后没有 effect', w.graphicsEffect() is None)
check('关闭后没有动画对象', animationCount(w) == 0, animationCount(w))
hidden = makeWidget()
hidden.hide()
motion.fadeOut(hidden, ms=200)
check('关闭后 fadeOut 立即隐藏', not hidden.isVisible())
motion.setMotionEnabled(True)
w.close()
hidden.close()

print('\n曲线与常量')

check('easePop().amplitude() == 0.5', abs(motion.easePop().amplitude() - 0.5) < 1e-9,
      motion.easePop().amplitude())
check('easePop 每次返回新对象', motion.easePop() is not motion.easePop())
check('DUR["modal"] == 240', DUR['modal'] == 240, DUR['modal'])
check('DUR["shimmer"] == 1400', DUR['shimmer'] == 1400, DUR['shimmer'])

CANDIDATES = [
    os.environ.get('MMOT_TOKENS_CSS') or '',
    os.path.abspath(os.path.join(ROOT, '..', 'design', 'mockups', 'tokens.css')),
    r'D:\WorkBuddy存储\gongzuo\游戏\design\mockups\tokens.css',
]
tokensPath = next((p for p in CANDIDATES if p and os.path.exists(p)), '')

if tokensPath:
    text = open(tokensPath, encoding='utf-8').read()
    pairs = dict(re.findall(r'(--[a-z0-9-]+)\s*:\s*([^;]+);', text))
    check('DUR["base"] == tokens.css --dur-base',
          DUR['base'] == int(pairs['--dur-base'].strip().rstrip('ms')),
          f'{DUR["base"]} vs {pairs["--dur-base"]}')
    check('DUR["slow"] == tokens.css --dur-slow',
          DUR['slow'] == int(pairs['--dur-slow'].strip().rstrip('ms')),
          f'{DUR["slow"]} vs {pairs["--dur-slow"]}')
else:
    print('      跳过 tokens.css 对照（文件不在本机）')

print('\n父子 effect（P4）')

parentWidget = makeWidget((300, 200))
child = QWidget(parentWidget)
child.resize(120, 60)
shadow2 = QGraphicsDropShadowEffect(parentWidget)
parentWidget.setGraphicsEffect(shadow2)
app.processEvents()
result = motion.fadeIn(child, ms=60)
check('祖先已有 effect 时跳过', result is None, str(result))
check('子控件未被挂 effect', child.graphicsEffect() is None)
check('祖先 effect 未被动', parentWidget.graphicsEffect() is shadow2)
parentWidget.close()

print()
if failures:
    print(f'{len(failures)} 项失败: ' + ', '.join(failures))
    sys.exit(1)

print('动效层全部通过')
