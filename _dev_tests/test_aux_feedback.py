# coding:utf-8
"""B5-5 拍板①：四个执行按钮的反馈 + 荣耀徽章的等级闸门

验收口径（lead 原文）：
  * 四个按钮各点一次，`InfoBar` 分别记录到 success /（失败分支）warning，文案非空；
  * 徽章等级 < 525 时按钮**直接禁用 + 说明原因**，不能等点了才提示失败。

`@asyncSlot` 只有在 running loop 里才会真正执行 —— 所以整个用例跑在
`loop.run_until_complete()` 里，点完按钮 `await asyncio.sleep(0)` 让它落地。

运行: python _dev_tests/test_aux_feedback.py
"""
import asyncio
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot_fb_')

from PyQt5.QtWidgets import QApplication                             # noqa: E402

app = QApplication(sys.argv)

from app.common import skin, theme                                    # noqa: E402
from app.common.qfluentwidgets import Theme                           # noqa: E402

skin.install()
skin.applyGlobal(app)
theme.applyTheme(Theme.DARK)

import app.view.auxiliary_interface as AU                             # noqa: E402

_failures = []
_bar = []
_side = []

# 去重 / 落点那一段要用真 InfoBar（数 widget、量 geometry），先留一份原装
_RealInfoBar = AU.InfoBar


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail != '' else ''))

    if not ok:
        _failures.append(name)


class StubBar:
    """把 InfoBar 的四条出口换成记录器"""

    @staticmethod
    def _record(kind, title, content, **kwargs):
        _bar.append((kind, title, content))

    @staticmethod
    def success(**kwargs):
        StubBar._record('success', **kwargs)

    @staticmethod
    def warning(**kwargs):
        StubBar._record('warning', **kwargs)

    @staticmethod
    def error(**kwargs):
        StubBar._record('error', **kwargs)


def drain(app, rounds=8):
    """把 @asyncSlot 派出去的协程跑完"""
    async def _drain():
        for _ in range(rounds):
            await asyncio.sleep(0)
            app.processEvents()

    return _drain()


async def clickAndWait(card, button, app):
    """点一下，等它落地，返回这一下产生的 (kind, title, content) 列表"""
    before = len(_bar)
    button.click()

    for _ in range(8):
        await asyncio.sleep(0)
        app.processEvents()

    return _bar[before:]


