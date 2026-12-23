"""週報（spec：docs/superpowers/specs/2026-12-23-weekly-report-and-light-theme-design.md）。"""
import json
from datetime import datetime

import pytest

import weekly_summary as ws


# ── 真實資料：12/14～12/18 那週（每日報告不可改寫，可當固定答案）─────────────────

@pytest.fixture(scope='module')
def real():
    return ws.build_weekly(ws.load_reports(datetime(2026, 12, 18)))


def test_last_week_list_vs_market(real):
    """驗收 1：上週名單 17 檔、平均 +2.24%、大盤 +4.41%、4 檔贏大盤。"""
    last = real['last_list']
    assert (last['count'], last['avg_pct'], last['beat']) == (17, 2.24, 4)
    assert real['market']['taiex_week_pct'] == 4.41
    assert last['diff_pct'] == -2.17
    assert (last['rows'][0]['name'], last['rows'][-1]['name']) == ('健策', '南亞')
    assert real['headline'] == '大盤漲 4.4%，上週名單平均漲 2.2%，17 檔裡 4 檔贏大盤'


def test_sector_weekly_return(real):
    """驗收 2：族群用成分股真正的週漲跌，不是 20 日漲幅的差距。"""
    s = real['sectors']
    assert (s[0]['sector'], s[0]['ret_pct'], s[0]['rank_change']) == ('AI ASIC/IP', 13.47, 3)
    assert (len(s), s[-1]['sector'], s[-1]['ret_pct']) == (18, 'ABF載板', -2.58)
    assert sum(x['ret_pct'] < 0 for x in s) == 3


def test_month_list_vs_market(real):
    """驗收 3：本月 23 檔平均 -2.55%、同期大盤 -0.68%、7 檔贏大盤。"""
    m = real['month']
    assert (m['count'], m['avg_pct'], m['market_avg_pct'], m['beat']) == (23, -2.55, -0.68, 7)


def test_watch_lines(real):
    text = {x['label']: x['text'] for x in real['watch']['lines']}
    assert '43,282' in text['大盤'] and '12.6%' in text['大盤']
    assert '3,821' in text['世芯-KY（持有中）'] and '5,169' in text['世芯-KY（持有中）']
    assert [p['name'] for p in real['watch']['pullback']] == ['定穎投控', '正文', '健鼎', '創意', '健策']


def test_entry_listed_once_when_pending_then_filled(real):
    """驗收 4：週二掛單、週三成交，只算一次進場。"""
    assert [(e['id'], e['entry_price']) for e in real['positions']['entries']] == [('3661', 4495.0)]


# ── 邊界狀況：自編報告 ────────────────────────────────────────────────────────

def _rep(date, prices, taiex=100.0, qualified=(), positions=None):
    """一個族群 A，prices = {代號: 收盤}；qualified = 入選代號。"""
    return {
        'date': date,
        'market': {} if taiex is None else {'加權指數': taiex},
        'sectors': {'A': {'stocks': [{'id': i, 'name': f'股{i}', 'price': p} for i, p in prices.items()]}},
        'qualified': [{'id': i, 'name': f'股{i}', 'sector': 'A', 'price': prices[i]} for i in qualified],
        'positions': positions or {},
    }


def test_no_list_last_week():
    """驗收 5：上週沒有入選，不出現 0%。"""
    w = ws.build_weekly([_rep('20261211', {'1': 100.0}), _rep('20261218', {'1': 105.0}, 103.0)])
    assert w['last_list']['count'] == 0 and w['last_list']['avg_pct'] is None
    assert w['headline'] == '大盤漲 3.0%，上週沒有入選個股'


def test_new_year_week_and_short_week():
    """驗收 6：跨年週（ISO 第 53 週）算同一週；隔週連假只剩 2 個交易日。"""
    reps = [_rep('20261224', {'1': 90.0}), _rep('20261225', {'1': 100.0}, qualified=['1']),
            _rep('20261228', {'1': 101.0}, qualified=['1']), _rep('20261231', {'1': 110.0}, 102.0),
            _rep('20270107', {'1': 111.0}, 102.0), _rep('20270108', {'1': 99.0}, 102.0)]
    w = ws.build_weekly(reps[:4])
    assert (w['week_start'], w['week_ending'], w['days_covered']) == ('2026-12-28', '2026-12-31', 2)
    assert w['last_list']['range'] == ['2026-12-24', '2026-12-25']
    assert w['last_list']['rows'][0]['ret_pct'] == 10.0
    w = ws.build_weekly(reps)
    assert (w['week_start'], w['days_covered']) == ('2027-01-07', 2)
    assert w['last_list']['range'] == ['2026-12-28', '2026-12-31']
    assert w['last_list']['rows'][0]['ret_pct'] == -10.0
    assert w['month']['count'] == 0          # 新的一年重新累計


