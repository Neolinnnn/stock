"""選股規則模組（spec：docs/superpowers/specs/2026-12-23-strategy-engine-rules-design.md）。"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import rules

NAN = float('nan')
KEYS = ('signal', 'price', 'ma5', 'ma10', 'ma20', 'ma60', 'cv_sharpe', 'cv_win_rate', 'cv_max_dd')
SAMPLES = {k: dict(zip(KEYS, v)) for k, v in {
    'A': ('BUY', 102, 101, 100, 98, 95, .30, .40, .20),       # 每個門檻都剛好相等
    'B': ('BUY', 103, 101, 100, 98, 95, .80, .50, .10),
    'C': ('HOLD', 101, 100.5, 100, 98, 95, .80, .50, .10),
    'D': ('BUY', 101, 100.5, 100, 98, 99, .80, .50, .10),
    'E': ('BUY', 101, 100.5, 100, 98, 95, .29, .50, .10),
    'F': ('BUY', 101, 100.5, None, 98, 95, .80, .50, .10),
    'G': ('BUY', 101, 100.5, 100, 98, 95, .80, .50, NAN),
    'H': ('BUY', 101, 100.5, 100, 98, 95, .80, .50),          # 舊報告：沒有 cv_max_dd 這個鍵
}.items()}
WANT = {   # 乖離、雙篩選、行動清單、持倉閘門
    'A': (2.0, True, True, True), 'B': (3.0, True, False, False),
    'C': (1.0, False, False, False), 'D': (1.0, True, True, False),
    'E': (1.0, False, False, True), 'F': (None, True, False, False),
    'G': (1.0, False, False, True), 'H': (1.0, True, True, True),
}


def judge(stock, bull=True):
    return rules.passes_dual_filter(stock), rules.in_action_list(stock), rules.passes_gate(stock, bull)


@pytest.mark.parametrize('k', SAMPLES)
def test_samples(k):
    s = SAMPLES[k]
    assert (rules.bias_ma10(s['price'], s['ma10']), *judge(s)) == WANT[k]


@pytest.mark.parametrize('k', 'ABCDEFG')
def test_dataframe_row_gives_same_builtin_bools(k):
    df = pd.DataFrame({i: SAMPLES[i] for i in 'ABCDEFG'}).T.infer_objects()
    got = judge(df.loc[k])
    assert got == WANT[k][1:] and all(type(v) is bool for v in got)


def test_numpy_scalars_count_as_numbers():
    s = {k: np.float64(v) if k != 'signal' else v for k, v in SAMPLES['A'].items()}
    assert judge(s) == (True, True, True) and all(type(v) is bool for v in judge(s))


def test_empty_stock_fails_without_error():
    assert judge({}) == (False, False, False)


@pytest.mark.parametrize('bad', [{'price': '101'}, {'ma10': 0}, {'price': NAN}, {'price': None}])
def test_unusable_price_or_ma10_fails(bad):
    assert judge({**SAMPLES['H'], **bad}) == (True, False, False)


@pytest.mark.parametrize('bull', [None, False])
def test_gate_closed_without_bull_market(bull):
    assert rules.passes_gate(SAMPLES['A'], bull) is False


def test_constants_are_read_at_call_time(monkeypatch):
    monkeypatch.setattr(rules, 'MAX_BIAS_MA10', 1.5)
    assert judge(SAMPLES['A']) == (True, False, False)
    assert judge(SAMPLES['H']) == (True, True, True)


def _reports():
    """2026-09-24（行動清單取消族群閘門）起、2026-12-23 止的每日報告。"""
    root = Path(__file__).parent.parent / 'daily_reports'
    for p in sorted(root.glob('2026*/summary.json')):
        if '20260924' <= p.parent.name <= '20261223':
            yield p.parent.name, json.loads(p.read_text(encoding='utf-8'))


def test_reproduces_sixty_days_of_live_lists():
    """驗收 1、2：重算的行動清單與持倉閘門，和當天存下的完全相同。"""
    days, wrong = 0, []
    for day, rep in _reports():
        stocks = [s for sec in rep['sectors'].values() for s in sec['stocks']]
        pos = rep.get('positions') or {}
        days += 1
        if {s['id'] for s in stocks if rules.in_action_list(s)} != {s['id'] for s in rep['qualified']}:
            wrong.append((day, '行動清單'))
        if ({s['id'] for s in stocks if rules.passes_gate(s, pos.get('taiex_bull'))}
                != {s['id'] for s in pos.get('gate_buys', [])}):
            wrong.append((day, '持倉閘門'))
    assert (days, wrong) == (60, [])


def test_changing_one_threshold_changes_every_consumer(monkeypatch):
    """驗收 3：乖離上限改成 1.5%，每日掃描、回測、實驗室與網頁文字一起變。"""
    import backtest
    import backtest_entry_lab
    from tests.test_daily_scan import _row, ds
    row = {**_row('1'), 'signal': 'BUY', 'price': 101.8, 'cv_sharpe': .8, 'cv_win_rate': .5}
    px = {'1': {f'202601{i:02d}': {'close': 100.0 if i < 11 else 102.0} for i in range(1, 12)}}  # 乖離 1.8%
    sig = {'stock_id': '1', 'date': '20260111', 'cv_sharpe': .8, 'cv_win_rate': .5}

    def seen():
        return (len(ds['build_summary']('20261223', {}, {'A': [row]}, None)['qualified']),
                len(backtest.filter_bias_ma10([sig], px)),
                backtest.signal_tags(sig, px['1'])['action_list'],
                backtest_entry_lab.FILTERS['BIAS10'][1]({'dist_ma10': 1.8}, {}),
                rules.web_text()['bias'])

    assert seen() == (1, 1, True, True, '乖離 MA10 ≤ 2%')
    monkeypatch.setattr(rules, 'MAX_BIAS_MA10', 1.5)
    assert seen() == (0, 0, False, False, '乖離 MA10 ≤ 1.5%')


def test_published_rules_json_is_current():
    path = Path(__file__).parent.parent / 'docs' / 'rules.json'
    assert json.loads(path.read_text(encoding='utf-8')) == rules.web_text()