async def checkScatteredExits(page):
    """4 处散装 InfoBar 收编后的文案：每一条都必须带「改成了什么」

    原来的四处用的是各自的内联闭包 / TOP_RIGHT / 甚至 `parent=窗口的另一个页面`，
    文案分别是「应用 / 操作成功」「请稍候」「设置文件权限失败」「暂无」。
    """
    rows = {}
    AU.win_window.lastErrorCode = 0
    AU.win_window.isAdmin = lambda: True

    # (1) 个人背景：应用的是「英雄 · 皮肤」
    background = page.profileBackgroundCard
    background.chosenSkinId = 103
    background.chosenChampionName = '阿狸'
    background.chosenSkinName = 'K/DA 阿狸'

    class StubManager:
        """没连客户端时 connector.manager 是 None，这里只补这一个方法"""

        def getSkinAugments(self, skinId):
            return None

    realManager = AU.connector.manager
    AU.connector.manager = StubManager()
    applied = []

    async def setBackground(skinId):
        applied.append(skinId)

    AU.connector.setProfileBackground = setBackground
    background.pushButton.setEnabled(True)

    rows['个人背景'] = await clickAndWait(background, background.pushButton, app)

    check('个人背景：真的调了 setProfileBackground', applied == [103], applied)
    check('个人背景：文案带英雄名 + 皮肤名',
          bool(rows['个人背景'])
          and '阿狸' in rows['个人背景'][0][2]
          and 'K/DA' in rows['个人背景'][0][2],
          rows['个人背景'][0] if rows['个人背景'] else None)
    check('个人背景：不再是「操作成功」',
          all('操作成功' not in r[1] + r[2] for r in rows['个人背景']),
          rows['个人背景'])

    AU.connector.manager = realManager

    # (2) 观战：成功 / 不在对局 两条分支都要带召唤师名
    spectate = page.spectateCard
    spectate.spectateNameComboBox.setText('阿水#0001')
    spectated = []

    async def spectateOk(name):
        spectated.append(name)

    async def spectateNotInGame(name):
        raise AU.SummonerNotInGame(name)

    AU.connector.spectate = spectateOk
    rows['观战·成功'] = await clickAndWait(spectate, spectate.button, app)

    check('观战：文案带召唤师名',
          bool(rows['观战·成功']) and '阿水#0001' in rows['观战·成功'][0][2],
          rows['观战·成功'][0] if rows['观战·成功'] else None)
    check('观战：成功落到 success',
          bool(rows['观战·成功']) and rows['观战·成功'][0][0] == 'success',
          rows['观战·成功'])

    AU.connector.spectate = spectateNotInGame
    rows['观战·不在对局'] = await clickAndWait(spectate, spectate.button, app)

    check('观战：失败落到 warning（原来是 error）',
          bool(rows['观战·不在对局']) and rows['观战·不在对局'][0][0] == 'warning',
          rows['观战·不在对局'])
    check('观战：失败文案 anche 带召唤师名',
          bool(rows['观战·不在对局']) and '阿水#0001' in rows['观战·不在对局'][0][2],
          rows['观战·不在对局'][0] if rows['观战·不在对局'] else None)

    # (3) 锁定配置：拿真实临时文件走 chmod，成功 / 失败两条路都验
    class FakeCfg:
        def __init__(self, folder):
            self.lolFolder = folder

        def get(self, item):
            return self.lolFolder

    realCfg = AU.cfg
    lockCard = page.lockConfigCard
    lockCard.switchButton.setEnabled(True)

    lockRoot = tempfile.mkdtemp(prefix='mmot_lock_')
    # 卡的路径算法是 `<客户端目录>/../Game/Config/PersistedSettings.json`，
    # 所以配置文件在 lockRoot 下，客户端目录取它下面的一个子目录
    configDir = os.path.join(lockRoot, 'Game', 'Config')
    os.makedirs(configDir, exist_ok=True)
    clientDir = os.path.join(lockRoot, 'client')
    os.makedirs(clientDir, exist_ok=True)
    settings = os.path.join(configDir, 'PersistedSettings.json')
    open(settings, 'w').close()

    try:
        AU.cfg = FakeCfg(clientDir)
        before = len(_bar)
        lockCard.switchButton.setChecked(not lockCard.switchButton.isChecked())

        for _ in range(6):
            await asyncio.sleep(0)
            app.processEvents()

        rows['锁定配置·开'] = _bar[before:]

        mode = os.stat(settings).st_mode & 0o777
        check('锁定配置：文件真的变成只读（0444）', mode == 0o444, oct(mode))
        check('锁定配置：文案说清「已锁定」+ 只读',
              bool(rows['锁定配置·开'])
              and '已锁定' in rows['锁定配置·开'][0][1]
              and '只读' in rows['锁定配置·开'][0][2],
              rows['锁定配置·开'][0] if rows['锁定配置·开'] else None)

        # 再点回来：解锁
        before = len(_bar)
        lockCard.switchButton.setChecked(False)

        for _ in range(6):
            await asyncio.sleep(0)
            app.processEvents()

        rows['锁定配置·关'] = _bar[before:]
        mode = os.stat(settings).st_mode & 0o777
        check('锁定配置：解锁后文件变可写（0666）', mode == 0o666, oct(mode))
        check('锁定配置：解锁也有一条反馈',
              bool(rows['锁定配置·关'])
              and '已解锁' in rows['锁定配置·关'][0][1],
              rows['锁定配置·关'][0] if rows['锁定配置·关'] else None)

        # 失败分支：没选客户端目录 -> warning + 说清原因（而不是「错误 / 权限失败」）
        AU.cfg = FakeCfg([])
        before = len(_bar)
        lockCard.switchButton.setEnabled(True)
        lockCard.switchButton.setChecked(True)

        for _ in range(6):
            await asyncio.sleep(0)
            app.processEvents()

        rows['锁定配置·失败'] = _bar[before:]

        check('锁定配置失败：落到 warning',
              bool(rows['锁定配置·失败'])
              and rows['锁定配置·失败'][0][0] == 'warning',
              rows['锁定配置·失败'])
        check('锁定配置失败：原因具体到「客户端目录」',
              bool(rows['锁定配置·失败'])
              and '目录' in rows['锁定配置·失败'][0][2],
              rows['锁定配置·失败'][0] if rows['锁定配置·失败'] else None)
        check('锁定配置失败：开关弹回去',
              lockCard.switchButton.isChecked() is False,
              str(lockCard.switchButton.isChecked()))
    finally:
        AU.cfg = realCfg

    # (4) 好友请求：成功 / 失败都带名字
    #     这张卡目前**没有挂到页面上**（死类，B8 再删），所以单独构造一个实例来验；
    #     收编的意义正在于此 —— 它哪天被接回来，反馈口径也是同一套
    friend = AU.FriendRequestCard(AU.tr('好友请求') if hasattr(AU, 'tr')
                                 else '好友请求', 'content', None)
    check('好友请求卡确实不在页面上（死类，B8 处理）',
          not hasattr(page, 'friendRequestCard'))
    friend.lineEdit.setText('小虎#8888')
    sent = []

    async def sendOk(name):
        sent.append(name)

    async def sendBoom(name):
        raise RuntimeError('not found')

    AU.connector.sendFriendRequest = sendOk
    rows['好友请求·成功'] = await clickAndWait(friend, friend.button, app)

    check('好友请求：文案带收件人', bool(rows['好友请求·成功'])
          and '小虎#8888' in rows['好友请求·成功'][0][2],
          rows['好友请求·成功'][0] if rows['好友请求·成功'] else None)

    AU.connector.sendFriendRequest = sendBoom
    rows['好友请求·失败'] = await clickAndWait(friend, friend.button, app)

    check('好友请求失败：落到 warning 且带名字',
          bool(rows['好友请求·失败'])
          and rows['好友请求·失败'][0][0] == 'warning'
          and '小虎#8888' in rows['好友请求·失败'][0][2],
          rows['好友请求·失败'][0] if rows['好友请求·失败'] else None)

    # 出口唯一的静态证据：**本文件**只允许 notify 里那一处三元组
    # （`match_detail_view` / `career_interface` / `main_window` / `multi_lol_path_setting`
    #   里还有 7 处散装 InfoBar，那是 B7「统一反馈语言」的活，不在本文件范围）
    source = open(os.path.join(ROOT, 'app', 'view',
                               'auxiliary_interface.py'),
                  encoding='utf-8').read()
    exits = source.count('InfoBar.success') + source.count('InfoBar.warning') \
        + source.count('InfoBar.error')

    check('本文件只有 notify 一处出口（3 条 kind 绑定）', exits == 3, exits)
    check('本文件没有第二处散装 InfoBarPosition.TOP_RIGHT',
          source.count('InfoBarPosition.TOP_RIGHT') == 0,
          source.count('InfoBarPosition.TOP_RIGHT'))

    return rows


