# coding:utf-8
"""player_stats：把对局聚合成画像的口径回归

这个模块是「赛后复盘」和「侦查卡」共用的唯一指标来源，所以它的错不会只
影响一个界面 —— 补刀口径错一次，两个功能同时给出错的结论，而且看起来
都挺像那么回事，没人会发现。

## 这里重点钉住四件事

1. **每分钟口径**：18 分钟和 42 分钟的对局必须可比。直接拿累计值比，
   长局永远赢、大乱斗永远输。
2. **队列过滤**：实测本人最近 20 场是「9 大乱斗 + 8 灵活 + 3 斗魂」。
   大乱斗 `visionScore` 恒 0，混进基线会把视野维压到接近 0，之后所有
   峡谷对局都显示「视野优秀」。
3. **大乱斗不评视野**：不是「视野差」，是「没有视野这回事」。
4. **最近战绩的方向**：`RecentDots` 画的是「最新在右边」，SGP 给的却是
   「最新在前」。中间必须倒一次序，倒错了两边都看不出来（胜负点本来就
   是随机分布的），但用户看到的是反的连败。

运行: python _dev_tests/test_player_stats.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.lol import player_stats as S  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    print(f'{"PASS" if ok else "FAIL"}  {name}'
          + (f'  ({detail})' if detail else ''))

    if not ok:
        _failures.append(name)


def near(a, b, tol=1e-6):
    return a is not None and abs(float(a) - float(b)) <= tol


def p(**kw):
    """一条 participant，默认值是一局 30 分钟的中路

    farm = (150 + 10) / 30 = 5.333
    fight = 18000 / 30 = 600
    vision = 30 / 30 = 1.0
    survive = 1 - 300 / 1800 = 0.8333
    kda = (5 + 7) / 3 = 4.0
    """
    base = {
        'puuid': 'A', 'timePlayed': 1800,
        'totalMinionsKilled': 150, 'neutralMinionsKilled': 10,
        'totalDamageDealtToChampions': 18000, 'visionScore': 30,
        'totalTimeSpentDead': 300,
        'kills': 5, 'deaths': 3, 'assists': 7,
        'win': True, 'teamPosition': 'MIDDLE',
        'championId': 103, 'summonerLevel': 200,
    }
    base.update(kw)
    return base


def game(me=None, puuid='A', gameId=1, queueId=420, others=2):
    """一局 SGP 原始形状的对局"""
    participants = [me if me is not None else p()]

    for i in range(others):
        participants.append(p(puuid=f'other{i}', win=not p()['win'],
                              teamPosition='TOP', championId=1 + i))

    for item in participants:
        item['puuid'] = item.get('puuid') or puuid

    return {'gameId': gameId, 'queueId': queueId, 'gameCreation': gameId,
            'participants': participants}


# ------------------------------------------------------------------ 解包
def testInnerGame():
    payload = game()

    check('直接是 dict', S.innerGame(payload).get('gameId') == 1)
    check('套一层 json(dict)',
          S.innerGame({'metadata': {}, 'json': payload}).get('gameId') == 1)
    check('json 是字符串',
          S.innerGame({'json': '{"gameId": 7}'}).get('gameId') == 7)
    check('坏字符串返回空 dict', S.innerGame({'json': '{bad'}) == {})
    check('None 返回空 dict', S.innerGame(None) == {})


def testParticipantOf():
    payload = game()

    check('找得到自己', S.participantOf(payload, 'A').get('championId') == 103)
    check('找得到别人', S.participantOf(payload, 'other0').get('puuid') == 'other0')
    check('不在局里返回空', S.participantOf(payload, 'nobody') == {})
    check('空 puuid 返回空', S.participantOf(payload, '') == {})


# ------------------------------------------------------------------ 指标
def testMinutes():
    check('30 分钟', near(S.minutesOf(p()), 30.0), S.minutesOf(p()))
    check('0 秒也至少 1 分钟', near(S.minutesOf(p(timePlayed=0)), 1.0),
          S.minutesOf(p(timePlayed=0)))
    check('缺字段不炸', near(S.minutesOf({}), 1.0), S.minutesOf({}))


def testMetrics():
    m = S.metricsOf(p())

    check('发育 = 补刀/分钟', near(m['farm'], 160 / 30.0), m['farm'])
    check('团战 = 对英雄伤害/分钟', near(m['fight'], 600.0), m['fight'])
    check('视野 = visionScore/分钟', near(m['vision'], 1.0), m['vision'])
    check('生存 = 1 - 死亡时间占比', near(m['survive'], 1 - 300 / 1800.0),
          m['survive'])
    check('KDA', near(m['kda'], 4.0), m['kda'])

    # 同样补刀、时长翻倍 —— 每分钟口径下应该**减半**
    long_game = S.metricsOf(p(timePlayed=3600, totalMinionsKilled=150))
    check('时长翻倍后每分钟补刀减半',
          near(long_game['farm'], 160 / 60.0), long_game['farm'])
    check('长局生存率不变（死亡时间同为 300）',
          near(long_game['survive'], 1 - 300 / 3600.0), long_game['survive'])

    dead = S.metricsOf(p(totalTimeSpentDead=99999))
    check('死亡时间超时长时生存率夹到 0', near(dead['survive'], 0.0),
          dead['survive'])


def testDimsFor():
    check('峡谷四维齐全', S.dimsFor(420) == S.DIM_KEYS, S.dimsFor(420))
    check('大乱斗去掉视野', 'vision' not in S.dimsFor(2400),
          S.dimsFor(2400))
    check('大乱斗还剩三维', len(S.dimsFor(450)) == 3, len(S.dimsFor(450)))
    check('斗魂也按大乱斗算', 'vision' not in S.dimsFor(2450))


# ------------------------------------------------------------------ 摊平
def testRowsOf():
    raw = [game(gameId=10), game(gameId=9), game(gameId=8)]
    rows = S.rowsOf(raw, 'A')

    check('三场都在', len(rows) == 3, len(rows))
    check('保持入参顺序（最新在前）',
          [r['gameId'] for r in rows] == [10, 9, 8],
          [r['gameId'] for r in rows])
    check('带上胜负', rows[0]['win'] is True)
    check('带上位置', rows[0]['position'] == 'MIDDLE', rows[0]['position'])
    check('带上指标', near(rows[0]['metrics']['farm'], 160 / 30.0))
    check('limit 生效', len(S.rowsOf(raw, 'A', limit=2)) == 2)
    check('limit=0 不限量', len(S.rowsOf(raw, 'A', limit=0)) == 3)

    # 这个人不在局里 → 整场跳过，不能拿别人的数据充数
    check('不在局里的场次被丢掉', S.rowsOf(raw, 'nobody') == [])

    mixed = [game(gameId=1), 'not json', {'json': '{bad'}, game(gameId=2)]
    check('坏数据不影响其余场次', len(S.rowsOf(mixed, 'A')) == 2)


# ------------------------------------------------------------------ 基线
def testMedian():
    check('空列表 = 0', S.median([]) == 0)
    check('奇数取中间', S.median([3, 1, 2]) == 2)
    check('偶数取平均', S.median([1, 2, 3, 4]) == 2.5)
    check('忽略 None', S.median([1, None, 3]) == 2)


def testBaseline():
    # 6 场峡谷中路，补刀/分钟依次 3,4,5,6,7,8 -> 中位数 5.5
    rows = []
    for i, cs in enumerate((90, 120, 150, 180, 210, 240)):
        rows.append({
            'queueId': 420, 'position': 'MIDDLE', 'win': True,
            'metrics': S.metricsOf(p(totalMinionsKilled=cs - 10)),
        })

    base = S.baselineOf(rows, queue=420, position='MIDDLE')

    check('样本数对', base['samples'] == 6, base['samples'])
    check('中位数补刀/分钟', near(base['farm'], 5.5), base['farm'])
    check('四维齐全', set(base['dims']) == set(S.DIM_KEYS), base['dims'])

    # 队列不同 -> 一场都挑不出来
    other_queue = S.baselineOf(rows, queue=440, position='MIDDLE')
    check('队列对不上就没样本', other_queue['samples'] == 0,
          other_queue['samples'])
    check('没样本时 dims 为空', other_queue['dims'] == (), other_queue['dims'])

    # 位置不同同理
    other_pos = S.baselineOf(rows, queue=420, position='JUNGLE')
    check('位置对不上就没样本', other_pos['samples'] == 0)

    # 样本不足 5 场
    thin = S.baselineOf(rows[:3], queue=420, position='MIDDLE')
    check('样本不足时不启用', thin['dims'] == (), thin['dims'])
    check('但仍报出样本数', thin['samples'] == 3, thin['samples'])

    # 大乱斗基线不带视野
    aram = [{'queueId': 2400, 'position': '',
             'metrics': S.metricsOf(p())} for _ in range(6)]
    base_aram = S.baselineOf(aram, queue=2400)
    check('大乱斗基线不含视野', 'vision' not in base_aram['dims'],
          base_aram['dims'])


def testCompareTo():
    base = {'farm': 5.0, 'fight': 600.0, 'vision': 1.0, 'survive': 0.8,
            'dims': S.DIM_KEYS, 'samples': 10}
    cur = {'farm': 5.9, 'fight': 540.0, 'vision': 1.0, 'survive': 0.72}
    delta = S.compareTo(cur, base)

    check('发育高 18%', near(delta['farm'], 0.18, 1e-9), delta['farm'])
    check('团战低 10%', near(delta['fight'], -0.10, 1e-9), delta['fight'])
    check('持平为 0', near(delta['vision'], 0.0), delta['vision'])
    check('生存低 10%', near(delta['survive'], -0.10, 1e-9), delta['survive'])

    check('没有基线全为 None',
          all(v is None for v in S.compareTo(cur, {}).values()))
    check('样本不足的基线也为 None',
          all(v is None for v in S.compareTo(cur, {'dims': ()}).values()))

    aram_base = {'farm': 5.0, 'fight': 600.0, 'survive': 0.8,
                 'dims': S.dimsFor(2400), 'samples': 10}
    aram_delta = S.compareTo(cur, aram_base)
    check('大乱斗下视野项为 None（不可比）', aram_delta['vision'] is None,
          aram_delta['vision'])


# ------------------------------------------------------------------ 侦查
def testStreak():
    def rows(*wins):
        return [{'win': w} for w in wins]

    check('三连胜', S.streakOf(rows(True, True, True)) ==
          {'kind': 'win', 'count': 3})
    check('遇到败场就停', S.streakOf(rows(True, True, False, True)) ==
          {'kind': 'win', 'count': 2})
    check('三连败', S.streakOf(rows(False, False, False, True)) ==
          {'kind': 'lose', 'count': 3})
    check('空数组', S.streakOf([]) == {'kind': '', 'count': 0})


def testPositionPref():
    rows = ([{'position': 'MIDDLE'}] * 6
            + [{'position': 'UTILITY'}] * 3
            + [{'position': 'TOP'}])

    pref = S.positionPref(rows)

    check('排序按场次降序', [item['position'] for item in pref] ==
          ['MIDDLE', 'UTILITY', 'TOP'], [i['position'] for i in pref])
    check('占比正确', near(pref[0]['share'], 0.6), pref[0]['share'])
    check('带中文名', pref[0]['label'] == '中路', pref[0]['label'])
    check('空位置不参与统计',
          len(S.positionPref([{'position': ''}])) == 0)


def testChampionMastery():
    rows = ([{'championId': 103, 'win': True}] * 3
            + [{'championId': 103, 'win': False}] * 1
            + [{'championId': 64, 'win': True}] * 2
            + [{'championId': 0, 'win': True}])

    top = S.championMastery(rows)

    check('按场次排序', top[0]['championId'] == 103, top[0]['championId'])
    check('场次统计', top[0]['games'] == 4, top[0]['games'])
    check('胜率统计', near(top[0]['winRate'], 0.75), top[0]['winRate'])
    check('championId=0 被跳过', all(i['championId'] for i in top))
    check('limit 生效', len(S.championMastery(rows, limit=1)) == 1)


def testRecentResults():
    """最新那场必须在**最后**（RecentDots 的右端）"""
    rows = [{'win': True}, {'win': False}, {'win': False}]

    results = S.recentResults(rows)

    check('长度对', len(results) == 3, len(results))
    check('最新在右端', results[-1] is True, results)
    check('旧的连败在左边', results[:2] == [False, False], results)

    check('limit 截断的是最旧的那几场',
          S.recentResults(rows, limit=2) == [False, True],
          S.recentResults(rows, limit=2))


def testSmurfHint():
    check('等级过低算新号', S.smurfHint(18, 0, 0.5)['kind'] == 'new')
    check('低等级+少场次+高胜率 = 疑似小号',
          S.smurfHint(45, 20, 0.62)['kind'] == 'smurf',
          S.smurfHint(45, 20, 0.62))
    check('高等级不误报', S.smurfHint(320, 10, 0.7)['kind'] == '',
          S.smurfHint(320, 10, 0.7))
    check('场次多了不误报', S.smurfHint(45, 200, 0.62)['kind'] == '')
    check('胜率不够不误报', S.smurfHint(45, 20, 0.5)['kind'] == '')
    check('提示里带证据',
          '等级' in S.smurfHint(45, 20, 0.62)['detail'],
          S.smurfHint(45, 20, 0.62)['detail'])


def testScoutOf():
    raw = []

    for i in range(12):
        win = i < 5          # 最新 5 场赢，之后 7 场输
        raw.append(game(gameId=100 - i, queueId=420, me=p(win=win,
                                                          championId=103)))

    scout = S.scoutOf(raw, 'A', window=20, level=45, rankedGames=20,
                      winRate=0.62)

    check('场次', scout['games'] == 12, scout['games'])
    check('胜场', scout['wins'] == 5, scout['wins'])
    check('五连胜', scout['streak'] == {'kind': 'win', 'count': 5},
          scout['streak'])
    check('位置偏好只有中路', scout['positions'][0]['position'] == 'MIDDLE')
    check('英雄熟练度', scout['champions'][0]['games'] == 12,
          scout['champions'][0]['games'])
    check('最近战绩 12 个点', len(scout['recent']) == 12)
    check('小号判定带进来', scout['smurf']['kind'] == 'smurf',
          scout['smurf'])


def main():
    testInnerGame()
    testParticipantOf()
    testMinutes()
    testMetrics()
    testDimsFor()
    testRowsOf()
    testMedian()
    testBaseline()
    testCompareTo()
    testStreak()
    testPositionPref()
    testChampionMastery()
    testRecentResults()
    testSmurfHint()
    testScoutOf()

    print()

    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('指标口径全部通过')


if __name__ == '__main__':
    main()
