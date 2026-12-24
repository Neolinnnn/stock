// 大盤轉弱規則：只擋買進（current）vs 轉弱就全賣（new）並排比較（scripts/backtest_market_exit.py → docs/market_exit.json）
// 不受訊號來源、期間、組合切換影響；esc / fmtDate / fmtRet / fmtPP / retColor 由 backtest.html 提供
let MX_DATA = null;
let MX_EXIT = null;

async function renderMarketExit(){
  const el = document.getElementById('market-exit');
  try{
    const r = await fetch('./market_exit.json?v=' + Math.floor(Date.now()/3600000));
    if(!r.ok) throw new Error('HTTP ' + r.status);
    MX_DATA = await r.json();
    MX_EXIT = Object.keys(MX_DATA.windows[0].exits)[0];
    drawMarketExit();
  }catch(e){
    el.innerHTML = `<div class="mx-note">無法載入 market_exit.json：${esc(e.message)}</div>`;
  }
}

window.setMarketExit = function(key){ MX_EXIT = key; drawMarketExit(); };

// 結論由數字產生，每週更新後不會與表格矛盾
function mxSummary(windows){
  const [all, ...legs] = windows;
  const {current: c, new: n} = all.exits[MX_EXIT];
  const beat = [c, n].filter(x => x.port_ret > all.bench.port_ret).length;
  const better = label => {
    const seg = legs.filter(w => w.label === label);
    return `${label} ${seg.length} 段中有 ${seg.filter(w => w.exits[MX_EXIT].new.port_ret > w.exits[MX_EXIT].current.port_ret).length} 段較好`;
  };
  const diff = n.port_ret - c.port_ret;
  return `<b>${esc(all.label)}「轉弱就全賣」${diff > 0 ? '多賺' : diff < 0 ? '少賺' : '報酬相同'}${diff ? ` ${Math.abs(diff).toFixed(1)} 個百分點` : ''}</b>`
    + `（只擋買進 ${fmtRet(c.port_ret)}，轉弱就全賣 ${fmtRet(n.port_ret)}）。「轉弱就全賣」在${better('空頭段')}，${better('多頭段')}。`
    + (beat === 0 ? `兩套都輸給直接持有 0050（${fmtRet(all.bench.port_ret)}）。`
       : `0050 同期 ${fmtRet(all.bench.port_ret)}，${beat} 套勝過。`);
}

function drawMarketExit(){
  const d = MX_DATA, exits = d.windows[0].exits;
  const cell = (x, best) => {
    const sub = [`回撤 ${x.port_dd.toFixed(1)}%`];
    if(x.n === 0) sub.push('無已結算交易');
    else if(x.n) sub.push(`勝率 ${(x.win_rate*100).toFixed(0)}%（${x.n} 筆）`, `每筆 ${fmtRet(x.avg_ret)}`, `vs 0050 ${fmtPP(x.excess_return)}`);
    return `<td><span class="mx-ret" style="color:${retColor(x.port_ret)}">${fmtRet(x.port_ret)}</span>
      ${best ? '<span class="combo-badge badge-best" style="margin-left:2px">較好</span>' : ''}
      <div class="mx-sub">${sub.map(t => `<span>${t}</span>`).join(' ')}</div></td>`;
  };
  const rows = d.windows.map(w => {
    const {current: c, new: n} = w.exits[MX_EXIT];
    return `<tr class="mx-seg"><th colspan="3">${esc(w.label)}　${fmtDate(w.start)}～${fmtDate(w.end)}</th></tr>
      <tr>${cell(c, c.port_ret > n.port_ret)}${cell(n, n.port_ret > c.port_ret)}${cell(w.bench, false)}</tr>`;
  }).join('');
  document.getElementById('market-exit').innerHTML = `
    <div style="border:1px solid var(--yellow);border-radius:8px;padding:8px 12px;margin-bottom:10px;font-size:12px;line-height:1.7;">
      <b style="color:var(--yellow)">⚠️ 這裡的報酬偏樂觀，只能拿來比較兩種做法。</b>
      訊號是用現在的選股規則和現在的 ${d.universe} 檔名單回頭重算，等於先知道哪些股票後來會漲。
      正式成績請看下方「出場方式比較」的「現行規則」，那是依當時每日報告的訊號算的。</div>
    <div style="line-height:1.8;margin-bottom:10px">${mxSummary(d.windows)}<br>
      <b>近 3 年誰比較好，還分不出來：</b>2026/12/24 用正式持倉的出場檢查，隨機拿掉一成股票重算 40 次，兩種做法各贏 20 次。
      比較可靠的是空頭段：兩段分別有 38 次和 40 次是「轉弱就全賣」賠得較少。</div>
    <div class="mx-note" style="margin-bottom:12px"><b>只擋買進（現行做法）：</b>${esc(d.rules.current)}<br><b>轉弱就全賣（新做法）：</b>${esc(d.rules.new)}<br>
      只供比較，每日掃描、行動清單與建議持倉都沒有採用新做法。</div>
    <div class="period-tabs" style="margin-bottom:12px">${Object.entries(exits).map(([k, x]) =>
      `<button class="period-tab${k === MX_EXIT ? ' active' : ''}" aria-pressed="${k === MX_EXIT}" onclick="setMarketExit('${esc(k)}')">${esc(x.label)}</button>`).join('')}</div>
    <table class="mx-tbl">
      <thead><tr><th>只擋買進（現行做法）</th><th>轉弱就全賣（新做法）</th><th>直接持有 0050</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <div class="mx-note" style="margin-top:12px">
      多空段以加權指數收盤自高低點反轉逾 20% 劃分，每段都從空手開始算；大字是整個投組的報酬，回撤是途中從最高點最多跌掉多少。勝率、每筆報酬與「vs 0050」（同期買賣 0050 的差距）以訊號日歸段，含該段結束後才出場的交易。<br>
      投組最多 ${d.max_positions} 檔、每檔固定 1/${d.max_positions} 本金、不複利，已扣手續費與證交稅；0050 為整段持有、含息。更新於 ${esc(d.generated_at)}。
      ${d.source_note ? `<br><span style="color:var(--yellow)">📡 ${esc(d.source_note)}</span>` : ''}
    </div>`;
}
