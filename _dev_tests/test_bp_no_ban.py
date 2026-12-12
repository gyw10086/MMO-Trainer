# coding:utf-8
"""BP 浮窗：没有禁选阶段的队列不显示

用户报：「大乱斗之类的没有 bp 就不用显示 bp 浮窗」。

大乱斗（450 / 2400 / 2450）是系统发牌，选人阶段只有换牌，没有 ban；
斗魂竞技场、无限火力同理。这些局里 LCU 的 champ-select session 只有
`type == 'pick'` 的动作，敌方阵容在选人阶段看不到，浮窗挂出来就是
5 个永远填不满的空位。

判据用 `actions` 里有没有 `type == 'ban'`（见 hasBanPhase），不按队列
白名单硬编码 —— 以后新出的模式只要带 ban 就自动显示。

运行: cd F:\\code\\MMO-Trainer\\source && python _dev_tests/test_bp_no_ban.py
"""
import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.view import bp_overlay as O  # noqa: E402
from app.view import bp_overlay_controller as C  # noqa: E402


class _Signal:
    def connect(self, *args, **kwargs):
        pass

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, value=None):
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    """只认浮窗用得到的那几项，不读写用户真实的 config.json"""

    def __init__(self, **values):
        self._values = values

    def __getattr__(self, name):
        item = _Item(self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        item.value = value


O.cfg = FakeCfg(bpOverlayCollapsed=False, bpOverlayOffset='',
                bpOverlayOffsetSchema=O.OFFSET_SCHEMA,
                opggTier='emerald_plus', opggRegion='cn',
                bpOverlayEnabled=True)
C.cfg = O.cfg

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


# ---------------------------------------------------------------- 会话样例
def pickAction():
    return {'type': 'pick', 'completed': False, 'championId': 0}


def banAction():
    return {'type': 'ban', 'completed': False, 'championId': 0}


def session(gameId=1, queueId=0, actions=None, theirTeam=None):
    return {
        'gameId': gameId,
        'queueId': queueId,
        'localPlayerCellId': 0,
        'actions': actions if actions is not None else [],
        'myTeam': [{'cellId': 0, 'championId': 103, 'selectedPosition': 'MIDDLE'}],
        'theirTeam': theirTeam or [],
    }


ARAM = session(gameId=9001, queueId=2400, actions=[[pickAction()]])
DRAFT = session(gameId=9002, queueId=420,
                actions=[[banAction()], [pickAction()]],
                theirTeam=[{'cellId': 5, 'championId': 64,
                            'selectedPosition': 'JUNGLE'}])


def eventOf(data):
    return {'data': data}


# ---------------------------------------------------------------- 纯判据
def testHasBanPhase():
    check('征召（有 ban 动作）→ 有 BP', C.hasBanPhase(DRAFT) is True)
    check('大乱斗（只有 pick）→ 没有 BP', C.hasBanPhase(ARAM) is False)
    check('大乱斗号即使带了 ban 动作也不显示',
          C.hasBanPhase(session(queueId=450, actions=[[banAction()]])) is False,
          '450 在 NO_BP_QUEUES 里')
    check('海克斯大乱斗 2400 同样不显示',
          C.hasBanPhase(session(queueId=2400, actions=[[banAction()]])) is False)
    check('刚进选人、actions 还没下发 → 先不显示',
          C.hasBanPhase(session(actions=[])) is False)
    check('actions 是空组 [[], []] → 不显示',
          C.hasBanPhase(session(actions=[[], []])) is False)
    check('type 大小写都认',
          C.hasBanPhase(session(actions=[[{'type': 'BAN'}]])) is True)
    check('非字典（None / 数字 / 字符串）→ False',
          all(C.hasBanPhase(v) is False for v in (None, 0, 'x', [])))
    check('斗魂 / 无限火力在 NO_BP_QUEUES 里',
          720 in C.NO_BP_QUEUES and 1700 in C.NO_BP_QUEUES
          and 1900 in C.NO_BP_QUEUES)
    check('大乱斗家族三个号都在', {450, 2400, 2450} <= C.NO_BP_QUEUES)

    # 兜底：有的客户端版本第一帧 actions 还没下发 ban，认队列号也不能把排位藏了
    check('排位 420 即使 actions 为空也认为有 BP',
          C.banPhaseState(session(queueId=420, actions=[])) == (True, True))
    check('灵活 440 同上',
          C.banPhaseState(session(queueId=440, actions=[])) == (True, True))
    check('大乱斗 450 即使 actions 为空也不会被当成排位',
          C.banPhaseState(session(queueId=450, actions=[])) == (True, False))
    check('队列号认不出时才回落到看得见 pick 就算已知',
          C.banPhaseState(session(queueId=0, actions=[[pickAction()]]))
          == (True, False))


# ---------------------------------------------------------------- 控制器
class FakeCounters:
    """记录有没有人去查克制数据 —— 没 BP 的局一次都不该发"""

    EMPTY = {'weak': [], 'strong': [], 'version': '', 'lane': '',
             'at': 0, 'source': ''}

    def __init__(self):
        self.calls = []

    def invalidate(self, *args, **kwargs):
        pass

    def sourceName(self, region):
        # 与真实 bpCounters.sourceName 一致；浮窗标题与空态文案都靠它
        return {'cn': '国服 101', 'kr': 'OP.GG 外服',
                'global': 'OP.GG 外服'}.get(region, '')

    def empty(self):
        return dict(self.EMPTY)

    async def getPair(self, *args, **kwargs):
        self.calls.append(args)
        return dict(self.EMPTY)


def newController():
    ctrl = C.BpOverlayController()
    calls = []
    ctrl.overlay.showOverlay = lambda: calls.append('show')
    ctrl.overlay.hideOverlay = lambda: calls.append('hide')
    return ctrl, calls


def drive(ctrl, data):
    """直接喂一次选人会话（不用等信号）"""
    asyncio.run(ctrl._BpOverlayController__onSession(eventOf(data)))


def testAramHides():
    ctrl, calls = newController()
    counters = FakeCounters()
    C.bpCounters = counters

    drive(ctrl, ARAM)

    check('大乱斗：不显示浮窗', 'show' not in calls, str(calls))
    check('大乱斗：主动收起（上一局可能还开着）', calls[-1] == 'hide', str(calls))
    check('大乱斗：bpAllowed = False', ctrl.bpAllowed is False)
    check('大乱斗：一次克制数据都不查', not counters.calls, str(counters.calls))
    check('大乱斗：sessionKey 仍然记下来（不重复处理）',
          ctrl.sessionKey == '9001', ctrl.sessionKey)
    ctrl.overlay.close()


def testDraftShows():
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    drive(ctrl, DRAFT)

    check('征召：显示浮窗', calls.count('show') == 1, str(calls))
    check('征召：bpAllowed = True', ctrl.bpAllowed is True)
    ctrl.overlay.close()


def testSwitchToAramHides():
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    drive(ctrl, DRAFT)
    drive(ctrl, ARAM)

    check('征召 → 下一把大乱斗：收起来', calls[-1] == 'hide', str(calls))
    check('征召 → 大乱斗：bpAllowed 跟着变 False', ctrl.bpAllowed is False)
    ctrl.overlay.close()


def testActionsArriveLate():
    """刚进选人时 actions 是空的，下一帧才带上 ban —— 要能补显示"""
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    # 队列号也认不出（0）：只能靠动作判断，第一帧先不显示
    early = session(gameId=9003, queueId=0, actions=[])
    drive(ctrl, early)
    check('队列号未知 + 没 actions → 先不显示', 'show' not in calls, str(calls))

    later = session(gameId=9003, queueId=0,
                    actions=[[banAction()], [pickAction()]])
    drive(ctrl, later)
    check('第二帧出现 ban 动作 → 补显示', calls[-1] == 'show', str(calls))
    check('第二帧：bpAllowed = True', ctrl.bpAllowed is True)
    ctrl.overlay.close()


def testDraftQueueShowsWithoutActions():
    """认得是排位/征召：第一帧 actions 还没下发也直接显示（别误藏）"""
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    drive(ctrl, session(gameId=9004, queueId=420, actions=[]))
    check('排位第一帧没 actions 也显示', calls.count('show') == 1, str(calls))
    ctrl.overlay.close()


def testDismissedStaysHidden():
    """用户手动关掉本局后，后续帧不该再弹回来"""
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    drive(ctrl, DRAFT)
    ctrl.overlay.dismissRequested.emit()
    before = len(calls)

    drive(ctrl, DRAFT)
    check('手动关掉后：后续帧不再 show', len(calls) == before, str(calls[before:]))
    ctrl.overlay.close()


def testPhaseGuards():
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    # 大乱斗会话之后收到 ChampSelect 阶段事件：不能把窗口又拉起来
    drive(ctrl, ARAM)
    calls.clear()
    ctrl._BpOverlayController__onPhase('ChampSelect')
    check('阶段事件不会无视 bpAllowed 硬 show', 'show' not in calls, str(calls))

    # 离开选人要清状态
    ctrl._BpOverlayController__onPhase('InProgress')
    check('离开选人：bpAllowed 归位 False', ctrl.bpAllowed is False)
    check('离开选人：窗口收起', calls[-1] == 'hide', str(calls))
    ctrl.overlay.close()


def testEnabledToggle():
    """设置里重新打开开关，在大乱斗局里也不该弹窗"""
    ctrl, calls = newController()
    C.bpCounters = FakeCounters()

    drive(ctrl, ARAM)
    calls.clear()

    async def noop():
        return None

    ctrl._BpOverlayController__resync = noop
    ctrl._BpOverlayController__onEnabledChanged(True)
    check('大乱斗局里重开开关：不显示', 'show' not in calls, str(calls))
    ctrl.overlay.close()


if __name__ == '__main__':
    testHasBanPhase()
    testAramHides()
    testDraftShows()
    testSwitchToAramHides()
    testActionsArriveLate()
    testDraftQueueShowsWithoutActions()
    testDismissedStaysHidden()
    testPhaseGuards()
    testEnabledToggle()

    print()

    if _failures:
        print(f'{len(_failures)} 项失败: {_failures}')
        sys.exit(1)

    print('ALL PASS')
