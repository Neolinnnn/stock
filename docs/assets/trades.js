/* 我的持倉：記錄自己實際買進的個股、提示出場、統計實際勝率。
   紀錄存在 Google 試算表（scripts/watchlist.gs 的 trade_* 動作，需通關碼），不進 repo。
   出場規則的數字來自 scripts/rules.py → docs/rules.json；判斷與回測引擎 scripts/engine.py 相同，
   由 tests/test_trades_js.py 逐日比對，改一邊要一起改。
   會用到 index.html 的 APPS_SCRIPT_URL、RULES、DATES、fetchJSON、escHtml、showToast、goToStock、closePM。 */

// ── 計算（不碰畫面，測試直接呼叫）──────────────────────────────────────────────

/* 一筆未賣出的交易目前該怎麼做。
   bars：docs/stocks/<id>.json 的 ohlcv；latest：最近一次掃描日 YYYY-MM-DD。
   state：sell（已觸發）／hold（續抱）／wait（買進後還沒有收盤資料）／stale（資料沒更新，不判斷）。 */
function tradeSignal(trade, bars, latest, maxHold){
  const [, tp, sl] = trade.exit_rule.match(/^TP(\d+)_SL(\d+)$/).map(Number);
  const buy = trade.buy_price;
  const out = {state:'hold', target:buy*(1+tp/100), stop:buy*(1-sl/100), days:0, reason:null, trigger:null,
               close:null, last:null, jump:null};
  // 停牌或缺價的日子不算交易日，與引擎相同
  const rows = bars.date.map((d,i)=>({d, c:bars.close[i]})).filter(r=>r.c>0);
  if(!rows.length) return {...out, state:'stale'};
  const end = rows[rows.length-1];
  out.close = end.c; out.last = end.d;
  // 買進日早於最早的 K 棒：檔案只留最近 90 個交易日，必定已超過持有上限
  if(rows[0].d > trade.buy_date && rows.length >= maxHold) return {...out, state:'sell', reason:'MAX', days:rows.length};
  for(let i=0; i<rows.length; i++){
    if(rows[i].d <= trade.buy_date) continue;   // 買進隔天起才判斷
    out.days++;
    // 超過漲跌幅上限的跳空＝分割、減資等；價格沒有還原，停損停利價會失真
    if(i && Math.abs(rows[i].c/rows[i-1].c-1) > 0.11) out.jump = rows[i].d;
    out.reason = rows[i].c >= out.target ? 'TP' : rows[i].c <= out.stop ? 'SL' : out.days >= maxHold ? 'MAX' : null;
    if(out.reason) return {...out, state:'sell', trigger:rows[i].d};
  }
  if(end.d < latest) out.state = 'stale';
  else if(!out.days) out.state = 'wait';
  return out;
}

const tradeNet = (buy, price, cost) => (price/buy-1)*100 - cost;   // 扣來回成本後的報酬（%）

/* 勝率只算已賣出的；賺賠以扣完成本判定。 */
function tradeStats(trades, cost){
  const rets = trades.filter(t=>t.sell_price).map(t=>tradeNet(t.buy_price, t.sell_price, cost));
  const n = rets.length, wins = rets.filter(r=>r>0).length;
  return {n, wins, winRate:n?wins/n:null, avg:n?rets.reduce((a,b)=>a+b,0)/n:null, open:trades.length-n};
}

// ── 後端 ──────────────────────────────────────────────────────────────────────

const TRADE_PASS_KEY = 'stock-trade-pass';
const TRADE_ERRORS = {
  bad_passcode:'通關碼不正確', passcode_not_configured:'Apps Script 尚未設定 TRADE_PASSCODE（至少 10 個字元）',
  unknown_action:'Apps Script 還是舊版，請貼上新程式碼並重新部署', invalid_date:'日期不正確：不可晚於今天，賣出不可早於買進',
  invalid_price:'價格不正確', invalid_shares:'股數要是正整數', not_found:'找不到這筆紀錄，可能已在別的裝置刪除',
};
let TRADES = null, _trLast = null;

function _trPass(){ try{ return localStorage.getItem(TRADE_PASS_KEY)||''; }catch{ return ''; } }
function _trSetPass(v){ try{ v ? localStorage.setItem(TRADE_PASS_KEY, v) : localStorage.removeItem(TRADE_PASS_KEY); }catch{} }

// 成功時更新 TRADES；失敗時拋出可直接顯示的訊息
async function tradeApi(action, data={}, passcode=_trPass()){
  let r;
  try{
    r = await (await fetch(APPS_SCRIPT_URL, {method:'POST', body:JSON.stringify({action, passcode, ...data})})).json();
  }catch{ throw new Error('連線失敗，請再試一次'); }
  if(!r.ok) throw Object.assign(new Error(TRADE_ERRORS[r.error] || `失敗：${r.error}`), {code:r.error});
  _trSetPass(passcode);
  TRADES = r.trades;
}

