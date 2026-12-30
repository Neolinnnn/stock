# 台股族群掃描系統

每個交易日收盤後自動掃描追蹤族群的技術面、籌碼面、基本面與消息面，產出每日報告、
週報、回測與行動清單，並發佈到 GitHub Pages 靜態網站。

> 開發規範（AI 分工、Gemini 呼叫介面、回測標準、排程細節、前視偏差規則）見
> [`CLAUDE.md`](CLAUDE.md)。本文件只做導覽，規則以 `CLAUDE.md` 為準，各主題細節在 `.claude/rules/`。

---

## 資料流

```
Apps Script（gas/dispatch.gs，交易日 20:15～20:45）
  └→ workflow_dispatch：台股每日掃描（.github/workflows/daily_scan.yml）
       ├ scripts/daily_scan.py          族群掃描 → daily_reports/YYYYMMDD/summary.json
       ├ fundamentals_* / enrich_product_mix   基本面、產銷組合（Gemini 讀公司簡報與年報）
       ├ breakout_scan.py               領頭羊突破（第二訊號源）
       ├ analyzer_daily.py              Analyzer Framework 選股（上傳 Notion）
       ├ rotation_radar.py --collect    全市場行情快取
       ├ paper_trading.py               正二＋短線模擬交易（paper_trading/，不上網站）
       ├ weekly_summary.py              週報（當週最後交易日）
       ├ agents/pipeline.py             多代理族群／個股敘述
       ├ audit_docs.py / coverage_report.py   健檢與資料覆蓋率
       └ build_docs.py → docs/ → GitHub Pages 部署
```

資料來源：FinMind（日 K、法人、基本面，多 token 輪替）、證交所／櫃買每日行情、
集保股權分散表（大戶）、鉅亨網新聞。文字生成統一經 `gemini_writer.py`（Gemini，
失敗時不需附件的任務退回 Groq）。

---

## GitHub Actions

| Workflow | 觸發 | 內容 |
|----------|------|------|
| 台股每日掃描 `daily_scan.yml` | Apps Script dispatch；`schedule` 備援 | 每日掃描全流程，漏跑自動補建前一交易日 |
| 每週回測更新 `weekly_backtest.yml` | 當週最後交易日晚間 | `backtest_all.py` 重跑 12 份 `backtest_results*.json` → `build_backtest_docs.py` |
| 策略實驗室回測更新 `lab_backtest.yml` | 週六上午 | 進場過濾器、領頭羊突破、全池分年、族群輪動回測 |
| 單檔即時掃描 `scan_one.yml` | `workflow_dispatch`（輸入代號） | 單一股票技術面＋基本面＋產銷組合 |
| 單檔基本面功課 `homework_one.yml` | 手動 | `fundamental_homework.py` |
| 多代理決策覆核 `agents_review.yml` | 手動 | 產出以 artifact 下載，不進 docs |
| 測試 `tests.yml` | 分支 push、PR | pytest |
| 驗證集保大戶資料 `verify_holders.yml` | 手動 | 集保端點與分級對照檢查（免 token） |
| 驗證股票代號與名稱 `verify_stock_names.yml` | `.py` 變更的 PR／push main、手動 | 寫死的代號→名稱與官方簡稱一致 |
| Deploy Pages `deploy_pages.yml` | `docs/**` push 到 main、每日掃描呼叫、手動 | 部署 `docs/` |

---

## 網站頁面（`docs/`）

| 頁面 | 內容 |
|------|------|
| `index.html` | 今日掃描、行動清單、族群輪動、個股分析（含戰情儀表板）、策略實驗室 |
| `backtest.html` | 回測結果（全部 BUY／只進行動清單兩種來源） |
| `radar.html` | 全市場動能雷達 |
| `homework.html` | 基本面功課 |

---

## 目錄

| 路徑 | 說明 |
|------|------|
| `scripts/` | 掃描、回測、建站、資料抓取腳本（多為扁平模組） |
| `indicators/` | 技術面、籌碼、分點、個股分析引擎 |
| `agents/` | 多代理分析與 Gemini 族群敘述（見 `agents/README.md`） |
| `macro/`、`model/` | 由上而下的市場 regime 濾網、隨機森林勝率模型 |
| `gemini_writer.py` | 所有 LLM 呼叫的唯一出口 |
| `app.py` | Streamlit 本機 UI（讀 `daily_reports/`） |
| `daily_reports/` | 每日掃描 JSON／MD／圖表，回測訊號來源（不可事後改寫） |
| `docs/` | GitHub Pages 靜態網站與其 JSON |
| `data/` | 集保快照（`holders/`）、全市場行情快取 |
| `paper_trading/` | 模擬交易狀態與報告 |
| `backtest_results/` | 每週回測 12 份原始結果，`build_backtest_docs.py` 的輸入 |
| `gas/` | Google Apps Script 排程觸發 |
| `tests/` | pytest |
| `回測數據/`、`notes/` | 研究筆記與一次性回測報告 |

---

## 本機開發

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# 在根目錄建立 .env：FINMIND_TOKEN、GEMINI_API_KEY 等（變數清單見 CLAUDE.md）

python scripts/daily_scan.py --allow-stale   # 手動掃描（非交易日需 --allow-stale）
python scripts/scan_one_stock.py 2330        # 單檔掃描
uv run scripts/morning_check.py              # 09:00 後核對前一晚行動清單的開盤價（永豐行情，.env 需 SJ_API_KEY、SJ_SEC_KEY）
streamlit run app.py                         # 本機 UI
python -m http.server 8766 --directory docs  # 預覽靜態網站 http://localhost:8766
pytest                                       # 測試
```

改動 `docs/` 頁面請先本機預覽驗證，再開 PR 合併到 `main`（合併即部署）。

---

## 免責聲明

本系統輸出僅供研究參考，不構成投資建議；過去回測績效不代表未來表現。
