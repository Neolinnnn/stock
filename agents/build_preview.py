"""
把 pipeline 產出的 analysis_<date>.json 渲染成自包含、資料驅動的 HTML 介面。

資料直接內嵌進 HTML（file:// 可直接開，免後端、免 CORS）。
介面：預設「今日總覽」（大盤結論、外電重點、族群一覽）；「個股明細」由上往下為
族群 → 個股清單 → 編號卡片，卡片樣式沿用主站個股分析（docs/assets/dashboard.css）。

用法：
    python agents/build_preview.py                 # 取最新 analysis_*.json → preview/
    python agents/build_preview.py --date 20260605
    python agents/build_preview.py --docs          # → docs/agents/（靜態網址）

輸出：
    preview/族群分析台_<date>.html   單檔自包含（走勢圖內嵌，file:// 可直接開）
    docs/agents/<date>.html          每日永久網址
    docs/agents/index.html           指向最新一日（內容同上）
    docs/agents/charts/<date>.json   走勢圖資料（非同步載入，減少首屏體積）
    docs/agents/dates.json           歷史日期索引
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "agents" / "output"
PREVIEW_DIR = ROOT / "preview"
DOCS_DIR = ROOT / "docs" / "agents"
_KEEP_DAYS = 90        # docs/agents 歷史頁保留天數（每天約 300KB HTML + 360KB 圖表）

_ASSETS = ("theme.css", "dashboard.css", "theme.js")
_ASSET_TAGS = """<link rel="stylesheet" href="../assets/theme.css">
<link rel="stylesheet" href="../assets/dashboard.css">
<script src="../assets/theme.js"></script>
"""

_HTML = r"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>多代理分析 __DATE__ · 台股研究</title>
<meta name="description" content="__DATE__ 台股族群多代理分析：18 族群逐檔技術／基本／籌碼面評分與部位建議。改寫自 TradingAgents。">
<meta name="theme-color" content="#0b0e14">
<meta property="og:type" content="website">
<meta property="og:title" content="多代理分析 __DATE__">
<meta property="og:description" content="多代理（技術／基本／總經／籌碼）逐檔評分與部位建議。">
<meta name="twitter:card" content="summary">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><text y='52' font-size='52'>🤖</text></svg>">
<link rel="stylesheet" href="../assets/theme.css">
<link rel="stylesheet" href="../assets/dashboard.css">
<script src="../assets/theme.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font-size:14px;line-height:1.6;-webkit-font-smoothing:antialiased;
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang TC','Noto Sans TC','Microsoft JhengHei',sans-serif}
header{background:var(--header);backdrop-filter:blur(10px);position:sticky;top:0;z-index:50;border-bottom:1px solid var(--border);
padding:12px 24px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
header h1{font-size:17px;font-weight:700;background:linear-gradient(90deg,var(--accent),var(--accent2));
-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
header .back{color:var(--sub);text-decoration:none;font-size:13px}header .back:hover{color:var(--text)}
nav{display:flex;gap:4px}
nav a{color:var(--sub);text-decoration:none;padding:5px 13px;border-radius:8px;font-size:13px;white-space:nowrap}
nav a:hover{background:var(--card-hover);color:var(--text)}
nav a[aria-current]{background:linear-gradient(135deg,var(--accent),var(--accent2));color:#fff}
.date-picker{display:flex;align-items:center;gap:8px}
.date-picker label{font-size:12px;color:var(--sub)}
select,.hsearch{background:var(--inset);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 8px;font:inherit;font-size:12px}
.date-nav{background:var(--raise);border:1px solid var(--border);color:var(--text);border-radius:5px;padding:4px 9px;cursor:pointer;font-size:12px}
.date-nav:hover:enabled{background:var(--accent);color:#fff;border-color:var(--accent)}.date-nav:disabled{opacity:.4;cursor:default}
main{padding:14px 24px;max-width:1400px;margin:0 auto}
.notice{background:var(--card-hover);border-left:3px solid var(--yellow);padding:7px 14px;border-radius:0 8px 8px 0;margin-bottom:12px;font-size:13px}
.section-title{font-size:15px;font-weight:700;margin:0 0 8px;padding-left:11px;position:relative}
.section-title::before{content:'';position:absolute;left:0;top:3px;bottom:3px;width:3px;border-radius:2px;background:linear-gradient(180deg,var(--accent),var(--accent2))}
.pos{color:var(--green)}.neg{color:var(--red)}.neu{color:var(--yellow)}.up{color:var(--up)}.dn{color:var(--dn)}
body:not(.ov) #overview,body.ov #stock,body.ov .ms-state{display:none}
.empty{color:var(--sub);font-size:13px;padding:24px;text-align:center}
footer{text-align:center;color:var(--sub);font-size:11px;padding:20px 24px;border-top:1px solid var(--border);margin-top:20px}
table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}
th{background:var(--inset);color:var(--sub);font-weight:500;text-align:left;padding:6px 10px;border-bottom:1px solid var(--border);white-space:nowrap}
td{padding:7px 10px;border-bottom:1px solid var(--line)}
td a{color:var(--text);text-decoration:none}td a:hover{color:var(--accent);text-decoration:underline}
.n{text-align:right;white-space:nowrap}
/* 今日總覽 */
.verdict{background:var(--card);border:1px solid var(--border);border-left:4px solid var(--yellow);border-radius:12px;padding:8px 16px;margin-bottom:12px}
.verdict.v-bear{border-left-color:var(--red)}.verdict.v-bull{border-left-color:var(--green)}
.verdict h2{font-size:18px;line-height:1.4}
.facts{display:flex;flex-wrap:wrap;gap:2px 20px;font-size:13px;color:var(--sub)}.facts b:not([class]){color:var(--text)}
.ov-grid{display:grid;grid-template-columns:1.05fr 1fr;gap:16px;align-items:start}.ov-grid>*{min-width:0}
.panel{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:12px 16px}
.panel td,.panel th{padding:4px 8px}.panel>p{font-size:11px;color:var(--sub);margin-top:6px}
.ov-ev{padding:6px 0;border-bottom:1px solid var(--line);line-height:1.5}.ov-ev:last-child{border-bottom:none}
.ov-ev>a{color:var(--text);font-size:14px;font-weight:600;text-decoration:none}.ov-ev>a:hover{color:var(--accent);text-decoration:underline}
.ov-ev p{font-size:12.5px;color:var(--sub)}
.news-meta{font-size:11px;color:var(--sub);display:flex;gap:4px 6px;align-items:center;margin-top:2px;flex-wrap:wrap}
.ev-impact{font-size:11px;font-weight:600;padding:1px 7px;border-radius:4px;white-space:nowrap;background:var(--raise);color:var(--sub)}
.imp-bull{background:rgba(46,204,113,.15);color:var(--green)}.imp-bear{background:rgba(231,76,60,.15);color:var(--red)}
.t-warn{background:rgba(241,177,67,.16);color:var(--yellow)}
.chip{font-size:11px;padding:0 7px;border-radius:4px;background:var(--raise);color:var(--text);text-decoration:none;white-space:nowrap}a.chip:hover{color:var(--accent)}
/* 個股明細 */
.sbar{display:flex;gap:10px;align-items:center;margin-bottom:10px;flex-wrap:wrap}.sbar .section-title{margin:0}
.hsearch{width:200px;padding:6px 10px;font-size:13px}
.pills{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.pills a{border:1px solid var(--border);background:var(--inset);color:var(--text);border-radius:20px;padding:3px 12px;font-size:12px;text-decoration:none;white-space:nowrap}
.pills a:hover{border-color:var(--border-strong)}
.pills a[aria-current]{border-color:var(--accent);background:rgba(61,139,253,.15)}.pills b{margin-left:5px;font-variant-numeric:tabular-nums}
.synth{font-size:13px;color:var(--sub);margin-bottom:8px;display:flex;flex-wrap:wrap;gap:2px 16px}.synth b{color:var(--text)}
#stock-list tr{cursor:pointer}#stock-list tbody tr:hover td,#stock-list tr.on td{background:var(--raise)}
#stock-list tr.on td:first-child{box-shadow:inset 3px 0 var(--accent)}
.sc{display:flex;align-items:center;gap:8px;justify-content:flex-end}.sc .bar{max-width:90px}.sc b{min-width:38px;text-align:right}
.shead{display:flex;align-items:baseline;gap:4px 10px;flex-wrap:wrap;padding:18px 0 12px;scroll-margin-top:48px}
.shead h2{font-size:20px;font-weight:700}.shead span{font-size:13px;color:var(--sub)}
.shead a{font-size:13px;color:var(--blue);text-decoration:none}.shead a:hover{text-decoration:underline}
.shead .flip{margin-left:auto;display:flex;gap:14px}
#stock .grid{padding:12px 0}.stack{display:grid;gap:12px;min-width:0}#stock .qval{font-size:19px}
.sum{font-size:14px;margin-bottom:10px}
.chart{position:relative}.chart svg{display:block;width:100%;height:210px}.chart path{vector-effect:non-scaling-stroke}
.chart .lg{font-size:12px;color:var(--sub);display:flex;gap:4px 14px;margin:6px 0 10px;flex-wrap:wrap}.chart .lg b{color:var(--text)}
.pts{list-style:none}.pts li{padding:4px 0 4px 16px;position:relative}.pts li::before{content:"▸";position:absolute;left:0}
.news-item{padding:7px 0;border-bottom:1px solid var(--line);font-size:14px}.news-item:last-child{border-bottom:none}
.news-item a{color:var(--text);text-decoration:none}.news-item a:hover{color:var(--accent);text-decoration:underline}
.filings summary{cursor:pointer;font-size:13px;color:var(--sub);padding:6px 0}
.info-box{background:var(--inset);border:1px solid var(--border);border-radius:8px;padding:10px 16px;font-size:12px;color:var(--sub);line-height:1.8}
.info-box summary{cursor:pointer;color:var(--blue);font-size:13px;font-weight:600}
a:focus-visible,button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
@media(max-width:820px){.ov-grid{grid-template-columns:1fr}}
@media(max-width:640px){
  header{padding:8px 12px;gap:6px}header h1{font-size:15px}nav{order:3}
  .date-picker{order:4;margin-left:auto;gap:4px}.date-picker label,.hide-sm{display:none}
  main{padding:12px 10px}.panel{padding:10px}.panel td,.panel th{padding:4px}td,th{padding:7px 6px}
  .pills.secs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}.hsearch{flex:1;width:auto}
  #stock .quotebar{padding:6px}#stock .qval{font-size:16px}.shead{scroll-margin-top:88px}.shead .flip{margin-left:0;width:100%}.sc .bar{display:none}
}
</style></head><body>
<header>
  <h1>🤖 多代理分析</h1>
  __BACK__
  <nav aria-label="檢視"><a id="v-ov" href="#">今日總覽</a><a id="v-st" href="#">個股明細</a></nav>
  <div class="date-picker">
    <button class="date-nav" id="d-prev" aria-label="前一日">◀</button>
    <label for="h-datesel">日期</label><select id="h-datesel"></select>
    <button class="date-nav" id="d-next" aria-label="後一日">▶</button>
  </div>
</header>
<main>
  <div class="notice" id="mainsite"></div>
  <div id="overview"></div>
  <div id="stock" class="sdash"><div class="card" id="stock-list"></div><div id="detail"></div></div>
</main>
<footer>※ 本頁為程式化研究輸出，非投資建議。進場區、停損、目標價與部位比例皆由規則運算產生，未考慮個人財務狀況，投資決策與風險請自行承擔。<br>
資料來源：每日掃描（技術／籌碼）、月營收／EPS／毛利率、國際指標｜分析基準日 <span id="n-date"></span>，頁面產生於 <span id="n-built"></span></footer>
<script>
const DATA = __DATA__;
const CHART_URL = __CHART_URL__;   // null = 走勢圖已內嵌；字串 = 另外非同步載入
const DATES = __DATES__;
const BUILT_AT = "__BUILT_AT__";
let curSec=0, curStk=0, CURSTK=null, CHARTS=null;

// 指標簡寫 → 看得懂的中文名
const LABELS={
  ret_20d:'20日報酬', rsi:'RSI(14)', cv_sharpe:'回測夏普值', signal:'技術訊號',
  rev_month:'營收月份', rev_yoy:'月營收年增', rev_yoy_3m:'近三月年增均值',
  cum_yoy:'累計營收年增', eps_yoy:'最新季EPS年增', gross_margin:'毛利率',
  gm_delta:'毛利率季變動', news_count:'新聞則數（含速報）',
  regime_score:'大盤情緒分數', regime:'大盤狀態', stock_news:'個股新聞數（含速報）',
  '外資':'外資買賣超', '投信':'投信買賣超', '合計':'三大法人合計'};
const UNITS={ret_20d:'%', rev_yoy:'%', rev_yoy_3m:'%', cum_yoy:'%', eps_yoy:'%',
  gross_margin:'%', gm_delta:'pp', '外資':' 張', '投信':' 張', '合計':' 張'};
const COV_LABEL={financials:'財報資料', news:'僅新聞推估', none:'查無資料',
  indicators:'完整指標', basic:'基本價量', chip:'法人籌碼', regime:'大盤 regime'};
const LOTS=new Set(['外資','投信','合計']);
function fmtVal(k,v){
  if(v===null||v===undefined||v==='') return '—';
  if(k==='regime') return (DATA.regime.suggestion||{}).stance||v;
  if(typeof v==='number'){
    const n=LOTS.has(k)?Math.round(v).toLocaleString():v;
    return `${n}${UNITS[k]||''}`;
  }
  return v;
}
// 技術線圖（TradingAgents 技術分析師對應線）：布林帶 + 5/20/60MA + 收盤，純 SVG client 端畫
function sparkSVG(ch){
  if(!ch||!ch.close||ch.close.length<2) return '';
  const c=ch.close, n=c.length, W=560,H=150,P=8;
  const series=[ch.bb_upper,ch.bb_lower,ch.ma5,ch.ma20,ch.ma60].filter(a=>a&&a.length===n);
  let all=c.slice(); series.forEach(a=>all=all.concat(a.filter(x=>x!=null&&x>0)));
  const lo=Math.min(...all), hi=Math.max(...all), rng=(hi-lo)||1;
  const X=i=>P+i*(W-2*P)/(n-1);
  const Y=v=>P+(H-2*P)*(1-(v-lo)/rng);
  const ok=(a,i)=>a&&a[i]!=null&&a[i]>0;
  const path=a=>a?a.map((v,i)=>!ok(a,i)?'':`${(i&&ok(a,i-1))?'L':'M'}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(' '):'';
  let s=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
  // 布林帶：上下軌間填色
  if(ch.bb_upper&&ch.bb_lower&&ch.bb_upper.length===n&&ch.bb_lower.length===n){
    let up=[],dn=[];
    for(let i=0;i<n;i++){ if(ok(ch.bb_upper,i))up.push(`${X(i).toFixed(1)},${Y(ch.bb_upper[i]).toFixed(1)}`); }
    for(let i=n-1;i>=0;i--){ if(ok(ch.bb_lower,i))dn.push(`${X(i).toFixed(1)},${Y(ch.bb_lower[i]).toFixed(1)}`); }
    if(up.length&&dn.length) s+=`<polygon points="${up.concat(dn).join(' ')}" fill="rgba(88,166,255,.07)" stroke="none"/>`;
    s+=`<path d="${path(ch.bb_upper)}" fill="none" stroke="rgba(88,166,255,.45)" stroke-width="1" stroke-dasharray="3,3"/>`;
    s+=`<path d="${path(ch.bb_lower)}" fill="none" stroke="rgba(88,166,255,.45)" stroke-width="1" stroke-dasharray="3,3"/>`;
  }
  if(ch.ma60&&ch.ma60.length===n) s+=`<path d="${path(ch.ma60)}" fill="none" stroke="var(--purple)" stroke-width="1.2" opacity=".85"/>`;
  if(ch.ma20&&ch.ma20.length===n) s+=`<path d="${path(ch.ma20)}" fill="none" stroke="var(--yellow)" stroke-width="1.2" opacity=".9"/>`;
  if(ch.ma5&&ch.ma5.length===n) s+=`<path d="${path(ch.ma5)}" fill="none" stroke="var(--blue)" stroke-width="1.2" opacity=".9"/>`;
  const upTrend=c[n-1]>=c[0], col=upTrend?'var(--up)':'var(--dn)';
  s+=`<path d="${path(c)}" fill="none" stroke="${col}" stroke-width="2"/></svg>`;
  return s;
}
// 走勢圖資料：--docs 版本抽到外部 JSON 非同步載入（省掉首屏 ~65% 的傳輸量）
function chartOf(st){ return (st&&st.chart) || (CHARTS&&CHARTS[st.id]) || null; }
async function ensureCharts(){
  if(CHARTS||!CHART_URL) return;
  try{ const r=await fetch(CHART_URL); CHARTS=await r.json(); }
  catch(e){ CHARTS={}; }
}
function chartBlock(st){
  const ch0=chartOf(st);
  if(!ch0) return `<div class="empty">${CHART_URL&&!CHARTS?'走勢圖載入中…':'（無走勢圖資料）'}</div>`;
  const ch=ch0, ds=ch.dates||[];
  const span=ds.length?`${ds[0]} ~ ${ds[ds.length-1]}`:'';
  const px=v=>v.toLocaleString();
  return `<div class="chart">${sparkSVG(ch)}
    <div class="lg">
      <span class="${ch.close[ch.close.length-1]>=ch.close[0]?'up':'dn'}">— 收盤</span>
      <span style="color:var(--blue)">— 5MA</span>
      <span style="color:var(--yellow)">— 20MA</span>
      <span style="color:var(--purple)">— 60MA</span>
      <span style="color:var(--accent)">┄ 布林帶</span>
      <span>收盤高低 <b>${px(Math.max(...ch.close))}</b>／<b>${px(Math.min(...ch.close))}</b></span>
      <span style="margin-left:auto">${span}（近 ${ch.close.length} 日）</span></div></div>`;
}
const BIAS={bullish:['imp-bull','偏多'],bearish:['imp-bear','偏空']};
function techReportTable(a){
  const rows=(a.tech_report||[]).map(r=>{const [c,l]=BIAS[r.bias]||['','中性'];
    return `<div class="row"><span class="k">${r.indicator}</span><span>${r.reading} <span class="ev-impact ${c}">${l}</span></span></div>`});
  return rows.join('');
}

function scoreClass(v){return v>10?'pos':(v<-10?'neg':'neu')}
const ACTION_TAG={'買進':'g','分批布局':'b','觀望':'y'};
function actionTag(a){return `<span class="tag ${ACTION_TAG[a]||'r'}">${a}</span>`}
const fmtDate=d=>`${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6)}`;

function renderHeader(){
  document.getElementById('n-date').textContent=fmtDate(DATA.date);
  document.getElementById('n-built').textContent=BUILT_AT;
  const ms=DATA.main_site||{};
  document.getElementById('mainsite').innerHTML='<b>本頁是規則評分，尚未通過本站回測標準，「買進／分批布局」不是進場訊號。</b><span class="ms-state"> 主站當日狀態：'
    +(ms.taiex_bull==null?'大盤資料暫缺':ms.taiex_bull?'大盤多頭（加權指數在 MA60 之上）':'大盤偏空（加權指數跌破 MA60），暫停新進場')
    +`・行動清單 ${(ms.action_list||[]).length} 檔。</span>`;

  // 日期切換：DATES 為歷史頁清單（新→舊）
  const sel=document.getElementById('h-datesel');
  const go=d=>{ location.href=`./${d}.html${location.hash}`; };
  sel.onchange=()=>go(sel.value);
  const showDates=opts=>{
    sel.innerHTML=opts.map(d=>`<option value="${d}" ${d===DATA.date?'selected':''}>${fmtDate(d)}</option>`).join('');
    // 清單新→舊：前一日在後一格
    for(const [id,step] of [['d-prev',1],['d-next',-1]]){
      const b=document.getElementById(id), d=opts[opts.indexOf(DATA.date)+step];
      b.disabled=!d; b.onclick=()=>go(d);
    }
  };
  showDates(DATES&&DATES.length?DATES:[DATA.date]);
  // 內嵌清單只到產生頁面當天，之後的日期由 dates.json 補上；單檔預覽（file://）讀不到，沿用內嵌
  if(CHART_URL) fetch('./dates.json',{cache:'no-cache'}).then(r=>r.json()).then(showDates)
    .catch(e=>console.warn('dates.json 載入失敗',e));
}
// 全站個股搜尋（代號或名稱）
function searchJump(box){
  const q=box.value.trim().toLowerCase(); if(!q) return;
  const all=DATA.sectors.flatMap((s,si)=>s.stocks.map((st,ki)=>({si,ki,t:`${st.id} ${st.name}`.toLowerCase()})));
  const hit=all.find(x=>x.t===q)||all.find(x=>x.t.includes(q));
  if(hit) location.hash=hashOf(hit.si,hit.ki);
}
// 標題與說明來自外部新聞和模型輸出，寫進頁面前一律跳脫
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
// 只有族群＝停在個股清單；帶代號＝捲到該檔明細
function hashOf(si,ki){const s=DATA.sectors[si],st=s.stocks[ki];return `#${encodeURIComponent(s.name)}${st?'/'+st.id:''}`}
function chgHtml(v){return v==null?'—':`<span class="${v>0?'up':v<0?'dn':''}">${v>0?'+':''}${v.toFixed(1)}%</span>`}
const IMPACT={bullish:['imp-bull','利多'],bearish:['imp-bear','利空'],neutral:['','中性']};
function impactTag(e,text){const [c,l]=IMPACT[e.impact]||['','未判讀'];
  return `<span class="ev-impact ${c}" title="${l}">${text||l}</span>`}
const EVENTS_FAILED='<div class="neu" style="font-size:13px;padding:2px 0 6px">⚠️ 外電抓取失敗，今日有無重大事件不明。</div>';
// n 為外電編號，總覽左右兩欄靠它對照
function eventsOf(name){return DATA.events.map((e,i)=>({...e,n:i+1})).filter(e=>e.sectors.includes(name))}
function clash(sec){return sec.sector_score>10&&eventsOf(sec.name).some(e=>e.impact==='bearish')}
function eventCard(e,i){
  const chips=e.sectors.map(n=>{const si=DATA.sectors.findIndex(s=>s.name===n);
    return `<a class="chip" href="${hashOf(si)}">${esc(n)}</a>`}).join('');
  return `<div class="ov-ev"><a href="${esc(e.link)}" target="_blank" rel="noopener">${i+1}. ${esc(e.headline)}</a>
    ${e.rationale?`<p>${esc(e.rationale)}</p>`:''}
    <div class="news-meta">${impactTag(e)}${chips||(e.impact?'<span class="chip">全市場</span>':'')}<span>${esc(e.datetime.slice(5))}</span></div></div>`;
}
function renderOverview(){
  const el=document.getElementById('overview'), S=DATA.sectors, ms=DATA.main_site||{}, mk=DATA.market||{};
  if(!S.length){ el.innerHTML='<div class="empty">本日無分析資料（daily_reports 可能尚未產出，或掃描結果為空）</div>'; return; }
  const chg=S.map(s=>s.chg).filter(v=>v!=null), up=chg.filter(v=>v>0).length, dn=chg.filter(v=>v<0).length;
  const breadth=!chg.length?'':dn===S.length?`；${dn} 個族群全數下跌`:up===S.length?`；${up} 個族群全數上漲`:`；族群 ${up} 漲 ${dn} 跌`;
  const state=ms.taiex_bull==null?['','大盤資料暫缺']:ms.taiex_bull?['v-bull','大盤多頭']:['v-bear','大盤偏空，暫停新進場'];
  const num=v=>v==null?'—':Math.round(v).toLocaleString();
  const cnt=k=>DATA.events.filter(e=>e.impact===k).length, nClash=S.filter(clash).length;
  const judged=DATA.events.some(e=>e.impact);
  const ev=DATA.events_failed?'<b class="neu">抓取失敗</b>':!judged?'<b class="neu">未判讀</b>'
    :`<b class="neg">利空 ${cnt('bearish')}</b>・<b class="pos">利多 ${cnt('bullish')}</b>`;
  const rows=S.map((s,i)=>{const top=s.stocks[0];
    return `<tr><td><a href="${hashOf(i)}"><b>${esc(s.name)}</b></a></td><td class="n">${chgHtml(s.chg)}</td>
      <td class="n">${s.sector_score}</td>
      <td>${esc(top.name)} ${top.decision.composite}</td>
      <td>${eventsOf(s.name).map(e=>impactTag(e,'#'+e.n)).join(' ')}${clash(s)?' <span class="ev-impact t-warn">分歧</span>':''}</td></tr>`}).join('');
  el.innerHTML=`<div class="verdict ${state[0]}"><h2>${state[1]}${breadth}</h2><div class="facts">
      <span>加權 <b>${num(mk.taiex)}</b> ${chgHtml(mk.taiex_chg)}</span><span>櫃買 <b>${mk.otc??'—'}</b> ${chgHtml(mk.otc_chg)}</span>
      ${mk.taiex&&mk.ma60?`<span>${mk.taiex<mk.ma60?'低於':'高於'} MA60（${num(mk.ma60)}）</span>`:''}
      <span>國際指標 <b>${(DATA.regime.suggestion||{}).stance||DATA.regime.regime} ${DATA.regime.regime_score}</b></span>
      <span>外電 ${ev}</span><span>行動清單 <b>${(ms.action_list||[]).map(esc).join('、')||'無'}</b></span>
      ${nClash?`<span class="neu">評分偏多但有利空外電：${nClash} 個族群</span>`:''}</div></div>
    <div class="ov-grid"><div class="panel"><div class="section-title">${DATA.events_failed?'外電重點':judged?'外電重點（依對台股影響排序）':'最新外電（判讀失敗，只列標題，未依影響排序）'}</div>${DATA.events_failed?EVENTS_FAILED:DATA.events.map(eventCard).join('')}</div>
    <div class="panel"><div class="section-title">${S.length} 族群一覽（${DATA.stock_count} 檔）</div><table><tr><th>族群</th><th class="n">今日</th><th class="n">評分</th><th>評分最高</th><th>外電</th></tr>${rows}</table>
      <p>評分 −100～+100，高於 10 為偏多。今日＝成員等權平均漲跌。#n 對應外電編號；分歧＝評分偏多但有利空外電。</p></div></div>`;
}
function setView(v){
  document.body.classList.toggle('ov',v==='ov');
  for(const k of ['ov','st']){ const a=document.getElementById('v-'+k);
    if(k===v) a.setAttribute('aria-current','page'); else a.removeAttribute('aria-current'); }
  if(DATA.sectors.length) document.getElementById('v-st').href=hashOf(curSec);
}
function scoreBar(v){
  const col=v>10?'var(--green)':(v<-10?'var(--red)':'var(--yellow)');
  return `<div class="bar"><i style="width:${Math.min(Math.abs(v),100)}%;background:${col}"></i></div>`;
}
// 缺資料的面向已排除在加權外，不顯示分數
function partScore(st,k){return st.decision.weights_used[k]?`<span class="${scoreClass(st.analysts[k].score)}">${st.analysts[k].score}</span>`:'—'}
function renderStocks(){
  const sec=DATA.sectors[curSec], sy=sec.synthesis;
  const pills=DATA.sectors.map((s,i)=>`<a href="${hashOf(i)}" ${i===curSec?'aria-current="true"':''}>${esc(s.name)}<b class="${scoreClass(s.sector_score)}">${s.sector_score}</b></a>`).join('');
  const rows=sec.stocks.map((st,i)=>`<tr class="${i===curStk?'on':''}" onclick="location.hash='${hashOf(curSec,i)}'">
      <td><a href="${hashOf(curSec,i)}" ${i===curStk?'aria-current="true"':''}><b>${esc(st.name)}</b></a> <span class="est">${st.id}</span></td>
      <td class="n hide-sm">${st.price.toLocaleString()}</td><td class="n">${chgHtml(st.chg)}</td>
      <td><div class="sc">${scoreBar(st.decision.composite)}<b class="${scoreClass(st.decision.composite)}">${st.decision.composite}</b></div></td>
      <td class="n hide-sm">${partScore(st,'technical')}</td><td class="n hide-sm">${partScore(st,'fundamental')}</td><td class="n hide-sm">${partScore(st,'sentiment')}</td>
      <td>${actionTag(st.decision.action)}</td></tr>`).join('');
  document.getElementById('stock-list').innerHTML=`
    <div class="sbar"><div class="section-title">選族群與個股</div>
      <input class="hsearch" id="h-search" list="stk-list" placeholder="搜尋代號或名稱" aria-label="搜尋個股" autocomplete="off" onchange="searchJump(this)" onkeydown="if(event.key==='Enter')searchJump(this)">
      <datalist id="stk-list">${DATA.sectors.flatMap(s=>s.stocks.map(st=>`<option value="${st.id} ${esc(st.name)}">${esc(s.name)}</option>`)).join('')}</datalist></div>
    <div class="pills secs">${pills}</div>
    <div class="synth"><span><b>${esc(sec.name)}</b> <span class="${scoreClass(sec.sector_score)}">${sec.verdict} ${sec.sector_score}</span></span>
      ${sy.bull.length?`<span><span class="pos">多方</span> ${sy.bull.join('')}</span>`:''}${sy.bear.length?`<span><span class="neg">空方</span> ${sy.bear.join('')}</span>`:''}</div>
    <table><thead><tr><th>個股</th><th class="n hide-sm">收盤</th><th class="n">今日</th><th class="n">綜合評分</th><th class="n hide-sm">技術</th><th class="n hide-sm">基本</th><th class="n hide-sm">籌碼</th><th>建議行動</th></tr></thead><tbody>${rows}</tbody></table>`;
  const on=document.querySelector('.pills.secs [aria-current]');   // 手機的族群列可橫捲，讓目前族群看得到
  on.parentElement.scrollLeft=on.offsetLeft-on.parentElement.offsetLeft-20;
}
const card=(no,span,title,sub,body)=>`<div class="card ${span}"><h3><span class="no">${no}</span>${title}<span class="sub">${sub}</span></h3>${body}</div>`;
const kv=(k,v)=>`<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`;
const signalRows=a=>Object.entries(a.signals).map(([k,v])=>kv(LABELS[k]||k,fmtVal(k,v))).join('');
const analystSub=a=>`${COV_LABEL[a.coverage]||a.coverage||''}・<span class="${scoreClass(a.score)}">${a.verdict} ${a.score}</span>`;
function renderDetail(){
  const sec=DATA.sectors[curSec], st=sec.stocks[curStk], d=st.decision, A=st.analysts, w=d.weights_used;
  CURSTK=st;
  const q=(k,v,c='')=>`<div class="qcell"><div class="qlab">${k}</div><div class="qval ${c}">${v}</div></div>`;
  const num=v=>v==null?'—':v.toLocaleString();
  const parts=[['technical','技術'],['fundamental','基本'],['sentiment','籌碼']].map(([k,l])=>
    `<div class="barrow"><span class="lab">${l}${w[k]?` ${Math.round(w[k]*100)}%`:''}</span>${w[k]?scoreBar(A[k].score)+`<span class="pct">${A[k].score}</span>`:'<span class="est">缺資料，不計入加權</span>'}</div>`).join('');
  // 個股新聞：公司公告收合另列
  const newsItem=n=>{
    const t=n.link?`<a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>`:esc(n.title);
    return `<div class="news-item">${t}<div class="news-meta">${n.recency?`<span class="ev-impact">${n.recency}</span>`:''}<span>${esc(n.source)}</span><span>${n.datetime||''}</span></div></div>`;
  };
  const articles=st.news.filter(n=>!n.filing), filings=st.news.filter(n=>n.filing);
  const newsHtml=(articles.map(newsItem).join('')||'<div class="note">無近期新聞</div>')
    +(filings.length?`<details class="filings"><summary>公司公告 ${filings.length} 則</summary>${filings.map(newsItem).join('')}</details>`:'');
  const points=(l,c)=>`<ul class="pts ${c}">${l.map(x=>`<li><span style="color:var(--text)">${x}</span></li>`).join('')}</ul>`;
  const evs=eventsOf(sec.name);
  const evHtml=DATA.events_failed?EVENTS_FAILED:evs.map(e=>eventCard(e,e.n-1)).join('')||'<div class="note">外電重點沒有點名本族群，全部外電見今日總覽。</div>';
  const flip=(i,l,r)=>sec.stocks[i]?`<a href="${hashOf(curSec,i)}">${l}${esc(sec.stocks[i].name)}${r}</a>`:'';
  document.getElementById('detail').innerHTML=`
    <div class="shead" id="shead"><h2>${st.id} ${esc(st.name)}</h2><span>${esc(sec.name)}</span>
      <a href="../?stock=${st.id}">完整個股分析 →</a>
      <div class="flip">${flip(curStk-1,'‹ ','')}${flip(curStk+1,'',' ›')}</div></div>
    <div class="quotebar">${q('收盤價',num(st.price))}${q('今日漲跌',chgHtml(st.chg))}${q('綜合評分',d.composite,scoreClass(d.composite))}
      ${q('建議行動',d.action)}${q('進場區',d.entry_zone?d.entry_zone.map(num).join('–'):'—')}${q('停損',num(d.stop_loss))}${q('短期目標',num(d.target_short))}</div>
    <div class="grid">
      <div class="c6 stack">
        ${card('01','','綜合結論',`信心度 ${d.confidence}%`,`<p class="sum">${st.summary_text}</p>${parts}
          ${kv('整體資金上限（非單檔）',d.exposure_pct+'%')}${kv('ATR14',d.atr14??'—')}${kv('風控旗標',d.flags.join('、'))}`)}
        ${card('02','','多方理由','',points(st.debate.bull,'pos'))}
        ${card('03','','空方理由','',points(st.debate.bear,'neg'))}</div>
      ${card('04','c6','技術面',analystSub(A.technical),`<div id="chart-slot">${chartBlock(st)}</div>${techReportTable(A.technical)}${signalRows(A.technical)}`)}
      ${card('05','c6','基本面',analystSub(A.fundamental),signalRows(A.fundamental))}
      <div class="c6 stack">
        ${card('06','','籌碼面',analystSub(A.sentiment),signalRows(A.sentiment))}
        ${card('07','','國際指標','只調整資金上限，不計入評分',signalRows(A.macro))}</div>
      ${card('08','c6','影響本族群的外電','',evHtml)}
      ${card('09','c6','個股近期新聞','',newsHtml)}
    </div>
    <details class="info-box"><summary>指標說明</summary>
      20日報酬＝近 20 交易日漲跌幅｜RSI(14)＝相對強弱，&gt;70 過熱、&lt;30 超賣｜回測夏普值＝每單位風險的報酬，越高越穩｜月營收年增＝最新月營收 YoY｜
      毛利率季變動＝最新季較上季增減，單位為百分點｜大盤情緒分數＝國際指標（−100～+100），外電暫不計入｜買賣超單位為張。<br>
      綜合評分只用有資料的面向加權，缺資料的面向排除後重新分配權重，不當 0 分計；國際指標不進個股加權，只調整整體資金上限與行動門檻。</details>`;
  // 走勢圖若尚未載入，載完後只換掉圖表區塊（避免整頁重繪）
  ensureCharts().then(()=>{
    if(CURSTK!==st) return;
    const slot=document.getElementById('chart-slot');
    if(slot) slot.innerHTML=chartBlock(st);
  });
}
// ── 選取狀態 ⇄ 網址 hash（可分享、可重整、可上一頁）────────────────
function applyHash(){
  // 先切再解碼：族群名可能含「/」（AI ASIC/IP、銅箔/CCL）
  const [secName,stkId]=location.hash.slice(1).split('/').map(decodeURIComponent);
  const si=DATA.sectors.findIndex(s=>s.name===secName);
  if(si<0||!DATA.sectors[si].stocks.length){ setView('ov'); scrollTo(0,0); return; }
  if(stkId||si!==curSec) curStk=Math.max(0,DATA.sectors[si].stocks.findIndex(s=>String(s.id)===stkId));
  curSec=si;
  renderStocks();renderDetail();setView('st');
  if(stkId) document.getElementById('shead').scrollIntoView(); else scrollTo(0,0);
}
window.addEventListener('hashchange',applyHash);

// ── 鍵盤操作：←→ 換族群、/ 搜尋（輸入框中不攔截；↑↓ 留給頁面捲動）──────
document.addEventListener('keydown',e=>{
  if(e.target.tagName==='INPUT'||e.target.tagName==='SELECT'||document.body.classList.contains('ov')) return;
  if(e.metaKey||e.ctrlKey||e.altKey) return;
  const si=curSec+({ArrowRight:1,ArrowLeft:-1}[e.key]||0);
  if(si!==curSec&&DATA.sectors[si]) location.hash=hashOf(si);
  if(e.key==='/'){ e.preventDefault(); document.getElementById('h-search').focus(); }
});

renderHeader();renderOverview();applyHash();
</script></body></html>
"""


