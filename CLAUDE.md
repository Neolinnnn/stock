# 台股族群掃描系統 — 開發規範

## 語言規範

- **所有回覆請使用繁體中文**（程式碼、指令、技術術語除外）

---

## AI 分工架構

本專案採用雙模型協作：

| 角色 | 模型 | 負責範疇 |
|------|------|----------|
| **文字生成** | Gemini API (KEY2) | 每日摘要、週報、個股分析、市場敘述等所有 TEXT 輸出 |
| **程式邏輯** | Claude | 架構設計、程式碼撰寫、邏輯驗證、資料流規劃 |

### 原則
- Gemini 處理**高 token 消耗**的文字任務（1M context window，免費額度大）
- Claude 專注**思考型**工作：架構決策、邏輯驗證、pipeline 設計
- 兩者不共享記憶，每次呼叫 Gemini 需透過 JSON 傳入必要背景

---

## Gemini 呼叫介面規範

所有呼叫 Gemini 的任務統一使用 `gemini_writer.py`，傳入標準 JSON payload：

```python
from gemini_writer import GeminiWriter

writer = GeminiWriter()
result = writer.generate(task="daily_summary", context={...})
```

### Task 類型

| task | 說明 |
|------|------|
| `daily_summary` | 每日族群掃描摘要 |
| `weekly_report` | 週報敘述 |
| `stock_analysis` | 個股深度分析 |
| `market_narrative` | 大盤市場敘述 |

### Context JSON 格式

```json
{
  "task": "daily_summary",
  "date": "20260419",
  "data": { ... },
  "extra": "額外指示（選填）"
}
```

---

## 使用模型

- **預設模型**：`gemini-3.5-flash-lite`（免費額度、可讀 PDF；免費方案**不提供** Google Search grounding）。
  原本的 `gemini-2.5-flash` 自 2026-12-01 起由 Google 自動改導至此，搜尋因此失效、
  產銷組合靜默失敗三週。換模型前先查官方 pricing 頁「Free Tier」欄確認所需功能
- Pro 系列需付費，**不使用**

### Groq 備援

Gemini 仍是預設供應商。Groq 僅在 Gemini 所有 Key 都耗盡或持續失敗時接手，
不主動取代。模型由 `GROQ_MODEL` 環境變數指定（Groq 的模型上下架頻繁，
使用前請以 `GET https://api.groq.com/openai/v1/models` 確認當下可用者）。

**以下任務永不退回 Groq**，因其只能根據附件（公司公告的 PDF）作答；Groq 讀不到附件，
只會拿訓練截止前的舊資料編出看似合理的數字：

| task | 呼叫者 |
|------|--------|
| `product_mix`、`product_mix_check` | `scripts/enrich_product_mix.py`、`scripts/scan_one_stock.py` |
| `fundamental_homework` | `scripts/fundamental_homework.py` |

清單定義於 `gemini_writer.DOCUMENT_TASKS`，由 `generate()` 強制套用：沒有附件（`pdfs`）直接拒絕，
呼叫端也無法以 `allow_fallback=True` 繞過。

`GeminiWriter` 只要任一供應商有 Key 即可建構：Gemini Key 暫時缺失或被撤銷時，
不需附件的任務仍走得到 Groq 備援；需附件的任務則在 `generate()`
階段正確失敗，不會拿舊資料充數。兩邊皆無 Key 才拋 `ValueError`。

---

## 呼叫層結構

所有 LLM 請求都經由 `gemini_writer.py`，不得自行組 HTTP 請求：

```
call_llm()      分派層：先 Gemini，失敗且允許時退 Groq
├── call_gemini()   Gemini HTTP 出口（多 Key 輪替、429 換 Key、503 重試）
└── call_groq()     Groq HTTP 出口（OpenAI 相容，多 Key 輪替、429 換 Key）
```

- `GeminiWriter.generate()` — 走 `PROMPTS` 模板的任務，失敗時拋出例外
- `agents/gemini_text._call_gemini()` — 族群敘述，失敗時回 `None` 由呼叫端
  降級為確定性模板，pipeline 不中斷

---

## 環境變數

```
GEMINI_API_KEY=# your api key  # KEY2，支援最多模型
GEMINI_API_KEY_1=# your api key
GEMINI_API_KEY_2=# your api key

GROQ_API_KEY=# your api key    # 選填；未設定則無備援，行為同以往
GROQ_MODEL=# 選填，預設 llama-3.3-70b-versatile
```

Key 收集規則：依序讀 `<PREFIX>`、`<PREFIX>_1`、`<PREFIX>_2`…，**序號中斷即停止**
（設了 `_1` 未設 `_2`，則 `_3` 不會被讀取）。

---

## 產銷組合

