"""backtest_breakout_lab：各出場方式各自不重複進場、前後段與入池前後分開統計。"""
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
    return {'date': DAYS[i], 'stock_id': '2330', 'stock_name': '2330'}


def test_build_trades_skips_reentry_per_exit():
    bars = {'2330': bo.to_bars(_stock())}
    trades = bo.build_trades([_sig(38), _sig(0), _sig(2)], bars, _bench())
    for ex in bo.EXITS:
        # day2 時 day0 的倉位尚未賣出 → 略過；day38 時已賣出 → 再進場，之後沒有 K 棒可賣
        assert [(t['signal_date'], t['open']) for t in trades[ex]] == [(DAYS[0], False), (DAYS[38], True)]
        assert trades[ex][0]['bench_pct'] is not None
    # 三種出場各自判斷：停利先賣出，day15 的訊號只有它能進場
    trades = bo.build_trades([_sig(0), _sig(13)], bars, _bench())
    assert {ex: len(ts) for ex, ts in trades.items()} == {'TP18SL15': 2, 'TRAIL15': 1, 'MA5HALF': 1}


def test_exit_stats_splits_by_main_exit_median():
    stats, mid = bo.exit_stats(bo.build_trades([_sig(0), _sig(30)], {'2330': bo.to_bars(_stock())}, _bench()))
    assert mid == DAYS[30]
    for ex in bo.EXITS:
        assert stats[ex]['excess_return'] is not None
        assert (stats[ex]['wf_front']['n'], stats[ex]['wf_back']['n']) == (stats[ex]['n'], 0)


def test_exit_stats_empty():
    stats, mid = bo.exit_stats(bo.build_trades([], {}, _bench()))
    assert mid == '' and all((s['n'], s['wf_front']['n'], s['win_rate']) == (0, 0, None) for s in stats.values())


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
    trades = bo.build_trades([_sig(0), _sig(30)], {'2330': bo.to_bars(_stock())}, _bench())
    split = bo.pool_split(trades, {'2330': DAYS[30]})
    assert (split['before']['TP18SL15']['n'], split['after']['TP18SL15']['n']) == (1, 1)
    never = bo.pool_split(trades, {})                                 # 從未出現在即時報告 → 全算事後
    assert (never['before']['TP18SL15']['n'], never['after']['TP18SL15']['n']) == (2, 0)
