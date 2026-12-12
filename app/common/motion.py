# coding:utf-8
"""动效层：全项目唯一的动画入口

规范依据：《UI 重设计规范》2.6 + `design/mockups/motion.html` 的 13 个场景。

五条铁律（写在这里是因为踩过）：

1. **同一控件同一时刻只允许 1 个动效**。入口一律先 `stop(w)`，否则快速切页两次
   会停在半透明（P2）。
2. **`QGraphicsEffect` 是单槽位**。`player_card.py:669` 常驻一个 `opacityEffect`
   做阵亡态半透明、`champion_icon_widget.py:165` 常驻 opacity、`tool_tip.py:34`
   常驻阴影。所以**结束时必须恢复进场前的那个 effect 对象，绝不能写
   `setGraphicsEffect(None)`** —— 规范 2.6 那句「结束后 setGraphicsEffect(None)
   释放」是错的，照做会让阵亡态半透明永久消失（R8）。
3. **布局管理的控件禁止动 pos / geometry**：下一次 relayout 会把它拽回去；
   动 geometry 会触发整棵子树重排（10 人卡 × 20 场必卡）。位移一律做进
   effect 的 `draw()` 里。
4. **同一时刻整条子树最多 1 个 effect**：父控件已有 effect 时，子控件再挂会让
   子树走两遍离屏渲染。检测到祖先有 effect 就**跳过本次动效**（记 debug 日志，
   不抛错，避免刷屏）。
5. **减弱动效开启时零动画**：直接走瞬时完成分支，不建任何 `QAbstractAnimation`。

B0 阶段：本模块只建地基，**调用方数量必须是 0**（B1 起逐个接入）。
"""

import ctypes
import logging
import weakref

from PyQt5.QtCore import (QEasingCurve, QEvent, QObject, QParallelAnimationGroup,
                          QPointF, QPropertyAnimation, QRectF, QTimer, Qt,
                          pyqtProperty, pyqtSignal)
from PyQt5.QtGui import QColor, QCursor, QPainter, QPixmap
from PyQt5.QtWidgets import QGraphicsEffect, QWidget
from PyQt5 import sip

from app.common.design_tokens import DUR, color

_LOG = logging.getLogger(__name__)

# --------------------------------------------------------------------- 缓动
EASE_OUT = QEasingCurve.OutCubic        # cubic-bezier(.33, 1, .68, 1)
EASE_IN = QEasingCurve.InCubic          # cubic-bezier(.32, 0, .67, 0)
EASE_LINEAR = QEasingCurve.Linear

#: OutBack 默认 overshoot 1.70158（≈1.7），设计要 1.2 -> amplitude 0.5
POP_AMPLITUDE = 0.5


def easePop() -> QEasingCurve:
    """模态弹窗用的过冲曲线（OutBack，amplitude 0.5 ≈ 过冲 1.2）

    每次返回**新对象**：QEasingCurve 是值类型，但 setAmplitude 会改自身，
    共享一个实例迟早被别处改坏。
    """
    curve = QEasingCurve(QEasingCurve.OutBack)
    curve.setAmplitude(POP_AMPLITUDE)

    return curve


def easeOutBackName() -> str:
    return 'ease-pop'


# ------------------------------------------------------------- 减弱动效开关
_override = None      # 进程内覆盖（设置页开关）；None = 跟随系统
_system = None        # 系统「显示动画」的缓存

#: SPI_GETCLIENTAREAANIMATION
_SPI_GETCLIENTAREAANIMATION = 0x1042


def motionEnabled() -> bool:
    """当前是否播放动效：进程内覆盖 > 系统设置 > 默认开"""
    if _override is not None:
        return bool(_override)

    if _system is None:
        syncFromSystem()

    return True if _system is None else bool(_system)


def setMotionEnabled(flag: bool) -> None:
    """设置页开关；立即生效，不重启"""
    global _override
    _override = None if flag is None else bool(flag)


def syncFromSystem() -> bool:
    """读 Windows 无障碍「显示动画」（SPI_GETCLIENTAREAANIMATION）

    读不到（非 Windows / 调用失败）时返回 True —— 宁可多播动画，也别让程序
    在某些机器上「看起来卡住」。不轮询：只在启动和设置页打开时各读一次。
    """
    global _system
    flags = ctypes.c_int(1)

    try:
        ok = ctypes.windll.user32.SystemParametersInfoW(
            _SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(flags), 0)
        _system = bool(flags.value) if ok else True
    except (AttributeError, OSError):     # 非 Windows
        _system = True

    return _system


