---
name: verify-docs
description: 在真的瀏覽器操作 docs/ 網頁（台股族群掃描網站）並留下截圖證據。改動 docs/ 的頁面、docs/assets 或 scripts/build_docs.py 後、開 PR 前使用；要確認某個頁面功能是否正常時也用。
---

# 驗證 docs/ 網頁

`drive.py` 每次執行都自己開伺服器（隨機埠，內容是**這個 checkout** 的 `docs/`）、開無頭瀏覽器、照步驟操作、存證據、全部關掉。可以同時跑好幾個，也不會碰到使用者開著的 8766 預覽。

## 啟動

在 repo 或 worktree 根目錄，每次開新 shell 先定義：

```bash
v() { ~/.local/share/uv/tools/scrapling/bin/python .claude/skills/verify-docs/drive.py "$@"; }
```

用 scrapling 的 Python 是因為 `playwright` 只裝在那裡；沒有對應的 Chromium 時會自動改用已安裝的 Chrome。

## 檢查環境

```bash
v doctor
```

印出 repo 路徑、分支、commit、`docs/` 未提交的改動、最新兩個資料日。先確認路徑和改動就是要驗證的那一份。

## 操作

1. 讀 [features/README.md](features/README.md)，找出改動碰到的每個功能。
2. 跑那些功能檔裡的全部指令，再為這次改動的行為加一組步驟。改到的每個按鈕都點過才算完成。
3. 用 Read 打開截圖看版面：`PASS` 只代表步驟成立且沒有錯誤，版面跑掉、數字不合理要用眼睛看。

```
v run <證據名稱> <docs/ 底下的路徑> '<步驟>' '<步驟>' … [--allow <文字>]
```

| 步驟 | 作用 |
|------|------|
| `click:選擇器` | 點擊 |
| `fill:選擇器=>值`、`press:選擇器=>Enter`、`select:選擇器=>值` | 輸入、按鍵、選下拉選單 |
| `see:選擇器`、`see:選擇器=>文字` | 等到看得見（且含該文字），並捲到該處 |
| `gone:選擇器` | 等到消失 |
| `wrote:動作=>文字` | 假後端收到這個寫入（`add`、`remove`、`dispatch`） |
| `shot:名稱` | 截圖並存無障礙樹；結尾一定會自動存 `final` |

選擇器是 Playwright 語法，優先用 id 和 `role=button[name="…"]`。找不到名稱時先跑一次不帶步驟的 `run`，看 `final.aria.txt`。

console 錯誤、頁面例外、HTTP 4xx/5xx 都會讓結果變成 `FAIL`（離開碼 1）。`--allow` 只用在情境本來就會產生的錯誤，例如查一檔不存在的股票。

## 證據

存在 `logs/verify/<時間>-<名稱>/`（不進版控）：`result.json`（commit、步驟、問題、後端寫入）、截圖、`*.aria.txt`；失敗時另有 `failure.png`。

- 證明要包含動作和結果：動作後用 `see` 等一個**動作前不成立**的狀態。拿不準就拿掉動作再跑一次，應該要 `FAIL`。
- 會寫入的按鈕加 `wrote`，不能只看畫面提示。
- 回報時附上證據資料夾路徑和沒驗證到的部分。

## 後端是假的

自選清單、⚙ 觸發掃描、產生功課都走同一個 Apps Script，它連著使用者真實的自選清單和 GitHub Actions。`drive.py` 一律攔下，改用記憶體裡的假清單（起始為 2330、2454），其他對外寫入直接擋掉並判 `FAIL`。所以這裡**證明不了** Apps Script 本身（`scripts/watchlist.gs`、`gas/dispatch.gs`）正常，改到它們時要明講。

## 清理

沒有東西要關：瀏覽器和伺服器隨指令結束，證據會留著。
