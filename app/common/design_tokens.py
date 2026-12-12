"""设计令牌 (Design Tokens)

QSS 里没有 CSS 变量, 因此把颜色 / 间距 / 字号集中在这里维护,
组件通过 f-string 拼样式表, 避免同一套色值散落在十几个文件里。

用法::

    from app.common.design_tokens import color, font, SIDE_COLOR

    label.setStyleSheet(f"color: {color('textSub')}; {font(11)}")

B1 起这里有两层键:

* **语义键**（`bgWindow` / `textSecondary` / `accent` …）—— 与
  `design/mockups/tokens.css` 一一对应，新代码只用这一层；
* **旧键**（`bg0` / `textSub` / `brand` …）—— 397 处调用还活着，
  全部改成**指向语义键的新值**，所以换肤是「改一处、全局跟着变」。

`brand` 已并入 `accent`（B1 的显式化：黄 → 蓝）；`gold` 降级为身份标记专用
（本人 / 你的对位 / 关注）。段位色的真相源也搬到了这里（`tierColor`），
否则 `refreshStaleColors()` 会把它们留在旧色上，出现「深色是新色、浅色是旧色」。
"""

from app.common.qfluentwidgets import isDarkTheme

# ---------------------------------------------------------------------------
# 语义色板（唯一真相源）
# 深色：4 档灰阶 + Apple 蓝 + 语义色；浅色对称一套
# ---------------------------------------------------------------------------
_DARK_SEMANTIC = {
    # 背景 4 档（两两差 ≥4 级，深色下可分辨）
    'bgWindow': '#0F1012',
    'bgSidebar': '#16181B',
    'bgCard': '#1B1D21',
    'bgElevated': '#25282D',
    # 交互底色
    'bgHover': '#0DFFFFFF',
    'bgPressed': '#17FFFFFF',
    'bgSelected': '#290A84FF',
    'bgInput': '#4D000000',
    'barTrack': '#1AFFFFFF',
    # 文字 4 档
    'textPrimary': '#F2F3F5',
    'textSecondary': '#A3AAB4',
    # B4b：第三级文字原来 #7D848E，压在 bgCard(#1B1D21) 上只有 **4.47:1**，
    # 刚好低于 WCAG 小字 4.5 —— 卡片里的小字（标签 / 脚注 / 时间）全是这个组合。
    # 提到 #8A919C = 5.31:1，只刚过线，不抢 textSecondary(#A3AAB4)。
    'textTertiary': '#8A919C',
    'textOnAccent': '#FFFFFF',
    # 「被品牌色填充的按钮」上的字（B5-4b）。和 `textOnAccent` 不是一回事：
    # 全项目只有这个按钮的主色是**亮蓝**，深色下用近黑字（5.22）比白字（3.4）好读，
    # 所以它的取值等于 `bg0` —— 这个令牌是给「语义正确」用的，**不是**改颜色：
    # 之前这行写的是 `color('bg0')`，拿背景色令牌当字色，主题一动就会错得离谱。
    # 浅色 3.59 的对比度问题挂 B8（要动品牌色或字号档，全局决定）。
    'textOnBrand': '#0F1012',
    # 描边 / 焦点
    'separator': '#0FFFFFFF',
    'border': '#14FFFFFF',
    'borderStrong': '#29FFFFFF',
    'focusRing': '#990A84FF',
    # 语义色
    'accent': '#0A84FF',
    'gold': '#E3B23C',
    'win': '#34C759',
    'loss': '#FF453A',
    'warn': '#FF9F0A',
    'neutral': '#6E7585',
    # 文字档（B4c）：语义色的"小字版"。规则见本文件末尾「语义色 / 墨色」一节。
    # 深色的 accent #0A84FF 在纯卡片底上 4.63 已经够，但 primary 面板
    # （`bgElevated` #25282D）上只有 4.05 —— 往白提 13% 到 #2391FF 才四底全过
    # （卡片 5.28 / 抬高一档 4.62 / 窗口 5.95）。
    'accentInk': '#2391FF',
    # 深色的 win #34C759 全底都达标（卡片 7.60 / 抬高 6.66），**不动** ——
    # 墨色只是同一套语义的兜底，不是"每个键都要另配一个值"。
    'winInk': '#34C759',
    # 软底（12%~16%）
    'accentSoft': '#1F0A84FF',
    'goldSoft': '#24E3B23C',
    'winSoft': '#2134C759',
    'lossSoft': '#21FF453A',
    'warnSoft': '#21FF9F0A',
    'neutralSoft': '#296E7585',
    # 阵营色（固定不随主题变化，保证"蓝方永远是蓝, 红方永远是红"）
    'sideBlue': '#3FC7C0',
    'sideRed': '#E05A4F',
    'sideBlueSoft': '#243FC7C0',
    'sideRedSoft': '#24E05A4F',
    # 阵营墨色（B5-2）：`蓝方 52.6%` / `红方 52.6%` 这种 12px 小字要用它。
    # 深色的 sideRed #E05A4F 画在 primary 面板（bgElevated #25282D）上只有
    # 4.05:1 —— 和 accent 当时一模一样的问题，往亮里提 4% 到 #E86A5F 才过
    # （卡片 5.35 / 抬高 4.69 / 窗口 6.04 / 侧栏 5.64）。
    # sideBlue 深色本来就 7.14 起，不动（同 winInk 的处理）。
    'sideBlueInk': '#3FC7C0',
    'sideRedInk': '#E86A5F',
    # 卡片自身带 tint 的行（生涯/战绩查询的胜负卡，颜色用户可配）上的文字
    # 墨色。这是**全项目第一处「文字压在自己铺的色底上」**：行底不是 bgCard，
    # 而是 `15.7% 的胜/负色 + bgCard`，实测三种底色（win #203420 / lose
    # #381c1e / remake #303235）。原来的 red #E05A4F 在三者上只有
    # 3.65 / 4.25 / 3.52，全部不达标。
    # 行底有**三态**（`style_sheet.__getStyleSheetColor`）：
    #   normal   rgb      alpha a
    #   hover    rgb×1.1  alpha a+25
    #   pressed  rgb×0.9  alpha a+50   ← 最浓，压出来的底色最亮/最灰
    # 所以取值必须按**三态里最差的那个**来定，不是只看 normal：
    # remake 行的 pressed 底 #454649 是最狠的（灰底，红绿都难读）。
    'winOnTint': '#3FD46A',          # 九种底最低 4.87（remake/pressed）
    'lossOnTint': '#FF9A8F',         # 九种底最低 4.62（remake/pressed）
    # 中性小字压在行底上（B5-4b）。胜负两档有了，中性档没有 —— 战绩查询页
    # 的 KDA（10px textSecondary）和详情表「我这一行」的段位兜底字
    # （10px textTertiary）都踩在 tint/高亮底上，实测 4.15 / 4.02。
    #
    # 反解口径：**18 种底**（3 行型 × 3 态 × 2 宿主 bgWindow/bgCard）里
    # 最差那对 ≥ 4.5，取最小改动（base 向白/黑插值，步长 1%）。
    #   textSecondaryOnTint  #AFB5BE  18 底最差 4.59（bgCard/remake/pressed）
    #   textTertiaryOnTint   #AEB4BD  18 底最差 4.54（bgCard/remake/pressed）
    #                        （比 4.61 那个解暗 1 级，是为了让 tertiary 仍然
    #                         暗于 secondary —— 否则「三级比二级还亮」）
    #
    # ⚠ 已知代价（**这是数学结果，不是取值偷懒**）：这两档在 tint 底上
    # 只差 1 级（#AFB5BE vs #AEB4BD），实际上就是同一档。原因是「亮字 + 浅灰底」
    # 的可用区间被 4.5 夹住了：要压过 remake/pressed 的 #444648，两档都必须在
    # L≈0.40 以上。想真分两级，杠杆在 tint 的 pressed alpha 或宿主底色，
    # 属 B8（和「按下 35.3% 太浓」是同一件事）。
    'textSecondaryOnTint': '#AFB5BE',
    'textTertiaryOnTint': '#AEB4BD',
    # 段位填充色
    'rankIron': '#8A8F98',
    'rankBronze': '#C08A5E',
    'rankSilver': '#B8C2CE',
    'rankGold': '#E8B93C',
    'rankPlat': '#4FE0BE',
    'rankEmerald': '#3ECF8E',
    'rankDiamond': '#6FA8F5',
    'rankMaster': '#B565E8',
    'rankGrandmaster': '#FF6B6B',
    'rankChallenger': '#F0C674',
    'rankUnranked': '#4A5058',
    # 段位墨色（文字用；深色下=填充色，唯一例外是未定级提到 4.66:1）
    'rankIronInk': '#8A8F98',
    'rankBronzeInk': '#C08A5E',
    'rankSilverInk': '#B8C2CE',
    'rankGoldInk': '#E8B93C',
    'rankPlatInk': '#4FE0BE',
    'rankEmeraldInk': '#3ECF8E',
    'rankDiamondInk': '#6FA8F5',
    'rankMasterInk': '#B565E8',
    'rankGrandmasterInk': '#FF6B6B',
    'rankChallengerInk': '#F0C674',
    'rankUnrankedInk': '#8A919C',
    # 阴影 / 遮罩 / 标注
    'shadowSm': '#47000000',
    'shadowMd': '#47000000',
    'shadowLg': '#47000000',
    'scrim': '#73000000',
    'anno': '#BF5AF2',
    'annoSoft': '#24BF5AF2',
}

