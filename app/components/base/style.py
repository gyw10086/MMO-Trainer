# coding:utf-8
"""标签配色：tone -> (底色, 字色, 描边)

改造前有两套互不相干的表：

* `player_card.CHIP_TONES` —— 8 个 tone（default / brand / gold / win /
  lose / violet / muted / premade），胶囊形态
* `patch_news._KNOWN_TONES` —— 一组令牌名（red / brand / accent / win /
  gold / neutral / textMuted），描边角标形态

两套里同名 tone 的含义是一样的，但**没有任何一处能同时看到它们**，
所以改配色要翻两个文件；而且 `CHIP_TONES` 里有 4 个键的值是
`'rgba(233, 196, 106, 0.16)'` 这种字面量，被 `color()` 当成"不认识的键"，
直接回退成 `DARK['textPrimary']`（近白）—— **gold / win / lose / violet
四个标签的底色一直是白的**，字色又是金色/绿色，很难看清。
B3 把表收到这里，顺手把这四个改成对应的软色令牌。

`chipStyle` 对两种形态返回同一份三元组，形态差异（描边宽度、字重、
圆角）由 `base/chip.py` 负责，配色只在这里定义一次。
"""
from app.common.design_tokens import color, withAlpha

#: 全部 tone（两套词表合并；`premade` 的颜色由调用方 `setAccent` 动态给）
CHIP_TONE_KEYS = (
    'default', 'brand', 'accent', 'gold', 'win', 'lose', 'red', 'violet',
    'muted', 'neutral', 'textMuted', 'premade',
    'neutralInk', 'accentInk', 'winInk',
)

#: tone -> (底色令牌, 字色令牌)
#: 底色一律用 `*Soft` 系列（12%~16% 的软底），这样深浅两套主题都能直接用；
#: 不用十六进制字面量，避免再出现"color() 不认识 -> 回退成近白"的老问题
_TONES = {
    'default': ('chipBg', 'textSub'),
    # B5-2：**所有 Chip 的正文都是小字**（胶囊 10px / 描边角标 9px），所以字色
    # 一律走墨色档。原来 'brand'/'accent' 浅色 3.59、'win' 3.72，两套主题里
    # 浅色这一边全是"能看见但读不轻"的状态（玩家卡上的 连胜/高胜率/选人 都中招）。
    'brand': ('accentSoft', 'accentInk'),
    'accent': ('accentSoft', 'accentInk'),
    'gold': ('goldSoft', 'gold'),
    'win': ('winSoft', 'winInk'),
    # fg 保持 'red'（阵营红）而不是 'loss'：这是标签不是状态，为了不改变
    # 已有卡片上文字的色相，只修底色
    'lose': ('lossSoft', 'red'),
    'red': ('lossSoft', 'red'),
    # 紫色用 `annoSoft`（BF5AF2 的 14%）：原来那个 rgba(150,120,255,.16)
    # 在 B1 之后已经不属于任何调色板，靠 `anno` 才有一致的紫
    'violet': ('annoSoft', 'accent'),
    'muted': ('chipBg', 'textMuted'),
    'neutral': ('neutralSoft', 'neutral'),
    'textMuted': ('chipBg', 'textMuted'),
    # 小字档（B5-1）：角标正文都是 9px，按 B4c 的规则走墨色 ——
    # `neutral` 深 3.65 / 浅 2.84、`accent` 浅 3.59、`win` 浅 3.72，四个都不达标。
    # 设计稿 `.tag.cat { color: var(--text-secondary) }` 正好就是这里 neutralInk 的底色。
    # 这三个键现在和 'neutral'/'accent'/'win' 同义（上面已经把原键的字色也改成
    # 墨色了），保留是为了 B5-1 已经这么写的调用点；B8 收口时合并掉。
    'neutralInk': ('neutralSoft', 'textSub'),
    'accentInk': ('accentSoft', 'accentInk'),
    'winInk': ('winSoft', 'winInk'),
    'premade': ('chipBg', 'textSub'),
}


#: 兼容旧名字：改造前这份表叫 `player_card.CHIP_TONES`，值是 (底色, 字色) 令牌名
CHIP_TONES = {key: value for key, value in _TONES.items()}


def chipStyle(tone: str) -> tuple:
    """tone -> (bg, fg, border)

    * `bg` / `fg` 是具体色值（`#RRGGBB` 或 `#AARRGGBB`）
    * `border` 是 40% 的同色描边，胶囊形态不用它（拿去做 badge 的 1px 边框）

    未收录的 tone 退回 `default`，不抛异常 —— 调用方多半是按数据里的
    字符串取的，宁可显示成中性也不能让整张卡画不出来。
    """
    key = tone if tone in _TONES else 'default'
    bgKey, fgKey = _TONES[key]

    bg = color(bgKey)
    fg = color(fgKey)

    return bg, fg, withAlpha(fg, 0x66)