async def checkSilentApplies(page, app):
    """三个「点完什么都不发生」的执行按钮：现在也走 notify，且带值"""
    rows = {}

    # 在线状态
    status = page.onlineStatusCard
    status.lineEdit.setText('摸鱼中')
    pushed = []

    async def setStatus(text):
        pushed.append(text)

    AU.connector.setOnlineStatus = setStatus
    rows['在线状态'] = await clickAndWait(status, status.pushButton, app)

    check('在线状态：文案带状态文本',
          bool(rows['在线状态']) and '摸鱼中' in rows['在线状态'][0][2],
          rows['在线状态'][0] if rows['在线状态'] else None)

    # 空文本 -> warning，而不是静默什么都不做
    status.lineEdit.setText('   ')
    rows['在线状态·空'] = await clickAndWait(status, status.pushButton, app)

    check('在线状态（空文本）：warning 且说明原因',
          bool(rows['在线状态·空'])
          and rows['在线状态·空'][0][0] == 'warning',
          rows['在线状态·空'])

    # 在线可用状态
    availability = page.onlineAvailabilityCard
    availability.comboBox.setCurrentText(availability.tr("离开"))
    avail = []

    async def setAvailability(value):
        avail.append(value)

    AU.connector.setOnlineAvailability = setAvailability
    rows['在线可用状态'] = await clickAndWait(
        availability, availability.pushButton, app)

    check('在线可用状态：调的是 away', avail == ['away'], avail)
    check('在线可用状态：文案带「离开」',
          bool(rows['在线可用状态'])
          and avail == ['away'] and '离开' in rows['在线可用状态'][0][2],
          rows['在线可用状态'][0] if rows['在线可用状态'] else None)

    # 段位展示（三个下拉都选好，按钮才可点）
    tier = page.profileTierCard
    tier.rankModeBox.setCurrentText(tier.tr("单双排"))
    tier.tierBox.setCurrentText(tier.tr("钻石"))
    tier.divisionBox.setCurrentText('II')
    shown = []

    async def setTier(queue, tierName, division):
        shown.append((queue, tierName, division))

    AU.connector.setTierShowed = setTier
    rows['段位展示'] = await clickAndWait(tier, tier.pushButton, app)

    check('段位展示：调的是 RANKED_SOLO_5x5/DIAMOND/II',
          shown == [('RANKED_SOLO_5x5', 'DIAMOND', 'II')], shown)
    check('段位展示：文案带模式 + 段位 + 小段',
          bool(rows['段位展示'])
          and '单双排' in rows['段位展示'][0][2]
          and '钻石' in rows['段位展示'][0][2]
          and 'II' in rows['段位展示'][0][2],
          rows['段位展示'][0] if rows['段位展示'] else None)

    return rows


