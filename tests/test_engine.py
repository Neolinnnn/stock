"""engine.simulate()：進出場時點、成本、重複進場、持倉上限、統計（spec 驗收 6～11）。"""
import json
from pathlib import Path

import engine
import rules
from benchmark import Benchmark

ENTRIES = json.loads((Path(__file__).parent / 'fixtures/engine_entries.json').read_text(encoding='utf-8'))
NO_BENCH = Benchmark({})


def _days(n):
    return [f'2026{i:04d}' for i in range(1, n + 1)]


def _bars(rows):
    """rows：每日收盤，或 (開盤, 收盤)；日期為 20260001 起的流水號。"""
    rows = [r if isinstance(r, tuple) else (r, r) for r in rows]
    return {d: {'open': o, 'high': max(o, c), 'low': min(o, c), 'close': c} for d, (o, c) in zip(_days(len(rows)), rows)}


def _sig(sid, day=1, sharpe=1.0):
    return {'date': f'2026{day:04d}', 'stock_id': sid, 'stock_name': sid, 'sharpe': sharpe}


def _one(rows, rule, bench=NO_BENCH, **kw):
    r = engine.simulate([_sig('A', **kw)], {'A': _bars(rows)}, rule, bench)
    return r['trades'][0], r['stats']


def test_take_profit_sells_at_next_open_after_cost():
    """觸發日收盤 118、隔天開盤 115、進場 100 → 出場 115，毛 +15%、淨 +14.415%。"""
    t, s = _one([100, (100, 101), (110, 118), (115, 116)], 'TP18_SL15')
    assert (t['entry_date'], t['entry_price']) == ('20260002', 100)
    assert (t['trigger_date'], t['exit_date'], t['exit_price'], t['reason']) == ('20260003', '20260004', 115, 'TP')
    assert (t['gross_pct'], t['ret_pct'], t['days']) == (15.0, 14.415, 2)
    assert (s['n'], s['wins'], s['open_count']) == (1, 1, 0)


def test_entry_day_close_does_not_trigger():
    """進場當天收盤就跌破停損，要到隔天收盤才判斷。"""
    t, _ = _one([100, (100, 80), (90, 95), 95], 'TP18_SL15')
    assert t['open'] and t['trigger_date'] is None


def test_small_gain_is_a_loss_after_cost():
    t, s = _one([100, 100, (100, 118), (100.5, 100)], 'TP18_SL15')
    assert (t['gross_pct'], t['ret_pct']) == (0.5, -0.085)
    assert (s['wins'], s['win_rate']) == (0, 0)


def test_no_reentry_until_sold():
    """連續 5 天出訊號只進場 1 筆；出場後的新訊號可以再進場。"""
    rows = [100, 100, 100, 100, (100, 118), (118, 100), 100, 100]
    r = engine.simulate([_sig('A', d) for d in range(1, 8)], {'A': _bars(rows)}, 'TP18_SL15', NO_BENCH)
    # 20260005 觸發、20260006 開盤賣出；20260006 的訊號於 20260007 再進場
    assert [(t['signal_date'], t['exit_date']) for t in r['trades']] == [('20260001', '20260006'), ('20260006', None)]


def test_open_trades_are_reported_separately():
    """一筆已結算淨 +10%、一筆未平倉淨 −20% → 平均 +10%、含未平倉 −5%、勝率 100%。"""
    c = rules.ROUND_TRIP_COST_PCT
    bars = {'A': _bars([100, 100, (100, 118), (110 + c, 110)]), 'B': _bars([100, 100, 90, (90, 80 + c)])}
    s = engine.simulate([_sig('A'), _sig('B')], bars, 'TP18_SL15', NO_BENCH)['stats']
    assert (s['n'], s['win_rate'], s['avg_ret'], s['open_count'], s['avg_ret_with_open']) == (1, 1.0, 10.0, 1, -5.0)


def test_cap_takes_highest_sharpe():
    ids = [f'S{i:02d}' for i in range(15)]
    r = engine.simulate([_sig(s, sharpe=i) for i, s in enumerate(ids)], {s: _bars([100] * 4) for s in ids},
                        'HYBRID', NO_BENCH, max_positions=rules.MAX_CONCURRENT)
    assert sorted(t['stock_id'] for t in r['trades']) == ids[-rules.MAX_CONCURRENT:]


