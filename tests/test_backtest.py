from backtest import calc_next_trading_day, calc_stats, simulate_position

TRADING_DAYS = ['20260301', '20260302', '20260303', '20260304', '20260305']

def test_next_trading_day_normal():
    assert calc_next_trading_day('20260301', TRADING_DAYS) == '20260302'

def test_next_trading_day_last():
    # 最後一天沒有下一日
    assert calc_next_trading_day('20260305', TRADING_DAYS) is None

def test_next_trading_day_not_in_list():
    # 訊號日不在交易日清單（例如補假），取最近下一個
    assert calc_next_trading_day('20260301', ['20260303', '20260305']) == '20260303'

def test_simulate_position_tp_hit():
    # 停利 10%，第 3 天漲到 entry * 1.11 → WIN
    prices = {
        '20260302': 100.0,
        '20260303': 105.0,
        '20260304': 112.0,   # 漲超 10%
        '20260305': 95.0,
    }
    result = simulate_position(
        entry_date='20260302', entry_price=100.0, amount=3000,
        prices=prices, trading_days=['20260302','20260303','20260304','20260305'],
        tp=0.10, sl=0.05
    )
    assert result['result'] == 'WIN'
    assert result['exit_date'] == '20260304'
    assert abs(result['return_pct'] - 12.0) < 0.1

def test_simulate_position_sl_hit():
    # 停損 5%，第 2 天跌到 entry * 0.94 → LOSS
    prices = {
        '20260302': 100.0,
        '20260303': 94.0,    # 跌超 5%
        '20260304': 88.0,
    }
    result = simulate_position(
        entry_date='20260302', entry_price=100.0, amount=3000,
        prices=prices, trading_days=['20260302','20260303','20260304'],
        tp=0.10, sl=0.05
    )
    assert result['result'] == 'LOSS'
    assert result['exit_date'] == '20260303'

def test_simulate_position_open():
    # 兩天都沒觸發 → OPEN
    prices = {
        '20260302': 100.0,
        '20260303': 103.0,
    }
    result = simulate_position(
        entry_date='20260302', entry_price=100.0, amount=3000,
        prices=prices, trading_days=['20260302','20260303'],
        tp=0.10, sl=0.05
    )
    assert result['result'] == 'OPEN'

def test_calc_stats_basic():
    trades = [
        {'result': 'WIN',  'return_pct': 10.0, 'holding_days': 5},
        {'result': 'WIN',  'return_pct': 12.0, 'holding_days': 3},
        {'result': 'LOSS', 'return_pct': -5.0, 'holding_days': 2},
        {'result': 'OPEN', 'return_pct': None, 'holding_days': None},
    ]
    stats = calc_stats(trades)
    assert stats['total'] == 3       # OPEN 不計
    assert stats['wins'] == 2
    assert stats['losses'] == 1
    assert abs(stats['win_rate'] - 2/3) < 0.001
    assert abs(stats['avg_return'] - (10+12-5)/3) < 0.001
    assert stats['open_count'] == 1

from backtest import load_buy_signals
import tempfile, json, os

def _make_summary(date_str, signals):
    """建立最小 summary.json fixture"""
    sectors = {}
    for sid, name, sig in signals:
        sectors.setdefault('測試族群', {'stocks': []})
        sectors['測試族群']['stocks'].append({
            'id': sid, 'name': name, 'price': 100.0,
            'signal': sig, 'rsi': 50, 'ret_20d': 5.0,
            'cv_sharpe': 0, 'cv_win_rate': 0, 'news': [], 'chip': {}
        })
    return {'date': date_str, 'sectors': sectors}

def test_load_buy_signals_basic(tmp_path):
    # 建立兩天的 summary.json
    for date_str, signals in [
        ('20260301', [('2330', '台積電', 'BUY'), ('2317', '鴻海', 'HOLD')]),
        ('20260302', [('2330', '台積電', 'HOLD'), ('2317', '鴻海', 'BUY')]),
    ]:
        d = tmp_path / date_str
        d.mkdir()
        (d / 'summary.json').write_text(
            json.dumps(_make_summary(date_str, signals)), encoding='utf-8')

    sigs = load_buy_signals(str(tmp_path), start_date='20260301')
    assert len(sigs) == 2
    assert sigs[0] == {'date': '20260301', 'stock_id': '2330',
                        'stock_name': '台積電', 'signal_close': 100.0,
                        'cv_sharpe': 0, 'cv_win_rate': 0}
    assert sigs[1]['stock_id'] == '2317'

def test_load_buy_signals_dedup(tmp_path):
    # 同一個股同一天出現在兩個族群，只算一次
    d = tmp_path / '20260301'
    d.mkdir()
    sectors = {
        'A': {'stocks': [{'id': '2330', 'name': '台積電', 'price': 100.0,
                          'signal': 'BUY', 'rsi': 50, 'ret_20d': 0,
                          'cv_sharpe': 0, 'cv_win_rate': 0, 'news': [], 'chip': {}}]},
        'B': {'stocks': [{'id': '2330', 'name': '台積電', 'price': 100.0,
                          'signal': 'BUY', 'rsi': 50, 'ret_20d': 0,
                          'cv_sharpe': 0, 'cv_win_rate': 0, 'news': [], 'chip': {}}]},
    }
    (d / 'summary.json').write_text(
        json.dumps({'date': '20260301', 'sectors': sectors}), encoding='utf-8')

    sigs = load_buy_signals(str(tmp_path), start_date='20260301')
    assert len(sigs) == 1   # 去重

