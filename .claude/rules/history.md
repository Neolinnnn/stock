---
paths:
  - "daily_reports/**"
  - "docs/2*.json"
  - "scripts/daily_scan.py"
  - "scripts/scan_as_of.py"
  - "scripts/build_docs.py"
  - "scripts/rebuild_daily_payload.py"
  - "scripts/restore_*.py"
  - "tests/test_history_immutable.py"
---

## 歷史報告不得事後改寫（前視偏差）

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
