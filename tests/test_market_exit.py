"""大盤轉弱規則比較（docs/superpowers/specs/2026-12-23-market-exit-compare-design.md）。"""
import json

import pytest

import backtest_market_exit as mx
import engine
import rules
from benchmark import Benchmark


def _bars(closes, opens=None):
    return {f'D{i:03d}': {'open': o, 'close': c} for i, (c, o) in enumerate(zip(closes, opens or closes))}


def _index(closes):
    return [{'date': f'D{i:03d}', 'close': c} for i, c in enumerate(closes)]


def _sig(sid, day, sharpe=1.0):
    return {'date': f'D{day:03d}', 'stock_id': sid, 'stock_name': sid, 'sharpe': sharpe}


def _bench(n, opens=None):
    """0050：收盤固定 100，開盤預設也是 100。"""
    return Benchmark({f'D{i:03d}': {'open': (opens or {}).get(i, 100.0), 'close': 100.0} for i in range(n)})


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
    # A：D000 訊號，兩套都進場；新做法 D002 轉弱、D003 開盤 95 賣出，現行做法抱到停損（D004 觸發、D005 開盤 80）
    # B：D001 訊號，大盤在 MA60 上、MA20 下，只有現行做法會進場
    bars = {'A': _bars([100, 100, 98, 95, 80, 80]), 'B': _bars([100] * 6)}
    flags = ({'D000', 'D001'}, {'D000'}, {'D002', 'D003', 'D004', 'D005'})
    out = mx.compare([_sig('A', 0, 2.0), _sig('B', 1)], bars, sorted(bars['A']), flags, _bench(6))['HYBRID']
    cur, new = out['current'], out['new']
    assert (cur['n'], cur['open_count'], cur['market_exits']) == (1, 1, 0)
    assert (new['n'], new['open_count'], new['market_exits']) == (1, 0, 1)
    assert (cur['avg_ret'], new['avg_ret']) == pytest.approx((-20.585, -5.585), abs=0.006)
    assert new['excess_return'] == -5.2          # 0050 持平，只付 ETF 來回成本 0.385%
    assert new['port_dd'] > cur['port_dd']


def test_break_on_last_bar_is_not_counted_as_market_exit():
    out = mx.compare([_sig('A', 0)], {'A': _bars([100, 100, 98])}, ['D000', 'D001', 'D002'],
                     ({'D000'}, {'D000'}, {'D002'}), _bench(3))['HYBRID']['new']
    assert (out['n'], out['open_count'], out['market_exits']) == (0, 1, 0)


def test_current_equals_engine_with_position_cap():
    """只擋買進＝引擎的正式持倉規則＋持倉上限，沒有另一套算法。"""
    bars = {'A': _bars([100, 100, 118, 100]), 'B': _bars([100, 100, 84, 84])}
    signals = [_sig('A', 0, 2.0), _sig('B', 0)]
    out = mx.compare(signals, bars, sorted(bars['A']), ({'D000'}, set(), set()), _bench(4))['HYBRID']['current']
    stats = engine.simulate(signals, bars, 'HYBRID', _bench(4), rules.MAX_CONCURRENT)['stats']
    assert {k: out[k] for k in stats} == stats


def test_hold_return_and_drawdown():
    assert mx.hold_stats([100, 120, 90, 110]) == {'port_ret': 10.0, 'port_dd': -25.0}


# ── 安全閥 ───────────────────────────────────────────────────────────────────

def test_missing_prices_abort_without_overwriting(tmp_path, monkeypatch):
    docs = tmp_path / 'docs'
    docs.mkdir()
    (docs / 'stocks_index.json').write_text(json.dumps([{'id': '1101', 'name': 'A', 'sector': 'X'}]), encoding='utf-8')
    (docs / 'market_exit.json').write_text('{"old": 1}', encoding='utf-8')
    monkeypatch.setattr(mx, 'ROOT', tmp_path)
    monkeypatch.setattr(mx, 'fetch_price_data', lambda ids, s, e: {i: {} for i in ids})
    with pytest.raises(RuntimeError, match='股價抓取失敗'):
        mx.main()
    assert json.loads((docs / 'market_exit.json').read_text(encoding='utf-8')) == {'old': 1}
