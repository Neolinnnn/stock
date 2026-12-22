"""歷史日 payload 重建時，as-of 欄位須沿用當時的值，不可用最新資料重算。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import build_docs  # noqa: E402

SUMMARY = {
    'date': '20230308', 'sectors': {}, 'market': {},
    'qualified': [{'id': '3450', 'name': '聯鈞', 'sector': '光通訊', 'price': 42.35},
                  {'id': '9999', 'name': '新入選', 'sector': 'X', 'price': 10}],
    'dual_filter': [{'id': '2330', 'name': '台積電', 'sector': 'Y', 'price': 500}],
}
FROZEN = {
    'qualified': [{'id': '3450', 'trend_analysis': {'ma60': 40.1}, 'product_mix': {'x': 1}}],
    'dualFilterExcluded': [{'id': '2330', 'trend_analysis': {'ma60': 480}}],
    'signalFlips': [{'id': '1111'}],
}


def test_frozen_fields_carried_not_recomputed(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('歷史日不應重算')
    monkeypatch.setattr(build_docs, '_analyze_stock', boom)
    monkeypatch.setattr(build_docs, 'build_signal_flips', boom)
    p = build_docs.build_daily_payload(SUMMARY, frozen=FROZEN)
    q = {x['id']: x for x in p['qualified']}
    assert q['3450']['trend_analysis'] == {'ma60': 40.1}
    assert q['3450']['product_mix'] == {'x': 1}
    assert 'trend_analysis' not in q['9999']      # 舊檔沒有就留空，不拿今天的資料補
    assert p['dualFilterExcluded'][0]['trend_analysis'] == {'ma60': 480}
    assert p['signalFlips'] == [{'id': '1111'}]


def test_latest_day_still_computes(monkeypatch):
    called = []
    monkeypatch.setattr(build_docs, 'build_signal_flips',
                        lambda *a, **k: called.append(1) or [])
    build_docs.build_daily_payload(SUMMARY)
    assert called


def test_stocks_carry_trade_value(monkeypatch):
    """成交值（熱力圖面積）原樣帶到 docs；舊報告無此欄時為 None，前端退回等權。"""
    monkeypatch.setattr(build_docs, 'build_signal_flips', lambda *a, **k: [])
    s = dict(SUMMARY, sectors={'封測': {'stocks': [
        {'id': '3711', 'name': '日月光投控', 'price': 605, 'trade_value': 2.5e10},
        {'id': '2441', 'name': '超豐', 'price': 108.5},
    ]}})
    tv = {x['id']: x['tv'] for x in build_docs.build_daily_payload(s, frozen=FROZEN)['stocks']}
    assert tv == {'3711': 2.5e10, '2441': None}


def test_trend_analysis_records_data_date(monkeypatch, tmp_path):
    """trend_analysis 記下指標所依據的最後 K 棒日期，前端才能辨認個股檔沒更新的日子。"""
    import json

    class _R:
        def to_dict(self):
            return {'current_price': 4040.0}

    (tmp_path / 'stocks').mkdir()
    (tmp_path / 'stocks' / '3661.json').write_text(json.dumps({'ohlcv': {
        'date': ['2026-12-11', '2026-12-14'], 'open': [1, 1], 'high': [1, 1],
        'low': [1, 1], 'close': [3765.0, 4040.0], 'volume': [1, 1]}}), encoding='utf-8')
    monkeypatch.setattr(build_docs, 'DOCS_DIR', tmp_path)
    monkeypatch.setattr(build_docs, '_analyze_stock', lambda *a, **k: _R())
    monkeypatch.setattr(build_docs, 'build_signal_flips', lambda *a, **k: [])
    s = dict(SUMMARY, date='20261215',
             qualified=[{'id': '3661', 'name': '世芯-KY', 'sector': 'AI ASIC/IP', 'price': 4090.0, 'cv_sharpe': 1.13}],
             dual_filter=[])
    ta = build_docs.build_daily_payload(s)['qualified'][0]['trend_analysis']
    assert ta.get('data_date') == '2026-12-14', ta


def test_positions_carry_track_record():
    """HYBRID 卡片的實績取自當日 summary；舊報告沒有此欄時為 None。"""
    rec = {'closed': 21, 'wins': 1, 'avg_return': -15.77}
    get = lambda pos: build_docs.build_daily_payload(
        dict(SUMMARY, positions=pos), frozen=FROZEN)['positions']['trackRecord']
    assert get({'taiex_bull': True, 'track_record': rec}) == rec
    assert get({'taiex_bull': True}) is None


def test_prediction_has_no_made_up_accuracy():
    """多空傾向是指標加總，沒有回測過準確率，不可輸出。"""
    assert set(build_docs._simple_prediction([{'direction': 'up'}])) == {'up', 'sideways', 'down'}


def test_backfilled_zero_chip_is_missing_not_zero():
    """補建報告沒抓到法人資料，只留下「合計 0」；不可顯示成買賣超為 0。"""
    s = dict(SUMMARY, sectors={'封測': {'stocks': [
        {'id': '1', 'name': 'a', 'price': 1, 'chip': {'date': '2025-03-03', '合計': 0}},
        {'id': '2', 'name': 'b', 'price': 1, 'chip': {'外資': 5, '投信': -5, '自營': 0, '合計': 0}},
    ]}})
    tot = {x['id']: x['chipTotal'] for x in build_docs.build_daily_payload(s, frozen=FROZEN)['stocks']}
    assert tot == {'1': None, '2': 0}
