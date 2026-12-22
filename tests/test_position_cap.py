"""update_positions 的同時持倉上限：名額用盡即停，超額時取 CV 夏普較高者。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import position_tracker
from position_tracker import update_positions


def _use_tmp_state(monkeypatch, tmp_path, open_positions):
    """把狀態檔導到 tmp，避免動到 daily_reports/positions.json。"""
    f = tmp_path / 'positions.json'
    f.write_text(__import__('json').dumps({'open': open_positions}), encoding='utf-8')
    monkeypatch.setattr(position_tracker, 'POSITIONS_FILE', f)


def _holding(sid):
    return {'id': sid, 'name': sid, 'status': 'holding', 'phase': 1,
            'entry_date': '20260917', 'entry_price': 100.0,
            'high_watermark': 100.0, 'days_since_high': 0}


def _candidate(sid, sharpe):
    return {'id': sid, 'name': sid, 'price': 50.0, 'sector': 'X', 'sharpe': sharpe}


def _lookup(ids, price):
    """價格持平、MA10 在下方，確保既有持倉不會被出場規則掃掉。"""
    return {sid: {'price': price, 'ma10': price - 1.0} for sid in ids}


def test_cap_limits_new_entries(monkeypatch, tmp_path):
    """既有 3 檔 + 候選 15 檔，上限 12 → 只補 9 檔。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding(f'H{i}') for i in range(3)])
    cands = [_candidate(f'N{i:02d}', float(i)) for i in range(15)]
    lookup = {**_lookup([f'H{i}' for i in range(3)], 100.0),
              **_lookup([c['id'] for c in cands], 50.0)}

    out = update_positions('20260918', lookup, True, cands)

    assert len(out['new_entries']) == position_tracker.MAX_CONCURRENT - 3


def test_cap_keeps_highest_sharpe(monkeypatch, tmp_path):
    """名額不足時保留 CV 夏普最高者。"""
    _use_tmp_state(monkeypatch, tmp_path, [])
    cands = [_candidate(f'N{i:02d}', float(i)) for i in range(15)]
    out = update_positions('20260918', _lookup([c['id'] for c in cands], 50.0), True, cands)

    kept = sorted(e['id'] for e in out['new_entries'])
    top = sorted(f'N{i:02d}' for i in range(15 - position_tracker.MAX_CONCURRENT, 15))
    assert kept == top


def test_full_book_rejects_new_candidate(monkeypatch, tmp_path):
    """已滿倉 → 再高夏普的候選也不進場。"""
    held = [_holding(f'H{i}') for i in range(position_tracker.MAX_CONCURRENT)]
    _use_tmp_state(monkeypatch, tmp_path, held)
    lookup = {**_lookup([p['id'] for p in held], 100.0), **_lookup(['Z1'], 50.0)}

    out = update_positions('20260918', lookup, True, [_candidate('Z1', 99.0)])

    assert 'Z1' not in [e['id'] for e in out['new_entries']]


def test_missing_sharpe_sorts_last(monkeypatch, tmp_path):
    """gate_buys 缺 sharpe 欄位時視為 0，不應拋錯也不應插隊。"""
    _use_tmp_state(monkeypatch, tmp_path, [])
    cands = [{'id': 'NOSHARPE', 'name': 'x', 'price': 50.0, 'sector': 'X'},
             _candidate('GOOD', 5.0)]
    out = update_positions('20260918', _lookup(['NOSHARPE', 'GOOD'], 50.0), True, cands)

    assert [e['id'] for e in out['new_entries']] == ['GOOD', 'NOSHARPE']


def test_exit_records_net_return_after_cost(monkeypatch, tmp_path):
    """停損出場：return_pct 為毛報酬，net_return_pct 再扣來回成本。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding('H0')])
    out = update_positions('20260918', {'H0': {'price': 84.0, 'ma10': 90.0}}, True, [])
    ex = out['new_exits'][0]
    assert ex['exit_reason'] == 'SL'
    assert ex['return_pct'] == -16.0
    assert ex['net_return_pct'] == round(-16.0 - position_tracker.ROUND_TRIP_COST_PCT, 2)


def test_same_day_rerun_is_idempotent(monkeypatch, tmp_path):
    """同日跑兩次結果相同：今日新 pending 不轉進場、days_since_high 不重複累加。"""
    phase2 = {**_holding('H0'), 'phase': 2, 'high_watermark': 120.0, 'days_since_high': 3}
    pending = {'id': 'P0', 'name': 'P0', 'signal_date': '20260917', 'status': 'pending_entry',
               'phase': 1, 'entry_date': None, 'entry_price': None,
               'high_watermark': None, 'days_since_high': 0}
    _use_tmp_state(monkeypatch, tmp_path, [phase2, pending])
    lookup = {'H0': {'price': 118.0, 'ma10': 110.0}, **_lookup(['P0', 'N0'], 50.0)}
    cands = [_candidate('N0', 1.0)]

    first = update_positions('20260918', lookup, True, cands)
    second = update_positions('20260918', lookup, True, cands)

    assert second['new_entries'] == first['new_entries']
    assert second['state']['open'] == first['state']['open']
    by_id = {p['id']: p for p in second['state']['open']}
    assert by_id['H0']['days_since_high'] == 4
    assert by_id['N0']['status'] == 'pending_entry'


def test_corrupt_state_file_is_not_overwritten(monkeypatch, tmp_path):
    """狀態檔損壞時報錯並保留原檔，不可當成空持倉覆寫掉歷史。"""
    f = tmp_path / 'positions.json'
    f.write_text('{"closed": [<<<<<<<', encoding='utf-8')
    monkeypatch.setattr(position_tracker, 'POSITIONS_FILE', f)
    with pytest.raises(ValueError):
        update_positions('20260918', {}, True, [])
    assert f.read_text(encoding='utf-8') == '{"closed": [<<<<<<<'


def test_track_record_from_closed_trades(monkeypatch, tmp_path):
    """已平倉實績：累計筆數、獲利筆數、平均毛報酬（含當日出場）；沒有平倉時為 None。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding('H0'), _holding('H1')])
    flat = {'H0': {'price': 100.0, 'ma10': 99.0}, 'H1': {'price': 100.0, 'ma10': 99.0}}
    assert update_positions('20260917', flat, True, [])['track_record'] is None

    update_positions('20260918', {**flat, 'H0': {'price': 80.0, 'ma10': 99.0}}, True, [])
    up = {'H1': {'price': 120.0, 'ma10': 99.0}}
    update_positions('20260919', up, True, [])                              # 進入 Phase 2
    out = update_positions('20260920', {'H1': {'price': 110.0, 'ma10': 115.0}}, True, [])
    assert out['track_record'] == {'closed': 2, 'wins': 1, 'avg_return': -5.0}   # −20% 與 +10%