from backtest import run_backtest_combo, run_all_backtests

def test_run_backtest_combo_integration():
    signals = [
        {'date': '20260301', 'stock_id': '2330', 'stock_name': '台積電', 'amount': 3000},
        {'date': '20260302', 'stock_id': '2317', 'stock_name': '鴻海',   'amount': 3000},
    ]
    price_data = {
        '2330': {
            '20260302': {'open': 100.0, 'close': 100.0, 'high': 100.0, 'low': 100.0},
            # prev_close=106; (111-106)/106 ≈ 4.7% < 5% → state=SELL_OPEN (not PULLBACK)
            '20260303': {'open': 100.0, 'close': 106.0, 'high': 106.0, 'low': 100.0},
            '20260304': {'open': 100.0, 'close': 111.0, 'high': 111.0, 'low': 100.0},  # TP10% → SELL_OPEN
            '20260305': {'open': 112.0, 'close': 112.0, 'high': 112.0, 'low': 111.0},  # sell at open → WIN
        },
        '2317': {
            '20260303': {'open': 200.0, 'close': 200.0, 'high': 200.0, 'low': 200.0},
            '20260304': {'open': 200.0, 'close': 188.0, 'high': 200.0, 'low': 188.0},  # SL5% → LOSS
        },
    }
    trading_days = ['20260301','20260302','20260303','20260304','20260305']
    result = run_backtest_combo(signals, price_data, trading_days, tp=0.10, sl=0.05)
    assert result['stats']['total'] == 2
    assert result['stats']['wins'] == 1
    assert result['stats']['losses'] == 1
    assert result['stats']['win_rate'] == 0.5

def _repeat_signals(n_days, closes):
    """每天都有同一檔的訊號；closes 為各日收盤（開盤同價）。"""
    days = [f'202603{i:02d}' for i in range(1, n_days + 1)]
    px = {'2330': {d: {'open': c, 'high': c, 'low': c, 'close': c} for d, c in zip(days, closes)}}
    return [{'date': d, 'stock_id': '2330', 'stock_name': '台積電'} for d in days[:-1]], px, days


def test_position_limit_caps_simultaneous_holdings():
    """都還沒出場時，同一檔最多投入 10,000（3,000×3＋1,000）。"""
    signals, px, days = _repeat_signals(8, [100.0] * 8)
    r = run_backtest_combo(signals, px, days, tp=0.10, sl=0.10, fixed=True)
    assert [t['amount'] for t in r['trades']] == [3000, 3000, 3000, 1000]


