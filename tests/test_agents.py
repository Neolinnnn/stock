"""多代理分析：外電抓取失敗要說失敗、部位比例不可寫成單檔建議、標明主站當日狀態。"""
import datetime
import io
import json
import time
import urllib.request

import pytest

from agents import gemini_text, news, pipeline
from agents.build_preview import ROOT, _render
from macro import macro_events


NOW = int(time.time())
FEED = [
    {'newsId': 11, 'title': 'DDR5現貨價跌破合約價', 'summary': '現貨價&#10;走弱', 'publishAt': NOW - 60},
    {'newsId': 12, 'title': '鉅亨速報 - Factset 最新調查：耐吉(NKE-US)', 'publishAt': NOW - 90},
    {'newsId': 13, 'title': '美晶片出口管制擬擴大', 'publishAt': NOW - 120},
    {'newsId': 14, 'title': '上週舊聞', 'publishAt': NOW - 8 * 86400},
]


def _feed(monkeypatch, feed=FEED):
    """鉅亨國際新聞的假回應；feed 為例外時模擬連線失敗。"""
    def fake_urlopen(req, timeout=None):
        assert '/newslist/category/wd_stock' in req.full_url
        if isinstance(feed, Exception):
            raise feed
        return io.BytesIO(json.dumps({'items': {'data': feed}}).encode())
    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)


def _llm(monkeypatch, reply):
    def fake(prompt, **kw):
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)
    monkeypatch.setattr(macro_events, 'call_llm', fake)


def _pick(**kw):
    return {'id': 1, 'impact': 'bearish', 'severity': 4, 'sectors': ['記憶體'], 'rationale': '漲價動能轉弱', **kw}


def test_events_take_title_and_link_from_the_feed(monkeypatch):
    """模型只負責挑選與判讀；標題、時間、連結一律取自鉅亨，不採用模型寫的。"""
    _feed(monkeypatch)
    _llm(monkeypatch, {'events': [_pick(headline='模型編的標題', url='https://evil.example')]})
    (ev,) = macro_events.fetch_global_sentiment(['記憶體', 'PCB'])['events']
    assert ev['headline'] == 'DDR5現貨價跌破合約價'
    assert ev['link'] == 'https://news.cnyes.com/news/id/11'
    assert (ev['impact'], ev['severity'], ev['sectors']) == ('bearish', 4, ['記憶體'])
    assert ev['rationale'] == '漲價動能轉弱'


def test_bad_picks_are_dropped_or_normalised(monkeypatch):
    """不存在的編號、重複、非物件都略過；未知族群濾掉，方向與強度異常時收斂。"""
    _feed(monkeypatch)
    _llm(monkeypatch, {'events': [
        _pick(id=99), 'x', _pick(id='2', sectors=['不存在的族群', 'PCB'], impact='崩盤', severity=99),
        _pick(id=2), _pick(sectors=None, severity='高')]})
    evs = macro_events.fetch_global_sentiment(['記憶體', 'PCB'])['events']
    assert [e['headline'] for e in evs] == ['美晶片出口管制擬擴大', 'DDR5現貨價跌破合約價']
    assert (evs[0]['impact'], evs[0]['severity'], evs[0]['sectors']) == ('neutral', 5, ['PCB'])
    assert (evs[1]['severity'], evs[1]['sectors']) == (1, [])


def test_an_event_lists_at_most_four_sectors_in_the_model_order(monkeypatch):
    _feed(monkeypatch)
    _llm(monkeypatch, {'events': [_pick(sectors=['戊', '丁', '丙', '乙', '甲'])]})
    (ev,) = macro_events.fetch_global_sentiment(['甲', '乙', '丙', '丁', '戊'])['events']
    assert ev['sectors'] == ['戊', '丁', '丙', '乙']


@pytest.mark.parametrize('reply', [RuntimeError('Gemini 與 Groq 皆失敗'), ValueError('GEMINI_API_KEY 未設定'),
                                   'null', '[]', '不是 JSON', {'events': []}, {'events': None}, {'events': 5},
                                   {'events': [_pick(sectors=3)]}, {'events': [_pick(impact=['bearish'])]}])
def test_headlines_survive_when_the_model_fails(monkeypatch, reply):
    """判讀失敗仍列出鉅亨標題並標示未判讀（impact 為 None），不留白。"""
    _feed(monkeypatch)
    _llm(monkeypatch, reply)
    evs = macro_events.fetch_global_sentiment(['記憶體'])['events']
    assert [e['headline'] for e in evs] == ['DDR5現貨價跌破合約價', '美晶片出口管制擬擴大']  # 速報與舊聞不列
    assert {e['impact'] for e in evs} == {None}


@pytest.mark.parametrize('feed', [OSError('timed out'), []])
def test_feed_failure_is_reported(monkeypatch, feed):
    """連線失敗或一則都沒有（端點變更）都算抓取失敗，不可當成今日無外電。"""
    _feed(monkeypatch, feed)
    _llm(monkeypatch, {'events': [_pick()]})
    assert macro_events.fetch_global_sentiment(['記憶體'])['error']


def _run(monkeypatch, tmp_path, events):
    stock = {'id': '2330', 'name': '台積電', 'close': 100.0, 'signal': 'HOLD'}
    (tmp_path / '20261222').mkdir()
    (tmp_path / '20261222' / 'summary.json').write_text(json.dumps({
        'sectors': {'半導體': {'stocks': [stock]}}, 'qualified': [],
        'positions': {'taiex_bull': False}}), encoding='utf-8')
    monkeypatch.setattr(pipeline, 'REPORTS', tmp_path)
    monkeypatch.setattr(pipeline, '_load_regime', lambda use_macro, sectors, date: {
        'regime_score': 0.0, 'regime': 'neutral', 'suggestion': {'exposure_pct': 50}, '_events': events})
    return pipeline.run('20261222', use_gemini=False, use_macro=True)


