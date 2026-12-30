# 多代理分析

每日一頁的規則評分：總覽看大盤與族群，個股明細看單檔的評分、走勢圖與外電。

## Sub-features

- `agents-overview`：今日總覽。
- `agents-search`：在個股明細用代號或名稱跳到該檔。
- `agents-date`、`agents-next`：◀ ▶ 或下拉選單切換日期。

## How to get to it (user POV)

- 首頁點「🤖 多代理分析」，或直接打開 `agents/`。
- 以 `agents/#<族群>/<代號>` 直接打開某一檔。

## Driving it with drive.py

Preconditions: 2330 在最新一天的名單裡；`PREV` 是 `docs/agents/dates.json` 的第二個日期。

- **從首頁進入。**

```bash
v run agents-entry index.html 'see:#page-daily' 'click:role=link[name=/多代理分析/]' 'see:#overview'
```

- **搜尋個股與走勢圖。**

```bash
v run agents-search agents/ 'see:#overview' 'click:text="個股明細"' 'fill:#h-search=>2330' 'press:#h-search=>Enter' 'see:#shead=>2330' 'see:#chart-slot svg'
```

- **前一日。** 換到前一天的頁面，頁首日期跟著變。

```bash
v run agents-date agents/ 'see:#overview' 'click:#d-prev' "see:#n-date=>$PREV"
```

- **後一日。** 從前一天的頁面按 ▶ 回到最新一天，到了之後 ▶ 停用。

```bash
v run agents-next "agents/${PREV//-/}.html" "see:#n-date=>$PREV" 'click:#d-next' 'see:#d-next:disabled'
```

- **深連結。**

```bash
v run agents-link 'agents/#AI%20ASIC%2FIP/2330' 'see:#shead=>2330'
```

## Gotchas

- 搜尋框只在「個股明細」檢視看得到，在總覽 `fill` 會逾時。
- 日期清單和首頁不完全相同，以 `docs/agents/dates.json` 為準。
- `docs/agents/<日期>.html` 是每天各自產生的歷史頁，改版型只影響之後產生的頁面；舊頁的分析內容不要改（`.claude/rules/history.md`）。
