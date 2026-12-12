# coding: utf-8
"""BP 对位浮窗：5 张卡片横排，一个敌人一张

选人阶段贴在客户端上方：对面 5 个人各占一张卡，每张卡把「他打不过谁」
（绿色，可针对）和「他压制谁」（红色，小心）各铺满 5 条。

为什么不是「一个面板里 5 行」：一行只能塞 1+1 条数据，第 2~5 名全看不见。
拆成 5 张卡之后每张都能铺 5+5，信息量是原来的 5 倍。

几处刻意的取舍：

- **一个顶层窗口画 5 张卡**，不是 5 个 QWidget 顶层窗口：拖动、跟随、
  折叠、显示/隐藏都只操作一个对象，5 张的相对位置永远不会错位。卡片之间
  的空隙用 `setMask()` 打掉，点击会穿透到下面的客户端，不会挡操作。
- **全部自绘**：窗口按客户端宽度等比缩放（0.82~1.22），坐标都按 1314 基准写。
- **上方放不下就贴客户端内侧顶部**，不再自动折叠成一条 —— 折叠等于把数据
  全藏起来，和「看得更多」的初衷正好相反。折叠保留，但只由用户主动触发。
- **不抢焦点**：BP 时用户正在点英雄，浮窗弹出来绝不能把客户端焦点夺走。
- **位置记相对客户端的偏移**：客户端挪了、换分辨率了，浮窗还贴着原来那只角。
"""
import time

from PyQt5.QtCore import QPoint, QPointF, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap,
                         QPolygonF, QRegion)
from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from app.common.config import cfg
from app.common import theme
from app.common.util import getLolClientWindowPos

# ---------------------------------------------------------------- 几何
# 基准：1600 宽的客户端，k = 1
#
# 2.2.46 整体放大过一档：原来 CARD_W=258 / LINE_H=17 / 正文 8.5px，
# 是为了「塞得下 5 张」压出来的，实际在 1080p 上字小到看不清。
# 现在 312×165，正文 10px、标题 12px，5 张卡刚好铺满 1600 宽客户端。
CARD_W = 312
CARD_GAP = 6
CARD_COUNT = 5
BASE_W = CARD_W * CARD_COUNT + CARD_GAP * (CARD_COUNT - 1)        # 1584

# 卡片竖着切三段：标题 / 两列各自的表头 / 5 行明细
CARD_HEAD_H = 34
SEC_H = 18
LINE_H = 21
ROWS_PER_SIDE = 5
PANEL_H = CARD_HEAD_H + SEC_H + LINE_H * ROWS_PER_SIDE + 8         # 165

# 分页器：整张卡共用一个页号（两列一起翻），画在右列表头那一行的空白里。
# 表头「他压制」只占 3 个字，x+160 起的 124px 文字区右侧一直空着 —— 那一块
# 是卡片里唯一还能白捡的位置，纵向和横向的常数一个都不用动。
#
# x 从 216 起而不是紧贴表头：2.2.62 首次做出来时贴太近（「制」和「〈」之间
# 只剩 3px），放大看像连成了一个词。现在左边留 21px、右边留 12px。
PAGER_X = 216             # 相对卡片左边缘
PAGER_W = 84              # 216 ~ 300，右边留 12px，和左边距一致
PAGER_PREV_W = 20         # 左箭头热区
PAGER_NEXT_W = 24         # 右箭头热区
PAGER_Y = CARD_HEAD_H + 3  # 和 __paintCardBody 的 top 对齐
PAGER_H = SEC_H

# 卡片头部右侧的图标按钮：22×22 热区，视觉折线只占中间 16px。
# 展开态每张卡最右是「收起」，刷新键左移一档给它在让位。
HEAD_BTN = 22
HEAD_BTN_INSET = 12      # 最右按钮到卡片右边线的距离
HEAD_BTN_GAP = 6         # 收起键和刷新键之间留的缝
CHEVRON_ARM_RATIO = 0.30  # 和 components/glyph_button.py 同一个比例，看着是一套

# 折叠态：5 条细条，只留头像 + 名字
BAR_W = 184
BAR_H = 40
BAR_TOTAL_W = BAR_W * CARD_COUNT + CARD_GAP * (CARD_COUNT - 1)     # 944

# 吸附与缩放
# MIN_K 从 0.82 降到 0.78：卡片基准宽度 1584，0.82 时是 1299，
# 1280 宽的客户端就放不下了。0.78 保证 1280 档不溢出。
BASE_CLIENT_W = 1600
MIN_K, MAX_K = 0.78, 1.22
GAP = 8

# 位置偏移的版次。2.2.43 及以前是 360×246 的单面板，2.2.44 是 1314×134 的
# 5 张卡，2.2.46 放大成 1584×165 —— 老偏移照搬会把窗口甩到客户端外面，
# 读到旧版次就整条丢弃。
OFFSET_SCHEMA = 3

# 跟随 / 重绘节拍（ms）：加载态要转圈，节拍提快一点才顺
TICK_IDLE = 120
TICK_LOADING = 60

# 机能风令牌（和主界面 / OP.GG 窗口同一套）
SURFACE = QColor('#101215')
HEAD = QColor('#0E1012')
LINE = QColor('#2C3138')
LINE2 = QColor('#1F2329')
TEXT = QColor('#EAECEF')
TEXT2 = QColor('#9BA3AD')
TEXT3 = QColor('#8D949C')
DIM = QColor('#4A5058')
ACCENT = QColor('#E3B23C')
OK = QColor('#4FA07A')
DAN = QColor('#E05A4F')

ICON_DIR = 'app/resource/game/champion icons/%d.png'