# ------------------------------------------------------------------- effect
class _FadeSlide(QGraphicsEffect):
    """把「不透明度 + 等比缩放 + 位移」做进**一个** effect

    为什么不用两个 effect / 不动 pos：

    - `QGraphicsEffect` 单槽位，opacity 和位移拆开就装不下；
    - 布局里的控件动 `pos` 会被下一次 relayout 回弹；
    - 动 `geometry` 触发整棵子树重排，10 人卡 × 20 场直接掉帧。

    `draw()` 里取一次 sourcePixmap，然后按 `opacity/scale/offset` 变换后画回去。
    四个属性都是 `pyqtProperty`，这样 `QPropertyAnimation` 能直接驱动。
    """

    def __init__(self, widget=None):
        super().__init__(widget)
        self._widget = widget
        self._opacity = 1.0
        self._baseOpacity = 1.0
        self._scale = 1.0
        self._dx = 0.0
        self._dy = 0.0

    # ---- 属性（QPropertyAnimation 的目标）
    def _getOpacity(self) -> float:
        return self._opacity

    def _setOpacity(self, value: float) -> None:
        value = max(0.0, min(1.0, float(value)))
        if abs(value - self._opacity) < 1e-4:
            return
        self._opacity = value
        self.update()

    opacity = pyqtProperty(float, _getOpacity, _setOpacity)

    def _getBaseOpacity(self) -> float:
        return self._baseOpacity

    def _setBaseOpacity(self, value: float) -> None:
        """应用态的基础不透明度（阵亡卡 0.7）。和动画进度是**相乘**关系：
        实际 alpha = baseOpacity × opacity，所以动效播完回到 1.0 时
        卡片停在 baseOpacity 上，不会被动画冲回全不透明。"""
        value = max(0.0, min(1.0, float(value)))

        if abs(value - self._baseOpacity) < 1e-4:
            return

        self._baseOpacity = value
        self.update()

    baseOpacity = pyqtProperty(float, _getBaseOpacity, _setBaseOpacity)

    def _getScale(self) -> float:
        return self._scale

    def _setScale(self, value: float) -> None:
        value = max(0.01, float(value))
        if abs(value - self._scale) < 1e-4:
            return
        self._scale = value
        self.update()

    scale = pyqtProperty(float, _getScale, _setScale)

    def _getOffsetX(self) -> float:
        return self._dx

    def _setOffsetX(self, value: float) -> None:
        if abs(value - self._dx) < 0.01:
            return
        self._dx = float(value)
        self.update()

    offsetX = pyqtProperty(float, _getOffsetX, _setOffsetX)

    def _getOffsetY(self) -> float:
        return self._dy

    def _setOffsetY(self, value: float) -> None:
        if abs(value - self._dy) < 0.01:
            return
        self._dy = float(value)
        self.update()

    offsetY = pyqtProperty(float, _getOffsetY, _setOffsetY)

    # ---- 绘制
    def _size(self):
        widget = self._widget

        if widget is not None and not sip.isdeleted(widget):
            return widget.width(), widget.height()

        return 0, 0

    def draw(self, painter: QPainter) -> None:
        """一次离屏绘制完成透明度 + 缩放 + 位移"""
        pixmap, offset = self.sourcePixmap(Qt.LogicalCoordinates,
                                           QGraphicsEffect.NoPad)

        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            return

        width, height = self._size()

        painter.save()
        painter.setOpacity(painter.opacity() * self._opacity * self._baseOpacity)

        if self._dx or self._dy:
            painter.translate(self._dx, self._dy)

        if abs(self._scale - 1.0) > 1e-4:
            center = QPointF(width / 2.0, height / 2.0)
            painter.translate(center)
            painter.scale(self._scale, self._scale)
            painter.translate(-center)

        painter.drawPixmap(offset, pixmap)
        painter.restore()

    def boundingRectFor(self, rect):     # noqa: N802  (Qt 命名)
        """位移/缩放后要多刷一圈，否则移动中的控件会留残影"""
        pad = abs(self._dx) + abs(self._dy) + 2

        return rect.adjusted(-pad, -pad, pad, pad)


