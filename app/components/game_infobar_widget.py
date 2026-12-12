from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QFrame, QSpacerItem, QSizePolicy)
from PyQt5.QtGui import QPixmap, QColor

from app.common.qfluentwidgets import isDarkTheme, qconfig
from app.common.signals import signalBus
from app.common.config import cfg
from app.components.base.avatar import (GAME_GOLD, RING_EDGE, SCALE_FIT, Avatar,
                                        Badge, iconFont)
from app.components.champion_icon_widget import RoundedLabel
from app.components.color_label import ColorLabel, DeathsLabel
from app.components.animation_frame import CardWidget, ColorAnimationFrame
from app.lol.positions import positionLabel

#: 等级角标的字体。原来是 `RoundLevel` 上的一条 QSS
#: `font: bold 11px 'Segoe UI'` —— QSS 的 `11px` 是像素，所以用 setPixelSize。
LEVEL_FONT = iconFont('Segoe UI', 11)


class RoundIconWithLevel(Avatar):
    """58px 英雄头像 + 22px 等级角标

    改造前是两个 widget 拼出来的：`RoundIcon(58)` + 一个 22px 的 `RoundLevel`
    子控件 `move(42, 36)`。角标不是压在头像圆的边角上，而是**比头像宽出 6px**、
    顶到容器右下角 —— 所以控件尺寸是 64x58 而不是正方形。
    那个 64 宽被 `game_infobar_widget` 的布局依赖着（一行里要跟 KDA 对齐），
    不能改成正圆尺寸。

    B3b 起角标走 `Avatar` 的 `badge` 配置：`RoundLevel` 那份 paintEvent
    （一套深浅分支 + 一行 QSS 字体）并到了 `base/avatar.py` 的 `paintBadge`。
    """

    ICON = 58
    BADGE_SIZE = 22
    #: 角标比头像宽出来的量
    OVERHANG = 6

    def __init__(self, icon, level, parent=None):
        super().__init__(self.ICON, icon,
                         overscaled=6,
                         scaling=SCALE_FIT,
                         fill=None,
                         ring=GAME_GOLD,
                         ringWidth=4,
                         ringAt=RING_EDGE,
                         ringClip=True,
                         badge=self.badgeFor(level),
                         parent=parent)

        self.level = level
        self.setFixedSize(self.ICON + self.OVERHANG, self.ICON)

    @staticmethod
    def badgeFor(level) -> Badge:
        """右下角等级角标

        配色是**英雄联盟客户端**那套（深色下墨蓝底 + 米灰字、浅色下近白底 +
        近黑字），不对应任何界面令牌，所以留字面量。用无参可调用是为了每次
        绘制时取一次当前主题 —— 原来的 `RoundLevel` 就是在 paintEvent 里
        问 `isDarkTheme()`，切主题不用重建控件。
        """
        size = RoundIconWithLevel.BADGE_SIZE

        return Badge(
            text=str(level),
            size=size,
            x=RoundIconWithLevel.ICON + RoundIconWithLevel.OVERHANG - size,
            y=RoundIconWithLevel.ICON - size,
            fill=lambda: QColor(1, 10, 19) if isDarkTheme() else QColor(249, 249, 249),
            ring=GAME_GOLD,
            ringWidth=1,
            textColor=lambda: QColor(153, 148, 135) if isDarkTheme() else QColor(1, 10, 19),
            font=LEVEL_FONT,
            # 原实现文字框是 QRect(0, -1, 22, 22)，比角标圆上移 1px
            textOffset=(0, -1))


class ResultModeSpell(QFrame):
    def __init__(self, remake, win, mode, spell1, spell2, rune, parent=None):
        super().__init__(parent)

        self.vBoxLayout = QVBoxLayout(self)
        self.spellsLayout = QHBoxLayout()
        self.resultLabel = ColorLabel()

        if remake:
            self.resultLabel.setText(self.tr("重开"))
            self.resultLabel.setType('remake')

        elif win:
            self.resultLabel = ColorLabel(self.tr("胜"), 'win')
        else:
            self.resultLabel = ColorLabel(self.tr("负"), 'lose')

        self.modeLabel = QLabel(mode)
        self.modeLabel.setStyleSheet("QLabel {font: 12px;}")

        self.spell1 = RoundedLabel(spell1, 0, 2)
        self.spell2 = RoundedLabel(spell2, 0, 2)
        self.spell1.setFixedSize(22, 22)
        self.spell2.setFixedSize(22, 22)

        self.rune = RoundedLabel(rune, 0, 0)
        self.rune.setFixedSize(24, 24)

        self.__initLayout()
        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        # self.setStyleSheet("ResultModeSpell {border: 1px solid black;}")

    def __initLayout(self):
        self.setMinimumWidth(100)

        self.spellsLayout.setSpacing(0)
        self.spellsLayout.addWidget(self.spell1)
        self.spellsLayout.addWidget(self.spell2)
        self.spellsLayout.addSpacing(5)
        self.spellsLayout.addWidget(self.rune)
        self.spellsLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum)
        )

        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.addWidget(self.resultLabel)
        self.vBoxLayout.addWidget(self.modeLabel)
        self.vBoxLayout.addSpacing(5)
        self.vBoxLayout.addLayout(self.spellsLayout)


