# tests/test_laowang.py
"""scripts/build_laowang.py 的框架條件判斷（合成資料，不連網）。"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import build_laowang as lw


def _dates(n):
    return [f'2026-01-{i + 1:02d}' if i < 31 else f'2026-02-{i - 30:02d}' for i in range(n)]


# ── sma ────────────────────────────────────────────────

def test_sma_insufficient_data_returns_none():
    assert lw.sma([1, 2, 3], 5) is None


def test_sma_with_missing_value_returns_none():
    assert lw.sma([1, None, 3, 4, 5], 5) is None


def test_sma_basic():
    assert lw.sma([1, 2, 3, 4, 5, 6], 3) == 5


# ── classify_state ─────────────────────────────────────

def test_state_four_seas():
    assert lw.classify_state(110, 105, 104, 103, 100) == '四海遊龍'


def test_state_three_yang_below_quarter_line():
    assert lw.classify_state(110, 105, 104, 103, 120) == '三陽開泰'


def test_state_three_yang_when_quarter_line_missing():
    assert lw.classify_state(110, 105, 104, 103, None) == '三陽開泰'


def test_state_surrounded():
    assert lw.classify_state(90, 95, 96, 97, 100) == '四面楚歌'


def test_state_three_helpless_above_quarter_line():
    assert lw.classify_state(90, 95, 96, 97, 80) == '三生無奈'


def test_state_tangled():
    assert lw.classify_state(100, 99, 101, 98, 90) == '均線糾結'


def test_state_no_data_when_short_ma_missing():
    assert lw.classify_state(100, 99, None, 98, 90) == '無資料'


def test_state_close_equal_to_ma_is_not_above():
    # 收盤正好等於均線：不算站上也不算跌破
    assert lw.classify_state(100, 100, 99, 98, 90) == '均線糾結'


# ── find_gaps ──────────────────────────────────────────

def test_up_gap_held():
    d = _dates(4)
    highs = [10, 10.5, 12.5, 13]
    lows = [9, 9.5, 11, 12]
    closes = [9.8, 10.2, 12, 12.8]
    gaps = lw.find_gaps(d, highs, lows, closes)
    assert len(gaps) == 1
    g = gaps[0]
    assert g['dir'] == 'up' and g['bottom'] == 10.5 and g['top'] == 11
    assert g['closed'] is False


def test_up_gap_closed_by_close_below_bottom():
    d = _dates(4)
    highs = [10, 10.5, 12.5, 11]
    lows = [9, 9.5, 11, 10]
    closes = [9.8, 10.2, 12, 10.3]          # 10.3 < 缺口下緣 10.5
    g = lw.find_gaps(d, highs, lows, closes)[0]
    assert g['closed'] is True and g['closed_on'] == d[3]


def test_up_gap_intraday_touch_not_closed():
    # 盤中低點跌進缺口、收盤守住 → 不算封閉（框架以收盤判斷）
    d = _dates(4)
    highs = [10, 10.5, 12.5, 12]
    lows = [9, 9.5, 11, 10.2]
    closes = [9.8, 10.2, 12, 11.5]
    assert lw.find_gaps(d, highs, lows, closes)[0]['closed'] is False


def test_down_gap_closed_by_close_above_top():
    d = _dates(4)
    highs = [10, 10, 8.5, 10.5]
    lows = [9, 9.2, 8, 9]
    closes = [9.5, 9.4, 8.2, 9.6]           # 9.6 > 缺口上緣 9.2
    g = lw.find_gaps(d, highs, lows, closes)[0]
    assert g['dir'] == 'down' and g['closed'] is True


def test_gaps_skip_missing_values():
    d = _dates(3)
    assert lw.find_gaps(d, [10, None, 12], [9, None, 11], [9.5, None, 11.5]) == []


# ── find_volume_spike ──────────────────────────────────

def _flat_series(n, vol=1000):
    return ([100.0] * n, [99.0] * n, [99.5] * n, [vol] * n)


def test_volume_spike_detected_and_low_broken():
    n = 30
    highs, lows, closes, vols = _flat_series(n)
    vols[25] = 3000                          # 3 倍均量
    lows[25], highs[25] = 98.0, 102.0
    closes[-1] = 97.0                        # 收盤跌破爆量低點 98
    sp = lw.find_volume_spike(_dates(n), highs, lows, closes, vols)
    assert sp['date'] == _dates(n)[25] and sp['ratio'] == 3.0
    assert sp['position'] == 'below_low'


def test_volume_spike_high_broken_means_handover():
    n = 30
    highs, lows, closes, vols = _flat_series(n)
    vols[25] = 2500
    lows[25], highs[25] = 98.0, 101.0
    closes[-1] = 102.0
    assert lw.find_volume_spike(_dates(n), highs, lows, closes, vols)['position'] == 'above_high'


def test_no_volume_spike_below_ratio():
    n = 30
    highs, lows, closes, vols = _flat_series(n)
    vols[25] = 1900                          # 1.9 倍 < 2 倍
    assert lw.find_volume_spike(_dates(n), highs, lows, closes, vols) is None


def test_volume_spike_zero_base_volume_safe():
    n = 30
    highs, lows, closes, vols = _flat_series(n, vol=0)
    vols[25] = 1000
    assert lw.find_volume_spike(_dates(n), highs, lows, closes, vols) is None


# ── streak / crossings ────────────────────────────────

def test_streak_buy_and_sell():
    assert lw.streak([-1, 5, 3, 2]) == 3
    assert lw.streak([4, -1, -2]) == -2
    assert lw.streak([3, 0]) == 0
    assert lw.streak([]) == 0
    assert lw.streak([1, None, 2]) == 1


def test_crossing_down_and_up():
    c = lw.crossings(99, {'ma5': 100, 'ma10': 98}, 101, {'ma5': 100, 'ma10': 99})
    assert c == {'ma5': 'down'}
    c = lw.crossings(101, {'ma5': 100}, 99, {'ma5': 100})
    assert c == {'ma5': 'up'}


def test_crossing_without_prev_close():
    assert lw.crossings(100, {'ma5': 99}, None, {'ma5': 99}) == {}


# ── analyze_series ────────────────────────────────────

def test_analyze_series_short_history_marks_long_lines_missing():
    n = 25
    closes = [100 + i for i in range(n)]
    res = lw.analyze_series(_dates(n), closes, [c + 1 for c in closes], [c - 1 for c in closes],
                            closes, [1000] * n)
    assert res['ma']['ma60'] is None and res['ma']['ma300'] is None
    assert res['state'] == '三陽開泰'      # 季線無資料時不判成四海遊龍


def test_analyze_series_empty_returns_none():
    assert lw.analyze_series([], [], [], [], [], []) is None


def test_notes_have_no_buy_sell_commands():
    n = 70
    closes = [200 - i for i in range(n)]
    res = lw.analyze_series(_dates(n), closes, [c + 1 for c in closes], [c - 1 for c in closes],
                            closes, [1000] * n)
    assert res['state'] == '四面楚歌'
    for note in res['notes']:
        assert '建議買' not in note and '建議賣' not in note


# ── build_market（不連網：替換 fetch_index）────────────

def test_build_market_with_fake_index(monkeypatch):
    n = 320
    closes = [100 + i * 0.1 for i in range(n)]

    def fake_fetch(sid, days=460):
        return {'date': _dates(n), 'open': closes, 'high': [c + 1 for c in closes],
                'low': [c - 1 for c in closes], 'close': closes, 'volume': [1000] * n}

    monkeypatch.setattr(lw, 'fetch_index', fake_fetch)
    m = lw.build_market()
    assert m['TAIEX']['label'] == '加權指數'
    assert m['TAIEX']['state'] == '四海遊龍'
    assert m['TAIEX']['ma']['ma300'] is not None     # 300 日足夠算 60 週線


def test_build_market_fetch_failure_is_reported_not_raised(monkeypatch):
    def boom(sid, days=460):
        raise RuntimeError('FinMind 不通')

    monkeypatch.setattr(lw, 'fetch_index', boom)
    m = lw.build_market()
    assert m['TAIEX'] == {'label': '加權指數', 'error': '無資料'}
    assert m['TPEx']['error'] == '無資料'


def test_slim_daily_and_write(tmp_path):
    result = {
        'data_date': '2026-12-16', 'generated_at': '2026-12-16 20:55',
        'summary': {'四面楚歌': 1},
        'market': {'TAIEX': {'label': '加權指數', 'state': '四面楚歌', 'close': 100.0, 'date': '2026-12-16',
                             'above': {'ma5': False, 'ma10': False, 'ma20': False, 'ma60': None},
                             'notes': ['a', 'b', 'c']},
                   'TPEx': {'label': '櫃買指數', 'error': '無資料'}},
        'stocks': [{'id': '2330', 'state': '四面楚歌', 'close': 2020.0, 'date': '2026-12-16',
                    'above': {'ma5': True, 'ma10': False}, 'notes': ['1', '2', '3', '4']}],
    }
    slim = lw.slim_daily(result)
    assert slim['market'] == {'TAIEX': {'label': '加權指數', 'state': '四面楚歌', 'close': 100.0,
                                        'date': '2026-12-16', 'a': [0, 0, 0, None], 'n': ['a', 'b']}}
    assert slim['stocks']['2330'] == {'s': '四面楚歌', 'c': 2020.0, 'd': '2026-12-16',
                                      'a': [1, 0, None, None], 'n': ['1', '2', '3']}
    path = lw.write_daily(result, tmp_path)
    assert path.name == '20261216.json'
    assert json.loads(path.read_text(encoding='utf-8'))['stocks']['2330']['c'] == 2020.0


def test_write_daily_skips_without_date(tmp_path):
    assert lw.write_daily({'data_date': None, 'stocks': []}, tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_slim_daily_no_market():
    assert lw.slim_daily({'data_date': '2026-12-16', 'market': None, 'stocks': []})['market'] is None
