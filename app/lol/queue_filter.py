# coding:utf-8
"""对局信息页的「按队列过滤战绩」

为什么要有这个模块
------------------
设置页本来就有一套 `cfg.queueFilter`：给每个**本局队列**配一组「只看哪些队列」。
能work，但语义绕 —— 要在「单双排：」那一行勾上「单双排」，才算「打单双看单双」，
不勾就什么都不发生（默认全空）。绝大多数人不会想到去那里配。

所以对局信息页改成显式下拉（`cfg.gameInfoQueueFilter`），默认 `auto`：
**本局是什么队列，就只看什么队列**。设置页那套降级成 `custom`，留给愿意细配的人。

`None` vs 空集合
----------------
* 返回 `None` → 不过滤（全部队列都算）
* 返回 `set()` → 过滤后必然为空（调用方应显示「无记录」，而不是退回全部）

这个区分很重要：`auto` 拿到一个认不出的 queueId（0 / None）时返回 `None`
（宁可不过滤，也别把人的战绩清空）；`custom` 配了空列表时也返回 `None`
（表意为「没配 = 不启用」），两者都不该变成空集合。
"""
from app.common.config import cfg

# 队列号 → 可读名。只收本模块要判断的，其余走调用方的兜底文案
QUEUE_SOLO = 420          # 单双排
QUEUE_FLEX = 440          # 灵活组排
QUEUE_NORMAL = 430        # 匹配（征召）
QUEUE_SWIFT = 480         # 快速匹配
QUEUE_ARAM = 450          # 极地大乱斗

# 大乱斗家族：同图不同号。450 是常规，2400/2450 是轮换玩法（屠夫之桥 /
# 海克斯大乱斗之类），玩的人认知里都是「乱斗」，过滤时不该把它漏在外面
ARAM_FAMILY = frozenset({450, 2400, 2450})

RANKED_FAMILY = frozenset({QUEUE_SOLO, QUEUE_FLEX})


def aramQueueIds() -> tuple:
    """「查大乱斗战绩」要覆盖的队列号

    = 固定的 `ARAM_FAMILY` + 客户端队列表里同在嚎哭深渊（`mapId == 12`）的
    其它队列。只写死 450 的话，打了 114 场「海克斯大乱斗」（2400）的人切到
    大乱斗页签永远是空的。按 mapId 动态收，客户端以后加新模式也不用改代码。
    """
    ids = set(ARAM_FAMILY)

    try:
        # 延迟导入：connector 依赖 cfg / 信号，模块级导入会把循环拉进来
        from app.lol.connector import connector
        queues = getattr(connector.manager, 'queues', None) or {}
    except Exception:
        queues = {}

    for queueId, data in queues.items():
        if not isinstance(data, dict) or data.get('mapId') != 12:
            continue

        try:
            ids.add(int(queueId))
        except (TypeError, ValueError):
            continue

    return tuple(sorted(ids))


def expandQueues(queueIds) -> tuple:
    """队列集合里含 450（大乱斗）时，把同图的其它队列号一起补进来

    总览 [04] 和生涯页的两个「大乱斗」页签共用这一份规则。各自写一份的下场
    是：一处补了 2400、另一处忘了，同一个用户在一个页面能查到海克斯大乱斗、
    换个页面就是空的 —— 看起来像两个不同的 bug。
    """
    queueIds = tuple(queueIds or ())

    if QUEUE_ARAM not in queueIds:
        return queueIds

    return tuple(sorted(set(queueIds) | set(aramQueueIds())))

# 下拉选项 → 文案。顺序就是下拉里的顺序
MODE_LABELS = (
    ('auto', '跟随本局'),
    ('all', '全部'),
    ('ranked', '只看排位'),
    ('aram', '只看大乱斗'),
    ('custom', '自定义规则'),
)

MODE_AUTO = 'auto'
MODE_ALL = 'all'
MODE_RANKED = 'ranked'
MODE_ARAM = 'aram'
MODE_CUSTOM = 'custom'

MODES = frozenset(mode for mode, _ in MODE_LABELS)


