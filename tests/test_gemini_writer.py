"""gemini_writer 呼叫層的錯誤處理（以 monkeypatch 取代 urlopen，不打網路）。"""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gemini_writer as gw  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok(payload):
    return lambda req, timeout=None: _Resp(json.dumps(payload).encode())


def test_gemini_joins_all_text_parts(monkeypatch):
    payload = {'candidates': [{'content': {'parts': [
        {'text': '{"a": '}, {'text': 'thinking', 'thought': True}, {'text': '1}'}]}}]}
    monkeypatch.setattr(gw.urllib.request, 'urlopen', _ok(payload))
    assert gw.call_gemini('p', keys=['k']) == '{"a": 1}'


def test_gemini_blocked_response_is_runtime_error(monkeypatch):
    monkeypatch.setattr(gw.urllib.request, 'urlopen', _ok({'promptFeedback': {}}))
    with pytest.raises(RuntimeError):
        gw.call_gemini('p', keys=['k'])


def test_groq_connection_error_normalized(monkeypatch):
    def boom(req, timeout=None):
        raise urllib.error.URLError('timed out')
    monkeypatch.setattr(gw.urllib.request, 'urlopen', boom)
    with pytest.raises(RuntimeError, match='Groq 連線失敗'):
        gw.call_groq('p', keys=['k'])


def test_call_llm_wraps_both_failures(monkeypatch):
    # Gemini 與 Groq 都斷線時，呼叫端要拿到 RuntimeError（含兩邊原因），不是 URLError
    def boom(req, timeout=None):
        raise urllib.error.URLError('down')
    monkeypatch.setattr(gw.urllib.request, 'urlopen', boom)
    monkeypatch.setenv('GROQ_API_KEY', 'g')
    with pytest.raises(RuntimeError, match='皆失敗'):
        gw.call_llm('p', gemini_keys=['k'])


@pytest.mark.parametrize('code, body', [
    (400, '{"error": {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}}'),
    (401, '{}'),
    (403, '{}'),
])
def test_gemini_revoked_key_tries_next_key(monkeypatch, code, body):
    # 第一把 key 被撤銷時要換第二把，不是直接失敗
    payload = {'candidates': [{'content': {'parts': [{'text': 'ok'}]}}]}

    def urlopen(req, timeout=None):
        if 'key=bad' in req.full_url:
            raise urllib.error.HTTPError(req.full_url, code, 'x', {}, io.BytesIO(body.encode()))
        return _Resp(json.dumps(payload).encode())
    monkeypatch.setattr(gw.urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(gw.time, 'sleep', lambda s: None)
    assert gw.call_gemini('p', keys=['bad', 'good']) == 'ok'


# ── 附件（公司文件）任務 ─────────────────────────────────────────────────────

def test_pdf_is_sent_before_prompt(monkeypatch):
    sent = {}

    def urlopen(req, timeout=None):
        sent.update(json.loads(req.data))
        return _ok({'candidates': [{'content': {'parts': [{'text': 'ok'}]}}]})(req)
    monkeypatch.setattr(gw.urllib.request, 'urlopen', urlopen)
    assert gw.call_gemini('問題', pdfs=[b'%PDF'], keys=['k']) == 'ok'
    parts = sent['contents'][0]['parts']
    assert parts[0]['inline_data'] == {'mime_type': 'application/pdf', 'data': 'JVBERg=='}
    assert parts[1] == {'text': '問題'}


@pytest.mark.parametrize('task', sorted(gw.DOCUMENT_TASKS))
def test_document_task_without_pdf_is_refused(monkeypatch, task):
    """沒有附件就不可作答，否則模型會憑記憶編出看似合理的數字。"""
    monkeypatch.setenv('GEMINI_API_KEY', 'k')
    monkeypatch.setattr(gw, 'call_llm', lambda *a, **k: pytest.fail('不該送出'))
    with pytest.raises(ValueError):
        gw.GeminiWriter().generate(task, {'data': 'x'})


def test_document_request_never_falls_back_to_groq(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY', 'g')

    def fail(*a, **k):
        raise RuntimeError('429')
    monkeypatch.setattr(gw, 'call_gemini', fail)
    monkeypatch.setattr(gw, 'call_groq', lambda *a, **k: pytest.fail('不該退回 Groq'))
    with pytest.raises(RuntimeError):
        gw.call_llm('問題', pdfs=[b'%PDF'])
