# -*- coding: utf-8 -*-
"""paper_trading：正二訊號、短線選股與出場規則。不打外部 API。"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import paper_trading as pt


def days(n, start='2026-01-01'):
    return pd.bdate_range(start, periods=n)


# ── 正二 ─────────────────────────────────────────────────────────────────────

def test_core_sells_only_after_falling_two_percent_below_ma60():
    t = pd.Series([100.0] * 70 + [99.0], index=days(71))
    assert pt.core_signal(t)['on'] is True
    t = pd.Series([100.0] * 70 + [95.0], index=days(71))
    s = pt.core_signal(t)
    assert s['on'] is False and s['since'] == t.index[-1].strftime('%Y-%m-%d')


def test_core_stays_out_until_two_percent_above_ma60():
    base = [100.0] * 70 + [90.0] * 5
    assert pt.core_signal(pd.Series(base + [100.0], index=days(76)))['on'] is False
    assert pt.core_signal(pd.Series(base + [110.0], index=days(76)))['on'] is True


# ── 短線選股 ──────────────────────────────────────────────────────────────────

def panel(last_value=50.0):
    """20 檔；S0 量縮創高且最強，其餘走平。"""
    ix = days(260, '2025-01-01')
    close = pd.DataFrame({f'S{i}': [100.0] * 260 for i in range(20)}, index=ix)
    close.loc[ix[-21:], 'S0'] = [100.0 + i for i in range(21)]
    value = pd.DataFrame(100.0, index=ix, columns=close.columns)
    value.loc[ix[-1], 'S0'] = last_value
    taiex = pd.Series(range(1000, 1260), index=ix, dtype=float)
    return close, value, taiex


def test_pick_finds_strong_stock_at_new_high_on_low_volume():
    assert pt.pick(*panel()) == ['S0']


def test_pick_rejects_normal_volume():
    assert pt.pick(*panel(last_value=100.0)) == []


def test_pick_is_empty_when_market_below_ma():
    close, value, taiex = panel()
    taiex.iloc[-1] = 900.0
    assert pt.pick(close, value, taiex) == []


def test_pick_ignores_recent_listings():
    close, value, taiex = panel()
    close.loc[close.index[:30], 'S0'] = None
    assert pt.pick(close, value, taiex) == []


# ── 短線出場 ──────────────────────────────────────────────────────────────────

def bars(rows):
    """rows：(open, high, close)，第一列為訊號日。"""
    return pd.DataFrame(rows, columns=['open', 'high', 'close'], index=days(len(rows)))


def bull(n, off=()):
    return pd.Series([i not in off for i in range(n)], index=days(n))


def test_settle_waits_for_next_open():
    assert pt.settle(bars([(100, 100, 100)]), bull(1))['status'] == 'pending'


def test_settle_skips_limit_up_open():
    assert pt.settle(bars([(100, 100, 100), (110, 110, 110)]), bull(2))['status'] == 'skipped'


def test_settle_takes_profit_from_the_day_after_entry():
    r = pt.settle(bars([(100, 100, 100), (100, 109, 105), (105, 109, 107)]), bull(3))
    assert (r['status'], r['reason'], r['exit']) == ('closed', '賺 8%', 108.0)
    assert r['exit_date'] == days(3)[2].strftime('%Y-%m-%d')


def test_settle_gap_above_target_sells_at_open():
    r = pt.settle(bars([(100, 100, 100), (100, 101, 101), (109, 110, 110)]), bull(3))
    assert r['exit'] == 109


def test_settle_stop_loss_sells_next_open():
    rows = [(100, 100, 100), (100, 100, 88)]
    r = pt.settle(bars(rows), bull(2))
    assert r['status'] == 'open' and r['sell_next'] == '賠 12%'
    r = pt.settle(bars(rows + [(86, 120, 90)]), bull(3))
    assert (r['status'], r['exit']) == ('closed', 86)


def test_settle_exits_after_twenty_days():
    rows = [(100, 100, 100)] * 22
    assert pt.settle(bars(rows[:21]), bull(21))['sell_next'] == '抱滿 20 天'
    assert pt.settle(bars(rows), bull(22))['status'] == 'closed'


def test_settle_exits_when_market_turns_bear():
    r = pt.settle(bars([(100, 100, 100)] * 3), bull(3, off=(2,)))
    assert r['sell_next'] == '大盤跌破季線'


def test_settle_return_is_net_of_costs():
    r = pt.settle(bars([(100, 100, 100), (100, 100, 100), (100, 108, 108)]), bull(3))
    assert r['ret'] == round((0.08 - pt.COST) * 100, 2)


# ── 每日更新 ──────────────────────────────────────────────────────────────────

def test_add_signals_respects_free_slots_and_skips_held():
    state = {'last_date': None, 'trades': [{'ticker': f'H{i}', 'status': 'open'} for i in range(3)]}
    pt.add_signals(state, '2026-01-05', ['H0', 'A', 'B', 'C'], {})
    assert [t['ticker'] for t in state['trades'][3:]] == ['A', 'B']


def test_add_signals_runs_once_per_day():
    state = {'last_date': None, 'trades': []}
    pt.add_signals(state, '2026-01-05', ['A'], {})
    pt.add_signals(state, '2026-01-05', ['B'], {})
    assert [t['ticker'] for t in state['trades']] == ['A']


# ── 官方行情解析 ───────────────────────────────────────────────────────────────

def test_parse_twse_reads_index_and_stocks():
    raw = {'tables': [
        {'fields': ['指數', '收盤指數'], 'data': [['發行量加權股價指數', '40,963.46']]},
        {'fields': ['證券代號', '證券名稱', '成交金額', '開盤價', '最高價', '收盤價'],
         'data': [['2330', '台積電', '1,000', '2,300', '2,310', '2,260'],
                  ['0050', '元大台灣50', '1', '1', '1', '1'],
                  ['1101', '台泥', '0', '--', '--', '--']]},
        {'title': None}]}
    index, rows = pt.parse_twse(raw)
    assert index == 40963.46
    assert rows == {'2330.TW': {'name': '台積電', 'open': 2300, 'high': 2310, 'close': 2260, 'value': 1000}}


def test_parse_twse_returns_none_on_holiday():
    assert pt.parse_twse({'stat': '很抱歉，沒有符合條件的資料!'}) == (None, {})


def test_parse_tpex_reads_stocks():
    raw = {'tables': [{'fields': ['代號', '名稱', '收盤', '開盤', '最高', '成交金額(元)'],
                       'data': [['6488', '環球晶', '578.00', '629.00', '629.00', '4,323']]}]}
    assert pt.parse_tpex(raw)['6488.TWO']['close'] == 578
