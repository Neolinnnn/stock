---
paths:
  - "scripts/*backtest*.py"
  - "scripts/engine.py"
  - "scripts/rules.py"
  - "scripts/benchmark.py"
  - "scripts/position_tracker.py"
  - "docs/backtest.html"
  - "tests/test_*backtest*.py"
  - "tests/test_entry_lab.py"
  - "tests/test_engine*.py"
---

## 回測標準

判定一個進場／出場策略「有效」須同時滿足：

| # | 標準 | 實作 |
|---|------|------|
| 1 | 勝率 Wilson 95% 下界 > 同期基準勝率（控制小樣本樂觀偏誤） | `wilson_lb()` |
| 2 | Walk-forward 前後段各自勝過同期基準，後段不失效 | `wfVerdict()`（前端） |
| 3 | **勝過 0050 同期績效**：已結算交易的平均超額報酬 > 0 | `scripts/benchmark.py` |

標準 3 的「同期」是**逐筆對照**：每筆交易以相同進出場日改買 0050
（進場日開盤 → 出場日開盤）算報酬，策略報酬減去後取平均（單位：百分點）。
不拿整段期間 0050 買進持有報酬直接比——策略平均報酬是「每筆持有 N 天」的
尺度，兩者不可比；整段報酬只在頁面上標示為大盤背景。

- 策略與 0050 兩邊皆用**含息還原價**，比的是含息總報酬（見 `market-data.md`）
- 兩邊各扣自己的來回成本：個股 0.585%、0050 0.385%（ETF 證交稅 0.1%），2026-12-19 起生效
- 每週回測（`backtest_all.py`）抓不到 0050 或加權指數即中止不發佈，與個股缺價同一安全閥

## 算法只有一套：`scripts/engine.py`

回測頁由 `engine.simulate()` 計算，14 種出場方式也只在該檔定義；新的回測一律呼叫它，不要另寫進出場模擬。

- 訊號隔天開盤買；之後每天用收盤價判斷，觸發後隔天開盤賣；同一檔賣出前不重複買
- 報酬一律扣成本，賺賠也以扣完成本判定；未平倉另列「含未平倉」平均
- HYBRID 直接呼叫正式持倉的 `position_tracker.step_holding()`；回測頁的「現行規則」＝持倉閘門＋HYBRID＋持倉上限
- 正式持倉也以次日開盤價記錄進出場（`pending_entry`／`pending_exit`）；沒有 `trigger_date` 的舊平倉紀錄是當日收盤價，不回頭改
- 實驗室（`backtest_entry_lab.py`、`backtest_breakout_lab.py`、`backtest_condition_universe.py`、`backtest_market_exit.py`、
  `backtest_signal_lab.py`）也都呼叫引擎，只負責產生訊號；同一批訊號在回測頁和實驗室的統計必須相同（`tests/test_entry_lab.py` 把關）
- **「現行規則」的成績只有一個**：依當時每日報告的訊號計算（`backtest.CURRENT`）。大盤轉弱比較用現在的規則與名單回頭重算，
  偏樂觀，不稱「現行規則」。spec 見 `docs/superpowers/specs/2026-12-23-strategy-engine-rules-design.md`

## 規則只寫在一個地方

選股門檻、交易成本、HYBRID 出場參數與持倉上限都在 `scripts/rules.py`，每日掃描、正式持倉、回測、實驗室都讀它；
網頁的現行規則文字由 `docs/rules.json` 帶入（`build_docs.py` 每日產生）。

- 使用端寫 `rules.XXX`，不要 `from rules import XXX`，也不要另立同名常數；`tests/test_no_hardcoded_rules.py` 會擋
- 改門檻等於改策略，先跟使用者確認；改完重產 `docs/rules.json`，只往後生效
- 網站有兩份名單，條件不同：今日行動清單 `in_action_list()`、正式持倉閘門 `passes_gate()`