// ── 表單 ──────────────────────────────────────────────────────────────────────

const _trToday = () => new Date().toLocaleDateString('sv-SE', {timeZone:'Asia/Taipei'});   // YYYY-MM-DD

/* fields：[{k, label, type, value, attrs}]；submit(values) 失敗要拋錯，訊息顯示在表單內。
   還沒輸入過通關碼時自動多一欄。 */
function _trForm(title, meta, fields, button, submit){
  if(!_trPass()) fields = [...fields, {k:'passcode', label:'通關碼（只需輸入一次）', type:'password', attrs:'required autocomplete="current-password"'}];
  document.getElementById('pm-title').textContent = title;
  document.getElementById('pm-meta').textContent = meta;
  document.getElementById('pm-body').innerHTML = `<form class="tr-form">
    ${fields.map(f=>`<label>${f.label}<input name="${f.k}" type="${f.type}" value="${escHtml(f.value??'')}" ${f.attrs||''}></label>`).join('')}
    <div class="tr-err" role="alert"></div><button class="btn-primary">${button}</button></form>`;
  document.getElementById('pm-overlay').style.display = 'flex';
  document.body.style.overflow = 'hidden';
  const form = document.querySelector('#pm-body form');
  form.onsubmit = async e => {
    e.preventDefault();
    const btn = form.querySelector('button'), err = form.querySelector('.tr-err');
    btn.disabled = true; err.textContent = '';
    try{
      await submit(Object.fromEntries(new FormData(form)));
      closePM();
      if(CUR_PAGE==='trades') renderTrades();
    }catch(ex){
      // 存著的通關碼已失效（後端換過）：清掉並補上輸入欄，已填的內容保留
      if(ex.code==='bad_passcode' && !form.passcode){
        _trSetPass('');
        err.insertAdjacentHTML('beforebegin', '<label>通關碼<input name="passcode" type="password" required></label>');
      }
      err.textContent = ex.message; btn.disabled = false;
    }
  };
}

const _trPriceField = value => ({k:'price', label:'成交價', type:'number', value, attrs:'required min="0.01" step="0.01" inputmode="decimal"'});
const _trDateField = (min='') => ({k:'date', label:'成交日期', type:'date', value:_trToday(), attrs:`required max="${_trToday()}" min="${min}"`});

function openBuy(id, name, price, listDate){
  if(!RULES.my_exit){ showToast('出場規則載入失敗，請重新整理'); return; }
  const trade_id = crypto.randomUUID();   // 送出失敗重按時沿用同一個，後端不會重複記
  _trForm(`買進 ${id} ${name}`, `只做紀錄，不會下單。出場規則：${RULES.my_exit.text}。`,
    [_trPriceField(price||''), _trDateField(), {k:'shares', label:'股數（選填）', type:'number', attrs:'min="1" step="1" inputmode="numeric"'}],
    '記錄買進', async v => {
      await tradeApi('trade_buy', {trade_id, stock_id:id, name, list_date:listDate, exit_rule:RULES.my_exit.id,
        buy_price:Number(v.price), buy_date:v.date, shares:v.shares?Number(v.shares):null}, v.passcode||undefined);
      showToast(`✓ 已記錄 ${id} 買進 ${v.price}，可到「我的持倉」查看`);
    });
}

function openSell(tradeId){
  const t = TRADES.find(x=>x.trade_id===tradeId);
  const s = _trLast && _trLast[tradeId];
  _trForm(`賣出 ${t.stock_id} ${t.name}`, `買進 ${t.buy_price}（${t.buy_date}）。只做紀錄，不會下單。`,
    [_trPriceField(t.sell_price||(s&&s.close)||''), {..._trDateField(t.buy_date), value:t.sell_date||_trToday()}], '記錄賣出', async v => {
      await tradeApi('trade_sell', {trade_id:tradeId, sell_price:Number(v.price), sell_date:v.date}, v.passcode||undefined);
      showToast(`✓ 已記錄 ${t.stock_id} 賣出 ${v.price}`);
    });
}

async function deleteTrade(tradeId){
  const t = TRADES.find(x=>x.trade_id===tradeId);
  if(!confirm(`刪除 ${t.stock_id} ${t.name}（${t.buy_date} 買進 ${t.buy_price}）？\n刪除後不計入勝率，無法復原。`)) return;
  try{ await tradeApi('trade_delete', {trade_id:tradeId}); renderTrades(); }
  catch(ex){ showToast(`❌ ${ex.message}`); }
}

// ── 分頁 ──────────────────────────────────────────────────────────────────────