def test_split_is_excluded_and_reported():
    """驗收 7：一拆四造成的 -75% 不列入平均，並註明是哪一檔。"""
    w = ws.build_weekly([_rep('20261211', {'1': 100.0, '2': 400.0}, qualified=['1', '2']),
                         _rep('20261217', {'1': 104.0, '2': 100.0}, 101.0),
                         _rep('20261218', {'1': 106.0, '2': 101.0}, 102.0)])
    assert (w['last_list']['count'], w['last_list']['avg_pct']) == (1, 6.0)
    assert w['last_list']['excluded'] == ['2 股2']
    assert w['sectors'][0]['ret_pct'] == 6.0
    assert w['month']['avg_pct'] == 6.0


def test_missing_taiex_is_not_zero():
    """驗收 8：缺加權指數時不比較，不當成 0%。"""
    w = ws.build_weekly([_rep('20261211', {'1': 100.0}, None, qualified=['1']),
                         _rep('20261218', {'1': 105.0}, None)])
    assert w['market']['taiex_week_pct'] is None
    assert (w['last_list']['avg_pct'], w['last_list']['diff_pct'], w['last_list']['beat']) == (5.0, None, None)
    assert w['headline'] == '上週名單平均漲 5.0%（缺大盤資料，無法比較）'
    md = ws.render_markdown(w)
    assert 'None' not in md and '| — |' in md


def test_first_week_without_previous_reports():
    w = ws.build_weekly([_rep('20261217', {'1': 100.0}), _rep('20261218', {'1': 105.0})])
    assert w['last_list']['count'] == 0 and w['sectors'] == []
    assert 'None' not in ws.render_markdown(w)


def test_listed_on_last_day_has_no_result_yet():
    """最後一天才入選的個股還沒有結果，不能拿 0% 拉低平均。"""
    w = ws.build_weekly([_rep('20261211', {'1': 100.0, '2': 50.0}, qualified=['1']),
                         _rep('20261218', {'1': 110.0, '2': 50.0}, 102.0, qualified=['2'])])
    assert (w['month']['count'], w['month']['avg_pct']) == (2, 10.0)
    assert w['month']['note'].startswith('1 檔平均 +10.00%') and '另 1 檔尚無結果' in w['month']['note']


def test_list_with_no_results_at_all():
    w = ws.build_weekly([_rep('20261211', {'1': 100.0}), _rep('20261218', {'1': 110.0}, qualified=['1'])])
    assert w['month']['note'] == '1 檔剛入選，尚無結果'


def test_five_limit_downs_are_a_real_loss():
    """連續 5 根跌停（−40.95%）是真實下跌，排除會讓平均虛高；只有單日超出漲跌停才視為分割。"""
    days = ['20261211', '20261214', '20261215', '20261216', '20261217', '20261218']
    w = ws.build_weekly([_rep(d, {'1': 100 * .9 ** i}, qualified=['1'] if i == 0 else []) for i, d in enumerate(days)])
    assert w['last_list']['avg_pct'] == -40.95 and w['last_list']['excluded'] == []


def test_holding_second_phase_shows_floor():
    pos = {'taiex_bull': True, 'taiex_ma60': 90.0, 'holding': [
        {'id': '1', 'name': '股1', 'signal_date': '20261201', 'entry_price': 100.0, 'phase': 2, 'days_since_high': 3}]}
    w = ws.build_weekly([_rep('20261211', {'1': 118.0}), _rep('20261218', {'1': 120.0}, positions=pos)])
    text = {x['label']: x['text'] for x in w['watch']['lines']}
    assert '107' in text['股1（持有中）'] and '10 日均線' in text['股1（持有中）']
    assert '跌破' in text['大盤']
    assert w['positions']['holding'][0]['pnl_pct'] == 20.0