_LIGHT_SEMANTIC = {
    # ⚠ 设计值是 #F2F3F5，这里用 #F1F2F4（差 1 级，肉眼不可分辨）是**临时绕行**：
    # `theme.refreshStaleColors()` 按「旧色值 -> 新色值」做整批字符串替换，
    # 而深色的 textPrimary 恰好也是 #F2F3F5 —— 两次切主题（浅→深→浅）后，
    # 侧栏滚动区那种「留着的浅色底」会被替换成浅色文字色 #12151A，整块变黑。
    # 实测见 design/_qa/b1/nav-LIGHT2.png。
    #
    # >>> B8 待办（已被主理人拍板接受此绕行，但**不许永久继承**）：
    # >>> B8 删掉 `theme.refreshStaleColors()` 之后，这里**必须**改回 `#F2F3F5`，
    # >>> 同时删掉 test_tokens.py「跨主题撞色」一节的守护断言。
    # >>> 守护断言在 test_tokens.py「跨主题撞色」一节。
    'bgWindow': '#F1F2F4',
    'bgSidebar': '#E9EBEE',
    'bgCard': '#FFFFFF',
    'bgElevated': '#FFFFFF',
    'bgHover': '#0A0F141D',
    'bgPressed': '#140F141D',
    'bgSelected': '#1F007AFF',
    'bgInput': '#FFFFFF',
    'barTrack': '#1A0F141D',
    'textPrimary': '#12151A',
    'textSecondary': '#5A6272',
    # B4b：原来 #6E7585，压在 bgWindow(#F1F2F4) 上只有 **4.12:1**，不达标。
    #
    # ⚠ 这里**没有**用 lead 建议的 #5A6272：那个值就是浅色的 textSecondary 本身，
    # 用了以后 textMuted 和 textSecondary 完全同色，三级文字在浅色下塌成两级
    # （而这正是 lead 让我复核的那件事）。取 #5E6676：
    #   on bgWindow 5.15  (达标)
    #   on bgCard   5.77
    # 代价是与 textSecondary 只差 4/255 —— 浅色下这一档的层次本来就窄，
    # 想要明显三档，杠杆在 textSecondary（压深）或 bgWindow（提亮，B8 已排期），
    # 不在 textMuted 上。
    'textTertiary': '#5E6676',
    'textOnAccent': '#FFFFFF',
    # 同深色：只有这个按钮被亮蓝填充，浅色用近白字（= bg0 的值），
    # 语义改对、像素不变。3.59 的破线挂 B8。
    'textOnBrand': '#F1F2F4',
    'separator': '#140F141D',
    'border': '#1A0F141D',
    'borderStrong': '#330F141D',
    'focusRing': '#80007AFF',
    'accent': '#007AFF',
    'gold': '#8A6A15',
    'win': '#1E8E4E',
    'loss': '#D0362C',
    'warn': '#B26A00',
    'neutral': '#8A919C',
    # 文字档（B4c）。浅色底上语义色当小字一律不达标，两档都要压深：
    #   accent #007AFF -> 白 4.02 / 窗口 3.59 / 侧栏 3.36   ✗
    #   accentInk #0066CC -> 5.57 / 4.97 / 4.66            ✓（四底最差 4.66）
    #   win #1E8E4E -> 白 4.17 / 窗口 3.72 / 侧栏 3.49      ✗
    #   winInk #197842 -> 5.52 / 4.92 / 4.62               ✓
    # winInk 取"刚好过线"的 #197842 而不是更暗 —— 和 textMuted 同一条纪律：
    # 提/压到刚过 4.5 就行，压太狠会让 9px 的连胜徽标撞色成正文。
    'accentInk': '#0066CC',
    'winInk': '#197842',
    'accentSoft': '#1F007AFF',
    'goldSoft': '#1F8A6A15',
    'winSoft': '#1F1E8E4E',
    'lossSoft': '#1FD0362C',
    'warnSoft': '#1FB26A00',
    'neutralSoft': '#298A919C',
    # 阵营色：浅色下**必须加深**，不能沿用深色那两个值。
    #
    # 设计规范原来写的是「蓝方永远是蓝、红方永远是红，固定不随主题变化」——
    # 这句话有缺口：同一组固定值不可能在深浅两套底上同时达标。实测把
    # #3FC7C0 / #E05A4F 直接铺到 #F1F2F4 上，3px 战队侧条只有 **2.1:1**，
    # 低于 WCAG 对非文本图形元素的 3:1 底线 —— 亮屏或强光下用户根本分不出
    # 蓝方红方，而这个侧条就是用来分辨阵营的。
    # 按可访问性优先：浅色沿用改造前就调好的加深版（约 5.2:1 / 5.4:1），
    # 深色维持原值。软底跟着基色一起换，否则 24% 的 tint 会串色。
    'sideBlue': '#0F7C78',
    'sideRed': '#C0433A',
    'sideBlueSoft': '#240F7C78',
    'sideRedSoft': '#24C0433A',
    # 阵营墨色（B5-2）：见深色那一段的说明。浅色这一对本来就在临界线上 ——
    # sideBlue #0F7C78 在窗口底上 4.49、侧栏底上 4.21；12px 的「蓝方 52.6%」
    # 正好踩空。各自再加深一点点（视觉上看不出，但四个底都过 4.5）。
    'sideBlueInk': '#0D7470',
    'sideRedInk': '#B23C34',
    # 同深色那段：浅色行底是 win #e0f3db / lose #f8dbd9 / remake #f0f0f0。
    # 原来的 red #C0433A 只有 4.39 / 3.93 / 4.49，winInk #197842 在 lose 底 4.24。
    # 浅色三态里最狠的是 lose/pressed 底 #e8ada9（中间调红），必须压得更深
    'winOnTint': '#0A4F26',          # 九种底最低 5.09（lose/pressed）
    'lossOnTint': '#7F2219',         # 九种底最低 5.12（lose/pressed）
    # 中性 on-tint 两档（B5-4b），反解口径同深色那段（18 底最差 ≥ 4.5）
    #   textSecondaryOnTint  #3F4550  18 底最差 4.61（bgWindow/lose/pressed）
    #   textTertiaryOnTint   #404550  18 底最差 4.60（bgWindow/lose/pressed）
    # 和深色那边一样，两档只差 1 级 —— 原因见深色段的说明，同一件事。
    'textSecondaryOnTint': '#3F4550',
    'textTertiaryOnTint': '#404550',
    'rankIron': '#8A8F98',
    'rankBronze': '#C08A5E',
    'rankSilver': '#B8C2CE',
    'rankGold': '#E8B93C',
    'rankPlat': '#4FE0BE',
    'rankEmerald': '#3ECF8E',
    'rankDiamond': '#6FA8F5',
    'rankMaster': '#B565E8',
    'rankGrandmaster': '#FF6B6B',
    'rankChallenger': '#F0C674',
    'rankUnranked': '#8A919C',
    # 浅色墨色：白底 / 10% 色底都要 ≥4.5:1（B0 已核过这 11 个值）
    'rankIronInk': '#5A6272',
    'rankBronzeInk': '#8A5A2E',
    'rankSilverInk': '#5A6272',
    'rankGoldInk': '#866611',
    'rankPlatInk': '#0C7A64',
    'rankEmeraldInk': '#0C7A54',
    'rankDiamondInk': '#1F5FBF',
    'rankMasterInk': '#7B3FA8',
    'rankGrandmasterInk': '#C0392B',
    'rankChallengerInk': '#866611',
    'rankUnrankedInk': '#5A6272',
    'shadowSm': '#14000000',
    'shadowMd': '#14000000',
    'shadowLg': '#14000000',
    'scrim': '#40000000',
    'anno': '#8944AB',
    'annoSoft': '#1F8944AB',
}