def test_cap_frees_the_slot_on_the_trigger_day():
    """上限 1 檔：A 觸發當天的新訊號與 A 的賣出同在隔日開盤，名額可用。"""
    r = engine.simulate([_sig('A'), _sig('B', 2), _sig('C', 3)],
                        {'A': _bars([100, 100, 80, 80, 80]), 'B': _bars([100] * 5), 'C': _bars([100] * 5)},
                        'HYBRID', NO_BENCH, max_positions=1)
    assert [t['stock_id'] for t in r['trades']] == ['A', 'C']


def test_suspension_postpones_entry_and_exit():
    """停牌（開盤價 0）順延到下一個有開盤價的交易日。"""
    t, _ = _one([100, (0, 0), (100, 100), (90, 84), (0, 0), (82, 82)], 'TP18_SL15')
    assert (t['entry_date'], t['trigger_date'], t['exit_date'], t['exit_price']) == \
        ('20260003', '20260004', '20260006', 82)


def test_trailing_stop_has_no_take_profit():
    """漲 30% 不停利；從最高收盤 130 回落 15%（110.5）才賣。"""
    t, _ = _one([100, 100, 130, 111, (111, 110), (109, 109)], 'TRAIL15')
    assert (t['trigger_date'], t['reason'], t['exit_price']) == ('20260005', 'TRAIL', 109)


def test_ma_exit_sells_half_then_all():
    # 10 天 100 暖身，d11 進場 → d16 跌破 MA5（d17 開盤 108 賣一半）→ d17 跌破 MA10（d18 開盤 100 清倉）
    rows = [100] * 10 + [100, 110, 115, 120, 118, 112, 108, 100, 95]
    r = engine.simulate([_sig('A', 10)], {'A': _bars(rows)}, 'MA5_MA10', NO_BENCH)
    t = r['trades'][0]
    assert (t['exit_date'], t['exit_price'], t['gross_pct'], t['reason']) == ('20260018', 104, 4.0, 'MA10')


def test_max_hold_applies_except_hybrid():
    rows = [100] * 70
    assert _one(rows, 'TP18_SL15')[0]['reason'] == 'MAX'
    assert _one(rows, 'TP18_SL15')[0]['days'] == engine.MAX_HOLD_DAYS + 1   # 第 60 天觸發，隔天開盤賣
    assert _one(rows, 'HYBRID')[0]['open']


def test_0050_is_open_to_open_and_net():
    bench = Benchmark(_bars([50, (50, 51), 52, (52, 40)]))
    t, s = _one([100, 100, (100, 118), (115, 115)], 'TP18_SL15', bench)
    assert t['bench_pct'] == round(4.0 - rules.BENCH_COST_PCT, 3)
    assert (s['bench_n'], s['excess_return'], s['beat_rate']) == (1, 10.8, 1.0)


def test_no_trades():
    s = engine.simulate([], {}, 'HYBRID', NO_BENCH)['stats']
    assert (s['n'], s['open_count'], s['win_rate'], s['avg_ret_with_open']) == (0, 0, None, None)


def test_fourteen_exit_rules():
    assert len(engine.EXIT_RULES) == 14


def test_triggers_match_pre_merge_engines():
    """302 筆進場的觸發日與原因，和合併前的引擎全部相同（固定停利18%／停損15%、均線分批）。"""
    bars = {sid: {d: {'open': o, 'high': h, 'low': lo, 'close': c} for d, o, h, lo, c in rows}
            for sid, rows in ENTRIES['bars'].items()}
    diff = []
    for sid, signal, entry, price, tp_day, tp_why, ma_day, ma_why in ENTRIES['rows']:
        s = {'date': signal, 'stock_id': sid, 'stock_name': sid}
        tp, ma = (engine.simulate([s], bars, r, NO_BENCH)['trades'][0] for r in ('TP18_SL15', 'MA5_MA10'))
        got = (tp['entry_date'], tp['trigger_date'], tp['reason'], ma['trigger_date'], ma['reason'])
        # 合併前的紀錄只記成交了的均線出場；最後一天才觸發的，新引擎會列出觸發日但仍算未平倉
        if ma['open']:
            got = (*got[:3], None, None)
        if got != (entry, tp_day, tp_why, ma_day, ma_why):
            diff.append((sid, signal, got, (tp_day, tp_why, ma_day, ma_why)))
    assert diff == []


