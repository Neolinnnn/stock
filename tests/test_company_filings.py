"""公司公告文件：清單解析、頁面擷取（合成 PDF，不連網）。"""
import io
import urllib.error

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, StreamObject

import company_filings as cf


_real_http = cf._http      # conftest 會把 _http 換成禁止連網的版本


@pytest.mark.parametrize('failures, ok', [(1, True), (2, False)])
def test_http_retries_once(monkeypatch, failures, ok):
    calls = []

    def urlopen(req, timeout=None):
        calls.append(req)
        if len(calls) <= failures:
            raise urllib.error.HTTPError(req.full_url, 502, 'Bad Gateway', {}, None)
        return io.BytesIO(b'ok')
    monkeypatch.setattr(cf.urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(cf.time, 'sleep', lambda s: None)
    if ok:
        assert _real_http('https://x/') == b'ok'
    else:
        with pytest.raises(OSError):
            _real_http('https://x/')
    assert len(calls) == 2


def _pdf(n):
    w = PdfWriter()
    for i in range(n):
        w.add_blank_page(width=100 + i, height=100)   # 以寬度辨認是哪一頁
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# ── 法說會簡報 ────────────────────────────────────────────────────────────────

def test_find_conference_returns_chinese_deck(monkeypatch):
    html = ('公司代號：8086 <a href="/nas/STR/808620261130E001.pdf">en</a>'
            '<a href="/nas/STR/808620261130M001.pdf">zh</a>')
    monkeypatch.setattr(cf, '_http', lambda url, data=None: html.encode())
    assert cf.find_conference('8086') == {
        'type': 'investor_conference', 'file': '808620261130M001.pdf', 'date': '2026-11-30',
        'url': 'https://mopsov.twse.com.tw/nas/STR/808620261130M001.pdf',
    }


@pytest.mark.parametrize('html', ['公開資訊觀測站 查無資料', '公司代號：8086 沒有附檔'])
def test_find_conference_none_when_company_has_no_deck(monkeypatch, html):
    monkeypatch.setattr(cf, '_http', lambda url, data=None: html.encode())
    assert cf.find_conference('8086') is None


def test_find_conference_blocked_page_is_an_error(monkeypatch):
    """被限流時的頁面不可當成「公司沒有簡報」，否則會記成已查過而 30 天不再試。"""
    monkeypatch.setattr(cf, '_http', lambda url, data=None: '查詢過於頻繁'.encode())
    with pytest.raises(RuntimeError):
        cf.find_conference('8086')


# ── 年報 ──────────────────────────────────────────────────────────────────────

def test_find_annual_report_falls_back_to_previous_year(monkeypatch):
    """年初當年度股東會文件尚未上傳，改查前一年度。"""
    asked = []

    def http(url, data=None):
        asked.append(url)
        if 'year=116' in url:
            return '電子資料查詢作業 查無所需資料'.encode('big5')
        return ('電子資料查詢作業 2026_3044_20260526F01.pdf 2025_3044_20260526F04.pdf '
                '2025_3044_20260526FE4.pdf').encode('big5')
    monkeypatch.setattr(cf, '_http', http)
    monkeypatch.setattr(cf.time, 'sleep', lambda s: None)
    doc = cf.find_annual_report('3044', roc_year=116)
    assert (doc['type'], doc['file'], doc['date']) == ('annual_report', '2025_3044_20260526F04.pdf', '2026-05-26')
    assert len(asked) == 2


def test_find_annual_report_blocked_page_is_an_error(monkeypatch):
    monkeypatch.setattr(cf, '_http', lambda url, data=None: b'<html></html>')
    with pytest.raises(RuntimeError):
        cf.find_annual_report('3044', roc_year=115)


def test_download_rejects_non_pdf(monkeypatch):
    monkeypatch.setattr(cf, '_http', lambda url, data=None: b'<html>busy</html>')
    with pytest.raises(RuntimeError):
        cf.download({'type': 'investor_conference', 'file': 'x.pdf', 'url': 'https://x/x.pdf'})


# ── 頁面處理 ──────────────────────────────────────────────────────────────────

def test_slice_pages_keeps_requested_order():
    out = PdfReader(io.BytesIO(cf.slice_pages(_pdf(5), [4, 2])))
    assert [int(p.mediabox.width) for p in out.pages] == [103, 101]


def test_business_section_starts_at_first_ratio_page(monkeypatch):
    texts = ['目錄 營業比重', '', '所營業務 營 業 比 重 印刷電路板 99.63%'] + [''] * 30
    monkeypatch.setattr(cf, 'page_texts', lambda pdf: iter(texts))
    out = PdfReader(io.BytesIO(cf.business_section(_pdf(33))))
    assert int(out.pages[0].mediabox.width) == 102          # 第 3 頁；目錄頁沒有百分比不算
    assert len(out.pages) == cf.SECTION_PAGES


def test_business_section_none_when_text_not_extractable(monkeypatch):
    monkeypatch.setattr(cf, 'page_texts', lambda pdf: iter(['', '']))
    assert cf.business_section(_pdf(2)) is None


# ── 大小上限 ──────────────────────────────────────────────────────────────────

def _heavy_pdf(sizes):
    """每頁塞入指定大小的內容，模擬圖片很大的簡報。"""
    w = PdfWriter()
    for i, n in enumerate(sizes):
        page = w.add_blank_page(width=100 + i, height=100)
        stream = StreamObject()
        stream.set_data(bytes([65 + i]) * n)
        page[NameObject('/Contents')] = w._add_object(stream)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _download(monkeypatch, pdf):
    monkeypatch.setattr(cf, '_http', lambda url, data=None: pdf)
    return cf.download({'type': 'investor_conference', 'file': 'big.pdf', 'url': 'https://x/big.pdf'})


def test_limit_keeps_two_documents_within_gemini_request():
    """功課一次送兩份：base64 後單份不超過 50 MB、合計不超過 100 MB。"""
    assert cf.MAX_BYTES * 4 / 3 < 50e6 and cf.MAX_BYTES * 4 / 3 * 2 < 100e6


def test_oversized_deck_keeps_leading_pages_and_says_so(monkeypatch, capsys):
    monkeypatch.setattr(cf, 'MAX_BYTES', 50_000)
    out = _download(monkeypatch, _heavy_pdf([10_000] * 8))
    pages = PdfReader(io.BytesIO(out)).pages
    assert len(out) <= 50_000
    assert [int(p.mediabox.width) for p in pages] == [100, 101, 102, 103]    # 從第 1 頁起連續，頁碼不變
    assert 'big.pdf' in capsys.readouterr().out


def test_deck_within_limit_is_untouched(monkeypatch, capsys):
    pdf = _pdf(3)
    assert _download(monkeypatch, pdf) is pdf
    assert capsys.readouterr().out == ''


def test_single_page_over_limit_is_an_error(monkeypatch):
    monkeypatch.setattr(cf, 'MAX_BYTES', 5_000)
    with pytest.raises(RuntimeError, match='big.pdf'):
        _download(monkeypatch, _heavy_pdf([10_000, 10]))


def test_business_section_is_limited_too(monkeypatch):
    monkeypatch.setattr(cf, 'MAX_BYTES', 50_000)
    monkeypatch.setattr(cf, 'page_texts', lambda pdf: iter(['營業比重 100%'] + [''] * 7))
    assert len(cf.business_section(_heavy_pdf([10_000] * 8))) <= 50_000
