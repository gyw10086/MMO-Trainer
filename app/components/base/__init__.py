# coding:utf-8
"""基础组件层（B3）

这一层只放**被多处复用的绘制/样式实现**，不放具体业务组件：

    paint.py  —— 圆角裁剪、条形轨道这类"画法"
    style.py  —— tone -> 颜色的唯一映射表
    chip.py   —— 标签（pill / badge 两种形态，一套 tone 表）
    avatar.py —— 头像（圆形裁剪 + 描边 + 等级角标，一套绘制序列）

为什么要有这一层：改造前同一件事有 3~4 份写法（9 处 `setClipPath`、
3 套轨道绘制、2 套标签样式、6 套头像绘制），改一处颜色要挨个文件翻。
合并的顺序是**先把重复的代码收成一份，再把重复的控件收成一份** ——
前者不动外观，可以逐像素验证；后者才可能改行为。
"""
from app.components.base.avatar import (RING_EDGE, RING_INSIDE, SCALE_EXPAND,
                                        SCALE_FIT, Avatar, AvatarButton, Badge,
                                        ink)
from app.components.base.paint import barTrack, roundPath, roundPixmap
from app.components.base.style import CHIP_TONE_KEYS, chipStyle

__all__ = [
    'barTrack', 'roundPath', 'roundPixmap', 'chipStyle', 'CHIP_TONE_KEYS',
    'Avatar', 'AvatarButton', 'Badge', 'ink',
    'RING_INSIDE', 'RING_EDGE', 'SCALE_EXPAND', 'SCALE_FIT',
]
