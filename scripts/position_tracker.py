# -*- coding: utf-8 -*-
"""
持倉追蹤 + HYBRID 出場（每日掃描呼叫）
========================================
依回測驗證的最終策略（閘門 × HYBRID），管理一份 positions.json 狀態檔。

進場閘門由 daily_scan 以 rules.passes_gate 判斷後傳入；門檻與出場參數都在 rules.py。

HYBRID 三段式出場（每日對持倉檢查一次）：
  Phase 1（進場 → 達 +15%）
    - 停損：收盤 ≤ 進場×0.85
    - 觸發 Phase 2：收盤 ≥ 進場×1.15
  Phase 2（已賺 15%）
    - 跌破 MA10 → 出場
    - 利潤地板：收盤 ≤ 進場×1.07 → 出場
    - 時間停損：進入 Phase 2 後 25 日未創新高 → 出場

狀態：pending_entry（掛單，次日開盤買）→ holding → pending_exit（收盤觸發，次日開盤賣）。
進出場都記次日開盤價；停牌沒有開盤價時掛單順延。改制前的平倉紀錄（沒有 trigger_date）是當日收盤價，不回頭改寫。
positions.json 另存 prev（推進前的狀態），同日重跑由 prev 重算，結果與只跑一次相同。
本系統為「建議輸出」性質。同一套規則的歷史回測見網站回測頁的「現行規則」。
"""
import copy
import json
from pathlib import Path
from datetime import datetime

import rules

ROOT = Path(__file__).parent.parent
POSITIONS_FILE = ROOT / 'daily_reports' / 'positions.json'

def market_label(taiex_bull: bool | None) -> str:
    """大盤狀態的顯示文字；None 表示資料抓不到，與空頭同樣不進場但須分開標示。"""
    return '資料缺漏，今日不進場' if taiex_bull is None else '多頭' if taiex_bull else '空頭'


# ── 狀態檔讀寫 ────────────────────────────────────────────────────────────────

def load_positions() -> dict:
    # 檔案損壞時直接拋錯：當成空持倉會在存檔時覆寫掉全部紀錄
    if POSITIONS_FILE.exists():
        return json.loads(POSITIONS_FILE.read_text(encoding='utf-8'))
    return {'updated': '', 'open': [], 'closed': []}


def save_positions(state: dict):
    POSITIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    POSITIONS_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')


def track_record(closed: list[dict]) -> dict | None:
    """已平倉實績：筆數、獲利筆數、平均毛報酬（%）。沒有平倉交易時回傳 None。"""
    if not closed:
        return None
    rets = [c['return_pct'] for c in closed]
    return {'closed': len(rets), 'wins': sum(r > 0 for r in rets),
            'avg_return': round(sum(rets) / len(rets), 2)}


# ── 單一持倉的當日狀態推進 ────────────────────────────────────────────────────

def step_holding(pos: dict, price: float, ma10: float | None) -> str | None:
    """以當日收盤價推進一個交易日，回傳出場原因或 None（續抱）；回測引擎也用這個函式。
    會就地更新 pos 的 phase / high_watermark / days_since_high。
    """
    entry = pos['entry_price']
    trigger_price = entry * (1 + rules.PROFIT_TRIGGER)
    floor_price   = entry * (1 + rules.PROFIT_FLOOR)
    sl_price      = entry * (1 - rules.PHASE1_SL)

    # ── Phase 1 ──
    if pos['phase'] == 1:
        if price <= sl_price:
            return 'SL'
        if price >= trigger_price:
            pos['phase'] = 2
            pos['high_watermark'] = price
            pos['days_since_high'] = 0
        return None

    # ── Phase 2 ──
    if price > pos['high_watermark']:
        pos['high_watermark'] = price
        pos['days_since_high'] = 0
    else:
        pos['days_since_high'] = pos.get('days_since_high', 0) + 1

    if price <= floor_price:
        return 'FLOOR'
    if ma10 is not None and price < ma10:
        return 'MA10'
    if pos['days_since_high'] >= rules.PHASE2_TIMEOUT:
        return 'TIME'
    return None


# ── 每日更新主流程 ────────────────────────────────────────────────────────────

