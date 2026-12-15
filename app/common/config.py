from enum import Enum
from copy import deepcopy
import os
import shutil
import sys

from PyQt5.QtCore import QLocale, QSize


from .qfluentwidgets import (qconfig, QConfig, ConfigItem, FolderValidator, BoolValidator,
                             OptionsConfigItem, OptionsValidator, ConfigSerializer,
                             RangeConfigItem, RangeValidator, EnumSerializer, ColorConfigItem, ConfigValidator,
                             Theme)


class Language(Enum):
    CHINESE_SIMPLIFIED = QLocale(QLocale.Chinese, QLocale.China)
    ENGLISH = QLocale(QLocale.English)
    AUTO = QLocale()


class LanguageSerializer(ConfigSerializer):
    def serialize(self, language: Language):
        return language.value.name() if language != Language.AUTO else "Auto"

    def deserialize(self, value: str):
        return Language(QLocale(value)) if value != 'Auto' else Language.AUTO


class QSizeSerializer(ConfigSerializer):
    def serialize(self, size: QSize) -> str:
        return f"{size.width()}, {size.height()}"

    def deserialize(self, value: str) -> QSize:
        width, height = map(int, value.split(', '))
        return QSize(width, height)


def isWin11():
    return sys.platform == 'win32' and sys.getwindowsversion().build >= 22000


class QueueFilterValidator(ConfigValidator):
    def validate(self, value):
        keys = ["420", "430", "440", "450", "480"]

        for key in keys:
            if key not in value:
                return False

        return True

    def correct(self, value):
        keys = ["420", "430", "440", "450", "480"]
        new = deepcopy(value)

        for key in keys:
            if key not in value:
                new[key] = []

        return new


