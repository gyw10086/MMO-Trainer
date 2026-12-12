# coding:utf-8
"""双招说明：id → 一句话，查不到时宁可空着

运行: python _dev_tests/test_spell_notes.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication(sys.argv)

from app.lol.spell_notes import SPELL_NOTES, spellNote  # noqa: E402

_failures = []


def check(name, ok, detail=''):
    if ok:
        print(f'  ok    {name}')
    else:
        print(f'  FAIL  {name}  {detail}')
        _failures.append(name)


def main():
    check('闪现查得到', '闪现' in spellNote(4), spellNote(4))
    check('点燃查得到', '点燃' in spellNote(14), spellNote(14))
    check('惩戒查得到', '惩戒' in spellNote(11), spellNote(11))
    check('字符串 id 也认', spellNote('4') == spellNote(4))
    check('未知 id 返回空串', spellNote(9999) == '', spellNote(9999))
    check('None / 空值不抛异常', spellNote(None) == '' and spellNote('') == '')
    check('每个技能都有一句话',
          all(len(note) > 6 for _, note in SPELL_NOTES.values()),
          [(name, note) for name, note in SPELL_NOTES.values() if len(note) <= 6])

    # 详情行真的挂上了 tooltip：拿真实组件走一遍，别只测字典
    from app.components.match_detail_view import MatchDetailView, SummonerRow

    row = SummonerRow({
        'championName': 'Evelynn',
        'name': 'P1',
        'spell1Id': 4,
        'spell2Id': 11,
        'kills': 1, 'deaths': 2, 'assists': 3,
        'damage': 1000, 'durationSec': 1800,
    }, 1000, 6)

    tips = [label.toolTip() for label in row.findChildren(QLabel)]
    check('行里给闪现挂了 tooltip', any('闪现' in tip for tip in tips), tips)
    check('行里给惩戒挂了 tooltip', any('惩戒' in tip for tip in tips), tips)
    check('MatchDetailView 能导入', MatchDetailView is not None)

    print()
    if _failures:
        print(f'{len(_failures)} 项失败: {_failures}')
        sys.exit(1)

    print('双招说明回归全部通过')


if __name__ == '__main__':
    main()
