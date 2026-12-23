"""大盤轉弱規則比較（docs/superpowers/specs/2026-12-23-market-exit-compare-design.md）。"""
import json
from types import SimpleNamespace

import pytest

import backtest_market_exit as mx
import backtest_signal_lab as lab
import rules

COST = rules.ROUND_TRIP_COST_PCT / 100


def _series(sid, closes, opens=None):
    """最小可用的個股序列：日期 D000…，MA10 設為 None（不觸發 MA10 出場）。"""
    dates = [f'D{i:03d}' for i in range(len(closes))]
    return SimpleNamespace(id=sid, name=sid, sector='X', dates=dates, idx={d: i for i, d in enumerate(dates)},
                           close=list(closes), open=list(opens or closes), ma10=[None] * len(closes))


def _index(closes):
    return [{'date': f'D{i:03d}', 'close': c} for i, c in enumerate(closes)]


def _bench(dates, opens=None):
    """0050：收盤固定 100，開盤預設也是 100。"""
    return {'close': {d: 100.0 for d in dates}, 'open': {**{d: 100.0 for d in dates}, **(opens or {})}}


# ── 大盤出場 ─────────────────────────────────────────────────────────────────

def test_market_break_exits_next_day_net_of_cost():
    # D000 訊號、D001 收盤 100 進場；大盤 D002 跌破 → D003 開盤 97 出場（不是收盤 95）
    s = _series('A', [100, 100, 98, 95, 80], opens=[100, 100, 99, 97, 94])
    r = mx.with_market_exit(lab.sim_hybrid, {'D002', 'D003'})(s, 0)
    assert (r['why'], r['exit_i'], r['days']) == ('MARKET', 3, 2)
    assert r['ret'] == pytest.approx(-0.03 - COST)


def test_break_on_entry_day_exits_next_day():
    s = _series('A', [100, 100, 98, 95])
    r = mx.with_market_exit(lab.sim_hybrid, {'D001'})(s, 0)
    assert (r['why'], r['exit_i']) == ('MARKET', 2)


def test_earlier_stop_is_kept():
    # D002 個股先停損（−16%），大盤 D003 才跌破
    s = _series('A', [100, 100, 84, 80, 70])
    r = mx.with_market_exit(lab.sim_hybrid, {'D003'})(s, 0)
    assert (r['why'], r['exit_i']) == ('SL', 2)


def test_break_on_last_bar_stays_open():
    s = _series('A', [100, 100, 98])
    assert mx.with_market_exit(lab.sim_hybrid, {'D002'})(s, 0) is None


# ── 大盤狀態 ─────────────────────────────────────────────────────────────────

def test_market_flags():
    # 前 60 天 100 → 漲到 200（站上兩條均線）→ 回到 140：MA60 以上、MA20 以下 → 50：跌破 MA60
    rows = _index([100] * 60 + [200] * 20 + [140] + [50])
    bull, strong, weak = mx.market_flags(rows)
    assert 'D060' in bull and 'D060' in strong
    assert 'D080' in bull and 'D080' not in strong and 'D080' not in weak
    assert 'D081' in weak and 'D081' not in bull


def test_market_flags_need_60_days():
    assert mx.market_flags(_index(range(100, 159))) == (set(), set(), set())


# ── 並排比較 ─────────────────────────────────────────────────────────────────

def test_new_rule_skips_entry_below_ma20_and_exits_on_break():
    a = _series('A', [100, 100, 98, 95, 80, 80])     # D000 訊號：兩套都進場，新規則 D003 出場、現行抱到停損
    b = _series('B', [100, 100, 100, 100, 100, 100])  # D001 訊號：大盤在 MA60 上、MA20 下，只有現行會進場
    dates = a.dates
    bench = _bench(dates)
    flags = ({'D000', 'D001'}, {'D000'}, {'D002', 'D003', 'D004', 'D005'})
    out = mx.compare([('D000', a, 0, 2.0), ('D001', b, 1, 1.0)], dates, flags, bench)['HYBRID']
    cur, new = out['current'], out['new']
    assert (cur['n'], cur['n_open'], cur['market_exits']) == (1, 1, 0)
    assert (new['n'], new['n_open'], new['market_exits']) == (1, 0, 1)
    assert cur['avg_ret'] == pytest.approx(-20.585, abs=0.006)
    assert new['avg_ret'] == pytest.approx(-5.585, abs=0.006)
    # 0050 持平，只付 ETF 來回成本 0.385%
    assert new['excess'] == pytest.approx(-5.2, abs=0.01)
    assert new['port_dd'] > cur['port_dd']


def test_market_exit_compares_with_0050_open():
    # 大盤 D002 跌破 → D003 開盤賣股；0050 也要用 D003 開盤 98（−2%），不是收盤 100
    s = _series('A', [100, 100, 98, 95])
    bench = _bench(s.dates, {'D003': 98.0})
    out = mx.compare([('D000', s, 0, 1.0)], s.dates, ({'D000'}, {'D000'}, {'D002'}), bench)['HYBRID']['new']
    # 個股 −5%−0.585%，0050 −2%−0.385%
    assert out['excess'] == pytest.approx(-3.2, abs=0.01)


def test_close_exit_compares_with_0050_close():
    # 個股 D002 收盤停損：0050 用 D002 收盤 100，不受當天開盤 90 影響
    s = _series('A', [100, 100, 84, 80])
    bench = _bench(s.dates, {'D002': 90.0})
    out = mx.compare([('D000', s, 0, 1.0)], s.dates, ({'D000'}, set(), set()), bench)['HYBRID']['current']
    assert out['excess'] == pytest.approx(-16.2, abs=0.01)


def test_current_rule_matches_signal_lab():
    a, b = _series('A', [100, 100, 118, 100]), _series('B', [100, 100, 84, 84])
    hits = [('D000', a, 0, 2.0), ('D000', b, 0, 1.0)]
    trades, _, port = lab.simulate_capped(hits, rules.MAX_CONCURRENT, dates=a.dates)
    out = mx.compare(hits, a.dates, ({'D000'}, set(), set()), _bench(a.dates))['HYBRID']['current']
    expected = {**lab.summarize(trades), **port}
    assert {k: out[k] for k in expected} == expected


def test_hold_return_and_drawdown():
    assert mx.hold_stats([100, 120, 90, 110]) == {'port_ret': 10.0, 'port_dd': -25.0}


def test_signal_on_last_bar_is_not_entered():
    # 訊號在最後一根：次日還沒開盤，不可進場也不可出錯
    s = _series('A', [100, 100])
    out = mx.compare([('D001', s, 1, 1.0)], s.dates, ({'D001'}, {'D001'}, set()), _bench(s.dates))
    assert out['HYBRID']['current']['n_open'] == 0


# ── 安全閥 ───────────────────────────────────────────────────────────────────

def test_missing_prices_abort_without_overwriting(tmp_path, monkeypatch):
    docs = tmp_path / 'docs'
    docs.mkdir()
    (docs / 'stocks_index.json').write_text(json.dumps([{'id': '1101', 'name': 'A', 'sector': 'X'}]), encoding='utf-8')
    (docs / 'market_exit.json').write_text('{"old": 1}', encoding='utf-8')
    monkeypatch.setattr(mx, 'ROOT', tmp_path)
    monkeypatch.setattr(mx, 'fetch_price_data', lambda dl, ids, s, e: {i: {} for i in ids})
    with pytest.raises(RuntimeError, match='股價抓取失敗'):
        mx.main()
    assert json.loads((docs / 'market_exit.json').read_text(encoding='utf-8')) == {'old': 1}