#: 两套主题都有的语义键（顺序即 tokens.css 顺序，便于逐项核对）
SEMANTIC_COLOR_KEYS = tuple(_DARK_SEMANTIC)

# ---------------------------------------------------------------------------
# 旧键 -> 语义键（397 处调用靠它活着；B8 之后再删）
# 值为 `None` 的表示「自己就是语义键」，不参与别名
# ---------------------------------------------------------------------------
_LEGACY_ALIAS = {
    'bg0': 'bgWindow',
    'bg1': 'bgSidebar',
    'bg2': 'bgCard',
    'bg3': 'bgElevated',
    'line': 'separator',
    'lineStrong': 'borderStrong',
    'text': 'textPrimary',
    'textSub': 'textSecondary',
    'textMuted': 'textTertiary',
    'brand': 'accent',          # B1：黄 -> 蓝，黄降级为 gold
    'brandSoft': 'accentSoft',
    'accent': 'accent',
    'win': 'win',
    'gold': 'gold',
    'warn': 'warn',
    'blue': 'sideBlue',
    'red': 'sideRed',
    'track': 'barTrack',
    'hover': 'bgHover',
    'hoverStrong': 'bgPressed',
    'shadow': 'shadowMd',
}

#: 不在语义层、但调用方还在用的旧键（单独给值，B1 不做语义合并）
_LEGACY_ONLY_DARK = {
    'brandMuted': '#990A84FF',   # 现在只给装饰性角标/描边用（B2 会删掉那些角标）
    'chipBg': '#12FFFFFF',
    'panel': '#09FFFFFF',
}
_LEGACY_ONLY_LIGHT = {
    'brandMuted': '#80007AFF',
    'chipBg': '#0F0F141D',
    'panel': '#060F141D',
}


