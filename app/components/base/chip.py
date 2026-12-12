# coding:utf-8
"""标签（Chip）：两种形态，一套配色表

改造前是两个互不相干的类：

* `player_card.Chip` —— 16px 软底胶囊、圆角 8、10px 字，用于玩家卡上的
  「中单」「双排」「4/6/3」这类标签，支持 `setAccent()` 动态色
* `patch_news.MicroBadge` —— 18px、**1px 40% 描边 + 7% 软底**、9px 等宽字，
  用于总览「近期改动」的分类角标，带 `clicked` 信号

两者的**形态不同**（一个是胶囊、一个是描边小牌），合并时不能二选一 ——
选哪个都会让另一边肉眼可见地变样。所以这里保留两个 `variant`，
配色统一走 `base.style.chipStyle()`：

    variant='pill'  -> 圆角 8、软底、无描边、10px 常规字
    variant='badge' -> 1px 40% 描边、7% 同色底、9px 等宽字

默认 `pill`，所以 `player_card` 里 8 个 tone 的调用一行都不用改。
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QLabel, QSizePolicy

from app.common.design_tokens import font, mono, withAlpha
from app.components.base.style import chipStyle

#: 两种形态的高度 / 圆角（写死在这里，和改造前逐像素对齐）
PILL_HEIGHT = 16
PILL_RADIUS = 8
BADGE_HEIGHT = 18


class Chip(QLabel):
    """通用标签

    Parameters
    ----------
    text: 文字
    tone: 色调名（见 `base.style.CHIP_TONE_KEYS`），不认识的一律按 `default`
    variant: `'pill'`（默认，玩家卡用）/ `'badge'`（描边角标，公告分类用）
    """

    #: 点击。只有 badge 形态真的会被点（公告行靠它弹详情），
    #: 但信号挂在基类上，pill 形态没人接就是空跑，不影响行为
    clicked = pyqtSignal()

    def __init__(self, text: str = '', tone: str = 'default', parent=None,
                 variant: str = 'pill'):
        super().__init__(text, parent)

        self.variant = variant if variant in ('pill', 'badge') else 'pill'
        self.tone = tone or 'default'
        #: 动态色（`premade` 用）：同一个"双排"标签在不同组里要显示不同颜色
        self.accent = ''

        self.setAlignment(Qt.AlignCenter)

        if self.variant == 'badge':
            # badge 的样式选择器是 `QLabel#microBadge`（和改造前一个字都不差），
            # 所以对象名必须给上，否则样式不命中、标签会退回默认外观
            if not self.objectName():
                self.setObjectName('microBadge')

            self.setFixedHeight(BADGE_HEIGHT)
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setFixedHeight(PILL_HEIGHT)
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self.applyStyle()

    # ------------------------------------------------------------------ 接口
    def setTone(self, tone: str):
        tone = tone or 'default'

        if tone != self.tone:
            self.tone = tone
            self.applyStyle()

    def setAccent(self, accent: str):
        accent = accent or ''

        if accent != self.accent:
            self.accent = accent
            self.applyStyle()

    def applyStyle(self):
        """按 variant 重拼样式表（改造前两个类各有一份，现在合成一份）"""
        bg, fg, border = chipStyle(self.tone)

        if self.variant == 'badge':
            self.setStyleSheet(
                f"QLabel#microBadge {{"
                f" color: {fg};"
                f" border: 1px solid {withAlpha(fg, 0x66)};"
                f" background: {withAlpha(fg, 0x12)};"
                f" padding: 0 6px;"
                f" {mono(9)} }}")
            return

        if self.tone == 'premade' and self.accent:
            # 动态色：底色 18% + 加粗，和改造前一致
            self.setStyleSheet(
                f"Chip {{"
                f"  background-color: {withAlpha(self.accent, 0x2E)};"
                f"  color: {self.accent};"
                f"  border-radius: {PILL_RADIUS}px;"
                f"  padding: 0 6px;"
                f"  {font(10, True)}"
                f"}}"
            )
            return

        self.setStyleSheet(
            f"Chip {{"
            f"  background-color: {bg};"
            f"  color: {fg};"
            f"  border-radius: {PILL_RADIUS}px;"
            f"  padding: 0 6px;"
            f"  {font(10)}"
            f"}}"
        )

    # ------------------------------------------------------------------ 事件
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


#: 兼容改造前的名字（`patch_news` 里叫 `applyTone`）
Chip.applyTone = Chip.setTone
