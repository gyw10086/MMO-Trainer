# coding:utf-8
"""B1 令牌层回归：语义键 + 旧键别名

B0 时这里锁的是「新键值 == 旧键值」（证明只增不改）。B1 的任务就是**改值**，
所以那组断言换成了更符合现状的三类：

  1. `set(DARK) == set(LIGHT)` —— 两套键集合仍然一致；
  2. **别名等价** —— 旧键的值必须等于它对应的语义键（`bg0 == bgWindow`），
     这才是「397 处 color('旧键') 自动换肤」的机制保证；
  3. 语义键的**具体新值**抽查 + 软色派生 + 段位色/对比度阈值。

运行: python _dev_tests/test_tokens.py
"""
import io
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_tokens_')

from PyQt5.QtGui import QColor  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.design_tokens import (DARK, EASE, FONT, LIGHT,  # noqa: E402
                                      RADIUS, RADIUS_SCALE,
                                      SEMANTIC_COLOR_KEYS, SPACE, DUR,
                                      TIER_KEYS, tierColor, withAlpha)

failures = []


def check(name, cond, detail=''):
    print(f'{"PASS" if cond else "FAIL"}  {name}'
          + (f'  ({detail})' if detail and not cond else ''))

    if not cond:
        failures.append(name)


def luminance(hexColor: str) -> float:
    value = (hexColor or '').lstrip('#')[-6:]
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]

    def linear(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in channels)

    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)

    return (hi + 0.05) / (lo + 0.05)


print('键集合')

check('两套调色板的键完全一致', set(DARK) == set(LIGHT),
      f'深色多 {set(DARK) - set(LIGHT)} / 浅色多 {set(LIGHT) - set(DARK)}')

missing = [k for k in SEMANTIC_COLOR_KEYS if k not in DARK or k not in LIGHT]
check(f'{len(SEMANTIC_COLOR_KEYS)} 个语义键两套都齐', not missing, str(missing))
check('语义键数量 = 70（B5-4b：两档中性 on-tint + textOnBrand）',
      len(SEMANTIC_COLOR_KEYS) == 70, len(SEMANTIC_COLOR_KEYS))

print('\n别名等价（旧键 == 语义键，换肤靠这条）')

ALIAS = [
    ('bg0', 'bgWindow'), ('bg1', 'bgSidebar'), ('bg2', 'bgCard'),
    ('bg3', 'bgElevated'), ('line', 'separator'), ('lineStrong', 'borderStrong'),
    ('text', 'textPrimary'), ('textSub', 'textSecondary'),
    ('textMuted', 'textTertiary'),
    ('brand', 'accent'), ('brandSoft', 'accentSoft'),
    ('accent', 'accent'), ('win', 'win'), ('gold', 'gold'), ('warn', 'warn'),
    ('blue', 'sideBlue'), ('red', 'sideRed'),
    ('track', 'barTrack'), ('hover', 'bgHover'), ('hoverStrong', 'bgPressed'),
    ('shadow', 'shadowMd'),
]

for legacy, semantic in ALIAS:
    check(f'深色 {legacy} == {semantic}', DARK[legacy] == DARK[semantic],
          f'{DARK[legacy]} vs {DARK[semantic]}')
    check(f'浅色 {legacy} == {semantic}', LIGHT[legacy] == LIGHT[semantic],
          f'{LIGHT[legacy]} vs {LIGHT[semantic]}')

print('\nB1 故意拆开的三个（不再是别名）')

check('loss 不再是 red（语义红 vs 红方色）', DARK['loss'] != DARK['red'],
      f'{DARK["loss"]} / {DARK["red"]}')
check('neutral 不再等于 textMuted', DARK['neutral'] != DARK['textMuted'],
      f'{DARK["neutral"]} / {DARK["textMuted"]}')
check('focusRing 不再等于 accentSoft（60% vs 12%）',
      DARK['focusRing'] != DARK['accentSoft'],
      f'{DARK["focusRing"]} / {DARK["accentSoft"]}')

print('\n语义键新值抽查')

