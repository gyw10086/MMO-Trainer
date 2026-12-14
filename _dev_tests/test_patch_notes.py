# coding:utf-8
"""版本改动模块的离线测试

不依赖真实网络：解析用抓下来的公告 HTML 片段，缓存/降级用 mock。
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

# 硬规范：不读写用户 %APPDATA%\Seraphine（config / positions / lp_history /
# patch_notes 全在里头）。这条必须先于任何 app.* 的 import —— app.common.config
# 在 import 时就 qconfig.load(...\Seraphine\config.json)。
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='mmot-pn-')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app.lol import patch_notes as P  # noqa: E402

SAMPLE = '''
<div class="article" id="article">
<h3><strong>版本要闻</strong></h3><p>皮肤上架</p>
<h3><strong>英雄</strong></h3>
<h4 style="text-align: left;"><img src="a.jpg" width="60" /><em>黑暗之女 安妮</em></h4>
<blockquote><p>安妮最近表现低迷。</p></blockquote>
<p><img src="b.jpg" width="30" />R - 提伯斯之怒<br />
提伯斯生命值：1150 - 3500 (随英雄等级提升) (+50%法术强度) &rArr; 1275 - 4000 (随英雄等级提升) (+50%法术强度) (+150%额外生命值)</p>
<h4><em>沙漠皇帝 阿兹尔</em></h4>
<blockquote><p>给他一些关照。</p></blockquote>
<p>基础属性<br />攻击距离：525 &rArr; 550</p>
<h3><strong>装备</strong></h3>
<h4><em>电震涡流剑</em></h4>
<p>唯一被动-苍穹<br />额外伤害： [9% || 7%]目标当前生命值 &rArr; [8% || 6%]目标当前生命值</p>
<h3><strong>海克斯大乱斗</strong></h3>
<p>英雄</p><p>布兰德</p><p>承受伤害：110% &rArr; 105%</p>
<h3><strong>即将到来的皮肤和炫彩</strong></h3><p>新皮肤</p>
</div>
'''


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.items = P._entries('26.23', '2026-11-18', 'https://x', SAMPLE)

    def test_three_kinds(self):
        kinds = {item['kind'] for item in self.items}
        self.assertEqual(kinds, {'英雄', '装备', '系统'})

    def test_hero_title_has_skill_and_change(self):
        annie = next(i for i in self.items if i['name'] == '安妮')
        # 技能只保留 Q/W/E/R 标记（设计稿「亚索：Q 基础伤害」的写法）
        self.assertTrue(annie['title'].startswith('安妮：R '), annie['title'])
        self.assertIn('1150 → 1275', annie['title'])
        self.assertNotIn('·', annie['title'])

    def test_item_title(self):
        item = next(i for i in self.items if i['kind'] == '装备')
        self.assertIn('电震涡流剑', item['title'])
        self.assertIn('9% → 8%', item['title'])

    def test_system_title_has_name(self):
        system = next(i for i in self.items if i['kind'] == '系统')
        self.assertIn('布兰德', system['title'])
        self.assertIn('110% → 105%', system['title'])

    def test_no_html_left(self):
        for item in self.items:
            self.assertNotIn('<', item['title'])
            self.assertNotIn('&', item['title'])

    def test_skin_section_skipped(self):
        names = {item['name'] for item in self.items}
        self.assertNotIn('即将到来的皮肤和炫彩', names)

    def test_empty_body(self):
        self.assertEqual(P._entries('1.0', '', '', '<div class="article"></div>'), [])


class ClassicModeCategoryTest(unittest.TestCase):
    """经典模式必须有独立分类，不能只写在标题里、角标却显示系统。"""

    BODY = '''
    <h3><strong>经典模式</strong></h3>
    <p>厄加特</p><p>普攻弹体速度：1300 → 1600</p>
    <h3><strong>海克斯大乱斗</strong></h3>
    <p>布兰德</p><p>承受伤害：110% → 105%</p>
    <h3><strong>英雄</strong></h3>
    <h4><em>黑暗之女 安妮</em></h4>
    <p>R - 提伯斯之怒<br />提伯斯生命值：1150 → 1275</p>
    '''

    def test_classic_section_is_classic_even_when_hero_is_named(self):
        items = P._entries('26.23', '', '', self.BODY)
        classic = next(i for i in items if i['name'] == '经典模式')
        self.assertEqual(classic['kind'], '经典模式')
        self.assertIn('1300 → 1600', classic['title'])

    def test_classic_mention_in_system_detail_stays_system(self):
        body = ('<h3><strong>BUG修复及品质级改动</strong></h3>'
                '<p>修复了经典模式厄加特普攻弹体速度异常的问题。</p>')
        items = P._entries('26.23', '', '', body)
        self.assertEqual(items[0]['kind'], '系统')

    def test_other_system_and_hero_categories_are_unchanged(self):
        items = P._entries('26.23', '', '', self.BODY)
        self.assertEqual(next(i for i in items if i['name'] == '海克斯大乱斗')['kind'], '系统')
        self.assertEqual(next(i for i in items if i['name'] == '安妮')['kind'], '英雄')

    def test_existing_repo_classic_item_is_corrected(self):
        data = json.loads((ROOT / 'data' / 'patch_notes.json').read_text(encoding='utf-8'))
        classic = next(i for i in data['items'] if i.get('name') == '经典模式')
        self.assertEqual(classic['kind'], '经典模式')

    def test_classic_title_names_the_hero_and_attribute(self):
        """真实公告的形状：分类标题 + 英雄名 + 说明段落 + 基础属性 + 数值行。

        只取上一行会把英雄名丢掉，拼出「经典模式：普攻弹体速度 1300 → 1600」，
        读起来像经典模式自己改了个速度。标题必须说清是哪个英雄的哪项属性。
        """
        body = '''
        <h3><strong>经典模式</strong></h3>
        <blockquote><p>经典模式的最后一个版本将为表现不佳的厄加特带来一些增强。</p></blockquote>
        <h4><em>英雄</em></h4>
        <p><strong>厄加特</strong></p>
        <blockquote><p>厄加特是团队最近发布的新阵容中，唯一在主要位置表现远低于预期的英雄。</p></blockquote>
        <p><strong>基础属性<br />&nbsp;&nbsp;</strong>普攻弹体速度：1300 → 1600</p>
        <h4><em>BUG修复</em></h4>
        <p>修复了一个BUG，该BUG曾导致：亚托克斯的【黑暗之跃】在被定身时仍可施放。</p>
        '''
        classic = next(i for i in P._entries('26.24', '', '', body)
                       if i['name'] == '经典模式')
        self.assertIn('厄加特', classic['title'])
        self.assertIn('基础属性', classic['title'])
        self.assertIn('1300 → 1600', classic['title'])
        self.assertTrue(classic['title'].startswith('经典模式：厄加特'))

    def test_classic_skill_letters_stay_marked(self):
        """`Q - 酸蚀猎手` 这种技能行也要把 Q 保留在标题里"""
        body = '''
        <h3><strong>经典模式</strong></h3>
        <h4><em>英雄</em></h4>
        <p><strong>厄加特</strong></p>
        <p><strong>Q - 酸蚀猎手<br />&nbsp;&nbsp;</strong>冷却时间：8 → 6</p>
        '''
        classic = next(i for i in P._entries('26.24', '', '', body)
                       if i['name'] == '经典模式')
        self.assertIn('厄加特', classic['title'])
        self.assertIn('Q', classic['title'])
        self.assertIn('8 → 6', classic['title'])

    def test_refresh_script_uses_the_same_category(self):
        import importlib.util

        script = ROOT / 'tools' / 'refresh_patch_notes.py'
        spec = importlib.util.spec_from_file_location('refresh_patch_notes', script)
        refresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(refresh)
        clientItems = P._entries('26.23', '', '', self.BODY)
        refreshItems = refresh._entries('26.23', '', '', self.BODY)
        self.assertEqual(refreshItems, clientItems)


class DiffPairTest(unittest.TestCase):
    def test_series_picks_first_change(self):
        self.assertEqual(
            P._diffPair('伤害：80 / 120 / 160 → 80 / 125 / 170'), '120 → 125')

    def test_series_to_single_value(self):
        self.assertEqual(P._diffPair('法力值：45 / 50 / 55 / 60 / 65 → 45'), '45…65 → 45')

    def test_single_side_series(self):
        self.assertEqual(P._diffPair('冷却时间：225 → 225 / 225 / 150'), '225 → 150')

    def test_no_arrow(self):
        self.assertEqual(P._diffPair('没有数值'), '')

    def test_identical(self):
        self.assertEqual(P._diffPair('伤害：10 → 10'), '10 → 10')


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cache = Path(self.temp.name) / 'patch.json'
        self.patcher = mock.patch.object(P, 'CACHE_FILE', self.cache)
        self.patcher.start()

        # 这一组测的是缓存本身，把远端那一路按住，免得真的去 GitHub 拿数据
        self.remote = mock.patch.object(P, 'fetchRemote', return_value=None)
        self.remote.start()

    def tearDown(self):
        self.remote.stop()
        self.patcher.stop()
        self.temp.cleanup()

    def test_write_then_read(self):
        P.writeCache({'version': '26.23', 'items': [{'title': 'x'}], 'fetchedAt': 1})
        self.assertEqual(P.readCache()['version'], '26.23')

    def test_read_missing(self):
        self.assertIsNone(P.readCache())

    def test_read_broken_json(self):
        self.cache.write_text('{not json', encoding='utf-8')
        self.assertIsNone(P.readCache())

    def test_network_failure_without_cache_raises(self):
        with mock.patch.object(P, 'fetchPatchNotes', side_effect=P.PatchNotesUnavailable('boom')):
            with self.assertRaises(P.PatchNotesUnavailable):
                P.loadPatchNotes(force=True)

    def test_network_failure_with_cache_marks_stale(self):
        P.writeCache({'version': '26.22', 'items': [{'title': 'x'}], 'fetchedAt': 0})
        with mock.patch.object(P, 'fetchPatchNotes', side_effect=RuntimeError('offline')):
            data = P.loadPatchNotes(force=True)
        self.assertTrue(data['stale'])
        self.assertEqual(data['version'], '26.22')

    def test_fresh_cache_skips_network(self):
        import time
        P.writeCache({'version': '26.23', 'items': [{'title': 'x'}],
                      'fetchedAt': int(time.time())})
        with mock.patch.object(P, 'fetchPatchNotes') as fetch:
            data = P.loadPatchNotes()
        fetch.assert_not_called()
        self.assertFalse(data['stale'])


def note(version='26.23', fetchedAt=1000, items=None, **extra):
    data = {
        'version': version,
        'date': '2026-11-18',
        'url': 'https://lol.qq.com/x.html',
        'fetchedAt': fetchedAt,
        'items': items if items is not None else [
            {'kind': '英雄', 'name': '安妮', 'title': '安妮：R 伤害 1 → 2'},
        ],
    }
    data.update(extra)
    return data


def ago(days=0):
    """`days` 天前的时间戳"""
    return int(time.time() - float(days) * 86400)


class RemoteSourceTest(unittest.TestCase):
    """远端成品 JSON：校验 + 与官方页的取舍"""

    def test_version_key(self):
        self.assertEqual(P._versionKey('26.23'), (26, 23))
        self.assertEqual(P._versionKey(' 9.1 '), (9, 1))
        self.assertEqual(P._versionKey(''), (0, 0))
        self.assertEqual(P._versionKey('v26.23'), (0, 0))
        self.assertEqual(P._versionKey(None), (0, 0))

    def test_accept_valid_payload(self):
        self.assertTrue(P._validRemote(note(schema=1)))

    def test_reject_broken_payload(self):
        self.assertFalse(P._validRemote(None))
        self.assertFalse(P._validRemote('{}'))
        self.assertFalse(P._validRemote(note(version='2026')))
        self.assertFalse(P._validRemote(note(items=[])))
        self.assertFalse(P._validRemote(note(items=[{'kind': '英雄'}])))
        # 远端格式比客户端新：宁可不用，也不猜
        self.assertFalse(P._validRemote(note(schema=P.REMOTE_SCHEMA + 1)))

    def test_prefer_remote_on_same_version(self):
        official = note(fetchedAt=99999, source='official')
        remote = note(fetchedAt=1, source='remote')

        with mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            self.assertEqual(P._fetchFresh()['source'], 'remote')

    def test_prefer_official_when_newer_version(self):
        official = note(version='26.24', source='official')
        remote = note(version='26.23', source='remote')

        with mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            self.assertEqual(P._fetchFresh()['version'], '26.24')

    def test_remote_rescues_broken_parser(self):
        remote = note(source='remote')

        with mock.patch.object(P, 'fetchPatchNotes',
                               side_effect=P.PatchNotesUnavailable('正文结构无法识别')), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            self.assertEqual(P._fetchFresh()['version'], '26.23')

    def test_both_failed_raises(self):
        with mock.patch.object(P, 'fetchPatchNotes',
                               side_effect=P.PatchNotesUnavailable('网站挂了')), \
                mock.patch.object(P, 'fetchRemote', return_value=None):
            with self.assertRaises(P.PatchNotesUnavailable) as ctx:
                P._fetchFresh()
            self.assertIn('网站挂了', str(ctx.exception))

    def test_cache_age_uses_checked_at(self):
        old = int(__import__('time').time()) - 5 * 3600
        data = note(fetchedAt=old)

        # 远端数据可能是几小时前生成的，但刚刚才确认过 → 不该判成过期
        self.assertGreater(P.cacheAge(data), 4 * 3600)
        self.assertLess(P.cacheAge(dict(data, checkedAt=int(__import__('time').time()))), 5)


class CacheWriteTest(unittest.TestCase):
    """拉回来的数据要记 checkedAt，否则每次切页都会重新打接口"""

    def test_load_writes_checked_at(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'patch_notes.json'
            payload = note(source='remote', fetchedAt=int(time.time()))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, '_fetchFresh', return_value=dict(payload)) as loader:
                data = P.loadPatchNotes(force=True)

                self.assertTrue(cache.exists())
                self.assertTrue(data.get('checkedAt'))
                self.assertFalse(data['stale'])

                # 第二次不该再联网
                P.loadPatchNotes()
                self.assertEqual(loader.call_count, 1)


class StaleMarkTest(unittest.TestCase):
    """远端被冻结时要标出来，否则界面会把旧版本当成当前版本"""

    @staticmethod
    def age(days):
        return int(time.time()) - int(days * 86400)

    def test_remote_fresh_is_clean(self):
        self.assertEqual(P._staleReason(note(source='remote', fetchedAt=self.age(0))), '')

    def test_remote_frozen_marks_outdated(self):
        # 内容可能是刚生成的，但官方已经十来天没核对过这个版本 → 远端确实冻结了
        data = note(source='remote', fetchedAt=self.age(0),
                    verifiedAt=self.age(P.REMOTE_STALE_DAYS + 1))
        self.assertEqual(P._staleReason(data), 'outdated')

    def test_legacy_cache_with_checked_at_is_clean(self):
        """老版本缓存：只有 checkedAt（上次成功拿到的时间）+ 很旧的 fetchedAt

        升级前写下的缓存没有 verifiedAt，取值链要退到 checkedAt；
        否则用户升级当天就会看到「陈旧」。
        """
        data = note(source='remote', fetchedAt=self.age(11), checkedAt=self.age(0))
        self.assertEqual(P._staleReason(data), '')

    def test_legacy_cache_with_only_fetched_at_is_clean(self):
        # 更老/更简的形状：只有 fetchedAt。字段缺失不能崩，也不能误红
        data = {'version': '26.23', 'source': 'remote', 'fetchedAt': ago(0),
                'items': [{'title': 'x'}]}
        self.assertEqual(P._staleReason(data), '')

    def test_official_never_outdated(self):
        # 官方页每次抓都是当次的时间戳，即便时间戳很旧也不该按远端那套判
        self.assertEqual(P._staleReason(note(source='official', fetchedAt=self.age(30))), '')
        self.assertEqual(P._staleReason(note(source='', fetchedAt=self.age(30))), '')

    def test_load_propagates_outdated(self):
        old = self.age(P.REMOTE_STALE_DAYS + 2)
        payload = note(source='remote', fetchedAt=old)

        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(P, 'CACHE_FILE', Path(folder) / 'p.json'), \
                    mock.patch.object(P, '_fetchFresh', return_value=dict(payload)):
                data = P.loadPatchNotes(force=True)

        self.assertTrue(data['stale'])
        self.assertEqual(data['staleReason'], 'outdated')

    def test_load_offline_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'

            with mock.patch.object(P, 'CACHE_FILE', cache):
                P.writeCache(note(source='official', fetchedAt=self.age(1)))

                with mock.patch.object(P, 'fetchPatchNotes',
                                       side_effect=P.PatchNotesUnavailable('boom')), \
                        mock.patch.object(P, 'fetchRemote', return_value=None):
                    data = P.loadPatchNotes(force=True)

        self.assertTrue(data['stale'])
        self.assertEqual(data['staleReason'], 'offline')


class VerifiedAtTest(unittest.TestCase):
    """`verifiedAt`：这份内容最后一次被官方页现场核对过的时间

    背景（用户报的 Bug）：远端 JSON 的 `fetchedAt` 是**内容生成时间**，
    而 `tools/refresh_patch_notes.py` 在「内容没变」时有意不重写文件，
    所以一个版本活过 7 天后远端 `fetchedAt` 必然很旧 —— 这恰恰是远端正常。
    用 `fetchedAt` 判超期会把「一切正常」误报成「[02] 近期改动 · 陈旧」。
    """

    def test_official_result_carries_verified_at(self):
        """官方这份自己就带着核对时间，且与 fetchedAt 同值"""
        meta = {'version': '26.23', 'date': '2026-11-18', 'url': 'https://x'}
        with mock.patch.object(P, '_fetchList', return_value=meta), \
                mock.patch.object(P, '_fetchBody', return_value=SAMPLE):
            data = P.fetchPatchNotes()

        self.assertTrue(data.get('verifiedAt'), data)
        self.assertEqual(data['verifiedAt'], data['fetchedAt'])
        self.assertEqual(data['version'], '26.23')

    def test_real_shape_remote_winner_is_not_stale(self):
        """复现用户截图：官方这一分钟核对了 26.23，远端 26.23 的 fetchedAt 是 11 天前

        赢家仍是 remote（规则可以热修，这条不能推翻），但「官方此刻确认过
        26.23 还是当前版本」这件事必须留下来，于是不该挂「陈旧」。
        """
        official = note(source='official', fetchedAt=ago(0), verifiedAt=ago(0))
        remote = note(source='remote', fetchedAt=ago(11))

        with mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            winner = P._fetchFresh()

        self.assertEqual(winner['source'], 'remote')
        self.assertEqual(winner['version'], '26.23')
        self.assertEqual(winner.get('verifiedAt'), official['verifiedAt'])
        self.assertEqual(P._staleReason(winner), '')

    def test_official_newer_version_wins_and_is_clean(self):
        """官网刚发 26.24、远端还停在 26.23 → 用官方，天然不陈旧"""
        official = note(version='26.24', source='official',
                        fetchedAt=ago(0), verifiedAt=ago(0))
        remote = note(version='26.23', source='remote', fetchedAt=ago(11))

        with mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            winner = P._fetchFresh()

        self.assertEqual(winner['version'], '26.24')
        self.assertEqual(winner['source'], 'official')
        self.assertEqual(P._staleReason(winner), '')

    def test_official_failure_does_not_invent_verified_at(self):
        """官方抓失败时，不许给远端编一个「刚刚核对过」"""
        remote = note(source='remote', fetchedAt=ago(11))

        with mock.patch.object(P, 'fetchPatchNotes',
                               side_effect=P.PatchNotesUnavailable('boom')), \
                mock.patch.object(P, 'fetchRemote', return_value=remote):
            winner = P._fetchFresh()

        self.assertNotIn('verifiedAt', winner)


class VerifiedInheritTest(unittest.TestCase):
    """官方偶尔失败一次时，`loadPatchNotes` 要沿用缓存里的 verifiedAt"""

    def test_remote_only_keeps_cached_verified_at(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            remote = note(source='remote', fetchedAt=ago(11))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, 'fetchPatchNotes',
                                      side_effect=P.PatchNotesUnavailable('boom')), \
                    mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
                P.writeCache(dict(remote, verifiedAt=ago(0)))
                data = P.loadPatchNotes(force=True)

        self.assertEqual(data['source'], 'remote')
        self.assertFalse(data['stale'])
        self.assertEqual(data['staleReason'], '')

    def test_remote_only_with_stale_cached_verified_at_is_outdated(self):
        """真的降级场景：官方一直失败，上次核对已是十多天前 → 必须标陈旧

        注意远端 `fetchedAt` 是「刚刚」，只看它就会把这种真冻结放过。
        """
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            remote = note(source='remote', fetchedAt=ago(0))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, 'fetchPatchNotes',
                                      side_effect=P.PatchNotesUnavailable('boom')), \
                    mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
                P.writeCache(dict(remote, verifiedAt=ago(P.REMOTE_STALE_DAYS + 3)))
                data = P.loadPatchNotes(force=True)

        self.assertTrue(data['stale'])
        self.assertEqual(data['staleReason'], 'outdated')

    def test_first_install_against_frozen_remote_is_outdated(self):
        """首次安装就撞上冻结远端：缓存里什么都没有，只能按远端自己的 fetchedAt 判"""
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            remote = note(source='remote', fetchedAt=ago(P.REMOTE_STALE_DAYS + 3))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, 'fetchPatchNotes',
                                      side_effect=P.PatchNotesUnavailable('boom')), \
                    mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
                data = P.loadPatchNotes(force=True)

        self.assertTrue(data['stale'])
        self.assertEqual(data['staleReason'], 'outdated')

    def test_load_writes_verified_at_back_to_cache(self):
        """端到端：继承来的 verifiedAt 要落盘，第二次读缓存也不能变回陈旧"""
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            remote = note(source='remote', fetchedAt=ago(11))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, 'fetchPatchNotes',
                                      side_effect=P.PatchNotesUnavailable('boom')), \
                    mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
                P.writeCache(dict(remote, verifiedAt=ago(0)))
                first = P.loadPatchNotes(force=True)
                written = P.readCache()
                # 第二次走 45 分钟缓存（checkedAt 是刚才写进去的），不该再联网
                second = P.loadPatchNotes()

        self.assertFalse(first['stale'])
        self.assertTrue(written.get('verifiedAt'))
        self.assertFalse(second['stale'])


class UpgradePathTest(unittest.TestCase):
    """升级当天命中的是**旧版缓存** —— 不能一升级就冒红

    45 分钟缓存分支（`loadPatchNotes` 开头直返 cached）也要按新判据算，
    否则用户升级后打开软件第一眼还是旧 Bug。
    """

    def test_legacy_cache_hit_is_not_red(self):
        """旧版缓存：只有 fetchedAt（11 天前）+ checkedAt（20 分钟前）"""
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            legacy = note(source='remote', fetchedAt=ago(11), checkedAt=ago(0.02))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, '_fetchFresh') as fresh:
                P.writeCache(legacy)
                data = P.loadPatchNotes()

        fresh.assert_not_called()          # 确实走了缓存分支
        self.assertFalse(data['stale'])
        self.assertEqual(data['staleReason'], '')

    def test_cache_hit_keeps_real_downgrade(self):
        """缓存命中也不能把真冻结洗白：verifiedAt 10 天前 → 仍然 'outdated'"""
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'p.json'
            frozen = note(source='remote', fetchedAt=ago(0),
                          verifiedAt=ago(P.REMOTE_STALE_DAYS + 3),
                          checkedAt=ago(0.02))

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, '_fetchFresh') as fresh:
                P.writeCache(frozen)
                data = P.loadPatchNotes()

        fresh.assert_not_called()
        self.assertTrue(data['stale'])
        self.assertEqual(data['staleReason'], 'outdated')


class LiveParsingTest(unittest.TestCase):
    """真实公告页结构检查；网络不可用时跳过，不让它挂 CI"""

    @classmethod
    def setUpClass(cls):
        try:
            cls.data = P.fetchPatchNotes()
        except Exception as error:
            raise unittest.SkipTest(f'no network: {error}')

    def test_has_items(self):
        self.assertGreater(len(self.data['items']), 8)

    def test_version_format(self):
        self.assertRegex(self.data['version'], r'^\d{1,2}\.\d{1,2}$')

    def test_titles_are_readable(self):
        for item in self.data['items']:
            self.assertIn('：', item['title'], item['title'])
            self.assertLess(len(item['title']), 80, item['title'])


class RealDataTest(unittest.TestCase):
    """用仓库里那份**真**远端 JSON 当夹具，只 mock 网络那两层

    夹具不是手搓的：`data/patch_notes.json` 就是每次发版后客户端真正会读到
    的那份文件，版本和条数会随官方公告更新，因此断言只校验结构，不写死版本。
    它的 `fetchedAt` 恰好已经 7 天以上。这里只把网络两层换掉，
    `_fetchFresh` / `_withVerified` / `_staleReason` / `loadPatchNotes` /
    `writeCache` 全部走真代码。
    """

    @staticmethod
    def remoteFile() -> dict:
        raw = json.loads(
            (ROOT / 'data' / 'patch_notes.json').read_text(encoding='utf-8'))
        return raw

    def realRemote(self, days=11) -> dict:
        """远端形状：真改动全量，fetchedAt 拨到 N 天前（内容生成时间冻住）"""
        data = dict(self.remoteFile())
        data['fetchedAt'] = ago(days)
        data['source'] = 'remote'
        return data

    def realOfficial(self) -> dict:
        """官方形状：同一批改动，当次现场解析 → fetchedAt == verifiedAt == 刚刚"""
        data = dict(self.remoteFile())
        now = int(time.time())
        return {
            'version': data['version'], 'date': data['date'], 'url': data['url'],
            'source': 'official', 'fetchedAt': now, 'verifiedAt': now,
            'items': data['items'],
        }

    def test_fixture_is_the_real_one(self):
        """夹具自检：确认它真的是那条能复现 Bug 的数据"""
        remote = self.realRemote()
        expected = self.remoteFile()
        self.assertEqual(remote['version'], expected['version'])
        self.assertEqual(len(remote['items']), len(expected['items']))
        self.assertGreater(len(remote['items']), 0)
        # 远端 JSON 本来就不带 verifiedAt —— 这是「必须借」的前提
        self.assertNotIn('verifiedAt', remote)
        self.assertTrue(P._validRemote(remote))

    def test_remote_only_reproduces_the_reported_bug(self):
        """只有远端这一路时（官方挂了）判据退回远端 fetchedAt → 用户看到的「陈旧」

        这条不是断言 Bug 还在，而是钉住「降级判据仍然有效」：
        真冻结时该红就得红。
        """
        self.assertEqual(P._staleReason(self.realRemote()), 'outdated')

    def test_merged_winner_keeps_remote_but_borrows_verified_at(self):
        """端到端：官方当前版本现场核对 + 远端同版本（11 天前）→ 不陈旧"""
        official, remote = self.realOfficial(), self.realRemote()

        with mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
            winner = P._fetchFresh()

        # 远端赢（解析规则可热修），这条没被推翻
        self.assertEqual(winner['source'], 'remote')
        self.assertEqual(winner['version'], remote['version'])
        self.assertEqual(len(winner['items']), len(remote['items']))
        # verifiedAt 是刚刚；fetchedAt 仍是内容生成时间（语义没被改坏）
        self.assertEqual(winner['verifiedAt'], official['verifiedAt'])
        self.assertLess(abs(int(time.time()) - winner['verifiedAt']), 60)
        self.assertEqual(winner['fetchedAt'], remote['fetchedAt'])
        # 而且真链路下算出来不陈旧
        self.assertEqual(P._staleReason(winner), '')

    def test_load_patch_notes_end_to_end_is_clean(self):
        """再往上一层：`loadPatchNotes(force=True)` 走完写盘，仍不挂「陈旧」"""
        official, remote = self.realOfficial(), self.realRemote()

        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'patch_notes.json'

            with mock.patch.object(P, 'CACHE_FILE', cache), \
                    mock.patch.object(P, 'fetchPatchNotes', return_value=official), \
                    mock.patch.object(P, 'fetchRemote', return_value=dict(remote)):
                first = P.loadPatchNotes(force=True)
                written = P.readCache()
                second = P.loadPatchNotes()

        for data in (first, written, second):
            self.assertFalse(data['stale'], data.get('staleReason'))
            self.assertEqual(data['staleReason'], '')
        self.assertEqual(first['source'], 'remote')
        self.assertEqual(len(first['items']), len(remote['items']))
        self.assertTrue(written.get('verifiedAt'))

    def test_with_verified_does_not_borrow_across_versions(self):
        """借 verifiedAt 必须同版本；跨版本借等于给旧内容盖章"""
        winner = note(version='26.23', source='remote', fetchedAt=ago(11))
        other = note(version='26.24', source='official',
                     fetchedAt=ago(0), verifiedAt=ago(0))

        marked = P._withVerified(winner, [other])

        self.assertNotIn('verifiedAt', marked)
        self.assertEqual(marked['version'], '26.23')


class ContractTest(unittest.TestCase):
    """这次改动不许顺手把远端协议改掉：旧客户端得继续能读新文件"""

    def test_valid_remote_does_not_require_verified_at(self):
        """远端 JSON 从来不带 verifiedAt，自检不能因此把它判成非法"""
        raw = json.loads(
            (ROOT / 'data' / 'patch_notes.json').read_text(encoding='utf-8'))
        self.assertNotIn('verifiedAt', raw)
        self.assertTrue(P._validRemote(raw))

    def test_remote_schema_still_one(self):
        """REMOTE_SCHEMA 一升，旧客户端就会拒收新数据 —— 这次不该动"""
        self.assertEqual(P.REMOTE_SCHEMA, 1)

    def test_real_file_schema_matches_client(self):
        raw = json.loads(
            (ROOT / 'data' / 'patch_notes.json').read_text(encoding='utf-8'))
        self.assertEqual(raw.get('schema'), P.REMOTE_SCHEMA)

    def test_stale_days_threshold_unchanged(self):
        self.assertEqual(P.REMOTE_STALE_DAYS, 7)


if __name__ == '__main__':
    unittest.main(verbosity=2)
