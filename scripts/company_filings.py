"""
公司公告文件：法說會簡報與股東會年報（免認證，產銷組合與基本面功課共用）。

來源：
  法說會簡報  公開資訊觀測站 ajax_t100sb07_1，只給最近一場
  年報        證交所電子資料查詢 t57sb01（上市櫃皆有），文件代碼 F04／F11
年報站會限流，連續查詢要間隔數秒；被擋時回傳的頁面一律當錯誤拋出，不可當成「查無資料」。
"""
import io
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import date

from pypdf import PdfReader, PdfWriter

MOPS = 'https://mopsov.twse.com.tw'
DOC = 'https://doc.twse.com.tw/server-java/t57sb01'
SECTION_PAGES = 12   # 年報「業務內容」自營業比重起取幾頁（後續是產業概況、競爭、客戶）
_WAIT = 4            # 年報站兩次查詢、以及失敗重試的間隔秒數


def _http(url: str, data: dict | None = None) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers={'User-Agent': 'Mozilla/5.0'})
    for last in (False, True):   # 官方站偶發 502 或斷線，隔幾秒再試一次
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except OSError:
            if last:
                raise
            time.sleep(_WAIT)


def _doc(kind: str, file: str, ymd: str, url: str) -> dict:
    return {'type': kind, 'file': file, 'date': f'{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}', 'url': url}


def find_conference(sid: str) -> dict | None:
    """最近一場法說會的中文簡報；公司沒辦過或沒附檔回傳 None。"""
    html = _http(f'{MOPS}/mops/web/ajax_t100sb07_1', {
        'encodeURIComponent': 1, 'step': 1, 'firstin': 1, 'off': 1,
        'queryName': 'co_id', 'inpuType': 'co_id', 'TYPEK': 'all', 'co_id': sid,
    }).decode('utf-8', 'ignore')
    m = re.search(rf'/nas/STR/({sid}(\d{{8}})M\d+\.pdf)', html)
    if m:
        return _doc('investor_conference', m[1], m[2], MOPS + m[0])
    if '查無資料' in html or '公司代號' in html:
        return None
    raise RuntimeError('公開資訊觀測站回應異常（可能被限流）')


def find_annual_report(sid: str, roc_year: int | None = None) -> dict | None:
    """最近一份股東會年報（中文版）；當年度尚未上傳則查前一年度。"""
    roc_year = roc_year or date.today().year - 1911
    for year in (roc_year, roc_year - 1):
        url = f'{DOC}?step=1&colorchg=1&co_id={sid}&year={year}&seamon=&mtype=F'
        html = _http(url).decode('big5', 'ignore')
        found = re.findall(rf'\d{{4}}_{sid}_(\d{{8}})(F04|F11)\.pdf', html)
        if found:
            ymd, code = max(found)
            file = re.search(rf'\d{{4}}_{sid}_{ymd}{code}\.pdf', html)[0]
            return _doc('annual_report', file, ymd, url)
        if '電子資料查詢' not in html:
            raise RuntimeError('年報查詢站回應異常（可能被限流）')
        time.sleep(_WAIT)
    return None


def download(doc: dict) -> bytes:
    """下載 PDF 原檔。年報須先換取有時效的下載連結。"""
    url = doc['url']
    if doc['type'] == 'annual_report':
        time.sleep(_WAIT)
        sid = doc['file'].split('_')[1]
        page = _http(DOC, {'step': 9, 'kind': 'F', 'co_id': sid, 'filename': doc['file']}).decode('big5', 'ignore')
        m = re.search(r'/pdf/[^\'" >]+', page)
        if not m:
            raise RuntimeError(f'年報 {doc["file"]} 取不到下載連結（可能被限流）')
        url = urllib.parse.urljoin(DOC, m[0])
    pdf = _http(url)
    if not pdf.startswith(b'%PDF'):
        raise RuntimeError(f'{doc["file"]} 下載到的不是 PDF')
    return pdf


def page_texts(pdf: bytes) -> Iterator[str]:
    """逐頁文字層；圖片型頁面為空字串。"""
    for page in PdfReader(io.BytesIO(pdf)).pages:
        yield page.extract_text() or ''


def slice_pages(pdf: bytes, pages: list[int]) -> bytes:
    """取出指定頁（從 1 起算）成為新的 PDF。"""
    reader, writer = PdfReader(io.BytesIO(pdf)), PdfWriter()
    for n in pages:
        writer.add_page(reader.pages[n - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def business_section(pdf: bytes) -> bytes | None:
    """年報「業務內容」一節：自首個出現營業比重數字的頁面起；抽不到文字回傳 None。"""
    texts = list(page_texts(pdf))
    for n, text in enumerate(texts, 1):
        squeezed = re.sub(r'\s+', '', text)
        if re.search('營業比重|營收比重', squeezed) and re.search('[%％]', squeezed):
            return slice_pages(pdf, list(range(n, min(n + SECTION_PAGES, len(texts) + 1))))
    return None