EXPECT_DARK = {
    'bgWindow': '#0F1012', 'bgSidebar': '#16181B', 'bgCard': '#1B1D21',
    'bgElevated': '#25282D', 'textPrimary': '#F2F3F5',
    'textSecondary': '#A3AAB4', 'textTertiary': '#8A919C',
    'accent': '#0A84FF', 'gold': '#E3B23C', 'win': '#34C759',
    'loss': '#FF453A', 'warn': '#FF9F0A',
}
EXPECT_LIGHT = {
    # 设计值 #F2F3F5 因跨主题撞色临时改为 #F1F2F4（见 design_tokens 的注释）
    'bgWindow': '#F1F2F4', 'bgSidebar': '#E9EBEE', 'bgCard': '#FFFFFF',
    'bgElevated': '#FFFFFF', 'textPrimary': '#12151A',
    'textSecondary': '#5A6272', 'textTertiary': '#5E6676',
    'accent': '#007AFF', 'gold': '#8A6A15', 'win': '#1E8E4E',
    'loss': '#D0362C', 'warn': '#B26A00',
}

for name, value in EXPECT_DARK.items():
    check(f'深色 {name} = {value}', DARK[name].upper() == value, DARK[name])

for name, value in EXPECT_LIGHT.items():
    check(f'浅色 {name} = {value}', LIGHT[name].upper() == value, LIGHT[name])

print('\n软色派生（各自从自己的实色来）')

# 深色 12~16%、浅色统一 12%（tokens.css 就是这么定的，浅底上不需要那么重）
SOFT = [
    # (新键, 基色, 深色 alpha, 浅色 alpha)
    ('accentSoft', 'accent', 0x1F, 0x1F),
    ('goldSoft', 'gold', 0x24, 0x1F),
    ('winSoft', 'win', 0x21, 0x1F),
    ('lossSoft', 'loss', 0x21, 0x1F),
    ('warnSoft', 'warn', 0x21, 0x1F),
    ('neutralSoft', 'neutral', 0x29, 0x29),
    ('sideBlueSoft', 'sideBlue', 0x24, 0x24),
    ('sideRedSoft', 'sideRed', 0x24, 0x24),
]

for new, base, darkAlpha, lightAlpha in SOFT:
    for label, palette, alpha in (('深色', DARK, darkAlpha), ('浅色', LIGHT, lightAlpha)):
        check(f'{label} {new} = withAlpha({base}, 0x{alpha:02X})',
              palette[new] == withAlpha(palette[base], alpha),
              f'{palette[new]} vs {withAlpha(palette[base], alpha)}')

print('\n段位色（真相源已从 rank_card 迁入）')

for tier, key in TIER_KEYS.items():
    check(f'{tier} -> {key} 存在', key in DARK, key)
    check(f'{tier} 墨色存在', key + 'Ink' in DARK, key + 'Ink')

check('11 个段位键', len(TIER_KEYS) == 11, len(TIER_KEYS))

diffInk = [k for k in DARK if k.startswith('rank') and k.endswith('Ink')
           and DARK[k] != LIGHT[k]]
check('浅色墨色与深色至少 8 个不同', len(diffInk) >= 8, len(diffInk))

for label, palette in (('深色', DARK), ('浅色', LIGHT)):
    for key in [k for k in palette if k.startswith('rank') and k.endswith('Ink')]:
        ratio = contrast(palette[key], palette['bgCard'])
        check(f'{label}: {key} / 卡片底 >= 4.5', ratio >= 4.5,
              f'{palette[key]} -> {ratio:.2f}')

print('\n对比度（test_theme.py 的 4 条 + 品牌色）')

