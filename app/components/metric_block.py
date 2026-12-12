"""玩家卡浮层里的「近 20 场核心数据」块

为什么单独成一个组件：这块既要按设置开关增减格子，又要跟主题一起换色，
塞进 `game_info_interface` 里会变成第二个 600 行的类。它本身没有状态，
给一份 `metricSummary()` 的返回值就能画。
"""

from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from app.common.config import cfg
from app.common.design_tokens import color, font

#: 指标定义：键 / 标签 / 口径说明 / 色调
#:
#: 顺序就是格子顺序 —— 用户第一眼看的是「这个人打得好不好」（评分、胜率），
#: 再往下才是怎么打出来的（补刀 / 视野 / 伤转 / 参团）。
METRICS = (
    ('score', '评分', '近 20 场四维评分平均（补刀 / 伤害 / 视野 / 生存），'
                      '本地自算，不是官方评价', 'gold'),
    ('winRate', '胜率', '近 20 场胜率', 'text'),
    ('farm', '补刀 / 分', '每分钟补刀，跨长短对局可直接比', 'text'),
    ('vision', '视野 / 分', '每分钟视野分；大乱斗不计', 'text'),
    ('damageGold', '伤转比', '造成的英雄伤害 ÷ 获得的经济', 'text'),
    ('killParticipation', '参团率', '（击杀 + 助攻）÷ 队伍总击杀', 'text'),
    ('damageShare', '伤害占比', '本队英雄伤害占比', 'text'),
    ('takenShare', '承伤占比', '本队承受伤害占比', 'text'),
    ('goldShare', '经济占比', '本队经济占比', 'text'),
)

COLUMNS = 4


def formatMetric(key: str, value) -> str:
    """把 metricSummary 的原始值变成格子里那行字"""
    value = float(value or 0)

    if key in ('score', 'farm', 'vision', 'damageGold'):
        return f'{value:.1f}'

    return f'{value * 100:.0f}%'


def visibleMetrics() -> tuple:
    """按设置开关筛出要显示的指标

    「团队三项」是一个开关管三项：用户想的是「我要不要看团队占比」，
    不是「伤害占比要、承伤占比不要」。
    """
    keys = {'score', 'winRate', 'farm', 'vision', 'damageGold',
            'killParticipation'}

    if cfg.get(cfg.showShareTag):
        keys.update({'damageShare', 'takenShare'})

    if cfg.get(cfg.showGoldShareTag):
        keys.add('goldShare')

    return tuple(item for item in METRICS if item[0] in keys)


class MetricBlock(QFrame):
    """2 行 × 4 列的数据块（行数随开关增减）"""

    def __init__(self, metrics: dict, parent=None):
        super().__init__(parent)

        self.metrics = metrics or {}

        self.setObjectName('metricBlock')
        self.__initLayout()
        self.__applyStyle()

        from app.common import theme

        theme.register(self)

    def __initLayout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 11)
        layout.setSpacing(7)

        items = visibleMetrics()

        if not items:
            return

        head = QHBoxLayout()
        head.setSpacing(6)

        games = self.metrics.get('games') or 0

        title = QLabel(f'近 {games} 场' if games else '近 20 场', self)
        hint = QLabel('核心数据', self)

        head.addWidget(title)
        head.addWidget(hint)
        head.addStretch(1)
        layout.addLayout(head)

        self.titles = (title, hint)

        rows = (len(items) + COLUMNS - 1) // COLUMNS

        for index in range(rows):
            row = QHBoxLayout()
            row.setSpacing(0)

            chunk = items[index * COLUMNS:(index + 1) * COLUMNS]

            for key, label, tip, tone in chunk:
                cell = QVBoxLayout()
                cell.setSpacing(1)

                value = QLabel(formatMetric(key, self.metrics.get(key)), self)
                value.setToolTip(tip)

                caption = QLabel(label, self)
                caption.setToolTip(tip)

                cell.addWidget(value)
                cell.addWidget(caption)
                row.addLayout(cell, 1)

                self.numbers = getattr(self, 'numbers', [])
                self.numbers.append((value, tone))
                self.captions = getattr(self, 'captions', [])
                self.captions.append(caption)

            layout.addLayout(row)

    def __applyStyle(self):
        self.setStyleSheet(
            f"QFrame#metricBlock {{ background: {color('chipBg')};"
            f" border: none; border-radius: 10px; }}")

        for label in getattr(self, 'titles', ()):
            label.setStyleSheet(
                f"QLabel {{ {font(10)} color: {color('textSub')}; }}")

        for caption in getattr(self, 'captions', []):
            caption.setStyleSheet(
                f"QLabel {{ {font(10)} color: {color('textSub')}; }}")

        for value, tone in getattr(self, 'numbers', []):
            value.setStyleSheet(
                f"QLabel {{ {font(14, True)} color: {color(tone)}; }}")

    def applyTheme(self):
        """切主题时由 `theme.applyTheme()` 统一回调"""
        self.__applyStyle()