def _build(semantic: dict, extra: dict) -> dict:
    table = dict(semantic)
    table.update(extra)

    for legacy, target in _LEGACY_ALIAS.items():
        table[legacy] = table[target]

    return table


# 颜色按主题成对定义, 键名保持语义化 (不出现具体色相), 换配色时只改这里
DARK = _build(_DARK_SEMANTIC, _LEGACY_ONLY_DARK)
LIGHT = _build(_LIGHT_SEMANTIC, _LEGACY_ONLY_LIGHT)

# 阵营色是"内容语义"而不是"主题装饰"：深浅两套各自的取值见上面两套调色板
# （浅色加深过，见 LIGHT 里那段注释）。这个字典只留深色值给"确实不能变"的
# 极少数场景（例如导出的图片、日志里的固定标注），界面绘制请用 `sideColor()`。
SIDE_COLOR = {'blue': DARK['sideBlue'], 'red': DARK['sideRed']}

# 圆角 6 档（B1 起生效；`MMOT_RADIUS=legacy` 时闸门会把它们清回 0）
# 只放**真的会有人用**的档位：早期版本这里还有 chip/card/panel/pill 四个全 0 的键，
# 后来 qss 一律走 @r-*@ 占位符、Python 一律走这四个之外的字面量，四个键零引用。
# 留着 0 值比删掉危险得多 —— 谁哪天写了 RADIUS['card'] 就拿到 0 圆角，
# 而脚本 grep 不到任何写入点，只能靠肉眼在界面上找，所以直接删。
RADIUS = {'xs': 4, 'sm': 6, 'md': 8, 'lg': 12, 'xl': 16, 'full': 999}