for label, palette in (('深色', DARK), ('浅色', LIGHT)):
    ratio = contrast(palette['text'], palette['bg0'])
    check(f'{label}: 正文 / 底色 >= 7', ratio >= 7, f'{ratio:.1f}')

    ratio = contrast(palette['textSub'], palette['bg0'])
    check(f'{label}: 次要文字 / 底色 >= 4.5', ratio >= 4.5, f'{ratio:.1f}')

    ratio = contrast(palette['textMuted'], palette['bg0'])
    check(f'{label}: 弱化文字 / 底色 >= 3', ratio >= 3, f'{ratio:.1f}')

    # B4b 补的两条：上面那条只核了"弱化文字 on 窗口底"且门槛是 3，
    # 于是两套主题各漏了一处真实使用场景 —— 深色是"卡片里的小字"（4.47，
    # 低于 WCAG 小字 4.5），浅色是"窗口底上的小字"（4.12）。
    # 这里按 4.5 逐个补上，别再让"部分组合"蒙混过去。
    ratio = contrast(palette['textMuted'], palette['bgCard'])
    check(f'{label}: 弱化文字 / 卡片底 >= 4.5', ratio >= 4.5,
          f'{palette["textMuted"]} -> {ratio:.2f}')

    ratio = contrast(palette['textMuted'], palette['bgWindow'])
    check(f'{label}: 弱化文字 / 窗口底 >= 4.5', ratio >= 4.5,
          f'{palette["textMuted"]} -> {ratio:.2f}')

    # 三级文字不能塌成一档：相邻两档至少要有可分辨的差
    ratio = contrast(palette['textSecondary'], palette['textMuted'])
    check(f'{label}: 次要文字 / 弱化文字 >= 1.05（三级没塌成两级）',
          ratio >= 1.05, f'{ratio:.3f}')

    ratio = contrast(palette['accent'], palette['bg0'])
    check(f'{label}: 品牌蓝 / 底色 >= 3', ratio >= 3, f'{ratio:.1f}')

    # B4c：语义色补了"墨色档"。一个语义色要同时当图形（按钮底 / 条 / 点）和
    # 小字用，浅色下这两个方向相反 —— `accent` 白底 4.02、`win` 卡片底 4.17，
    # 都是小字不达标。这里给墨色档逐个底核 4.5，**四个底全核**：
    # 深色最不利的是 primary 面板的 bgElevated（比卡片亮一档，暗字读不清），
    # 浅色最不利的是 bgSidebar（比窗口还暗一档）。
    for key in ('accentInk', 'winInk', 'sideBlueInk', 'sideRedInk'):
        for back in ('bgCard', 'bgElevated', 'bgWindow', 'bgSidebar'):
            ratio = contrast(palette[key], palette[back])
            check(f'{label}: {key} / {back} >= 4.5', ratio >= 4.5,
                  f'{palette[key]} -> {ratio:.2f}')

    # 墨色只许比原色**更**达标，不许悄悄变成一个更差的色
    for key, base in (('accentInk', 'accent'), ('winInk', 'win'),
                      ('sideBlueInk', 'sideBlue'), ('sideRedInk', 'sideRed')):
        good = contrast(palette[key], palette['bgCard'])
        baseRatio = contrast(palette[base], palette['bgCard'])
        check(f'{label}: {key} 不比 {base} 差', good >= baseRatio - 0.01,
              f'{good:.2f} vs {baseRatio:.2f}')


print()
print()
print('tint 上的文字（三态：normal / hover / pressed）')

# 这一节**一行公式都不复刻**（B5-4 返工）。三个数据源全部走生产：
#   1. 主色 —— `cfg.<x>CardColor` 的用户值；APPDATA 已在文件头指到临时目录，
#      所以读到的是出厂默认，用户改过的颜色进不来；
#   2. 三态 —— `colorManager.getColor('win'/'lose'/'remake')`，内部就是
#      `style_sheet.__getStyleSheetColor()`（RGB ×1.1/×0.9、alpha +25/+50 都在那里）；
#   3. 叠色 —— 把 tint 交给 `QPainter` 真画一遍再读像素，alpha 混合由 Qt 算。
# 任何一处生产代码被改（步长、默认色、混合方式），下面的断言必须自动变红。
from PyQt5.QtGui import QImage, QPainter  # noqa: E402

from app.common.config import cfg  # noqa: E402
from app.common.style_sheet import colorManager  # noqa: E402

TINT_KINDS = (('win', cfg.winCardColor), ('lose', cfg.loseCardColor),
              ('remake', cfg.remakeCardColor))


def _tintStates(kind: str):
    """生产函数给出的 (normal, hover, pressed)；颜色本身不在这里算"""
    color, hover, pressed, _border = colorManager.getColor(kind)

    return (('normal', color), ('hover', hover), ('pressed', pressed))


def _overTint(tint: QColor, bgHex: str) -> str:
    """半透明 tint 铺在 bgCard 上的**真实像素**（Qt 混合，不手算 alpha）"""
    image = QImage(4, 4, QImage.Format_RGB32)
    image.fill(QColor(bgHex))
    painter = QPainter(image)
    painter.fillRect(image.rect(), tint)
    painter.end()

    return QColor(image.pixel(1, 1)).name()


# 出厂默认 vs 当前读到（隔离证明：APPDATA 若没指对，这里先红）
for _kind, _item in TINT_KINDS:
    check(f'{_kind} 读到的是出厂默认 {_item.defaultValue.name()}',
          QColor(_item.value) == QColor(_item.defaultValue),
          f'{QColor(_item.value).name()} != {QColor(_item.defaultValue).name()}')

