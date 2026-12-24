"""backtest_entry_lab：分法人籌碼快取、外部來源條件的特徵定義、與回測頁同一套統計。"""
import json
from pathlib import Path

import pandas as pd
import pytest

import backtest
import backtest_entry_lab as lab
from benchmark import Benchmark


def _ohlcv(n=70, last=None):
    """n 根平盤 K 棒（收 100、振幅 2），最後一根可覆寫。"""
    days = [d.strftime('%Y%m%d') for d in pd.bdate_range('2026-01-01', periods=n)]
    rows = [{'date': d, 'open': 100.0, 'high': 101.0, 'low': 99.0, 'close': 100.0, 'volume': 1000.0}
            for d in days]
    if last:
        rows[-1].update(last)
    return lab.compute_indicators(pd.DataFrame(rows))


def _features(df, chip=None):
    taiex = df[['date', 'close']].copy()
    sig = {'date': df.iloc[-1]['date']}
    return lab.build_features(sig, df, chip, taiex)


@pytest.fixture
def fake_chip_api(monkeypatch, tmp_path):
    monkeypatch.setattr(lab, 'CACHE_DIR', tmp_path)
    rows = []
    for d, f, t, ds, dh in [('2026-01-01', 100, 50, 10, 5), ('2026-01-02', -30, 20, 0, -8)]:
        for name, v in [('Foreign_Investor', f), ('Investment_Trust', t),
                        ('Dealer_self', ds), ('Dealer_Hedging', dh), ('Foreign_Dealer_Self', 999)]:
            rows.append({'date': d, 'name': name, 'buy': max(v, 0), 'sell': max(-v, 0)})

    class DL:
        calls = 0

    def fake_fetch(method, **kw):
        assert method == 'taiwan_stock_institutional_investors' and kw['stock_id'] == '2330'
        DL.calls += 1
        return pd.DataFrame(rows)

    monkeypatch.setattr(lab, 'finmind_fetch', fake_fetch)
    monkeypatch.setattr(lab.time, 'sleep', lambda s: None)
    return DL, tmp_path


def test_fetch_chip_splits_institutions(fake_chip_api):
    df = lab.fetch_chip('2330')
    assert df.to_dict('records') == [
        {'date': '20260101', 'net': 150, 'foreign': 100, 'trust': 50, 'dealer': 15},
        {'date': '20260102', 'net': -10, 'foreign': -30, 'trust': 20, 'dealer': -8},
    ]   # net 維持舊定義：外資＋投信（不含外資自營商）


def test_fetch_chip_refetches_old_net_only_cache(fake_chip_api):
    DL, cache = fake_chip_api
    (cache / '2330_chip.csv').write_text('date,net\n20260101,1\n', encoding='utf-8')
    df = lab.fetch_chip('2330')
    assert DL.calls == 1 and set(lab.CHIP_COLS) <= set(df.columns)
    lab.fetch_chip('2330')   # 新格式快取命中，不再呼叫 API
    assert DL.calls == 1


def test_fetch_chip_falls_back_to_old_cache_when_refetch_fails(fake_chip_api, monkeypatch):
    _, cache = fake_chip_api
    (cache / '2330_chip.csv').write_text('date,net\n20260101,7\n', encoding='utf-8')

    def down(method, **kw):
        raise ConnectionError('quota')

    monkeypatch.setattr(lab, 'finmind_fetch', down)
    df = lab.fetch_chip('2330')
    assert df['net'].tolist() == [7] and df['trust'].isna().all()   # 既有 net 條件不受影響


def test_chip_features():
    df = _ohlcv()
    d = list(df['date'])
    chip = pd.DataFrame({'date': d[-3:], 'net': [1, 1, 1], 'foreign': [5, 5, 5],
                         'trust': [10, 20, 150], 'dealer': [1, 1, 1]})
    f = _features(df, chip)
    assert f['trust_big'] and f['trust3'] and f['inst3']   # 投信 150 / 量 1000 = 15%
    chip.loc[0, 'dealer'] = -1
    chip.loc[2, 'trust'] = 50
    f = _features(df, chip)
    assert f['trust3'] and not f['inst3'] and not f['trust_big']
    # 訊號日當天無籌碼資料 → 不認定為連買
    f = _features(df, chip.iloc[:2])
    assert not f['trust3'] and not f['trust_big']


def test_gap_nr7_break_features():
    # 平盤後跳空大漲：低點 105 > 前高 101、實體 105.5→109（+3.3%）、創 55 日新高
    f = _features(_ohlcv(last={'open': 105.5, 'high': 110.0, 'low': 105.0, 'close': 109.0}))
    assert f['gap_up'] and f['break55'] and f['tangle_break'] and f['big_red']
    assert f['nr7_break']   # 平盤期振幅相同，前一日即為 7 日最小
    f = _features(_ohlcv())
    assert not (f['gap_up'] or f['nr7_break'] or f['tangle_break'] or f['big_red'])