# ------------------------------------------------------------------ 生命周期
_running = weakref.WeakKeyDictionary()   # widget -> QParallelAnimationGroup
_saved = weakref.WeakKeyDictionary()     # widget -> 进场前的 effect（可能是 None）
#: `attach()` 挂上去的**常驻** `_FadeSlide`（widget -> effect）。
#: 和 `_saved` 分开记：`_saved` 是"临时占槽，结束要卸"，这里是"永久占槽，别卸"。
_attached = weakref.WeakKeyDictionary()


def _alive(widget) -> bool:
    return widget is not None and not sip.isdeleted(widget)


def _ancestorHasEffect(widget) -> bool:
    """祖先链上已经有 effect 吗（P4：整条子树最多 1 个）"""
    parent = widget.parent()

    while parent is not None and _alive(parent):
        if isinstance(parent, QWidget) and parent.graphicsEffect() is not None:
            return True
        parent = parent.parent()

    return False


def save_effect(widget) -> None:
    """记录控件进场前**有没有**自己的 effect

    ⚠ Qt 事实（实测，与架构文档 2.4/R8 的写法有出入）：`QWidget.setGraphicsEffect()`
    会**直接销毁**被替换掉的旧 effect —— `w.setGraphicsEffect(新)` 之后
    `sip.isdeleted(原对象) == True`。所以「存下原对象、结束时再装回去」在 PyQt5
    里做不到，装回去只会拿到一个野指针并抛 `RuntimeError`。

    本模块因此采用更保守的策略：**本来就有 effect 的控件，整场动效跳过**，
    一个字节都不碰（见 `_prepare`）。`_saved` 只用来标记「这个槽位是我们临时占的」，
    恢复时把临时 effect 卸掉即可。真正要让 `player_card` 的阵亡态也能播动效，
    得先把它从 effect 改成 `QPainter` 全局 alpha（架构文档 R8 已列，B4 做）。
    """
    if not _alive(widget) or widget in _saved:
        return

    _saved[widget] = widget.graphicsEffect()


def restore_effect(widget) -> None:
    """把临时 effect 卸掉（`setGraphicsEffect(None)` 会让 Qt 销毁它）

    进场时若控件自带 effect，`_prepare` 根本没接管，这里什么都不做 —— 原对象
    仍在原位，身份不变。
    """
    if not _alive(widget) or widget not in _saved:
        return

    original = _saved.pop(widget)
    current = widget.graphicsEffect()

    if current is original:
        return

    if original is not None and sip.isdeleted(original):
        original = None

    widget.setGraphicsEffect(original)


def stop(widget) -> None:
    """打断动画 + 恢复 effect + 删动画对象（入口处必调）"""
    if not _alive(widget):
        return

    group = _running.pop(widget, None)

    if group is not None:
        try:
            group.stop()
            group.deleteLater()
        except RuntimeError:              # 已经被 Qt 回收
            pass

    restore_effect(widget)


def isAnimating(widget) -> bool:          # noqa: N802  (对外 API 用驼峰)
    """该控件当前是否正在播动效（数据刷新时用它挡叠加）"""
    if not _alive(widget):
        return False

    group = _running.get(widget)

    if group is None:
        return False

    try:
        return group.state() == QParallelAnimationGroup.Running
    except RuntimeError:
        return False


def _prepare(widget, ms: int):
    """所有动效的公共前置：门禁 -> 打断旧动画 -> 存 effect -> 挂新 effect

    返回 `(effect, group)`；返回 `(None, None)` 表示「不播动画」。
    """
    if not _alive(widget) or ms <= 0:
        return None, None

    if not motionEnabled():
        return None, None

    attached = _attached.get(widget)

    if attached is not None and widget.graphicsEffect() is attached:
        # 我们自己的常驻 effect（`attach()` 挂的）：复用，既不新建也不跳过。
        # 这是"阵亡卡也要能动"的唯一通道 —— 换成别人的 effect 早被跳过了。
        stop(widget)

        group = QParallelAnimationGroup(widget)
        _running[widget] = group

        return attached, group

    if widget.graphicsEffect() is not None:
        # 别人的 effect（阴影 / 外部塞的透明度）：装临时 effect 会把它**销毁**，
        # 整场跳过。注意这条**仍然**适用于非 attach 的 effect，不能放宽。
        _LOG.debug('skip motion: widget already owns a QGraphicsEffect (%r)',
                   widget)

        return None, None

    if _ancestorHasEffect(widget):
        # P4：父子 effect 叠加会走两遍离屏渲染，宁可不播
        _LOG.debug('skip motion: ancestor already has QGraphicsEffect (%r)', widget)
        return None, None

    stop(widget)
    save_effect(widget)

    effect = _FadeSlide(widget)
    widget.setGraphicsEffect(effect)

    group = QParallelAnimationGroup(widget)   # P1：parent 必须是 widget，否则被 GC
    _running[widget] = group

    return effect, group