LANE_NAMES = {
    'TOP': '上路', 'JUNGLE': '打野', 'MIDDLE': '中路',
    'BOTTOM': '下路', 'SUPPORT': '辅助',
}

# LCU 的 assignedPosition -> 101 的分路写法
LANE_101 = {
    'TOP': 'TOP', 'JUNGLE': 'JUNGLE', 'MIDDLE': 'MIDDLE', 'MID': 'MIDDLE',
    'BOTTOM': 'BOTTOM', 'BOT': 'BOTTOM', 'ADC': 'BOTTOM',
    'UTILITY': 'SUPPORT', 'SUPPORT': 'SUPPORT', 'SUP': 'SUPPORT',
}


def lane101(lane):
    return LANE_101.get(str(lane or '').strip().upper(), '')


def laneName(lane):
    return LANE_NAMES.get(lane101(lane) or '', '')


def emptyStateText(source, reason):
    """卡片没数据时那一句提示

    这里以前是写死的「国服暂无这个对位」：切成韩服 / 全部地区以后提示还留在
    国服，看起来就像「切了数据源但没生效」；而且「接口没统计」「请求失败」
    「分路都没定」全塌成同一句，用户没法判断该不该重试。现在按数据源和原因
    分开说。
    """
    if reason == 'no-lane':
        return '分路未定'

    if reason == 'error':
        return '拉取失败 · 右键重试'

    return f'{source or "当前数据源"} 暂无该对位统计'


def font(size, bold=False):
    f = QFont('Microsoft YaHei UI')
    f.setPixelSize(max(8, int(round(size))))
    f.setBold(bold)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


