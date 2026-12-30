---
paths:
  - "gemini_writer.py"
  - "agents/**"
  - "macro/**"
  - "scripts/enrich_product_mix.py"
  - "scripts/fundamental_homework.py"
  - "scripts/scan_one_stock.py"
  - "scripts/weekly_summary.py"
  - "tests/test_gemini_writer.py"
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

## 開發邊界說明

- `docstring` / 程式碼說明文件 → **Claude 撰寫**（屬於程式邏輯說明）
- 報告內文、市場分析、個股敘述 → **Gemini 生成**
- 架構圖、流程規劃、資料結構設計 → **Claude 負責**
