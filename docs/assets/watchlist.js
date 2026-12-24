/* 自選清單組列。清單本身只存代碼，數字一律取自最新一份掃描報告；
   掃描範圍外的股票只有個股檔，不會每天更新，以 stale 帶出資料日讓畫面標明。
   cur／prev＝最新與前一份掃描報告，lw／lwPrev＝同日老王燈號，files＝代碼→個股檔 */
function watchlistRows(list, cur, prev, lw, lwPrev, files){
  const inScan = (d, id) => ((d && d.stocks) || []).filter(s => s.id === id);
  const light = (d, id) => (((d && d.stocks) || {})[id] || {}).s;
  const rows = [...new Map(list.map(x => [x.id, x])).values()].map(({id, name}) => {
    const hits = inScan(cur, id), s = hits[0], old = inScan(prev, id)[0], f = files[id];
    const fileDay = f ? String(f.ohlcv.date.slice(-1)[0]).replace(/-/g, '') : '';
    if(!s) return {id, name: f ? f.name : name, sector: f ? f.industry : '', price: f ? f.quote.close : null,
                   chg: f ? f.quote.change_pct : null, changes: [], stale: fileDay};
    const changes = [];
    if(old && old.signal !== s.signal) changes.push(`訊號 ${old.signal}→${s.signal}`);
    const a = light(lwPrev, id), b = light(lw, id);
    if(a && b && a !== b) changes.push(`燈號 ${a}→${b}`);
    return {id, name: s.name, sector: hits.map(h => h.sector).join('、'), price: s.price,
            chg: fileDay === cur.meta['掃描日期'] ? f.quote.change_pct : null,
            rsi: s.rsi, rsi10: s.rsi10, ret20: s.ret20, signal: s.signal,
            chipTotal: s.chipTotal, chip5d: s.chip5d, changes, stale: null};
  });
  return rows.sort((x, y) => !!y.changes.length - !!x.changes.length || x.id.localeCompare(y.id));
}
