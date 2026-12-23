import json

import pytest

import backtest
import engine
import rules
from backtest import load_buy_signals
from benchmark import Benchmark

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


def _write_report(root, date_str, stock):
    (root / date_str).mkdir()
    (root / date_str / 'summary.json').write_text(json.dumps(
        {'date': date_str, 'sectors': {'X': {'stocks': [{'id': 'A', 'name': '甲', 'signal': 'BUY', **stock}]}}}),
        encoding='utf-8')


def _trend(n=70, step=0.2):
    """每天漲一點的日 K：多頭排列、乖離 MA10 約 1%。"""
    days = [d.strftime('%Y%m%d') for d in pd.bdate_range('2026-01-01', periods=n)]
    return days, {d: {'open': 100 + i * step, 'close': 100 + i * step} for i, d in enumerate(days)}


def test_gate_signals_use_report_averages_else_bars(tmp_path):
    """報告有均線就用報告的；舊報告沒有均線，由日 K 重算。大盤一律看加權指數日 K。"""
    days, bars = _trend()
    falling = {d: {'open': 200 - i, 'close': 200 - i} for i, d in enumerate(days)}
    far = {'price': 100.0, 'ma5': 95.0, 'ma10': 90.0, 'ma20': 85.0, 'ma60': 80.0}      # 乖離 11%，不通過
    _write_report(tmp_path, days[-2], {'price': 999.0, 'cv_sharpe': 0.7})                # 舊報告
    _write_report(tmp_path, days[-1], {**far, 'cv_sharpe': 0.7})
    _write_report(tmp_path, days[10], {'price': 999.0})                                  # 不到 60 根，算不出均線
    got = backtest.load_gate_signals({'A': bars, 'TAIEX': bars}, '20260101', str(tmp_path))
    assert got == [{'date': days[-2], 'stock_id': 'A', 'stock_name': '甲', 'sharpe': 0.7}]
    assert backtest.load_gate_signals({'A': bars, 'TAIEX': falling}, '20260101', str(tmp_path)) == []
    assert backtest.load_gate_signals({'A': bars, 'TAIEX': {}}, '20260101', str(tmp_path)) == []


def test_run_all_puts_the_current_rule_first():
    """現行規則＝正式持倉閘門的訊號＋HYBRID＋持倉上限；其餘 14 種出場用選定來源的訊號。"""
    days, bars = _trend()
    ids = [f'S{i:02d}' for i in range(rules.MAX_CONCURRENT + 3)]
    gate = [{'date': days[60], 'stock_id': s, 'stock_name': s, 'sharpe': 1.0} for s in ids]
    combos = backtest.run_all(gate[:1], gate, {s: bars for s in ids}, Benchmark({}))
    assert list(combos) == [backtest.CURRENT, *engine.EXIT_RULES] and len(combos) == 15
    assert len(combos[backtest.CURRENT]['trades']) == rules.MAX_CONCURRENT
    assert len(combos['HYBRID']['trades']) == 1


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


import pandas as pd


class _FakeDL:
    """第一組金鑰額度用完、第二組可用的 FinMind。"""
    def __init__(self, token):
        self.token = token

    def taiwan_stock_daily(self, stock_id, start_date, end_date):
        if self.token == 0:
            raise Exception('Requests reach the upper limit. https://finmindtrade.com/')
        return pd.DataFrame({'date': ['2025-08-13', '2025-08-25'], 'open': [540.0, 142.0],
                             'max': [550.0, 145.0], 'min': [535.0, 140.0], 'close': [546.0, 143.0],
                             'Trading_Volume': [1000, 4100]})


@pytest.fixture
def two_tokens(monkeypatch):
    """2026-12-23 每週回測曾因只用第一組金鑰抓股價而中止，第二組其實還有額度。"""
    import datafeed
    monkeypatch.setattr(datafeed, 'collect_tokens', lambda: None)
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['a', 'b'])
    monkeypatch.setattr(datafeed, '_finmind_token_idx', 0)
    monkeypatch.setattr(datafeed, '_finmind_tripped', None)
    monkeypatch.setattr(datafeed, 'make_dataloader', lambda: _FakeDL(datafeed._finmind_token_idx))
    monkeypatch.setattr(datafeed.time, 'sleep', lambda s: None)


def test_fetch_price_data_returns_adjusted_prices(two_tokens, monkeypatch):
    import backtest
    monkeypatch.setattr(backtest, 'fetch_events',
                        lambda sid, s, e: [{'date': '20250825', 'factor': 0.25, 'shares': True}])
    px = backtest.fetch_price_data(['2327'], '2025-08-01', '2025-08-31')['2327']
    assert px['20250813']['close'] == 136.5 and px['20250825']['close'] == 143.0
    assert px['20250813']['volume'] == 4000     # 一拆四：舊股數換算成新股數，量比才可比


def test_fetch_price_data_event_failure_empties_stock(two_tokens, monkeypatch):
    # 事件表抓不到 → 該股回空，backtest_all 據此中止，不發佈半還原結果
    import backtest

    def down(sid, s, e):
        raise ConnectionError('quota')
    monkeypatch.setattr(backtest, 'fetch_events', down)
    assert backtest.fetch_price_data(['2327'], '2025-08-01', '2025-08-31') == {'2327': {}}