#: 圆角吸附梯（skin.quantizeRadius 用）
RADIUS_SCALE = (RADIUS['xs'], RADIUS['sm'], RADIUS['md'], RADIUS['lg'], RADIUS['xl'])

# 间距标尺：s1..s6 对齐 tokens.css 的 4/8/12/16/24/32
SPACE = {'xs': 4, 'sm': 8, 'md': 12, 'lg': 16, 'xl': 20, 'xxl': 24,
         's1': 4, 's2': 8, 's3': 12, 's4': 16, 's5': 24, 's6': 32}

# 字号标尺（8 档，与 tokens.css 的 --fs-* / --lh-* 逐项一致）
FONT = {
    'title': (20, 26),
    'headline': (15, 20),
    'body': (13, 18),
    'callout': (12, 16),
    'caption': (11, 14),
    'caption2': (10, 13),
    'numeric': (12, 16),
    'numericStrong': (14, 18),
}

FONT_FAMILY = "'Microsoft YaHei UI', 'Segoe UI', 'Microsoft YaHei'"
# 数字一律用等宽, 没有 Cascadia 时退到 Consolas, 保证表格竖向对齐
MONO_FAMILY = "'Cascadia Mono', 'Consolas', monospace"

# 卡面高度: 详细 / 标准 / 紧凑
# 详细 120 = 名字行 19 + 胜率行 16 + 战绩区 (摘要 16 + 战绩格 39) + 内边距
# 标准 117 = 同一套内容, 只留 3px 余量 (1080p 一屏放 5 人时用这档)
# 紧凑 62  = 只留名字 / 胜率 / 分路
# 注意战绩格 39 (24 头像 + 2 胜负条 + 13 K/D/A) 是死高度, 压不动;
# 再往这一行塞东西就会把 K/D/A 顶出卡片, 加内容前先量 gamesBlock 的实际高度。
CARD_HEIGHT = {'normal': 120, 'standard': 117, 'compact': 62}