class Config(QConfig):
    lolFolder = ConfigItem("General", "LolPath", [])
    enableStartLolWithApp = ConfigItem("General", "EnableStartLolWithApp",
                                       False, BoolValidator())

    micaEnabled = ConfigItem(
        "Personalization", "MicaEnabled", isWin11(), BoolValidator())
    dpiScale = OptionsConfigItem("Personalization",
                                 "DpiScale",
                                 "Auto",
                                 OptionsValidator(
                                     [1, 1.25, 1.5, 1.75, 2, "Auto"]),
                                 restart=True)

    language = OptionsConfigItem("Personalization",
                                 "Language",
                                 Language.AUTO,
                                 OptionsValidator(Language),
                                 LanguageSerializer(),
                                 restart=True)

    winCardColor = ColorConfigItem(
        "Personalization", "WinCardColor", '#2839b01b')
    loseCardColor = ColorConfigItem(
        "Personalization", "LoseCardColor", '#28d3190c')
    remakeCardColor = ColorConfigItem(
        "Personalization", "RemakeCardColor", '#28a2a2a2')

    lightDeathsNumberColor = ColorConfigItem(
        "Personalization", "LightDeathsNumberColor", "#ffb60000")
    darkDeathsNumberColor = ColorConfigItem(
        "Personalization", "DarkDeathsNumberColor", "#ffff8d8d")

    careerGamesNumber = RangeConfigItem("Functions", "CareerGamesNumber", 20,
                                        RangeValidator(10, 100))
    # 「我的关注」名单，内容是 JSON 数组。用字符串存，坏了大不了当空表，
    # 不会连累整份配置加载失败
    favoritePlayers = ConfigItem("Functions", "FavoritePlayers", "[]")
    # 好友动态（总览 [03]）的排序方式：
    #   auto   = 最近一局 → 连胜/连败 → KDA → 名字，刷新时跟着数据重排
    #   manual = 按用户点 ↑↓ 定下的顺序，存在上面的 FavoritePlayers 顺序里
    # 用 OptionsConfigItem 而不是裸 ConfigItem：读到 "Auto" / 空串 / 手改错的
    # 值时能自动纠正回 auto，不用在界面代码里到处判
    activitySortMode = OptionsConfigItem(
        "Functions", "ActivitySortMode", "auto",
        OptionsValidator(["auto", "manual"]))
    apiConcurrencyNumber = RangeConfigItem("Functions", "ApiConcurrencyNumber", 4,
                                           RangeValidator(1, 100), restart=True)
    # 旧版本默认是 1（所有 LCU 请求串行）；老配置里存着 1 的那批按旧默认
    # 迁移一次到 4（2.5.4 起），用户后来手动改过的值不再动
    apiConcurrencyMigrated = ConfigItem(
        "Other", "ApiConcurrencyMigrated", False, BoolValidator())

    gameInfoFilter = ConfigItem(
        "Functions", "GameInfoFilter", False, BoolValidator())

    # 对局信息页: 排序方式 (order / winrate / kda) 与紧凑密度
    gameInfoSort = ConfigItem("Functions", "GameInfoSort", "order")
    gameInfoCompact = ConfigItem(
        "Functions", "GameInfoCompact", False, BoolValidator())

    # 进入 BP / 对局时自动切到"对局信息"页, 回大厅再切回生涯
    autoFollowGame = ConfigItem(
        "Functions", "AutoFollowGame", True, BoolValidator())
    # 窗口不够高时自动收掉场均数据行, 保证一屏能看全 5 个人
    gameInfoAutoDensity = ConfigItem(
        "Functions", "GameInfoAutoDensity", True, BoolValidator())

    # 玩家卡标签：卡片只有两个角标位，勾选的按优先级占用，其余进浮层。
    #
    # 每项一个开关而不是「一个总开关 + 排序」：用户判断的是「这个提示我要不要
    # 看到」，不是「它排第几」。排序留在 buildBadges 里，按信息价值固定。
    showSelfTag = ConfigItem(
        "Functions", "ShowSelfTag", True, BoolValidator())
    showPremadeTag = ConfigItem(
        "Functions", "ShowPremadeTag", True, BoolValidator())
    showFateTag = ConfigItem(
        "Functions", "ShowFateTag", True, BoolValidator())
    showStreakTag = ConfigItem(
        "Functions", "ShowStreakTag", True, BoolValidator())
    showHighWinRateTag = ConfigItem(
        "Functions", "ShowHighWinRateTag", True, BoolValidator())
    showSmurfTag = ConfigItem(
        "Functions", "ShowSmurfTag", True, BoolValidator())
    # 评分角标默认关：8.x 的分数看着像官方评价，其实是自算的，先让人自己选
    showScoreTag = ConfigItem(
        "Functions", "ShowScoreTag", False, BoolValidator())
    showRoleTag = ConfigItem(
        "Functions", "ShowRoleTag", True, BoolValidator())
    showChampionTag = ConfigItem(
        "Functions", "ShowChampionTag", True, BoolValidator())
    showFlashTag = ConfigItem(
        "Functions", "ShowFlashTag", True, BoolValidator())
    showSoloTag = ConfigItem(
        "Functions", "ShowSoloTag", False, BoolValidator())
    # 浮层指标块里的团队三项：伤害 / 承伤 / 经济占比
    showShareTag = ConfigItem(
        "Functions", "ShowShareTag", True, BoolValidator())
    showGoldShareTag = ConfigItem(
        "Functions", "ShowGoldShareTag", False, BoolValidator())

    # BP 阶段在敌方卡上显示"谁克制他"
    enableChampionCounter = ConfigItem(
        "Functions", "EnableChampionCounter", True, BoolValidator())

    # 已废弃：克制数据源统一跟随 opggRegion（国服 -> 101，其它 -> OP.GG）。
    # 定义保留只是为了老配置还能读出来，代码里不再使用
    counterSource = OptionsConfigItem(
        "Functions", "CounterSource", "cn", OptionsValidator(["cn", "kr"]))

    # 观战: 检测到 2999 时自动弹出双方面板
    enableSpectatorPanel = ConfigItem(
        "Functions", "EnableSpectatorPanel", True, BoolValidator())

    showTierInGameInfo = ConfigItem("Functions", "ShowTierInGameInfo", False,
                                    BoolValidator())
    autoShowOpgg = ConfigItem("Functions", "AutoShowOpgg", True,
                              BoolValidator())
    enableOpggOnTop = ConfigItem(
        "Functions", "EnableOpggOnTop", False, BoolValidator())
    enableAutoAcceptMatching = ConfigItem("Functions",
                                          "EnableAutoAcceptMatching", False,
                                          BoolValidator())
    enableAutoReconnect = ConfigItem("Functions",
                                     "EnableAutoReconnect", False,
                                     BoolValidator())

    autoAcceptMatchingDelay = RangeConfigItem(
        "Functions", "AutoAcceptMatchingDelay", 0, RangeValidator(0, 11))

    enableAutoSelectTimeoutCompleted = ConfigItem("Functions",
                                                  "EnableAutoSelectTimeoutCompleted", False,
                                                  BoolValidator())

    enableRandomSkin = ConfigItem(
        "Functions", "enableRandomSkin", False, BoolValidator())

    enableAutoSelectChampion = ConfigItem(
        "Functions", "EnableAutoSelectChampion", False, BoolValidator())
    autoSelectChampion = ConfigItem(
        "Functions", "AutoSelectChampion", [])
    autoSelectChampionTop = ConfigItem(
        "Functions", "AutoSelectChampionTop", [])
    autoSelectChampionJug = ConfigItem(
        "Functions", "AutoSelectChampionJug", [])
    autoSelectChampionMid = ConfigItem(
        "Functions", "AutoSelectChampionMid", [])
    autoSelectChampionBot = ConfigItem(
        "Functions", "AutoSelectChampionBot", [])
    autoSelectChampionSup = ConfigItem(
        "Functions", "AutoSelectChampionSup", [])

    enableAutoBanChampion = ConfigItem(
        "Functions", "EnableAutoBanChampion", False, BoolValidator())
    autoBanChampion = ConfigItem(
        "Functions", "AutoBanChampion", [])
    autoBanChampionTop = ConfigItem(
        "Functions", "AutoBanChampionTop", [])
    autoBanChampionJug = ConfigItem(
        "Functions", "AutoBanChampionJug", [])
    autoBanChampionMid = ConfigItem(
        "Functions", "AutoBanChampionMid", [])
    autoBanChampionBot = ConfigItem(
        "Functions", "AutoBanChampionBot", [])
    autoBanChampionSup = ConfigItem(
        "Functions", "AutoBanChampionSup", [])

    autoBanDelay = RangeConfigItem(
        "Functions", "AutoBanDelay", 0, RangeValidator(0, 25))
    pretentBan = ConfigItem("Functions", "PrententBan", False, BoolValidator())

    autoAcceptCeilSwap = ConfigItem(
        "Functions", "AutoAcceptCeilSwap", False, BoolValidator())
    autoAcceptChampTrade = ConfigItem(
        "Functions", "AutoAcceptChampTrade", False, BoolValidator())

    lastNoticeSha = ConfigItem("Other", "LastNoticeSha", "")

    # 公告小红点已经点开过的版本号。
    # 和 lastNoticeSha 分工：公告看内容是不是新的（sha 变了），
    # 版本看「这个远端版本我有没有点开过」—— 用户看过但没更新，
    # 下次启动不该再亮一个新版本红点。
    lastSeenUpdate = ConfigItem("Other", "LastSeenUpdate", "")

    # 首启安全说明已经弹到第几版（和 SAFETY_NOTICE_VERSION 比大小决定要不要弹）。
    # 不加 validator：老配置里没这个键时读出来是 0，正好等于「从没弹过」
    safetyNoticeVersion = ConfigItem("Other", "SafetyNoticeVersion", 0)

    enableCloseToTray = ConfigItem(
        "General", "EnableCloseToTray", None, OptionsValidator([None, True, False]))

    searchHistory = ConfigItem(
        "Other", "SearchHistory", ""
    )

    enableGameStartMinimize = ConfigItem("General",
                                         "EnableGameStartMinimize", False,
                                         BoolValidator())

    # 在线检查 GitHub Releases。现在改为"离线更新包"为主, 默认关掉,
    # 免得每次启动都去请求一个不存在的仓库
    enableCheckUpdate = ConfigItem("General",
                                   "EnableCheckUpdate", False,
                                   BoolValidator())

    # 独立版（打包成 exe 发出去）默认记 INFO：测试用户遇到问题只会说「用不了」，
    # 日志里得先有东西可看。源码开发保持 ERROR，免得本地日志刷得飞快
    logLevel = OptionsConfigItem(
        "General", "LogLevel", 20 if getattr(sys, 'frozen', False) else 40,
        OptionsValidator([10, 20, 30, 40]), restart=True)

    enableGithubProxy = ConfigItem(
        "General", "EnableGithubProxy", False, BoolValidator())
    githubProxyAddr = ConfigItem(
        "General", "GithubProxyAddr", "127.0.0.1:10809")

    enableOpggProxy = ConfigItem(
        "General", "EnableOpggProxy", False, BoolValidator(), restart=True)
    opggProxyAddr = ConfigItem(
        "General", "OpggProxyAddr", "127.0.0.1:10809")

    # 默认看国服数据（101 数据站）；老配置里存过 kr/global 的保持原样。
    # 不加 restart=True：国服走 101、外服走 OP.GG，只是换个接口，改完立刻生效。
    # 带上它会在每次切地区时弹「重启后生效」，而 BP 期间切数据源恰恰是最常见的操作
    opggRegion = ConfigItem("Functions", "OpggRegion", "cn",
                            OptionsValidator(["cn", "kr", "global"]))
    opggTier = ConfigItem("Functions", "OpggTier", "emerald_plus", OptionsValidator([
        "ibsg", "gold_plus", "platinum_plus", "emerald_plus", "diamond_plus", "master", "master_plus", "grandmaster", "challenger"
    ]))
    opggPosition = ConfigItem("Functions", "OpggPosition", "MID", OptionsValidator([
        "TOP", "JUNGLE", "MID", "ADC", "SUPPORT"]))

    # BP 对位浮窗：默认开；位置存相对客户端左上角的偏移（基准像素）
    bpOverlayEnabled = ConfigItem(
        "Functions", "BpOverlayEnabled", True, BoolValidator())
    bpOverlayCollapsed = ConfigItem(
        "Functions", "BpOverlayCollapsed", False, BoolValidator())
    bpOverlayOffset = ConfigItem("Functions", "BpOverlayOffset", "")
    # 2.2.44 把浮窗从「一块面板」换成了「5 张卡」，宽度从 360 变成 1314。
    # 旧偏移是按老尺寸记的，照搬会把窗口甩到客户端外面，所以要能识别并丢弃。
    bpOverlayOffsetSchema = ConfigItem(
        "Functions", "BpOverlayOffsetSchema", 0, RangeValidator(0, 99))

    # 复盘页的小地图浮窗：几何存成 "x,y,w,h"（屏幕坐标），可以拖到主窗口外面
    reviewMapGeometry = ConfigItem("Functions", "ReviewMapGeometry", "")
    # 主窗口拖动时小地图要跟着走，所以真正记的是「相对主窗口的偏移」：
    # dx,dy,w,h。老版本只存了绝对坐标，读不到偏移时回落到上面那项。
    reviewMapOffset = ConfigItem("Functions", "ReviewMapOffset", "")

    enableReserveGameinfo = ConfigItem(
        "Functions", "EnableReserveGameinfo", False, BoolValidator())

    enableSilent = ConfigItem(
        "General", "EnableSilent", False, BoolValidator())

    # 开机自启: 默认关。只写 HKCU 的 Run 项, 不需要管理员权限
    enableAutoStart = ConfigItem(
        "General", "EnableAutoStart", False, BoolValidator())

    # 默认窗口 1280x826：和 setMinimumSize 的最小宽对齐。原来是 1134x826，
    # 那边抬到 1280 之后如果这里还留 1134，窗口一启动就会被最小尺寸硬撑到 1280
    windowSize = ConfigItem("Personalization", "WindowSize", QSize(
        1280, 826), None, QSizeSerializer())

    enableAutoHonor = ConfigItem(
        "Functions", "EnableAutoHonor", False, BoolValidator())

    autoHonorCategory = ConfigItem(
        "Functions", "AutoHonorCategory", "随机",
        OptionsValidator(["随机", "心态良好", "指挥有方", "操作亮眼"]))

    enableAutoPlayAgain = ConfigItem(
        "Functions", "EnableAutoPlayAgain", False, BoolValidator())

    autoPlayAgainDelay = RangeConfigItem(
        "Functions", "AutoPlayAgainDelay", 3, RangeValidator(0, 30))

    enableAutoSetSpells = ConfigItem(
        "Functions", "EnableAutoSetSpells", False, BoolValidator())

    autoSetSummonerSpell = ConfigItem(
        "Functions", "AutoSetSummonerSpell", [54, 54])

    autoSetSummonerSpellTop = ConfigItem(
        "Functions", "AutoSetSummonerSpellTop", [54, 54])
    autoSetSummonerSpellJug = ConfigItem(
        "Functions", "AutoSetSummonerSpellJug", [54, 54])
    autoSetSummonerSpellMid = ConfigItem(
        "Functions", "AutoSetSummonerSpellMid", [54, 54])
    autoSetSummonerSpellBot = ConfigItem(
        "Functions", "AutoSetSummonerSpellBot", [54, 54])
    autoSetSummonerSpellSup = ConfigItem(
        "Functions", "AutoSetSummonerSpellSup", [54, 54])

    # 对局信息页「按队列过滤战绩」的方式：
    #   auto   = 跟随本局（打排位只看排位、打乱斗只看乱斗）—— 默认
    #   all    = 不过滤
    #   ranked = 只看排位（单双 + 灵活）
    #   aram   = 只看大乱斗（450 / 2400 / 2450 同族）
    #   custom = 走下面 queueFilter 那套细配规则
    gameInfoQueueFilter = OptionsConfigItem(
        "Functions", "GameInfoQueueFilter", "auto",
        OptionsValidator(["auto", "all", "ranked", "aram", "custom"]))

    # 细配规则：键是**本局**队列号，值是「只看这些队列」。只有
    # gameInfoQueueFilter == "custom" 时才生效，否则一律按上面那五档走
    queueFilter = ConfigItem("Functions", "QueueFilter", {
        "420": [],
        "430": [],
        "440": [],
        "450": [],
        "480": [],
    }, QueueFilterValidator())


