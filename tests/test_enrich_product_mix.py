"""產銷組合：公司文件讀取、兩次核對與更新規則測試（不連網、不呼叫 Gemini）。"""
import json
from datetime import date, timedelta

import pytest

import enrich_product_mix as epm

TODAY = date.today().isoformat()
OLD = (date.today() - timedelta(days=epm.REFRESH_DAYS + 1)).isoformat()


# ── 數字解析與原文比對 ────────────────────────────────────────────────────────

@pytest.mark.parametrize('text, expected', [
    ('74.7%', (74.7, 74.7)), ('25-30%', (25, 30)), ('25～30％', (25, 30)), ('~90%', (90, 90)),
    (43, (43, 43)), ('近六成', None), (None, None), ('130%', None),
    ('NT$2.9tn', None),
])
def test_parse_share(text, expected):
    assert epm._parse_share(text) == expected


@pytest.mark.parametrize('text, found, missing', [
    ('Phone 74.7% WiFi 17.1 %', [74.7, 17.1], [74, 7.1]),
    ('3Q26 58% 32% 9%', [58, 32, 9], [26, 2658]),
    ('Cellular 25-30%', [25, 30], []),
    ('產品 2,154,593,058 98.5 其他 1.5 合計 100', [98.5, 1.5], [100]),   # 表頭才有 %，整數不採計
    ('自製品 100.00%', [100], []),
])
def test_page_numbers(text, found, missing):
    nums = epm._page_numbers(text)
    assert all(n in nums for n in found)
    assert not any(n in nums for n in missing)


# ── 佔比加總 ──────────────────────────────────────────────────────────────────

def _l(name, lo, hi=None):
    return {'name': name, 'min': lo, 'max': lo if hi is None else hi}


def test_total_accepts_rounding_and_ranges():
    lines = [_l('A', 58), _l('B', 32), _l('C', 9)]
    assert epm._complete(lines) == lines
    ranges = [_l('A', 35, 40), _l('B', 25, 30), _l('C', 15, 20), _l('D', 10, 15), _l('E', 3)]
    assert epm._complete(ranges) == ranges


def test_partial_disclosure_adds_undisclosed_remainder():
    """緯創只揭露 AI 占 80%：其餘由程式算出並標明未揭露，不讓模型拆分。"""
    assert epm._complete([_l('AI', 80)]) == [_l('AI', 80), _l('其他（未揭露明細）', 20)]


@pytest.mark.parametrize('lines', [
    [_l('A', 60), _l('B', 60)],          # 混到別張表
    [_l('A', 20)],                       # 揭露太少，看不出結構
    [_l('A', 20, 30), _l('B', 30, 35)],  # 區間無法反推剩餘
    [],
])
def test_bad_totals_rejected(lines):
    assert epm._complete(lines) is None


# ── 時效 ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('pm, stale', [
    (None, True),
    ({'source_type': 'news', 'updated_at': TODAY}, True),              # 舊制 AI 搜尋，未對過公司文件
    ({'source_type': 'news', 'updated_at': OLD, 'checked_at': TODAY}, False),
    ({'source_file': 'a.pdf', 'checked_at': TODAY}, False),
    ({'source_file': 'a.pdf', 'checked_at': OLD}, True),
    ({'source_file': 'a.pdf', 'checked_at': '壞掉'}, True),
])
def test_is_stale(pm, stale):
    assert epm._is_stale(pm) is stale


def test_stale_list_covers_missing_old_and_unverified(tmp_path, monkeypatch):
    monkeypatch.setattr(epm, 'FUND_DIR', tmp_path)
    for sid, pm in {'1111': None, '2222': {'source_type': 'news', 'updated_at': TODAY},
                    '3333': {'source_file': 'a.pdf', 'checked_at': TODAY}}.items():
        (tmp_path / f'{sid}.json').write_text(json.dumps({'name': sid, 'product_mix': pm}), encoding='utf-8')
    assert [s for s, _ in epm.get_sids_stale_pm()] == ['1111', '2222']


# ── enrich_one 全流程 ─────────────────────────────────────────────────────────