def _addPropertyAnimation(group, effect, name: bytes, start, end, ms, easing):
    anim = QPropertyAnimation(effect, name, group)
    anim.setDuration(ms)
    anim.setStartValue(start)
    anim.setEndValue(end)
    anim.setEasingCurve(easing)
    group.addAnimation(anim)

    return anim


def _run(widget, group, effect, ms, done=None, hide=False):
    """收尾：结束回调里恢复原 effect 再执行用户回调（P3：先判 sip.isdeleted）"""
    def finished():
        _running.pop(widget, None)
        restore_effect(widget)

        # 常驻 effect 不会被 restore 卸掉，所以要把动画进度归 1：
        # 否则 fadeOut 把它停在 0，之后再 show() 就是全透明 —— 看不见的幽灵卡。
        resident = _attached.get(widget)

        if resident is not None and resident is effect:
            effect.opacity = 1.0

        # 动画期间收到的 baseOpacity 目标值在这里落地
        want = _wanted.pop(widget, None)

        if want is not None and _alive(widget):
            setBaseOpacity(widget, want)
        group.deleteLater()          # 不留孤儿：parent=widget 否则要活到窗口销毁

        if _alive(widget) and hide:
            widget.hide()

        if done is not None and _alive(widget):
            done()

    group.finished.connect(finished)
    group.start()

    return group


# ------------------------------------------------------------------ 常驻槽位
#: 动画进行中收到的 baseOpacity 目标值（结束后再落地，见 finished）
_wanted = weakref.WeakKeyDictionary()


def attach(widget, baseOpacity: float = 1.0):
    """把一个**常驻** `_FadeSlide` 装到控件上（占住 effect 槽位）

    为什么需要它：`QGraphicsEffect` 每个控件只有一个槽，而 `setGraphicsEffect()`
    会**销毁**被替换掉的旧 effect。所以"控件自己常驻一个透明度 effect"和
    "播进场动效要临时装一个 `_FadeSlide`"是天然互斥的 —— 原来的
    `_prepare()` 见到已有 effect 就整场跳过，阵亡卡（常驻 0.7 透明度）永远不动。

    `attach()` 把两件事合成一件：这个 `_FadeSlide` 既当"应用态透明度"（`baseOpacity`），
    又当动效的载具（`opacity` 由动画驱动）。实际 alpha = `baseOpacity × opacity`。

    **惰性**：`baseOpacity == 1.0` 时不装。装了就一定多一次离屏合成，实测同一张
    卡片走 `_FadeSlide` 和走 `QGraphicsOpacityEffect` 在 41 个像素上差 1/255 ——
    普通卡没必要为这个付出代价。只有真的需要半透明（阵亡 0.7）才占槽。

    幂等：重复调用只更新 `baseOpacity`。
    """
    if not _alive(widget):
        return None

    current = _attached.get(widget)

    if current is not None and widget.graphicsEffect() is current:
        current.baseOpacity = baseOpacity

        return current

    if boxed(baseOpacity) >= 1.0:
        # 不占槽：没有 effect 的控件才和改造前逐像素相同
        _attached.pop(widget, None)

        return None

    if widget in _running:
        # 动画进行中：此刻换 effect 会把正在跑的 `_FadeSlide` 销毁，
        # 动画当场断掉。先记下目标值，等 finished 里再落地。
        _wanted[widget] = baseOpacity

        return None

    effect = _FadeSlide(widget)
    effect.baseOpacity = baseOpacity
    _attached[widget] = effect
    widget.setGraphicsEffect(effect)

    return effect


