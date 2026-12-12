# coding:utf-8
"""QSS 令牌占位符解析

B1b 已经把 18 份「一主题一份」的旧 qss（当时按 `dark` / `light` 两个子目录各存一份）
合成平铺的单份 `app/resource/qss/x.qss`，文件里的颜色 / 圆角写成 `@token@` 占位符，
深浅两套取值由 `design_tokens` 提供。这个模块就是那层解析器，调用方只有两个：
`skin.finish()`（走 `StyleSheetBase.content()` 的页面 qss）和
`skin.componentsQss()`（组件 qss）。

占位符四种族（与 `design/mockups/tokens.css` 的变量名一一对应）::

    @bg-card@        -> 语义色（design_tokens 的 camelCase 键）
    @r-lg@           -> 圆角（design_tokens.RADIUS，B0 阶段全 0）
    @s4@             -> 间距（design_tokens.SPACE）
    @dur-base@       -> 动效时长（design_tokens.DUR，输出毫秒字符串）
    @ease-outcubic@  -> 缓动曲线（design_tokens.EASE，输出 CSS 字符串）

设计上的两条硬规矩：

1. **未定义的占位符原样保留**，不静默替换成空串。这样 B1 迁移 qss 时写错一个
   键名，界面上会直接看到 `@bg-crad@` 这种字面量，而不是变成透明/黑色难查。
   同时 `unknown_tokens()` 让测试能在提交前把它们抓出来。
2. **不做圆角量化**。`@r-lg@` 只负责吐出 `12px`；要不要把它吸到令牌档位、或者
   清零（legacy 模式），是 `skin` 的事。顺序必须是「先 resolve 再 quantize」，
   否则 legacy 模式下 `@r-lg@` 会被二次改写。

B1b 阶段的实测：18 个文件共 190 条带色声明、25 条圆角声明，全部落在上表的键里，
`unknown_tokens()` 在深浅两套主题下都是空集。
"""
import re

from app.common.design_tokens import (DARK, DUR, EASE, LIGHT, RADIUS, SPACE,
                                      palette)
from app.common.qfluentwidgets import Theme, qconfig

#: 占位符语法：`@` 包住「字母开头的 kebab-case」
TOKEN_PATTERN = r'@([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)@'
_TOKEN = re.compile(TOKEN_PATTERN)


def _camel(name: str) -> str:
    """`bg-card` -> `bgCard`（与 design_tokens 的命名保持一致）"""
    head, *rest = name.split('-')

    return head + ''.join(part[:1].upper() + part[1:] for part in rest)


def _paletteFor(theme=None) -> dict:
    """按指定主题取调色板；不传则用运行时主题

    不能直接用 `design_tokens.palette()`：解析浅色 qss 时运行时主题可能是深色，
    那样会把浅色文件解析成深色值。
    """
    if theme is None:
        return palette()

    if theme == Theme.AUTO:
        theme = qconfig.theme

    return DARK if theme == Theme.DARK else LIGHT


def _resolveOne(name: str, colors: dict):
    """单个占位符 -> 替换文本；返回 None 表示不认识（调用方保留原文）"""
    if name.startswith('r-'):
        key = name[2:]
        if key not in RADIUS:
            return None

        return f'{RADIUS[key]}px'

    if name.startswith('dur-'):
        key = _camel(name[4:])
        if key not in DUR:
            return None

        return f'{DUR[key]}ms'

    if name.startswith('ease-'):
        # `@ease-outcubic@` 对 EASE['outCubic']：占位符全小写，键是驼峰，
        # 所以建索引时统一转小写比对
        return _EASE_BY_NAME.get(name[5:].lower())

    # 间距：`s1`..`s6`（单个字母 s + 数字；`side-blue` 不会被误判）
    if re.fullmatch(r's\d', name):
        if name not in SPACE:
            return None

        return f'{SPACE[name]}px'

    key = _camel(name)
    value = colors.get(key)

    return None if value is None else str(value)


#: 缓动名小写索引（`outcubic` -> EASE['outCubic']）
_EASE_BY_NAME = {name.lower(): value for name, value in EASE.items()}


def is_tokenized(text: str) -> bool:
    """含 `@...@` 即视为已 token 化（skin 用它决定要不要 resolve）"""
    return bool(text and _TOKEN.search(text))


def resolve(text: str, theme=None) -> str:
    """把占位符换成当前（或指定）主题的值；不认识的**原样保留**"""
    if not text or '@' not in text:
        return text

    colors = _paletteFor(theme)

    def replace(match):
        value = _resolveOne(match.group(1), colors)

        return match.group(0) if value is None else value

    return _TOKEN.sub(replace, text)


def unknown_tokens(text: str, theme=None) -> set:
    """返回所有解析不了的占位符名（测试用，必须为空集）"""
    if not text:
        return set()

    colors = _paletteFor(theme)

    return {m.group(1) for m in _TOKEN.finditer(text)
            if _resolveOne(m.group(1), colors) is None}


def placeholder_names(text: str) -> set:
    """文本里出现过的所有占位符名（不判对错，用于迁移清单）"""
    return {m.group(1) for m in _TOKEN.finditer(text or '')}