CONF = {'type': 'investor_conference', 'file': '999920261130M001.pdf', 'date': '2026-11-30', 'url': 'https://m/c.pdf'}
ANNUAL = {'type': 'annual_report', 'file': '2025_9999_20260526F04.pdf', 'date': '2026-05-26', 'url': 'https://d/list'}
PAGE = '2026Q3 手機 74.7% 去年 50% Wi-Fi 25.3% 年增 12%'


def _table(*lines, page=2, total=True, period='2026Q3'):
    return {'page': page, 'title': '產品組合', 'period': period, 'of_total_revenue': total,
            'lines': [{'name': n, 'name_zh': z, 'share': s, 'yoy': y} for n, z, s, y in lines]}


GOOD = _table(('Phone', '手機', '74.7%', '+12%'), ('Wi-Fi', 'Wi-Fi', '25.3%', '+99%'))


class _Writer:
    """第一次讀取回 first、第二次核對回 check。"""
    def __init__(self, first, check=None):
        self.first, self.check, self.calls = first, check, []

    def generate(self, task, context, pdfs):
        self.calls.append((task, context, pdfs))
        reply = self.first if task == 'product_mix' else self.check
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply, ensure_ascii=False)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """假的公司文件：conf／annual 可由測試改成 None，texts 為各頁文字。"""
    state = {'conf': CONF, 'annual': None, 'texts': ['封面', PAGE], 'downloads': []}
    monkeypatch.setattr(epm, 'FUND_DIR', tmp_path)
    cf = epm.company_filings
    monkeypatch.setattr(cf, 'find_conference', lambda sid: state['conf'])
    monkeypatch.setattr(cf, 'find_annual_report', lambda sid: state['annual'])
    monkeypatch.setattr(cf, 'download', lambda doc: state['downloads'].append(doc['file']) or b'PDF')
    monkeypatch.setattr(cf, 'business_section', lambda pdf: b'SECTION')
    monkeypatch.setattr(cf, 'page_texts', lambda pdf: iter(state['texts']))
    monkeypatch.setattr(cf, 'slice_pages', lambda pdf, pages: f'PAGES{pages}'.encode())

    def write(pm):
        (tmp_path / '9999.json').write_text(json.dumps({'name': '測試', 'product_mix': pm}), encoding='utf-8')
    state['write'] = write
    state['read'] = lambda: json.loads((tmp_path / '9999.json').read_text(encoding='utf-8')).get('product_mix')
    return state


def _reply(table, **extra):
    return {'product': table, 'region': None, 'customers': ['甲'], 'biz_model': '代工', 'moat': '技術',
            'summary': '主要做手機。', **extra}


def test_verified_mix_saved_with_source(env):
    writer = _Writer(_reply(GOOD), {'tables': [GOOD]})
    assert epm.enrich_one('9999', '測試', writer) is True
    pm = env['read']()
    assert [(l['name'], l['share_pct']) for l in pm['product_lines']] == [('手機（Phone）', 74.7), ('Wi-Fi', 25.3)]
    # 年增率：12% 印在頁上才採用；99% 查無原文，不顯示
    assert [(l['yoy_growth'], l['trend']) for l in pm['product_lines']] == [(12, 'up'), (None, 'flat')]
    assert pm['source_type'] == 'investor_conference'
    assert pm['source'] == '2026/11/30 公告的簡報第 2 頁'
    assert (pm['source_file'], pm['source_url'], pm['source_date']) == (CONF['file'], CONF['url'], CONF['date'])
    assert (pm['data_period'], pm['check'], pm['checked_at']) == ('2026Q3', 'text', TODAY)
    # 第二次只給那一頁，且不透露第一次的數字
    task, context, pdfs = writer.calls[1]
    assert task == 'product_mix_check' and pdfs == [b'PAGES[2]'] and '74.7' not in json.dumps(context)


def test_total_row_is_ignored(env):
    """年報表格的「合 計」列只在其中一次讀取出現時，不可誤判為不一致。"""
    again = _table(('Phone', '手機', '74.7%', None), ('Wi-Fi', 'Wi-Fi', '25.3%', None), ('合 計', '合計', '100%', None))
    assert epm.enrich_one('9999', '測試', _Writer(_reply(GOOD), {'tables': [again]})) is True
    assert len(env['read']()['product_lines']) == 2


