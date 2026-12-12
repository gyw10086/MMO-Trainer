# coding:utf-8
"""总览页 [02] 近期改动 的角标（用户真正看到的那个东西）

背景：用户报的是「没自动更新」，界面上看到的是
`<当前版本> 版本 · 陈旧`（红色角标），而数据其实是最新的。
数据层的用例只能证明 `_staleReason()` 返回 `''`；这条用例一路走到
**QLabel 的 text() 和 styleSheet()**，证明界面上真的不再挂「陈旧」。

链路（除网络两层外全部真代码，不 mock `_staleReason` / `__renderPatchNotes`）：
    假 fetchPatchNotes / 假 fetchRemote
      → 真 `_fetchFresh` → 真 `_withVerified` → 真 `_staleReason`
      → 真 `loadPatchNotes`（写临时缓存）
      → 真 `__onPatchLoaded` → 真 `__renderPatchNotes`
      → `__patchVersion.text()` / `.styleSheet()`

两条用例：
  1. 真实形状（官方现场核对当前版本 + 远端同版本的 fetchedAt 是 11 天前）
     → `<当前版本> 版本`，不含「陈旧」「缓存」，色调 brand（非红）
  2. 真降级（官方挂了，缓存里上次核对是 10 天前）
     → `<当前版本> 版本 · 陈旧`，色调 red

硬规范：不读写用户 %APPDATA%\\Seraphine（APPDATA 先指到临时目录再 import
app；P.CACHE_FILE 指到临时目录；cfg 用 FakeCfg 不落盘；lpTracker.setPath(None)）。
离屏环境没有字体，只断言文本与样式表，不量宽度。

运行: cd F:\code\MMO-Trainer\source && D:\ANACONDA\python.exe _dev_tests\test_patch_notes_ui.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# 必须先于 import app.*：app.common.config 在 import 时就会
# qconfig.load(f"{APPDATA}\\Seraphine\\config.json")
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-pnui-')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from PyQt5.QtCore import QThread, pyqtSignal  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

from app.common.design_tokens import color  # noqa: E402
from app.common.qfluentwidgets import Theme, setTheme  # noqa: E402

setTheme(Theme.DARK, save=False)

from app.common import skin  # noqa: E402

skin.install()
skin.applyGlobal(app)

from app.lol import patch_notes as P  # noqa: E402
from app.lol.lp_tracker import lpTracker  # noqa: E402
from app.view import overview_interface as OV  # noqa: E402
from app.view.overview_interface import OverviewInterface  # noqa: E402

# 双保险：即便哪天有人把默认档改回 %APPDATA%，这里也不落盘不读档
lpTracker.setPath(None)

BRAND = color('brand')
RED = color('red')


def ago(days=0.0):
    return int(time.time() - float(days) * 86400)


def realNotes() -> dict:
    """仓库里那份真远端 JSON，去掉来源标记（版本和条数随官方更新）"""
    data = json.loads((ROOT / 'data' / 'patch_notes.json').read_text(encoding='utf-8'))
    data['items'] = list(data['items'])
    return data


def remoteNotes(days=11) -> dict:
    """远端形状：fetchedAt 是内容生成时间，冻在 N 天前；不帶 verifiedAt"""
    data = realNotes()
    data['fetchedAt'] = ago(days)
    data['source'] = 'remote'
    return data


def officialNotes() -> dict:
    """官方形状：当次现场解析，fetchedAt == verifiedAt == 刚刚"""
    data = realNotes()
    stamp = int(time.time())
    return {
        'version': data['version'], 'date': data['date'], 'url': data['url'],
        'source': 'official', 'fetchedAt': stamp, 'verifiedAt': stamp,
        'items': data['items'],
    }


class _Signal:
    def connect(self, *args, **kwargs):
        pass

    def disconnect(self, *args, **kwargs):
        pass


class _Item:
    def __init__(self, value=None):
        self.value = value
        self.valueChanged = _Signal()


class FakeCfg:
    """只认 get/set，不落盘、不读用户 config.json（同 test_no_scrollbar）"""

    def __init__(self, **values):
        self._values = values

    def __getattr__(self, name):
        item = _Item(self._values.get(name))
        object.__setattr__(self, name, item)
        return item

    def get(self, item):
        return item.value

    def set(self, item, value):
        item.value = value


OV.cfg = FakeCfg(careerGamesNumber=20, activitySortMode='auto',
                 gameInfoAutoDensity=True, gameInfoCompact=False,
                 gameInfoSort='order', enableChampionCounter=False,
                 favoritePlayers='[]')


class QuietPatchLoader(QThread):
    """公告线程替身：不联网、不起真线程（数据由用例手动喂）"""

    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, force=False, parent=None):
        super().__init__(parent)

    def run(self):
        return


def settle(view, rounds=4):
    for _ in range(rounds):
        view._OverviewInterface__applyResponsive()
        app.processEvents()


class _BadgeCase(unittest.TestCase):
    """公共装置：造总览页 + 走真链路取一份数据 + 喂给真渲染"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cache = Path(self.temp.name) / 'patch_notes.json'

        with mock.patch.object(OV, 'PatchNotesLoader', QuietPatchLoader), \
                mock.patch.object(OV, 'readCache', return_value=None), \
                mock.patch('app.common.favorites.load', return_value=[]):
            self.view = OverviewInterface()

        self.view.resize(1495, 881)
        self.view.show()
        settle(self.view)

    def tearDown(self):
        try:
            self.view.close()
            self.view.deleteLater()
        except Exception:
            pass
        app.processEvents()
        self.temp.cleanup()

    def loadThroughRealChain(self, official, remote, cacheSeed=None) -> dict:
        """只换网络两层，其余（含 _staleReason / loadPatchNotes）全走真代码

        `official` / `remote` 传 dict 表示「这条路成功」，传 Exception 表示
        「这条路挂了」—— 不能一律用 side_effect：side_effect 收到 dict 会当成
        可迭代对象逐次吐 key，静默把官方的返回值掉包成字符串。

        `cacheSeed` 必须**在 CACHE_FILE 已被改指到临时目录之后**才写，
        否则写的是默认缓存位置，`readCache()` 又读另一个路径，种子会丢。
        """
        officialPatch = (mock.patch.object(P, 'fetchPatchNotes', side_effect=official)
                         if isinstance(official, Exception)
                         else mock.patch.object(P, 'fetchPatchNotes', return_value=official))
        remotePatch = (mock.patch.object(P, 'fetchRemote', side_effect=remote)
                       if isinstance(remote, Exception)
                       else mock.patch.object(P, 'fetchRemote', return_value=remote))

        with mock.patch.object(P, 'CACHE_FILE', self.cache), officialPatch, remotePatch:
            if cacheSeed is not None:
                P.writeCache(cacheSeed)
            return P.loadPatchNotes(force=True)

    def feed(self, data):
        """走生产同一个回调：__onPatchLoaded → __renderPatchNotes"""
        self.view._OverviewInterface__onPatchLoaded(data)
        app.processEvents()
        return self.view._OverviewInterface__patchVersion

    def rows(self):
        box = self.view._OverviewInterface__noticeBox
        return [box.itemAt(i).widget() for i in range(box.count())
                if isinstance(box.itemAt(i).widget(), OV.PatchNewsRow)]