def test_position_limit_is_released_after_exit():
    """出場後額度要釋放：曾經每檔累計 4 筆後就永遠不再進場，近 3 年 3,087 筆訊號只用了 334 筆。"""
    # 每三天漲一次 20% 觸發停利，前一筆出場後的新訊號必須能進場
    closes = [100.0 * 1.2 ** (i // 3) for i in range(24)]
    signals, px, days = _repeat_signals(24, closes)
    r = run_backtest_combo(signals, px, days, tp=0.10, sl=0.10, fixed=True)
    assert max(t['entry_date'] for t in r['trades']) >= days[20]


def test_run_all_backtests_keys():
    signals = [
        {'date': '20260301', 'stock_id': '2330', 'stock_name': '台積電', 'amount': 3000},
    ]
    price_data = {
        '2330': {'20260302': {'open': 100.0, 'close': 115.0}},  # TP hit for all TP configs
    }
    trading_days = ['20260301', '20260302']
    result = run_all_backtests(signals, price_data, trading_days)
    assert set(result.keys()) == {
        'TP15_SL10','TP15_SL12','TP15_SL15',
        'TP18_SL10','TP18_SL12','TP18_SL15',
        'TP20_SL10','TP20_SL12','TP20_SL15',
        'MA5_MA10',
    }


def _ma_prices():
    # 10 天 100 暖身 → 進場 → 漲到 120 → 跌破 MA5（賣半）→ 跌破 MA10（清倉）
    closes = [100] * 10 + [105, 110, 115, 120, 118, 112, 108, 100, 95]
    days = [f'2026{i:04d}' for i in range(1, len(closes) + 1)]
    return days, {d: {'open': c, 'close': c} for d, c in zip(days, closes)}


def test_simulate_position_ma_half_then_all():
    from backtest import simulate_position_ma
    days, px = _ma_prices()
    r = simulate_position_ma('20260010', 100.0, 3000, px, days)
    # 半倉於 d17 開盤 108 賣出，剩餘於 d18 開盤 100 出清 → 均價 104、+4%
    assert (r['result'], r['exit_date'], r['exit_price'], r['return_pct']) == ('WIN', '20260018', 104.0, 4.0)


def test_simulate_position_ma_half_sold_still_open():
    from backtest import simulate_position_ma
    days, px = _ma_prices()
    r = simulate_position_ma('20260010', 100.0, 3000, px, days[:17])
    assert r['result'] == 'OPEN' and r['exit_state'] == 'HALF_SOLD'


def test_filter_bias_ma10():
    from backtest import filter_bias_ma10
    mk = lambda last: {f'202601{i:02d}': {'close': 100.0 if i < 11 else last} for i in range(1, 12)}
    px = {'A': mk(101.0), 'B': mk(110.0),                      # 乖離 ~0.9% 留、~9% 剔除
          'C': {f'202601{i:02d}': {'close': 100.0} for i in range(1, 6)}}  # MA10 資料不足剔除
    out = filter_bias_ma10([{'stock_id': k, 'date': '20260111'} for k in 'ABC'], px)
    assert [s['stock_id'] for s in out] == ['A']


def test_signal_tags_from_prices():
    """參考訊號由回測當下的股價算出（雲端沒有 backtest_cache，網頁曾全部顯示「?」）。"""
    from backtest import signal_tags
    days = [d.strftime('%Y%m%d') for d in pd.bdate_range('2026-01-01', periods=70)]
    bars = {d: {'close': 100.0, 'volume': 1000.0} for d in days}
    bars[days[-1]] = {'close': 101.0, 'volume': 2000.0}          # 最後一天量增價漲
    sig = {'stock_id': 'A', 'date': days[-1], 'cv_sharpe': 0.5, 'cv_win_rate': 0.5}
    assert signal_tags(sig, bars) == {'momentum': True, 'dual': True, 'action_list': True}
    quiet = {**sig, 'date': days[-2], 'cv_sharpe': 0.1}           # 量縮、夏普不足
    assert signal_tags(quiet, bars) == {'momentum': False, 'dual': False, 'action_list': False}
    early = {**sig, 'date': days[20]}                            # 暖身不足 60 根 → 無法判定
    assert signal_tags(early, bars)['momentum'] is None


def test_run_backtest_combo_attaches_0050_excess():
    from benchmark import Benchmark
    signals = [{'date': '20260301', 'stock_id': '2330', 'stock_name': '台積電', 'amount': 3000}]
    price_data = {'2330': {
        '20260302': {'open': 100.0, 'close': 100.0},
        '20260303': {'open': 100.0, 'close': 116.0},   # 固定 TP15 收盤觸發 → +16%
    }}
    bench = Benchmark({'20260302': {'open': 50.0, 'close': 50.0},
                       '20260303': {'open': 50.0, 'close': 51.0}})   # 0050 同期 +2%
    r = run_backtest_combo(signals, price_data, ['20260301', '20260302', '20260303'],
                           tp=0.15, sl=0.10, fixed=True, bench=bench)
    assert r['trades'][0]['bench_return_pct'] == 2.0
    s = r['stats']
    # 兩邊各扣來回成本（個股 0.585%、0050 0.385%）：(16 − 0.585) − (2 − 0.385) = 13.8
    assert (s['bench_n'], s['bench_avg_return'], s['excess_return'], s['beat_rate']) == \
        (1, round(2.0 - 0.385, 2), 13.8, 1.0)


def test_calc_stats_without_bench_has_no_excess_fields():
    s = calc_stats([{'result': 'WIN', 'return_pct': 5.0, 'holding_days': 1}])
    assert 'excess_return' not in s


import pandas as pd


class _FakeDL:
    def taiwan_stock_daily(self, stock_id, start_date, end_date):
        return pd.DataFrame({'date': ['2025-08-13', '2025-08-25'], 'open': [540.0, 142.0],
                             'max': [550.0, 145.0], 'min': [535.0, 140.0], 'close': [546.0, 143.0],
                             'Trading_Volume': [1000, 4100]})


def test_fetch_price_data_returns_adjusted_prices(monkeypatch):
    import backtest
    monkeypatch.setattr(backtest, 'fetch_events',
                        lambda sid, s, e: [{'date': '20250825', 'factor': 0.25, 'shares': True}])
    px = backtest.fetch_price_data(_FakeDL(), ['2327'], '2025-08-01', '2025-08-31')['2327']
    assert px['20250813']['close'] == 136.5 and px['20250825']['close'] == 143.0
    assert px['20250813']['volume'] == 4000     # 一拆四：舊股數換算成新股數，量比才可比


def test_fetch_price_data_event_failure_empties_stock(monkeypatch):
    # 事件表抓不到 → 該股回空，backtest_all 據此中止，不發佈半還原結果
    import backtest

    def down(sid, s, e):
        raise ConnectionError('quota')
    monkeypatch.setattr(backtest, 'fetch_events', down)
    assert backtest.fetch_price_data(_FakeDL(), ['2327'], '2025-08-01', '2025-08-31') == {'2327': {}}