def test_category_without_printed_number_is_skipped(env):
    """健策的通訊連接器在圖上太小沒印數字：略過該項，不讓整張表作廢。"""
    t = _table(('Phone', '手機', '74.7%', None), ('Wi-Fi', 'Wi-Fi', '25.3%', None), ('Tiny', '小', None, None))
    assert epm.enrich_one('9999', '測試', _Writer(_reply(t), {'tables': [GOOD]})) is True


def test_image_chart_with_leftover_text_label(env):
    """光寶科：圖表是圖片，只殘留其中一個百分比文字，不算與原文牴觸。"""
    env['texts'] = ['封面', 'Wi-Fi 8,138 25.3%']
    assert epm.enrich_one('9999', '測試', _Writer(_reply(GOOD), {'tables': [GOOD]})) is True
    assert env['read']()['check'] == 'image'


@pytest.mark.parametrize('raw, out', [
    ('3Q26', '2026Q3'), ('Q3_26', '2026Q3'), ('Q3,2026', '2026Q3'), ('1H26', '2026H1'), ('3Q2026', '2026Q3'), ('2026 Q3', '2026Q3'), ('114年度', '2025年度'),
    ('2026年第三季', '2026Q3'),
    ('1-3Q26', '2026前三季'), ('2026 Q1-Q3', '2026前三季'), ('2026~Q3', '2026前三季'), ('2026年前三季', '2026前三季'),
    ('2026前三季', '2026前三季'), (None, ''),
])
def test_period(raw, out):
    assert epm._period(raw) == out


def test_anonymous_customers_dropped(env):
    writer = _Writer(_reply(GOOD, customers=['A', 'AB 公司', '客戶辛', 'IBM', '日月光']), {'tables': [GOOD]})
    epm.enrich_one('9999', '測試', writer)
    assert env['read']()['customers'] == ['IBM', '日月光']


def test_ranges_are_kept_as_ranges(env):
    env['texts'] = ['封面', 'Cellular 25-30% Infra 70-75%']
    t = _table(('Cellular', '手機', '25-30%', None), ('Infra', '基礎建設', '70-75%', None))
    assert epm.enrich_one('9999', '測試', _Writer(_reply(t), {'tables': [t]})) is True
    line = env['read']()['product_lines'][0]
    assert line['share_pct'] is None and (line['share_min'], line['share_max']) == (25, 30)


def test_image_page_accepted_when_two_reads_agree(env):
    env['texts'] = ['封面', 'Page 2']          # 圖表是圖片，頁上沒有任何百分比文字
    assert epm.enrich_one('9999', '測試', _Writer(_reply(GOOD), {'tables': [GOOD]})) is True
    pm = env['read']()
    assert pm['check'] == 'image'
    assert all(l['yoy_growth'] is None for l in pm['product_lines'])


@pytest.mark.parametrize('second', [
    _table(('Phone', '手機', '25.3%', None), ('Wi-Fi', 'Wi-Fi', '74.7%', None)),   # 標籤對調
    _table(('Phone', '手機', '74.7%', None)),                                       # 少一項
    _table(('Phone', '手機', '74.7%', None), ('Wi-Fi', 'Wi-Fi', '25.3%', None), total=False),
])
def test_two_reads_disagree_keeps_old_value(env, second):
    old = {'product_lines': [{'name': 'A', 'share_pct': 100}], 'source_type': 'news', 'updated_at': '2026-10-01'}
    env['write'](old)
    assert epm.enrich_one('9999', '測試', _Writer(_reply(GOOD), {'tables': [second]})) is False
    assert env['read']() == {**old, 'checked_at': TODAY}


def test_same_name_with_confusable_letters_agrees():
    """光寶科的 AIoT 有時被讀成 AloT，數字相同就算一致；數字不同仍不算。"""
    a, b = [_l('Cloud/AIoT', 59), _l('IT/CE', 41)], [_l('Cloud/AloT', 59), _l('IT/CE', 41)]
    assert epm._agree(a, b)
    assert not epm._agree(a, [_l('Cloud/AloT', 41), _l('IT/CE', 59)])