def test_exit_order_and_fill_count_as_one():
    """觸發當天掛單、隔天開盤成交是同一筆出場，只列一次，報酬取成交後的數字。"""
    order = {'id': '1', 'name': '股1', 'status': 'pending_exit', 'return_pct': -16.0, 'exit_reason': 'SL'}
    fill = {'id': '1', 'name': '股1', 'exit_price': 82.0, 'return_pct': -18.0, 'exit_reason': 'SL'}
    reps = [_rep('20261211', {'1': 100.0}), _rep('20261217', {'1': 84.0}, positions={'new_exits': [order]}),
            _rep('20261218', {'1': 82.0}, positions={'new_exits': [fill]})]
    exits = ws.build_weekly(reps)['positions']['exits']
    assert [(x['return_pct'], x['date'], 'pending' in x) for x in exits] == [(-18.0, '2026-12-18', False)]
    waiting = ws.build_weekly(reps[:2])['positions']
    assert waiting['exits'][0]['pending'] and '待次日成交' in ''.join(ws._position_lines(waiting))


# ── 週評與輸出 ───────────────────────────────────────────────────────────────

class _Writer:
    def __init__(self, fail=False):
        self.fail = fail

    def generate(self, task, context, **kw):
        if self.fail:
            raise RuntimeError('api down')
        self.context = context
        return '反彈集中在少數族群。'


def test_narrative_failure_leaves_the_rest(real):
    """驗收 9：Gemini 失敗時週評留空，其餘內容照常。"""
    assert ws.generate_narrative(_Writer(fail=True), real) == ''
    md = ws.render_markdown(real)
    assert '週評' not in md and '上週名單對帳' in md


def test_narrative_prompt_states_units(real):
    w = _Writer()
    assert ws.generate_narrative(w, real) == '反彈集中在少數族群。'
    assert '百分點' in w.context['extra'] and '不推薦個股' in w.context['extra']


def test_markdown_sections(real):
    md = ws.render_markdown({**real, 'narrative': '週評內容'})
    order = ['上週名單對帳', '族群本週漲跌', '下週看什麼', '本月名單累計', '持倉動態', '週評']
    assert [md.index(f'## {x}') for x in order] == sorted(md.index(f'## {x}') for x in order)
    assert real['headline'] in md and '| 3653 健策 | AI 散熱 | +14.94% | +10.53 |' in md


def test_run_writes_same_data_everywhere(tmp_path, monkeypatch):
    """weekly.json 與 docs/weekly.json 內容相同，數字不會各算各的。"""
    base = tmp_path / 'daily_reports'
    for r in (_rep('20261211', {'1': 100.0}, qualified=['1']), _rep('20261218', {'1': 105.0}, 103.0)):
        (base / r['date']).mkdir(parents=True)
        (base / r['date'] / 'summary.json').write_text(json.dumps(r), encoding='utf-8')
    monkeypatch.setattr(ws, 'ROOT', tmp_path)
    monkeypatch.setattr(ws, 'make_writer', lambda: _Writer())
    (tmp_path / 'docs').mkdir()
    ws.run_weekly_summary(datetime(2026, 12, 18), upload_notion=False)
    a = json.loads((base / 'weekly_20261218' / 'weekly.json').read_text(encoding='utf-8'))
    b = json.loads((tmp_path / 'docs' / 'weekly.json').read_text(encoding='utf-8'))
    assert a == b and a['narrative'] == '反彈集中在少數族群。'
    assert (base / 'weekly_20261218' / 'weekly.md').exists()


def test_notion_blocks(real, monkeypatch):
    """Notion 上傳失敗只印一行訊息，故在此確認版面組得出來且含關鍵數字。"""
    import notion_upload
    from types import SimpleNamespace as NS
    sent = {}
    client = NS(pages=NS(create=lambda **kw: sent.update(kw) or {'id': 'p1'}),
                blocks=NS(children=NS(append=lambda *a, **kw: None)))
    monkeypatch.setattr(notion_upload, 'get_notion_client', lambda: client)
    assert notion_upload.upload_weekly_report({**real, 'narrative': '週評內容'}) == 'p1'
    text = json.dumps(sent['children'], ensure_ascii=False)
    assert len(sent['children']) <= 100
    for part in (real['headline'], '+13.47%', '3653 健策', '持倉動態', '週評內容'):
        assert part in text