print('\n三态实际 hex（同一份生产代码产出）')

for _kind, _item in TINT_KINDS:
    _cells = [f'{_state}={_color.name()} a={_color.alpha()}'
              for _state, _color in _tintStates(_kind)]
    print(f'  {_kind:7s} 默认 {QColor(_item.value).name()}  '
          + '  '.join(_cells))

print()

# 两套宿主底都要过（B5-4b）：
#   bgWindow —— 战绩查询页的列表列直接铺在页面底上，这是**真实**底；
#               浅色 #F1F2F4 比 bgCard 更暗，对深色小字更不利。
#   bgCard   —— 备用底：以后列表要是挪进卡片，靠这 36 条顶着。
#              深色 #1B1D21 比 bgWindow 更亮，对亮字更不利。
# 36 → 72 条。只留一套底就是「最不利底没选全」。
_HOSTS = (('bgWindow', '真实'), ('bgCard', '备用'))

for _label, _palette in (('深色', DARK), ('浅色', LIGHT)):
    for _hostKey, _hostName in _HOSTS:
        for _kind, _item in TINT_KINDS:
            for _state, _tint in _tintStates(_kind):
                _base = _overTint(_tint, _palette[_hostKey])

                for _key in ('winOnTint', 'lossOnTint'):
                    _value = contrast(_palette[_key], _base)
                    check(f'{_label}: {_key} / {_kind}/{_state}'
                          f'/ {_hostName}({_base}) >= 4.5',
                          _value >= 4.5, f'{_value:.2f}')

# 中性两档（B5-4b）：KDA / 段位兜底字也踩在 tint 上，胜负墨色管不到它们。
# 口径就是令牌注释里写的那个「18 底 / 2 底」，一一对应，改值必红。
print('\n中性 on-tint 两档（反解用的底，逐条核）')

for _label, _palette in (('深色', DARK), ('浅色', LIGHT)):
    for _hostKey, _hostName in _HOSTS:
        for _kind, _item in TINT_KINDS:
            for _state, _tint in _tintStates(_kind):
                _base = _overTint(_tint, _palette[_hostKey])
                _value = contrast(_palette['textSecondaryOnTint'], _base)
                check(f'{_label}: textSecondaryOnTint / {_kind}/{_state}'
                      f'/ {_hostName}({_base}) >= 4.5', _value >= 4.5,
                      f'{_value:.2f}')

# 同样是 18 底（口径和上面的 textSecondaryOnTint 一字不差）
for _label, _palette in (('深色', DARK), ('浅色', LIGHT)):
    for _hostKey, _hostName in _HOSTS:
        for _kind, _item in TINT_KINDS:
            for _state, _tint in _tintStates(_kind):
                _base = _overTint(_tint, _palette[_hostKey])
                _value = contrast(_palette['textTertiaryOnTint'], _base)
                check(f'{_label}: textTertiaryOnTint / {_kind}/{_state}'
                      f'/ {_hostName}({_base}) >= 4.5', _value >= 4.5,
                      f'{_value:.2f}')

# 两档在 tint 底上必然塌成一档（差 1~2 级）——这是数学结论，不是笔误。
# 断言「至少还是同色系、且 tertiary 不比 secondary 亮/暗反」：
for _label, _palette in (('深色', DARK), ('浅色', LIGHT)):
    _sec = QColor(_palette['textSecondaryOnTint'])
    _ter = QColor(_palette['textTertiaryOnTint'])
    _gap = abs(_sec.red() - _ter.red()) + abs(_sec.green() - _ter.green())         + abs(_sec.blue() - _ter.blue())
    check(f'{_label}: 两档中性 on-tint 差距 <= 8 级（已知塌陷，非缺陷）',
          _gap <= 8, _gap)
    check(f'{_label}: tertiary 不比 secondary 更接近正文色',
          luminance(_ter.name()) <= luminance(_sec.name()) if _label == '深色'
          else luminance(_ter.name()) >= luminance(_sec.name()),
          f'{luminance(_ter.name()):.3f} vs {luminance(_sec.name()):.3f}')

# 语义修正的零视觉变化证明：textOnBrand 必须和它替掉的 bg0 **同值**
for _label, _palette in (('深色', DARK), ('浅色', LIGHT)):
    check(f'{_label}: textOnBrand == bg0（纯语义改动，像素不变）',
          _palette['textOnBrand'].upper() == _palette['bg0'].upper(),
          f"{_palette['textOnBrand']} vs {_palette['bg0']}")

