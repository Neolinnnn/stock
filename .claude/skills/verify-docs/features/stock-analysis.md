# 個股分析

輸入代號或名稱，看單一個股的報價、K 線、技術指標、老王燈號與基本面圖表。

## Sub-features

- `stock-search`：打代號或名稱，從下拉挑選或按 Enter。
- `stock-link`：網址帶 `?stock=2330` 直接打開該檔。
- `stock-fund`：月營收、EPS、三率、產銷四個基本面分頁。
- `stock-missing`：查不到時顯示明確訊息。

## How to get to it (user POV)

- 首頁點「🔍 個股分析」後搜尋。
- 打開 `?stock=<代號>` 的連結（多代理分析頁會連過來）。
- 自選清單點股票名稱，見 [自選清單](watchlist.md)。

## Driving it with drive.py

Preconditions: `docs/stocks/2330.json` 存在，`9999.json` 不存在。

- **搜尋。** 用名稱挑選，標題變成該檔，K 線畫出來。

```bash
v run stock-search index.html 'see:#page-daily' 'click:#nav-stock' 'fill:#stock-input=>台積' 'click:#stock-dd >> text=2330' 'see:#sp-header=>2330' 'see:#sp-dash canvas'
```

- **深連結與基本面。** 每個分頁各有自己的圖。

```bash
v run stock-link 'index.html?stock=2330' 'see:#sp-header=>2330' 'see:#fund-revenue canvas' 'click:text="EPS"' 'see:#fund-eps canvas' 'shot:eps' 'click:text="三率"' 'see:#fund-margins canvas' 'shot:margins' 'click:role=button[name=/產銷/]' 'see:#fund-product-mix'
```

- **查無此股。** 404 是預期的。

```bash
v run stock-missing index.html 'see:#page-daily' 'click:#nav-stock' 'fill:#stock-input=>9999' 'press:#stock-input=>Enter' 'see:#sp-status=>找不到 9999' --allow 9999.json
```

## Gotchas

- K 線圖來自 unpkg.com 的 `lightweight-charts`，沒有網路時圖表會全部失敗，不是頁面改壞。
- `see:…canvas` 只證明圖有建立，線條是否正確要看截圖。