佔比必須是**公司揭露值**，來源是公司自己公告的文件，不用搜尋、不用新聞（`scripts/company_filings.py` 抓檔、
`scripts/enrich_product_mix.py` 讀取與核對）：

1. 公開資訊觀測站最近一場法說會簡報；沒有佔比才看股東會年報「營業比重」；再沒有就保留舊值
2. 核對全過才採用：數字印在該頁文字層（圖表是圖片時記 `check: image`）、只給那一頁再讀一次結果完全相同、
   分母為合併總營收且加總約 100%
3. 公司只揭露區間時存 `share_min`／`share_max`，`share_pct` 為 `null`，**不取中間值**；只揭露過半的部分類別時，
   其餘由程式標為「其他（未揭露明細）」
4. 年報不覆蓋已核對過的簡報資料；敘述文字夾帶百分比一律不用

- 每檔 30 天查一次有沒有新文件（`checked_at`），同一份文件不重讀；連線或 Gemini 失敗不算查過
- `source_type: prospectus`（目前僅 3715）是人工對過招股書的產品別，自動流程不覆寫；要換新須先手動移除
- 其他沒有 `source_file` 的是 2026-12 前由 AI 搜尋整理的舊資料，網頁標示「尚未與公司文件核對」
- 全部失敗或連續 3 檔失敗時提前停止並以非 0 結束，掃描標紅

---

## 大戶定義

「大戶」一律指集保股權分散表（TDCC）的持股張數級距。

**儲存為原始互斥區間，顯示為累計門檻**——集保給的是互斥區間，但判讀大戶
動向時要看的是「持股 N 張以上的人共握有多少」，故前端顯示前累加：

| 顯示（累計門檻） | JSON key | 集保原始互斥區間（股） | 累計方式 |
|-----------------|----------|---------------------|---------|
| 1000 張以上 | `lv1000_up` | 1,000,001 以上 | 自身 |
| 800 張以上 | `lv800_1000` | 800,001 ~ 1,000,000 | ＋1000 張以上 |
| 600 張以上 | `lv600_800` | 600,001 ~ 800,000 | ＋800 張以上 |

- JSON、快照與 `tdcc_holders` 一律存**原始互斥值**，累加只在前端
  （`dashboard.js` 的 `cumulativeHolders()`）進行，兩種視角都算得出來
- 三個累計值**不可相加**：600 張以上已涵蓋另外兩層
- 例（2330 / 2026-09-18）：互斥值 84.70 / 0.76 / 0.94
  → 累計顯示 1000 張以上 84.70%、800 張以上 85.46%、600 張以上 86.40%

- 資料源：集保 open data `https://opendata.tdcc.com.tw/getOD.ashx?id=1-5`
  （免認證。FinMind 的 `taiwan_stock_holding_shares_per` 需贊助等級帳號，
  register 等級會被擋，且該資料集本來就是轉賣這份公開資料）
- 追蹤指標：各級距**持股比例的週變化**（百分點）
- **週頻**：集保每週五結算、次週初公布，與日 K 無法逐日對齊
- 集保 CSV 只給分級編號不給級距文字，13/14/15 依序對應上表三個級距，
  對照表見 `scripts/tdcc_holders.LEVELS` 的 docstring
- 集保端點**只給最新一期**，故每期存一份快照於 `data/holders/YYYYMMDD.json`，
  時間序列由累積的快照組出（`tdcc_holders.load_series`）。歷史深度隨時間增加
- 驗證工具：`python scripts/verify_holders.py 2330`，或 Actions 的
  「驗證集保大戶資料」workflow（免 token，任何環境都能跑）

與三大法人買賣超的區別：法人是**流量**（這幾日買賣多少），大戶是**存量**
（目前握有多少），兩者可互相印證但不可混用。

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

- 策略與 0050 兩邊皆用**含息還原價**，比的是含息總報酬（見下節）
- 兩邊各扣自己的來回成本：個股 0.585%、0050 0.385%（ETF 證交稅 0.1%），2026-12-19 起生效
- 每週回測（`backtest_all.py`）抓不到 0050 或加權指數即中止不發佈，與個股缺價同一安全閥

### 算法只有一套：`scripts/engine.py`

回測頁由 `engine.simulate()` 計算，14 種出場方式也只在該檔定義；新的回測一律呼叫它，不要另寫進出場模擬。

- 訊號隔天開盤買；之後每天用收盤價判斷，觸發後隔天開盤賣；同一檔賣出前不重複買
- 報酬一律扣成本，賺賠也以扣完成本判定；未平倉另列「含未平倉」平均
- HYBRID 直接呼叫正式持倉的 `position_tracker.step_holding()`；回測頁的「現行規則」＝持倉閘門＋HYBRID＋持倉上限
- 正式持倉也以次日開盤價記錄進出場（`pending_entry`／`pending_exit`）；沒有 `trigger_date` 的舊平倉紀錄是當日收盤價，不回頭改
- 實驗室（`backtest_entry_lab.py`、`backtest_breakout_lab.py`、`backtest_condition_universe.py`、`backtest_market_exit.py`、
  `backtest_signal_lab.py`）也都呼叫引擎，只負責產生訊號；同一批訊號在回測頁和實驗室的統計必須相同（`tests/test_entry_lab.py` 把關）
