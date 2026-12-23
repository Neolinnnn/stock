"""datafeed 取數層的離線單元測試（不打網路）。

涵蓋：快取讀寫 round-trip、CachedStock、yfinance 備援欄位、token 輪替。
"""
import json

import pandas as pd
import pytest

import datafeed


@pytest.fixture(autouse=True)
def _tmp_cache(tmp_path, monkeypatch):
    """把快取目錄導向 tmp，避免污染真實 price_cache/。"""
    monkeypatch.setattr(datafeed, 'PRICE_CACHE_DIR', tmp_path)
    # 每個測試重置 token 狀態
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', [], raising=False)
    monkeypatch.setattr(datafeed, '_finmind_token_idx', 0, raising=False)
    monkeypatch.setattr(datafeed, '_finmind_tripped', None, raising=False)
    monkeypatch.setattr(datafeed, '_dl_local', __import__('threading').local(), raising=False)
    monkeypatch.setattr(datafeed.time, 'sleep', lambda *a: None)
    yield


def test_save_load_price_cache_roundtrip():
    from datetime import date
    dates = [date(2026, 1, 5), date(2026, 1, 6)]
    datafeed.save_price_cache('1234', dates, [10.0, 11.0], [10.5, 11.5], [9.5, 10.5], [100, 200], [9.8, 10.2])
    out = datafeed.load_price_cache('1234')
    assert out['dates'] == dates
    assert out['prices'] == [10.0, 11.0]
    assert out['highs'] == [10.5, 11.5]
    assert out['volumes'] == [100, 200]
    assert out['opens'] == [9.8, 10.2]


def test_load_price_cache_missing_returns_none():
    assert datafeed.load_price_cache('0000') is None


def test_get_history_adds_open_to_cache_without_it(monkeypatch):
    """舊快取沒有開盤價：補抓後最新一天要有，更早的留空，不可錯位。"""
    from datetime import date, timedelta
    old = [date(2026, 1, 1) + timedelta(days=i) for i in range(30)]
    datafeed.save_price_cache('5678', old, [10.0] * 30, [11.0] * 30, [9.0] * 30, [100] * 30, [])
    monkeypatch.setattr(datafeed, 'finmind_fetch', lambda *a, **k: pd.DataFrame({
        'date': ['2026-01-30', '2026-01-31'], 'open': [9.9, 12.5], 'close': [10.0, 13.0],
        'max': [11.0, 13.5], 'min': [9.0, 12.0], 'Trading_Volume': [100, 300]}))

    class _Tuesday(datafeed.datetime):          # 週一會整份重抓，固定成週二才走增量
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 2, 3)
    monkeypatch.setattr(datafeed, 'datetime', _Tuesday)
    h = datafeed.get_history('5678', 20)
    assert len(h.open) == len(h.price) == 31
    assert h.open[-2:] == [9.9, 12.5] and h.open[0] is None


def test_cached_stock_shape():
    s = datafeed.CachedStock([1.0], ['2026-01-05'], [1.1], [0.9])
    assert s.price == [1.0]
    assert s.volume == []   # 預設空 list


def test_yf_history_maps_columns(monkeypatch):
    """yfinance 回傳 OHLCV → 轉成 FinMind 同欄位 DataFrame。"""
    import types

    class _FakeHist:
        empty = False
        index = pd.to_datetime(['2026-01-05', '2026-01-06'])
        def __getitem__(self, k):
            return {
                'Open':   pd.Series([9.8, 10.2]),
                'Close':  pd.Series([10.0, 11.0]),
                'High':   pd.Series([10.5, 11.5]),
                'Low':    pd.Series([9.5, 10.5]),
                'Volume': pd.Series([100, 200]),
            }[k]

    class _FakeTicker:
        def __init__(self, sym): pass
        def history(self, **kw): return _FakeHist()

    fake_yf = types.SimpleNamespace(Ticker=_FakeTicker)
    monkeypatch.setitem(__import__('sys').modules, 'yfinance', fake_yf)

    df = datafeed.yf_history('2330', '2026-01-05', '2026-01-06')
    assert list(df.columns) == ['date', 'open', 'close', 'max', 'min', 'Trading_Volume']
    assert df['close'].tolist() == [10.0, 11.0]
    assert df['date'].tolist() == ['2026-01-05', '2026-01-06']