YEAR = 2023
AUTHOR = "gyw10086"
VERSION = "2.5.3"
BETA = None

# 首启安全说明的版本号：**加一条说明就把这个数 +1**，老用户下次启动会再看到一次
SAFETY_NOTICE_VERSION = 1

# 更新源: 换成自己的仓库, 客户端直接从 GitHub Releases 取最新版
GITHUB_USER = "gyw10086"
GITHUB_REPO = "MMO-Trainer"
FEEDBACK_URL = f"https://github.com/{GITHUB_USER}/{GITHUB_REPO}/issues"
GITHUB_URL = f"https://github.com/{GITHUB_USER}/{GITHUB_REPO}"
# 手动下载兜底: Releases 页 (自动更新失败时给用户点这里)
RELEASES_URL = f"{GITHUB_URL}/releases/latest"

# ── 用户数据放哪 ────────────────────────────────────────────────────────────
# 优先「程序目录下的 userdata\」：这是「解压即用」该有的样子 —— 配置、日志、
# 胜点档案、补丁缓存全跟着程序走，换盘 / 拷到另一台机器 / 丢进移动硬盘都不会
# 丢，而且一个字节都不往 C 盘写。
#
# 两种情况例外：
#   * 源码工作副本（目录里有 .git）：绝不往仓库里写用户数据 —— 开发机跑一次
#     测试就会污染工作副本。仍然用 %APPDATA%\Seraphine。
#   * 程序目录写不了（放在 Program Files、写保护的 U 盘）：自动退回 %APPDATA%。
#
# 名字用 userdata 而不是 data：仓库里已经有一个 data/（数据仓的 update.json /
# patch_notes.json，是被 git 跟踪的文件），同名会让「用户的配置」和「发布的数据」
# 混成一件事。
DATA_DIR_NAME = 'userdata'


