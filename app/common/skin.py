# coding:utf-8
"""全局皮肤收尾

qfluentwidgets 内部控件（按钮 / 下拉 / 输入框 / 浮层 / 提示条）的样式写死在
Qt 资源 `:/qfluentwidgets/qss/{theme}/*.qss` 里，项目改不到文件，控件级
`setStyleSheet` 又会把库样式整段顶掉。唯一干净的拦截点是 `StyleSheetBase.content()`
—— 库和本项目的 qss 都要经过它，一处后处理即全局生效。

这里做三件事：
1. 圆角归零（`50%` 的圆形指示点除外，那是几何不是风格）
2. 残留的 Fluent 蓝（#0078D4 一族）换成当前主题色
3. `QScrollArea` 的 transparent 换成本页底色（见 `solid`）

不做：颜色体系、间距、字号 —— 那些在 design_tokens 与各页 qss 里管。
"""
import os
import re

from app.common import qss_tokens
from app.common.design_tokens import RADIUS_SCALE, color
from app.common.qfluentwidgets import Theme, qconfig
from qfluentwidgets.common import style_sheet as _style_sheet

# 只处理 px 值；`border-radius: 50%` 留给圆形指示点
_RADIUS_PX = re.compile(r'border-radius\s*:\s*([0-9.]+)px')

# Fluent 默认蓝及其深浅变体。库里有少量写死的值不会跟着 setThemeColor 变
_FLUENT_BLUE = re.compile(
    r'#(?:0078[dD]4|005[fF][bB]8|0067[cC]1|0[fF]6[bB][cC]4|2[bB]88[dD]4|106[eE][bB][eE]|1[aA]86[cC]0)'
)

# QScrollArea 的整条规则（选择器 + 花括号块）
_SCROLL_AREA = re.compile(r'QScrollArea[^{}]*\{[^}]*\}')

_installed = False


def square(qss: str) -> str:
    """把 qss 里的 px 圆角清零，其余原样返回"""
    return _RADIUS_PX.sub(
        lambda m: 'border-radius: 0px' if float(m.group(1)) else m.group(0), qss)


#: 圆角吸附梯（与 design_tokens.RADIUS_SCALE 同源）
_RADIUS_STEPS = tuple(RADIUS_SCALE)

#: 双模式开关：`legacy`（默认，行为与改造前完全一致）/ `token`（吸附到 6 档）
RADIUS_MODE_ENV = 'MMOT_RADIUS'


def radiusMode() -> str:
    """当前圆角模式。

    B1 起默认 `token`（吸附到 6 档令牌）；`MMOT_RADIUS=legacy` 可退回改造前的
    全方角，用于二分定位与回滚演练。
    两种模式**互斥单分支**，绝不允许同时跑（同时跑 = 圆角写 12 又被清 0，
    现场看起来就像「代码没生效」，架构文档 R2）。
    """
    mode = (os.environ.get(RADIUS_MODE_ENV) or 'token').strip().lower()

    return 'legacy' if mode == 'legacy' else 'token'


def _snapRadius(px: float) -> int:
    """单个圆角值吸附规则（照架构文档 2.3 的映射表）：

    | 输入            | 输出 |
    |-----------------|------|
    | 0, 2            | 0    |
    | 3, 4            | 4    |
    | 5, 6, 7         | 6    |
    | 8, 9, 10, 11    | 8    |
    | 12, 14          | 12   |
    | >= 16           | 16   |
    | 50% / 999px     | 原样 |
    """
    value = float(px)

    if value >= 999:              # 胶囊 / 圆形：这是几何，不是风格
        return int(round(value))

    # 按架构文档 2.3 给的映射表**逐区间**判定，而不是取最近档：
    # 表里 5 -> 6、14 -> 12，这两处都不是「四舍五入到最近档」能同时满足的
    if value < 3:
        return 0

    if value <= 4:
        return 4

    if value <= 7:
        return 6

    if value <= 11:
        return 8

    if value <= 14:
        return 12

    return _RADIUS_STEPS[-1]


def quantizeRadius(qss: str) -> str:
    """把任意 px 圆角吸附到令牌 6 档（幂等）

    只处理 `Npx`；`50%` 这种百分数不动（`_RADIUS_PX` 匹配不到）。
    幂等性：吸附后的值一定落在 {0,4,6,8,12,16,999} 里，再吸一次结果不变 ——
    所以「resolve 出 12px 之后再 quantize」不会二次漂移。
    """
    def replace(match):
        return f'border-radius: {_snapRadius(float(match.group(1)))}px'

    return _RADIUS_PX.sub(replace, qss)


def recolor(qss: str) -> str:
    """把残留的 Fluent 蓝替换成品牌色

    B0 起替代色改从 `design_tokens` 取（不再读运行时可变的 `themeColor()`）。
    注意：现在取的是 `brand`，它的值**恰好等于** `main.py` 里 `setThemeColor('#E3B23C')`
    的那个值，所以本批像素不变；B1 把 brand 并进 accent 之后这里自动跟着变蓝，
    不用再改本文件。
    """
    replace = color('brand')

    return _FLUENT_BLUE.sub(replace, qss)


