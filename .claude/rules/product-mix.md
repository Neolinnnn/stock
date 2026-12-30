---
paths:
  - "scripts/enrich_product_mix.py"
  - "scripts/company_filings.py"
  - "scripts/scan_one_stock.py"
  - "scripts/fundamental_homework.py"
  - "tests/test_company_filings.py"
  - "tests/test_enrich_product_mix.py"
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
