# coding:utf-8
"""BP 浮窗：空态该说什么、什么时候该重拉、拉失败以后怎么自愈

覆盖这些改动（都是「有些数据拿不到 / 切了韩服还提示国服」的直接来源）：

  - 空态文案跟着数据源走，并且能区分「分路未定 / 外服没统计 / 拉取失败」
  - `bpCounters.sourceName()` 与 `empty()` 的默认参数（老调用 `empty()` 不改）
  - 外服对位过滤个位数样本，但「全是小样本」不能把数据丢成空
  - 没拿到分路时 `reason` 是 `no-lane`，而不是「暂无该对位统计」
  - 对面**换位**（ids 和我的分路都没变）也要重拉
  - 改段位要重拉（以前只连了 region）
  - 拉失败 → 3 秒内不再打、3 秒后自动再试一次

运行: python _dev_tests/test_bp_empty_state.py
"""
import asyncio
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication

app = QApplication(sys.argv)

from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.lol.bp_counters import bpCounters  # noqa: E402
from app.lol import bp_counters as BP  # noqa: E402
from app.view import bp_overlay as O  # noqa: E402
from app.view import bp_overlay_controller as C  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, fn, *args, **kwargs):
        self.slots.append(fn)

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, value=None):
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    """只认浮窗用得到的那几项，绝不读写用户真实 config.json"""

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


def fakeCfg():
    return FakeCfg(bpOverlayCollapsed=False, bpOverlayOffset='',
                   bpOverlayOffsetSchema=O.OFFSET_SCHEMA,
                   opggTier='emerald_plus', opggRegion='cn',
                   bpOverlayEnabled=True)


# ------------------------------------------------------------ 空态文案
def testEmptyStateText():
    cn = O.emptyStateText('国服 101', 'no-data')
    kr = O.emptyStateText('OP.GG 外服', 'no-data')
    err = O.emptyStateText('OP.GG 外服', 'error')
    lane = O.emptyStateText('国服 101', 'no-lane')
    unknown = O.emptyStateText('', '')

    check('国服空态点名数据源', '国服 101' in cn and '暂无该对位统计' in cn, cn)
    check('切韩服后空态不再说「国服」', '国服' not in kr, kr)
    check('韩服空态点名 OP.GG', 'OP.GG 外服' in kr, kr)
    check('拉取失败有自己的文案 + 重试提示',
          '失败' in err and '重试' in err, err)
    check('分路未定不说「暂无统计」',
          '分路未定' in lane and '暂无' not in lane, lane)
    check('连数据源都不知道时给中性文案',
          unknown == '当前数据源 暂无该对位统计', unknown)

    # 老的空态是一句写死的常量，改成函数以后不能又冒出字面量
    path = os.path.join(ROOT, 'app', 'view', 'bp_overlay.py')
    src = open(path, encoding='utf-8').read()
    check('画空态的地方走 emptyStateText', 'emptyStateText(self.source' in src)
    drawn = [line for line in src.splitlines() if 'drawText' in line]
    check('画字的地方不再出现写死的「国服暂无这个对位」',
          not any('国服暂无这个对位' in line for line in drawn),
          str(len(drawn)))


def testSourceNames():
    check('cn → 国服 101', bpCounters.sourceName('cn') == '国服 101',
          bpCounters.sourceName('cn'))
    check('kr → OP.GG 外服', bpCounters.sourceName('kr') == 'OP.GG 外服',
          bpCounters.sourceName('kr'))
    check('global → OP.GG 外服',
          bpCounters.sourceName('global') == 'OP.GG 外服',
          bpCounters.sourceName('global'))
    check('未知源按外服处理（路由上也走 op.gg）',
          bpCounters.sourceName('xx') == 'OP.GG 外服',
          bpCounters.sourceName('xx'))
    check('没配过源时默认国服（getPair 也这么兜底）',
          bpCounters.sourceName(None) == '国服 101',
          bpCounters.sourceName(None))

    # 老调用 `bpCounters.empty()` 不能因为加了参数就坏掉
    blank = bpCounters.empty()
    check('empty() 默认参数仍然可用',
          blank['weak'] == [] and blank['strong'] == [],
          str(blank))
    check('empty() 默认 reason / source 是空串',
          blank.get('reason') == '' and blank.get('source') == '')
    failed = bpCounters.empty('error', '国服 101')
    check('empty(reason, source) 记得住来源',
          failed['reason'] == 'error' and failed['source'] == '国服 101',
          str(failed))