class ItemsKdaCsGold(QFrame):
    def __init__(self, items, kills, deaths, assists, cs, gold, parent=None):
        super().__init__(parent)
        self.setFixedSize(550, 67)

        self.vBoxLayout = QHBoxLayout(self)
        self.itemsLayout = QHBoxLayout()

        self.kills = QLabel(f"{kills}")
        self.slash1 = QLabel("/")
        self.deaths = DeathsLabel(f"{deaths}")
        self.slash2 = QLabel("/")
        self.assists = QLabel(f"{assists}")

        self.csLabel = QLabel(f"{cs}")
        self.goldLabel = QLabel(format(gold, ","))

        self.kills.setAlignment(Qt.AlignCenter)
        self.kills.setContentsMargins(0, 0, 0, 2)
        self.kills.setFixedWidth(23)
        self.kills.setObjectName("kills")
        self.slash1.setAlignment(Qt.AlignCenter)
        self.slash1.setContentsMargins(0, 0, 0, 2)
        self.slash1.setFixedWidth(9)
        self.slash1.setObjectName("slash1")
        self.deaths.setAlignment(Qt.AlignCenter)
        self.deaths.setContentsMargins(0, 0, 0, 2)
        self.deaths.setFixedWidth(23)
        self.deaths.setObjectName("deaths")
        self.slash2.setAlignment(Qt.AlignCenter)
        self.slash2.setContentsMargins(0, 0, 0, 2)
        self.slash2.setFixedWidth(9)
        self.slash2.setObjectName("slash2")
        self.assists.setAlignment(Qt.AlignCenter)
        self.assists.setContentsMargins(0, 0, 0, 2)
        self.assists.setFixedWidth(23)
        self.assists.setObjectName("assists")

        # self.kills.setStyleSheet("border: 1px solid black;")
        # self.slash1.setStyleSheet("border: 1px solid black;")
        # self.deaths.setStyleSheet("border: 1px solid black;")
        # self.slash2.setStyleSheet("border: 1px solid black;")
        # self.assists.setStyleSheet("border: 1px solid black;")

        self.csLabel.setAlignment(Qt.AlignCenter)
        self.csLabel.setContentsMargins(0, 0, 0, 2)
        self.goldLabel.setAlignment(Qt.AlignCenter)
        self.goldLabel.setContentsMargins(0, 0, 0, 2)
        self.goldLabel.setFixedWidth(55)

        self.csIcon = RoundedLabel(borderWidth=0, radius=0)
        color = "white" if isDarkTheme() else "black"
        self.csIcon.setPicture(f"app/resource/images/Minions_{color}.png")
        self.csIcon.setFixedSize(16, 16)
        self.csIcon.setAlignment(Qt.AlignCenter)

        self.goldIcon = RoundedLabel(borderWidth=0, radius=0)
        self.goldIcon.setPicture(f"app/resource/images/Gold_{color}.png")
        self.goldIcon.setFixedSize(16, 16)
        self.goldIcon.setAlignment(Qt.AlignCenter)

        # self.csLabel.setStyleSheet("QLabel {border: 1px solid black;}")
        # self.goldLabel.setStyleSheet("QLabel {border: 1px solid black;}")

        self.__initLayout(items)
        #  self.setStyleSheet("ItemsKdaCsGold {border: 1px solid black;}")
        # 补刀 / 金币图标分深浅两套图片。等 qss 换完再换图：themeChanged 是
        # 即时信号，那一刻主题还没落定，切过去会拿到上一套的图
        qconfig.themeChangedFinished.connect(self.__updateIconColor)

    def __initLayout(self, items):
        self.itemsLayout.setSpacing(0)

        for item in items:
            image = RoundedLabel(item, 1)
            image.setFixedSize(34, 34)

            self.itemsLayout.addWidget(image)

        self.csLabel.setFixedWidth(40)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 0)
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.addWidget(self.kills)
        self.vBoxLayout.addSpacing(-11)
        self.vBoxLayout.addWidget(self.slash1)
        self.vBoxLayout.addSpacing(-11)
        self.vBoxLayout.addWidget(self.deaths)
        self.vBoxLayout.addSpacing(-11)
        self.vBoxLayout.addWidget(self.slash2)
        self.vBoxLayout.addSpacing(-11)
        self.vBoxLayout.addWidget(self.assists)
        self.vBoxLayout.addSpacing(5)
        self.vBoxLayout.addWidget(self.csLabel)
        self.vBoxLayout.addSpacing(-6)
        self.vBoxLayout.addWidget(self.csIcon)
        self.vBoxLayout.addSpacing(15)
        self.vBoxLayout.addLayout(self.itemsLayout)
        self.vBoxLayout.addSpacing(5)
        self.vBoxLayout.addWidget(self.goldLabel)
        self.vBoxLayout.addSpacing(-3)
        self.vBoxLayout.addWidget(self.goldIcon)

    def __updateIconColor(self, *_):
        # 信号不带参数，主题从运行时状态取（AUTO 已经被解析过了）
        color = "white" if isDarkTheme() else "black"
        self.csIcon.setPicture(f"app/resource/images/Minions_{color}.png")
        self.goldIcon.setPicture(f"app/resource/images/Gold_{color}.png")


