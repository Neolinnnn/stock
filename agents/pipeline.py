"""
編排器：讀 summary.json + macro regime → 跑族群/各股多代理分析 → 輸出 JSON

用法：
    python agents/pipeline.py                      # 用最新 daily_report + 離線 demo regime
    python agents/pipeline.py --date 20260605      # 指定日期
    python agents/pipeline.py --gemini             # 啟用 Gemini 文字敘述（需金鑰）
    python agents/pipeline.py --macro              # 串接 macro 模組即時 regime（需網路）

輸出：agents/output/analysis_<date>.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents import analysts, gemini_text, news  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent / "output"
REPORTS = ROOT / "daily_reports"
STOCKS_DIR = ROOT / "docs" / "stocks"   # analyzer_daily.py 產出的個股 OHLCV/指標
FUND_DIR = ROOT / "docs" / "fundamentals"   # fundamentals_fetcher.py 產出的月營收/EPS/毛利率

_CHART_POINTS = 60   # 迷你走勢圖取最近 N 個交易日，控制 HTML 體積


def _load_tech(stock_id: str) -> dict | None:
    """
    從 docs/stocks/<id>.json 取技術資料：
      - chart：近 N 日 收盤 + 5/20/60MA + 布林上下軌（供前端疊圖）
      - snap ：最新一筆各指標（供 TradingAgents 風格技術分析師判讀）
    """
    fp = STOCKS_DIR / f"{stock_id}.json"
    if not fp.exists():
        return None
    try:
        d = json.loads(fp.read_text(encoding="utf-8"))
        o = d.get("ohlcv", {})
        ind = d.get("indicators", {})
        close = o.get("close") or []
        dates = o.get("date") or []
        if len(close) < 5:
            return None
        n = _CHART_POINTS

        def tail(key: str) -> list:
            arr = ind.get(key) or []
            return arr[-n:] if len(arr) == len(close) else []

        def last(key: str):
            arr = ind.get(key) or []
            return arr[-1] if arr else None

        chart = {
            "dates": dates[-n:],
            "close": close[-n:],
            "ma5": tail("ma5"),
            "ma20": tail("ma20"),
            "ma60": tail("ma60"),
            "bb_upper": tail("bb_upper"),
            "bb_lower": tail("bb_lower"),
        }
        snap = {
            "close": close[-1],
            "ma5": last("ma5"), "ma20": last("ma20"), "ma60": last("ma60"),
            "macd": last("macd"), "macd_signal": last("macd_signal"),
            "macd_hist": last("macd_hist"),
            "kd_k": last("kd_k"), "kd_d": last("kd_d"),
            "bb_upper": last("bb_upper"), "bb_lower": last("bb_lower"),
            "bb_mid": last("bb_mid"),
            "atr": (d.get("levels", {}) or {}).get("atr"),
        }
        return {"chart": chart, "snap": snap}
    except Exception:
        return None


def _load_fund(stock_id: str) -> dict | None:
    """讀 docs/fundamentals/<id>.json（月營收 / EPS / 毛利率），供基本面分析師使用。"""
    fp = FUND_DIR / f"{stock_id}.json"
    if not fp.exists():
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except Exception:
        return None


def _reports() -> list[Path]:
    """所有有 summary.json 的報告目錄（舊→新）。"""
    return sorted(
        p for p in REPORTS.iterdir()
        if p.is_dir() and p.name.isdigit() and (p / "summary.json").exists()
    )


def _latest_report() -> Path:
    days = _reports()
    if not days:
        raise FileNotFoundError("找不到任何 daily_reports/<date>/summary.json")
    return days[-1]


def _previous_prices(date: str) -> dict[str, float]:
    """前一份報告的收盤 {代號: 價}，供計算當日漲跌；沒有前一份則為空。"""
    prior = [p for p in _reports() if p.name < date]
    if not prior:
        return {}
    summary = json.loads((prior[-1] / "summary.json").read_text(encoding="utf-8"))
    return {str(s.get("id", "")): s.get("price")
            for sec in summary.get("sectors", {}).values() for s in sec.get("stocks", [])}


def _change_pct(price: float | None, prev: float | None) -> float | None:
    """當日漲跌幅 %。超過 ±10.5% 多為除權、分割，不計（與主站熱力圖的 HM_LIMIT 一致）。"""
    if not price or not prev:
        return None
    chg = (price / prev - 1) * 100
    return round(chg, 2) if abs(chg) <= 10.5 else None


def _load_regime(use_macro: bool, sectors: list[str], date: str) -> dict:
    """取得大盤 regime：--macro 走即時模組，否則用離線 demo 值。"""
    if use_macro:
        from macro import market_regime, macro_events, regime_score
        m = market_regime.run()
        e = macro_events.run(sectors, date)
        # 外電先只顯示、不計入大盤分數（2026-12-23 決定）：累積兩週後以頁面內存的判讀做對照表，
        # 要計入時把 {} 換成 e
        combined = regime_score.combine(m, {})
        combined["breakdown"]["event_basis"] = "外電僅供顯示，暫不計分"
        combined["_events"] = e.get("global_sentiment", {})  # 供 UI 顯示外電
        return combined
    # 離線 fallback（--macro 失敗時）：中性、且「不」帶任何示範外電，
    # 避免在生產頁面顯示寫死的假新聞（外電一律以即時 grounding 為準）。
    return {
        "regime_score": 0.0, "regime": "neutral",
        "suggestion": {"exposure_pct": 50, "stance": "中性",
                       "note": "大盤 regime 資料暫缺，以中性計"},
        "_events": {"error": "未串接 macro 模組"},
    }


def run(date: str | None, use_gemini: bool, use_macro: bool) -> dict:
    report_dir = (REPORTS / date) if date else _latest_report()
    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    regime = _load_regime(
        use_macro, [n for n, sec in summary.get("sectors", {}).items() if sec.get("stocks")],
        report_dir.name)
    # 原始錯誤可能含 API Key，只印在 log；公開頁面只帶「有沒有失敗」
    events_error = regime["_events"].get("error")
    if events_error:
        print(f"⚠ 外電抓取失敗：{events_error}", file=sys.stderr)

    prev_prices = _previous_prices(report_dir.name)
    sectors_out = []
    for sec_name, sec in summary.get("sectors", {}).items():
        stocks_out = []
        for s in sec.get("stocks", []):
            sid = str(s.get("id", ""))
            tech = _load_tech(sid)
            r = analysts.analyze_stock(s, regime, tech=(tech or {}).get("snap"),
                                       fund=_load_fund(sid))
            r["news"] = news.prepare_news(s, report_dir.name)
            r["chart"] = (tech or {}).get("chart")
            r["chg"] = _change_pct(s.get("price"), prev_prices.get(sid))
            stocks_out.append(r)
        if not stocks_out:
            continue
        # 文字敘述：整個族群一次呼叫（102 檔逐檔呼叫會打爆免費額度）
        gemini_text.attach_summaries(stocks_out, sec_name, use_gemini=use_gemini)
        sec_score = round(sum(x["decision"]["composite"] for x in stocks_out) / len(stocks_out), 1)
        chgs = [x["chg"] for x in stocks_out if x["chg"] is not None]
        stocks_out.sort(key=lambda x: x["decision"]["composite"], reverse=True)
        sectors_out.append({
            "name": sec_name,
            "sector_score": sec_score,
            "chg": round(sum(chgs) / len(chgs), 2) if chgs else None,
            "verdict": analysts._verdict(sec_score),
            "top_pick": stocks_out[0]["name"] if stocks_out else None,
            "synthesis": _sector_synthesis(stocks_out),
            "stocks": stocks_out,
        })

    sectors_out.sort(key=lambda x: x["sector_score"], reverse=True)
    # 移除內部欄位，避免外洩進輸出
    clean_regime = {k: v for k, v in regime.items() if k != "_events"}
    market, positions = summary.get("market") or {}, summary.get("positions") or {}
    return {
        "date": report_dir.name,
        "regime": clean_regime,
        "events": regime["_events"].get("events") or [],
        "events_failed": bool(events_error),
        "main_site": {"taiex_bull": positions.get("taiex_bull"),
                      "action_list": [q.get("name") for q in summary.get("qualified") or []]},
        "market": {"taiex": market.get("加權指數"), "taiex_chg": market.get("漲跌幅"),
                   "otc": market.get("櫃買指數"), "otc_chg": market.get("櫃買漲跌幅"),
                   "ma60": positions.get("taiex_ma60")},
        "weights": analysts.WEIGHTS,
        "sectors": sectors_out,
        "stock_count": sum(len(x["stocks"]) for x in sectors_out),
    }


def _sector_synthesis(stocks: list[dict]) -> dict:
    """族群級綜述：行動分布 + 多空重點 + 首選清單。"""
    from collections import Counter
    actions = Counter(x["decision"]["action"] for x in stocks)
    picks = [f"{x['name']}({x['decision']['composite']})" for x in stocks[:3]]
    bull, bear = [], []
    n_tech_pos = sum(x["analysts"]["technical"]["score"] > 10 for x in stocks)
    n_buy = sum(x["analysts"]["sentiment"]["signals"]["合計"] > 20000 for x in stocks)
    n_yoy = sum(bool((x["analysts"]["fundamental"]["signals"].get("rev_yoy") or 0) > 50)
                for x in stocks)
    n_nofund = sum(x["analysts"]["fundamental"].get("coverage") == "none" for x in stocks)
    if n_tech_pos:
        bull.append(f"{n_tech_pos}/{len(stocks)} 檔技術面偏多。")
    if n_yoy:
        bull.append(f"{n_yoy} 檔營收年增逾 50%。")
    if n_buy:
        bull.append(f"{n_buy} 檔法人明顯買超。")
    n_overbought = sum(x["analysts"]["technical"]["signals"]["rsi"] > 70 for x in stocks)
    n_sell = sum(x["analysts"]["sentiment"]["signals"]["合計"] < 0 for x in stocks)
    if n_overbought:
        bear.append(f"{n_overbought} 檔 RSI 過熱，留意追高。")
    if n_sell:
        bear.append(f"{n_sell} 檔法人賣超，籌碼鬆動。")
    if n_nofund:
        bear.append(f"{n_nofund} 檔無財報資料，基本面未納入評分。")
    if not bull:
        bull.append("族群多方訊號有限。")
    if not bear:
        bear.append("族群空方訊號有限。")
    return {"actions": dict(actions), "top_picks": picks, "bull": bull, "bear": bear}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="指定 daily_reports 日期 (YYYYMMDD)")
    ap.add_argument("--gemini", action="store_true", help="啟用 Gemini 文字敘述")
    ap.add_argument("--macro", action="store_true", help="串接 macro 即時 regime（需網路）")
    args = ap.parse_args()

    result = run(args.date, use_gemini=args.gemini, use_macro=args.macro)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"analysis_{result['date']}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"日期 {result['date']}｜族群 {len(result['sectors'])}｜個股 {result['stock_count']}")
    print(f"大盤 regime：{result['regime']['regime']} ({result['regime']['regime_score']})")
    print("族群評分排行：")
    for sec in result["sectors"][:5]:
        print(f"  {sec['sector_score']:>6}  {sec['name']}（首選 {sec['top_pick']}）")
    print(f"→ 已輸出：{out}")


if __name__ == "__main__":
    main()