def _canWrite(folder: str) -> bool:
    """真写一下再删掉 —— 只看 os.access 在 Windows 上不可靠（UAC 虚拟化会让你以为能写）"""
    probe = os.path.join(folder, '.write-test')

    try:
        os.makedirs(folder, exist_ok=True)

        with open(probe, 'w', encoding='utf-8') as f:
            f.write('')

        os.remove(probe)
        return True
    except OSError:
        return False


def _legacyPath() -> str:
    """老位置：%APPDATA%\\Seraphine（0.x 到 2.2.60 一直在这儿）"""
    base = os.getenv('APPDATA') or os.path.expanduser('~')

    return os.path.join(base, 'Seraphine')


def _programDir() -> str:
    """程序根目录（main.py 所在的那一层）"""
    # app/common/config.py -> app/common -> app -> 根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _migrateTo(legacy: str, portable: str):
    """第一次切到绿色版时，把老位置的数据搬过来，别让用户以为配置丢了

    只搬顶层的 `*.json`（config.json / lp_history.json / players.json /
    positions.json / ChampionAlias.json / patch_notes.json …）。
    不搬 log/、temp/、update.zip：日志和下载缓存没必要跟着走，程序目录也不该
    被它们撑大；update.zip 更是待安装的包，搬过去会被当成新包又装一次。
    """
    if os.path.abspath(legacy) == os.path.abspath(portable):
        return

    if not os.path.isdir(legacy):
        return

    # 已经有 config.json 说明这份 userdata\ 是活的，别再覆盖
    if os.path.exists(os.path.join(portable, 'config.json')):
        return

    for name in os.listdir(legacy):
        src = os.path.join(legacy, name)
        dst = os.path.join(portable, name)

        # 白名单：只认顶层 *.json —— 目录（log/ temp/）与 update.zip 天然被挡掉
        if not name.lower().endswith('.json') or not os.path.isfile(src):
            continue

        if os.path.exists(dst):
            continue

        try:
            shutil.copy2(src, dst)
        except OSError:
            pass


