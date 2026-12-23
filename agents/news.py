"""
個股新聞的時效性與連結處理。

- recency_label：依新聞日期與分析基準日算「今日 / 昨日 / N天前」
- ensure_link：優先用既有 url；舊資料（無 url）退回 Google News 搜尋連結
- prepare_news：把個股新聞整理成 UI 可直接用的清單（濾掉速報、標示公司公告）
"""
from __future__ import annotations

import datetime as _dt
import urllib.parse
from typing import Any


def _to_date(s: str) -> _dt.date | None:
    if not s:
        return None
    token = str(s).strip().split(" ")[0]  # 去掉時間部分
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return _dt.datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return None


def recency_label(news_date: str, ref_date: str) -> str:
    nd, rd = _to_date(news_date), _to_date(ref_date)
    if not nd or not rd:
        return ""
    days = (rd - nd).days
    if days <= 0:
        return "今日"
    if days == 1:
        return "昨日"
    if days <= 7:
        return f"{days}天前"
    return nd.strftime("%m/%d")


def ensure_link(item: dict[str, Any]) -> str:
    url = item.get("url")
    if url:
        return url
    # 舊資料無連結 → 用標題做 Google News 搜尋當 fallback
    q = urllib.parse.quote(item.get("title", ""))
    return f"https://www.google.com/search?q={q}&tbm=nws" if q else ""


def prepare_news(stock: dict[str, Any], ref_date: str) -> list[dict[str, Any]]:
    """只影響顯示；評分讀的是原始 stock["news"]，濾掉的項目不會改變分數。"""
    out = []
    for n in stock.get("news") or []:
        title = n.get("title", "")
        if title.startswith(("盤中速報", "盤後速報")):   # 漲跌停快訊，價格欄位已有
            continue
        d = n.get("datetime") or n.get("date", "")
        out.append({
            "title": title,
            "filing": title.startswith(f"{stock.get('name')}:"),   # 公開資訊觀測站公告的標題格式
            "source": n.get("source", ""),
            "datetime": d,
            "recency": recency_label(n.get("date", d), ref_date),
            "link": ensure_link(n),
        })
    return out
