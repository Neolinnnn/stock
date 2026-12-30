# 自選清單

使用者自己維護的股票清單，顯示每檔最新掃描的收盤、訊號、燈號和與前一天的差異。

## Sub-features

- `watch-list`：列出清單與今日變化。
- `watch-add`：輸入代號新增；重複會被擋下。
- `watch-remove`：按 ✕ 移除。
- `watch-open`：點股票名稱跳到個股分析。

## How to get to it (user POV)

- 首頁點「⭐ 自選清單」。

## Driving it with drive.py

Preconditions: 假後端起始清單是 2330、2454，每次執行都重來。

- **新增與移除。** 2317 出現後再消失，兩次寫入都送到後端。

```bash
v run watch-edit index.html 'see:#page-daily' 'click:#nav-watchlist' 'see:#page-watchlist table=>2454' 'fill:#wl-input=>2317' 'click:role=button[name="＋ 新增"]' 'see:#page-watchlist table=>2317' 'wrote:add=>2317' 'shot:added' 'click:role=button[name="移除 2317"]' 'gone:role=button[name="移除 2317"]' 'wrote:remove=>2317'
```

- **重複新增。** 提示「已在清單中」。

```bash
v run watch-duplicate index.html 'see:#page-daily' 'click:#nav-watchlist' 'see:#page-watchlist table=>2330' 'fill:#wl-input=>2330' 'press:#wl-input=>Enter' 'see:text=已在清單中'
```

- **跳到個股。**

```bash
v run watch-open index.html 'see:#page-daily' 'click:#nav-watchlist' 'click:#page-watchlist a:has-text("2454")' 'see:#sp-header=>2454'
```

## Gotchas

- 清單是假的，真實後端的驗證範圍見 SKILL.md「後端是假的」。
- 新增一檔沒有 `docs/stocks/<代號>.json` 的股票會接著觸發單檔掃描（`wrote:dispatch=>scan_one.yml`），並出現 404，需要 `--allow <代號>.json`。
