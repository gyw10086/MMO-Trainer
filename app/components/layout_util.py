# coding:utf-8
"""清空布局 / 销毁控件

为什么不能直接 `widget.setParent(None)`
--------------------------------------
断掉父级会让控件变成**顶层窗口**。多数时候没问题——它本来就在屏幕上显示着，
`setParent()` 会顺手把它 hide 掉。但对**「刚建出来、布局还没走到 activate
就被清掉」**的控件会出事，典型场景是 `Pager.setTotal()` 立刻 emit
`pageChanged`，同一次更新里重入渲染两遍：

1. `addWidget()` 已经把 `WA_WState_Visible` 置上了，但此刻父级还不可见
   （布局没 activate），`isVisible()` 返回 False；
2. 紧接着第二次渲染把它清掉，`hide()` 一看 `isVisible()` 已经是 False
   就直接返回了（`QWidget::setVisible` 的早退），`WA_WState_Visible`
   并没有被清掉；
3. `setParent(None)` 之后没有 parent 了，`isVisible()` 的公式退化成
   `WA_WState_Visible && true` —— 于是它以顶层窗口的身份冒出来，Windows
   还给它补一个标题栏，写着进程名（pythonw）。

用户看到的就是「切页签时一个白色小窗闪一下」。

所以销毁前先把控件挪进一个永不显示的垃圾桶容器，让它一直是「有 parent
的普通子控件」，永远不会被当成窗口。
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLayout, QWidget

# 垃圾桶：模块级引用住，不能让它被回收（回收时会连带 delete 里面的子控件，
# 而那些控件可能刚进 DeferredDelete 队列，析构顺序会乱）
_TRASH = None


def trashWidget() -> QWidget:
    """一个只进不出的隐藏容器，专门接住待销毁的控件"""
    global _TRASH

    if _TRASH is None:
        box = QWidget()
        box.setObjectName('__discardBin__')
        # 双保险：即使将来有人误 show 它或它的子孙，也不会真的上屏
        box.setAttribute(Qt.WA_DontShowOnScreen, True)
        box.hide()
        _TRASH = box

    return _TRASH


def discardWidget(widget: QWidget):
    """把一个控件从屏幕上摘掉并排队销毁

    比 `widget.setParent(None)` 安全：控件始终保持「某个容器的子控件」
    身份，不会因为 parent 为空而变成顶层窗口。
    """
    if widget is None:
        return

    widget.setParent(trashWidget())
    widget.deleteLater()


def clearLayout(layout: QLayout):
    """递归清空布局，并安全销毁里面的控件

    `takeAt` 会让控件脱离布局但保留父级，交给 `discardWidget` 挪进垃圾桶，
    再等事件循环空闲时销毁。
    """
    if layout is None:
        return

    while layout.count():
        item = layout.takeAt(0)

        if item is None:
            continue

        widget = item.widget()

        if widget is not None:
            discardWidget(widget)
            continue

        inner = item.layout()

        if inner is not None:
            clearLayout(inner)