class BpOverlay(QWidget):
    """5 张敌方对位卡片的容器

    对外仍然是一个「浮窗」：控制器只认 setRoster / setEnemies / showOverlay
    这几个方法，不关心里面是 1 张卡还是 5 张。
    """
    refreshAllRequested = pyqtSignal()
    refreshOneRequested = pyqtSignal(int)
    collapsedChanged = pyqtSignal(bool)
    dismissRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 卡片之间要透明，否则 5 张卡会被一整块深色底连起来，看着又像一个面板
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self.k = 1.0
        self.collapsed = bool(cfg.get(cfg.bpOverlayCollapsed))

        # 固定 5 格，没锁的位置是 pending
        self.enemies = []
        self.roster = []         # 敌方已锁的（最多 5 条）
        # 每张卡当前翻到第几页（0 起）。整卡共用一个页号：两列一起翻，
        # 否则左列第 3 页配右列第 2 页，越翻越错位，还不如让少的列空着。
        self.page = [0] * CARD_COUNT
        self.lane = ''
        self.tier = cfg.get(cfg.opggTier)
        self.version = ''
        self.source = '国服 101'
        self.state = 'waiting'   # waiting / ready
        self.flashUntil = 0.0
        self.loadingSince = 0.0
        self._cachedAt = 0

        self.__icons = {}
        self.__names = {}
        self.__client = None
        self.__offset = self.__loadOffset()
        self.__dragFrom = None
        self.__dragOrigin = None
        self.__dragged = False
        self.__pressHit = ''
        # 鼠标停在哪个按钮上（'collapse:2' / 'bar:0' …）。只有它变了才重绘，
        # 不然每个 mouseMove 都 update 一次，5 张卡全量自绘太浪费
        self.__hoverHit = ''

        # 没有 setMouseTracking，不按键移动鼠标就收不到 mouseMoveEvent，
        # 图标按钮永远不会有悬停反馈
        self.setMouseTracking(True)

        self.__timer = QTimer(self)
        self.__timer.setInterval(TICK_IDLE)
        self.__timer.timeout.connect(self.__tick)

        # 锁人时的黄框闪 0.6s，到点得重绘一次，否则框一直亮着
        self.__flashTimer = QTimer(self)
        self.__flashTimer.setSingleShot(True)
        self.__flashTimer.timeout.connect(self.update)

        self.resize(self.sizeFor())
        self.__updateMask()

        # 这块浮窗是整块自绘的（颜色用的是本文件里写死的深色令牌，不跟主题），
        # 所以组件 qss 挂上来基本是空的 —— 登记它是为了以后加 qss 子控件时不漏；
        # 真正需要的是重绘：它是独立顶层窗口，不在主窗口子树里，没人通知它
        theme.registerQssRoot(self)
        theme.registerPaintRoot(self)

    # ---------------------------------------------------------------- 几何
    def sizeFor(self):
        w = BAR_TOTAL_W if self.collapsed else BASE_W
        h = BAR_H if self.collapsed else PANEL_H

        return QSize(int(round(w * self.k)), int(round(h * self.k)))

    def resizeToFit(self):
        self.resize(self.sizeFor())
        self.__updateMask()

    def __updateMask(self):
        """把 5 张卡以外的部分从窗口里挖掉

        两个作用：卡片间隙不会画出一块深色底；鼠标点在间隙上会直接穿透到
        下面的客户端 —— 5 张卡横在屏幕上方，挡到英雄选择栏就很难受了。
        """
        k = self.k or 1.0
        region = QRegion()

        if self.collapsed:
            cw, ch, step = BAR_W, BAR_H, BAR_W + CARD_GAP
        else:
            cw, ch, step = CARD_W, PANEL_H, CARD_W + CARD_GAP

        for i in range(CARD_COUNT):
            region = region.united(QRegion(
                int(round(i * step * k)), 0,
                int(round(cw * k)), int(round(ch * k))))

        self.setMask(region)

    def __loadOffset(self):
        # 一次性迁移：老版次记的位置对不上新尺寸，直接清掉回到默认（上方居中）
        if int(cfg.get(cfg.bpOverlayOffsetSchema) or 0) < OFFSET_SCHEMA:
            if cfg.get(cfg.bpOverlayOffset):
                cfg.set(cfg.bpOverlayOffset, '')

            cfg.set(cfg.bpOverlayOffsetSchema, OFFSET_SCHEMA)
            return None

        raw = cfg.get(cfg.bpOverlayOffset) or ''

        try:
            dx, dy = raw.split(',')
            return (float(dx), float(dy))
        except (ValueError, AttributeError):
            return None

    def hasCustomOffset(self):
        return self.__offset is not None

    def resetPosition(self):
        self.__offset = None
        cfg.set(cfg.bpOverlayOffset, '')
        self.__follow(force=True)

    def setCollapsed(self, collapsed, persist=True):
        collapsed = bool(collapsed)

        if collapsed == self.collapsed:
            return

        before = self.width()
        self.collapsed = collapsed

        if persist:
            cfg.set(cfg.bpOverlayCollapsed, collapsed)

        self.resizeToFit()

        # 拖过的浮窗记的是左上角。宽度从 1584 收到 944，左上角不动的话整条
        # 会往左缩掉一大半，看着像被甩走了 —— 按中心挪回去。收起和展开是
        # 对称的一对，来回点不会累积漂移。
        if self.__offset and before and self.k:
            dx, dy = self.__offset
            dx += (before - self.width()) / 2.0 / self.k
            self.__offset = (dx, dy)

            if persist:
                cfg.set(cfg.bpOverlayOffset, f'{dx:.1f},{dy:.1f}')

        self.__follow(force=True)
        self.collapsedChanged.emit(collapsed)
        self.update()

    # ---------------------------------------------------------------- 数据
    def setLane(self, lane):
        self.lane = lane101(lane) or ''
        self.update()

    def setTier(self, tier):
        self.tier = tier or 'emerald_plus'
        self.update()

    def setSource(self, source):
        """换数据源时立刻改标题

        空态文案和右键菜单标题都读它。切源时先改这里，卡片还在转圈就已经
        写着新的数据源了 —— 不然「切了韩服、提示还是国服」这类误会还要再
        等一批数据回来才消失。
        """
        self.source = source or self.source
        self.update()

    def setWaiting(self):
        self.state = 'waiting'
        self.enemies = []
        self.__timer.setInterval(TICK_IDLE)
        self.update()

    def setRoster(self, roster):
        """敌方已锁的阵容，第 i 个占第 i 张卡

        传进来的每项建议带 `name`（controller 那边查得到，浮窗这边只有
        兜底查询）；不带的话那张卡只显示图标。
        """
        self.roster = list(roster or [])[:CARD_COUNT]
        self.__syncEnemies()
        self.update()

    def __syncEnemies(self):
        """把 roster 摊成固定 5 格

        已经拉过数据的格子要保留 —— 对面又锁一个新人时，不能把前面
        几个人的结果冲掉。
        """
        previous = {e['id']: e for e in self.enemies if e.get('id')}
        slots = []

        for i in range(CARD_COUNT):
            slot = self.roster[i] if i < len(self.roster) else None

            if not slot:
                slots.append({'id': 0, 'name': '', 'lane': '', 'mine': False,
                              'state': 'pending', 'weak': [], 'strong': []})
                continue

            old = previous.get(slot['id']) or {}

            slots.append({
                'id': slot['id'],
                'name': slot.get('name') or old.get('name') or '',
                'lane': slot.get('lane') or '',
                'mine': bool(slot.get('mine')),
                # 新锁的人默认就该转圈；已经在表里的维持原状态
                'state': old.get('state') or 'loading',
                'weak': old.get('weak') or [],
                'strong': old.get('strong') or [],
                'reason': old.get('reason') or '',
            })

        self.enemies = slots

        # 换了人就回第 1 页：新英雄的对位条数和上一个不一样，留在旧页号
        # 上很可能直接翻出界，看见一整列空白（数据其实在，只是不在这页）
        for i in range(min(CARD_COUNT, len(self.page))):
            if slots[i]['id'] not in previous:
                self.page[i] = 0

    def markEnemiesLoading(self, ids):
        """把这几个人标成「拉取中」，其余已锁的保持原样"""
        wanted = {int(i) for i in ids or []}

        for enemy in self.enemies:
            if enemy.get('id') in wanted:
                enemy['state'] = 'loading'

        if any(e.get('state') == 'loading' for e in self.enemies):
            self.loadingSince = time.time()
            self.__timer.setInterval(TICK_LOADING)
        else:
            self.__timer.setInterval(TICK_IDLE)

        self.update()

    def setEnemies(self, rows, version='', source=''):
        """填数据，按 id 对号入座

        @param rows: [{'id', 'weak', 'strong'}]，顺序无关
        """
        byId = {int(r['id']): r for r in (rows or []) if r.get('id')}

        for enemy in self.enemies:
            if not enemy.get('id'):
                continue

            row = byId.get(enemy['id'])

            if not row:
                continue

            # 全量存下来，第 6 名以后靠翻页看 —— 这里要是截断就没得翻了。
            # 一次几十个「英雄 id + 胜率」，这点内存不值得省。
            enemy['weak'] = list(row.get('weak') or [])
            enemy['strong'] = list(row.get('strong') or [])
            enemy['state'] = ('ready'
                              if (enemy['weak'] or enemy['strong']) else 'empty')
            # 空着的时候要能说清是「接口没统计」还是「请求失败」——
            # 前者只能等，后者值得让用户点一下重试。
            enemy['reason'] = (row.get('reason')
                               or ('ok' if enemy['state'] == 'ready' else 'no-data'))

        self.__clampPages()

        if version:
            self.version = version

        if source:
            self.source = source

        locked = [e for e in self.enemies if e.get('id')]
        self.state = 'ready' if locked else 'waiting'
        self.flashUntil = time.time() + 0.6
        self.__timer.setInterval(TICK_IDLE)
        self.__flashTimer.start(700)
        self.update()

    # ---------------------------------------------------------------- 分页
    @staticmethod
    def pagesFor(rows):
        """一列有多少页；空数据也算 1 页

        不能返回 0：页码会显示成「1/0」，而且 `__clampPages` 里的
        `last = pages - 1` 会变成 -1，把页号压到负数上。
        """
        return max(1, -(-len(rows or []) // ROWS_PER_SIDE))

    def cardPages(self, slot):
        """整张卡多少页 = 两列里页数多的那个

        整卡共用一个页号，页数就得取大值；否则左列还能翻、页码却已经
        写着「2/2」停住了。
        """
        if not slot:
            return 1

        return max(self.pagesFor(slot.get('weak')),
                   self.pagesFor(slot.get('strong')))

    def __clampPages(self):
        """页号越界就收回到最后一页

        刷新回来的列表比上次短（接口这次只统计到 7 个对位）时，停在旧
        页号上会看见一整列空白 —— 数据明明在，只是不在这一页。
        """
        for i in range(min(CARD_COUNT, len(self.page))):
            slot = self.enemies[i] if i < len(self.enemies) else None
            last = self.cardPages(slot) - 1
            self.page[i] = max(0, min(self.page[i], last))

    def __pagerVisible(self, idx):
        """这张卡该不该画分页器（同时也决定那块热区认不认）

        只有「锁了人 + 数据到位 + 真有多页」三样齐了才画：loading 态
        下面板还在转圈，empty 态只有一句「暂无该对位统计」，
        两种情况下摆个页码都像在说假话。
        """
        slot = self.enemies[idx] if idx < len(self.enemies) else None

        if not slot or not slot.get('id'):
            return False

        if (slot.get('state') or 'ready') != 'ready':
            return False

        return self.cardPages(slot) > 1

    def __turnPage(self, idx, step):
        """翻一页，首尾循环

        首尾相接是刻意的：在第 1 页按「上一页」直接跳到最后页，比「已经
        到头了」什么都不做要好 —— 按了就该有反应，否则又是一次「点不动」。
        """
        if not 0 <= idx < CARD_COUNT:
            return

        slot = self.enemies[idx] if idx < len(self.enemies) else None
        pages = self.cardPages(slot)

        if pages <= 1:
            return

        self.page[idx] = (self.page[idx] + step) % pages
        self.update()

    def clearAll(self):
        """跨局清理：阵容、对位、闪烁、页号全清，回到等待态"""
        self.enemies = []
        self.roster = []
        self.lane = ''
        self.version = ''
        self.state = 'waiting'
        self.flashUntil = 0
        self.page = [0] * CARD_COUNT
        self.__timer.setInterval(TICK_IDLE)
        self.update()

    def setCachedAt(self, ts):
        """记下这批数据的取到时间（右键菜单里显示新旧）"""
        self._cachedAt = ts or 0

    def __cacheAt(self):
        return getattr(self, '_cachedAt', 0) or 0

    def __ageText(self):
        ts = self.__cacheAt()

        if not ts:
            return ''

        minutes = int((time.time() - ts) / 60)

        if minutes < 1:
            return '刚刚更新'

        return f'{minutes} 分钟前'

    # ---------------------------------------------------------------- 跟随
    def startFollow(self):
        self.__timer.start()
        self.__follow(force=True)

    def stopFollow(self):
        self.__timer.stop()

    def __tick(self):
        if any(e.get('state') == 'loading' for e in self.enemies):
            self.update()

        self.__follow()

    def __clientRect(self):
        """客户端窗口（逻辑像素）"""
        rect = getLolClientWindowPos()

        if not rect:
            return None

        dpi = self.devicePixelRatioF() or 1.0

        return QRect(int(rect.x() / dpi), int(rect.y() / dpi),
                     int(rect.width() / dpi), int(rect.height() / dpi))

    def __follow(self, force=False):
        if self.__dragFrom is not None:
            return

        client = self.__clientRect()

        if not client:
            if self.isVisible():
                self.hide()
            self.__client = None
            return

        self.__client = client

        k = max(MIN_K, min(MAX_K, client.width() / BASE_CLIENT_W))

        if abs(k - self.k) > 0.001:
            self.k = k
            self.resizeToFit()

        pos = self.__positionFor(client)

        if force or self.pos() != pos:
            self.move(pos)

    def __positionFor(self, client):
        size = self.size()
        W, H = size.width(), size.height()
        wa = QApplication.desktop().availableGeometry()

        if self.__offset:
            dx, dy = self.__offset
            x = int(round(client.x() + dx * self.k))
            y = int(round(client.y() + dy * self.k))
            return QPoint(self.__clampX(x, W, wa), self.__clampY(y, H, wa))

        # 没拖过：横排居中贴客户端上方
        x = client.x() + (client.width() - W) // 2
        y = client.y() - H - int(GAP * self.k)

        if y < wa.top():
            # 上方真放不下（1080p 下客户端基本都贴顶）就压到客户端内侧顶部。
            # 这里**故意不自动折叠** —— 折起来就只剩 5 个头像，用户要的
            # 「看得更多」直接归零，不如让它盖住客户端最上面 134px。
            y = client.y()

        return QPoint(self.__clampX(x, W, wa), self.__clampY(y, H, wa))

    @staticmethod
    def __clampX(x, w, wa):
        return max(wa.left(), min(x, wa.right() - w + 1))

    @staticmethod
    def __clampY(y, h, wa):
        return max(wa.top(), min(y, wa.bottom() - h + 1))

    # ---------------------------------------------------------------- 绘制
    def __icon(self, championId):
        if championId in self.__icons:
            return self.__icons[championId]

        pm = QPixmap(ICON_DIR % championId)
        self.__icons[championId] = pm

        return pm

    def __championName(self, championId):
        """对位列表里的英雄名

        浮窗自己拿不到英雄表，问一下 connector；查不到就留空（不显示 id
        数字，那对用户没意义）。结果按 id 缓存，一局里不会重复问。
        """
        cid = int(championId or 0)

        if cid in self.__names:
            return self.__names[cid]

        name = ''

        try:
            from app.lol.connector import connector
            manager = getattr(connector, 'manager', None)

            if manager:
                name = manager.getChampionNameById(cid) or ''
        except Exception:
            name = ''

        self.__names[cid] = name

        return name

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.scale(self.k, self.k)

        if self.collapsed:
            for i in range(CARD_COUNT):
                self.__paintBar(p, i * (BAR_W + CARD_GAP), i)
        else:
            for i in range(CARD_COUNT):
                self.__paintCard(p, i * (CARD_W + CARD_GAP), i)

        p.end()

    # ------------------------------------------------------ 单张卡片 258×134
    def __paintCard(self, p, x, idx):
        w, h = CARD_W, PANEL_H
        slot = self.enemies[idx] if idx < len(self.enemies) else None
        active = bool(slot and slot.get('id'))
        mine = bool(slot and slot.get('mine'))

        p.fillRect(x, 0, w, h, SURFACE)

        flash = time.time() < self.flashUntil
        p.setPen(QPen(ACCENT if (mine or flash) else LINE, 1))
        p.drawRect(x, 0, w - 1, h - 1)

        if mine:
            # 我的对位那张卡顶上加一道金条，5 张一起看时最容易定位
            p.fillRect(x, 0, w, 2, ACCENT)

        p.fillRect(x + 1, 1, w - 2, CARD_HEAD_H - 1, HEAD)
        p.setPen(QPen(LINE2, 1))
        p.drawLine(x + 1, CARD_HEAD_H, x + w - 2, CARD_HEAD_H)

        if not active:
            self.__paintPending(p, x, idx, slot, mine)
            return

        self.__paintCardHead(p, x, idx, slot, mine)
        self.__paintCardBody(p, x, idx, slot)

    def __paintPending(self, p, x, idx, slot, mine):
        """还没锁人的格子：虚线占位，让人知道这张卡在等谁"""
        w, h = CARD_W, PANEL_H

        p.setPen(QPen(QColor('#2A2F36'), 1, Qt.DashLine))
        p.drawRect(x + 12, 8, 22, 22)

        p.setPen(DIM)
        p.setFont(font(11))
        p.drawText(QRect(x + 42, 2, w - 82, CARD_HEAD_H - 4),
                   Qt.AlignVCenter, '等待敌方锁定')

        # 还没锁人的格子也要能收起 —— 5 张卡里少一个按钮会显得坏了
        self.__paintIconButton(
            p, QRect(x + w - HEAD_BTN - HEAD_BTN_INSET, 2,
                     HEAD_BTN, CARD_HEAD_H - 4),
            f'collapse:{idx}', 'up')

        p.setPen(QColor('#2A2F36'))
        p.setFont(font(11))
        p.drawText(QRect(x + 8, CARD_HEAD_H + 2, w - 16, h - CARD_HEAD_H - 8),
                   Qt.AlignCenter, '—')

    def __paintCardHead(self, p, x, idx, slot, mine):
        w = CARD_W
        pm = self.__icon(slot['id'])

        if not pm.isNull():
            p.drawPixmap(QRect(x + 12, 6, 22, 22), pm)

        p.setPen(TEXT)
        p.setFont(font(12, True))
        p.drawText(QRect(x + 42, 2, 92, CARD_HEAD_H - 4), Qt.AlignVCenter,
                   self.__elide(p, slot.get('name') or f"英雄 {slot['id']}", 92))

        lane = laneName(slot.get('lane'))
        p.setPen(TEXT3)
        p.setFont(font(10))
        p.drawText(QRect(x + 138, 2, 46, CARD_HEAD_H - 4),
                   Qt.AlignVCenter, lane or '—')

        if mine:
            r = QRect(x + 186, 9, 56, 17)
            p.fillRect(r, QColor(227, 178, 60, 26))
            p.setPen(QPen(QColor(138, 114, 51, 200), 1))
            p.drawRect(r)
            p.setPen(ACCENT)
            p.setFont(font(9.5))
            p.drawText(r, Qt.AlignCenter, '你的对位')

        # 单张卡的刷新键：5 个人里只有一个人数据不对时，不用整批重拉。
        # 收起键占了最右，它往左让一档（两个键之间留 6px，不和徽标贴脸）
        self.__paintIconButton(
            p, QRect(x + CARD_W - HEAD_BTN * 2 - HEAD_BTN_INSET - HEAD_BTN_GAP,
                     2, HEAD_BTN, CARD_HEAD_H - 4),
            f'refresh:{idx}', 'refresh')

        # 收起键：窗口级操作，5 张卡都画 —— 每张卡都在手边，不用跨屏找
        self.__paintIconButton(
            p, QRect(x + w - HEAD_BTN - HEAD_BTN_INSET, 2,
                     HEAD_BTN, CARD_HEAD_H - 4),
            f'collapse:{idx}', 'up')

    def __paintIconButton(self, p, rect, hit, kind):
        """小图标按钮：热区按 rect 算，视觉只占中间一圈

        悬停时提亮 + 垫一层浅底，不然用户根本不知道那里能点。
        """
        hot = (self.__hoverHit == hit)

        if hot:
            p.fillRect(rect.adjusted(1, 3, -1, -3), QColor(255, 255, 255, 16))

        if kind == 'up':
            self.__paintChevron(p, rect.adjusted(3, 7, -3, -7), 'up',
                                TEXT if hot else TEXT3)
        else:
            p.setPen(TEXT if hot else TEXT3)
            p.setFont(font(12))
            p.drawText(rect, Qt.AlignCenter, '⟳')

    @staticmethod
    def __chevronPoints(rect, direction):
        """V 形折线的三个点，几何和 glyph_button.ChevronButton 一致

        `up` 是收起（∧），`down` 是展开（∨），`left` / `right` 给分页器用。
        """
        cx = rect.x() + rect.width() / 2.0
        cy = rect.y() + rect.height() / 2.0
        arm = min(rect.width(), rect.height()) * CHEVRON_ARM_RATIO
        reach = arm * 0.6

        if direction == 'up':
            pts = [(cx - arm, cy + reach), (cx, cy - reach),
                   (cx + arm, cy + reach)]
        elif direction == 'left':
            pts = [(cx + reach, cy - arm), (cx - reach, cy),
                   (cx + reach, cy + arm)]
        elif direction == 'right':
            pts = [(cx - reach, cy - arm), (cx + reach, cy),
                   (cx - reach, cy + arm)]
        else:
            pts = [(cx - arm, cy - reach), (cx, cy + reach),
                   (cx + arm, cy - reach)]

        return QPolygonF([QPointF(px, py) for px, py in pts])

    def __paintChevron(self, p, rect, direction, color):
        """自绘折线箭头

        不写 `∧` / `∨` 字符：分页条那两个 `‹` `›` 就是这么翻车的 —— 字体链
        里没字形时 Qt 会回退成别的字，画出来是两根竖线。
        """
        pen = QPen(color, 2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(self.__chevronPoints(rect, direction))

    def __paintCardBody(self, p, x, idx, slot):
        state = slot.get('state') or 'ready'
        top = CARD_HEAD_H + 3
        bodyH = PANEL_H - top - 2

        if state == 'loading':
            # 圆环 + 文字当成一组在内容区里居中，不然看着像掉到底部去了
            groupH = 20 + 5 + 16
            gy = top + max(0, (bodyH - groupH) // 2)
            cx = x + CARD_W // 2
            self.__paintSpinner(p, QRect(cx - 10, gy, 20, 20))
            p.setPen(TEXT3)
            p.setFont(font(11))
            p.drawText(QRect(x + 8, gy + 25, CARD_W - 16, 16),
                       Qt.AlignCenter, '拉取中…')
            return

        if state == 'empty':
            p.setPen(TEXT3)
            p.setFont(font(11))
            # 换行是给长数据源名留的（「OP.GG 外服 暂无该对位统计」在 1280
            # 档缩到 0.78 时一行放不下），短文案仍然一行居中。
            p.drawText(QRect(x + 8, top, CARD_W - 16, bodyH),
                       Qt.AlignCenter | Qt.TextWordWrap,
                       emptyStateText(self.source, slot.get('reason') or ''))
            return

        page = self.page[idx] if idx < len(self.page) else 0

        self.__paintColumn(p, x + 12, top, '他打不过', OK,
                           slot.get('weak') or [], page)
        self.__paintColumn(p, x + 160, top, '他压制', DAN,
                           slot.get('strong') or [], page)
        self.__paintPager(p, x, idx, slot)

    def __paintPager(self, p, x, idx, slot):
        """页码 + 左右箭头，画在右列表头右侧一直空着的那截

        只有一页时整块不画：「1/1」是纯噪音，而且没有箭头就等于没有
        「这里还能翻」这个信号 —— 翻页入口本来就藏在卡片里，得让它自己显形。
        """
        if not self.__pagerVisible(idx):
            return

        pages = self.cardPages(slot)
        page = self.page[idx] if idx < len(self.page) else 0
        y = PAGER_Y

        prevHit, nextHit = f'pagePrev:{idx}', f'pageNext:{idx}'

        # 悬停哪一侧就提亮哪一侧：两侧都能点，反馈得分开给。
        # 常态用 TEXT3 而不是 DIM —— DIM 在深色底上几乎看不见，而这两个
        # 箭头是「这里能翻页」唯一的视觉依据，看不见就等于没有入口。
        self.__paintChevron(
            p, QRect(x + PAGER_X, y, PAGER_PREV_W, PAGER_H), 'left',
            TEXT if self.__hoverHit == prevHit else TEXT3)
        self.__paintChevron(
            p, QRect(x + PAGER_X + PAGER_W - PAGER_NEXT_W, y,
                     PAGER_NEXT_W, PAGER_H), 'right',
            TEXT if self.__hoverHit == nextHit else TEXT3)

        p.setPen(TEXT2)
        p.setFont(font(9))
        p.drawText(QRect(x + PAGER_X + PAGER_PREV_W, y,
                         PAGER_W - PAGER_PREV_W - PAGER_NEXT_W, PAGER_H),
                   Qt.AlignCenter, f'{page + 1}/{pages}')

    def __paintColumn(self, p, x, y, title, color, rows, page=0):
        """一列 5 条：英雄头像 + 名字 + 对位胜率

        `page` 是这一列当前第几页（0 起）。两列共用同一个页号，页数少的
        那列翻过去会切出空列表 —— 走下面「—」那条分支，不会被当成没数据
        而报错。
        """
        p.fillRect(x, y + 7, 5, 5, color)

        p.setPen(TEXT2)
        p.setFont(font(10))
        p.drawText(QRect(x + 9, y, 124, SEC_H), Qt.AlignVCenter, title)

        y += SEC_H

        start = max(0, page) * ROWS_PER_SIDE
        chunk = (rows or [])[start:start + ROWS_PER_SIDE]

        if not chunk:
            p.setPen(QColor('#3A4048'))
            p.setFont(font(11))
            p.drawText(QRect(x, y, 130, LINE_H), Qt.AlignVCenter, '—')
            return

        for i in range(len(chunk)):
            row = chunk[i]
            ry = y + i * LINE_H
            pm = self.__icon(row['championId'])

            if not pm.isNull():
                p.drawPixmap(QRect(x, ry + 2, 18, 18), pm)

            name = self.__championName(row['championId'])

            if name:
                p.setPen(TEXT)
                p.setFont(font(10))
                p.drawText(QRect(x + 23, ry, 72, LINE_H), Qt.AlignVCenter,
                           self.__elide(p, name, 72))

            p.setPen(color)
            p.setFont(font(10, True))
            p.drawText(QRect(x + 95, ry, 42, LINE_H),
                       Qt.AlignVCenter | Qt.AlignRight,
                       f"{row['winRate'] * 100:.1f}%")

    def __paintSpinner(self, p, rect):
        """行内转圈：国服接口偶尔要一两秒，光写「拉取中」看不出是真在跑"""
        p.setPen(QPen(QColor(255, 255, 255, 28), 2))
        p.drawEllipse(rect)

        angle = int((time.time() - self.loadingSince) * 320) % 360
        p.setPen(QPen(ACCENT, 2, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, int(-angle * 16), int(100 * 16))

    # -------------------------------------------------------- 折叠条 152×34
    def __paintBar(self, p, x, idx):
        w, h = BAR_W, BAR_H
        slot = self.enemies[idx] if idx < len(self.enemies) else None
        active = bool(slot and slot.get('id'))
        mine = bool(slot and slot.get('mine'))

        p.fillRect(x, 0, w, h, SURFACE)

        flash = time.time() < self.flashUntil
        p.setPen(QPen(ACCENT if (mine or flash) else LINE, 1))
        p.drawRect(x, 0, w - 1, h - 1)

        if mine:
            p.fillRect(x, 9, 3, 22, ACCENT)

        if not active:
            p.setPen(QPen(QColor('#2A2F36'), 1, Qt.DashLine))
            p.drawRect(x + 10, 9, 20, 20)
            p.setPen(DIM)
            p.setFont(font(11))
            p.drawText(QRect(x + 38, 0, w - 70, h), Qt.AlignVCenter, '待锁定')
            self.__paintExpandCue(p, x, idx)
            return

        pm = self.__icon(slot['id'])

        if not pm.isNull():
            p.drawPixmap(QRect(x + 10, 9, 22, 22), pm)

        p.setPen(TEXT)
        p.setFont(font(12, True))
        p.drawText(QRect(x + 40, 0, w - 78, h), Qt.AlignVCenter,
                   self.__elide(p, slot.get('name') or f"英雄 {slot['id']}",
                                w - 82))
        self.__paintExpandCue(p, x, idx)

    def __paintExpandCue(self, p, x, idx):
        """折叠条右端的展开箭头

        点整条也能展开（`__hitTest` 返回 bar:N），这个箭头是给「这里能点」
        一个视觉依据 —— 之前收起来之后，界面上没有任何提示说还能展开。
        """
        rect = QRect(x + BAR_W - HEAD_BTN - 8, 0, HEAD_BTN, BAR_H)
        hot = (self.__hoverHit == f'bar:{idx}')
        self.__paintChevron(p, rect.adjusted(3, 11, -3, -11), 'down',
                            TEXT if hot else TEXT3)

    @staticmethod
    def __elide(p, text, width):
        fm = QFontMetrics(p.font())

        return fm.elidedText(text, Qt.ElideRight, max(10, width))

    # ---------------------------------------------------------------- 交互
    def __hitTest(self, pos):
        x, y = pos.x() / self.k, pos.y() / self.k

        if self.collapsed:
            if y > BAR_H:
                return ''

            idx = int(x // (BAR_W + CARD_GAP))

            if idx >= CARD_COUNT or x - idx * (BAR_W + CARD_GAP) > BAR_W:
                return ''

            return f'bar:{idx}'

        if y > PANEL_H:
            return ''

        idx = int(x // (CARD_W + CARD_GAP))

        if idx >= CARD_COUNT:
            return ''

        localX = x - idx * (CARD_W + CARD_GAP)

        if localX > CARD_W:
            return ''

        slot = self.enemies[idx] if idx < len(self.enemies) else None

        if y <= CARD_HEAD_H:
            # 收起键在最右，每张卡都有 —— 还没锁人的格子也得能收起来
            if localX >= CARD_W - HEAD_BTN - HEAD_BTN_INSET:
                return f'collapse:{idx}'

            # 刷新键只有锁了人的卡才有意义，空卡那一格留给整卡点击
            if (slot and slot.get('id')
                    and localX >= CARD_W - HEAD_BTN * 2 - HEAD_BTN_INSET
                    - HEAD_BTN_GAP):
                return f'refresh:{idx}'

        # 分页器：和 `__paintPager` 画的是同一块。只有真有多页、且这张卡
        # 是 ready 态时才认 —— 否则「1/1」那个位置会变成一块点了没反应的
        # 热区，比不画还困惑。
        if (PAGER_Y <= y <= PAGER_Y + PAGER_H
                and self.__pagerVisible(idx)):
            relX = localX - PAGER_X

            if 0 <= relX <= PAGER_W:
                if relX <= PAGER_PREV_W:
                    return f'pagePrev:{idx}'

                if relX >= PAGER_W - PAGER_NEXT_W:
                    return f'pageNext:{idx}'

        return f'card:{idx}'

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.__showMenu(event.globalPos())
            return

        if event.button() != Qt.LeftButton:
            return

        self.__pressHit = self.__hitTest(event.pos())
        self.__dragFrom = event.globalPos()
        self.__dragOrigin = self.pos()
        self.__dragged = False

    def mouseMoveEvent(self, event):
        if self.__dragFrom is None:
            self.__updateHover(event.pos())
            return

        delta = event.globalPos() - self.__dragFrom

        if not self.__dragged and delta.manhattanLength() < 4:
            return

        # 拖起来就不再显示悬停态，不然图标一直亮着，看着像被按住了
        if self.__hoverHit:
            self.__hoverHit = ''
            self.setCursor(Qt.ArrowCursor)
            self.update()

        self.__dragged = True
        self.move(self.__dragOrigin + delta)

    def __updateHover(self, pos):
        """鼠标在按钮上时提亮 + 变手型；只有按钮类热区给反馈

        整张卡 / 整条折叠条也是可点的，但它们占的地方太大，鼠标过一下就
        整块亮起来，反而像界面在闪。
        """
        hit = self.__hitTest(pos)
        hot = (hit if hit.startswith('collapse:')
               or hit.startswith('refresh:')
               or hit.startswith('pagePrev:')
               or hit.startswith('pageNext:')
               or hit.startswith('bar:') else '')

        if hot != self.__hoverHit:
            self.__hoverHit = hot
            self.setCursor(Qt.PointingHandCursor if hot else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, event):
        # 鼠标甩出窗口时收不到最后那次 mouseMove，得自己把悬停态清掉
        if self.__hoverHit:
            self.__hoverHit = ''
            self.setCursor(Qt.ArrowCursor)
            self.update()

        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.__dragFrom is None:
            return

        hit = self.__pressHit
        dragged = self.__dragged

        self.__dragFrom = None
        self.__dragOrigin = None
        self.__dragged = False
        self.__pressHit = ''
        self.__hoverHit = ''

        if dragged:
            self.__saveOffset()
            return

        if hit.startswith('collapse:'):
            # 收起整个浮窗，不是单收一张 —— 宽度是按 5 张一起算的，
            # 单收一张剩下的会歪
            self.setCollapsed(True)
        elif hit.startswith('refresh:'):
            index = int(hit.split(':', 1)[1])
            slot = self.enemies[index] if index < len(self.enemies) else None

            if slot and slot.get('id'):
                self.refreshOneRequested.emit(slot['id'])
        elif hit.startswith('pagePrev:'):
            self.__turnPage(int(hit.split(':', 1)[1]), -1)
        elif hit.startswith('pageNext:'):
            self.__turnPage(int(hit.split(':', 1)[1]), 1)
        elif hit.startswith('card:'):
            # 点卡片正文翻下一页。这本来是「点了没反应」的那块 —— 热区
            # 早就切好了，release 里一直没有对应分支，用户以为浮窗点不动。
            self.__turnPage(int(hit.split(':', 1)[1]), 1)
        elif hit.startswith('bar:'):
            # 折叠态点哪一条都是展开（单独展开某张卡没意义：宽度按 5 张算的）
            self.setCollapsed(False)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.resetPosition()

    def __saveOffset(self):
        client = self.__client or self.__clientRect()

        if not client or not self.k:
            return

        dx = (self.x() - client.x()) / self.k
        dy = (self.y() - client.y()) / self.k
        self.__offset = (dx, dy)
        cfg.set(cfg.bpOverlayOffset, f'{dx:.1f},{dy:.1f}')

    def __showMenu(self, pos):
        menu = QMenu(self)
        menu.setStyleSheet(
            'QMenu{background:#101215;color:#EAECEF;border:1px solid #2C3138;'
            'padding:4px;}'
            'QMenu::item{padding:5px 18px;font-size:12px;}'
            'QMenu::item:selected{background:#262C33;}'
            'QMenu::item:disabled{color:#5A626C;}'
            'QMenu::separator{height:1px;background:#1F2329;margin:4px 6px;}')

        # 数据新旧放在最上面，看一眼就知道要不要刷
        age = self.__ageText()
        src = self.source + (f' · {self.version}' if self.version else '')
        head = f'{src} · {age}' if age else src

        if head:
            info = menu.addAction(head)
            info.setEnabled(False)
            menu.addSeparator()

        menu.addAction('刷新全部（5 人）', self.refreshAllRequested.emit)

        if self.collapsed:
            menu.addAction('展开 5 张卡', lambda: self.setCollapsed(False))
        else:
            menu.addAction('收起成 5 条', lambda: self.setCollapsed(True))

        menu.addSeparator()
        menu.addAction('复位位置', self.resetPosition)
        menu.addAction('关闭浮窗（本局）', self.dismissRequested.emit)

        menu.exec_(pos)

    # ---------------------------------------------------------------- 显示
    def showOverlay(self):
        self.show()
        self.raise_()
        self.startFollow()

    def hideOverlay(self):
        self.stopFollow()
        self.hide()