# ── 大盤轉弱強制出場、投組報酬（大盤轉弱比較、訊號實驗室用）────────────────────

def _market(rows, weak, rule='HYBRID'):
    r = engine.simulate([_sig('A')], {'A': _bars(rows)}, rule, NO_BENCH, exit_days={f'2026{d:04d}' for d in weak})
    return r['trades'][0]


def test_market_break_sells_at_next_open():
    # 20260002 開盤 100 進場；20260003 大盤轉弱 → 20260004 開盤 97 賣出（不是收盤 95）
    t = _market([100, 100, 98, (97, 95), 80], weak=[3, 4])
    assert (t['reason'], t['trigger_date'], t['exit_date'], t['exit_price']) == ('MARKET', '20260003', '20260004', 97)


def test_market_break_on_entry_day_counts():
    t = _market([100, 100, 98, 95], weak=[2])
    assert (t['reason'], t['exit_date']) == ('MARKET', '20260003')


def test_stop_loss_before_market_break_is_kept():
    t = _market([100, 100, 84, 80, 70], weak=[3, 4])
    assert (t['reason'], t['exit_date']) == ('SL', '20260004')


def test_market_break_on_last_bar_stays_open():
    t = _market([100, 100, 98], weak=[3])
    assert t['open'] and t['exit_date'] is None


def test_portfolio_return_and_drawdown():
    """上限 2 檔、一檔進場：100 → 收盤 110 → 收盤 84 停損 → 隔天開盤 85 賣出。"""
    bars = {'A': _bars([100, (100, 100), 110, 84, (85, 90)])}
    trades = engine.simulate([_sig('A')], bars, 'HYBRID', NO_BENCH)['trades']
    p = engine.portfolio(trades, bars, _days(5), 2)
    final = 1 + (-15 - rules.ROUND_TRIP_COST_PCT) / 100 / 2
    assert p == {'port_ret': round((final - 1) * 100, 1), 'port_dd': round((0.92 / 1.05 - 1) * 100, 1)}


def test_portfolio_keeps_last_price_while_suspended():
    """持有中停牌（當天沒有日 K）沿用前一日收盤價，不可當成損益歸零；期間外的日子不計。"""
    bars = {'A': _bars([100, 100, 90, 90, 90])}
    del bars['A']['20260004']
    trades = engine.simulate([_sig('A')], bars, 'HYBRID', NO_BENCH)['trades']
    assert engine.portfolio(trades, bars, _days(4), 1) == {'port_ret': -10.0, 'port_dd': -10.0}


def test_walk_forward_splits_by_signal_date():
    bars = {'A': _bars([100, 100, 120, 120, 120]), 'B': _bars([100, 100, 100, 80, 80, 80])}
    trades = engine.simulate([_sig('A', 1), _sig('B', 2)], bars, 'TP18_SL15', NO_BENCH)['trades']
    s = engine.walk_forward(trades, '20260001')
    assert (s['n'], s['wf_front']['win_rate'], s['wf_back']['win_rate']) == (2, 1.0, 0.0)


def test_open_trade_reports_half_price_only_when_half_is_sold():
    """賣掉一半後仍持有時，網頁要靠 half_price 用新收盤價重算未實現損益。"""
    rows = [100] * 10 + [100, 120, 130, 125, 118, 119]
    r = engine.simulate([_sig('A', 10)], {'A': _bars(rows)}, 'MA5_MA10', NO_BENCH)['trades'][0]
    assert r['open'] and r['half_price'] == 119
    assert r['gross_pct'] == 19.0
    assert 'half_price' not in engine.simulate([_sig('A', 10)], {'A': _bars([100] * 12)}, 'TRAIL15', NO_BENCH)['trades'][0]