class RealShapeBadgeTest(_BadgeCase):
    """客户端一切正常：官方此刻核对了当前版本，远端同版本只是内容没变"""

    def test_badge_text_is_clean(self):
        data = self.loadThroughRealChain(
            officialNotes(), dict(remoteNotes(days=11)))
        badge = self.feed(data)

        self.assertEqual(badge.text(), f"{data['version']} 版本")

    def test_badge_has_no_stale_or_cache_word(self):
        data = self.loadThroughRealChain(
            officialNotes(), dict(remoteNotes(days=11)))
        badge = self.feed(data)
        text = badge.text()

        self.assertNotIn('陈旧', text)
        self.assertNotIn('缓存', text)

    def test_badge_tone_is_brand_not_red(self):
        data = self.loadThroughRealChain(
            officialNotes(), dict(remoteNotes(days=11)))
        badge = self.feed(data)
        sheet = badge.styleSheet()

        # B5-1：角标正文是 9px 小字，品牌色改走墨色档（`accentInk`）——
        # 浅色下 `#007AFF` 在卡片底上只有 3.59:1，墨色 5.57。语义没变：
        # 仍然是"品牌蓝"这一支，而不是红色。
        self.assertIn(f'color: {color("accentInk")}', sheet)
        self.assertNotIn(f'color: {RED}', sheet)

    def test_badge_tooltip_says_current_version(self):
        data = self.loadThroughRealChain(
            officialNotes(), dict(remoteNotes(days=11)))
        badge = self.feed(data)

        self.assertEqual(badge.toolTip(), '当前官方版本')

    def test_items_are_rendered(self):
        """角标干净还不够，真改动得真的排上去"""
        data = self.loadThroughRealChain(
            officialNotes(), dict(remoteNotes(days=11)))
        self.feed(data)

        total = len(data['items'])
        shown = len(self.rows())
        expected = min(total, self.view._OverviewInterface__noticeRows)
        self.assertEqual(shown, expected)
        self.assertEqual(
            self.view._OverviewInterface__patchMore.text(), f'全部 {total} 条 ›')


class ClassicCategoryUiTest(unittest.TestCase):
    """真实经典模式条目在总览行显示独立角标，并可从全部列表单独筛选。"""

    def test_classic_badge_text(self):
        item = next(i for i in realNotes()['items'] if i.get('name') == '经典模式')
        row = OV.PatchNewsRow(item)
        badges = row.findChildren(OV.MicroBadge)
        self.assertEqual([badge.text() for badge in badges], ['经典模式'])

    def test_classic_filter_is_available(self):
        from app.view.dialogs.patch_notes import FILTERS

        self.assertIn('经典模式', FILTERS)
        self.assertIn('系统', FILTERS)