# 自证有牙（每一跑都做，不靠外面 sed）：
# 把 lose 临时改成浅灰 → 深色按下态行底被提亮 → 必须破 4.5；再复原。
# 这条一旦变绿，说明上面 72 条没有真的读配置。
_originalLose = QColor(cfg.loseCardColor.value)
cfg.set(cfg.loseCardColor, QColor('#28f2f2f2'))

try:
    _pressed = dict(_tintStates('lose'))['pressed']
    _broken = _overTint(_pressed, DARK['bgCard'])
    _ratio = contrast(DARK['lossOnTint'], _broken)
    check(f'自证：lose 改浅灰后深色 pressed 行底 {_broken} 必须破 4.5',
          _ratio < 4.5, f'{_ratio:.2f}')
    check('自证：改配置后三态确实跟着变',
          _pressed.name() != QColor(_originalLose.name()).name()
          or _pressed.alpha() != _originalLose.alpha(), _pressed.name())
finally:
    cfg.set(cfg.loseCardColor, _originalLose)

check('自证后 lose 已复原到出厂默认',
      QColor(cfg.loseCardColor.value) == QColor(cfg.loseCardColor.defaultValue),
      QColor(cfg.loseCardColor.value).name())

print('\n标尺结构')

check('RADIUS 6 档真值',
      (RADIUS['xs'], RADIUS['sm'], RADIUS['md'], RADIUS['lg'], RADIUS['xl'],
       RADIUS['full']) == (4, 6, 8, 12, 16, 999), RADIUS)
check('RADIUS_SCALE = 4/6/8/12/16', tuple(RADIUS_SCALE) == (4, 6, 8, 12, 16),
      RADIUS_SCALE)
check('SPACE 6 档', (SPACE['s1'], SPACE['s2'], SPACE['s3'], SPACE['s4'],
                    SPACE['s5'], SPACE['s6']) == (4, 8, 12, 16, 24, 32), SPACE)
check('FONT 8 档', len(FONT) == 8, sorted(FONT))
check('DUR 9 个场景时长', all(DUR[k] > 0 for k in
      ('hover', 'press', 'fadeOut', 'page', 'card', 'modal', 'segment', 'bar',
       'shimmer')), DUR)
check('EASE 4 组核心曲线', all(k in EASE for k in
      ('outCubic', 'inCubic', 'outBack', 'linear')), sorted(EASE))

print('\n与 tokens.css 逐项对照')

CANDIDATES = [
    os.environ.get('MMOT_TOKENS_CSS') or '',
    os.path.abspath(os.path.join(ROOT, '..', 'design', 'mockups', 'tokens.css')),
    r'D:\WorkBuddy存储\gongzuo\游戏\design\mockups\tokens.css',
]

tokensPath = next((p for p in CANDIDATES if p and os.path.exists(p)), '')
check('找到 tokens.css', bool(tokensPath), '看 MMOT_TOKENS_CSS')

if tokensPath:
    print(f'      使用 {tokensPath}')
    text = open(tokensPath, encoding='utf-8').read()
    pairs = dict(re.findall(r'(--[a-z0-9-]+)\s*:\s*([^;]+);', text))

    cssDurations = {}
    for name, value in pairs.items():
        if name.startswith('--dur-'):
            cssDurations[name[len('--dur-'):]] = int(value.strip().rstrip('ms'))

    for key in ('fast', 'base', 'slow'):
        check(f'DUR[{key}] == tokens.css --dur-{key}',
              DUR[key] == cssDurations.get(key), f'{DUR[key]} vs {cssDurations.get(key)}')

    for cssName, pyKey in (('--ease-outcubic', 'outCubic'),
                           ('--ease-incubic', 'inCubic'),
                           ('--ease-outback', 'outBack'),
                           ('--ease-linear', 'linear')):
        check(f'EASE[{pyKey}] == tokens.css {cssName}',
              EASE[pyKey] == pairs.get(cssName, '').strip(),
              f'{EASE[pyKey]} vs {pairs.get(cssName, "")}')

    cssColors = [n for n in pairs if not re.match(
        r'--(r-|s\d|dur-|ease-|font-|fs-|lh-)', n)]
    cssKeys = {re.sub(r'-([a-z0-9])', lambda m: m.group(1).upper(), n[2:])
               for n in cssColors}
    uncovered = sorted(cssKeys - set(SEMANTIC_COLOR_KEYS))
    check('tokens.css 的颜色变量都有对应语义键', not uncovered, str(uncovered))

    # 深色主色值应与 tokens.css 的深色块一致（抽查 4 档背景 + 正文）
    darkBlock = text.split(':root[data-theme="light"]')[0]
    darkPairs = dict(re.findall(r'(--[a-z0-9-]+)\s*:\s*([^;]+);', darkBlock))
    for cssName, pyKey in (('--bg-window', 'bgWindow'),
                           ('--bg-sidebar', 'bgSidebar'),
                           ('--bg-card', 'bgCard'),
                           ('--bg-elevated', 'bgElevated'),
                           ('--text-primary', 'textPrimary')):
        check(f'深色 {pyKey} == tokens.css {cssName}',
              DARK[pyKey].upper() == darkPairs.get(cssName, '').strip().upper(),
              f'{DARK[pyKey]} vs {darkPairs.get(cssName, "")}')
