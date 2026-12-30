"""回測頁交易紀錄的未實現損益（docs/assets/trades.js），以 node 執行。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
TRADE = {'entry_price': 211.5, 'gross_pct': 1.655, 'ret_pct': 1.07}   # 成本 0.585%


def _ret(trade, price, latest='20261230'):
    code = (ROOT / 'docs/assets/trades.js').read_text(encoding='utf-8')
    code += f'\nconsole.log(JSON.stringify(unrealizedPct({json.dumps(trade)}, {json.dumps(price)}, "{latest}")));'
    return json.loads(subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True).stdout)


pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='需要 node')


def test_uses_latest_close_and_keeps_cost():
    # (226 / 211.5 − 1) × 100 − 0.585
    assert _ret(TRADE, {'close': 226.0, 'date': '20261230'}) == pytest.approx(6.271, abs=0.001)


def test_same_close_as_backtest_gives_same_return():
    assert _ret(TRADE, {'close': 215.0, 'date': '20261230'}) == pytest.approx(TRADE['ret_pct'], abs=0.001)


def test_half_sold_only_moves_the_remaining_half():
    trade = {'entry_price': 100, 'half_price': 110, 'gross_pct': 5.0, 'ret_pct': 4.415}
    assert _ret(trade, {'close': 90, 'date': '20261230'}) == pytest.approx(-0.585)


@pytest.mark.parametrize('price', [None, {'close': 300.0, 'date': '20261120'}])
def test_missing_or_stale_price_keeps_backtest_return(price):
    assert _ret(TRADE, price) == TRADE['ret_pct']