# ------------------------------------------------------------ 样本过滤
def testOpggRowsNoise():
    rows = bpCounters._BpCounters__opggRows

    mixed = rows([{'championId': 1, 'winRate': 1.0, 'play': 1},
                  {'championId': 2, 'winRate': 0.5, 'play': 40},
                  {'championId': 3, 'winRate': 0.6}], 0)
    check('个位数样本被滤掉', [r['championId'] for r in mixed] == [2, 3],
          str(mixed))
    check('没有 play 的行不当作噪声', any(r['championId'] == 3 for r in mixed))

    tiny = rows([{'championId': 4, 'winRate': 1.0, 'play': 1},
                 {'championId': 5, 'winRate': 1.0, 'play': 2}], 0)
    check('全是小样本时照样返回，不许变空',
          [r['championId'] for r in tiny] == [4, 5], str(tiny))

    sliced = rows([{'championId': i, 'winRate': 0.5, 'play': 99}
                   for i in range(1, 5)], 2)
    check('limit 仍然有效（浮窗每列 5 行）', len(sliced) == 2, str(sliced))
    check('limit=0 不限量', len(rows([{'championId': i, 'winRate': 0.5,
                                      'play': 99} for i in range(1, 9)], 0))
          == 8)


def testNoLaneReason():
    realCfg = BP.cfg
    BP.cfg = fakeCfg()

    try:
        payload = asyncio.run(bpCounters.getPair(64, '', 'emerald_plus', 5))
        check('没有分路 → reason=no-lane', payload['reason'] == 'no-lane',
              str(payload))
        check('没有分路也要带上数据源，别让标题空着',
              payload['source'] == '国服 101', payload['source'])

        bpCounters.invalidate()
        BP.cfg = fakeCfg()
        BP.cfg.set(BP.cfg.opggRegion, 'kr')
        payload = asyncio.run(bpCounters.getPair(64, '', 'emerald_plus', 5))
        check('换成韩服后 no-lane 的 source 也跟着换',
              payload['source'] == 'OP.GG 外服', payload['source'])
    finally:
        BP.cfg = realCfg
        bpCounters.invalidate()


# ------------------------------------------------------------ 控制器重拉
class FakeCounters:
    """记录查询次数；结果可以指定成「失败」用来验证重试门禁"""

    def __init__(self, reason='ok'):
        self.calls = []
        self.reason = reason

    def invalidate(self, *args, **kwargs):
        pass

    def sourceName(self, region):
        return {'cn': '国服 101', 'kr': 'OP.GG 外服',
                'global': 'OP.GG 外服'}.get(region, '')

    def empty(self, reason='', source=''):
        return {'weak': [], 'strong': [], 'version': '', 'lane': '',
                'at': 0, 'source': source, 'reason': reason}

    async def getPair(self, championId, lane, tier, limit=0):
        self.calls.append((championId, lane))

        return {'weak': [{'championId': 34, 'winRate': 0.4}],
                'strong': [{'championId': 7, 'winRate': 0.6}],
                'version': '16.24', 'lane': lane, 'at': time.time(),
                'source': '国服 101', 'reason': self.reason}


def session(enemyLane='JUNGLE', gameId=7001):
    return {
        'gameId': gameId,
        'queueId': 420,
        'localPlayerCellId': 0,
        'actions': [[{'type': 'ban', 'completed': False, 'championId': 0}],
                    [{'type': 'pick', 'completed': False, 'championId': 0}]],
        'myTeam': [{'cellId': 0, 'championId': 103,
                    'selectedPosition': 'MIDDLE'}],
        'theirTeam': [{'cellId': 5, 'championId': 64,
                       'selectedPosition': enemyLane}],
    }


def drive(ctrl, data):
    asyncio.run(ctrl._BpOverlayController__onSession({'data': data}))


