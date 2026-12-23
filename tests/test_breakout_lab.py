"""backtest_breakout_lab：同股不重複進場、逐筆 0050 對照與 vs 0050 統計。"""
import json

import pandas as pd

import backtest_breakout_lab as bo
from benchmark import Benchmark

DAYS = [d.strftime('%Y%m%d') for d in pd.bdate_range('2026-01-01', periods=40)]


def _stock():
    """先每日 +2% 漲 12 天，再每日 −3%：TP18 與追蹤停損 15% 都會在期間內出場。"""
    closes = [100 * 1.02 ** i if i <= 12 else 100 * 1.02 ** 12 * 0.97 ** (i - 12)
              for i in range(len(DAYS))]
    return pd.DataFrame({'date': DAYS, 'open': closes, 'high': closes, 'low': closes,
                         'close': closes, 'volume': 1000.0})


def _bench():
    """0050：開盤固定 100、收盤每日 +1，同期報酬可直接手算。"""
    return Benchmark({d: {'open': 100.0, 'close': 100.0 + i} for i, d in enumerate(DAYS)})


def _sig(i):
    return {'date': DAYS[i], 'stock_id': '2330'}


def test_build_trades_skips_reentry_and_attaches_0050():
    bench = _bench()
    trades = bo.build_trades([_sig(38), _sig(0), _sig(2)], {'2330': _stock()}, bench)
    # day2 時 day0 的倉位尚未出場 → 略過；day38 時已出場 → 再進場
    assert [t['sig']['date'] for t in trades] == [DAYS[0], DAYS[38]]
    first = trades[0]
    for ex in bo.EXITS:
        r = first['exits'][ex]
        assert r is not None
        assert first['bench'][ex] == bench.ret_pct(first['entry_date'], r['exit'])
    # 最後一天才進場、之後無 K 棒 → 未結算，無 0050 對照
    assert trades[1]['exits']['TRAIL15'] is None and trades[1]['bench']['TRAIL15'] is None


def test_exit_stats_reports_excess_vs_0050():
    trades = bo.build_trades([_sig(0), _sig(30)], {'2330': _stock()}, _bench())
    stats, mid = bo.exit_stats(trades)
    assert mid == DAYS[30]
    for ex in bo.EXITS:
        settled = [t for t in trades if t['exits'][ex]]
        # 兩邊各扣來回成本：個股 0.585%、0050 0.385%
        want = sum((t['exits'][ex]['ret'] * 100 - 0.585) - (t['bench'][ex] - 0.385)
                   for t in settled) / len(settled)
        assert stats[ex]['n'] == len(settled)
        assert stats[ex]['excess_return'] == round(want, 2)
        assert {'wf_front', 'wf_back'} <= set(stats[ex])


def test_exit_stats_without_0050_omits_excess():
    trades = bo.build_trades([_sig(0)], {'2330': _stock()}, Benchmark({}))
    stats, _ = bo.exit_stats(trades)
    assert stats['TP18SL15']['n'] == 1 and 'excess_return' not in stats['TP18SL15']


def test_exit_stats_empty():
    stats, mid = bo.exit_stats([])
    assert mid == '' and all(s == {'n': 0, 'wf_front': {'n': 0}, 'wf_back': {'n': 0}}
                             for s in stats.values())


def test_pool_split_separates_hindsight_trades(monkeypatch, tmp_path):
    """追蹤名單是事後選的：股票首次出現在當日即時報告之前的交易要另外統計。"""
    for day, sid in [('20260508', '2330'), (DAYS[-1], '2330')]:      # 05-08 為事後補建，不算
        (tmp_path / 'daily_reports' / day).mkdir(parents=True, exist_ok=True)
        (tmp_path / 'daily_reports' / day / 'summary.json').write_text(
            json.dumps({'sectors': {'X': {'stocks': [{'id': sid}]}}}), encoding='utf-8')
    monkeypatch.setattr(bo, 'ROOT', tmp_path)
    monkeypatch.setattr(bo, 'LIVE_FROM', DAYS[10])
    since = bo.pool_since()
    assert since == {'2330': DAYS[-1]}
    trades = bo.build_trades([_sig(0), _sig(30)], {'2330': _stock()}, _bench())
    split = bo.pool_split(trades, {'2330': DAYS[30]})
    assert (split['before']['TP18SL15']['n'], split['after']['TP18SL15']['n']) == (1, 1)
    never = bo.pool_split(trades, {})                                 # 從未出現在即時報告 → 全算事後
    assert (never['before']['TP18SL15']['n'], never['after']['TP18SL15']['n']) == (2, 0)