def test_single_figure_agrees_when_label_is_longer():
    """緯創：「AI Revenue」與「1-3Q26 AI Revenue Contribution」是同一個 80%；多項的表仍須名稱相同。"""
    assert epm._agree([_l('AI Revenue', 80)], [_l('1-3Q26 AI Revenue Contribution', 80)])
    assert not epm._agree([_l('AI Revenue', 80)], [_l('AI Revenue', 78)])
    assert not epm._agree([_l('PCB', 21), _l('Advanced PCB', 28)], [_l('PCB', 28), _l('Advanced PCB', 21)])


def test_process_node_table_is_rejected(env):
    env['texts'] = ['封面', '3奈米以下 51% 16奈米以上 49%']
    t = _table(('3奈米以下', '3奈米以下', '51%', None), ('16奈米以上', '16奈米以上', '49%', None))
    assert epm.enrich_one('9999', '測試', _Writer(_reply(t), {'tables': [t]})) is False


def test_number_not_in_document_is_rejected(env):
    env['texts'] = ['封面', '手機 70% Wi-Fi 30%']
    writer = _Writer(_reply(GOOD), {'tables': [GOOD]})
    assert epm.enrich_one('9999', '測試', writer) is False
    # 原文對不上就不必核對，改請它換一張表；同樣不行就放棄
    assert [c[0] for c in writer.calls] == ['product_mix', 'product_mix']
    assert '第 2 頁的表不合用' in writer.calls[1][1]['extra']
    assert 'product_lines' not in env['read']()


def test_other_table_is_tried_after_rejection(env):
    """創意：第一次挑到只印金額、自行換算的表，換一張後讀到應用別。"""
    wrong = _table(('NRE', '委託設計', '16.6%', None), ('Turnkey', '晶圓', '83.4%', None))
    first = iter([_reply(wrong), _reply(GOOD)])

    class W(_Writer):
        def generate(self, task, context, pdfs):
            self.first = next(first) if task == 'product_mix' else None
            return super().generate(task, context, pdfs)
    assert epm.enrich_one('9999', '測試', W(None, {'tables': [GOOD]})) is True
    assert env['read']()['product_lines'][0]['share_pct'] == 74.7


def test_unprinted_number_variants_are_skipped():
    lines = [{'name': 'A', 'share': '79.4%'}] + [{'name': 'B', 'share': s} for s in ('nan', None, '-', '0%', 'NT$2.9tn')]
    assert [l['name'] for l in epm._parse_lines({'lines': lines})] == ['A']


def test_footnote_marks_removed_from_names():
    assert epm._output_line({'name': 'Others*', 'name_zh': '其他*', 'min': 3, 'max': 3})['name'] == '其他（Others）'
    assert epm._output_line({'name': '其他(註)', 'min': 3, 'max': 3})['name'] == '其他'


def test_human_verified_prospectus_is_never_overwritten(env):
    old = {'product_lines': [{'name': '汽車', 'share_pct': 100}], 'source_type': 'prospectus'}
    env['write'](old)
    assert epm.enrich_one('9999', '測試', _Writer(_reply(GOOD), {'tables': [GOOD]}), force=True) is False
    assert env['read']() == old
    assert epm.get_sids_stale_pm() == []


def test_share_of_one_segment_is_rejected(env):
    """分母不是公司總營收（例如只算記憶體事業）的表不採用。"""
    t = {**GOOD, 'of_total_revenue': False}
    assert epm.enrich_one('9999', '測試', _Writer(_reply(t), {'tables': [t]})) is False


def test_page_number_off_by_one_is_corrected(env):
    t = {**GOOD, 'page': 1}
    assert epm.enrich_one('9999', '測試', _Writer(_reply(t), {'tables': [t]})) is True
    assert env['read']()['source'].endswith('第 2 頁')


def test_region_dropped_when_not_verified_but_product_kept(env):
    region = _table(('歐洲', '歐洲', '66%', None), ('北美', '北美', '34%', None))
    writer = _Writer(_reply(GOOD, region=region), {'tables': [GOOD, region]})
    assert epm.enrich_one('9999', '測試', writer) is True
    assert env['read']()['regions'] == []


