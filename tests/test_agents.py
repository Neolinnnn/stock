"""多代理分析：外電抓取失敗要說失敗、部位比例不可寫成單檔建議、標明主站當日狀態。"""
import json

import pytest

from agents import gemini_text, news, pipeline
from macro import macro_events


def test_sentiment_uses_shared_gemini_client(monkeypatch):
    """走 gemini_writer 的共用出口（多 Key 輪替、503 重試），並啟用即時搜尋。"""
    seen = {}

    def fake(prompt, **kw):
        seen.update(kw)
        return '```json\n{"events": [], "overall_bias": "neutral"}\n```'
    monkeypatch.setattr(macro_events, 'call_gemini', fake)
    assert macro_events.fetch_global_sentiment() == {'events': [], 'overall_bias': 'neutral'}
    assert seen['use_grounding'] is True


@pytest.mark.parametrize('err', [RuntimeError('Gemini API 錯誤 503'), ValueError('GEMINI_API_KEY 未設定')])
def test_sentiment_failure_is_reported(monkeypatch, err):
    def boom(prompt, **kw):
        raise err
    monkeypatch.setattr(macro_events, 'call_gemini', boom)
    assert str(err) in macro_events.fetch_global_sentiment()['error']


@pytest.mark.parametrize('reply', ['null', '[]', '"查無資料"'])
def test_sentiment_non_object_reply_is_a_failure(monkeypatch, reply):
    """合法 JSON 但不是物件：視為抓取失敗，不可讓後續流程拋例外而中斷。"""
    monkeypatch.setattr(macro_events, 'call_gemini', lambda prompt, **kw: reply)
    assert 'error' in macro_events.fetch_global_sentiment()


def _run(monkeypatch, tmp_path, events):
    stock = {'id': '2330', 'name': '台積電', 'close': 100.0, 'signal': 'HOLD'}
    (tmp_path / '20261222').mkdir()
    (tmp_path / '20261222' / 'summary.json').write_text(json.dumps({
        'sectors': {'半導體': {'stocks': [stock]}}, 'qualified': [],
        'positions': {'taiex_bull': False}}), encoding='utf-8')
    monkeypatch.setattr(pipeline, 'REPORTS', tmp_path)
    monkeypatch.setattr(pipeline, '_load_regime', lambda use_macro: {
        'regime_score': 0.0, 'regime': 'neutral', 'suggestion': {'exposure_pct': 50}, '_events': events})
    return pipeline.run('20261222', use_gemini=False, use_macro=True)


def test_fetch_failure_differs_from_no_news(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {'error': "API key 'api_key:SECRET' suspended"})
    assert out['events_failed'] is True
    assert 'SECRET' not in json.dumps(out)        # 公開頁面不可帶出原始錯誤內容


def test_no_news_is_not_a_failure_and_main_site_state_is_shown(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {'events': []})
    assert out['events_failed'] is False
    assert out['main_site'] == {'taiex_bull': False, 'action_list': 0}


def test_summary_does_not_quote_overall_exposure_as_position_size(monkeypatch, tmp_path):
    """50% 是整體資金的曝險上限，不是單檔部位。"""
    st = _run(monkeypatch, tmp_path, {'events': []})['sectors'][0]['stocks'][0]
    assert '50%' not in st['summary_text']
    assert 'exposure_pct' not in gemini_text._compact(st)