def boxed(value: float) -> float:
    """夹到 0~1（名字取"已被 clamp"的意思，避免和局部变量撞）"""
    return max(0.0, min(1.0, float(value)))


def setBaseOpacity(widget, value: float) -> None:
    """改应用态的不透明度（阵亡卡 0.7）。回 1.0 就把 effect 让出来"""
    if not _alive(widget):
        return

    value = boxed(value)
    effect = _attached.get(widget)

    if widget in _running:
        _wanted[widget] = value

        return

    if effect is None:
        if value < 1.0:
            attach(widget, value)

        return

    if value >= 1.0:
        # 回到全不透明：卸掉常驻 effect，画面才能逐像素等于"没有 effect"
        _attached.pop(widget, None)
        effect.opacity = 1.0

        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

        return

    effect.baseOpacity = value


def baseOpacity(widget) -> float:
    """当前应用态不透明度（没 attach 过按 1.0 算）"""
    effect = _attached.get(widget)

    if effect is None:
        return 1.0

    try:
        return effect.baseOpacity
    except RuntimeError:
        return 1.0


def detach(widget) -> None:
    """卸掉 `attach()` 挂的常驻 effect（控件销毁前不必调，WeakKeyDictionary 会自己清）"""
    effect = _attached.pop(widget, None)
    _wanted.pop(widget, None)

    if effect is None or not _alive(widget):
        return

    if widget.graphicsEffect() is effect:
        widget.setGraphicsEffect(None)



# ------------------------------------------------------------------ 公开 API
def fadeIn(widget, ms: int = DUR['card'], dy: int = 0, dx: int = 0,
           done=None):
    """淡入（场景 01/07/12）。`dy` 给非 0 就是「淡入 + 位移」"""
    effect, group = _prepare(widget, ms)

    if effect is None:
        if done is not None and _alive(widget):
            done()

        return None

    effect.opacity = 0.0
    effect.offsetX = dx
    effect.offsetY = dy

    _addPropertyAnimation(group, effect, b'opacity', 0.0, 1.0, ms, EASE_OUT)

    if dx:
        _addPropertyAnimation(group, effect, b'offsetX', float(dx), 0.0, ms, EASE_OUT)

    if dy:
        _addPropertyAnimation(group, effect, b'offsetY', float(dy), 0.0, ms, EASE_OUT)

    return _run(widget, group, effect, ms, done)


def fadeOut(widget, ms: int = DUR['fadeOut'], hide: bool = True, done=None):
    """淡出（场景 03：只淡出不缩放）。动画结束才 hide"""
    effect, group = _prepare(widget, ms)

    if effect is None:
        if hide and _alive(widget):
            widget.hide()

        if done is not None and _alive(widget):
            done()

        return None

    effect.opacity = 1.0
    _addPropertyAnimation(group, effect, b'opacity', 1.0, 0.0, ms, EASE_IN)

    return _run(widget, group, effect, ms, done, hide=hide)


def popIn(widget, ms: int = DUR['card'], scaleFrom: float = 0.96,
          dy: int = 8, done=None):
    """浮层出现（场景 02）：淡入 + 缩放 + 上移"""
    effect, group = _prepare(widget, ms)

    if effect is None:
        if done is not None and _alive(widget):
            done()

        return None

    effect.opacity = 0.0
    effect.scale = scaleFrom
    effect.offsetY = float(dy)

    _addPropertyAnimation(group, effect, b'opacity', 0.0, 1.0, ms, EASE_OUT)
    _addPropertyAnimation(group, effect, b'scale', scaleFrom, 1.0, ms, EASE_OUT)
    _addPropertyAnimation(group, effect, b'offsetY', float(dy), 0.0, ms, EASE_OUT)

    return _run(widget, group, effect, ms, done)


def popInModal(widget, ms: int = DUR['modal'], scaleFrom: float = 0.94,
               done=None):
    """模态弹窗出现（场景 04）：缩放 + 淡入，OutBack 过冲 1.2"""
    effect, group = _prepare(widget, ms)

    if effect is None:
        if done is not None and _alive(widget):
            done()

        return None

    curve = easePop()
    effect.opacity = 0.0
    effect.scale = scaleFrom

    _addPropertyAnimation(group, effect, b'opacity', 0.0, 1.0, ms, EASE_OUT)
    _addPropertyAnimation(group, effect, b'scale', scaleFrom, 1.0, ms, curve)

    return _run(widget, group, effect, ms, done)


