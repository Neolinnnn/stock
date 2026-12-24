"""動能雷達：行情快取的日期對齊與補缺日、不完整時不產報告、分割還原、連續弱勢週數。"""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import rotation_radar as rr


@pytest.fixture
def radar(monkeypatch, tmp_path):
    """快取與輸出導到 tmp；行情由 quotes（日期 → 兩市場個股）提供，未列出的日子為休市。"""
    monkeypatch.setattr(rr, 'ROOT', tmp_path)
    monkeypatch.setattr(rr, 'CACHE_DIR', tmp_path)
    monkeypatch.setattr(rr, 'HISTORY_PATH', tmp_path / 'history.json')
    monkeypatch.setattr(rr, 'INDUSTRY_PATH', tmp_path / 'industry.json')
    monkeypatch.setattr(rr, 'REPORT_PATH', tmp_path / 'report.json')
    monkeypatch.setattr(rr, 'DOCS_DIR', tmp_path)
    monkeypatch.setattr(rr, 'refresh_industry_map', lambda: None)
    monkeypatch.setattr(rr.time, 'sleep', lambda s: None)
    quotes = {}
    monkeypatch.setattr(rr, 'fetch_quotes',
                        lambda d: (1.0, quotes[d]) if d in quotes else (None, {}))
    return quotes


def _q(twse, tpex):
    q = lambda name, c: {'name': name, 'close': c, 'value': 2e8}   # noqa: E731
    return {'2330.TW': q('台積電', twse), '8069.TWO': q('元太', tpex)}


def _history():
    return json.loads(rr.HISTORY_PATH.read_text(encoding='utf-8'))


def test_collect_fills_every_missed_trading_day(radar):
    """週二沒跑，週四補跑時要連週二、週三一起補齊；休市日不留空格。"""
    radar[date(2026, 12, 14)] = _q(100, 50)
    rr.collect(date(2026, 12, 14))
    radar[date(2026, 12, 15)] = _q(101, 51)
    radar[date(2026, 12, 17)] = _q(103, 53)     # 12/16 休市
    rr.collect(date(2026, 12, 17))
    h = _history()
    assert h['dates'] == ['20261214', '20261215', '20261217']
    assert h['stocks']['2330']['close'] == [100, 101, 103]
    assert h['stocks']['8069']['close'] == [50, 51, 53]      # 上櫃與上市同一天


def test_collect_stops_before_a_day_with_only_one_market(radar):
    """上櫃行情尚未公布時不收，避免上櫃股整批缺值；下次再補。"""
    radar[date(2026, 12, 14)] = _q(100, 50)
    radar[date(2026, 12, 15)] = {'2330.TW': _q(101, 51)['2330.TW']}
    with pytest.raises(RuntimeError, match='上櫃'):
        rr.collect(date(2026, 12, 15))
    assert _history()['dates'] == ['20261214']               # 已收到的不遺失
    radar[date(2026, 12, 15)] = _q(101, 51)
    rr.collect(date(2026, 12, 15))
    assert _history()['dates'] == ['20261214', '20261215']


def test_collect_discards_cache_from_the_misdated_source(radar):
    """舊快取（上市慢一天、上櫃當天，記在同一日期）不可沿用。"""
    rr.HISTORY_PATH.write_text(json.dumps(
        {'dates': ['20261214'], 'stocks': {'8069': {'name': '元太', 'mkt': 'tpex',
                                                    'close': [51], 'value': [1]}}}), encoding='utf-8')
    radar[date(2026, 12, 14)] = _q(100, 50)
    rr.collect(date(2026, 12, 14))
    assert _history()['stocks']['8069']['close'] == [50]


def _scanned(day):
    """每日掃描產出過 day 的報告。"""
    path = rr.ROOT / 'daily_reports' / day / 'summary.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{}', encoding='utf-8')


def _write_history(last_day, closes, n=61):
    """closes：{代號: 收盤序列}，不足 n 日者往前以首日價格補齊；最後一天為 last_day，當日已掃描。"""
    end = datetime.strptime(last_day, '%Y%m%d')
    dates = [f'{end - timedelta(days=i):%Y%m%d}' for i in reversed(range(n))]
    rr.HISTORY_PATH.write_text(json.dumps({'basis': rr.BASIS, 'dates': dates, 'stocks': {
        sid: {'name': sid, 'mkt': 'twse', 'close': [c[0]] * (n - len(c)) + c, 'value': [200_000] * n}
        for sid, c in closes.items()}}), encoding='utf-8')
    _scanned(last_day)


def _report():
    rr.report()
    return json.loads(rr.REPORT_PATH.read_text(encoding='utf-8'))


@pytest.mark.parametrize('n, scanned', [
    (61, '20261224'),      # 2026-12-24 實例：換資料來源後重收，斷線停在 9/16，三個月前的動能照樣標 ok
    (60, '20260916'),      # 天數不足，算不出 60 日動能
])
def test_report_keeps_old_file_when_cache_is_incomplete(radar, n, scanned):
    rr.REPORT_PATH.write_text('{"data_end": "20261218"}', encoding='utf-8')
    _write_history('20260916', {'2330': [100]}, n)
    _scanned(scanned)
    with pytest.raises(RuntimeError, match='快取不完整'):
        rr.report()
    assert rr.REPORT_PATH.read_text(encoding='utf-8') == '{"data_end": "20261218"}'


def test_split_is_not_read_as_a_crash(radar):
    """緯穎 2026-09-02 一拆三：7,800 → 2,610，其餘日子持平，20 日動能應約為 0 而非 −67%。"""
    _write_history('20261218', {'6669': [7800] * 10 + [2610] * 11, '2330': [100] * 20 + [90]})
    out = _report()
    ret = {u['id']: u['ret'] for u in out['entry_candidates'] + out['exit_candidates']}
    assert ret['6669'] == pytest.approx(0, abs=0.01)


def test_limit_down_days_are_real_losses(radar):
    """連兩天跌停（−10%）是真的下跌，不可當成分割還原掉。"""
    _write_history('20261218', {'1111': [100] * 19 + [90, 81], '2330': [100] * 21})
    (rr.DOCS_DIR / 'stocks_index.json').write_text(json.dumps([{'id': '1111', 'name': '弱'}]), encoding='utf-8')
    assert _report()['exit_candidates'][0]['ret'] == -19.0


def test_low_streak_counts_weeks_not_reruns(radar):
    (rr.DOCS_DIR / 'stocks_index.json').write_text(json.dumps([{'id': '1111', 'name': '弱'}]), encoding='utf-8')
    closes = {'1111': [100] * 20 + [95], '2330': [100] * 21, '2317': [100] * 20 + [101]}
    weeks = lambda: _report()['exit_candidates'][0]['weeks_low']   # noqa: E731
    _write_history('20261211', closes)
    assert weeks() == 1
    assert weeks() == 1            # 同一週重跑
    _write_history('20261218', closes)
    assert weeks() == 2
    assert weeks() == 2