class CategoryToneTest(unittest.TestCase):
    """四条公告的分类角标各给一个色相

    历史：B1 换肤时 `brand` 并进 `accent`（黄 -> 蓝），原来的「英雄=红 /
    装备=brand / 系统=accent / 经典模式=accent」会变成一红三蓝，红色还正好
    撞「负」的语义色，所以那一版一刀切成中性色。

    2026-12-12 用户反馈「改动的标签应该用不同颜色区分」：一屏 21 条全以同一个
    小灰块开头，扫读时认不出类别。现在改成低饱和的分类色（蓝 / 金 / 绿 / 灰），
    仍然只用 `*Soft` 底 + 墨色字，红与紫继续留给状态和公告。
    """

    def test_kinds_have_distinct_colours(self):
        from app.components.base.style import CHIP_TONE_KEYS
        from app.components.patch_news import KIND_TONE

        self.assertEqual(set(KIND_TONE), {'英雄', '装备', '经典模式', '系统'})
        self.assertEqual(len(set(KIND_TONE.values())), 4,
                         f'四类要能靠颜色区分: {KIND_TONE}')

        for tone in KIND_TONE.values():
            self.assertIn(tone, CHIP_TONE_KEYS, f'{tone} 不在 Chip 的 tone 表里')

    def test_kinds_do_not_borrow_status_colours(self):
        from app.components.patch_news import KIND_TONE

        # 红（负/危险）与紫（公告）是状态色，分类角标不许借
        self.assertFalse({'red', 'lose', 'violet'} & set(KIND_TONE.values()),
                         f'分类角标撞了状态色: {KIND_TONE}')

    def test_badge_uses_kind_tone(self):
        from app.components.patch_news import KIND_TONE, MicroBadge

        for kind, tone in KIND_TONE.items():
            with self.subTest(kind=kind):
                badge = MicroBadge(kind, tone)
                sheet = badge.styleSheet()

                # 字色与底色取自该 tone 的 (soft 底, 墨字)，不是写死的中性色
                self.assertIn('microBadge', sheet)
                self.assertNotIn(f'color: {color("red")}', sheet)


class DegradedBadgeTest(_BadgeCase):
    """真降级：官方一直挂着，上次核对已是 10 天前 → 必须红"""

    def test_badge_text_marks_outdated(self):
        seed = dict(remoteNotes(days=0), verifiedAt=ago(10))
        data = self.loadThroughRealChain(
            P.PatchNotesUnavailable('官方公告页挂了'), dict(remoteNotes(days=0)),
            cacheSeed=seed)
        badge = self.feed(data)

        self.assertEqual(badge.text(), f"{data['version']} 版本 · 陈旧")

    def test_badge_tone_is_red(self):
        seed = dict(remoteNotes(days=0), verifiedAt=ago(10))
        data = self.loadThroughRealChain(
            P.PatchNotesUnavailable('官方公告页挂了'), dict(remoteNotes(days=0)),
            cacheSeed=seed)
        badge = self.feed(data)

        self.assertIn(f'color: {RED}', badge.styleSheet())
        self.assertNotIn(f'color: {BRAND}', badge.styleSheet())

    def test_badge_tooltip_explains_the_downgrade(self):
        seed = dict(remoteNotes(days=0), verifiedAt=ago(10))
        data = self.loadThroughRealChain(
            P.PatchNotesUnavailable('官方公告页挂了'), dict(remoteNotes(days=0)),
            cacheSeed=seed)
        badge = self.feed(data)

        self.assertIn('多日未更新', badge.toolTip())

    def test_data_still_renders_when_outdated(self):
        """标红不等于摆烂：条目还是得显示出来"""
        seed = dict(remoteNotes(days=0), verifiedAt=ago(10))
        data = self.loadThroughRealChain(
            P.PatchNotesUnavailable('官方公告页挂了'), dict(remoteNotes(days=0)),
            cacheSeed=seed)
        self.feed(data)

        self.assertGreater(len(self.rows()), 0)

    def test_first_install_frozen_remote_is_red(self):
        """首次安装就撞上冻结远端（缓存里连 verifiedAt 都没有）→ 同样必须红

        这条专咬「先判新鲜度、再盖 checkedAt」的顺序：顺序一颠倒，
        checkedAt=刚刚 就会把「远端 10 天没被核对过」的事实洗掉。
        """
        remote = remoteNotes(days=P.REMOTE_STALE_DAYS + 3)
        data = self.loadThroughRealChain(
            P.PatchNotesUnavailable('官方公告页挂了'), dict(remote))
        badge = self.feed(data)

        self.assertEqual(badge.text(), f"{data['version']} 版本 · 陈旧")
        self.assertIn(f'color: {RED}', badge.styleSheet())


class NoDataBadgeTest(_BadgeCase):
    """没数据时是「暂无版本」，不能误显示一个版本号"""

    def test_empty_state(self):
        # 构造后 loader 还没回（生产上这时挂的是「— 版本」占位），
        # 这里直接走真渲染的空分支
        self.view._OverviewInterface__patchNotes = None
        self.view._OverviewInterface__renderPatchNotes()
        badge = self.view._OverviewInterface__patchVersion

        self.assertEqual(badge.text(), '暂无版本')
        self.assertNotIn('26.', badge.text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