def slideIn(widget, dy: int = 6, ms: int = DUR['page'], done=None):
    """页面切换（场景 01）：淡入 + 上移 6px，**不用库的横向 slide**"""
    return fadeIn(widget, ms=ms, dy=dy, done=done)


def slideThumb(thumb, x: int, width: int, ms: int = DUR['segment']):
    """分段控件滑块（场景 10）：x 与 width 同时动，220ms

    滑块是绝对定位的子控件（不在布局里），所以可以直接动 geometry；
    如果在布局里，必须改走 effect（见铁律 3）。
    """
    if not _alive(thumb):
        return None

    target = thumb.geometry()
    target.setX(int(x))
    target.setWidth(int(width))

    if not motionEnabled() or ms <= 0:
        thumb.setGeometry(target)

        return None

    if _ancestorHasEffect(thumb):
        thumb.setGeometry(target)

        return None

    running = _running.pop(thumb, None)

    if running is not None:
        try:
            running.stop()
            running.deleteLater()
        except RuntimeError:
            pass

    group = QParallelAnimationGroup(thumb)
    _running[thumb] = group
    anim = QPropertyAnimation(thumb, b'geometry', group)
    anim.setDuration(ms)
    anim.setStartValue(thumb.geometry())
    anim.setEndValue(target)
    anim.setEasingCurve(EASE_OUT)
    group.addAnimation(anim)

    def finished():
        _running.pop(thumb, None)
        group.deleteLater()

    group.finished.connect(finished)
    group.start()

    return group


def barTo(bar, value: int, ms: int = DUR['bar'], animate: bool = True):
    """进度条 / 胜率条数值（场景 11）：400ms；首屏传 animate=False

    只认真正有 `value` 属性的控件（QProgressBar 一族）；自绘的胜率条没有属性
    动画可挂，直接落到终值 —— 比强行改 geometry 稳。
    """
    if bar is None:
        return None

    hasValue = bar.metaObject().indexOfProperty('value') >= 0 if hasattr(bar, 'metaObject') else False

    if not animate or not motionEnabled() or ms <= 0 or not hasValue:
        if hasattr(bar, 'setValue'):
            bar.setValue(int(value))

        return None

    running = _running.pop(bar, None)

    if running is not None:
        try:
            running.stop()
            running.deleteLater()
        except RuntimeError:
            pass

    group = QParallelAnimationGroup(bar)
    _running[bar] = group
    anim = QPropertyAnimation(bar, b'value', group)
    anim.setDuration(ms)
    anim.setStartValue(bar.value())
    anim.setEndValue(int(value))
    anim.setEasingCurve(EASE_OUT)
    group.addAnimation(anim)

    def finished():
        _running.pop(bar, None)
        group.deleteLater()

    group.finished.connect(finished)
    group.start()

    return group


class Shimmer(QObject):
    """骨架屏 shimmer（场景 08）：30fps 推进 0..1 相位

    规范要求只给骨架块开，**不要给整页开**（低端机 30fps 全屏重绘会掉帧）。
    目标控件在 `paintEvent` 里读 `offset()` 画 QLinearGradient。
    """

    updated = pyqtSignal(float)

    def __init__(self, widget, period: int = DUR['shimmer'], parent=None):
        super().__init__(parent if parent is not None else widget)
        self._widget = widget
        self._period = max(200, int(period))
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)       # ≈30fps
        self._timer.timeout.connect(self._tick)

    def offset(self) -> float:
        """0..1 的循环相位"""
        return self._phase

    def start(self) -> None:
        if not motionEnabled():
            self._phase = 0.0
            self._update()

            return

        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def isRunning(self) -> bool:          # noqa: N802
        return self._timer.isActive()

    def _tick(self) -> None:
        self._phase = (self._phase + 33.0 / self._period) % 1.0
        self._update()

    def _update(self) -> None:
        if not _alive(self._widget):
            self._timer.stop()

            return

        self._widget.update()
        self.updated.emit(self._phase)


