"""策略實驗室的判定與詳情（docs/assets/lab.js），以 node 執行。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import backtest_entry_lab

ROOT = Path(__file__).parent.parent
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='需要 node')


def _js(expr, **args):
    """把 args 當成 JS 變數，回傳 expr 的值。"""
    code = (ROOT / 'docs/assets/lab.js').read_text(encoding='utf-8')
    code += ''.join(f'\nconst {k}={json.dumps(v)};' for k, v in args.items())
    out = subprocess.run(['node', '-'], input=f'{code}\nconsole.log(JSON.stringify({expr}));',
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _stat(n=100, win=0.6, wilson=0.55, excess=1.0, **kw):
    return {'n': n, 'win_rate': win, 'wilson_lb': wilson, 'avg_ret': 3.0, 'profit_factor': 1.5,
            'avg_days': 20.0, 'worst': -18.0, 'bench_avg_return': 2.0, 'excess_return': excess, **kw}


def _exit(front=0.6, back=0.6, n_back=50, **kw):
    return _stat(**kw, wf_front={'n': 50, 'win_rate': front}, wf_back={'n': n_back, 'win_rate': back})


BASE = _exit(win=0.5, wilson=0.4, front=0.5, back=0.5, excess=-1.0)


# ── 三項回測標準 ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize('n, passed, label', [
    (19, False, '樣本不足（19 筆），不判定'),
    (20, True, '通過三項回測標準'),
])
def test_fewer_than_20_trades_is_not_judged(n, passed, label):
    std = _js('labStandards(s, b)', s=_exit(n=n), b=BASE)
    assert (std['pass'], std['label'], std['fails']) == (passed, label, [])


@pytest.mark.parametrize('s, label', [
    (_exit(wilson=0.5), '未通過 ①Wilson'),
    (_exit(front=0.5), '未通過 ②walk-forward'),
    (_exit(back=None, n_back=0), '未通過 ②walk-forward'),
    (_exit(excess=0), '未通過 ③0050'),
    (_exit(excess=None), '①② 通過・0050 未判定'),
])
def test_standards_name_what_failed(s, label):
    std = _js('labStandards(s, b)', s=s, b=BASE)
    assert (std['pass'], std['label']) == (False, label)


# ── 詳情 ────────────────────────────────────────────────────────────────────

def _entry(**filters):
    """entry_lab.json；參數為 代號=TP18SL15 的統計，三種出場都用同一份。"""
    ids = {'BASE': BASE, **filters}
    return {'filters': {k: {'label': k, 'exits': {ex: s for ex in ('TP18SL15', 'TRAIL15', 'MA5HALF')}}
                        for k, s in ids.items()}}


def _universe(verdict='✅ 通過', **stat):
    """condition_universe.json，含基準與條件 X。"""
    def years(s):
        return {'TP18SL15': {'all': s, '2025': s, '2026': s}}
    return {'years': ['2025', '2026'], 'rows': [
        {'id': 'BASE', 'verdict': '（基準）', **years(_stat(n=2000, win=0.5477, excess=0.5))},
        {'id': 'X', 'verdict': verdict, **years(_stat(**{'n': 1298, **stat}))}]}


def _detail(x, uni, cid='X'):
    return _js('labDetail(id, entry, uni)', id=cid, entry=_entry(X=x), uni=uni)


PASS, FAIL = _exit(n=21), _exit(n=21, wilson=0.3)


@pytest.mark.parametrize('x, uni, summary', [
    (PASS, _universe(), '兩邊都通過三項回測標準'),
    (PASS, _universe('❌ ①Wilson'), '只在行動清單的 21 筆通過，全追蹤池 1298 筆未通過，不能算有效'),
    (FAIL, _universe(), '單獨使用時通過，加在行動清單上沒有通過'),
    (FAIL, _universe('❌ ①Wilson'), '兩邊都沒通過'),
    (_exit(n=7), _universe(), '行動清單只有 7 筆，不判定；全追蹤池：通過'),
    (_exit(n=7), _universe('❌ ③0050'), '行動清單只有 7 筆，不判定；全追蹤池：未通過'),
    (PASS, {'years': [], 'rows': []}, '行動清單：通過；沒有全追蹤池資料'),
    (FAIL, None, '行動清單：未通過；全追蹤池資料載入失敗'),
    (_exit(excess=None), _universe(), '行動清單：未判定；全追蹤池：通過。資料不全，不下結論'),
    (PASS, _universe('樣本不足'), '行動清單：通過；全追蹤池：樣本不足。資料不全，不下結論'),
    (PASS, _universe('⚠️ ①②過，0050 未判定'), '行動清單：通過；全追蹤池：未判定。資料不全，不下結論'),
])
def test_summary_compares_both_backtests(x, uni, summary):
    assert _detail(x, uni)['summary'] == summary


def _check(checks, name):
    row, = [c for c in checks if c['name'].startswith(name)]
    return row['value'], row['target'], row['gap'], row['ok']


def test_each_standard_shows_value_target_and_gap():
    d = _detail(_exit(n=21, wilson=0.2834, front=0.5294, back=0.45, n_back=4, excess=0.23), _universe())
    assert _check(d['checks'], '①') == ('28.34%', '基準勝率 50.00%', '-21.66pp', False)
    assert _check(d['checks'], '② 前段（50 筆）') == ('52.94%', '同期基準 50.00%', '+2.94pp', True)
    assert _check(d['checks'], '② 後段（4 筆）') == ('45.00%', '同期基準 50.00%', '-5.00pp', False)
    assert _check(d['checks'], '③') == ('+3.00%', '0050 同期 +2.00%', '+0.23pp', True)


def test_narrow_win_is_not_rounded_into_a_tie():
    d = _detail(PASS, _universe(wilson=0.548))
    assert _check(d['universe']['checks'], '①') == ('54.80%', '基準勝率 54.77%', '+0.03pp', True)


def test_empty_segment_shows_dash():
    d = _detail(_exit(back=None, n_back=0), _universe())
    assert _check(d['checks'], '② 後段（0 筆）') == ('—', '同期基準 50.00%', '—', False)
    assert not [w for w in ('NaN', 'null', 'undefined') if w in json.dumps(d, ensure_ascii=False).replace(': null', '')]


def test_missing_0050_is_undecided():
    d = _detail(_exit(excess=None, bench_avg_return=None), _universe())
    assert _check(d['checks'], '③') == ('+3.00%', '0050 同期 —', '未判定', None)


def test_few_trades_show_numbers_without_marks():
    assert {c['ok'] for c in _detail(_exit(n=7), _universe())['checks']} == {None}


def test_universe_lists_every_year_against_the_same_year_baseline():
    u = _detail(PASS, _universe('❌ ②2025', win=0.5))['universe']
    assert u['verdict'] == '❌ ②2025'
    assert _check(u['checks'], '② 2025（1298 筆）') == ('50.00%', '同期基準 54.77%', '-4.77pp', False)
    assert _check(u['checks'], '② 2026') == ('50.00%', '同期基準 54.77%', '-4.77pp', False)


@pytest.mark.parametrize('uni, note', [
    (None, '全追蹤池資料載入失敗'),
    ({'years': [], 'rows': []}, '這個條件需要行動清單才有的欄位，沒有全追蹤池資料'),
])
def test_universe_missing_says_why(uni, note):
    assert _detail(PASS, uni)['universe'] == {'note': note}


def test_three_exits_side_by_side():
    entry = _entry(X=PASS)
    entry['filters']['X']['exits']['MA5HALF'] = _exit(n=24, win=0.375, excess=-1.64)
    rows = _js('labDetail("X", entry, null).exits', entry=entry)
    assert [r['name'] for r in rows] == ['停利18%／停損15%', '追蹤停損15%', '均線分批（跌破MA5賣半、MA10清倉）']
    assert rows[2] == {'name': rows[2]['name'], 'n': 24, 'win': '37.50%', 'avg': '+3.00%', 'excess': '-1.64pp',
                       'pf': 1.5, 'days': 20.0, 'worst': '-18.00%'}


def test_baseline_is_not_judged():
    d = _detail(PASS, _universe(), cid='BASE')
    assert (d['summary'], d['checks']) == ('比較基準，不做判定', [])
    assert {c['ok'] for c in d['universe']['checks']} == {None}


# ── 分類與回測程式同步 ───────────────────────────────────────────────────────

def test_every_filter_belongs_to_exactly_one_group():
    grouped = [i for ids in _js('LAB_GROUPS').values() for i in ids]
    assert sorted(grouped) == sorted(set(backtest_entry_lab.FILTERS) - {'BASE'})


def test_marks_agree_with_the_backtest_verdict():
    """✓／✗ 由網頁算、判定由 backtest_condition_universe 算，兩邊要一致。"""
    entry = json.loads((ROOT / 'docs/entry_lab.json').read_text(encoding='utf-8'))
    uni = json.loads((ROOT / 'docs/condition_universe.json').read_text(encoding='utf-8'))
    marks = _js('uni.rows.filter(r => r.id !== "BASE").map(r => [r.verdict, '
                'labDetail(r.id, entry, uni).universe.checks.filter(c => c.ok === false).map(c => c.key)])',
                entry=entry, uni=uni)
    judged = [(v, fails) for v, fails in marks if v[0] in '✅❌']
    assert judged
    for verdict, fails in judged:
        assert verdict == ('❌ ' + '、'.join(fails) if fails else '✅ 通過')


def test_condition_missing_from_entry_lab_still_opens():
    """兩個回測檔各自更新；新條件可能只在全追蹤池那份。"""
    d = _js('labDetail("X", entry, uni)', entry=_entry(), uni=_universe())
    assert d['summary'] == '行動清單的回測檔還沒有這個條件，下次更新後才有完整詳情'
    assert (d['checks'], d['exits'], d['universe']['verdict']) == ([], [], '✅ 通過')


# ── 行動清單上方的回測成績 ─────────────────────────────

RECORD = {'label': '近3年', 'end': '20261225', 'n': 113, 'win_rate': 0.3009, 'avg_ret': -9.14, 'excess_return': -6.39}


def test_list_record_text_loses_to_0050():
    text = _js('listRecordText(r)', r=RECORD)
    assert text == ('近3年回測（到 2026-12-25）113 筆：勝率 30%、平均每筆 -9.1%，'
                    '比同期 0050 少 6.4 個百分點，未達有效標準。')


def test_list_record_text_beats_0050_makes_no_pass_claim():
    text = _js('listRecordText(r)', r={**RECORD, 'avg_ret': 2.0, 'excess_return': 1.25})
    assert '平均每筆 +2.0%' in text and '多 1.3 個百分點' in text and '標準' not in text


@pytest.mark.parametrize('record', [None, {}, {**RECORD, 'n': 0, 'win_rate': None, 'avg_ret': None}])
def test_list_record_text_without_data_is_empty(record):
    assert _js('listRecordText(r)', r=record) == ''


def test_list_record_text_without_benchmark():
    text = _js('listRecordText(r)', r={**RECORD, 'excess_return': None})
    assert '0050' not in text and '標準' not in text
