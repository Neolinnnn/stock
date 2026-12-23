"""FinMind 額度用完的備援（docs/superpowers/specs/2026-12-24-finmind-fallback-design.md）。不打網路。"""
import sys
import types

import pandas as pd
import pytest

import datafeed
import official_feed
import price_adjust

QUOTA = RuntimeError('Requests reach the upper limit.')
official_feed_get = official_feed._get      # conftest 會擋掉連網，這裡留住原函式供測試重試行為


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(datafeed, 'PRICE_CACHE_DIR', tmp_path)
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1'])
    monkeypatch.setattr(datafeed, '_finmind_token_idx', 0)
    monkeypatch.setattr(datafeed, '_finmind_tripped', None)
    monkeypatch.setattr(datafeed.time, 'sleep', lambda *a: None)
    monkeypatch.setattr(price_adjust, '_market_cache', {})
    monkeypatch.setattr(official_feed, '_memo', {})
    monkeypatch.setattr(official_feed, '_down', None)


@pytest.fixture
def no_quota(monkeypatch):
    class _DL:
        def __getattr__(self, name):
            def call(**kw):
                raise QUOTA
            return call
    monkeypatch.setattr(datafeed, 'make_dataloader', lambda: _DL())


def _yahoo(monkeypatch, rows, suffix='.TW'):
    """rows：(日期, 開, 高, 低, 收, 量, 還原收盤, 股利, 分割)；價量已依分割調整，與 Yahoo 相同。"""
    cols = ['Open', 'High', 'Low', 'Close', 'Volume', 'Adj Close', 'Dividends', 'Stock Splits']
    df = pd.DataFrame([r[1:] for r in rows], columns=cols, index=pd.to_datetime([r[0] for r in rows]))

    class _Ticker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, **kw):
            # 真實的 Yahoo 沒有 TAIEX.TW 這種代號
            return df if self.sym.endswith(suffix) and self.sym[0].isdigit() else df.iloc[0:0]
    monkeypatch.setitem(sys.modules, 'yfinance', types.SimpleNamespace(Ticker=_Ticker))


# 8/5 一股拆四股、8/7 配息 1 元；8/4 為停牌填補列。拆分前的實際成交價是 Yahoo 的 4 倍
SPLIT = [
    ('2025-08-01', 25.0, 26.0, 24.0, 25.0, 4000, 24.0, 0, 0),
    ('2025-08-04', 25.0, 25.0, 25.0, 25.0, 0, 24.0, 0, 0),
    ('2025-08-05', 26.0, 27.0, 25.0, 25.0, 8000, 24.0, 0, 4.0),
    ('2025-08-06', 25.0, 25.5, 24.5, 25.0, 5000, 24.0, 0, 0),
    ('2025-08-07', 24.0, 25.0, 23.5, 24.5, 6000, 24.5, 1.0, 0),
]


@pytest.fixture
def calendar(monkeypatch):
    """交易日＝Yahoo 給的日子，沒有缺日。"""
    monkeypatch.setattr(official_feed, 'trading_days', lambda start, end: [])


# ── 個股股價 ─────────────────────────────────────────────────────────────────

def test_finmind_available_never_uses_fallback(monkeypatch):
    class _DL:
        def taiwan_stock_daily(self, **kw):
            return pd.DataFrame({'close': [1.0]})
    monkeypatch.setattr(datafeed, 'make_dataloader', lambda: _DL())
    monkeypatch.setattr(datafeed, 'yf_history', lambda *a: pytest.fail('不該用備援'))
    assert datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2330')['close'].tolist() == [1.0]
    assert datafeed.fallback_note() == ''


def test_quota_returns_raw_prices_from_yahoo(monkeypatch, no_quota, calendar):
    _yahoo(monkeypatch, SPLIT)
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2327', start_date='2025-08-01', end_date='2025-08-07')
    assert df['date'].tolist() == ['2025-08-01', '2025-08-05', '2025-08-06', '2025-08-07']   # 停牌填補列剔除
    assert df['close'].tolist() == [100.0, 25.0, 25.0, 24.5]
    assert df['max'].tolist()[0] == 104.0 and df['Trading_Volume'].tolist()[:2] == [1000, 8000]


