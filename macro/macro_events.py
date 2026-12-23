"""
階段二：事件面情報蒐集

兩個來源：
  A. TWSE/MOPS 當日重大訊息（個股重訊、法說、財報）— 公開 API，免費
  B. 鉅亨國際新聞 — 公開 API，免費；由 Gemini 挑出影響台股的幾則並判讀方向
     原本用 Gemini 的 Google 搜尋，2026-12-03 起免費配額一律回 429，外電連續 15 個交易日空白。

設計分工：挑選與判讀交給 Gemini；本檔負責抓取、驗證模型輸出與結構化，
最終的數值評分留在 regime_score.py（Claude 邏輯）。

環境變數：GEMINI_API_KEY、_1、_2…（由 gemini_writer 輪替，失敗可退 Groq）
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gemini_writer import call_llm  # noqa: E402

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

GEMINI_MODEL = os.environ.get("MACRO_GEMINI_MODEL", "gemini-2.5-flash")


# ──────────────────────────────────────────────────────────────────────────
# A. TWSE/MOPS 當日重大訊息
# ──────────────────────────────────────────────────────────────────────────
def fetch_twse_material_news(limit: int = 30) -> list[dict[str, Any]]:
    """
    抓上市公司「當日重大訊息」。使用 MOPS ajax 端點（回傳 HTML 表格）。

    回傳精簡清單：[{date, code, name, subject}]。
    失敗時回傳 [] 並不中斷流程（事件面為輔助訊號）。
    """
    today = _dt.date.today()
    roc_year = today.year - 1911
    url = "https://mopsov.twse.com.tw/mops/web/ajax_t05st02"
    payload = urllib.parse.urlencode({
        "step": "0",
        "firstin": "1",
        "TYPEK": "sii",          # 上市
        "year": str(roc_year),
        "month": f"{today.month:02d}",
        "day": f"{today.day:02d}",
    }).encode()
    try:
        req = urllib.request.Request(url, data=payload, headers=_UA, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        return _parse_mops_table(html, limit=limit)
    except Exception as e:
        return [{"error": f"TWSE 重訊抓取失敗：{str(e)[:80]}"}]


def _parse_mops_table(html: str, limit: int) -> list[dict[str, Any]]:
    """以 BeautifulSoup 解析 MOPS 重訊表格；缺套件時退化為空清單。"""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return [{"error": "需要 beautifulsoup4 以解析 MOPS 表格"}]
    soup = BeautifulSoup(html, "html.parser")
    rows = soup.select("table tr")
    out: list[dict[str, Any]] = []
    for tr in rows:
        cells = [td.get_text(strip=True) for td in tr.find_all("td")]
        # MOPS 欄位：發言日期 / 公司代號 / 公司名稱 / 主旨 ...
        if len(cells) >= 4 and cells[1].isdigit():
            out.append({
                "date": cells[0],
                "code": cells[1],
                "name": cells[2],
                "subject": cells[3],
            })
        if len(out) >= limit:
            break
    return out


# ──────────────────────────────────────────────────────────────────────────
# B. 國際外電：鉅亨國際新聞 → Gemini 挑選並判讀
# ──────────────────────────────────────────────────────────────────────────
_CNYES_URL = "https://api.cnyes.com/media/api/v1/newslist/category/wd_stock?limit=30&page={page}"
_TPE = _dt.timezone(_dt.timedelta(hours=8))
_MAX_EVENTS = 7
_MAX_SECTORS = 4       # 單則外電最多列幾個族群
_IMPACTS = {"bullish", "bearish", "neutral"}

_JUDGE_PROMPT = """你是台股策略分析師。以下是最近的國際新聞，每行格式為「編號. 標題｜摘要」。
請挑出對台股影響最大的至多 {limit} 則，依影響程度由大到小排列。

規則：
- 只能從清單挑選，id 填清單上的編號。同一事件有多則時只挑資訊最完整的一則。
- 優先挑半導體與 AI 供應鏈、美國總經與 Fed、關稅與出口管制、地緣政治；與台股無關的個別外國公司消息不要挑。
- impact：對台股（有指定 sectors 時為對該族群）的影響方向，bullish、bearish 或 neutral。
- severity：1 到 5 的整數，5 最大。
- sectors：直接受影響的族群，只能從這份名單挑，由影響最大的排起，至多 {max_sectors} 個；影響整個市場就給空陣列：{sectors}
- rationale：40 字內繁體中文，用自己的話說明為什麼影響台股，不要照抄標題或摘要，不要加入清單沒有的數字。

只輸出 JSON：
{{"events": [{{"id": 1, "impact": "bearish", "severity": 4, "sectors": ["族群"], "rationale": "說明"}}]}}