def _round_floats(obj, nd: int = 2):
    """遞迴把浮點數收斂到小數 nd 位。

    走勢圖與指標都是雙精度尾數（如 123.45000000000002），對顯示毫無意義，
    卻佔了 JSON 相當比例的體積。
    """
    if isinstance(obj, float):
        return round(obj, nd)
    if isinstance(obj, dict):
        return {k: _round_floats(v, nd) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_floats(v, nd) for v in obj]
    return obj


def _split_charts(data: dict) -> dict[str, dict]:
    """把每檔的 chart 從主資料抽出（就地移除），回傳 {股票代號: chart}。"""
    charts: dict[str, dict] = {}
    for sec in data.get("sectors", []):
        for st in sec.get("stocks", []):
            ch = st.pop("chart", None)
            if ch:
                charts[str(st["id"])] = ch
    return charts


def _prune(keep: int = _KEEP_DAYS) -> None:
    """只保留最近 keep 天的歷史頁與圖表，避免 repo 每年長 70MB+。"""
    pages = sorted(DOCS_DIR.glob("2*.html"), reverse=True)
    for p in pages[keep:]:
        p.unlink(missing_ok=True)
        (DOCS_DIR / "charts" / f"{p.stem}.json").unlink(missing_ok=True)


def _dates_index(latest: str) -> list[str]:
    """docs/agents/ 已存在的分析日期清單（新→舊），供頁面日期下拉使用。"""
    dates = {p.stem for p in DOCS_DIR.glob("2*.html")}
    dates.add(latest)
    return sorted(dates, reverse=True)


