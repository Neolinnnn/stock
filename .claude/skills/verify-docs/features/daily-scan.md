# 今日掃描

首頁顯示最新一個交易日的大盤、強勢族群、熱力圖與行動清單，可以切換到以前的日期。

## Sub-features

- `daily-open`：打開首頁就是最新資料日。
- `daily-date`：用 ◀ ▶ 或下拉選單換日期，整頁換成那天的資料。
- `daily-heatmap`：熱力圖可切換漲跌／老王燈號。
- `daily-trigger`：⚙ 確認後觸發雲端掃描。

## How to get to it (user POV)

- 打開網站首頁。
- 在其他分頁點「今日掃描」。

## Driving it with drive.py

Preconditions: `PREV` 設為 `v doctor` 印出的第二個資料日。

- **切換日期。** 掃描日期卡片從最新日變成 `$PREV`，▶ 回到最新日後停用；第二條改用下拉選單。

```bash
v run daily-date index.html 'see:#page-daily' 'click:#btn-prev' "see:.card:has(.card-title:text-is(\"掃描日期\"))=>$PREV" 'shot:prev' 'click:#btn-next' 'see:#btn-next[disabled]'
v run daily-select index.html 'see:#page-daily' "select:#date-select=>${PREV//-/}" "see:.card:has(.card-title:text-is(\"掃描日期\"))=>$PREV"
```

- **熱力圖。** 截圖中的色塊由漲跌改成燈號配色。

```bash
v run daily-heatmap index.html 'see:#sector-heatmap' 'shot:before' 'click:role=button[name="老王燈號"]' 'see:#sector-heatmap'
```

- **回到首頁。** 從別的分頁點回來。

```bash
v run daily-back index.html 'see:#page-daily' 'click:#nav-lab' 'gone:#page-daily' 'click:#nav-daily' 'see:#page-daily'
```

- **觸發掃描。** 確認視窗會自動按確定，假後端收到 `daily_scan.yml`。

```bash
v run daily-trigger index.html 'see:#page-daily' 'click:#btn-scan' 'wrote:dispatch=>daily_scan.yml'
```

## Gotchas

- 頁面其他地方也會出現前一日的日期（「對比 …」），只看 `#page-daily` 含有日期不算證明，要看掃描日期卡片。
- 熱力圖的切換沒有文字狀態可以等，要比較 `before.png` 和 `final.png`。