def normalizeMode(mode) -> str:
    """认不出的值一律回 auto —— 配置被手改坏时也别把页面搞成空的"""
    mode = str(mode or '').strip().lower()
    return mode if mode in MODES else MODE_AUTO


def modeLabel(mode) -> str:
    mode = normalizeMode(mode)

    for key, label in MODE_LABELS:
        if key == mode:
            return label

    return MODE_LABELS[0][1]


def currentMode() -> str:
    try:
        return normalizeMode(cfg.get(cfg.gameInfoQueueFilter))
    except Exception:
        return MODE_AUTO


def resolveQueueIds(queueId, mode: str = None):
    """本局队列 + 当前筛选方式 → 要保留的队列集合（`None` 表示不过滤）

    @param queueId: 本局队列号（LCU 的 gameData.queue.id）；拿不到传 None/0
    @param mode:    不传就读配置
    """
    mode = normalizeMode(mode if mode is not None else currentMode())

    if mode == MODE_ALL:
        return None

    if mode == MODE_RANKED:
        return set(RANKED_FAMILY)

    if mode == MODE_ARAM:
        return set(ARAM_FAMILY)

    if mode == MODE_CUSTOM:
        # 老设置页那套：键是本局队列，值是「只看这些队列」
        try:
            table = cfg.get(cfg.queueFilter) or {}
        except Exception:
            table = {}

        selected = table.get(str(queueId)) or []

        try:
            return {int(value) for value in selected} or None
        except (TypeError, ValueError):
            return None

    # auto：跟着本局走
    try:
        queueId = int(queueId)
    except (TypeError, ValueError):
        return None

    if queueId <= 0:
        # 认不出本局是什么（自定义房间 / 接口缺字段）：不过滤，
        # 别因为「本局未知」就把十个人的战绩全清空
        return None

    if queueId in ARAM_FAMILY:
        # 乱斗的几个号在玩家认知里是同一类，一起看
        return set(ARAM_FAMILY)

    return {queueId}


def filterGames(games, queueIds):
    """按队列集合过滤；`queueIds is None` 时原样返回（不复制，省一次遍历）"""
    if queueIds is None:
        return games or []

    return [game for game in (games or []) if gameQueueId(game) in queueIds]


def queueIdOf(value):
    """任意形状的队列号 → int；认不出返回 None

    LCU / SGP 对同一个字段给的类型并不稳定：`420` / `'420'` / `420.0` /
    `None` 都见过。直接 `queueId == QUEUE_SOLO` 比会把字符串那批悄悄漏掉
    （表现为「明明打了单双，战绩里却一场都没有」），所以统一在这里收敛一次。
    """
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, int):
        return value

    try:
        return int(str(value).strip())
    except ValueError:
        pass

    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def gameQueueId(game):
    """LCU 的 game 直接有 queueId，SGP 的包在 `json` 里"""
    if not isinstance(game, dict):
        return None

    if 'queueId' in game:
        return game.get('queueId')

    payload = game.get('json')

    if isinstance(payload, dict):
        return payload.get('queueId')

    return None


def emptyHint(mode: str, queueId) -> str:
    """「最近无 X 记录」里那个 X —— 按当前筛选方式说人话"""
    mode = normalizeMode(mode)

    if mode == MODE_RANKED:
        return '排位'

    if mode == MODE_ARAM:
        return '大乱斗'

    if mode == MODE_AUTO:
        name = queueLabel(queueId)
        return name or '本模式'

    return '该模式'


_QUEUE_NAMES = {
    400: '匹配', 420: '单双排', 430: '匹配', 440: '灵活组排',
    450: '大乱斗', 480: '快速匹配', 490: '快速匹配',
    700: '斗魂', 720: '斗魂', 1700: '斗魂', 1900: '无限火力',
    2400: '大乱斗', 2450: '大乱斗',
}


def queueLabel(queueId) -> str:
    try:
        queueId = int(queueId)
    except (TypeError, ValueError):
        return ''

    if queueId in _QUEUE_NAMES:
        return _QUEUE_NAMES[queueId]

    try:
        from app.lol.connector import connector
        return connector.manager.getQueueNameById(queueId) or ''
    except Exception:
        return ''
