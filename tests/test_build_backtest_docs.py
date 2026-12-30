"""build_backtest_docs：最佳組合的挑選。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
from build_backtest_docs import list_record, pick_best


def _combo(cid, win_rate, avg_return, settled=50):
    return {'id': cid, 'stats': {'win_rate': win_rate, 'avg_ret': avg_return, 'n': settled}}


@pytest.mark.parametrize('combos, best', [
    # 2026-12-18 近 1 個月：全數虧損時曾選出勝率 0%、−11.78% 的組合
    ([_combo('TP20_SL10', 0.0, -11.78), _combo('TP15_SL10', 0.039, -10.91), _combo('MA5_MA10', 0.18, -5.84)],
     'MA5_MA10'),
    # 有賺有賠時一定選有賺的
    ([_combo('LOSS', 0.6, -0.5), _combo('GAIN', 0.3, 0.4)], 'GAIN'),
    # 已結算不足 5 筆者不參選，即使帳面最好
    ([_combo('FEW', 1.0, 20.0, settled=3), _combo('BAD', 0.2, -3.0)], 'BAD'),
    # 現行規則固定列在第一列，不參加「最佳出場」評選；沒有任何一組合格時不選
    ([_combo('CURRENT', 0.9, 30.0), _combo('OK', 0.5, 1.0)], 'OK'),
    ([_combo('FEW', 1.0, 20.0, settled=3)], None),
])
def test_pick_best(combos, best):
    assert pick_best(combos) == best


def test_list_record_takes_three_year_official_exit():
    stats = {'n': 113, 'win_rate': 0.3009, 'avg_ret': -9.14, 'excess_return': -6.39, 'worst': -30.46}
    periods = {'36m': {'label': '近3年', 'date_range': {'start': '20231225', 'end': '20261225'},
                       'combos': {'HYBRID': {'stats': stats}, 'MA5_MA10': {'stats': {'n': 1}}}}}
    assert list_record(periods) == {'label': '近3年', 'end': '20261225', 'n': 113, 'win_rate': 0.3009,
                                    'avg_ret': -9.14, 'excess_return': -6.39}
    assert list_record({}) is None