# ------------------------------------------------------------------ 悬停渐变
class HoverFade(QObject):
    """鼠标移入 / 移出时把悬停底色调淡入淡出（场景 05「列表悬停」，100ms）

    为什么不用样式表：Qt 的 QSS **没有 transition**，改 `background-color` 只能
    瞬变；每帧重设一次 stylesheet 会触发整棵子树重新 polish，10 张卡 × 20 行
    一起悬停会抖（CSS 里一句 `transition` 就能做到的事，Qt 里代价完全不同）。

    所以底色不写在 QSS 里，而是让控件在 `paintEvent` 末尾叠一层：画在 QSS 背景
    之上、子控件之下，颜色每次绘制时从令牌现取，切主题自动跟随。

    用法：

        def __init__(self, ...):
            self.hover = HoverFade(self, radius=8)

        def paintEvent(self, event):
            super().paintEvent(event)
            self.hover.paint()

    铁律 1 同样适用：快速进出时**打断上一次**动画，从当前进度接着走，不会闪。
    """

    def __init__(self, widget, color_name: str = 'hover', radius: int = 0,
                 ms: int = None, parent=None):
        super().__init__(parent if parent is not None else widget)
        self._widget = widget
        self._colorName = color_name
        self._radius = int(radius)
        self._ms = int(DUR['hover'] if ms is None else ms)
        self._value = 0.0
        self._anim = None
        self._pending = False

        if widget is not None:
            widget.installEventFilter(self)

    # ---- 进度属性（QPropertyAnimation 的目标）
    def _getValue(self) -> float:
        return self._value

    def _setValue(self, value: float) -> None:
        value = max(0.0, min(1.0, float(value)))

        if abs(value - self._value) < 1e-3:
            return

        self._value = value
        self._repaint()

    value = pyqtProperty(float, _getValue, _setValue)

    def isActive(self) -> bool:           # noqa: N802  (对外 API 用驼峰)
        anim = self._anim

        if anim is None:
            return False

        try:
            return anim.state() == QPropertyAnimation.Running
        except RuntimeError:
            return False

    # ---- 事件
    def eventFilter(self, obj, event):    # noqa: N802  (Qt 命名)
        if obj is not self._widget:
            return False

        kind = event.type()

        if kind == QEvent.Enter:
            self._to(1.0)
        elif kind == QEvent.Leave:
            # 行里有 QLabel 子控件，鼠标从行移到字上会先给父控件一个 Leave。
            # 不能直接淡出，等这一轮事件走完再看指针是否还在行内。
            self._pending = True
            QTimer.singleShot(0, self.__checkLeave)
        elif kind == QEvent.Hide:
            self._stop()
            self._value = 0.0

        return False

    def __checkLeave(self):
        self._pending = False

        widget = self._widget

        if not _alive(widget):
            return

        inside = widget.rect().contains(widget.mapFromGlobal(QCursor.pos()))

        if not inside:
            self._to(0.0)

    # ---- 内部
    def _stop(self) -> None:
        anim, self._anim = self._anim, None

        if anim is None:
            return

        try:
            anim.stop()
            anim.deleteLater()
        except RuntimeError:
            pass

    def _to(self, target: float) -> None:
        if abs(target - self._value) < 1e-3 and not self.isActive():
            self._target = target

            return

        self._stop()

        if not motionEnabled() or self._ms <= 0:
            self._value = float(target)
            self._repaint()

            return

        anim = QPropertyAnimation(self, b'value', self)
        # 从当前进度接着走：快速进出时不会先跳回 0 再爬升
        anim.setDuration(max(1, int(self._ms * abs(target - self._value))))
        anim.setStartValue(self._value)
        anim.setEndValue(float(target))
        anim.setEasingCurve(EASE_OUT)
        self._anim = anim
        anim.start()
        self._target = target

    def _repaint(self) -> None:
        widget = self._widget

        if _alive(widget):
            widget.update()

    def paint(self) -> None:
        """在控件 `paintEvent` 末尾调用：按当前进度叠一层悬停色"""
        if self._value <= 0.002:
            return

        widget = self._widget

        if not _alive(widget) or not widget.isVisible():
            return

        fill = QColor(color(self._colorName))
        fill.setAlphaF(min(1.0, fill.alphaF() * self._value))

        painter = QPainter(widget)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)

        rect = QRectF(widget.rect())

        if self._radius > 0:
            # 内缩半像素，圆角边缘才不会带一圈毛边
            rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)
            painter.drawRoundedRect(rect, self._radius, self._radius)
        else:
            painter.drawRect(rect)

        painter.end()
