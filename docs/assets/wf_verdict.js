/* Walk-forward 判讀：各段都跟同期基準比，才分得出「策略失效」與「整體市況轉差」。
   index.html（策略實驗室）與 backtest.html（動能確認進場）共用。
   回測標準②要求前後段「各自」勝過同期基準，前段輸給基準也不算通過。 */
function wfVerdict(s, base){
  const f=s.wf_front, b=s.wf_back, bf=base.wf_front, bb=base.wf_back;
  const pp=v=>(v>0?'+':'')+Math.round(v*100)+'pp';
  const decay=f.win_rate-b.win_rate, edgeF=f.win_rate-bf.win_rate, edgeB=b.win_rate-bb.win_rate;
  const ctx=`同期基準 ${Math.round(bf.win_rate*100)}% → ${Math.round(bb.win_rate*100)}%，相對基準優勢 ${pp(edgeF)} → ${pp(edgeB)}。`;
  if(edgeB<=0) return {label:'後段失效',color:'var(--red)',text:`⚠️ 後段勝率 ${Math.round(b.win_rate*100)}% 未勝過基準，過濾器在後段失效。${ctx}`};
  if(edgeF<=0) return {label:'前段無優勢',color:'var(--red)',text:`⚠️ 前段勝率 ${Math.round(f.win_rate*100)}% 未勝過基準，前段就沒有優勢。${ctx}`};
  if(decay>0.10||edgeB<0.05) return {label:'優勢縮小',color:'var(--yellow)',text:`⚠️ 前後段勝率 ${Math.round(f.win_rate*100)}% → ${Math.round(b.win_rate*100)}%（衰退 ${Math.round(decay*100)}pp）；${ctx}`};
  return {label:'無明顯衰減',color:'var(--green)',text:`前後段表現一致（非過擬合）。${ctx}`};
}
