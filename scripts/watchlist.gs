/**
 * 台股自選清單 — Google Apps Script Web App backend
 * Setup: replace SPREADSHEET_ID below with your Google Sheets ID.
 * Deploy: Extensions → Apps Script → Deploy → New deployment
 *         Type: Web app | Execute as: Me | Who has access: Anyone
 *
 * 另需設定 GitHub token（供網頁觸發 Actions 用，避免 token 落在瀏覽器）：
 *   專案設定 → 指令碼屬性 → 新增 GH_TOKEN = <fine-grained PAT>
 *   權限範圍：Neolinnnn/stock 的 Actions: Read & Write
 *
 * 買賣紀錄（網頁「我的持倉」）另需設定通關碼，未設定時一律拒絕存取：
 *   專案設定 → 指令碼屬性 → 新增 TRADE_PASSCODE = <自訂，至少 10 個字元>
 *   紀錄存在同一份試算表的 trades 工作表，第一次使用時自動建立。試算表請勿開放「知道連結的人」檢視。
 */

const SPREADSHEET_ID = '1Nkcun6gcxMZk-6gqYGJJVSRuT_Q_hJvR-7WX6AE8cxM';
const SHEET_NAME     = 'watchlist';
// Pages 以 docs/ 為發佈根目錄，網址不含 /docs
const PAGES_BASE     = 'https://neolinnnn.github.io/stock';
const MAX_STOCKS     = 50;

// 允許由網頁觸發的 workflow 白名單。此端點對外公開（Who has access: Anyone），
// 不加白名單等於把任意 workflow 的觸發權開放給知道網址的人。
const GH_REPO           = 'Neolinnnn/stock';
const ALLOWED_WORKFLOWS = ['daily_scan.yml', 'scan_one.yml', 'homework_one.yml'];
const DISPATCH_MIN_GAP_SEC = 60;   // 同一 workflow 兩次觸發的最小間隔

function doGet(e) {
  try {
    const action = (e && e.parameter && e.parameter.action) || 'list';
    if (action === 'list') return handleList();
    return jsonResp({ error: 'unknown_action' });
  } catch (err) {
    return jsonResp({ error: err.message || 'server_error' });
  }
}

function doPost(e) {
  try {
    let body;
    try { body = JSON.parse(e.postData.contents); } catch { return jsonResp({ error: 'invalid_json' }); }
    if (body.action === 'add')      return handleAdd(body.id);
    if (body.action === 'remove')   return handleRemove(body.id);
    if (body.action === 'dispatch') return handleDispatch(body.workflow, body.inputs);
    if (String(body.action).indexOf('trade_') === 0) return handleTrade(body);
    return jsonResp({ error: 'unknown_action' });
  } catch (err) {
    return jsonResp({ error: err.message || 'server_error' });
  }
}

function handleList() {
  const rows = getRows();
  if (!rows.length) return jsonResp({ stocks: [], updated_at: new Date().toISOString() });

  const twse = fetchTWSE();
  const scan = fetchLatestScan();

  const stocks = rows.map(({ id, added_at }) => {
    const t = twse[id] || {};
    const s = scan[id]  || {};
    return {
      id,
      name:       t.name      || s.name  || id,
      added_at,
      price:      t.price      !== undefined ? t.price      : '',
      change_pct: t.change_pct !== undefined ? t.change_pct : '',
      rsi:        s.rsi       || '',
      ret20:      s.ret20     || '',
      signal:     s.signal    || '',
      chip_total: s.chipTotal || '',
    };
  });

  return jsonResp({ stocks, updated_at: new Date().toISOString() });
}

function handleAdd(id) {
  if (!id) return jsonResp({ error: 'missing_id' });
  id = String(id).trim();
  const rows = getRows();
  if (rows.length >= MAX_STOCKS)           return jsonResp({ error: 'limit_reached' });
  if (rows.find(r => r.id === id))         return jsonResp({ error: 'duplicate' });

  const twse = fetchTWSE();
  if (!twse[id]) return jsonResp({ error: 'not_found' });

  getSheet().appendRow([id, new Date().toISOString().slice(0, 10)]);
  return jsonResp({ ok: true, id, name: twse[id].name });
}

function handleRemove(id) {
  if (!id) return jsonResp({ error: 'missing_id' });
  id = String(id).trim();
  const sheet = getSheet();
  const data  = sheet.getDataRange().getValues();
  for (let i = data.length - 1; i >= 1; i--) {
    if (String(data[i][0]) === id) {
      sheet.deleteRow(i + 1);
      return jsonResp({ ok: true });
    }
  }
  return jsonResp({ error: 'not_found' });
}

/**
 * 代網頁觸發 GitHub Actions。token 只存在這裡的指令碼屬性，不進瀏覽器。
 * neolinnnn.github.io 是所有 Pages 專案共用的單一 origin，token 若放在
 * localStorage，同源任何頁面（含第三方 CDN 腳本）都讀得到，而 workflow
 * 執行時帶著 9 組 repo secrets。
 */