新聞清單：
{news}
"""


def _fetch_world_news(date: str | None = None) -> list[dict[str, Any]]:
    """鉅亨國際新聞（新→舊）。平日取近 24 小時，週一取近 72 小時以涵蓋週末。

    date（YYYYMMDD）為報告日：只取當日結束前的新聞，避免前視偏差。端點只翻得到近幾天，
    日期太舊會得到空清單。
    """
    end = _dt.datetime.now(_TPE)
    if date:
        midnight = _dt.datetime.strptime(date, "%Y%m%d").replace(tzinfo=_TPE) + _dt.timedelta(days=1)
        end = min(end, midnight - _dt.timedelta(seconds=1))
    cutoff = end.timestamp() - (72 if end.weekday() == 0 else 24) * 3600
    found: dict[int, dict[str, Any]] = {}      # 翻頁期間有新稿會讓同一則重複出現，以 newsId 去重
    for page in range(1, 11):
        req = urllib.request.Request(_CNYES_URL.format(page=page), headers=_UA)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                items = json.loads(resp.read())["items"]["data"]
        except Exception as e:
            if not found:
                raise
            print(f"  ⚠ 鉅亨國際新聞第 {page} 頁失敗，只用前面幾頁：{e!r}", file=sys.stderr)
            break
        for x in items:
            # 「鉅亨速報」是外國個股目標價的自動稿，量大且與台股無關
            if cutoff <= x["publishAt"] <= end.timestamp() and not x["title"].startswith("鉅亨速報"):
                found[x["newsId"]] = x
        if not items or items[-1]["publishAt"] < cutoff:
            break
    return list(found.values())


def _judge(news: list[dict[str, Any]], sectors: list[str]) -> list[dict[str, Any]]:
    """請模型挑選並判讀，回傳 [{news, impact, severity, sectors, rationale}]。

    模型只回編號，標題與連結由呼叫端取自鉅亨原稿，避免編造。
    """
    listing = "\n".join(
        f"{i}. {x['title']}｜{html.unescape(x.get('summary') or '')[:150]}".replace("\n", " ")
        for i, x in enumerate(news, 1))
    data = _parse_json_block(call_llm(
        _JUDGE_PROMPT.format(limit=_MAX_EVENTS, max_sectors=_MAX_SECTORS,
                             sectors="、".join(sectors), news=listing),
        model=GEMINI_MODEL, temperature=0.3, json_output=True))
    if "error" in data:
        raise ValueError(data["error"])

    by_id = {str(i): x for i, x in enumerate(news, 1)}
    picks = []
    for p in data.get("events") or []:
        # pop：同一則只取第一次
        item = by_id.pop(str(p.get("id")), None) if isinstance(p, dict) else None
        if item is None:
            continue
        impact, severity = p.get("impact"), p.get("severity")
        picks.append({
            "news": item,
            "impact": impact if impact in _IMPACTS else "neutral",
            "severity": min(5, max(1, severity)) if isinstance(severity, int) else 1,
            "sectors": [s for s in dict.fromkeys(p.get("sectors") or []) if s in sectors][:_MAX_SECTORS],
            "rationale": str(p.get("rationale") or ""),
        })
    return picks[:_MAX_EVENTS]


def fetch_global_sentiment(sectors: list[str] | None = None,
                           date: str | None = None) -> dict[str, Any]:
    """
    取得影響台股的國際外電。

    回傳 {"events": [...]}，依影響程度排序。模型判讀失敗時仍列出最新標題，
    該則 impact 為 None（未判讀）；鉅亨抓取失敗則回傳 {"error": ...}。
    """
    try:
        news = _fetch_world_news(date)
    except Exception as e:
        return {"error": f"鉅亨國際新聞抓取失敗：{e!r}"}
    if not news:
        # 平日一天逾百則，一則都沒有代表端點或格式變了，或報告日期太舊
        return {"error": f"鉅亨國際新聞 0 則（報告日 {date or '今日'}），日期太舊或端點變更"}

    try:
        picks = _judge(news, sectors or [])
    except Exception as e:      # 模型輸出的型別不可信，任何解析錯誤都退回只列標題
        print(f"  ⚠ 外電判讀失敗，只列標題：{str(e)[:200]}", file=sys.stderr)
        picks = []
    if not picks:
        picks = [{"news": x, "impact": None, "severity": None, "sectors": [], "rationale": ""}
                 for x in news[:_MAX_EVENTS]]
    return {"events": [{
        "headline": p["news"]["title"],
        "datetime": _dt.datetime.fromtimestamp(p["news"]["publishAt"], _TPE).strftime("%Y-%m-%d %H:%M"),
        "link": f"https://news.cnyes.com/news/id/{p['news']['newsId']}",
        "source": "鉅亨網",
        **{k: p[k] for k in ("impact", "severity", "sectors", "rationale")},
    } for p in picks]}


def _parse_json_block(text: str) -> dict[str, Any]:
    """從模型輸出抽出 JSON（容忍 ```json 圍欄與前後雜訊）。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```", 2)[1]
        if t.lstrip().startswith("json"):
            t = t.lstrip()[4:]
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end != -1:
        t = t[start:end + 1]
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        return {"error": "Gemini 回傳非合法 JSON", "raw": text[:300]}
    # null、[] 等合法 JSON 也不是約定的格式，當成失敗，下游才能放心用 .get()
    return data if isinstance(data, dict) else {"error": "Gemini 回傳的不是 JSON 物件", "raw": text[:300]}


def run(sectors: list[str] | None = None, date: str | None = None) -> dict[str, Any]:
    """同時取得 TWSE 重訊與國際外電；sectors 為可對應的族群名單，date 為報告日。"""
    return {
        "stage": "macro_events",
        "asof": _dt.datetime.now().isoformat(timespec="seconds"),
        "twse_material_news": fetch_twse_material_news(),
        "global_sentiment": fetch_global_sentiment(sectors, date),
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