def solid(qss: str) -> str:
    """把 QScrollArea 的 transparent 换成本页底色

    战绩查询 / 其他功能 / 设置三页的 qss 都写着 `QScrollArea{transparent}`，
    指望父容器（stackedWidget 的 #0A0B0D）透上来。但主窗口开了 Mica，
    窗口本身是半透明的：viewport 有 `SeraphineInterface` 钉住的底色没事，
    **viewport 以外的边距区**（这几页都设了 viewportMargins）一透就直接
    露出模糊壁纸 —— 实测 #080808，卡片再叠 5% 白变成 #151515，
    而且跟着壁纸变色，看起来就是「软件底色不对」。
    这里把外层也刷成 bg0，Mica 只在窗口圆角边缘还有一点。
    """
    background = color('bg0')

    def replace(match):
        return re.sub(r'background(-color)?\s*:\s*transparent',
                      f'background-color: {background}', match.group(0))

    return _SCROLL_AREA.sub(replace, qss)


def finish(qss: str, theme=None) -> str:
    """qss 收尾管线：令牌替换 -> 圆角闸门 -> 底色补全 -> Fluent 蓝换品牌色

    顺序是硬性的，不能换：

    1. **令牌替换必须最先**（`@r-lg@` -> `12px`）。放到 quantize 之后，
       legacy 模式下 `@r-lg@` 会先被清成 `0px`，闸门形同虚设。
    2. 圆角闸门按 `MMOT_RADIUS` 二选一（互斥单分支）：
       legacy -> `square()`（行为与改造前逐字节一致）
       token  -> `quantizeRadius()`
    3. `solid()` / `recolor()` 只认具体的 `#RRGGBB`，必须拿到已经 resolve 的文本。

    `theme` 不传就用运行时主题；浅色 qss 要按浅色调色板解析，
    否则运行时是深色时会把浅色文件解析成深色值。
    """
    if not qss:
        return qss

    resolved = qss_tokens.resolve(qss, theme)

    if radiusMode() == 'token':
        return recolor(solid(quantizeRadius(resolved)))

    return recolor(solid(square(resolved)))


def qssPathCandidates(name: str, theme=None):
    """单份优先、双份回退的查找顺序

    B1 起 qss 会逐个从 `qss/{theme}/x.qss` 迁到 `qss/x.qss`（token 化）。
    先找单份，找到就用；找不到再回退旧的双份 —— 这就是「逐文件迁移的开关」，
    迁一个文件只影响它自己，没有大爆炸。
    """
    return (f'app/resource/qss/{name}.qss',
            f'app/resource/qss/{_themeName(theme)}/{name}.qss')


def qssFileFor(name: str, theme=None) -> str:
    """实际要读的那一个路径（给 `StyleSheet.path` 与自检断言用）

    都找不到时返回**回退路径**而不是空串：报错信息里要能看见「本来该在哪」。
    注意 `getStyleSheetFromFile()` 对不存在的文件是静默返回空串（QFile 打开失败、
    `readAll()` 给 b''），不带任何异常和日志 —— 所以路径必须由这里统一决定，
    再配一条「18 个成员全部 exists」的断言兜底，否则漏迁一个就是整页裸奔。
    """
    for path in qssPathCandidates(name, theme):
        if os.path.exists(path):
            return path

    return qssPathCandidates(name, theme)[-1]


# 自己那一段的起止标记：组件 qss 会和页面 qss / 弹窗壳 qss 压在同一张样式表上，
# 只能替换标记之后的部分，整段覆盖会把别人的规则一起冲掉
MARKER = '/* ===== seraphine components ===== */'

_app = None
_layered = False


def _themeName(theme=None) -> str:
    """把主题取值换成目录名；AUTO / None 走当前运行时主题"""
    if theme is None or theme == Theme.AUTO:
        theme = qconfig.theme

    return 'dark' if theme == Theme.DARK else 'light'


def componentsQss(theme=None) -> str:
    """组件级 qss 字符串（面板 / 战绩行 / 分页条 / 段位卡）

    只返回字符串，挂到哪儿由调用方决定 —— 见 `applyTo` 与 `applyGlobal`。
    查找顺序：先单份 `qss/components.qss`（B1b 迁移后的位置），再回退
    `qss/{theme}/components.qss`（现状）。

    **这里必须自己 resolve 一遍**：组件 qss 走的是 `applyTo()` ->
    `widget.setStyleSheet()`，根本不经过 `StyleSheetBase.content()`，
    漏了这一步界面上就直接出现 `@bg-card@` 字面量。
    """
    for path in qssPathCandidates('components', theme):
        try:
            with open(path, encoding='utf-8') as f:
                return qss_tokens.resolve(f.read(), theme)
        except OSError:
            continue

    return ''