def test_quota_raw_plus_events_equals_yahoo_adjusted_return(monkeypatch, no_quota, calendar):
    _yahoo(monkeypatch, SPLIT)
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2327', start_date='2025-08-01', end_date='2025-08-07')
    df = df.assign(date=df['date'].str.replace('-', '')).rename(columns={'max': 'high', 'min': 'low'})
    events = price_adjust.fetch_events('2327', '2025-08-01', '2025-08-07')
    assert [(e['date'], e['shares']) for e in events] == [('20250805', True), ('20250807', False)]
    adj = price_adjust.adjust_df(df, events)['close']
    assert adj.iloc[-1] / adj.iloc[0] == pytest.approx(24.5 / 24.0)


def test_split_on_suspension_filler_row_is_kept(monkeypatch, no_quota, calendar):
    """減資停牌：Yahoo 把分割記在停牌首日的填補列，剔除該列後事件仍要在。"""
    rows = [('2024-10-08', 50.0, 51.0, 49.0, 50.0, 100, 50.0, 0, 0),
            ('2024-10-09', 50.0, 50.0, 50.0, 50.0, 0, 50.0, 0, 0.8),
            ('2024-10-21', 52.0, 53.0, 51.0, 52.0, 200, 52.0, 0, 0)]
    _yahoo(monkeypatch, rows, suffix='.TWO')
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='5469', start_date='2024-10-08', end_date='2024-10-21')
    assert df['close'].tolist() == [40.0, 52.0]
    ev = price_adjust.fetch_events('5469', '2024-10-08', '2024-10-21')
    assert [(e['date'], round(e['factor'], 4), e['shares']) for e in ev] == [('20241009', 1.25, True)]


def test_fallback_failure_raises_original_error(monkeypatch, no_quota):
    _yahoo(monkeypatch, SPLIT[:0])
    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('taiwan_stock_daily', stock_id='9999', start_date='2025-08-01')
    with pytest.raises(datafeed.FinMindUnavailable):
        price_adjust.fetch_events('9999', '2025-08-01', '2025-08-07')
    with pytest.raises(datafeed.FinMindUnavailable):      # 沒有替代來源的資料表
        datafeed.finmind_fetch('taiwan_stock_per_pbr', stock_id='2330', start_date='2025-08-01')
    assert datafeed.fallback_note() == ''


MI_INDEX = {'stat': 'OK', 'tables': [{'title': '指數'}, {
    'fields': ['證券代號', '證券名稱', '成交股數', '開盤價', '最高價', '最低價', '收盤價'],
    'data': [['2327', '國巨', '9,000', '24.60', '25.10', '24.20', '24.90'], ['2330', '台積電', '0', '--', '--', '--', '--']]}]}
OTC_QUOTES = {'stat': 'ok', 'tables': [{
    'fields': ['代號', '名稱', '收盤', '漲跌', '開盤', '最高', '最低', '成交股數'],
    'data': [['3105', '穩懋', '88.00', '1', '87.00', '89.00', '86.00', '700']]}]}


def test_days_missing_from_yahoo_are_filled_with_official_quotes(monkeypatch, no_quota):
    """Yahoo 缺 8/8（最新一天）、8/6 是零成交的假資料：都以官方原始價補上；8/4 官方也沒成交＝真停牌，不補。"""
    rows = [r if r[0] != '2025-08-06' else ('2025-08-06', 25.0, 25.0, 25.0, 25.0, 0, 24.0, 0, 0) for r in SPLIT]
    _yahoo(monkeypatch, rows)
    monkeypatch.setattr(official_feed, 'trading_days', lambda s, e: [
        d for d in ('2025-07-31', *(r[0] for r in SPLIT), '2025-08-08') if s <= d <= e])
    halted = {'tables': [{**MI_INDEX['tables'][1], 'data': MI_INDEX['tables'][1]['data'][1:]}]}
    seen = _official(monkeypatch, {'date=20250804': halted, 'MI_INDEX': MI_INDEX, 'dailyQuotes': OTC_QUOTES})
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2327', start_date='2025-07-31', end_date='2025-08-08')
    assert df['date'].tolist() == ['2025-08-01', '2025-08-05', '2025-08-06', '2025-08-07', '2025-08-08']
    assert df['close'].tolist() == [100.0, 25.0, 24.9, 24.5, 24.9]
    assert df.iloc[-1][['open', 'max', 'min', 'close', 'Trading_Volume']].tolist() == [24.6, 25.1, 24.2, 24.9, 9000]
    assert len(seen) == 6 and not any('20250731' in u for u in seen)      # 上市前的日子不查


