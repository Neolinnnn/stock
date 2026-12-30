---
paths:
  - "scripts/paper_trading.py"
  - "scripts/rotation_radar.py"
  - "paper_trading/**"
  - "tests/test_paper_trading.py"
---

## 正二＋短線模擬交易

`scripts/paper_trading.py` 於每日掃描中執行，輸出 `paper_trading/README.md`（GitHub 上直接閱讀）與
`state.json`。**不放進 `docs/`**（使用者要求不上靜態網站）。進出場規則見該檔 docstring。

- 已結束的交易不重算；改規則只往後生效
- 當日行情用證交所／櫃買的每日收盤行情頁（`fetch_quotes`，動能雷達的 `data/radar_cache` 也用同一來源）。
  不可用 `openapi.twse.com.tw`：當晚仍是前一交易日的資料，2026-12 前雷達快取因此上市與上櫃錯開一天
- 與 `daily_reports/positions.json`（網站上的建議持倉）各自獨立
