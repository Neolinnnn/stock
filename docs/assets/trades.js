/* 持倉中的未實現損益（%，已扣成本）：回測每週才跑一次，現價每晚更新，所以用現價重算。
   沒有現價，或現價比其他股票舊（latest＝全部股票最新的收盤日），就沿用回測當時算的報酬 */
function unrealizedPct(t, px, latest){
  if(!px || px.date !== latest) return t.ret_pct;
  const exit = t.half_price ? (t.half_price + px.close) / 2 : px.close;
  return (exit / t.entry_price - 1) * 100 - (t.gross_pct - t.ret_pct);
}
