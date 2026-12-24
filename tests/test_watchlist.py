"""自選清單：前端組列（docs/assets/watchlist.js）與 Apps Script 後端（scripts/watchlist.gs），以 node 執行。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='需要 node')


def _node(source, script):
    code = (ROOT / source).read_text(encoding='utf-8') + '\n' + script
    out = subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


# ── 前端組列 ────────────────────────────────────────────────────────────────

def _scan(day, *stocks):
    return {'meta': {'掃描日期': day}, 'stocks': list(stocks)}


def _stock(sid, signal='HOLD', price=100.0, sector='IC設計'):
    return {'id': sid, 'name': f'股{sid}', 'sector': sector, 'price': price, 'signal': signal,
            'rsi': 50.0, 'rsi10': 51.0, 'ret20': 1.0, 'chipTotal': 5, 'chip5d': 9}


def _file(day, close=100.0, pct=2.0):
    return {'name': '檔名', 'industry': '其他', 'ohlcv': {'date': ['2026-01-02', day]},
            'quote': {'close': close, 'change_pct': pct}}


def _rows(ids, cur, prev=None, lw=None, lw_prev=None, files=None):
    args = [[{'id': i, 'name': i} for i in ids], cur, prev, lw, lw_prev, files or {}]
    return _node('docs/assets/watchlist.js',
                 f'console.log(JSON.stringify(watchlistRows(...{json.dumps(args)})))')


def test_row_uses_latest_scan_and_same_day_change():
    row, = _rows(['2451'], _scan('20261224', _stock('2451', price=297.5)),
                 files={'2451': _file('2026-12-24', 297.5, 2.06)})
    assert (row['price'], row['chg'], row['rsi'], row['chip5d']) == (297.5, 2.06, 50.0, 9)
    assert row['changes'] == [] and row['stale'] is None


def test_change_percent_of_another_day_is_not_shown():
    row, = _rows(['2451'], _scan('20261224', _stock('2451')), files={'2451': _file('2026-12-23')})
    assert row['chg'] is None


def test_duplicates_collapse_and_sectors_merge():
    cur = _scan('20261224', _stock('2379', sector='IC設計'), _stock('2379', sector='AI PC'))
    row, = _rows(['2379', '2379'], cur)
    assert row['sector'] == 'IC設計、AI PC'


def test_changed_stocks_come_first():
    cur = _scan('20261224', _stock('1111'), _stock('2222', 'BUY'), _stock('3333'))
    prev = _scan('20261223', _stock('1111'), _stock('2222'), _stock('3333'))
    lw = {'stocks': {'1111': {'s': '三陽開泰'}, '3333': {'s': '三陽開泰'}}}
    lw_prev = {'stocks': {'1111': {'s': '三陽開泰'}, '3333': {'s': '均線糾結'}}}
    rows = _rows(['1111', '3333', '2222'], cur, prev, lw, lw_prev)
    assert [(r['id'], r['changes']) for r in rows] == [
        ('2222', ['訊號 HOLD→BUY']), ('3333', ['燈號 均線糾結→三陽開泰']), ('1111', [])]


def test_no_change_reported_without_previous_data():
    lw = {'stocks': {'1111': {'s': '三陽開泰'}}}
    row, = _rows(['1111'], _scan('20261224', _stock('1111', 'BUY')), None, lw, None)
    assert row['changes'] == []


def test_stock_outside_scan_shows_its_data_date():
    old, none = _rows(['2316', '9999'], _scan('20261224'), files={'2316': _file('2026-06-22', 50.0)})
    assert (old['price'], old['chg'], old['stale']) == (50.0, 2.0, '20260622')
    assert (none['price'], none['stale'], none['name']) == (None, '', '9999')


# ── Apps Script ─────────────────────────────────────────────────────────────

STUB = '''
const sheet = {rows: [['id','added_at'], ['2379','x'], ['2379','x'], ['2330','x']],
  getDataRange(){ return {getValues: () => this.rows.map(r => [...r])}; },
  appendRow(r){ this.rows.push(r); }, deleteRow(n){ this.rows.splice(n - 1, 1); }};
globalThis.SpreadsheetApp = {openById: () => ({getSheetByName: () => sheet}), flush(){}};
globalThis.LockService = {getScriptLock: () => ({waitLock(){}, releaseLock(){}})};
globalThis.ContentService = {MimeType: {}, createTextOutput: t => ({setMimeType: () => JSON.parse(t)})};
let twseCode = 200, scanStocks = [], mails = [];
globalThis.UrlFetchApp = {fetch: url => {
  const body = url.includes('twse') ? [{Code: '2330', Name: '台積電'}]
    : url.includes('tpex') ? [{SecuritiesCompanyCode: '4979', CompanyName: '華星光'}]
    : url.includes('dates.json') ? ['20261224'] : {stocks: scanStocks};
  return {getResponseCode: () => url.includes('twse') ? twseCode : 200, getContentText: () => JSON.stringify(body)};
}};
globalThis.Utilities = {formatDate: () => '2026-12-24'};
globalThis.GmailApp = {sendEmail: (to, subject, body) => mails.push(body)};
const post = body => doPost({postData: {contents: JSON.stringify(body)}});
const out = v => console.log(JSON.stringify(v));
'''


def _gas(script):
    return _node('scripts/watchlist.gs', STUB + script)


def test_add_accepts_otc_and_rejects_unknown_or_duplicate():
    assert _gas("out(['4979','2330','0000'].map(id => post({action:'add', id})))") == [
        {'ok': True, 'id': '4979', 'name': '華星光'}, {'error': 'duplicate'}, {'error': 'not_found'}]


def test_add_does_not_blame_the_code_when_quotes_are_down():
    assert _gas("twseCode = 503; out(post({action:'add', id:'4979'}))") == {'error': 'quote_source_down'}


def test_remove_deletes_every_copy():
    assert _gas("post({action:'remove', id:'2379'}); out(doGet({}).stocks.map(s => s.id))") == ['2330']


def test_alert_mail_only_lists_buy_and_sell():
    mails = _gas("scanStocks = [{id:'2330',name:'台積電',signal:'HOLD'},{id:'2379',name:'瑞昱',signal:'BUY'}];"
                 "sendAlertEmail(); out(mails)")
    assert len(mails) == 1 and mails[0].count('瑞昱') == 1 and '台積電' not in mails[0]