def update_positions(today: str, scan_lookup: dict, taiex_bull: bool,
                     gate_buys: list[dict]) -> dict:
    """每日掃描後呼叫，更新持倉狀態並回傳當日動作。

    參數：
      today        當日 YYYYMMDD
      scan_lookup  {stock_id: {open, price, ma5, ma10, ma20, ma60}}（今日最新）
      taiex_bull   TAIEX 收盤 > MA60
      gate_buys    今日通過閘門的新 BUY 清單 [{id, name, price, ...}]

    回傳 {'new_entries': [...], 'new_exits': [...], 'holding': [...],
          'track_record': {...} 或 None, 'state': state}
    進出場各出現兩次：掛單當天帶 status（pending_entry／pending_exit），成交當天帶成交價。
    掛單中的出場，return_pct 是以當日收盤估計。
    """
    state = load_positions()
    # 同日重跑：從推進前的狀態重算，避免今日 pending 轉進場、days_since_high 重複累加
    if state.get('updated') == today and 'prev' in state:
        state = state['prev']
    state.pop('prev', None)
    prev = copy.deepcopy(state)
    new_entries, new_exits = [], []
    still_open = []

    for pos in state.get('open', []):
        sid = pos['id']
        info = scan_lookup.get(sid) or {}

        # 1) 昨天的掛單：以今日開盤價成交；沒有開盤價（停牌、今日沒掃到）就留到下次
        if pos.get('status') in ('pending_entry', 'pending_exit') and not info.get('open'):
            still_open.append(pos)
        elif pos.get('status') == 'pending_entry':
            price = round(info['open'], 2)
            pos.update(status='holding', phase=1, entry_date=today, entry_price=price,
                       high_watermark=price, days_since_high=0)
            new_entries.append({'id': sid, 'name': pos['name'], 'entry_price': price})
            still_open.append(pos)
        elif pos.get('status') == 'pending_exit':
            gross = _gross_pct(pos, info['open'])
            fill = {'exit_price': round(info['open'], 2), 'return_pct': round(gross, 2),
                    'net_return_pct': round(gross - rules.ROUND_TRIP_COST_PCT, 2),
                    'exit_reason': pos['exit_reason']}
            state.setdefault('closed', []).append({**pos, 'status': 'closed', 'exit_date': today, **fill})
            new_exits.append({'id': sid, 'name': pos['name'], **fill,
                              'holding_days': _holding_days(pos.get('entry_date'), today)})

        # 2) holding：以今日收盤判斷，觸發就掛單等明天開盤；今日無價則續抱不動
        else:
            reason = step_holding(pos, float(info['price']), info.get('ma10')) if info.get('price') else None
            if reason:
                pos.update(status='pending_exit', trigger_date=today, exit_reason=reason)
                new_exits.append({'id': sid, 'name': pos['name'], 'status': 'pending_exit',
                                  'return_pct': round(_gross_pct(pos, info['price']), 2), 'exit_reason': reason,
                                  'holding_days': _holding_days(pos.get('entry_date'), today)})
            still_open.append(pos)

    # 3) 新閘門 BUY → 加入 pending_entry（排除已持倉；同檔跨族群重複入選只計一次）
    #    倉位有限，候選超過剩餘名額時依 CV 夏普由高到低取足（與回測引擎的排序一致）
    #    已觸發出場的明天開盤就賣掉，不占名額，但同一檔當天不能再買
    held_ids = {p['id'] for p in still_open}
    slots = rules.MAX_CONCURRENT - sum(p.get('status') != 'pending_exit' for p in still_open)
    for b in sorted(gate_buys, key=lambda x: -(x.get('sharpe') or 0)):
        if slots <= 0:
            break
        if b['id'] in held_ids:
            continue
        held_ids.add(b['id'])
        slots -= 1
        still_open.append({
            'id':     b['id'],
            'name':   b.get('name', b['id']),
            'signal_date':    today,
            'signal_price':   b.get('price'),
            'status':         'pending_entry',
            'phase':          1,
            'entry_date':     None,
            'entry_price':    None,
            'high_watermark': None,
            'days_since_high': 0,
        })
        new_entries.append({'id': b['id'], 'name': b.get('name', b['id']),
                            'status': 'pending_entry'})

    state['open'] = still_open
    state['updated'] = today
    state['prev'] = prev
    save_positions(state)

    holding = [p for p in still_open if p.get('status') == 'holding']
    return {'new_entries': new_entries, 'new_exits': new_exits,
            'holding': holding, 'track_record': track_record(state.get('closed', [])),
            'state': state}


def exit_text(e: dict) -> str:
    """出場訊號的一行文字，每日報告與 Notion 共用。"""
    when = ('明日開盤賣出，以今日收盤估' if e.get('status') == 'pending_exit'
            else f"已於開盤 {e['exit_price']} 賣出" if e.get('exit_price') else '')
    return (f"{e['id']} {e.get('name', '')}  {when} {e['return_pct']:+.1f}%  "
            f"（{e['exit_reason']}，持有約{e.get('holding_days', '?')}日）")


def _gross_pct(pos: dict, price: float) -> float:
    return (price - pos['entry_price']) / pos['entry_price'] * 100


def _holding_days(entry_date: str | None, today: str) -> int | None:
    """粗略持有曆日數（非交易日數，僅供顯示）。"""
    if not entry_date:
        return None
    try:
        d0 = datetime.strptime(entry_date, '%Y%m%d')
        d1 = datetime.strptime(today, '%Y%m%d')
        return (d1 - d0).days
    except Exception:
        return None
