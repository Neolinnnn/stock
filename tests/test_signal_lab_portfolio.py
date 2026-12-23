"""backtest_signal_lab：交易成本、名額分配順序、組合權益曲線。"""
from types import SimpleNamespace

import pytest

import backtest_signal_lab as lab
import rules

COST = rules.ROUND_TRIP_COST_PCT / 100


def _series(sid, closes, start=1):
    """最小可用的個股序列：日期 D001…、MA10 設為 None（不觸發 MA10 出場）。"""
    dates = [f'D{i:03d}' for i in range(start, start + len(closes))]
    return SimpleNamespace(id=sid, name=sid, sector='X', dates=dates,
                           close=list(closes), ma10=[None] * len(closes))


def test_tpsl_return_is_net_of_cost():
    # 進場 100（t=0 訊號、t+1 進場），隔日 118 觸及 TP18
    s = _series('A', [100, 100, 118])
    r = lab.sim_tpsl(s, 0)
    assert r['why'] == 'TP'
    assert r['ret'] == pytest.approx(0.18 - COST)


def test_hybrid_stop_loss_is_net_of_cost():
    s = _series('A', [100, 100, 84])
    r = lab.sim_hybrid(s, 0)
    assert r['why'] == 'SL'
    assert r['ret'] == pytest.approx(-0.16 - COST)


def _hit(s, sharpe):
    return (s.dates[0], s, 0, sharpe)


def test_ranker_decides_who_gets_the_last_slot():
    """上限 1 檔、同日兩檔候選：高→低取夏普 5 者，低→高取夏普 1 者。"""
    hi = _series('HI', [100, 100, 84])
    lo = _series('LO', [100, 100, 118])
    hits = [_hit(hi, 5.0), _hit(lo, 1.0)]
    desc, _, _ = lab.simulate_capped(hits, 1, sim=lab.sim_tpsl, rank='sharpe_desc')
    asc, _, _ = lab.simulate_capped(hits, 1, sim=lab.sim_tpsl, rank='sharpe_asc')
    assert [t['id'] for t in desc] == ['HI']
    assert [t['id'] for t in asc] == ['LO']
    assert desc[0]['sharpe'] == 5.0


def test_portfolio_stats_drawdown_and_total():
    """一檔 1/2 權重：先漲 10% 再跌回 −16% 停損 → 回撤以權益峰值計。"""
    s = _series('A', [100, 100, 110, 84])
    dates = s.dates
    r = lab.sim_hybrid(s, 0)
    port = lab.portfolio_stats([(s, 1, r)], dates, cap=2)
    # 權益：1.00 → 1.05（未實現 +10%×1/2）→ 出場實現 (−16%−成本)×1/2
    final = 1 + (-0.16 - COST) / 2
    assert port['port_ret'] == pytest.approx((final - 1) * 100, abs=0.05)
    assert port['port_dd'] == pytest.approx((final / 1.05 - 1) * 100, abs=0.05)


def test_portfolio_stats_needs_a_cap():
    s = _series('A', [100, 100, 118])
    assert lab.portfolio_stats([(s, 1, lab.sim_tpsl(s, 0))], s.dates, cap=None) == {}
