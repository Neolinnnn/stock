---
paths:
  - "scripts/tdcc_holders.py"
  - "scripts/verify_holders.py"
  - "scripts/build_docs.py"
  - "docs/assets/dashboard.js"
  - "data/holders/**"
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