def test_fetch_ohlcv_adjusts_and_refreshes_stale_events(monkeypatch, tmp_path):
    monkeypatch.setattr(lab, 'CACHE_DIR', tmp_path)
    cf = tmp_path / '2327_ohlcv.csv'
    cf.write_text('date,open,high,low,close,volume\n'
                  '20250813,540,550,535,546,1000\n20250825,142,145,140,143,4100\n', encoding='utf-8')
    calls = []

    def fake_events(sid, start, end):
        calls.append(end)
        return [{'date': '20250825', 'factor': 0.25, 'shares': True}]

    monkeypatch.setattr(lab, 'fetch_events', fake_events)
    df = lab.fetch_ohlcv('2327')
    assert df['close'].tolist() == [136.5, 143.0] and calls == ['2025-08-25']
    lab.fetch_ohlcv('2327')                       # 事件快取命中，不再查詢
    assert len(calls) == 1
    with open(cf, 'a', encoding='utf-8') as f:    # 價格快取延伸到新日期 → 事件快取過期
        f.write('20250826,143,144,142,144,3000\n')
    lab.fetch_ohlcv('2327')
    assert calls == ['2025-08-25', '2025-08-26']
    assert '546' in cf.read_text(encoding='utf-8')   # 快取仍存原始價


def test_fetch_ohlcv_leaves_taiex_unadjusted(monkeypatch, tmp_path):
    monkeypatch.setattr(lab, 'CACHE_DIR', tmp_path)
    (tmp_path / 'TAIEX_ohlcv.csv').write_text('date,open,high,low,close,volume\n20250813,1,1,1,1,1\n',
                                              encoding='utf-8')
    monkeypatch.setattr(lab, 'fetch_events', lambda *a: pytest.fail('指數不應查詢公司行動'))
    assert lab.fetch_ohlcv('TAIEX')['close'].tolist() == [1]


def test_fetch_ohlcv_cache_miss_uses_finmind_fetch(monkeypatch, tmp_path):
    monkeypatch.setattr(lab, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(lab.time, 'sleep', lambda s: None)
    calls = []

    def fake_fetch(method, **kw):
        calls.append((method, kw['stock_id']))
        return pd.DataFrame({'date': ['2026-10-07', '2026-10-08'], 'stock_id': ['2330', '2330'],
                             'open': [1, 2], 'max': [3, 4], 'min': [0.5, 1], 'close': [2, 3],
                             'Trading_Volume': [100, 200]})

    monkeypatch.setattr(lab, 'finmind_fetch', fake_fetch)
    monkeypatch.setattr(lab, 'fetch_events', lambda *a: [])
    df = lab.fetch_ohlcv('2330')
    assert calls == [('taiwan_stock_daily', '2330')]
    assert list(df.columns) == ['date', 'open', 'high', 'low', 'close', 'volume']
    assert df['date'].tolist() == ['20261007', '20261008'] and df['high'].tolist() == [3, 4]
    assert (tmp_path / '2330_ohlcv.csv').exists()          # 寫入快取，後續腳本共用


def test_bias_ma10_filter_matches_action_list_gate():
    """乖離MA10≤2%（rules.MAX_BIAS_MA10）：平盤後收 102 → MA10=100.2、乖離 1.8% 過；收 103 → 2.7% 擋。"""
    _, fn = lab.FILTERS['BIAS10']
    f = _features(_ohlcv(last={'close': 102.0}))
    assert f['dist_ma10'] == pytest.approx((102 / 100.2 - 1) * 100) and fn(f, {})
    assert not fn(_features(_ohlcv(last={'close': 103.0})), {})
    assert fn(_features(_ohlcv(last={'close': 95.0})), {})   # 跌破 MA10（負乖離）也算貼近、不擋


def test_lab_and_backtest_page_give_the_same_numbers():
    """spec 驗收 12：同一批訊號分別由回測頁與實驗室計算，統計必須完全相同。"""
    fx = json.loads((Path(__file__).parent / 'fixtures/engine_entries.json').read_text(encoding='utf-8'))
    dfs = {sid: pd.DataFrame(b, columns=['date', 'open', 'high', 'low', 'close']) for sid, b in fx['bars'].items()}
    signals = [{'date': r[1], 'stock_id': r[0], 'stock_name': r[0]} for r in fx['rows']]
    bench = Benchmark({d: {'open': 100.0 + i, 'close': 100.0 + i} for i, d in enumerate(sorted({d for df in dfs.values() for d in df['date']}))})
    page = backtest.run_all(signals, [], {sid: df.set_index('date').to_dict('index') for sid, df in dfs.items()}, bench)
    ours = lab.exit_stats(signals, {sid: lab.to_bars(df) for sid, df in dfs.items()}, bench, '20261001')
    for ex, rule in lab.EXITS.items():
        assert page[rule]['stats']['n'] > 50
        assert {k: v for k, v in ours[ex].items() if not k.startswith('wf_')} == page[rule]['stats']
        assert ours[ex]['wf_front']['n'] + ours[ex]['wf_back']['n'] == ours[ex]['n']