def test_finmind_fetch_rotates_token_on_quota(monkeypatch):
    """第一組 token 額度滿 → 自動切第二組並成功。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1', 't2'], raising=False)
    calls = {'n': 0}

    class _FakeDL:
        def some_method(self, **kw):
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('Reached the upper limit of the API usage')
            return 'ok'

    monkeypatch.setattr(datafeed, 'make_dataloader', lambda: _FakeDL())
    # retry 內含 sleep，縮短等待
    monkeypatch.setattr(datafeed.time, 'sleep', lambda *a: None)

    assert datafeed.finmind_fetch('some_method') == 'ok'
    assert calls['n'] == 2   # 第一次失敗、換 token 後第二次成功


def _counting_dl(monkeypatch, err):
    """make_dataloader 回傳每次呼叫都拋 err 的假 loader，回傳呼叫計數 dict。"""
    calls = {'n': 0}

    class _FakeDL:
        def some_method(self, **kw):
            calls['n'] += 1
            raise err

    monkeypatch.setattr(datafeed, 'make_dataloader', lambda: _FakeDL())
    return calls


def test_ip_banned_trips_breaker_without_retry(monkeypatch):
    """IP 被封：不重試、立即熔斷，後續呼叫不再打 FinMind。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1', 't2'], raising=False)
    calls = _counting_dl(monkeypatch, RuntimeError('FinMind API unexpected response: ip banned'))

    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('some_method')
    assert calls['n'] == 1

    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('some_method')
    assert calls['n'] == 1   # 熔斷後不再呼叫


def test_all_tokens_quota_trips_breaker(monkeypatch):
    """每組 token 都額度滿：各打一次（不重試）後熔斷。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1', 't2'], raising=False)
    calls = _counting_dl(monkeypatch, RuntimeError('Requests reach the upper limit.'))

    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('some_method')
    assert calls['n'] == 2
    with pytest.raises(datafeed.FinMindUnavailable):
        datafeed.finmind_fetch('some_method')
    assert calls['n'] == 2


def test_keyerror_data_does_not_trip(monkeypatch):
    """KeyError('data') 可能只是單檔異常：照舊拋出，不熔斷。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1', 't2'], raising=False)
    _counting_dl(monkeypatch, KeyError('data'))

    with pytest.raises(KeyError):
        datafeed.finmind_fetch('some_method')
    assert datafeed._finmind_tripped is None


def test_other_errors_still_retry(monkeypatch):
    """一般暫時性錯誤維持重試（1 + 2 次），且不熔斷。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1'], raising=False)
    calls = _counting_dl(monkeypatch, ConnectionError('timeout'))

    with pytest.raises(ConnectionError):
        datafeed.finmind_fetch('some_method')
    assert calls['n'] == 3
    assert datafeed._finmind_tripped is None


def test_make_dataloader_logs_in_once_per_token(monkeypatch):
    """同一執行緒、同一 token 只建一個 DataLoader、只 login 一次；換 token 才新建。"""
    import sys
    import types

    logins = []

    class _DL:
        def login_by_token(self, api_token):
            logins.append(api_token)

    fake_data = types.ModuleType('FinMind.data')
    fake_data.DataLoader = _DL
    monkeypatch.setitem(sys.modules, 'FinMind', types.ModuleType('FinMind'))
    monkeypatch.setitem(sys.modules, 'FinMind.data', fake_data)
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t1', 't2'], raising=False)

    a = datafeed.make_dataloader()
    b = datafeed.make_dataloader()
    assert a is b
    monkeypatch.setattr(datafeed, '_finmind_token_idx', 1, raising=False)
    c = datafeed.make_dataloader()
    assert c is not a
    assert logins == ['t1', 't2']


def test_quota_breaker_tries_each_token_despite_concurrent_rotation(monkeypatch):
    """別的執行緒在兩次嘗試之間把 token 轉回已試過的那組：仍要試到未試過的 token，不可誤熔斷。"""
    monkeypatch.setattr(datafeed, '_FINMIND_TOKENS', ['t0', 't1', 't2'], raising=False)
    used = []

    class _DL:
        def __init__(self):
            self.idx = datafeed._finmind_token_idx

        def some_method(self, **kw):
            used.append(self.idx)
            if self.idx == 2:
                return 'ok'
            # 模擬其他執行緒：額度滿後把全域 index 轉回 0
            datafeed._finmind_token_idx = 0 if self.idx == 1 else 1
            raise RuntimeError('Requests reach the upper limit.')

    monkeypatch.setattr(datafeed, 'make_dataloader', _DL)
    assert datafeed.finmind_fetch('some_method') == 'ok'
    assert used == [0, 1, 2]
    assert datafeed._finmind_tripped is None
