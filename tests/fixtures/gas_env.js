/* 在 Node 執行 scripts/watchlist.gs：以記憶體模擬試算表與 Apps Script 服務。
   模擬試算表的自動轉型：沒有先設成純文字格式就寫入的數字字串會掉前導零。 */
const fs = require('fs'), path = require('path'), vm = require('vm');

module.exports = function(passcode, today){
  const sheets = {};
  const makeSheet = () => {
    const rows = [], text = new Set();
    return {rows,
      getRange:(r, c, h, w) => { const range = {
        setNumberFormat(){ for(let i=0;i<h;i++) for(let j=0;j<w;j++) text.add(`${r+i},${c+j}`); return range; },
        setValues(vals){ vals.forEach((row,i)=>row.forEach((v,j)=>{
          const target = rows[r+i-1] = rows[r+i-1] || [];
          target[c+j-1] = !text.has(`${r+i},${c+j}`) && /^\d+$/.test(v) ? String(Number(v)) : String(v); })); return range; }};
        return range; },
      deleteRow:r => rows.splice(r-1, 1),
      getDataRange:() => ({getDisplayValues:() => rows.map(r=>[...r])}),
    };
  };
  const book = {getSheetByName:n=>sheets[n]||null, insertSheet:n=>(sheets[n]=makeSheet())};
  const ctx = vm.createContext({
    SpreadsheetApp:{openById:()=>book, flush(){}},
    PropertiesService:{getScriptProperties:()=>({getProperty:k=>k==='TRADE_PASSCODE'?passcode:null})},
    LockService:{getScriptLock:()=>({waitLock(){}, releaseLock(){}})},
    Utilities:{sleep(){}, formatDate:()=>today},
    ContentService:{MimeType:{JSON:'json'}, createTextOutput:t=>({setMimeType:()=>t})},
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../scripts/watchlist.gs'), 'utf8'), ctx);
  return {post:body => JSON.parse(ctx.doPost({postData:{contents:JSON.stringify(body)}})), sheets};
};