def test_missing_day_without_official_quote_stays_missing(monkeypatch, no_quota):
    _yahoo(monkeypatch, SPLIT)
    monkeypatch.setattr(official_feed, 'trading_days', lambda s, e: ['2025-08-08'])
    _official(monkeypatch, {'MI_INDEX': MI_INDEX, 'dailyQuotes': OTC_QUOTES})
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2330', start_date='2025-08-01', end_date='2025-08-08')
    assert df['date'].iloc[-1] == '2025-08-07'


def test_official_site_down_stops_after_first_failure(monkeypatch, no_quota):
    """官方網站連不上：第一次失敗後不再重試，否則上百檔各等一輪會拖垮每日掃描。"""
    _yahoo(monkeypatch, SPLIT)
    calls = []

    def down(url, **kw):
        calls.append(url)
        raise ConnectionError('連不上')
    monkeypatch.setattr(official_feed, '_get', official_feed_get)
    monkeypatch.setitem(sys.modules, 'httpx', types.SimpleNamespace(get=down))
    for sid in ('2327', '2330', '2344'):
        with pytest.raises(datafeed.FinMindUnavailable):
            datafeed.finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date='2025-08-01', end_date='2025-08-07')
    assert len(calls) <= 4      # 首次呼叫含重試，之後直接放棄


# ── 指數與三大法人 ───────────────────────────────────────────────────────────

def _official(monkeypatch, pages):
    """pages：{網址片段: 回應}；回傳呼叫過的網址。"""
    seen = []

    def get(url):
        seen.append(url)
        return next(v for k, v in pages.items() if k in url)
    monkeypatch.setattr(official_feed, '_get', get)
    return seen


def test_index_history_from_twse_and_tpex(monkeypatch, no_quota):
    seen = _official(monkeypatch, {
        'MI_5MINS_HIST?date=202511': {'stat': 'OK', 'data': [
            ['114/11/27', '27,000.00', '27,100.00', '26,900.00', '27,050.50'],
            ['114/11/28', '27,000.00', '27,500.00', '26,900.00', '27,400.00']]},
        'MI_5MINS_HIST?date=202512': {'stat': 'OK', 'data': [
            ['114/12/01', '27,400.00', '27,600.00', '27,300.00', '27,500.00']]},
        'indexInfo/inx': {'stat': 'ok', 'tables': [{'data': [
            ['2025/12/01', '250.10', '251.00', '249.00', '250.55', '1.00']]}]},
    })
    df = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date='2025-11-28', end_date='2025-12-01')
    assert df['date'].tolist() == ['2025-11-28', '2025-12-01']
    assert df[['open', 'max', 'min', 'close']].iloc[0].tolist() == [27000.0, 27500.0, 26900.0, 27400.0]
    otc = datafeed.finmind_fetch('taiwan_stock_daily', stock_id='TPEx', start_date='2025-12-01', end_date='2025-12-01')
    assert otc['close'].tolist() == [250.55]
    datafeed.finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date='2025-11-28', end_date='2025-12-01')
    assert len(seen) == 3        # 過去月份已存檔，不重抓


T86 = {'fields': ['證券代號', '證券名稱', '外陸資買進股數(不含外資自營商)', '外陸資賣出股數(不含外資自營商)',
                  '外資自營商買進股數', '外資自營商賣出股數', '投信買進股數', '投信賣出股數',
                  '自營商買進股數(自行買賣)', '自營商賣出股數(自行買賣)', '自營商買進股數(避險)', '自營商賣出股數(避險)',
                  '三大法人買賣超股數']}


def _twse_day(*rows):
    return {'stat': 'OK', **T86, 'data': [list(r) for r in rows]}


def _tpex_day(*rows):
    return {'stat': 'ok', 'tables': [{'fields': ['代號', '名稱', *['x'] * 22], 'data': [list(r) for r in rows]}]}


A = ('2330', '台積電', '5,000', '2,000', '10', '0', '300', '100', '50', '20', '7', '9', '3,238')
B = ('3105', '穩懋', '900', '100', '800', '0', '0', '0', '900', '100', '800', '40', '10', '30',
     '5', '1', '4', '2', '3', '-1', '7', '4', '3', '833')
CLOSED = {'T86': {'stat': '很抱歉，沒有符合條件的資料!'}, 'dailyTrade': _tpex_day()}