async function loadTrades(){
  const el = document.getElementById('page-trades');
  if(!_trPass()) return _trAskPass('');
  el.innerHTML = '<div id="loading">載入中…</div>';
  try{ await tradeApi('trade_list'); }
  catch(ex){
    if(ex.code==='bad_passcode'){ _trSetPass(''); return _trAskPass(ex.message); }
    el.innerHTML = `<div class="error-box"><span>❌</span>${escHtml(ex.message)}<br><br><button class="btn-primary" onclick="loadTrades()">重試</button></div>`;
    return;
  }
  await renderTrades();
}

function _trAskPass(msg){
  const el = document.getElementById('page-trades');
  el.innerHTML = `<div class="card" style="max-width:380px"><form class="tr-form">
    <label>輸入通關碼查看持倉（Apps Script 的 TRADE_PASSCODE，這台裝置只需輸入一次）
    <input name="passcode" type="password" required autocomplete="current-password"></label>
    <div class="tr-err" role="alert">${escHtml(msg)}</div><button class="btn-primary">查看</button></form></div>`;
  const form = el.querySelector('form');
  form.onsubmit = async e => {
    e.preventDefault();
    const btn = form.querySelector('button'); btn.disabled = true;
    try{ await tradeApi('trade_list', {}, form.passcode.value); await renderTrades(); }
    catch(ex){ form.querySelector('.tr-err').textContent = ex.message; btn.disabled = false; }
  };
}

const _trPct = (v, d=1) => v==null ? '—' : `${v>0?'+':v<0?'−':''}${Math.abs(v).toFixed(d)}%`;
const _trCls = v => v==null ? '' : v>=0 ? 'up' : 'dn';
const _TR_WHY = {TP:'收盤達停利價', SL:'收盤跌破停損價', MAX:'已抱滿持有上限'};

// 一筆持倉的操作提示：[文字, 顏色]
function _trAdvice(s, latest){
  if(!s) return ['⚠️ 讀不到這檔的股價，今天不判斷', 'var(--yellow)'];
  // 觸發日早於最近一次掃描＝規則上的賣出日已過，但還沒記錄賣出
  if(s.state==='sell') return [`🔔 ${s.trigger===latest?'下一個交易日開盤賣出':'已過賣出時點，尚未記錄賣出'}：${_TR_WHY[s.reason]}${s.trigger?`（${s.trigger} 收盤觸發）`:''}`,
    s.reason==='TP' ? 'var(--green)' : 'var(--red)'];
  if(s.state==='stale') return [`⚠️ 股價停在 ${s.last||'—'}，沒有更新，今天不判斷`, 'var(--yellow)'];
  if(s.state==='wait') return ['⏳ 買進後還沒有新的收盤資料，下次掃描後開始判斷', 'var(--sub)'];
  return [`✋ 續抱：停損停利都還沒觸發（第 ${s.days}／${RULES.my_exit.max_hold} 個交易日）`, 'var(--blue)'];
}

