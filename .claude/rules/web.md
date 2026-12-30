---
paths:
  - "docs/**/*.html"
  - "docs/assets/**"
  - "scripts/build_docs.py"
---

## 網頁上線流程

**改動 `docs/` 底下的頁面後，先在本機驗證，再開 PR 合併。**

- 本機預覽：`python -m http.server 8766 --directory docs`，瀏覽器開 `http://localhost:8766`
- Claude 用 `verify-docs` skill 驗證並留下截圖；人工看用下面的預覽
- 驗證範圍：改到的按鈕實際點過、圖表有正常渲染、console 無錯誤
- 確認無誤後開 PR，合併到 main 即由 GitHub Pages 部署

> 早期用 `docs/preview.html`（index.html 的線上沙盒副本）做測試版，
> 已於 2026-07-26 廢除：兩檔需手動保持同步，容易發生只改其中一檔、
> 另一檔把修正蓋回去的情形。改為本機驗證。