def applyTo(widget, theme=None, chrome='') -> None:
    """把组件 qss 挂到一棵子树的根上

    挂到 `QApplication` 会让应用里每个 widget 重新计算样式（实测 195ms），
    同一份 5.5KB 的内容挂在页面子树上只要 41ms。代价是不在主窗口子树里的
    顶层窗口（OP.GG / 观战 / 战绩详情 / 弹窗壳）必须各自挂一份，漏一个就有
    一块区域不跟着变色。

    `chrome` 是这个根自己的骨架样式（比如页面容器的底色）。它和组件 qss 拼在
    同一张样式表里一次刷完 —— 分开刷等于把整棵子树 polish 两遍，实测多花 60ms。

    用 marker 做「只替换自己那一段」：这些根上往往还压着页面 qss、弹窗壳 qss，
    直接 `setStyleSheet` 会把它们整段顶掉。
    """
    qss = componentsQss(theme)

    if not qss:
        return

    current = widget.styleSheet()

    if MARKER in current:
        current = current.split(MARKER)[0]

    widget.setStyleSheet(f'{current.rstrip()}\n{MARKER}\n{chrome}{qss}')


def useLayered() -> None:
    """有页面容器接管组件 qss 之后，关掉全应用兜底

    页面容器和各顶层窗口已经各挂了一份，再往 `QApplication` 上重挂一遍等于让
    每个 widget 多 polish 一次（195ms），纯浪费。启动时挂在 QApplication 上的
    那一份也要摘掉：它的色值是按启动主题 resolve 的，留着会在切主题后继续
    影响不在任何 registerQssRoot 子树里的弹窗/浮层（滚动区兜底底色等）。
    """
    global _layered
    _layered = True

    if _app is not None:
        current = _app.styleSheet()

        if MARKER in current:
            _app.setStyleSheet(current.split(MARKER)[0].rstrip())


def _refreshApp() -> None:
    """把组件 qss 重新挂到 QApplication 上（兜底路径）"""
    if _app is None:
        return

    qss = componentsQss()

    if not qss:
        return

    current = _app.styleSheet()

    if MARKER in current:
        current = current.split(MARKER)[0]

    _app.setStyleSheet(f'{current.rstrip()}\n{MARKER}\n{qss}')


def _onThemeChangedFinished(*_) -> None:
    if _layered:
        return

    _refreshApp()


def applyGlobal(app) -> None:
    """把组件级样式挂到 QApplication（主窗口还没建好时的兜底）

    面板 / 战绩行 / 分页条这些东西每个页面都有，挂在 widget 级会各抄一份；
    主窗口建好之后改走 `applyTo`，这里只负责「一个窗口都还没有」的那段时间，
    以及无窗口的单页测试。

    注意：不能用 `app.setStyleSheet(qss)` 直接覆盖 —— qfluentwidgets 自己的
    样式（标题栏、导航栏、滚动条）也是挂在 QApplication 上的，一覆盖就把它们
    全冲掉，标题栏和侧栏会退回系统浅色，看起来就是「软件底色是白的」。
    这里只替换自己那一段，其余原样保留。
    """
    global _app

    first = _app is None
    _app = app

    _refreshApp()

    if first:
        qconfig.themeChangedFinished.connect(_onThemeChangedFinished)


def install() -> None:
    """进程级安装，必须在创建任何窗口之前调用一次"""
    global _installed
    if _installed:
        return

    original = _style_sheet.StyleSheetBase.content
    # 每个 Fluent 控件构造时都会 setStyleSheet -> content() 读一遍 QFile
    # 再走 finish() 管线（实测 97 次 setStyleSheet ≈ 0.4s，Overview
    # 构造 0.427s 里 0.403s 在这儿）。同一张 qss、同一个主题、同一个
    # 圆角档的结果是常量，按这三样缓存；主题切换靠路径里的主题名区分，
    # MMOT_RADIUS 切换靠 radiusMode() 进键。
    _cache = {}

    def content(self, theme=Theme.AUTO):
        # theme 一路透传：浅色 qss 必须按浅色调色板 resolve `@token@`
        # AUTO / None 要先解析成实际主题再进缓存键：qfluentwidgets 刷新页面
        # 样式时传的常是 AUTO，若按字面量缓存，切到浅色后还会拿回深色那份
        effective = qconfig.theme if theme is None or theme == Theme.AUTO else theme
        try:
            key = (self.path(effective), str(effective), radiusMode())
        except Exception:
            return finish(original(self, effective), effective)

        cached = _cache.get(key)
        if cached is not None:
            return cached

        text = finish(original(self, effective), effective)
        _cache[key] = text
        return text

    _style_sheet.StyleSheetBase.content = content

    # 导航项的选中/悬停底色写死在库的 paintEvent 里（6% 白），qss 改不到
    from app.common import nav_skin
    nav_skin.install()

    # 标题栏的 paintEvent 自绘 backgroundColor，Mica 打开时那个颜色是
    # QColor(0,0,0,0) —— 整条标题栏直接是黑的，qss 也盖不住
    from app.common import titlebar_skin
    titlebar_skin.install()

    # 设置卡 / 分组 / 开关都靠 paintEvent 自绘，qss 同样改不到
    from app.common import setting_skin
    setting_skin.install()

    _installed = True
