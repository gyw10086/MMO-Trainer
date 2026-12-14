# coding:utf-8
"""公告中心（点左下角「公告」打开）

以前公告只有两种状态：启动时弹一个模态框，或者什么也没有。前者打断人
（尤其连上客户端正在选人的时候），后者等于这个入口没被用起来。

现在这个入口承担两件事：

* **有新公告** —— 仓库里放了 `document/notice.md` 才显示（目前没有放）
* **有新版本** —— GitHub 上发了新版，这里直接给「查看更新」

它由导航上那颗小红点驱动（`app.common.notice_state` 算「该不该亮」），
点开即视为已读。
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QTextBrowser, QVBoxLayout)

from app.common.config import VERSION
from app.common.design_tokens import color, font, mono
from app.common.qfluentwidgets import PushButton
from app.view.dialogs.base import ModalShell

#: markdown 里的标题在 560px 弹窗里会按 h2/h3 放大到 20px 以上，
#: 比标题栏还大 —— 这里把 `#` 标题压成一行加粗，正文统一 10pt。
def _flattenMarkdown(text: str) -> str:
    lines = []

    for line in (text or '').splitlines():
        stripped = line.strip()

        if stripped.startswith('#'):
            lines.append(f"**{stripped.lstrip('#').strip()}**")
        else:
            lines.append(line)

    return '\n'.join(lines)


def _markdownView(parent=None) -> QTextBrowser:
    """只读 markdown 视图

    用 QTextBrowser 而不是库里的 TextEdit：后者自带一圈输入框底色，
    嵌在弹窗里会多出一个"框"；这里要的是纯文字块。
    """
    view = QTextBrowser(parent)
    view.setObjectName('noticeMd')
    view.setOpenExternalLinks(True)
    view.setFrameShape(QFrame.NoFrame)
    view.setMinimumHeight(120)
    view.setStyleSheet(
        f"QTextBrowser#noticeMd {{ background: transparent; border: none;"
        f" color: {color('textSub')}; }}")

    body = QFont(QApplication.font())
    body.setPointSize(10)
    view.document().setDefaultFont(body)

    return view


class NoticeCenterDialog(ModalShell):
    """公告 + 更新，一次说清

    `updateInfo` 为空时只显示公告；两个都为空就显示一句「暂时没有新内容」，
    不让用户对着一个空弹窗猜。
    """

    updateRequested = pyqtSignal(dict)

    def __init__(self, notice: str = '', updateInfo: dict = None,
                 parent=None):
        # 不能用 self.tr()：那会在 super().__init__ 之前碰 C++ 对象
        super().__init__('公告', '', width=560,
                         height=520 if updateInfo else 330, parent=parent)

        self.__notice = notice or ''
        self.__info = dict(updateInfo or {})

        if self.__info:
            self.__buildUpdate()

        self.__buildNotice()
        self.footNote('点开即视为已读；之后有新公告或新版本会再亮')

    # ---- 版本更新 ----
    def __buildUpdate(self):
        info = self.__info
        remote = str(info.get('tag_name') or '').lstrip('vV') or '?'
        body = (info.get('body') or '').strip()

        card = QFrame(self)
        card.setObjectName('noticeUpdate')
        card.setStyleSheet(
            f"QFrame#noticeUpdate {{ background: {color('chipBg')};"
            f" border: none; border-radius: 10px; }}")

        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)

        title = QLabel('发现新版本', card)
        title.setStyleSheet(f"color: {color('text')}; " + font(13, bold=True))
        head.addWidget(title)

        version = QLabel(f'v{VERSION} → v{remote}', card)
        version.setStyleSheet(f"color: {color('brand')}; " + mono(10))
        head.addWidget(version)
        head.addStretch(1)

        button = PushButton('查看更新', card)
        button.setFixedHeight(26)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(self.__onUpdateClicked)
        head.addWidget(button)

        layout.addLayout(head)

        notes = _markdownView(card)
        notes.setFixedHeight(104)

        if body:
            notes.setMarkdown(_flattenMarkdown(body))
        else:
            notes.setPlainText('这个版本没有写更新说明')

        layout.addWidget(notes)
        self.body.addWidget(card)

    def __onUpdateClicked(self):
        self.updateRequested.emit(self.__info)
        self.accept()

    # ---- 公告 ----
    def __buildNotice(self):
        # 没有更新时，弹窗标题本来就是「公告」，再来一个小标题就重了
        if self.__info:
            title = QLabel('公告', self)
            title.setStyleSheet(
                f"color: {color('textSub')}; " + font(11, bold=True))
            self.body.addWidget(title)

        view = _markdownView(self)

        if self.__notice.strip():
            view.setMarkdown(_flattenMarkdown(self.__notice))
        else:
            view.setPlainText('暂时没有新公告')

        self.body.addWidget(view, 1)

    # ---- 给测试与调用方读状态 ----
    def hasUpdate(self) -> bool:
        return bool(self.__info)

    def noticeText(self) -> str:
        return self.__notice