async function renderTrades(){
  const el = document.getElementById('page-trades');
  if(!RULES.my_exit){ el.innerHTML = '<div class="error-box"><span>❌</span>出場規則載入失敗，請重新整理</div>'; return; }
  const cost = RULES.cost_pct, latest = fmtDate(DATES[0]);
  const open = TRADES.filter(t=>!t.sell_price), closed = TRADES.filter(t=>t.sell_price);
  const sig = {};
  await Promise.all(open.map(async t=>{
    try{ sig[t.trade_id] = tradeSignal(t, (await fetchJSON(`./stocks/${t.stock_id}.json`)).ohlcv, latest, RULES.my_exit.max_hold); }catch{}
  }));
  _trLast = sig;
  const ret = t => t.sell_price ? tradeNet(t.buy_price, t.sell_price, cost)
    : sig[t.trade_id]?.close ? tradeNet(t.buy_price, sig[t.trade_id].close, cost) : null;
  // 有填股數才顯示金額
  const money = (t, r) => t.shares && r!=null ? `（${r<0?'−':'+'}${Math.abs(Math.round(t.buy_price*t.shares*r/100)).toLocaleString()} 元）` : '';
  const link = t => `<a href="#" style="color:inherit" onclick="goToStock('${escHtml(t.stock_id)}');return false;">${escHtml(t.stock_id)} ${escHtml(t.name)}</a>`;
  const st = tradeStats(TRADES, cost);
  const openRets = open.map(ret).filter(r=>r!=null);
  const openAvg = openRets.length ? openRets.reduce((a,b)=>a+b,0)/openRets.length : null;

  // 要賣的排前面，其餘依買進日新到舊
  open.sort((a,b)=>(sig[b.trade_id]?.state==='sell')-(sig[a.trade_id]?.state==='sell') || b.buy_date.localeCompare(a.buy_date));
  closed.sort((a,b)=>b.sell_date.localeCompare(a.sell_date));

  el.innerHTML = `
  <div class="tr-tiles">
    <div class="card"><span>實際勝率（已賣出）</span><b>${st.n?(st.winRate*100).toFixed(0)+'%':'—'}</b><span>${st.wins} 勝 ${st.n-st.wins} 敗</span></div>
    <div class="card"><span>平均報酬（已賣出）</span><b class="${_trCls(st.avg)}">${_trPct(st.avg)}</b><span>${st.n} 筆，已扣成本</span></div>
    <div class="card"><span>持有中</span><b>${st.open}</b><span>不計入勝率</span></div>
    <div class="card"><span>持有中平均損益</span><b class="${_trCls(openAvg)}">${_trPct(openAvg)}</b><span>以最新收盤估，已扣成本</span></div>
  </div>
  <div class="section-title">持有中（${open.length} 檔次）</div>
  <div style="font-size:12px;color:var(--sub);margin:-6px 0 10px;line-height:1.7">出場規則：${escHtml(RULES.my_exit.text)}。每天掃描後以收盤價判斷，不是盤中提醒。股價未還原除權息，除息當天跌幅會算進損益。</div>
  ${open.length?`<div class="action-grid">${open.map(t=>{
    const s = sig[t.trade_id], [text, color] = _trAdvice(s, latest), r = ret(t);
    const cell = (label, v, cls='') => `<div class="ac-price-item"><span class="ac-price-lbl">${label}</span><span class="ac-price-val ${cls}">${v}</span></div>`;
    return `<div class="action-card" style="border-left-color:${color}">
      <div class="ac-head"><span class="ac-name" style="font-size:16px">${link(t)}</span>
        <span class="ac-sig ${_trCls(r)}">${_trPct(r)}${money(t, r)}</span></div>
      <div style="font-size:12px;font-weight:600;color:${color};padding:6px 9px;background:var(--inset);border-radius:5px;margin-bottom:9px">${text}</div>
      ${s&&s.jump?`<div style="font-size:12px;color:var(--yellow);margin-bottom:9px">⚠️ ${s.jump} 股價跳動超過漲跌幅上限，可能是分割或減資，上面的提示和損益不可靠，請自行核對</div>`:''}
      <div class="ac-prices">${cell('買進價', t.buy_price)}${cell(`收盤 ${s&&s.last?s.last.slice(5):''}`, s&&s.close||'—')}
        ${s?cell('停利價', s.target.toFixed(2),'up')+cell('停損價', s.stop.toFixed(2),'dn'):''}${cell('買進日', t.buy_date)}${t.shares?cell('股數', t.shares.toLocaleString()):''}</div>
      <div class="tr-act"><button class="btn-primary" onclick="openSell('${escHtml(t.trade_id)}')">賣出</button>
        <button class="btn-remove" onclick="deleteTrade('${escHtml(t.trade_id)}')">刪除紀錄</button></div>
    </div>`;}).join('')}</div>`
    :'<div class="card" style="color:var(--sub)">目前沒有持股。到「今日掃描」的今日行動清單按「＋ 買進」，就會出現在這裡。</div>'}
  <div class="section-title" style="margin-top:20px">已賣出（${closed.length} 筆）</div>
  ${closed.length?`<div class="card" style="overflow-x:auto"><table>
    <tr><th>個股</th><th>買進</th><th>賣出</th><th>報酬（扣成本）</th><th></th></tr>
    ${closed.map(t=>{ const r = ret(t); return `<tr><td>${link(t)}</td>
      <td>${t.buy_price}<br><span style="color:var(--sub);font-size:11px">${escHtml(t.buy_date)}</span></td>
      <td>${t.sell_price}<br><span style="color:var(--sub);font-size:11px">${escHtml(t.sell_date)}</span></td>
      <td class="${_trCls(r)}">${_trPct(r)}${money(t, r)}</td>
      <td style="white-space:nowrap"><button class="btn-remove" onclick="openSell('${escHtml(t.trade_id)}')">更正</button>
        <button class="btn-remove" onclick="deleteTrade('${escHtml(t.trade_id)}')">刪除</button></td></tr>`; }).join('')}
  </table></div>`:'<div class="card" style="color:var(--sub)">賣出後會列在這裡，並計入實際勝率。</div>'}
  <div style="margin-top:10px;font-size:11px;color:var(--sub)"><button class="date-nav" onclick="loadTrades()">↻ 重新整理</button>
    <button class="date-nav" onclick="_trSetPass('');TRADES=null;loadTrades()">清除這台裝置的通關碼</button></div>`;
}