- **「現行規則」的成績只有一個**：依當時每日報告的訊號計算（`backtest.CURRENT`）。大盤轉弱比較用現在的規則與名單回頭重算，
  偏樂觀，不稱「現行規則」。spec 見 `docs/superpowers/specs/2026-12-23-strategy-engine-rules-design.md`

### 規則只寫在一個地方

選股門檻、交易成本、HYBRID 出場參數與持倉上限都在 `scripts/rules.py`，每日掃描、正式持倉、回測、實驗室都讀它；
網頁的現行規則文字由 `docs/rules.json` 帶入（`build_docs.py` 每日產生）。

- 使用端寫 `rules.XXX`，不要 `from rules import XXX`，也不要另立同名常數；`tests/test_no_hardcoded_rules.py` 會擋
- 改門檻等於改策略，先跟使用者確認；改完重產 `docs/rules.json`，只往後生效
- 網站有兩份名單，條件不同：今日行動清單 `in_action_list()`、正式持倉閘門 `passes_gate()`

### 歷史報告不得事後改寫（前視偏差）

`daily_reports/*/summary.json` 是回測的訊號來源，內容必須是**當日掃描產出**（或補建時以截至當日
資料計算的結果）。規則或演算法改了只往後生效，不可用事後資料重算後覆寫舊報告——否則回測會讀到
當天不可能知道的資訊。

- 前例：`patch_cv_history.py`（已刪除，2026-05-10 `a5f7aaf34`）以事後資料重算 CV 覆寫 262 份歷史報告，
  隔日 `adc7426d6` 又據此把歷史 BUY 降為 HOLD；以現行規則重建的行動清單因此在覆寫期勝率 75%，
  即時期僅 47%。兩者造成的改寫已由 `scripts/restore_cv_asof.py` 撤銷（只還原其後未再被改過的欄位）
- docs 頁面同理：`docs/YYYYMMDD.json` 的 trend_analysis／product_mix／signalFlips 讀最新個股資料，
  只在當日重算；歷史日沿用當時的值（`build_docs.build_daily_payload(frozen=...)`）。
  2026-11 前每天重算全部歷史頁，已由 `scripts/restore_docs_asof.py` 自 git 歷史還原，無當日值者移除
- 可以：當日重跑覆蓋當日報告、以截至當日的資料補建／重建歷史（`scan_as_of.py`）、
  更正股票代號或名稱誤植（只改受影響欄位，並在 commit 說明）
- 把關：`tests/test_history_immutable.py` 在 PR 擋下更動或刪除舊 `summary.json` 原有內容（新增欄位可以）。
  正當更正在 commit 訊息加一行 `更正歷史報告：20260511 20260512 原因`。直接推 main 不跑測試，擋不到；
  docs 頁面也不在檢查範圍

### 回測價格：含息還原價（自算）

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

### FinMind 額度用完的備援

`datafeed.finmind_fetch` 在所有金鑰額度用完或 IP 被封時自動改抓：個股日 K → Yahoo（缺日以證交所／櫃買每日
行情補上）、指數與三大法人 → 證交所／櫃買（`scripts/official_feed.py`）；`price_adjust.fetch_events` 的除權息與
分割 → Yahoo。欄位與 FinMind 相同，呼叫端不必處理。

- 新增抓取一律走 `finmind_fetch`，不要直接用 `DataLoader`，否則沒有備援
- 用過備援時 `datafeed.fallback_note()` 會回說明文字，產生頁面資料的腳本要寫進 `source_note`
- 測試一律不連網（`tests/conftest.py` 擋住官方網站）

---

## 每日掃描排程

| 觸發 | 時間（台灣） | 行為 |
|------|-------------|------|
| Apps Script（`gas/dispatch.gs`）→ `workflow_dispatch`，`auto=true` | 週一～五 20:15～20:45 | 主排程；休市日跳過 |
| GitHub `schedule`（`17 14 * * 1-5`） | 22:17（實際常延遲數小時） | 備援；當日報告已存在則跳過 |
| 手動 Run workflow（`auto` 不勾） | 任意 | 一律執行；資料非當日會中止，休市日補跑須勾 `allow_stale` |

- **不以 GitHub schedule 當主排程**：2026-09～10 實測每天延遲 5～9 小時；`workflow_dispatch` 是即時的
- **不早於 20:00**：FinMind 官方更新時間為日 K 17:30、PER 18:00、個股法人買賣表 20:00。
  `fetch_chip_data` 拿不到當日法人資料時會默默沿用前一日，跑太早不會報錯
