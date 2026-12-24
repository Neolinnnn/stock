"""backtest_signal_lab：日 K 還原、名額分配順序、持倉上限的投組欄位。進出場與投組計算見 test_engine。"""
import backtest_signal_lab as lab
from benchmark import Benchmark

DAYS = [f'202601{i:02d}' for i in range(1, 5)]


def _bars(closes):
    return {d: {'open': c, 'close': c} for d, c in zip(DAYS, closes)}


def _capped(cap, rank='sharpe_desc'):
    signals = [{'date': DAYS[0], 'stock_id': sid, 'stock_name': sid, 'sharpe': sh} for sid, sh in (('HI', 5.0), ('LO', 1.0))]
    bars = {'HI': _bars([100, 100, 84, 84]), 'LO': _bars([100, 100, 100, 100])}
    return lab.simulate_capped(signals, bars, cap, DAYS, DAYS[1], Benchmark({}), rank)


def test_ranker_decides_who_gets_the_last_slot():
    """上限 1 檔、同日兩檔候選：高→低取 HI（停損結算），低→高取 LO（未平倉）。"""
    desc, asc = _capped(1), _capped(1, 'sharpe_asc')
    assert (desc['n'], desc['open_count']) == (1, 0)
    assert (asc['n'], asc['open_count']) == (0, 1)


def test_portfolio_only_with_cap():
    assert _capped(2)['port_ret'] < 0
    assert 'port_ret' not in _capped(None)


def test_series_adjusts_open_with_close():
    """一拆四：分割前的開盤價要和收盤價用同一個比例還原。"""
    rows = [{'date': DAYS[0], 'open': 396.0, 'close': 400.0}, {'date': DAYS[1], 'open': 101.0, 'close': 100.0}]
    s = lab.Series('A', 'A', 'X', rows)
    assert s.bars == {DAYS[0]: {'open': 99.0, 'close': 100.0}, DAYS[1]: {'open': 101.0, 'close': 100.0}}
