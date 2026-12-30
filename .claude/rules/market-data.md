---
paths:
  - "scripts/datafeed.py"
  - "scripts/official_feed.py"
  - "scripts/price_adjust.py"
  - "scripts/benchmark.py"
  - "scripts/*backtest*.py"
  - "scripts/daily_scan.py"
  - "tests/conftest.py"
  - "tests/test_datafeed.py"
  - "tests/test_price_adjust.py"
---

## 回測價格：含息還原價（自算）

FinMind 日 K（`TaiwanStockPrice`）為未還原價，分割、減資、除權息都會造成假跳空
（例：2327 國巨 2025-08 面額變更一拆四，未還原會算成 −73%）。官方還原股價
`TaiwanStockPriceAdj` 只限 backer／sponsor，本專案為 register 等級，故以免費的公司
行動表自算向後還原（`scripts/price_adjust.py`）：

| 事件 | 資料表 | 係數 |
|------|--------|------|
| 除權息 | `TaiwanStockDividendResult` | `reference_price / before_price` |
| 減資 | `TaiwanStockCapitalReductionReferencePrice` | `PostReductionReferencePrice / ClosingPriceonTheLastTradingDay` |
| 分割／反分割 | `TaiwanStockSplitPrice` | `after_price / before_price` |
| 面額變更 | `TaiwanStockParValueChange` | `after_ref_close / before_close` |

- 事件日之前的價格乘上其後事件係數的連乘積，**最新價不變**；股數改變的事件同步調整成交量
- 套用範圍：每週回測（`backtest.fetch_price_data`）與實驗室類回測（`backtest_entry_lab.fetch_ohlcv`，
  含全池、突破系統）。`backtest_cache/*_ohlcv.csv` 仍存原始價，事件另存 `*_events.json`
- 每日掃描、行動清單等即時訊號仍用未還原價；回測重建行動清單的乖離閘門在除權息附近會略有差異
- `benchmark.adjust_splits()` 為事件表缺漏時的保底（偵測超出漲跌幅的分割跳空）

## FinMind 額度用完的備援

`datafeed.finmind_fetch` 在所有金鑰額度用完或 IP 被封時自動改抓：個股日 K → Yahoo（缺日以證交所／櫃買每日
行情補上）、指數與三大法人 → 證交所／櫃買（`scripts/official_feed.py`）；`price_adjust.fetch_events` 的除權息與
分割 → Yahoo。欄位與 FinMind 相同，呼叫端不必處理。

- 新增抓取一律走 `finmind_fetch`，不要直接用 `DataLoader`，否則沒有備援
- 用過備援時 `datafeed.fallback_note()` 會回說明文字，產生頁面資料的腳本要寫進 `source_note`
- 測試一律不連網（`tests/conftest.py` 擋住官方網站）
