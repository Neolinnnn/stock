# tests/test_analyzer_framework.py
import sys, os
import importlib.util
import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import datafeed

_mod_path = os.path.join(os.path.dirname(__file__), '..', 'scripts', 'strategies', '07_analyzer_framework.py')
_spec = importlib.util.spec_from_file_location('analyzer_framework', _mod_path)
_mod  = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

compute_ma_indicators = _mod.compute_ma_indicators
generate_signals_a    = _mod.generate_signals_a
generate_signals_b    = _mod.generate_signals_b


def _make_uptrend_df(n: int = 60) -> pd.DataFrame:
    """建立 n 根遞增收盤的合成日線，volume 固定 1000。"""
    dates = pd.bdate_range('2025-01-01', periods=n)
    prices = [100.0 + i * 0.5 for i in range(n)]
    return pd.DataFrame({
        'date':   dates.strftime('%Y-%m-%d'),
        'open':   prices,
        'high':   [p * 1.01 for p in prices],
        'low':    [p * 0.99 for p in prices],
        'close':  prices,
        'volume': [1000] * n,
    })


def _make_downtrend_df(n: int = 60) -> pd.DataFrame:
    """建立 n 根遞減收盤的合成日線。"""
    dates = pd.bdate_range('2025-01-01', periods=n)
    prices = [130.0 - i * 0.5 for i in range(n)]
    return pd.DataFrame({
        'date':   dates.strftime('%Y-%m-%d'),
        'open':   prices,
        'high':   [p * 1.01 for p in prices],
        'low':    [p * 0.99 for p in prices],
        'close':  prices,
        'volume': [1000] * n,
    })


# ── compute_ma_indicators ────────────────────────────────────────────────────

def test_compute_ma_indicators_adds_columns():
    df = compute_ma_indicators(_make_uptrend_df())
    assert 'ma5'      in df.columns
    assert 'ma20'     in df.columns
    assert 'vol_ma20' in df.columns


def test_compute_ma_indicators_ma5_gt_ma20_in_uptrend():
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.iloc[-1]
    assert last['ma5'] > last['ma20']


def test_compute_ma_indicators_ma5_lt_ma20_in_downtrend():
    df = compute_ma_indicators(_make_downtrend_df(60))
    last = df.iloc[-1]
    assert last['ma5'] < last['ma20']


# ── generate_signals_a ───────────────────────────────────────────────────────

def test_generate_signals_a_no_signal_when_bearish():
    """空頭排列（MA5 < MA20）→ 不產生任何訊號。"""
    df = compute_ma_indicators(_make_downtrend_df())
    sigs = generate_signals_a('9999', df, '空頭股')
    assert len(sigs) == 0


def test_generate_signals_a_produces_signal_when_all_conditions_met():
    """手動讓最後一行滿足 4 條件，確認產生訊號。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5      = df.at[last, 'ma5']
    vol_ma20 = df.at[last, 'vol_ma20']
    # c2 & c4：close 在 MA5 +1%（< 5% 且在 ±3% 區間）
    df.at[last, 'close']  = ma5 * 1.01
    # c3：縮量
    df.at[last, 'volume'] = vol_ma20 * 0.5

    sigs = generate_signals_a('1234', df, '多頭股')
    last_date = df.iloc[-1]['date'].replace('-', '')
    assert any(s['date'] == last_date for s in sigs), '應在最後一天產生訊號'


def test_generate_signals_a_no_signal_when_bias_exceeds_5pct():
    """偏離度 > 5% → 不進場。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5 = df.at[last, 'ma5']
    df.at[last, 'close'] = ma5 * 1.10   # 偏離 10%
    sigs = generate_signals_a('1234', df, '追高股')
    last_date = df.iloc[-1]['date'].replace('-', '')
    assert not any(s['date'] == last_date for s in sigs)


def test_generate_signals_a_no_signal_when_volume_high():
    """量比 >= 0.8 → 不進場（非縮量）。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5      = df.at[last, 'ma5']
    vol_ma20 = df.at[last, 'vol_ma20']
    df.at[last, 'close']  = ma5 * 1.01
    df.at[last, 'volume'] = vol_ma20 * 1.2  # 放量，非縮量
    sigs = generate_signals_a('1234', df, '放量股')
    last_date = df.iloc[-1]['date'].replace('-', '')
    assert not any(s['date'] == last_date for s in sigs)


def test_generate_signals_a_signal_format():
    """驗證回傳的 dict 有必要欄位。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5      = df.at[last, 'ma5']
    vol_ma20 = df.at[last, 'vol_ma20']
    df.at[last, 'close']  = ma5 * 1.01
    df.at[last, 'volume'] = vol_ma20 * 0.5
    sigs = generate_signals_a('1234', df, '多頭股')
    assert len(sigs) > 0
    s = sigs[-1]
    for key in ('date', 'stock_id', 'stock_name', 'signal_close', 'amount'):
        assert key in s, f'缺少欄位：{key}'
    assert s['stock_id'] == '1234'
    assert s['stock_name'] == '多頭股'
    assert len(s['date']) == 8 and s['date'].isdigit()


