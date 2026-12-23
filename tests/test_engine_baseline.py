"""回測引擎合併的比對基準（spec 驗收 5、6）：合併前後，出場的觸發日與原因必須相同。

樣本檔產生於 2026-12-23，合併前的引擎算出，之後不可改動：
- engine_live_positions.json：positions.json 已平倉的 21 筆＋FinMind 未還原日 K
- engine_entries.json：2026-09-01 起 302 筆 BUY 的次日開盤進場＋docs/stocks 日 K
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import backtest_entry_lab as lab
from position_tracker import _step_holding

FIXTURES = Path(__file__).parent / 'fixtures'
LIVE = json.loads((FIXTURES / 'engine_live_positions.json').read_text(encoding='utf-8'))
ENTRIES = json.loads((FIXTURES / 'engine_entries.json').read_text(encoding='utf-8'))
COLS = ['date', 'open', 'high', 'low', 'close']


def test_fixture_sizes():
    assert (len(LIVE), len(ENTRIES['rows'])) == (21, 302)


@pytest.mark.parametrize('p', LIVE, ids=lambda p: f"{p['id']}-{p['entry_date']}")
def test_live_positions_replay(p):
    """逐日餵收盤價與 MA10，出場日與原因要和正式持倉紀錄相同。"""
    df = pd.DataFrame(p['bars'], columns=COLS)
    ma10 = df['close'].rolling(10).mean()
    pos = {'entry_price': p['entry_price'], 'phase': 1,
           'high_watermark': p['entry_price'], 'days_since_high': 0}
    for d, c, m in zip(df['date'], df['close'], ma10):
        if d <= p['entry_date']:
            continue
        out = _step_holding(pos, c, None if pd.isna(m) else m)
        if out:
            assert (d, out['exit_reason']) == (p['exit_date'], p['exit_reason'])
            return
    pytest.fail('重放後沒有出場')


def test_entries_exit_triggers():
    """固定停利18%／停損15% 與均線分批的觸發日。均線分批於觸發隔日開盤成交，觸發日為前一根。"""
    bars = {sid: pd.DataFrame(b, columns=COLS) for sid, b in ENTRIES['bars'].items()}
    diff = []
    for sid, signal, entry, price, tp_day, tp_why, ma_day, ma_why in ENTRIES['rows']:
        df = bars[sid]
        days = list(df['date'])
        assert lab.get_entry(df, signal) == (entry, price)
        a, m = lab.sim_tpsl(df, entry, price), lab.sim_ma5_ma10(df, entry, price)
        got = (a and a['exit'], a and a['why'], m and days[days.index(m['exit']) - 1], m and m['why'])
        if got != (tp_day, tp_why, ma_day, ma_why):
            diff.append((sid, signal, got))
    assert diff == []