def test_institutional_matches_finmind_shape_and_skips_holidays(monkeypatch, no_quota):
    seen = _official(monkeypatch, {
        'T86?date=20251128': _twse_day(A), 'dailyTrade?type=Daily&sect=AL&date=2025/11/28': _tpex_day(B),
        'T86?date=20251201': CLOSED['T86'], 'date=2025/12/01': CLOSED['dailyTrade']})
    kw = dict(start_date='2025-11-28', end_date='2025-12-01')
    df = datafeed.finmind_fetch('taiwan_stock_institutional_investors', stock_id='2330', **kw)
    assert set(df['date']) == {'2025-11-28'}
    net = dict(zip(df['name'], df['buy'] - df['sell']))
    assert net == {'Foreign_Investor': 3000, 'Foreign_Dealer_Self': 10, 'Investment_Trust': 200,
                   'Dealer_self': 30, 'Dealer_Hedging': -2}
    otc = datafeed.finmind_fetch('taiwan_stock_institutional_investors', stock_id='3105', **kw)
    assert dict(zip(otc['name'], otc['buy'] - otc['sell'])) == {
        'Foreign_Investor': 800, 'Foreign_Dealer_Self': 0, 'Investment_Trust': 30, 'Dealer_self': 4, 'Dealer_Hedging': -1}
    assert len(seen) == 4        # 週末不查；同一天全市場只抓一次


@pytest.mark.parametrize('pages', [
    {'T86': _twse_day(A), 'dailyTrade': _tpex_day()},                                  # 只有一個市場有資料
    {'T86': _twse_day((*A[:-1], '999')), 'dailyTrade': _tpex_day(B)},                  # 欄位錯位：合計對不起來
])
def test_institutional_incomplete_past_day_is_an_error(monkeypatch, no_quota, pages):
    _official(monkeypatch, pages)
    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('taiwan_stock_institutional_investors', stock_id='2330',
                               start_date='2025-11-28', end_date='2025-11-28')


def test_weekly_backtest_prices_survive_quota_including_index(monkeypatch, no_quota, calendar):
    """每週回測把加權指數和個股一起抓：指數沒有除權息，不可因查不到事件而中止。"""
    import backtest
    _yahoo(monkeypatch, SPLIT)
    _official(monkeypatch, {'MI_5MINS_HIST': {'stat': 'OK', 'data': [['114/08/01', '1', '2', '1', '23,000.00']]}})
    out = backtest.fetch_price_data(['TAIEX', '2327'], '2025-08-01', '2025-08-07')
    assert out['TAIEX']['20250801']['close'] == 23000.0
    assert out['2327']['20250801']['close'] == pytest.approx(24.0)      # 還原價＝Yahoo 還原收盤


# ── 來源說明 ─────────────────────────────────────────────────────────────────

def test_note_counts_sources_and_survives_next_process(monkeypatch, no_quota, calendar):
    _yahoo(monkeypatch, SPLIT)
    for sid in ('2327', '2330'):
        datafeed.finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date='2025-08-01', end_date='2025-08-07')
    assert '2 檔股價取自 Yahoo 股市' in datafeed.fallback_note()
    assert '股價取自 Yahoo 股市' in datafeed.fallback_note('2330')
    assert datafeed.fallback_note('1101') == ''
    # 隔天的執行不沿用前一天的紀錄
    f = datafeed.PRICE_CACHE_DIR / 'official' / 'used.json'
    f.write_text(f.read_text(encoding='utf-8').replace(datafeed.datetime.now().strftime('%Y-%m-%d'), '2000-01-01'), encoding='utf-8')
    assert datafeed.fallback_note() == ''


def test_note_mentions_events_when_only_events_come_from_yahoo(monkeypatch, no_quota, calendar):
    """股價抓到後額度才用完：只有除權息取自 Yahoo，也要標示；股價已標示的個股不重複列。"""
    _yahoo(monkeypatch, SPLIT)
    price_adjust.fetch_events('2327', '2025-08-01', '2025-08-07')
    assert '1 檔除權息取自 Yahoo 股市' in datafeed.fallback_note()
    assert '除權息取自 Yahoo 股市' in datafeed.fallback_note('2327')
    datafeed.finmind_fetch('taiwan_stock_daily', stock_id='2327', start_date='2025-08-01', end_date='2025-08-07')
    assert '除權息' not in datafeed.fallback_note() and '1 檔股價取自 Yahoo 股市' in datafeed.fallback_note()