def _render(data: dict, chart_url: str | None, dates: list[str],
            back_link: bool) -> str:
    embedded = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (_HTML
            .replace("__DATE__", data["date"])
            .replace("__CHART_URL__", json.dumps(chart_url))
            .replace("__DATES__", json.dumps(dates, ensure_ascii=False))
            .replace("__BUILT_AT__",
                     _dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
            .replace("__DATA__", embedded))
    if back_link:
        return html.replace("__BACK__", '<a class="back" href="../">← 回主站</a>')
    # 單檔預覽不在 docs/ 底下，讀不到共用樣式，直接內嵌
    html = html.replace("__BACK__", "")
    inlined = "".join(
        "<{0}>{1}</{0}>\n".format("script" if name.endswith(".js") else "style",
                                  (ROOT / "docs" / "assets" / name).read_text(encoding="utf-8"))
        for name in _ASSETS)
    return html.replace(_ASSET_TAGS, inlined)


def build(date: str | None, to_docs: bool = False) -> Path:
    if date:
        src = OUT_DIR / f"analysis_{date}.json"
    else:
        cands = sorted(OUT_DIR.glob("analysis_*.json"))
        if not cands:
            raise FileNotFoundError("找不到 analysis_*.json，請先跑 pipeline.py")
        src = cands[-1]

    data = _round_floats(json.loads(src.read_text(encoding="utf-8")))
    d = data["date"]

    if not to_docs:
        # preview：單檔自包含（file:// 直接開，fetch 會被 CORS 擋，故圖表內嵌）
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        out = PREVIEW_DIR / f"族群分析台_{d}.html"
        out.write_text(_render(data, None, [d], back_link=False), encoding="utf-8")
        return out

    # 靜態網址版：每天一份永久網址 docs/agents/<date>.html，index.html 指向最新
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    charts = _split_charts(data)
    (DOCS_DIR / "charts").mkdir(exist_ok=True)
    (DOCS_DIR / "charts" / f"{d}.json").write_text(
        json.dumps(charts, ensure_ascii=False), encoding="utf-8")

    (DOCS_DIR / f"{d}.html").touch()   # 先建檔，讓 _prune/_dates_index 看得到今天
    _prune()
    dates = _dates_index(d)
    html = _render(data, f"./charts/{d}.json", dates, back_link=True)
    (DOCS_DIR / f"{d}.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / "dates.json").write_text(
        json.dumps(dates, ensure_ascii=False), encoding="utf-8")
    return DOCS_DIR / "index.html"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="指定 analysis 日期 (YYYYMMDD)")
    ap.add_argument("--docs", action="store_true", help="輸出到 docs/agents/index.html（靜態網址）")
    args = ap.parse_args()
    out = build(args.date, to_docs=args.docs)
    print(f"→ 已產出介面：{out}")


if __name__ == "__main__":
    main()
