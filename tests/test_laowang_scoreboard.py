# tests/test_laowang_scoreboard.py
"""scripts/laowang_scoreboard.py 的對答案與統計（合成資料，不連網）。"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import laowang_scoreboard as sb

ROOT = Path(__file__).resolve().parent.parent


def _series(closes, start_day=1):
    return {f'2026-03-{start_day + i:02d}': c for i, c in enumerate(closes)}


def _call(kind, date='2026-03-01', **kw):
    c = {'id': 'x', 'date': date, 'target': 'TAIEX', 'kind': kind, 'basis': '均線', 'scored': True}
    c.update(kw)
    return c


# ── 看多／看空 ─────────────────────────────────────────

def test_bullish_hit_and_miss_by_horizon():
    s = _series([100, 101, 102, 103, 104, 105, 99, 98, 97, 96, 95])
    r = sb.evaluate(_call('看多'), s, (5, 10))
    assert r[5]['status'] == 'hit' and r[5]['end_date'] == '2026-03-06'
    assert r[10]['status'] == 'miss' and r[10]['change_pct'] == -5.0


def test_bullish_flat_counts_as_miss():
    s = _series([100, 90, 90, 90, 90, 100])
    assert sb.evaluate(_call('看多'), s, (5,))[5]['status'] == 'miss'


def test_bearish_hit():
    s = _series([100, 99, 98, 97, 96, 95])
    assert sb.evaluate(_call('看空'), s, (5,))[5]['status'] == 'hit'


def test_pending_when_not_enough_days():
    s = _series([100, 101, 102])
    r = sb.evaluate(_call('看多'), s, (5,))
    assert r[5]['status'] == 'pending' and '3' in r[5]['detail']


def test_no_data_when_call_date_outside_series():
    s = _series([100, 101, 102], start_day=10)
    r = sb.evaluate(_call('看多', date='2025-03-01'), s, (5,))
    assert r[5]['status'] == 'no_data' and '缺這段期間' in r[5]['detail']


def test_no_data_when_call_date_is_not_a_trading_day_in_range():
    s = {'2026-03-02': 100, '2026-03-04': 101}
    r = sb.evaluate(_call('看多', date='2026-03-03'), s, (5,))
    assert r[5]['detail'] == '判斷日沒有收盤資料'


def test_horizon_counts_trading_days_not_calendar_days():
    # 週末不在序列裡：第 1 個交易日是 3/9（週一）
    s = {'2026-03-06': 100, '2026-03-09': 110}
    r = sb.evaluate(_call('看多', date='2026-03-06'), s, (1,))
    assert r[1]['end_date'] == '2026-03-09' and r[1]['status'] == 'hit'


# ── 支撐 ───────────────────────────────────────────────

def test_support_level_held():
    s = _series([100, 96, 95, 97, 99, 101])
    r = sb.evaluate(_call('支撐', level=95), s, (5,))[5]
    # 收盤等於支撐不算跌破
    assert r['status'] == 'hit' and r['broken_on'] is None and r['min_close'] == 95


def test_support_level_broken_records_first_break():
    s = _series([100, 96, 94, 93, 99, 101])
    r = sb.evaluate(_call('支撐', level=95), s, (5,))[5]
    assert r['status'] == 'miss' and r['broken_on'] == '2026-03-03'


def test_support_break_after_horizon_does_not_count():
    s = _series([100, 99, 98, 97, 96, 96, 80])
    r = sb.evaluate(_call('支撐', level=95), s, (5, 6))
    assert r[5]['status'] == 'hit' and r[6]['status'] == 'miss'


def test_support_ma_is_fixed_at_call_date():
    # 判斷日 3/03 的 3 日均線＝(10+20+30)/3＝20
    s = _series([10, 20, 30, 21, 19, 25])
    r = sb.evaluate(_call('支撐', date='2026-03-03', ma=3), s, (1, 2))
    assert r[1]['level'] == 20 and r[1]['status'] == 'hit'
    assert r[2]['status'] == 'miss' and r[2]['broken_on'] == '2026-03-05'


def test_support_ma_without_enough_history_is_no_data():
    s = _series([10, 20, 30, 21])
    r = sb.evaluate(_call('支撐', date='2026-03-02', ma=3), s, (1,))
    assert r[1]['status'] == 'no_data'


# ── 統計 ───────────────────────────────────────────────

def _row(kind, basis, s5, s10):
    return {'kind': kind, 'basis': basis, 'target': 'TAIEX',
            'results': {'5': {'status': s5}, '10': {'status': s10}}}


def test_summary_excludes_pending_and_no_data():
    rows = [_row('看多', '均線', 'hit', 'miss'), _row('看多', 'KD', 'miss', 'pending'),
            _row('看空', '均線', 'no_data', 'no_data')]
    s = sb.summarize(rows)
    assert s['overall']['5'] == {'n': 2, 'hit': 1, 'rate': 50.0, 'small_sample': True}
    assert s['overall']['10']['n'] == 1
    assert s['by_kind']['看空']['5']['n'] == 0 and s['by_kind']['看空']['5']['rate'] is None
    assert s['by_basis']['均線']['5'] == {'n': 1, 'hit': 1, 'rate': 100.0, 'small_sample': True}


def test_build_separates_unscored_and_keeps_reason():
    calls = [_call('看多'), dict(_call('看空'), id='y', scored=False, unscored_reason='沒有價格')]
    cache = {'series': {'TAIEX': _series([100, 101, 102, 103, 104, 105])}, 'finmind_through': {}}
    out = sb.build(calls, cache, (5,))
    assert [c['id'] for c in out['calls']] == ['x']
    assert out['unscored'][0]['unscored_reason'] == '沒有價格'
    assert out['summary']['overall']['5']['hit'] == 1
    assert out['coverage']['TAIEX']['last'] == '2026-03-06'


# ── 價格合併 ───────────────────────────────────────────

def test_update_prices_keeps_existing_values_and_fills_gaps(tmp_path):
    rep = tmp_path / 'daily_reports' / '20260302'
    rep.mkdir(parents=True)
    (rep / 'summary.json').write_text(json.dumps(
        {'market': {'加權指數': 999, '櫃買指數': 99}}), encoding='utf-8')
    rep2 = tmp_path / 'daily_reports' / '20260303'
    rep2.mkdir(parents=True)
    (rep2 / 'summary.json').write_text(json.dumps(
        {'market': {'加權指數': 300, '資料日期': '2026-03-03'}}), encoding='utf-8')
    cache = {'series': {'TAIEX': {'2026-03-02': 200.0}}, 'finmind_through': {}}
    sb.update_prices(cache, [_call('看多')], fetch=False, root=tmp_path)
    # 已有的值（可能來自 FinMind）不被掃描報告覆蓋；缺的日期補上（舊報告無資料日期時用目錄名）
    assert cache['series']['TAIEX'] == {'2026-03-02': 200.0, '2026-03-03': 300.0}


def test_update_prices_reads_stock_ohlcv(tmp_path):
    (tmp_path / 'docs' / 'stocks').mkdir(parents=True)
    (tmp_path / 'docs' / 'stocks' / '2327.json').write_text(json.dumps(
        {'ohlcv': {'date': ['2026-03-02', '2026-03-03'], 'close': [500, None]}}), encoding='utf-8')
    cache = {'series': {}, 'finmind_through': {}}
    sb.update_prices(cache, [_call('看多', target='2327')], fetch=False, root=tmp_path)
    assert cache['series']['2327'] == {'2026-03-02': 500.0}


def test_update_prices_fetch_failure_keeps_cache(tmp_path, monkeypatch):
    def boom(sid, start):
        raise RuntimeError('quota')
    monkeypatch.setattr(sb, 'fetch_finmind', boom)
    cache = {'series': {'TAIEX': {'2026-03-02': 1.0}}, 'finmind_through': {}}
    sb.update_prices(cache, [_call('看多')], fetch=True, root=tmp_path)
    assert cache['series']['TAIEX'] == {'2026-03-02': 1.0}
    assert cache['finmind_through'] == {}


def test_update_prices_fetch_backfills_then_increments(tmp_path, monkeypatch):
    starts = []

    def fake(sid, start):
        starts.append(start)
        return {'2026-01-15': 10.0, '2026-03-02': 20.0}
    monkeypatch.setattr(sb, 'fetch_finmind', fake)
    cache = {'series': {'TAIEX': {'2026-03-02': 19.0}}, 'finmind_through': {}}
    sb.update_prices(cache, [_call('看多', date='2026-03-02')], fetch=True, root=tmp_path)
    assert starts[-1] == '2026-01-16'   # 最早判斷日往前 45 天
    assert cache['series']['TAIEX']['2026-03-02'] == 20.0   # FinMind 覆蓋掃描來源
    sb.update_prices(cache, [_call('看多', date='2026-03-02')], fetch=True, root=tmp_path)
    assert starts[-1] == '2026-02-20'   # 已補齊：只抓最後一天往前 10 天


# ── 判斷紀錄檔本身 ────────────────────────────────────

def test_calls_file_is_well_formed():
    calls = json.loads((ROOT / 'data' / 'laowang' / 'calls.json').read_text(encoding='utf-8'))['calls']
    ids = [c['id'] for c in calls]
    assert len(ids) == len(set(ids))
    for c in calls:
        assert c['kind'] in ('看多', '看空', '支撐'), c['id']
        assert c['date'][:4] in ('2025', '2026') and len(c['date']) == 10
        assert c.get('source'), c['id']
        if c['kind'] == '支撐' and c['scored']:
            assert c.get('level') or c.get('ma'), c['id']
        if not c['scored']:
            assert c.get('unscored_reason'), c['id']