# ------------------------------------------------------------------ 动效常量
# 与 design/mockups/tokens.css 的 --dur-* / --ease-* 逐项一致
DUR = {
    'hover': 100,        # 场景 05 列表悬停
    'press': 80,         # 场景 06 列表按下
    'fadeOut': 150,      # 场景 03 浮层消失 / 12 Toast 出
    'page': 180,         # 场景 01 页面切换
    'card': 200,         # 场景 02 浮层出现 / 07 加载完成 / 12 Toast 进
    'modal': 240,        # 场景 04 模态弹窗
    'segment': 220,      # 场景 10 分段滑块
    'bar': 400,          # 场景 11 进度条
    'shimmer': 1400,     # 场景 08 骨架屏循环
    # 旧 qss 的三个档位（B1 保留，之后逐步并到上面 6 个）
    'fast': 100,
    'base': 180,
    'slow': 240,
}

#: CSS 字符串形式（qss_tokens 会原样吐出来）
EASE = {
    'outCubic': 'cubic-bezier(0.33, 1, 0.68, 1)',
    'inCubic': 'cubic-bezier(0.32, 0, 0.67, 0)',
    'outBack': 'cubic-bezier(0.34, 1.56, 0.64, 1)',
    'linear': 'linear',
    'out': 'cubic-bezier(.2, .8, .2, 1)',
    'pop': 'cubic-bezier(.34, 1.4, .64, 1)',
    'in': 'cubic-bezier(.4, 0, 1, 1)',
}

# ------------------------------------------------------------------ 段位
#: 段位全名 -> 语义键（真相源在这里，rank_card 只做薄封装）
TIER_KEYS = {
    '黑铁': 'rankIron',
    '黄铜': 'rankBronze',
    '青铜': 'rankBronze',
    '白银': 'rankSilver',
    '黄金': 'rankGold',
    '铂金': 'rankPlat',
    '翡翠': 'rankEmerald',
    '钻石': 'rankDiamond',
    '大师': 'rankMaster',
    '宗师': 'rankGrandmaster',
    '王者': 'rankChallenger',
}


def palette() -> dict:
    """当前主题的调色板"""
    return DARK if isDarkTheme() else LIGHT


def color(name: str) -> str:
    """按名字取当前主题颜色, 未定义时回退到主文字色, 避免 KeyError 打断绘制"""
    return palette().get(name, DARK['textPrimary'])


def tierColor(tier: str) -> str:
    """段位名 -> 当前主题的段位色（未定级返回 rankUnranked）"""
    return color(TIER_KEYS.get(tier, 'rankUnranked'))


def tierInk(tier: str) -> str:
    """段位名 -> 当前主题的段位墨色（文字/角标用）"""
    key = TIER_KEYS.get(tier, 'rankUnranked')

    return color(key + 'Ink')


