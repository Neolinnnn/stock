"""update_positions 的同時持倉上限：名額用盡即停，超額時取 CV 夏普較高者。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import position_tracker
import rules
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
    return {sid: {'open': price, 'price': price, 'ma10': price - 1.0} for sid in ids}


def test_cap_limits_new_entries(monkeypatch, tmp_path):
    """既有 3 檔 + 候選 15 檔，上限 12 → 只補 9 檔。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding(f'H{i}') for i in range(3)])
    cands = [_candidate(f'N{i:02d}', float(i)) for i in range(15)]
    lookup = {**_lookup([f'H{i}' for i in range(3)], 100.0),
              **_lookup([c['id'] for c in cands], 50.0)}

    out = update_positions('20260918', lookup, True, cands)

    assert len(out['new_entries']) == rules.MAX_CONCURRENT - 3


def test_cap_keeps_highest_sharpe(monkeypatch, tmp_path):
    """名額不足時保留 CV 夏普最高者。"""
    _use_tmp_state(monkeypatch, tmp_path, [])
    cands = [_candidate(f'N{i:02d}', float(i)) for i in range(15)]
    out = update_positions('20260918', _lookup([c['id'] for c in cands], 50.0), True, cands)

    kept = sorted(e['id'] for e in out['new_entries'])
    top = sorted(f'N{i:02d}' for i in range(15 - rules.MAX_CONCURRENT, 15))
    assert kept == top


def test_full_book_rejects_new_candidate(monkeypatch, tmp_path):
    """已滿倉 → 再高夏普的候選也不進場。"""
    held = [_holding(f'H{i}') for i in range(rules.MAX_CONCURRENT)]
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


def test_exit_fills_at_next_open(monkeypatch, tmp_path):
    """收盤 84 觸發停損只掛單；隔天開盤 82 成交，淨報酬再扣來回成本。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding('H0')])
    out = update_positions('20260918', {'H0': {'open': 90.0, 'price': 84.0, 'ma10': 90.0}}, True, [])
    ex = out['new_exits'][0]
    assert (ex['status'], ex['exit_reason'], ex['return_pct']) == ('pending_exit', 'SL', -16.0)   # 以收盤估計
    assert out['holding'] == [] and out['track_record'] is None

    out = update_positions('20260921', {'H0': {'open': 82.0, 'price': 95.0, 'ma10': 90.0}}, True, [])
    ex = out['new_exits'][0]
    assert ('status' in ex, ex['exit_price'], ex['return_pct'], ex['net_return_pct']) == \
        (False, 82.0, -18.0, round(-18.0 - rules.ROUND_TRIP_COST_PCT, 2))
    closed = out['state']['closed'][0]
    assert (closed['trigger_date'], closed['exit_date'], closed['exit_reason']) == ('20260918', '20260921', 'SL')
    assert out['state']['open'] == []


def test_entry_fills_at_next_open(monkeypatch, tmp_path):
    """訊號隔天以開盤價進場，當天收盤不判斷出場。"""
    _use_tmp_state(monkeypatch, tmp_path, [])
    update_positions('20260917', _lookup(['N0'], 50.0), True, [_candidate('N0', 1.0)])
    out = update_positions('20260918', {'N0': {'open': 52.0, 'price': 40.0, 'ma10': 45.0}}, True, [])
    pos = out['holding'][0]
    assert (pos['entry_date'], pos['entry_price'], pos['high_watermark']) == ('20260918', 52.0, 52.0)
    assert out['new_exits'] == []


def test_orders_wait_while_suspended(monkeypatch, tmp_path):
    """停牌當天沒有開盤價：買單、賣單都留到下一個有開盤價的交易日。"""
    _use_tmp_state(monkeypatch, tmp_path, [_holding('H0')])
    update_positions('20260917', {'H0': {'open': 90.0, 'price': 84.0}}, True, [_candidate('N0', 1.0)])
    out = update_positions('20260918', {'H0': {'open': None, 'price': 84.0}}, True, [])
    assert [p['status'] for p in out['state']['open']] == ['pending_exit', 'pending_entry']
    assert out['new_entries'] == out['new_exits'] == []


def test_triggered_exit_frees_a_slot_but_blocks_itself(monkeypatch, tmp_path):
    """滿倉且一檔觸發出場：名額當天就能給別檔，但觸發的這檔當天不能再買。"""
    held = [_holding(f'H{i}') for i in range(rules.MAX_CONCURRENT)]
    _use_tmp_state(monkeypatch, tmp_path, held)
    lookup = {**_lookup([p['id'] for p in held], 100.0), 'H0': {'open': 90.0, 'price': 84.0, 'ma10': 90.0}}
    out = update_positions('20260918', lookup, True, [_candidate('H0', 99.0), _candidate('Z1', 1.0), _candidate('Z2', 0.5)])
    assert [e['id'] for e in out['new_entries']] == ['Z1']


def test_same_day_rerun_is_idempotent(monkeypatch, tmp_path):
    """同日跑兩次結果相同：今日新 pending 不轉進場、days_since_high 不重複累加。"""
    phase2 = {**_holding('H0'), 'phase': 2, 'high_watermark': 120.0, 'days_since_high': 3}
    pending = {'id': 'P0', 'name': 'P0', 'signal_date': '20260917', 'status': 'pending_entry',
               'phase': 1, 'entry_date': None, 'entry_price': None,
               'high_watermark': None, 'days_since_high': 0}
    _use_tmp_state(monkeypatch, tmp_path, [phase2, pending])
    lookup = {'H0': {'open': 118.0, 'price': 118.0, 'ma10': 110.0}, **_lookup(['P0', 'N0'], 50.0)}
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
    up = {'H0': {'open': 80.0, 'price': 85.0}, 'H1': {'price': 120.0, 'ma10': 99.0}}
    update_positions('20260919', up, True, [])                              # H0 成交、H1 進入 Phase 2
    update_positions('20260920', {'H1': {'price': 112.0, 'ma10': 115.0}}, True, [])
    out = update_positions('20260921', {'H1': {'open': 110.0, 'price': 109.0}}, True, [])
    assert out['track_record'] == {'closed': 2, 'wins': 1, 'avg_return': -5.0}   # −20% 與 +10%