- **資料新鮮度檢查**（`daily_scan.check_freshness`）：加權指數最新 K 棒非當日即中止；掃完後
  K 棒或法人資料為當日的個股不足 8 成也中止（`exit 1`，不 commit，備援排程會再試）。
  個別股票法人資料落後者清空籌碼，不沿用前一日。前例：20261023 與前一日價格完全相同、
  20261104 有 77/105 檔籌碼停在前一日
- 外部排程早於 20:00 觸發（`auto=true` 且 UTC 未滿 12 點）時 check job 直接跳過
- 備援 run 若延遲跨過 UTC 午夜，`TODAY` 會變隔日，check job 會跳過當日掃描，不會產出錯日期的報告
- **漏跑自動補建**：每次觸發都先檢查前一交易日有無報告，缺則由 `backfill` job 以
  `scripts/scan_as_of.py` 補建（只補前一個交易日；週報不補）

---

## 正二＋短線模擬交易

`scripts/paper_trading.py` 於每日掃描中執行，輸出 `paper_trading/README.md`（GitHub 上直接閱讀）與
`state.json`。**不放進 `docs/`**（使用者要求不上靜態網站）。進出場規則見該檔 docstring。

- 已結束的交易不重算；改規則只往後生效
- 當日行情用證交所／櫃買的每日收盤行情頁（`fetch_quotes`，動能雷達的 `data/radar_cache` 也用同一來源）。
  不可用 `openapi.twse.com.tw`：當晚仍是前一交易日的資料，2026-12 前雷達快取因此上市與上櫃錯開一天
- 與 `daily_reports/positions.json`（網站上的建議持倉）各自獨立

---

## 專案結構

```
stock_research/
├── app.py                 # Streamlit UI
├── gemini_writer.py       # Gemini 文字生成模組（Claude 不直接生成文字）
├── daily_reports/         # 每日掃描 JSON 輸出
├── docs/                  # GitHub Pages 靜態頁面
├── gas/                   # Google Apps Script
└── .github/workflows/     # CI/CD 自動掃描
```

---

## 開發邊界說明

- `docstring` / 程式碼說明文件 → **Claude 撰寫**（屬於程式邏輯說明）
- 報告內文、市場分析、個股敘述 → **Gemini 生成**
- 架構圖、流程規劃、資料結構設計 → **Claude 負責**

---

## 網頁上線流程

**改動 `docs/` 底下的頁面後，先在本機驗證，再開 PR 合併。**

- 本機預覽：`python -m http.server 8766 --directory docs`，瀏覽器開 `http://localhost:8766`
- 驗證範圍：改到的按鈕實際點過、圖表有正常渲染、console 無錯誤
- 確認無誤後開 PR，合併到 main 即由 GitHub Pages 部署

> 早期用 `docs/preview.html`（index.html 的線上沙盒副本）做測試版，
> 已於 2026-07-26 廢除：兩檔需手動保持同步，容易發生只改其中一檔、
> 另一檔把修正蓋回去的情形。改為本機驗證。

---

## 寫程式的原則

雲端 session 讀不到使用者本機的全域規則，所以這裡保留一份精簡版。小事自行判斷，不必全套照做。

- **先想清楚**：動手前先用自己的話複述目標和假設；有更簡單的做法就直說。可逆的事自己決定、做完再說明理由；直接推 main、合併 PR、刪資料、對外發訊息、付款、產品方向先問使用者，已約定條件且符合的除外
- **只寫需要的**：用最少的程式碼解決問題，功能、抽象、設定選項、錯誤處理都要對得上實際需求
- **先減後加**：先刪掉這次會碰到的檔案裡的死碼（先確認沒有其他地方引用，含 workflow 和動態呼叫），再寫新功能，沿用現有風格。刪死碼和順手修的相關問題各自獨立 commit，其餘每一行改動都對得回需求
- **以驗證收尾**：先列邏輯步驟和各步的驗證方式；修 bug 先寫出能重現的測試，做到 `python -m pytest -q` 通過為止
- 符合 PEP 8；用命名和結構讓程式自己說明，註解只留給改不了的外部限制（套件、系統、資料來源的怪行為），用中文寫
- 新功能先寫明目標、範圍、不做什麼、驗收條件，跟使用者確認後才寫程式
- 有 `mattpocock-skills` 時：釐清需求用 `grilling`，寫功能／修 bug 用 `tdd`，除錯用 `diagnosing-bugs`，審查用 `code-review`
- 這是公開 repo：金鑰、帳密、Cookies、真實持股只放環境變數或本機，commit 前檢查差異裡沒有這些內容