class MapTime(QFrame):
    def __init__(self, map, position, time, duration, parent=None):
        super().__init__(parent)
        self.vBoxLayout = QVBoxLayout(self)

        # 分路现在是标准值（TOP/JUNGLE/…），翻成两字更好读；空值就不拼这一段
        lane = positionLabel(position)
        self.mapLabel = QLabel(f'{map} - {lane}' if lane else f'{map}')
        self.timeLabel = QLabel(f"{duration} · {time}")

        self.__initLayout()

        # self.setStyleSheet("MapTime {border: 1px solid black}")

    def __initLayout(self):
        self.vBoxLayout.setContentsMargins(0, 5, 0, 0)
        self.mapLabel.setStyleSheet("QLabel {font: 12px;}")
        self.timeLabel.setStyleSheet("QLabel {font: 12px;}")

        self.vBoxLayout.addWidget(self.mapLabel)
        self.vBoxLayout.addWidget(self.timeLabel)
        self.vBoxLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Minimum, QSizePolicy.Expanding)
        )


class GameInfoBar(ColorAnimationFrame):
    def __init__(self, game: dict = None, parent: QWidget = None):
        if game['remake']:
            type = 'remake'
        elif game['win']:
            type = 'win'
        else:
            type = 'lose'

        self.gameId = game['gameId']

        super().__init__(type=type, parent=parent)
        self.hBoxLayout = QHBoxLayout(self)

        self.setProperty('pressed', False)

        self.__initWidget(game)
        self.__initLayout()

        self.clicked.connect(
            lambda: signalBus.careerGameBarClicked.emit(str(self.gameId)))

    def __initWidget(self, game):
        self.championIcon = RoundIconWithLevel(
            game["championIcon"], game["champLevel"])
        self.resultModeSpells = ResultModeSpell(
            game["remake"],
            game["win"],
            game["name"],
            game["spell1Icon"],
            game["spell2Icon"],
            game["runeIcon"],
        )
        self.itemsKdaCsGold = ItemsKdaCsGold(
            game["itemIcons"],
            game["kills"],
            game["deaths"],
            game["assists"],
            game["cs"],
            game["gold"],
        )
        self.mapTime = MapTime(
            game["map"], game['position'], game["time"], game["duration"])

    def __initLayout(self):
        self.hBoxLayout.setContentsMargins(11, 8, 11, 8)
        self.hBoxLayout.addWidget(self.championIcon)
        self.hBoxLayout.addSpacing(5)
        self.hBoxLayout.addWidget(self.resultModeSpells)
        self.hBoxLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum)
        )
        self.hBoxLayout.addWidget(self.itemsKdaCsGold)
        self.hBoxLayout.addSpacerItem(
            QSpacerItem(1, 1, QSizePolicy.Expanding, QSizePolicy.Minimum)
        )
        self.hBoxLayout.addSpacing(15)
        self.hBoxLayout.addWidget(self.mapTime)
