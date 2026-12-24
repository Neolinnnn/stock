"""回測引擎合併的比對基準（spec 驗收 5、6）：合併前後，出場的觸發日與原因必須相同。

樣本檔產生於 2026-12-23，合併前的引擎算出，之後不可改動：
- engine_live_positions.json：positions.json 已平倉的 21 筆＋FinMind 未還原日 K
- engine_entries.json：2026-09-01 起 302 筆 BUY 的次日開盤進場＋docs/stocks 日 K，由 test_engine 比對
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
from position_tracker import step_holding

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
        out = step_holding(pos, c, None if pd.isna(m) else m)
        if out:
            assert (d, out) == (p['exit_date'], p['exit_reason'])
            return
    pytest.fail('重放後沒有出場')