# ---------------------------------------------------------------------------
# 语义色 / 墨色（B4c 立的规则）
#
# 一个语义色（`accent` / `win` / `loss` / `warn` / 段位色）要同时干两件事：
#
#   * **图形**：按钮底、进度条、胜负点、徽章底 —— 要鲜艳，越亮越有辨识度；
#   * **文字**：小字标签、徽标、脚注 —— 要够暗，否则在浅底上读不出来。
#
# 这两个要求在浅色主题下方向**相反**：把 `accent` 提亮会让按钮更好看、小字更
# 看不清；压暗则反过来。想用一个值同时满足，只能牺牲一头 —— 这就是为什么
# 反复出现"某个色不达标"：`sideBlue`（B1 已拆成深浅两值）、段位色（B1 加了
# `rank*Ink`）、以及这次的 `accent` / `win`。
#
# 规则（**新代码照这个来，别再用原色当小字**）：
#
#   | 用途                         | 用哪个        |
#   |------------------------------|---------------|
#   | 图形：底 / 条 / 点 / 描边     | `accent`      |
#   | 文字且字号 >= 14px 或 bold 大字 | `accent`    |
#   | 文字且字号 <  14px            | `accentInk`   |
#
# `win` / `loss` / `warn` 同理（目前只有 `winInk` 是必需的，`loss`/`warn` 的
# 小字场景还没出现；出现时按同一套办法补，别临时挑个值）。
#
# **不要**在 B5 之前做全项目 `color('accent')` → `color('accentInk')` 的批量
# 替换：那一批要按"这一处是图形还是小字"逐点判断，批量替换必然误伤图形。
# ---------------------------------------------------------------------------


def withAlpha(hexColor: str, alpha: int) -> str:
    """给颜色加透明度

    Qt 的颜色字符串是 `#AARRGGBB`（alpha 在前），不是 CSS 的 `#RRGGBBAA`。
    直接把 `#E05A4F` 拼成 `#E05A4F33` 会被解析成「alpha=E0、颜色=5A4F33」，
    色相全错 —— 这个函数专门用来避免这个坑。
    """
    value = (hexColor or '').lstrip('#')
    if len(value) not in (6, 8):
        return hexColor
    return f'#{max(0, min(255, alpha)):02X}{value[-6:]}'


def sideColor(side: str, ink: bool = False) -> str:
    """阵营色 -> 当前主题的值

    B2 起浅色用的是加深版（见 `_LIGHT_SEMANTIC` 里 sideBlue 那段注释），
    所以这里必须按主题取，不能再返回写死的 `SIDE_COLOR`：
    否则同一块界面上「python 画的玩家卡侧边框」和「qss 画的战队侧条」
    在浅色下会分成两种绿。

    @param ink: 当阵营色用来写 12px 小字时传 True，拿墨色档（B5-2）。
        图形（侧条 / 圆点 / 描边）继续用原色 —— 亮一档才看得出是"蓝"。
    """
    suffix = 'Ink' if ink else ''

    return color(('sideBlue' if side == 'blue' else 'sideRed') + suffix)


def font(size: int = 12, bold: bool = False) -> str:
    """生成 QSS 字体声明 (Qt 的 font 简写对中文字体支持不稳, 拆开写)

    Qt 的 QSS `font-weight` 历史上只可靠支持 normal / bold, 数字字重在部分版本会被
    忽略, 因此这里只暴露两档; 需要 Medium 之类的中间字重时用 `fontObject`。

    **B4b 实测更正**：本项目用的 Qt5 里数字字重是有效的 —— `font-weight: 500`
    解析成 `QFont.weight()==62`, 同一串文字的墨量从 84 px 涨到 123 px (+46%),
    肉眼可辨。所以"会被忽略"这句只对**更老的 Qt** 成立, 直接用 `500` 是可行的。
    但 `font()` 的 `bold` 参数**先不加第三档** —— 那是 API 变更, 等真有需要再加。
    """
    return (f"font-family: {FONT_FAMILY}; font-size: {size}px; "
            f"font-weight: {'bold' if bold else 'normal'};")


def mono(size: int = 11, bold: bool = False) -> str:
    """等宽数字的 QSS 声明, 用于表格 / KDA / 时间 / 编号"""
    return (f"font-family: {MONO_FAMILY}; font-size: {size}px; "
            f"font-weight: {'bold' if bold else 'normal'};")


def fontObject(size: int = 12, weight: str = 'normal'):
    """自绘时用的 QFont

    Qt5 的 `QFont.setWeight()` 用的是 0-99 的老刻度, 直接传 400/500 会被当成最大值,
    所以这里用枚举名映射一次。
    """
    from PyQt5.QtGui import QFont

    weights = {
        'normal': QFont.Normal,
        'medium': QFont.Medium,
        'demibold': QFont.DemiBold,
        'bold': QFont.Bold,
    }

    f = QFont()
    f.setFamilies(['Microsoft YaHei UI', 'Segoe UI', 'Microsoft YaHei'])
    f.setPixelSize(size)
    f.setWeight(weights.get(weight, QFont.Normal))
    return f