async def checkDedupeAndGeometry(page, app):
    """去重（真 InfoBar 才有 widget 可数）+ 右下角落点覆盖了什么"""
    from PyQt5.QtWidgets import QPushButton, QComboBox
    from app.common.qfluentwidgets import LineEdit, SwitchButton

    def alive(widget):
        """被 closeEvent 回收掉的 widget 再问 isVisible 会抛 RuntimeError"""
        if widget is None:
            return False

        try:
            return widget.isVisible()
        except RuntimeError:
            return False

    AU.InfoBar = _RealInfoBar
    lines = []

    for _ in range(3):
        app.processEvents()

    first = AU.notify(page.removeTokensCard, 'success', '已移除成就代币',
                      '共清掉 3 个成就代币')

    for _ in range(4):
        app.processEvents()

    second = AU.notify(page.removeTokensCard, 'success', '已移除成就代币',
                       '共清掉 9 个成就代币')

    for _ in range(4):
        app.processEvents()

    live = AU._LIVE_TOASTS.get(page, {})
    check('去重：同标题只留 1 条', list(live) == ['已移除成就代币'], list(live))
    check('去重：留下的那条是后弹的',
          not alive(first) and alive(second),
          f'old.alive={alive(first)} new.alive={alive(second)}')
    check('去重：留下的那条写的是新值',
          alive(second) and '9' in second.contentLabel.text(),
          second.contentLabel.text() if alive(second) else '已回收')

    # 文案不同的另一条，应当照常并排显示（去重是按标题，不是按父窗口）
    AU.notify(page.removeTokensCard, 'warning', '没能重启客户端',
              '客户端可能没响应，稍后再试')

    for _ in range(4):
        app.processEvents()

    live = AU._LIVE_TOASTS.get(page, {})
    check('去重：不同标题互不影响',
          sorted(live) == ['已移除成就代币', '没能重启客户端'], sorted(live))

    # ---- 落点：右下角 24px 边距，量一下压住了什么 ----
    # 1120x800 是主窗口内容区在 1280x800 下的真实大小
    page.resize(1120, 800)

    for _ in range(6):
        app.processEvents()

    # 先把还挂着的清掉：BOTTOM_RIGHT 是**向上堆叠**的，留着旧的量到的就是第二层
    for title, old in list(live.items()):
        live.pop(title, None)

        if alive(old):
            old.close()

    for _ in range(4):
        app.processEvents()

    bar = AU.notify(page.removeTokensCard, 'success', '已移除成就代币',
                    '共清掉 3 个成就代币')

    for _ in range(6):
        app.processEvents()

    # 落点是滑入动画的**终点**。这里直接把动画拨到末尾（offscreen 里没有
    # 真实的 200ms 可等），否则量到的是起点 —— 贴着右边缘外面的那个位置
    slide = bar.property('slideAni')

    if slide is not None:
        slide.setCurrentTime(slide.duration())

    for _ in range(4):
        app.processEvents()

    rect = bar.geometry()
    lines.append(f'页面 {page.width()}x{page.height()}，'
                 f'toast {rect.width()}x{rect.height()} @ '
                 f'({rect.left()},{rect.top()})')

    under, buttons = [], []
    fullyCovered = []
    coveredOwnButton = []

    def ownerCard(widget):
        """这个控件属于哪张设置卡（拿卡片标题当名字，好读）"""
        node = widget.parent()

        while node is not None and node is not page:
            label = getattr(node, 'titleLabel', None)

            if label is not None and hasattr(label, 'text'):
                return label.text()

            node = node.parent()

        return type(widget).__name__

    for widget in page.findChildren(object):
        if not hasattr(widget, 'geometry') or widget is bar:
            continue

        if not hasattr(widget, 'isVisible') or not widget.isVisible() \
                or widget.width() <= 0:
            continue

        # 只统计**能点的**东西：被 toast 压住的文字无所谓，压住按钮才是问题
        if not isinstance(widget, (QPushButton, QComboBox, SwitchButton,
                                   LineEdit)):
            continue

        topLeft = widget.mapTo(page, widget.rect().topLeft())
        area = widget.rect().translated(topLeft)

        if not area.intersects(rect):
            continue

        share = area.intersected(rect).height() / max(1, widget.height())
        label = f'{ownerCard(widget)}/{type(widget).__name__}'

        under.append(label)
        buttons.append(f'{label}(压住 {share:.0%})')

        if share >= 0.99:
            fullyCovered.append(label)

            if widget is page.removeTokensCard.pushButton:
                coveredOwnButton.append(label)

    lines.append('压住的可点控件：' + ('、'.join(buttons) if buttons else '无'))

    check('toast 贴着右下角 24px 边距',
          rect.right() == page.width() - 25
          and rect.bottom() == page.height() - 25,
          f'right={rect.right()}/{page.width() - 25} '
          f'bottom={rect.bottom()}/{page.height() - 25}')

    # 反馈压住别的卡片的按钮是可以接受的（5s 自散、可手动关），
    # 但**不许压住刚点的那一个** —— 用户连点两次时看不见自己点的是什么
    check('toast 没压住触发它的那个按钮',
          not coveredOwnButton, coveredOwnButton)

    return lines