def _localPath(program: str = None, legacy: str = None) -> str:
    """算出用户数据目录

    `program` / `legacy` 只为测试留的口子（省得测试去 patch `__file__`），
    正常调用不传。
    """
    legacy = legacy or _legacyPath()
    program = program or _programDir()

    if os.path.isdir(os.path.join(program, '.git')):
        return legacy

    portable = os.path.join(program, DATA_DIR_NAME)

    if _canWrite(portable):
        _migrateTo(legacy, portable)
        return portable

    return legacy


# 配置目录：绿色版是 <程序目录>\data，否则沿用 %APPDATA%\Seraphine
# （老用户的标签/遇见记录/设置才不会丢）
LOCAL_PATH = _localPath()

# 是不是「绿色版」：数据就在程序目录里（日志等也要跟着放进去，别一半在
# userdata、一半在程序根上，用户找日志会找两处）
PORTABLE = os.path.abspath(LOCAL_PATH) == os.path.abspath(
    os.path.join(_programDir(), DATA_DIR_NAME))

cfg = Config()
# 新装默认深色：只改「默认值」，老用户 config.json 里已经存了 themeMode，
# load() 会用存的值覆盖，不会被这次改动影响
cfg.themeMode.value = Theme.DARK
qconfig.load(f"{LOCAL_PATH}\\config.json", cfg)