# ── generate_signals_b ───────────────────────────────────────────────────────

def test_generate_signals_b_filters_when_net_sell():
    """規則A通過但法人賣超 → 規則B過濾掉。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5      = df.at[last, 'ma5']
    vol_ma20 = df.at[last, 'vol_ma20']
    df.at[last, 'close']  = ma5 * 1.01
    df.at[last, 'volume'] = vol_ma20 * 0.5
    last_date_iso = df.iloc[-1]['date']   # YYYY-MM-DD

    inst_df = pd.DataFrame([
        {'date': last_date_iso, 'name': 'Foreign_Investor', 'buy': 0,   'sell': 5000},
        {'date': last_date_iso, 'name': 'Investment_Trust',       'buy': 0,   'sell': 1000},
    ])
    sigs_a = generate_signals_a('1234', df, '多頭股')
    sigs_b = generate_signals_b('1234', df, inst_df, '多頭股')
    assert len(sigs_b) < len(sigs_a), '法人賣超應被過濾'


def test_generate_signals_b_keeps_when_net_buy():
    """規則A通過且法人買超 → 規則B保留。"""
    df = compute_ma_indicators(_make_uptrend_df(60))
    last = df.index[-1]
    ma5      = df.at[last, 'ma5']
    vol_ma20 = df.at[last, 'vol_ma20']
    df.at[last, 'close']  = ma5 * 1.01
    df.at[last, 'volume'] = vol_ma20 * 0.5
    last_date_iso = df.iloc[-1]['date']

    inst_df = pd.DataFrame([
        {'date': last_date_iso, 'name': 'Foreign_Investor', 'buy': 8000, 'sell': 2000},
        {'date': last_date_iso, 'name': 'Investment_Trust',       'buy': 1000, 'sell': 0},
    ])
    sigs_a = generate_signals_a('1234', df, '多頭股')
    sigs_b = generate_signals_b('1234', df, inst_df, '多頭股')
    assert len(sigs_b) == len(sigs_a), '法人買超應保留所有訊號'


def test_generate_signals_b_empty_inst_is_excluded():
    """法人資料抓不到時無從判定，不可放行到規則B。"""
    df = _make_uptrend_df(60)
    df.loc[df.index[-1], 'volume'] = 500   # 縮量，讓規則A 觸發
    df = compute_ma_indicators(df)
    assert generate_signals_a('1234', df, '多頭股')
    assert generate_signals_b('1234', df, pd.DataFrame(), '多頭股') == []


# ── scan_daily：法人資料缺漏 ─────────────────────────────────────────────────

QUOTA_ERR = 'FinMind API unexpected response: Requests reach the upper limit.'


def _daily_raw() -> pd.DataFrame:
    """FinMind 欄名的日線；最後一根縮量，符合規則A。"""
    df = _make_uptrend_df(60).rename(
        columns={'high': 'max', 'low': 'min', 'volume': 'Trading_Volume'})
    df.loc[df.index[-1], 'Trading_Volume'] = 500
    return df


def _inst(date_iso: str, net: int) -> pd.DataFrame:
    return pd.DataFrame([{'date': date_iso, 'name': 'Investment_Trust',
                          'buy': max(net, 0), 'sell': max(-net, 0)}])


def _scan(monkeypatch, chip_by_id: dict, tokens=('t0',)):
    """以假 DataLoader 執行 scan_daily；chip_by_id 的值為 fn(token_idx)。"""
    chip_calls = []

    class FakeLoader:
        def taiwan_stock_daily(self, stock_id, start_date, end_date):
            return _daily_raw()

        def taiwan_stock_institutional_investors(self, stock_id, start_date, end_date):
            chip_calls.append(stock_id)
            return chip_by_id[stock_id](datafeed._finmind_token_idx)

    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', list(tokens))
    monkeypatch.setattr(datafeed, '_finmind_token_idx', 0)
    monkeypatch.setattr(datafeed, '_finmind_tripped', None)
    monkeypatch.setattr(datafeed, 'make_dataloader', FakeLoader)
    monkeypatch.setattr(datafeed.time, 'sleep', lambda s: None)
    monkeypatch.setattr(_mod, 'get_dataloader', FakeLoader, raising=False)
    monkeypatch.setattr(_mod, 'ALL_STOCK_IDS', list(chip_by_id))
    a, b, date_str = _mod.scan_daily()
    return {s['stock_id']: s for s in a}, {s['stock_id'] for s in b}, chip_calls


LAST_DAY = _daily_raw()['date'].iloc[-1]


def _quota_exhausted(token_idx):
    raise Exception(QUOTA_ERR)


def _fetch_failed(token_idx):
    raise ConnectionError('timeout')


def test_scan_daily_flags_and_excludes_missing_chip(monkeypatch):
    a, b, _ = _scan(monkeypatch, {
        '2497': _fetch_failed,
        '4906': lambda i: _inst(LAST_DAY, 1000),
        '2455': lambda i: _inst(LAST_DAY, -1000),
    })
    assert set(a) == {'2497', '4906', '2455'}
    assert b == {'4906'}
    assert [a[s]['chip_missing'] for s in ('2497', '4906', '2455')] == [True, False, False]


def test_scan_daily_flags_chip_without_signal_date(monkeypatch):
    """有回資料但缺訊號日那天，同樣算缺漏。"""
    a, b, _ = _scan(monkeypatch, {'2497': lambda i: _inst('2025-01-02', 1000)})
    assert b == set()
    assert a['2497']['chip_missing'] is True


def test_scan_daily_quota_trips_breaker_for_rest(monkeypatch):
    """唯一 token 額度滿即熔斷：後續個股不再打 FinMind，一律標缺漏、排除於規則B。"""
    a, b, calls = _scan(monkeypatch, {
        '2497': _quota_exhausted,
        '4906': lambda i: _inst(LAST_DAY, 1000),
    })
    assert calls == ['2497']
    assert b == set()
    assert a['4906']['chip_missing'] is True


def test_scan_daily_rotates_token_when_quota_exhausted(monkeypatch):
    def chip(token_idx):
        if token_idx == 0:
            raise Exception(QUOTA_ERR)
        return _inst(LAST_DAY, 1000)

    a, b, _ = _scan(monkeypatch, {'2497': chip}, tokens=('t0', 't1'))
    assert b == {'2497'}
    assert a['2497']['chip_missing'] is False


def test_scan_daily_fetches_chip_only_for_rule_a(monkeypatch):
    """法人資料只用來過濾規則A，沒觸發的個股不浪費額度。"""
    flat = _daily_raw().assign(Trading_Volume=1000)   # 不縮量 → 不觸發
    seen = []

    class FakeLoader:
        def taiwan_stock_daily(self, stock_id, start_date, end_date):
            return _daily_raw() if stock_id == '4906' else flat

        def taiwan_stock_institutional_investors(self, stock_id, start_date, end_date):
            seen.append(stock_id)
            return _inst(LAST_DAY, 1000)

    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t0'])
    monkeypatch.setattr(datafeed, '_finmind_tripped', None)
    monkeypatch.setattr(datafeed, 'make_dataloader', FakeLoader)
    monkeypatch.setattr(_mod, 'get_dataloader', FakeLoader, raising=False)
    monkeypatch.setattr(_mod, 'ALL_STOCK_IDS', ['4906', '2497'])
    _mod.scan_daily()
    assert seen == ['4906']


# ── Notion 標示 ──────────────────────────────────────────────────────────────

def test_notion_page_marks_missing_chip(monkeypatch):
    import notion_upload
    pages = []

    class FakeNotion:
        class pages:
            @staticmethod
            def create(**kw):
                pages.append(kw)
                return {'id': 'x'}

    monkeypatch.setattr(notion_upload, 'get_notion_client', lambda: FakeNotion)
    sig = {'stock_id': '2497', 'stock_name': '怡利電', 'signal_close': 33.4,
           'sector': '車用電子', 'chip_missing': True}
    notion_upload.upload_analyzer_daily([sig], [], '20261214')

    text = [b[b['type']]['rich_text'][0]['text']['content']
            for b in pages[0]['children'] if b['type'] != 'divider']
    assert any(line.startswith('？ 2497') for line in text)
    assert not any(line.startswith('✅ 2497') for line in text)
    assert '法人資料缺漏、未判定：1 檔' in text
