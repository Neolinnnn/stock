"""我的持倉：網頁的出場判斷要和回測引擎一致；後端沒有通關碼不可讀寫。以 Node 執行實際的 JS 與 GAS 檔。"""
import json
import random
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

import engine
import rules

ROOT = Path(__file__).parent.parent
MY_EXIT = rules.web_text()['my_exit']
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='需要 Node')


def _node(code, data=None):
    """執行一段 JS，回傳它 console.log 的 JSON；trades.js 的函式可直接呼叫，D 為傳入的資料。"""
    src = (ROOT / 'docs/assets/trades.js').read_text(encoding='utf-8')
    code = f"const D=JSON.parse(require('fs').readFileSync(0,'utf8'));\n{src}\n{code}"
    out = subprocess.run(['node', '-e', code], input=json.dumps(data), cwd=ROOT,
                         capture_output=True, text=True, encoding='utf-8')
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _bars(closes, start=date(2026, 1, 1)):
    return {'date': [(start + timedelta(i)).isoformat() for i in range(len(closes))], 'close': closes}


def _signal(closes, buy_day=0, latest=None, price=100):
    bars = _bars(closes)
    trade = {'exit_rule': MY_EXIT['id'], 'buy_price': price, 'buy_date': bars['date'][buy_day]}
    return _node('console.log(JSON.stringify(tradeSignal(D.t,D.b,D.l,D.m)))',
                 {'t': trade, 'b': bars, 'l': latest or bars['date'][-1], 'm': MY_EXIT['max_hold']})


def test_my_exit_is_an_engine_rule():
    """網頁停利停損與最長持有天數，和回測「TP15_SL15」是同一條規則。"""
    assert engine.EXIT_RULES[MY_EXIT['id']][2] == MY_EXIT['max_hold']


def test_same_trigger_as_engine():
    """隨機走勢逐筆比對觸發日與原因（含停牌缺價）。"""
    class NoBench:
        def open_ret_pct(self, *_):
            return None

    rng, cases = random.Random(1), []
    _, step, max_hold = engine.EXIT_RULES[MY_EXIT['id']]
    for vol in (0.003, 0.02, 0.04):
        for _ in range(60):
            closes = [100.0]
            while len(closes) < 80:
                closes.append(round(closes[-1] * (1 + rng.uniform(-vol, vol)), 2))
            closes = [c if i < 2 or rng.random() > .03 else None for i, c in enumerate(closes)]
            bars = _bars(closes)
            prices = engine._tradable({d: {'open': c, 'close': c} for d, c in zip(bars['date'], closes)})
            t = engine._trade({'stock_id': '1', 'stock_name': '', 'date': bars['date'][0]}, prices, step, max_hold, NoBench())
            cases.append({'t': {'exit_rule': MY_EXIT['id'], 'buy_price': closes[1], 'buy_date': bars['date'][1]},
                          'b': bars, 'want': [t['reason'], t['trigger_date']]})
    got = _node("console.log(JSON.stringify(D.c.map(c=>{const s=tradeSignal(c.t,c.b,'2026-01-01',D.m);"
                "return [s.reason,s.trigger]})))", {'c': cases, 'm': MY_EXIT['max_hold']})
    assert got == [c['want'] for c in cases]
    assert {r for r, _ in got} == {'TP', 'SL', 'MAX'}


def test_signal_states():
    assert _signal([100, 101])['state'] == 'hold'
    assert _signal([100, 120], buy_day=1)['state'] == 'wait'           # 買進當天的收盤不判斷
    assert _signal([100, 101], latest='2026-02-01')['state'] == 'stale'
    assert _signal([100, 80, 100], latest='2026-02-01')['state'] == 'sell'   # 已觸發的不因資料過期或反彈而消失
    assert _signal([None])['state'] == 'stale'


def test_warns_on_split_like_jump():
    assert _signal([100, 100, 25])['jump'] == '2026-01-03'
    assert _signal([100, 100, 91])['jump'] is None


def test_bought_before_available_history():
    bars = _bars([100.0] * 90)
    s = _node('console.log(JSON.stringify(tradeSignal(D.t,D.b,"2026-01-01",60)))',
              {'t': {'exit_rule': MY_EXIT['id'], 'buy_price': 100, 'buy_date': '2025-06-01'}, 'b': bars})
    assert (s['state'], s['reason'], s['trigger']) == ('sell', 'MAX', None)