def testEnemyLaneReload():
    """对面两个人互换位置：ids 没变、我的分路没变，也该重拉"""
    realCfg, realCounters = C.cfg, C.bpCounters
    C.cfg = fakeCfg()
    counters = FakeCounters()
    C.bpCounters = counters
    ctrl = C.BpOverlayController()
    ctrl.overlay.showOverlay = lambda: None
    ctrl.overlay.hideOverlay = lambda: None

    try:
        drive(ctrl, session('JUNGLE'))
        first = len(counters.calls)
        check('首次进来拉一轮', first > 0, str(first))
        check('拉的时候用的是对面的分路',
              all(lane == 'JUNGLE' for _, lane in counters.calls),
              str(counters.calls))

        drive(ctrl, session('JUNGLE'))
        check('什么都没变不重复拉', len(counters.calls) == first,
              f'{first} -> {len(counters.calls)}')

        drive(ctrl, session('TOP'))
        check('对面换分路 → 重拉', len(counters.calls) > first,
              f'{first} -> {len(counters.calls)}')
        check('重拉用的是新分路',
              counters.calls[-1][1] == 'TOP', str(counters.calls[-1]))
        check('浮窗标题带数据源', ctrl.overlay.source == '国服 101',
              ctrl.overlay.source)
    finally:
        ctrl.overlay.close()
        ctrl.close()
        C.cfg, C.bpCounters = realCfg, realCounters


def testTierChangeReload():
    """改段位：缓存 key 变了，这局的数据也得跟着换"""
    realCfg, realCounters = C.cfg, C.bpCounters
    C.cfg = fakeCfg()
    counters = FakeCounters()
    C.bpCounters = counters
    ctrl = C.BpOverlayController()
    ctrl.overlay.showOverlay = lambda: None
    ctrl.overlay.hideOverlay = lambda: None

    try:
        drive(ctrl, session())
        before = len(counters.calls)
        check('段位变化确实被订阅了',
              len(C.cfg.opggTier.valueChanged.slots) == 1,
              str(len(C.cfg.opggTier.valueChanged.slots)))

        async def scenario():
            # 回调里的 `__spawn` 走 asyncio.create_task，必须有运行中的循环，
            # 所以要在 asyncio.run 里面触发（真实运行时是 qasync 的循环）
            C.cfg.set(C.cfg.opggTier, 'diamond_plus')

            for slot in C.cfg.opggTier.valueChanged.slots:
                slot('diamond_plus')

            for _ in range(3):
                await asyncio.sleep(0.01)

        asyncio.run(scenario())
        check('改段位 → 重拉', len(counters.calls) > before,
              f'{before} -> {len(counters.calls)}')
        check('浮窗记住新段位', ctrl.overlay.tier == 'diamond_plus',
              ctrl.overlay.tier)
    finally:
        ctrl.overlay.close()
        ctrl.close()
        C.cfg, C.bpCounters = realCfg, realCounters


def testErrorRetryGate():
    """一次失败不该变成常态：3 秒内不打，过了门禁自动再试"""
    realCfg, realCounters = C.cfg, C.bpCounters
    C.cfg = fakeCfg()
    counters = FakeCounters(reason='error')
    C.bpCounters = counters
    ctrl = C.BpOverlayController()
    ctrl.overlay.showOverlay = lambda: None
    ctrl.overlay.hideOverlay = lambda: None

    try:
        drive(ctrl, session())
        first = len(counters.calls)
        check('失败的一批也进去了', first > 0, str(first))
        check('失败后记下 3 秒门禁', ctrl.retryAfter > time.time(),
              f'{ctrl.retryAfter - time.time():.2f}s')
        check('失败后清掉「已拉过」快照（否则永远不重试）',
              ctrl.loadedIds == () and ctrl.loadedLanes == (),
              f'{ctrl.loadedIds} {ctrl.loadedLanes}')

        drive(ctrl, session())
        check('门禁内不再打请求', len(counters.calls) == first,
              f'{first} -> {len(counters.calls)}')

        ctrl.retryAfter = 0.0
        drive(ctrl, session())
        check('过了门禁自动再试', len(counters.calls) > first,
              f'{first} -> {len(counters.calls)}')

        # 失败态要落到卡片上，界面才知道该画「拉取失败」而不是「暂无统计」
        reasons = [e.get('reason') for e in ctrl.overlay.enemies if e.get('id')]
        check('卡片的 reason 标成失败',
              bool(reasons) and all(r == 'error' for r in reasons),
              str(reasons))
    finally:
        ctrl.overlay.close()
        ctrl.close()
        C.cfg, C.bpCounters = realCfg, realCounters


def main():
    testEmptyStateText()
    testSourceNames()
    testOpggRowsNoise()
    testNoLaneReason()
    testEnemyLaneReload()
    testTierChangeReload()
    testErrorRetryGate()

    print()

    if _failures:
        print(f'{len(_failures)} 项失败: {_failures}')
        return 1

    print('BP 空态 / 重拉 / 自愈 全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
