# 功能地圖

操作 `docs/` 前先看這裡，再照對應的功能檔執行。`v` 的定義見 [SKILL.md](../SKILL.md)。

## 共同前提

- `v doctor` 印出的路徑是要驗證的 checkout。
- 首頁的步驟一律先 `see:#page-daily`：資料載入完才會切到今日掃描，太早點分頁會被拉回來（已知缺陷，2026-12-30）。
- 範例中的 `$PREV` 是 `v doctor` 印出的第二個資料日，寫成 `2026-12-28` 的格式。

## 功能

- [今日掃描](daily-scan.md)：首頁、切換日期、觸發掃描
- [個股分析](stock-analysis.md)：搜尋、深連結、K 線與基本面圖
- [自選清單](watchlist.md)：新增、移除、跳到個股
- [策略回測](backtest.md)：切換訊號來源、期間、出場方式
- [多代理分析](agents.md)：總覽、個股明細、切換日期

## 還沒有功能檔的頁面

改到這些頁面時先跑這裡的指令，再加上改動的步驟；成為常改的頁面就寫成功能檔。

```bash
v run weekly index.html 'see:#page-daily' 'click:#nav-weekly' 'see:#page-weekly=>上週名單對帳'
v run lab index.html 'see:#page-daily' 'click:#nav-lab' 'click:#lab-filters button:has-text("突破")' 'see:#lab-filters [aria-pressed=true]=>突破'
v run homework 'homework.html?sid=2330' 'see:#rev-chart canvas' 'see:#margin-chart canvas'
v run homework-generate 'homework.html?sid=1101' 'click:#btn-gen' 'see:#gen-status=>已觸發' 'wrote:dispatch=>homework_one' --allow homework/1101.json
v run radar radar.html 'gone:#loading' 'see:#main svg, #main canvas, #main table'
v run laowang laowang.html 'see:#tbody tr.row' 'fill:#q=>2330' 'see:#tbody tr.row=>2330' 'click:text="命中率計分板"' 'see:#score-overall'
```

## 功能檔格式

一段說明後接四個標題：`Sub-features`、`How to get to it (user POV)`、`Driving it with drive.py`、`Gotchas`。只寫使用者看得到的行為、穩定的選擇器和可觀察的結果。
