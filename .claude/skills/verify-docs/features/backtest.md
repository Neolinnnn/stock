# 策略回測

比較各種出場方式在不同期間的勝率與報酬，並列出逐筆交易。

## Sub-features

- `bt-source`：訊號來源切換「全部 BUY 訊號」／「只進今日行動清單」。
- `bt-period`：近 1 個月到近 3 年。
- `bt-combo`：點一列出場方式，上方摘要和下方交易明細一起換。

## How to get to it (user POV)

- 首頁點「📊 策略回測」，或直接打開 `backtest.html`。

## Driving it with drive.py

Preconditions: 無。

- **從首頁進入。**

```bash
v run bt-entry index.html 'see:#page-daily' 'click:#nav-backtest' 'see:#combo-grid tr'
```

- **切換來源與期間。** 選中的按鈕改變，數字跟著換（比較兩張截圖）。

```bash
v run bt-switch backtest.html 'see:#hero' 'shot:before' 'click:role=button[name="只進今日行動清單"]' 'see:#source-tabs .active=>只進今日行動清單' 'click:role=button[name="近12個月"]' 'see:#period-tabs .active=>近12個月' 'see:#hero'
```

- **切換出場方式。** 點最後一列，摘要標題變成「目前所選」，內容是該出場方式。

```bash
v run bt-combo backtest.html 'see:#hero' 'shot:before' 'click:#combo-grid tr[onclick] >> nth=-1' 'see:#hero-title=>目前所選' 'see:#hero' 'shot:after' 'see:#trade-sections'
```

## Gotchas

- 數字每週由回測重算，不要把某個勝率寫進步驟。
- 改到計算邏輯時，畫面正常不代表數字正確；那屬於 `python -m pytest -q` 和 `.claude/rules/backtest.md` 的範圍。