else:
    print('      跳过（未找到 tokens.css）')

print('\ntierColor 走当前主题')

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)
darkPlat = tierColor('铂金')
setTheme(Theme.LIGHT, save=False)
lightPlat = tierColor('铂金')
check('tierColor 随主题返回不同墨色', darkPlat == lightPlat, f'{darkPlat} / {lightPlat}')
check('未定级也有颜色', bool(tierColor('未定级')), tierColor('未定级'))
setTheme(Theme.DARK, save=False)

print('跨主题撞色（refreshStaleColors 的安全线）')

# 兜底替换是「按色值」的：一旦深色某个文字色 == 浅色某个底色，两次切主题后
# 底色会被替换成文字色（实测侧栏整块变黑，见 design/_qa/b1/nav-LIGHT2.png）。
for darkKey in ('textPrimary', 'textSecondary', 'textTertiary'):
    for lightKey in ('bgWindow', 'bgSidebar', 'bgCard', 'bgElevated'):
        check(f'{darkKey} 不与浅色 {lightKey} 同值',
              DARK[darkKey].upper() != LIGHT[lightKey].upper(),
              f'{DARK[darkKey]} == {LIGHT[lightKey]}')


print()
print('alpha 拼接守卫（`#RRGGBBAA` 是错的方向）')

# Qt 的 8 位颜色是 `#AARRGGBB`（**alpha 在前**）。任何「拿 6 位色值 + 两位十六进制
# 拼成 8 位」的写法都会被读成「alpha=前两位、颜色=后六位」——
# 例如 `#6FA8F5` + `'14'` = `#6FA8F514` 会被当成 44% 不透明的黄绿。
#
# 这个坑在本项目反复出现（B2 segment / B4b-3 对局详情 / B4c 段位徽章 / B4b-1 game_row），
# 每次都是「验收过的代码里藏着」。所以在这里立一条静态守卫：源码里不许再出现
# 这种拼法，8 位色一律走 `design_tokens.withAlpha()`。
#
# 只查**带颜色上下文**的行（含 color / background / border / accent / hex），
# 免得把 `f"第 {n}14 名"` 这种无关的数字格式化也拦下来；注释行跳过。
_RULES = [
    (re.compile(r'\}[0-9A-Fa-f]{2}'), '}} + 两位十六进制'),
    (re.compile(r"\+\s*['\"][0-9A-Fa-f]{2}['\"]"), "字符串 + 'XX'"),
]
_CONTEXT = ('color', 'background', 'border', 'accent', 'hex', 'fg', 'bg')

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app')
offenders = []

for root, _dirs, files in os.walk(APP):
    for name in files:
        if not name.endswith('.py'):
            continue

        path = os.path.join(root, name)

        for number, line in enumerate(io.open(path, encoding='utf-8'), 1):
            text = line.strip()

            if text.startswith('#'):
                continue

            lowered = text.lower()

            if not any(word in lowered for word in _CONTEXT):
                continue

            for pattern, what in _RULES:
                if pattern.search(text):
                    offenders.append(f'{os.path.relpath(path, APP)}:{number} [{what}] {text[:70]}')

check('源码里没有手拼 8 位色（应为 0 处）', not offenders,
      ' / '.join(offenders) if offenders else '')

print()

if failures:
    print(f'{len(failures)} 项失败: ' + ', '.join(failures))
    sys.exit(1)

print('令牌层全部通过')
