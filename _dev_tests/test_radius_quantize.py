# coding:utf-8
"""B0 圆角闸门回归：quantizeRadius + MMOT_RADIUS 双模式

覆盖：
  - 架构文档 2.3 映射表逐项断言（2/3/4/5/6/7/8/9/10/11/12/14/16/20/50%/999）
  - 幂等：quantize(quantize(qss)) == quantize(qss)；quantize(square(qss)) == quantize(qss)
  - 双模式：legacy 下 12px 被清 0、token 下保持 12（这是 R2「中间态不打架」的证明）
  - legacy 分支与改造前的 `recolor(solid(square(qss)))` **逐字节相同**

运行: python _dev_tests/test_radius_quantize.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_radius_')

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common import qss_tokens, skin  # noqa: E402
from app.common.design_tokens import RADIUS  # noqa: E402
from app.common.qfluentwidgets import Theme  # noqa: E402

failures = []


def check(name, cond, detail=''):
    print(f'{"PASS" if cond else "FAIL"}  {name}'
          + (f'  ({detail})' if detail and not cond else ''))

    if not cond:
        failures.append(name)


print('映射表（架构文档 2.3）')

TABLE = [
    (0, 0), (2, 0), (3, 4), (4, 4), (5, 6), (6, 6), (7, 6),
    (8, 8), (9, 8), (10, 8), (11, 8), (12, 12), (14, 12),
    (16, 16), (20, 16), (999, 999),
]

for source, expect in TABLE:
    got = skin.quantizeRadius(f'border-radius: {source}px;')
    check(f'{source}px -> {expect}px', got == f'border-radius: {expect}px;', got)

check('50% 不动（胶囊不是风格）',
      skin.quantizeRadius('border-radius: 50%;') == 'border-radius: 50%;',
      skin.quantizeRadius('border-radius: 50%;'))
check('0px 保持 0px', skin.quantizeRadius('border-radius: 0px;') == 'border-radius: 0px;')

print('\n幂等')

SAMPLE = ('QFrame[panel="true"]{border-radius: 11px;}'
          'QPushButton{border-radius: 5px;}'
          'QLabel{border-radius: 12px;}'
          'QWidget{border-radius: 0px;}'
          'QToolTip{border-radius: 50%;}')

once = skin.quantizeRadius(SAMPLE)
twice = skin.quantizeRadius(once)
check('quantize(quantize(x)) == quantize(x)', once == twice, f'{once} vs {twice}')
# 架构文档 E0-3 写的是 `quantize(square(qss)) == quantize(qss)`，
# 这条在数学上不成立：square 先把半径全清成 0，信息已经丢了，再 quantize 只能得到 0。
# 真正该锁的两条性质是「quantize 自身幂等」和「square 覆盖一切（legacy 闸门优先）」。
check('square(quantize(x)) == square(x)（legacy 闸门覆盖一切）',
      skin.square(skin.quantizeRadius(SAMPLE)) == skin.square(SAMPLE),
      f'{skin.square(skin.quantizeRadius(SAMPLE))} vs {skin.square(SAMPLE)}')
check('square 自身幂等', skin.square(skin.square(SAMPLE)) == skin.square(SAMPLE))

print('\n双模式（R2）')

ENV = skin.RADIUS_MODE_ENV
saved = os.environ.pop(ENV, None)

try:
    check('B1 默认是 token', skin.radiusMode() == 'token', skin.radiusMode())

    os.environ[ENV] = 'legacy'
    legacyOut = skin.finish('QFrame{border-radius: 12px;}')
    check('legacy: 12px 被清成 0px', 'border-radius: 0px' in legacyOut, legacyOut)

    os.environ[ENV] = 'token'
    check('环境变量切到 token', skin.radiusMode() == 'token', skin.radiusMode())

    tokenOut = skin.finish('QFrame{border-radius: 12px;}')
    check('token: 12px 保持 12px', 'border-radius: 12px' in tokenOut, tokenOut)
    check('两模式结果不同（不会同时生效）', legacyOut != tokenOut)

    # 兼容值 / 拼写兜底：非 token 一律当 legacy
    os.environ[ENV] = 'TOKEN '
    check('大小写/空格容错', skin.radiusMode() == 'token', skin.radiusMode())
    os.environ[ENV] = 'legacy'
    check('显式 legacy 可回滚', skin.radiusMode() == 'legacy', skin.radiusMode())
    os.environ[ENV] = 'whatever'
    check('未识别的值当 token（B1 默认）', skin.radiusMode() == 'token', skin.radiusMode())
finally:
    os.environ.pop(ENV, None)

    if saved is not None:
        os.environ[ENV] = saved

print('\nlegacy 分支与改造前逐字节相同')

os.environ[ENV] = 'legacy'
before = skin.recolor(skin.solid(skin.square('QFrame{border-radius: 9px; background-color: #0078D4;}')))
after = skin.finish('QFrame{border-radius: 9px; background-color: #0078D4;}')
os.environ.pop(ENV, None)
check('finish(legacy) == recolor(solid(square()))', before == after, f'{before} vs {after}')

print('\n@r-*@ 与闸门的顺序（B1 预演）')

resolved = qss_tokens.resolve('border-radius: @r-lg@;', Theme.DARK)
check('B1: @r-lg@ 解析成 12px（RADIUS 已是真值）', resolved == 'border-radius: 12px;',
      resolved)

# 「先 resolve 再 quantize」这条链：token 保持 12，legacy 清成 0
text = resolved
os.environ[ENV] = 'token'
check('token 模式下 @r-lg@ 仍是 12px', 'border-radius: 12px' in skin.finish(text),
      skin.finish(text))

os.environ[ENV] = 'legacy'
check('legacy 模式下 @r-lg@ 被清成 0px', 'border-radius: 0px' in skin.finish(text),
      skin.finish(text))
os.environ.pop(ENV, None)

# 幂等再验一次：resolve 出的 12px 再 quantize 不会漂移
check('quantize(resolve(@r-lg@)) 仍是 12px',
      skin.quantizeRadius(text) == 'border-radius: 12px;', skin.quantizeRadius(text))

print('\n未定义占位符')

check('未知令牌原样保留',
      qss_tokens.resolve('color: @nope@;') == 'color: @nope@;',
      qss_tokens.resolve('color: @nope@;'))
check('unknown_tokens 报出未知名',
      qss_tokens.unknown_tokens('@nope@ @bg-card@') == {'nope'},
      qss_tokens.unknown_tokens('@nope@ @bg-card@'))
check('is_tokenized 判定', qss_tokens.is_tokenized('@accent@')
      and not qss_tokens.is_tokenized('#FFFFFF'))

print()
if failures:
    print(f'{len(failures)} 项失败: ' + ', '.join(failures))
    sys.exit(1)

print('圆角闸门全部通过')