def test_description_with_percentage_is_dropped(env):
    """敘述文字沒有逐字核對，不可夾帶百分比。"""
    writer = _Writer(_reply(GOOD, summary='手機占 50%。', moat='良率高'), {'tables': [GOOD]})
    assert epm.enrich_one('9999', '測試', writer) is True
    pm = env['read']()
    assert pm['summary'] == '' and pm['moat'] == '良率高'


def test_annual_report_used_when_deck_has_no_mix(env):
    env['annual'] = ANNUAL
    first = iter([_reply(None), _reply(GOOD)])

    class W(_Writer):
        def generate(self, task, context, pdfs):
            self.first = next(first) if task == 'product_mix' else None
            return super().generate(task, context, pdfs)
    writer = W(None, {'tables': [GOOD]})
    assert epm.enrich_one('9999', '測試', writer) is True
    assert env['read']()['source_type'] == 'annual_report'
    assert env['downloads'] == [CONF['file'], ANNUAL['file']]


def test_annual_report_never_replaces_verified_deck(env):
    env['annual'] = ANNUAL
    env['write']({'product_lines': [], 'source_type': 'investor_conference', 'source_file': 'old.pdf', 'checked_at': OLD})
    assert epm.enrich_one('9999', '測試', _Writer(_reply(None))) is False
    assert env['downloads'] == [CONF['file']]
    assert env['read']()['source_file'] == 'old.pdf'


def test_same_file_is_not_read_again(env):
    env['write']({'product_lines': [], 'source_type': 'investor_conference', 'source_file': CONF['file'], 'checked_at': OLD})
    writer = _Writer(RuntimeError('不該呼叫'))
    assert epm.enrich_one('9999', '測試', writer) is False
    assert writer.calls == [] and env['downloads'] == []
    assert env['read']()['checked_at'] == TODAY


def test_no_document_marks_checked_and_keeps_old(env):
    env['conf'] = None
    env['write']({'product_lines': [1], 'source_type': 'news'})
    assert epm.enrich_one('9999', '測試', _Writer(None)) is False
    assert env['read']() == {'product_lines': [1], 'source_type': 'news', 'checked_at': TODAY}


def test_api_failure_raises_and_leaves_file_untouched(env):
    """額度用完或斷線要能被看見，也不可記成「已查過」。"""
    env['write']({'source_type': 'news'})
    with pytest.raises(RuntimeError):
        epm.enrich_one('9999', '測試', _Writer(RuntimeError('429')))
    assert env['read']() == {'source_type': 'news'}


@pytest.mark.parametrize('results, code', [
    ([RuntimeError('429'), RuntimeError('429')], 1),    # 全部失敗：讓掃描標紅，不再靜默三週
    ([RuntimeError('timeout'), True], 0),
    ([False, False], 0),
])
def test_run_reports_failure_only_when_all_failed(monkeypatch, results, code):
    it = iter(results)

    def fake(*a, **k):
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(epm, 'enrich_one', fake)
    assert epm.run([('1', 'a'), ('2', 'b')], writer=None, force=False) == code


def test_run_stops_after_three_failures_in_a_row(monkeypatch):
    tried = []

    def fake(sid, *a, **k):
        tried.append(sid)
        if sid != '1':
            raise RuntimeError('503')
        return True
    monkeypatch.setattr(epm, 'enrich_one', fake)
    assert epm.run([(s, s) for s in '123456'], writer=None, force=False) == 1
    assert tried == ['1', '2', '3', '4']


# ── 其他程式判斷「佔比是否完整」共用 ─────────────────────────────────────────

@pytest.mark.parametrize('lines, expected', [
    ([{'share_pct': 60}, {'share_pct': 40}], (100, 100)),
    ([{'share_pct': None, 'share_min': 25, 'share_max': 30}, {'share_pct': 70}], (95, 100)),
    ([{'share_pct': None}], None),
    ([], None),
])
def test_share_total(lines, expected):
    assert epm.share_total(lines) == expected
