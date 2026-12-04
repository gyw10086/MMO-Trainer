# coding:utf-8
"""总览 [03] 好友动态的段位文字（`friend_activity._rankText`）

为什么有这条
------------
用户报：好友是**超凡大师**，总览 [03]「好友动态」显示「未定级」；点进他的
生涯页，段位卡却是「超凡大师 177 LP」。数据没缺，是 `_rankText` 的判断
**顺序**反了：

    if tier in ('', '--') or division == 'NA': return '未定级'   # 先拦
    if tier in ('大师', '宗师', '王者'): return f'{tier} {points}LP'  # 永远走不到

大师 / 宗师 / 王者没有分段，LCU 的 `division` 恒给 `'NA'`，所以三个 apex
段位全被第一行拦成「未定级」—— **所有**大师以上好友都错，不是一个号。

既有的 `test_friend_activity.py` / `test_friend_rate.py` 用的是
`division='I'` 这种真实数据里不存在的形状，所以一直是绿的（假安全）。

这里锁六件事：

1. **apex 段位**（MASTER / GRANDMASTER / CHALLENGER + division `'NA'`）出
   `大师 177LP` / `宗师 xxxLP` / `王者 xxxLP`：不带 `'NA'` 字样、没有双空格。
2. **有分段的不被改坏**：DIAMOND III 78 仍然是 `钻石 III 78LP`。
3. **真未定级的三种形状**（tier `''` / `queueMap` 里没有 `RANKED_SOLO_5x5`
   / `rankInfo=None`）仍然是 `未定级`，而且「有 tier 没分段」的残数据也不瞎拼。
4. **判据不许写两份** —— apex 判定必须和对局详情（`match_detail_view.rankText`）
   是同一个对象：断言用 `is` 比函数对象（比字符串的话另抄一张同义表也能过），
   并且往唯一那张 `rank_card._APEX` 里塞一个假段位，两边必须同时认。
5. **真实数据形状** —— 直接喂 `景严严严#29950` 的 LCU
   `/lol-ranked/v1/ranked-stats/{puuid}` 原文片段（单双 MASTER/NA/177，
   灵活 DIAMOND/III/78），并且走一遍 `summarizeActivity()` 确认总览行拿到
   的就是这个字符串。
6. **到控件** —— 用户看的不是字符串而是行组件里的 QLabel。真实 queueMap
   → `summarizeActivity()` → `FriendActivityRow` 一路不 mock，断言行内
   段位标签的实际文本是 `大师 177LP`（`_rankText()` 对、界面仍显示未定级
   的那种 Bug 才算被抓死）。

硬规范：不读写用户 `%APPDATA%\\Seraphine`（APPDATA 先指到临时目录再
import app）；不连客户端；不 mock 被测函数本身。

运行: cd F:\\code\\MMO-Trainer\\source && D:\\ANACONDA\\python.exe _dev_tests\\test_friend_rank_text.py
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# 这条必须先于任何 app.* 的 import：config 会往 %APPDATA%\Seraphine 写文件
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-rank-')

from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication(sys.argv)

from app.components import friend_activity as faMod  # noqa: E402
from app.components import match_detail_view as mdvMod  # noqa: E402
from app.components import rank_card  # noqa: E402
from app.components.friend_activity import (FriendActivityRow,  # noqa: E402
                                            _rankText)
from app.lol.tools import translateTier  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def soloRank(tier='Diamond', division='III', points=78) -> dict:
    """LCU `ranked-stats` 里单双那一项的最小形状"""
    return {'queueMap': {'RANKED_SOLO_5x5': {
        'tier': tier, 'division': division, 'leaguePoints': points}}}


# 真实客户端数据：景严严严#29950，puuid 24d3dda3-d51e-5f4b-a69e-7b34e20f825b
REAL_RANK_INFO = {
    'queueMap': {
        'RANKED_SOLO_5x5': {
            'tier': 'MASTER', 'division': 'NA', 'leaguePoints': 177,
            'wins': 39, 'losses': 0,
            'highestTier': 'MASTER', 'highestDivision': 'NA',
            'previousSeasonEndTier': 'DIAMOND',
            'previousSeasonEndDivision': 'I',
        },
        'RANKED_FLEX_SR': {
            'tier': 'DIAMOND', 'division': 'III', 'leaguePoints': 78,
            'wins': 12, 'losses': 0,
            'highestTier': 'DIAMOND', 'highestDivision': 'II',
            'previousSeasonEndTier': 'PLATINUM',
            'previousSeasonEndDivision': 'II',
        },
    }
}


print('0. 前置：这条测试跑在中文段位名下（不然后面的字面量断言没意义）')

shortMaster = translateTier('MASTER', short=True)
check('translateTier(MASTER) -> 大师', shortMaster == '大师', shortMaster)
check('translateTier(GRANDMASTER) -> 宗师',
      translateTier('GRANDMASTER', short=True) == '宗师',
      translateTier('GRANDMASTER', short=True))
check('translateTier(CHALLENGER) -> 王者',
      translateTier('CHALLENGER', short=True) == '王者',
      translateTier('CHALLENGER', short=True))


print('\n1. apex 段位：division 恒为 NA，但必须显示「大段位 + LP」')

APEX_CASES = [
    ('MASTER', '大师', 177),
    ('GRANDMASTER', '宗师', 233),
    ('CHALLENGER', '王者', 812),
]

for raw, label, lp in APEX_CASES:
    text = _rankText(soloRank(raw, 'NA', lp))
    check(f'{raw} + division NA -> {label} {lp}LP',
          text == f'{label} {lp}LP', text)
    check(f'{raw} 不带 NA 字样', 'NA' not in text, text)
    check(f'{raw} 没有双空格 / 首尾空白',
          '  ' not in text and text == text.strip(), repr(text))

# 0 LP 的宗师（刚升上来）也要认，不能被 `points or 0` 之类判成空
check('GRANDMASTER + NA + 0LP -> 宗师 0LP',
      _rankText(soloRank('GRANDMASTER', 'NA', 0)) == '宗师 0LP',
      _rankText(soloRank('GRANDMASTER', 'NA', 0)))


print('\n2. 有分段的不能被改坏')

check('DIAMOND III 78 -> 钻石 III 78LP',
      _rankText(soloRank('DIAMOND', 'III', 78)) == '钻石 III 78LP',
      _rankText(soloRank('DIAMOND', 'III', 78)))
check('PLATINUM IV 12 -> 铂金 IV 12LP',
      _rankText(soloRank('PLATINUM', 'IV', 12)) == '铂金 IV 12LP',
      _rankText(soloRank('PLATINUM', 'IV', 12)))
check('EMERALD I 99 -> 翡翠 I 99LP',
      _rankText(soloRank('EMERALD', 'I', 99)) == '翡翠 I 99LP',
      _rankText(soloRank('EMERALD', 'I', 99)))
check('IRON II 4 -> 黑铁 II 4LP',
      _rankText(soloRank('IRON', 'II', 4)) == '黑铁 II 4LP',
      _rankText(soloRank('IRON', 'II', 4)))


print('\n3. 真未定级 / 残数据 -> 未定级')

check('rankInfo=None', _rankText(None) == '未定级', _rankText(None))
check('rankInfo={}', _rankText({}) == '未定级', _rankText({}))
check('queueMap 是空字典', _rankText({'queueMap': {}}) == '未定级',
      _rankText({'queueMap': {}}))
check('queueMap 里没有 RANKED_SOLO_5x5（只打过灵活）',
      _rankText({'queueMap': {'RANKED_FLEX_SR': {
          'tier': 'DIAMOND', 'division': 'III', 'leaguePoints': 78}}})
      == '未定级')
check('tier 空串（真没打过排位）',
      _rankText(soloRank('', '', 0)) == '未定级', _rankText(soloRank('', '', 0)))
check('非 apex 却给 division NA（残数据，不拼 NA 出来）',
      _rankText(soloRank('DIAMOND', 'NA', 78)) == '未定级',
      _rankText(soloRank('DIAMOND', 'NA', 78)))
check('非 apex 且 division 空（残数据）',
      _rankText(soloRank('DIAMOND', '', 78)) == '未定级',
      _rankText(soloRank('DIAMOND', '', 78)))
check('queueMap 值为 None（接口偶发）',
      _rankText({'queueMap': {'RANKED_SOLO_5x5': None}}) == '未定级',
      _rankText({'queueMap': {'RANKED_SOLO_5x5': None}}))


print('\n4. 大小写 / 字符串形状都要认')

for raw in ('MASTER', 'Master', 'master'):
    text = _rankText(soloRank(raw, 'NA', 177))
    check(f'tier={raw!r} -> 大师 177LP', text == '大师 177LP', text)

check("leaguePoints 是字符串 '177'（SGP 偶尔给字符串）",
      _rankText(soloRank('MASTER', 'NA', '177')) == '大师 177LP',
      _rankText(soloRank('MASTER', 'NA', '177')))


print('\n5. apex 判据只有一份（与对局详情同源）')

check('friend_activity.isApex 就是 rank_card.isApex（同一个函数对象）',
      faMod.isApex is rank_card.isApex,
      getattr(faMod.isApex, '__module__', '?'))
check('对局详情用的也是同一个对象',
      mdvMod.isApex is rank_card.isApex,
      getattr(mdvMod.isApex, '__module__', '?'))
check('friend_activity 没有另抄一份 apex 集合',
      not hasattr(faMod, '_APEX'), sorted(dir(faMod))[:3])
check('对局详情没有另抄一份 apex 集合',
      not hasattr(mdvMod, '_APEX'))

# 真·同源：往唯一那张集合里塞一个假段位，两个页面必须同时认。
# 光比 is 只能证明「导的是同一个名字」，这一条才证明「查的是同一张表」。
FAKE = '测试段位'
rank_card._APEX.add(FAKE)

try:
    original = faMod.translateTier
    faMod.translateTier = lambda orig, short=False: FAKE if orig else '--'

    try:
        friendText = _rankText(soloRank('MASTER', 'NA', 5))
    finally:
        faMod.translateTier = original

    detailText = mdvMod.rankText({'rankInfo': True, 'tier': FAKE, 'lp': 5})
    check(f'往 _APEX 加一项 {FAKE!r}：好友动态也认（查的是同一张表）',
          friendText == f'{FAKE} 5LP', friendText)
    check(f'往 _APEX 加一项 {FAKE!r}：对局详情也认', detailText == f'{FAKE} · 5 LP',
          detailText)
finally:
    rank_card._APEX.discard(FAKE)

check('假段位已清掉（不影响后面的用例）', FAKE not in rank_card._APEX)
check('清掉后好友动态不再认它',
      _rankText(soloRank('MASTER', 'NA', 177)) == '大师 177LP',
      _rankText(soloRank('MASTER', 'NA', 177)))

# 反向证明：两条链路是**两个独立调用点**，不是「一条链路自证」。
# 只把对局详情那个名字换成常量 True，好友动态不该跟着变 —— 否则说明
# 两边其实是同一个入口（那样「同源」这条断言就没牙了）。
origDetailIsApex = mdvMod.isApex
mdvMod.isApex = lambda tier: True

try:
    # 详情侧吃的是本地化全名（'璀璨钻石'），交给 `_SHORT` 缩成 '钻石'
    detailForceApex = mdvMod.rankText({'rankInfo': True, 'tier': '璀璨钻石',
                                       'division': 'III', 'lp': 78})
    friendDiamond = _rankText(soloRank('DIAMOND', 'III', 78))
finally:
    mdvMod.isApex = origDetailIsApex

check('只改详情侧判据：详情把钻石也当 apex（证明它自己走到 isApex）',
      detailForceApex == '钻石 · 78 LP', detailForceApex)
check('同一时刻好友动态不受影响（证明它不是转调详情那条链路）',
      friendDiamond == '钻石 III 78LP', friendDiamond)
check('详情侧判据已还原',
      mdvMod.rankText({'rankInfo': True, 'tier': '璀璨钻石',
                       'division': 'III', 'lp': 78}) == '钻石 Ⅲ · 78 LP')
check('好友动态侧判据没被上一段动过',
      _rankText(soloRank('DIAMOND', 'III', 78)) == '钻石 III 78LP')


print('\n6. 真实客户端数据形状（景严严严#29950 原文片段）')

real = _rankText(REAL_RANK_INFO)
check('单双 MASTER/NA/177 -> 大师 177LP', real == '大师 177LP', real)
check('没有把灵活（钻石 III 78）串进来',
      real != '钻石 III 78LP' and '钻石' not in real, real)

summary = faMod.summarizeActivity([], REAL_RANK_INFO, 'PUUID-REAL',
                                  {'name': '景严严严', 'tagLine': '29950'})
check('summarizeActivity 透传（总览行拿到的就是这个字符串）',
      summary['rankText'] == '大师 177LP', summary['rankText'])
check('名字没被段位修坏',
      (summary['name'], summary['tagLine']) == ('景严严严', '29950'),
      (summary['name'], summary['tagLine']))

flexOnly = faMod.summarizeActivity(
    [], {'queueMap': {'RANKED_FLEX_SR': REAL_RANK_INFO['queueMap']['RANKED_FLEX_SR']}},
    'PUUID-REAL')
check('只有灵活段位时仍显示未定级（单双没打过）',
      flexOnly['rankText'] == '未定级', flexOnly['rankText'])


print('\n7. 端到端到控件：真实 queueMap -> summarizeActivity -> 行内段位 QLabel')

# 上面所有用例都只断言 `_rankText()` 的字符串。用户看到的不是字符串，是
# 行组件里那个 QLabel —— 中间还有 `summarizeActivity()` 的字典装配和
# `FriendActivityRow.__init__` 的取值，任何一层写错都能让「函数对、界面错」。
# 这一段**不 mock `_rankText`**，一路走到控件文本。


def rowLabelTexts(row):
    """行里所有 QLabel 的文本（黑盒：不依赖控件顺序 / 私有属性名）"""
    return [label.text() for label in row.findChildren(QLabel)]


def buildRow(summary):
    row = FriendActivityRow(summary)
    row.resize(754, FriendActivityRow.HEIGHT)
    row.show()
    app.processEvents()
    return row


# 7.1 真实数据：超凡大师 177LP
realRow = buildRow(faMod.summarizeActivity(
    [], REAL_RANK_INFO, 'PUUID-REAL',
    {'name': '景严严严', 'tagLine': '29950'}))

try:
    texts = rowLabelTexts(realRow)
    check('行内出现「大师 177LP」', '大师 177LP' in texts, texts)
    check('行内没有「未定级」', '未定级' not in texts, texts)

    # 定位到那个段位标签本身，别拿「某个标签恰好对」当证据
    rankLabel = realRow._FriendActivityRow__rank
    check('段位 QLabel 文本 == 大师 177LP',
          rankLabel.text() == '大师 177LP', repr(rankLabel.text()))
    check('段位 QLabel 没有被挤成省略号 / 空串',
          rankLabel.text() not in ('', '...'), repr(rankLabel.text()))
    check('名字标签没被段位串坏',
          '景严严严' in texts and '#29950' in texts, texts)
finally:
    realRow.deleteLater()

# 7.2 有分段的：行内仍是 钻石 III 78LP（改顺序不能把普通段位改坏）
diaSummary = faMod.summarizeActivity(
    [], {'queueMap': {'RANKED_SOLO_5x5': {
        'tier': 'DIAMOND', 'division': 'III', 'leaguePoints': 78, 'wins': 12,
        'losses': 0}}}, 'PUUID-DIA')
diaRow = buildRow(diaSummary)

try:
    texts = rowLabelTexts(diaRow)
    check('行内出现「钻石 III 78LP」', '钻石 III 78LP' in texts, texts)
    check('行内没有「未定级」', '未定级' not in texts, texts)
finally:
    diaRow.deleteLater()

# 7.3 真未定级：行内才该出现「未定级」
noneRow = buildRow(faMod.summarizeActivity([], None, 'PUUID-NONE'))

try:
    texts = rowLabelTexts(noneRow)
    check('没段位的行显示「未定级」', '未定级' in texts, texts)
    check('没段位的行不凭空造段位',
          not any('LP' in t for t in texts), texts)
finally:
    noneRow.deleteLater()

app.processEvents()

print()
if _failures:
    print(f'FAILED {len(_failures)}: {_failures}')
    sys.exit(1)

print('ALL PASS')
