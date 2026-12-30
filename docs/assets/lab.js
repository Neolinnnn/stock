/* 策略實驗室：三項回測標準的判定與過濾器詳情，只回傳資料與文字，不碰畫面。
   判定由 index.html 的實驗室與行動清單卡片共用。 */
const LAB_MIN_N = 20;   // 樣本低於此數不判定，與 scripts/backtest_condition_universe.py 的 MIN_N 相同
const LAB_EXITS = {TP18SL15: '停利18%／停損15%', TRAIL15: '追蹤停損15%', MA5HALF: '均線分批（跌破MA5賣半、MA10清倉）'};

// 過濾器分類。回測程式新增條件時要一併歸類（tests/test_lab.py 把關）；一個條件只放一類
const LAB_GROUPS = {
  '趨勢': ['MASTACK', 'MA20UP', 'MA3_6', 'ADX'],
  '乖離與拉回': ['NOCHASE', 'PULLBACK', 'BIAS10', 'RSI2'],
  '突破': ['BREAK20', 'BREAK55', 'TANGLE', 'BBSQZ', 'NR7', 'KELTNER', 'GAPUP'],
  '動能': ['MACD', 'KDGOLD', 'KDLOW', 'RSI_MID', 'RSICROSS'],
  '量能': ['VOL12', 'VOL15', 'BIGRED', 'OBVHIGH'],
  '籌碼': ['CHIP', 'TRUST10', 'TRUST3', 'INST3'],
  '大盤與選股': ['REGIME', 'SECTOR', 'CV1'],
  '組合': ['MASTACK_VOL', 'BREAK_VOL', 'MACD_KD', 'TREND_NOCHASE', 'CHIP_TREND', 'TRIPLE',
           'VOL_AND_MACD', 'VOL_OR_MACD', 'VOL_OR_BREAK'],
};

const labPct = v => v == null ? '—' : (v * 100).toFixed(2) + '%';
const labSigned = (v, unit) => v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(2) + unit;

/* 三項回測標準（CLAUDE.md）：① Wilson 下界 > 基準勝率 ② 各段都勝過同期基準 ③ vs 0050 > 0。
   segs＝[[代號, 名稱, 該段統計, 同期基準], …]；ok 為 null＝不判定（樣本不足、沒有 0050，或 base 為 null 的基準列） */
function labChecks(s, base, segs){
  const judge = base && s.n >= LAB_MIN_N;
  const beat = (key, name, v, ref, refName) => ({key, name, value: labPct(v),
    target: base ? `${refName} ${labPct(ref)}` : '—',
    gap: base && v != null && ref != null ? labSigned((v - ref) * 100, 'pp') : '—',
    ok: judge ? v > ref : null});
  return [
    beat('①Wilson', '① Wilson 下界', s.wilson_lb, base && base.win_rate, '基準勝率'),
    ...segs.map(([key, name, x, ref]) =>
      beat(key, `② ${name}（${(x || {}).n || 0} 筆）`, (x || {}).win_rate, (ref || {}).win_rate, '同期基準')),
    {key: '③0050', name: '③ 平均報酬 vs 0050', value: labSigned(s.avg_ret, '%'),
      target: `0050 同期 ${labSigned(s.bench_avg_return, '%')}`,
      gap: s.excess_return == null ? '未判定' : labSigned(s.excess_return, 'pp'),
      ok: judge && s.excess_return != null ? s.excess_return > 0 : null},
  ];
}

const labHalves = (s, base) => [
  ['②walk-forward', '前段', s.wf_front, base && base.wf_front],
  ['②walk-forward', '後段', s.wf_back, base && base.wf_back]];

function labStandards(s, base){
  if(s.n < LAB_MIN_N) return {pass: false, few: true, fails: [], label: `樣本不足（${s.n} 筆），不判定`};
  const checks = labChecks(s, base, labHalves(s, base));
  const fails = [...new Set(checks.filter(c => c.ok === false).map(c => c.key))];
  const pass = checks.every(c => c.ok);
  return {pass, few: false, fails,
    label: fails.length ? `未通過 ${fails.join('、')}` : pass ? '通過三項回測標準' : '①② 通過・0050 未判定'};
}