def test_fetch_failure_differs_from_no_news(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {'error': "API key 'api_key:SECRET' suspended"})
    assert out['events_failed'] is True
    assert 'SECRET' not in json.dumps(out)        # 公開頁面不可帶出原始錯誤內容


def test_no_news_is_not_a_failure_and_main_site_state_is_shown(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {'events': []})
    assert out['events_failed'] is False
    assert out['main_site'] == {'taiex_bull': False, 'action_list': []}


def test_summary_does_not_quote_overall_exposure_as_position_size(monkeypatch, tmp_path):
    """50% 是整體資金的曝險上限，不是單檔部位。"""
    st = _run(monkeypatch, tmp_path, {'events': []})['sectors'][0]['stocks'][0]
    assert '50%' not in st['summary_text']
    assert 'exposure_pct' not in gemini_text._compact(st)


def _report(root, date, stocks, **extra):
    (root / date).mkdir()
    (root / date / 'summary.json').write_text(json.dumps(
        {'sectors': {'記憶體': {'stocks': stocks}}, **extra}), encoding='utf-8')


def _run_with_macro(monkeypatch, tmp_path, date):
    from macro import market_regime
    _report(tmp_path, date, [{'id': '2344', 'name': '華邦電', 'price': 100.0}])
    monkeypatch.setattr(pipeline, 'REPORTS', tmp_path)
    monkeypatch.setattr(market_regime, 'run', lambda: {'risk_score': 40.0})
    monkeypatch.setattr(macro_events, 'fetch_twse_material_news', lambda: [])
    _feed(monkeypatch)
    _llm(monkeypatch, {'events': [_pick(severity=5)]})
    return pipeline.run(date, use_gemini=False, use_macro=True)


def _taipei_date(days_ago=0):
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return (datetime.datetime.now(tz) - datetime.timedelta(days=days_ago)).strftime('%Y%m%d')


def test_news_events_do_not_move_the_market_score(monkeypatch, tmp_path):
    """外電先只顯示：有重大利空時，大盤分數仍只由國際指標決定（0.7 × 40）。"""
    out = _run_with_macro(monkeypatch, tmp_path, _taipei_date())
    assert out['regime']['regime_score'] == 28.0
    assert out['events'][0]['sectors'] == ['記憶體']      # 族群名單取自當日報告


def test_past_reports_do_not_show_later_news(monkeypatch, tmp_path):
    """以舊日期重跑時，報告日之後的新聞不可出現（前視偏差）；沒有當時的新聞就標為未取得。"""
    out = _run_with_macro(monkeypatch, tmp_path, _taipei_date(days_ago=3))
    assert out['events'] == [] and out['events_failed'] is True


def test_changes_compare_with_the_previous_report(monkeypatch, tmp_path):
    """族群漲跌＝成員等權平均；單檔超過漲跌幅上限（除權、分割）與新加入者不計。"""
    ids = ['1', '2', '3', '4']
    _report(tmp_path, '20261218', [{'id': i, 'name': i, 'price': 1.0} for i in ids])
    _report(tmp_path, '20261221', [{'id': i, 'name': i, 'price': 100.0} for i in ids[:3]])
    _report(tmp_path, '20261222', [{'id': i, 'name': i, 'price': p} for i, p in zip(ids, [98.0, 104.0, 25.0, 50.0])],
            market={'加權指數': 37271.13, '漲跌幅': -3.61, '櫃買指數': 289.94, '櫃買漲跌幅': -4.63},
            positions={'taiex_bull': False, 'taiex_ma60': 42811.4},
            qualified=[{'id': '6415', 'name': '矽力-KY'}])
    monkeypatch.setattr(pipeline, 'REPORTS', tmp_path)
    out = pipeline.run('20261222', use_gemini=False, use_macro=False)
    (sec,) = out['sectors']
    assert {s['id']: s['chg'] for s in sec['stocks']} == {'1': -2.0, '2': 4.0, '3': None, '4': None}
    assert sec['chg'] == 1.0
    assert out['market'] == {'taiex': 37271.13, 'taiex_chg': -3.61, 'otc': 289.94, 'otc_chg': -4.63, 'ma60': 42811.4}
    assert out['main_site']['action_list'] == ['矽力-KY']


def test_first_report_has_no_changes(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {'events': []})
    assert out['sectors'][0]['chg'] is None


def test_stock_news_hides_price_alerts_and_labels_filings():
    stock = {'name': '華星光', 'news': [
        {'date': '2026-12-22', 'title': '盤中速報 - 華星光(4979)股價拉至漲停', 'url': 'https://x/1'},
        {'date': '2026-12-22', 'title': '華星光:公告本公司董事會決議', 'url': 'https://x/2'},
        {'date': '2026-12-21', 'title': '營收速報 - 華星光(4979)11月營收', 'url': 'https://x/3'}]}
    out = news.prepare_news(stock, '20261222')
    assert [(n['title'][:4], n['filing']) for n in out] == [('華星光:', True), ('營收速報', False)]
    assert len(stock['news']) == 3          # 只影響顯示，評分用的原始清單不動


def test_dated_pages_read_dates_newer_than_themselves():
    """每日頁內嵌的日期只到當天，必須另讀 dates.json 才能往後一日。"""
    page = _render({'date': '20261223'}, './charts/20261223.json', ['20261223'], back_link=True)
    assert "fetch('./dates.json'" in page
    stale = [p.name for p in (ROOT / 'docs/agents').glob('2*.html')
             if "fetch('./dates.json'" not in p.read_text(encoding='utf-8')]
    assert stale == []