async def main():
    AU.InfoBar = StubBar
    AU.win_window.lastErrorCode = 0
    AU.win_window.isAdmin = lambda: True

    calls = []

    async def tokens():
        calls.append('removeTokens')

    async def tokenCount():
        calls.append('getChallengeTokenCount')

        return 7

    async def crest():
        calls.append('removePrestigeCrest')

    async def restart():
        calls.append('restartClient')

    async def fix():
        calls.append('fixLCUWindow')

        return True

    async def currentSummoner():
        return {'summonerLevel': 600}

    AU.connector.getCurrentSummoner = currentSummoner
    AU.connector.removeTokens = tokens
    AU.connector.getChallengeTokenCount = tokenCount
    AU.connector.removePrestigeCrest = crest
    AU.connector.restartClient = restart
    AU.fixLCUWindow = fix

    page = AU.AuxiliaryInterface()
    page.resize(1094, 1200)
    page.show()

    for _ in range(16):
        app.processEvents()

    kindsByButton = {}

    four = (('修复客户端窗口', page.fixDpiCard, 'fixLCUWindow', '窗口'),
            ('重启客户端', page.restartClientCard, 'restartClient', '排队'),
            ('移除成就代币', page.removeTokensCard, 'removeTokens', '7'),
            ('移除荣耀徽章', page.removePrestigeCrestCard, 'removePrestigeCrest',
             '荣耀徽章'))

    # 徽章卡默认禁用（等级未同步时），这里先给它一个够用的等级
    page.removePrestigeCrestCard.setSummonerLevel(600)

    for label, card, expectCall, expectText in four:
        beforeBar = len(_bar)
        beforeCall = len(calls)
        card.pushButton.click()

        for _ in range(6):
            await asyncio.sleep(0)
            app.processEvents()

        hit = calls[beforeCall:]
        bars = _bar[beforeBar:]
        kindsByButton[label] = [(kind, title, content) for kind, title, content in bars]

        check(f'{label}: 点到 {expectCall}', expectCall in hit, hit)
        check(f'{label}: 有 1 条反馈', len(bars) == 1, bars)
        check(f'{label}: success 且文案非空',
              bool(bars) and bars[0][0] == 'success'
              and bool(bars[0][1].strip()) and bool(bars[0][2].strip()),
              bars[0] if bars else None)
        check(f'{label}: 文案点到了关键信息（{expectText}）',
              bool(bars) and expectText in bars[0][2], bars[0][2] if bars else '')

    # ---- 失败分支：副作用抛异常时必须落到 warning ----
    async def brokenTokens():
        raise RuntimeError('lcu down')

    AU.connector.removeTokens = brokenTokens
    beforeBar = len(_bar)
    page.removeTokensCard.pushButton.click()

    for _ in range(6):
        await asyncio.sleep(0)
        app.processEvents()

    bars = _bar[beforeBar:]
    check('失败分支: warning 且文案非空',
          bool(bars) and bars[0][0] == 'warning'
          and bool(bars[0][1].strip()) and bool(bars[0][2].strip()),
          bars[0] if bars else None)

    # ---- 等级闸门：必须是**同一个实例**上的切换，而不是两个实例各构造一次 ----
    crestCard = page.removePrestigeCrestCard

    crestCard.setSummonerLevel(524)
    check('等级 524：按钮禁用', not crestCard.pushButton.isEnabled())
    check('等级 524：给出原因（含 525）',
          '525' in crestCard.pushButton.toolTip(), crestCard.pushButton.toolTip())

    crestCard.setSummonerLevel(525)
    check('等级 525：按钮可点', crestCard.pushButton.isEnabled())
    check('等级 525：清掉解释', crestCard.pushButton.toolTip() == '',
          crestCard.pushButton.toolTip())

    # 换账号 / 等级变动会掉回 524，这条才是真正会走的路
    crestCard.setSummonerLevel(599)
    check('同一实例 525 -> 599：仍然可点', crestCard.pushButton.isEnabled())

    crestCard.setSummonerLevel(524)
    check('同一实例 599 -> 524：重新禁用',
          not crestCard.pushButton.isEnabled())
    check('同一实例 599 -> 524：原因跟着换',
          '（当前 524 级）' in crestCard.pushButton.toolTip(),
          crestCard.pushButton.toolTip())

    crestCard.setSummonerLevel(525)
    check('同一实例 524 -> 525：又变可点',
          crestCard.pushButton.isEnabled() and crestCard.pushButton.toolTip() == '')

    # ---- 剩下 4 处散装出口：全部收编，且文案带「改成了什么」 ----
    extra = await checkScatteredExits(page)

    # ---- 三个静默的执行按钮（原来点完什么都没发生） ----
    silent = await checkSilentApplies(page, app)

    # ---- 去重 + 右下角覆盖：用真 InfoBar 才量得到 ----
    geometry = await checkDedupeAndGeometry(page, app)

    print()
    print('四按钮 InfoBar.kinds() 实测：')

    for label, rows in kindsByButton.items():
        kinds = [row[0] for row in rows]
        text = rows[0][1] + ' / ' + rows[0][2] if rows else ''
        print(f'  {label:<8} kinds={kinds}  文案={text}')

    print()
    print('收编的 4 处散装出口：')

    for label, rows in extra.items():
        kinds = [row[0] for row in rows]
        text = rows[0][1] + ' / ' + rows[0][2] if rows else ''
        print(f'  {label:<10} kinds={kinds}  文案={text}')

    print()
    print('三个静默按钮补的反馈：')

    for label, rows in silent.items():
        kinds = [row[0] for row in rows]
        text = rows[0][1] + ' / ' + rows[0][2] if rows else ''
        print(f'  {label:<12} kinds={kinds}  文案={text}')

    print()
    print('右下角覆盖（toast 落点 vs 页面上的可点控件）：')

    for line in geometry:
        print(f'  {line}')

    page.close()
    page.deleteLater()

    for _ in range(3):
        app.processEvents()


loop = asyncio.new_event_loop()

try:
    loop.run_until_complete(main())
finally:
    loop.close()

print()

if _failures:
    print(f'断言 {len(_failures)} 条失败: {_failures}')
    sys.exit(1)

print('执行按钮反馈与等级闸门全部通过')