// 一句結論：同一個條件在行動清單與全追蹤池的判定常常相反，直接講明能不能採信
function labSummary(s, std, row, uni){
  const mine = std.few ? '樣本不足' : std.pass ? '通過' : std.fails.length ? '未通過' : '未判定';
  const head = std.few ? `行動清單只有 ${s.n} 筆，不判定` : `行動清單：${mine}`;
  if(!uni) return `${head}；${labNoPool(uni)}`;
  if(!row) return `${head}；沒有全追蹤池資料`;
  const v = row.verdict || '';
  const pool = v.startsWith('✅') ? '通過' : v.startsWith('❌') ? '未通過' : v === '樣本不足' ? v : '未判定';
  const judged = x => x === '通過' || x === '未通過';
  if(std.few) return `${head}；全追蹤池：${pool}`;
  if(!judged(mine) || !judged(pool)) return `${head}；全追蹤池：${pool}。資料不全，不下結論`;
  if(mine === pool) return mine === '通過' ? '兩邊都通過三項回測標準' : '兩邊都沒通過';
  return mine === '通過'
    ? `只在行動清單的 ${s.n} 筆通過，全追蹤池 ${row.TP18SL15.all.n} 筆未通過，不能算有效`
    : '單獨使用時通過，加在行動清單上沒有通過';
}
const labNoPool = uni => `全追蹤池資料${uni === null ? '載入失敗' : '載入中…'}`;

/* 點開一個過濾器看到的內容。entry＝entry_lab.json；
   uni＝condition_universe.json，undefined＝載入中、null＝載入失敗 */
function labDetail(id, entry, uni){
  const isBase = id === 'BASE', f = entry.filters[id];
  const base = isBase ? null : entry.filters.BASE.exits.TP18SL15;
  const find = k => uni && uni.rows.find(r => r.id === k), row = find(id);
  let universe = {note: uni ? '這個條件需要行動清單才有的欄位，沒有全追蹤池資料' : labNoPool(uni)};
  if(row){
    const p = row.TP18SL15, pb = isBase ? null : find('BASE').TP18SL15;
    universe = {n: p.all.n, win: labPct(p.all.win_rate), verdict: row.verdict,
      checks: labChecks(p.all, pb && pb.all, uni.years.map(y => [`②${y}`, y, p[y], pb && pb[y]]))};
  }
  if(!f) return {summary: '行動清單的回測檔還沒有這個條件，下次更新後才有完整詳情', checks: [], exits: [], universe, source: null};
  const s = f.exits.TP18SL15;
  return {
    summary: isBase ? '比較基準，不做判定' : labSummary(s, labStandards(s, base), row, uni),
    checks: isBase ? [] : labChecks(s, base, labHalves(s, base)),
    exits: Object.entries(LAB_EXITS).filter(([ex]) => f.exits[ex]).map(([ex, name]) => {
      const x = f.exits[ex];
      return {name, n: x.n, win: labPct(x.win_rate), avg: labSigned(x.avg_ret, '%'),
        excess: labSigned(x.excess_return, 'pp'), pf: x.profit_factor, days: x.avg_days, worst: labSigned(x.worst, '%')};
    }),
    universe, source: f.source || null};
}

/* 行動清單上方的回測成績（backtest_summary_al_record.json）；沒有資料時回傳空字串。
   清單本身就是比較基準，三項標準只判得了「勝過 0050」：輸了就是未達標，贏了不宣稱通過 */
function listRecordText(r){
  if(!r || !r.n) return '';
  const day = r.end.replace(/(\d{4})(\d{2})(\d{2})/, '$1-$2-$3'), ex = r.excess_return;
  const vs = ex == null ? '' : `，比同期 0050 ${ex > 0 ? '多' : '少'} ${Math.abs(ex).toFixed(1)} 個百分點${ex > 0 ? '' : '，未達有效標準'}`;
  return `${r.label}回測（到 ${day}）${r.n} 筆：勝率 ${Math.round(r.win_rate * 100)}%、平均每筆 ${r.avg_ret > 0 ? '+' : ''}${r.avg_ret.toFixed(1)}%${vs}。`;
}