def test_win_rate_is_after_cost_and_only_closed():
    trades = [{'buy_price': 100, 'sell_price': p} for p in (110, 100.5, 90, None)]
    s = _node('console.log(JSON.stringify(tradeStats(D.t,D.c)))', {'t': trades, 'c': rules.ROUND_TRIP_COST_PCT})
    assert (s['n'], s['wins'], s['open']) == (3, 1, 1)   # +0.5% 不夠付成本，算敗
    assert s['avg'] == pytest.approx((10 + .5 - 10) / 3 - rules.ROUND_TRIP_COST_PCT)


# ── 後端 ──────────────────────────────────────────────────────────────────────

BUY = {'action': 'trade_buy', 'trade_id': '0' * 36, 'stock_id': '0050', 'name': '=測試', 'list_date': '20261223',
       'exit_rule': 'TP15_SL15', 'buy_date': '2026-12-23', 'buy_price': 100.5, 'shares': 1000}


def _gas(calls, passcode='long-enough-pass'):
    return _node("const g=require('./tests/fixtures/gas_env.js')(D.p,'2026-12-24');"
                 "const r=D.c.map(c=>g.post(c));"
                 "console.log(JSON.stringify({r,sheets:Object.keys(g.sheets)}))", {'p': passcode, 'c': calls})


def test_backend_refuses_without_passcode():
    calls = [{**BUY, 'action': a, **p} for a in ('trade_list', 'trade_buy', 'trade_sell', 'trade_delete')
             for p in ({}, {'passcode': ''}, {'passcode': 'wrong'}, {'passcode': None})]
    out = _gas(calls)
    assert {json.dumps(r) for r in out['r']} == {'{"error": "bad_passcode"}'} and out['sheets'] == []
    # 沒設定或太短：帶對也不行，避免未設定時空字串等於空字串
    for p in (None, '', 'short'):
        assert _gas([{**BUY, 'passcode': p}], p)['r'] == [{'error': 'passcode_not_configured'}]


def test_backend_buy_sell_delete():
    ok = {'passcode': 'long-enough-pass'}
    sell = {**ok, 'action': 'trade_sell', 'trade_id': BUY['trade_id'], 'sell_date': '2026-12-24', 'sell_price': 110}
    r = _gas([{**ok, **BUY}, {**ok, **BUY}, sell, {**sell, 'sell_price': 111},
              {**ok, 'action': 'trade_delete', 'trade_id': BUY['trade_id']}])['r']
    assert len(r[1]['trades']) == 1                     # 重送不重複記
    t = r[0]['trades'][0]
    assert (t['stock_id'], t['name'], t['buy_price'], t['shares'], t['sell_price']) == ('0050', '測試', 100.5, 1000, None)
    assert [x['trades'][0]['sell_price'] for x in r[2:4]] == [110, 111]   # 賣出價可更正
    assert r[4]['trades'] == []


@pytest.mark.parametrize('bad, error', [
    ({'buy_price': 0}, 'invalid_price'), ({'buy_price': '100'}, 'invalid_price'), ({'buy_price': None}, 'invalid_price'),
    ({'buy_date': '2026-12-25'}, 'invalid_date'), ({'buy_date': '2026-99-99'}, 'invalid_date'),
    ({'shares': 1.5}, 'invalid_shares'), ({'shares': -1}, 'invalid_shares'),
    ({'stock_id': '<b>'}, 'invalid_stock_id'), ({'exit_rule': 'X'}, 'invalid_exit_rule'), ({'trade_id': '1'}, 'invalid_trade_id'),
])
def test_backend_rejects_bad_input(bad, error):
    out = _gas([{**BUY, 'passcode': 'long-enough-pass', **bad}, {'action': 'trade_list', 'passcode': 'long-enough-pass'}])
    assert out['r'] == [{'error': error}, {'ok': True, 'trades': []}]


def test_backend_rejects_sell_before_buy():
    ok = {'passcode': 'long-enough-pass'}
    r = _gas([{**ok, **BUY}, {**ok, 'action': 'trade_sell', 'trade_id': BUY['trade_id'], 'sell_date': '2026-12-22', 'sell_price': 1}])
    assert r['r'][1] == {'error': 'invalid_date'}