function handleDispatch(workflow, inputs) {
  if (ALLOWED_WORKFLOWS.indexOf(workflow) === -1) return jsonResp({ error: 'workflow_not_allowed' });

  const token = PropertiesService.getScriptProperties().getProperty('GH_TOKEN');
  if (!token) return jsonResp({ error: 'token_not_configured' });

  // 節流：此端點公開，避免被反覆呼叫而燒掉 Actions 額度
  const cache = CacheService.getScriptCache();
  const key   = 'dispatch_' + workflow;
  if (cache.get(key)) return jsonResp({ error: 'rate_limited' });

  const payload = { ref: 'main' };
  if (inputs && Object.keys(inputs).length) payload.inputs = inputs;

  const res = UrlFetchApp.fetch(
    `https://api.github.com/repos/${GH_REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: 'post',
      contentType: 'application/json',
      headers: { Accept: 'application/vnd.github+json', Authorization: `Bearer ${token}`,
                 'X-GitHub-Api-Version': '2022-11-28' },
      payload: JSON.stringify(payload),
      muteHttpExceptions: true,
    }
  );

  const code = res.getResponseCode();
  if (code === 204) {
    cache.put(key, '1', DISPATCH_MIN_GAP_SEC);
    return jsonResp({ ok: true });
  }
  return jsonResp({ error: 'dispatch_failed', status: code,
                    detail: String(res.getContentText()).slice(0, 200) });
}

// ── 買賣紀錄 ────────────────────────────────────────────────────────────────

const TRADE_SHEET = 'trades';
const TRADE_COLS  = ['trade_id', 'stock_id', 'name', 'list_date', 'exit_rule',
                     'buy_date', 'buy_price', 'shares', 'sell_date', 'sell_price'];
const PASSCODE_MIN_LEN = 10;

/**
 * 端點網址是公開的，持股屬個人資料，所以讀和寫都要通關碼；只走 POST，通關碼不會出現在網址。
 * 每個動作成功後都回傳完整清單，前端不必再抓一次。
 */
function handleTrade(body) {
  const pass = PropertiesService.getScriptProperties().getProperty('TRADE_PASSCODE') || '';
  if (pass.length < PASSCODE_MIN_LEN) return jsonResp({ error: 'passcode_not_configured' });
  if (body.passcode !== pass) {
    Utilities.sleep(1000);   // 拖慢猜測
    return jsonResp({ error: 'bad_passcode' });
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const sheet = getTradeSheet();
    const rows  = readTrades(sheet);
    const idx   = rows.findIndex(r => r.trade_id === body.trade_id);
    let error = '';
    if (body.action === 'trade_buy') {
      // 同一個 trade_id 已存在＝前一次其實有寫入、只是回應沒收到，重送不重複記
      if (idx === -1) error = tradeBuy(sheet, rows.length, body);
    } else if (body.action === 'trade_sell') {
      error = idx === -1 ? 'not_found' : tradeSell(sheet, idx, rows[idx], body);
    } else if (body.action === 'trade_delete') {
      if (idx === -1) error = 'not_found'; else sheet.deleteRow(idx + 2);
    } else if (body.action !== 'trade_list') {
      error = 'unknown_action';
    }
    if (error) return jsonResp({ error });
    SpreadsheetApp.flush();
    return jsonResp({ ok: true, trades: readTrades(sheet).filter(t => t.trade_id) });
  } finally {
    lock.releaseLock();
  }
}

function tradeBuy(sheet, count, b) {
  if (!/^[0-9a-f-]{36}$/.test(b.trade_id))              return 'invalid_trade_id';
  if (!/^[0-9]{4,6}[A-Z]?$/.test(b.stock_id))           return 'invalid_stock_id';
  if (!/^TP\d{1,2}_SL\d{1,2}$/.test(b.exit_rule))       return 'invalid_exit_rule';
  if (!isPastDate(b.buy_date))                          return 'invalid_date';
  if (!isPrice(b.buy_price))                            return 'invalid_price';
  if (b.shares && !(Number.isInteger(b.shares) && b.shares > 0)) return 'invalid_shares';
  // 開頭是 = + - @ 的文字會被試算表當成公式
  const name = String(b.name || '').replace(/^[=+\-@]+/, '').slice(0, 20);
  const listDate = /^\d{8}$/.test(b.list_date) ? b.list_date : '';
  sheet.getRange(count + 2, 1, 1, TRADE_COLS.length).setNumberFormat('@').setValues([[
    b.trade_id, b.stock_id, name, listDate, b.exit_rule,
    b.buy_date, String(b.buy_price), b.shares ? String(b.shares) : '', '', '']]);
  return '';
}

// 已賣出的也可以再送一次，用來更正賣出價或日期
function tradeSell(sheet, idx, row, b) {
  if (!isPastDate(b.sell_date) || b.sell_date < row.buy_date) return 'invalid_date';
  if (!isPrice(b.sell_price))                                 return 'invalid_price';
  sheet.getRange(idx + 2, TRADE_COLS.indexOf('sell_date') + 1, 1, 2)
    .setNumberFormat('@').setValues([[b.sell_date, String(b.sell_price)]]);
  return '';
}

function isPrice(v) { return typeof v === 'number' && isFinite(v) && v > 0 && v < 100000; }

function isPastDate(s) {
  return /^\d{4}-\d{2}-\d{2}$/.test(s) && !isNaN(new Date(s).getTime())
    && s <= Utilities.formatDate(new Date(), 'Asia/Taipei', 'yyyy-MM-dd');
}

function getTradeSheet() {
  const book = SpreadsheetApp.openById(SPREADSHEET_ID);
  let sheet = book.getSheetByName(TRADE_SHEET);
  if (!sheet) {
    sheet = book.insertSheet(TRADE_SHEET);
    sheet.getRange(1, 1, 1, TRADE_COLS.length).setValues([TRADE_COLS]);
  }
  return sheet;
}

// 一律存成純文字並讀顯示值：否則試算表會把日期轉成 Date、把 0050 轉成 50
function readTrades(sheet) {
  return sheet.getDataRange().getDisplayValues().slice(1).map(r => {
    const t = {};
    TRADE_COLS.forEach((c, i) => { t[c] = r[i]; });
    ['buy_price', 'shares', 'sell_price'].forEach(c => { t[c] = t[c] === '' ? null : Number(t[c]); });
    return t;
  });
}

// ── Helpers ────────────────────────────────────────────────────────────────

function getSheet() {
  const sheet = SpreadsheetApp.openById(SPREADSHEET_ID).getSheetByName(SHEET_NAME);
  if (!sheet) throw new Error('sheet_not_found');
  return sheet;
}

function getRows() {
  const data = getSheet().getDataRange().getValues();
  return data.slice(1).filter(r => r[0]).map(r => ({ id: String(r[0]), added_at: String(r[1]) }));
}

function fetchTWSE() {
  try {
    const res = UrlFetchApp.fetch(
      'https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL',
      { muteHttpExceptions: true }
    );
    if (res.getResponseCode() !== 200) return {};
    const arr = JSON.parse(res.getContentText());
    const map = {};
    arr.forEach(item => {
      const id      = item.Code;
      const closing = parseFloat((item.ClosingPrice || '').replace(/,/g, '')) || null;
      const changeStr = (item.Change || '').trim();
      const change    = parseFloat(changeStr);
      const prev      = (closing !== null && !isNaN(change)) ? closing - change : null;
      const pct       = (prev !== null && prev !== 0) ? +((change / prev) * 100).toFixed(2) : '';
      map[id] = { name: item.Name || id, price: closing, change_pct: pct };
    });
    return map;
  } catch { return {}; }
}

function fetchLatestScan() {
  try {
    const dRes = UrlFetchApp.fetch(`${PAGES_BASE}/dates.json`, { muteHttpExceptions: true });
    if (dRes.getResponseCode() !== 200) return {};
    const dates = JSON.parse(dRes.getContentText());
    if (!dates || !dates.length || typeof dates[0] !== 'string') return {};

    const sRes = UrlFetchApp.fetch(`${PAGES_BASE}/${dates[0]}.json`, { muteHttpExceptions: true });
    if (sRes.getResponseCode() !== 200) return {};
    const data = JSON.parse(sRes.getContentText());

    const map = {};
    (data.stocks || []).forEach(s => {
      map[s.id] = { name: s.name, rsi: s.rsi, ret20: s.ret20, signal: s.signal, chipTotal: s.chipTotal };
    });
    return map;
  } catch { return {}; }
}

function jsonResp(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

const ALERT_EMAIL = 'neo_lin@gemteks.com';

function sendAlertEmail() {
  const rows = getRows();
  if (!rows.length) return;

  const scan = fetchLatestScan();

  const alertIds = rows.filter(({ id }) => {
    const s = scan[id] || {};
    return s.signal && s.signal !== '' && s.signal !== '—';
  });

  if (!alertIds.length) return;

  const twse = fetchTWSE();

  const alerts = alertIds.map(({ id }) => {
    const s = scan[id] || {};
    const t = twse[id] || {};
    return { id, name: t.name || s.name || id, signal: s.signal, rsi: s.rsi, ret20: s.ret20, chipTotal: s.chipTotal };
  });

  const today   = Utilities.formatDate(new Date(), 'Asia/Taipei', 'yyyy-MM-dd');
  const subject = `[台股自選] ${alerts.length} 檔出現訊號 ${today}`;
  const body    = '自選清單中以下股票今日出現訊號：\n\n' +
    alerts.map(a =>
      `• ${a.id} ${a.name} — 訊號 ${a.signal}，RSI ${a.rsi || '—'}，20日 ${a.ret20 != null && a.ret20 !== '' ? Number(a.ret20).toFixed(1) + '%' : '—'}，法人合計 ${a.chipTotal || '—'} 張`
    ).join('\n');

  GmailApp.sendEmail(ALERT_EMAIL, subject, body);
}
