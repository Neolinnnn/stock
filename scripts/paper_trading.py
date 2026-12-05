# -*- coding: utf-8 -*-
"""正二＋個股短線的模擬交易（每日掃描後執行，不上靜態網站）
==========================================================
輸出 paper_trading/README.md（GitHub 上直接閱讀）與 state.json（短線交易紀錄）。

正二（00631L）：加權指數收盤低於季線 2% 隔天賣出，高於季線 2% 隔天買回。

短線進場（全部符合，隔天開盤買，最多同時 5 檔，近 20 日漲幅大者優先）：
  1. 加權指數在季線與月線之上
  2. 近 20 日成交金額為上市櫃前 150 大，且上市滿一年
  3. 收盤創 60 日新高
  4. 近 20 日漲幅為這 150 檔的前 10%
  5. 當日成交金額低於 20 日均值的 7 成
短線出場：賺 8% 掛單賣（買進次日起）；收盤賠 12%、抱滿 20 天、大盤跌破季線則隔天開盤賣。

回測（2020–2026，同一套規則）勝率 67%、平均每筆 +1.5%；2009–2019 為虧損，故先模擬。

資料：歷史用 Yahoo 還原價；Yahoo 當晚常缺當日，缺的交易日以證交所／櫃買每日收盤行情補上。
不用 data/radar_cache：其來源 openapi 當晚仍是前一交易日的資料。

用法：python scripts/paper_trading.py
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

OUT_DIR = Path(__file__).parent.parent / 'paper_trading'
STATE_PATH = OUT_DIR / 'state.json'
README_PATH = OUT_DIR / 'README.md'

TWSE_URL = 'https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date={:%Y%m%d}&type=ALLBUT0999'
TPEX_URL = 'https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date={:%Y/%m/%d}&response=json'

CORE_WEIGHT = 0.9     # 正二占總資金比例，其餘為短線
CORE_BAND = 0.02
SLOTS = 5
UNIVERSE = 150
TARGET, STOP, MAX_DAYS = 0.08, 0.12, 20
COST = 0.00585        # 來回手續費＋證交稅
LIMIT_UP = 1.095      # 開盤接近漲停視為買不到


# ── 規則 ──────────────────────────────────────────────────────────────────────

def core_signal(taiex: pd.Series) -> dict:
    """正二該抱或空手。介於季線 ±2% 之間維持原狀態。"""
    ma60 = taiex.rolling(60).mean()
    on = pd.Series(float('nan'), index=taiex.index)
    on[taiex > ma60 * (1 + CORE_BAND)] = 1
    on[taiex < ma60 * (1 - CORE_BAND)] = 0
    on = on.ffill().fillna(1)
    changed = on.index[on.diff().fillna(0) != 0]
    return {'on': bool(on.iloc[-1]),
            'since': changed[-1].strftime('%Y-%m-%d') if len(changed) else None,
            'close': float(taiex.iloc[-1]), 'ma60': float(ma60.iloc[-1])}


def pick(close: pd.DataFrame, value: pd.DataFrame, taiex: pd.Series) -> list[str]:
    """最後一日符合短線進場條件的股票，近 20 日漲幅大者在前。"""
    now = taiex.iloc[-1]
    if now <= taiex.tail(60).mean() or now <= taiex.tail(20).mean():
        return []
    avg = value.tail(20).mean()
    listed = close.tail(250).notna().sum() >= 240
    uni = avg[listed].nlargest(UNIVERSE).index
    last = close[uni].iloc[-1]
    ret20 = last / close[uni].iloc[-21] - 1
    ok = ((ret20.rank(pct=True) > 0.9)
          & (last >= close[uni].tail(60).max())
          & (value[uni].iloc[-1] < avg[uni] * 0.7))
    return list(ret20[ok].sort_values(ascending=False).index)


def settle(bars: pd.DataFrame, bull: pd.Series) -> dict:
    """由訊號日起的 K 棒（open/high/close，第一列為訊號日）推算目前狀態。"""
    if len(bars) < 2:
        return {'status': 'pending'}
    entry = bars['open'].iloc[1]
    if entry >= bars['close'].iloc[0] * LIMIT_UP:
        return {'status': 'skipped'}
    day = lambda i: bars.index[i].strftime('%Y-%m-%d')
    out = {'entry_date': day(1), 'entry': round(float(entry), 2)}
    target = entry * (1 + TARGET)

    def closed(i, price, reason):
        return {**out, 'status': 'closed', 'exit_date': day(i), 'exit': round(float(price), 2),
                'reason': reason, 'days': i, 'ret': round(float(price / entry - 1 - COST) * 100, 2)}

    sell_next = None
    for i in range(1, len(bars)):
        bar = bars.iloc[i]
        if sell_next:
            return closed(i, bar['open'], sell_next)
        if i > 1 and bar['high'] >= target:
            return closed(i, max(bar['open'], target), '賺 8%')
        if bar['close'] <= entry * (1 - STOP):
            sell_next = '賠 12%'
        elif i >= MAX_DAYS:
            sell_next = '抱滿 20 天'
        elif not bull[bars.index[i]]:
            sell_next = '大盤跌破季線'
    last = float(bars['close'].iloc[-1])
    return {**out, 'status': 'open', 'last': round(last, 2), 'days': len(bars) - 1,
            'ret': round((last / entry - 1 - COST) * 100, 2), 'sell_next': sell_next}


def add_signals(state: dict, date: str, tickers: list[str], names: dict):
    """把當日訊號加入待買清單；同一天重跑不重複加入。"""
    if state['last_date'] and date <= state['last_date']:
        return
    held = {t['ticker'] for t in state['trades'] if t['status'] in ('pending', 'open')}
    for tk in [t for t in tickers if t not in held][:SLOTS - len(held)]:
        state['trades'].append({'ticker': tk, 'name': names.get(tk, ''), 'signal_date': date,
                                'status': 'pending'})
    state['last_date'] = date


# ── 資料 ──────────────────────────────────────────────────────────────────────

def _num(s):
    try:
        return float(str(s).replace(',', ''))
    except ValueError:
        return None


def _rows(table: dict, suffix: str, cols: dict) -> dict:
    pos = {k: table['fields'].index(v) for k, v in cols.items()}
    out = {}
    for r in table['data']:
        code = r[pos['code']].strip()
        q = {k: _num(r[pos[k]]) for k in ('open', 'high', 'close', 'value')}
        if len(code) == 4 and code.isdigit() and code[0] != '0' and q['close']:
            out[code + suffix] = {'name': r[pos['name']].strip(), **q}
    return out


def parse_twse(raw: dict) -> tuple[float | None, dict]:
    """證交所每日收盤行情 → (加權指數, 個股)；休市日為 (None, {})。"""
    index, rows = None, {}
    for t in raw.get('tables', []):
        fields = t.get('fields') or []
        if '證券代號' in fields:
            rows = _rows(t, '.TW', {'code': '證券代號', 'name': '證券名稱', 'open': '開盤價',
                                    'high': '最高價', 'close': '收盤價', 'value': '成交金額'})
        elif '指數' in fields:
            index = next((_num(r[1]) for r in t['data'] if r[0] == '發行量加權股價指數'), index)
    return index, rows


def parse_tpex(raw: dict) -> dict:
    return _rows(raw['tables'][0], '.TWO', {'code': '代號', 'name': '名稱', 'open': '開盤',
                                            'high': '最高', 'close': '收盤', 'value': '成交金額(元)'})


def fetch_quotes(day) -> tuple[float | None, dict]:
    import httpx
    from datafeed import retry
    get = lambda url: retry(lambda: httpx.get(url.format(day), timeout=60).raise_for_status().json())
    index, rows = parse_twse(get(TWSE_URL))
    return (index, {**rows, **parse_tpex(get(TPEX_URL))}) if index else (None, {})


def load_market(held: list[str]):
    """回傳 (open, high, close, value 各為 日×股票, 加權指數, 名稱)。"""
    import yfinance as yf
    today = datetime.now(timezone(timedelta(hours=8))).date()
    official = {}
    for back in range(7):
        day = today - timedelta(days=back)
        if day.weekday() < 5:
            index, rows = fetch_quotes(day)
            if index:
                official[pd.Timestamp(day)] = (index, rows)
    latest = official[max(official)][1]
    # 量縮股當日排名會偏後，取當日前 400 大已足以涵蓋 20 日均值的前 150 大
    top = sorted(latest, key=lambda k: latest[k]['value'], reverse=True)[:400]
    tickers = sorted(set(top) | set(held))
    raw = yf.download(['^TWII', *tickers], period='14mo', auto_adjust=True, progress=False)
    raw.index = raw.index.tz_localize(None)
    raw = raw.reindex(raw.index.union(official))
    o, h, c = (raw[k].copy() for k in ('Open', 'High', 'Close'))
    v = c * raw['Volume']
    for day, (index, rows) in official.items():
        if pd.isna(c.at[day, '^TWII']):
            c.at[day, '^TWII'] = index
        for tk in tickers:
            if tk in rows and pd.isna(c.at[day, tk]):
                for frame, key in ((o, 'open'), (h, 'high'), (c, 'close'), (v, 'value')):
                    frame.at[day, tk] = rows[tk][key]
    taiex = c.pop('^TWII').dropna()
    return (*(f.reindex(taiex.index)[tickers] for f in (o, h, c, v)), taiex,
            {k: q['name'] for k, q in latest.items()})


# ── 輸出 ──────────────────────────────────────────────────────────────────────

def _table(head: list[str], rows: list[list]) -> str:
    if not rows:
        return '無\n'
    return '\n'.join('| ' + ' | '.join(map(str, r)) + ' |' for r in [head, ['---'] * len(head), *rows]) + '\n'


def render(state: dict, core: dict) -> str:
    by = lambda s: [t for t in state['trades'] if t['status'] == s]
    label = lambda t: f"{t['name']} {t['ticker'].split('.')[0]}"
    done = by('closed')
    wins = sum(t['ret'] > 0 for t in done)
    stats = (f"已結束 {len(done)} 筆，勝率 {wins / len(done):.0%}，平均每筆 "
             f"{sum(t['ret'] for t in done) / len(done):+.1f}%（回測：勝率 67%，平均 +1.5%）"
             if done else '還沒有結束的交易。')
    core_line = (f"**抱著**。大盤收盤低於 {core['ma60'] * (1 - CORE_BAND):,.0f} 才賣出。" if core['on']
                 else f"**空手**。大盤收盤高於 {core['ma60'] * (1 + CORE_BAND):,.0f} 才買回。")
    return f"""# 正二＋短線模擬交易

資料日期：{state['last_date']}。這是模擬紀錄，不是真實下單。

## 正二（00631L，占資金 {CORE_WEIGHT:.0%}）

{core_line}

大盤 {core['close']:,.0f}，季線 {core['ma60']:,.0f}。目前狀態的訊號日：{core['since'] or '一年以前'}。

## 短線（占資金 {1 - CORE_WEIGHT:.0%}，每檔 {(1 - CORE_WEIGHT) / SLOTS:.0%}）

### 下一個交易日開盤買進

{_table(['股票'], [[label(t)] for t in by('pending')])}
### 持有中

{_table(['股票', '買進日', '買進價', '現價', '報酬', '賺 8% 賣出價', '賠 12% 停損價', '下一個交易日'],
        [[label(t), t['entry_date'], t['entry'], t['last'], f"{t['ret']:+.1f}%", f"{t['entry'] * (1 + TARGET):.2f}",
          f"{t['entry'] * (1 - STOP):.2f}", f"開盤賣出（{t['sell_next']}）" if t['sell_next'] else '續抱']
         for t in by('open')])}
### 已結束

{stats}

{_table(['股票', '買進日', '賣出日', '報酬', '原因'],
        [[label(t), t['entry_date'], t['exit_date'], f"{t['ret']:+.1f}%", t['reason']] for t in done[::-1][:30]])}"""


def main():
    state = (json.loads(STATE_PATH.read_text(encoding='utf-8')) if STATE_PATH.exists()
             else {'last_date': None, 'trades': []})
    live = [t for t in state['trades'] if t['status'] in ('pending', 'open')]
    o, h, c, v, taiex, names = load_market([t['ticker'] for t in live])
    bull = taiex > taiex.rolling(60).mean()
    for t in live:
        tk = t['ticker']
        bars = pd.DataFrame({'open': o[tk], 'high': h[tk], 'close': c[tk]}).dropna()
        t.update(settle(bars[bars.index >= t['signal_date']], bull))
    date = taiex.index[-1].strftime('%Y-%m-%d')
    add_signals(state, date, pick(c, v, taiex), names)
    OUT_DIR.mkdir(exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
    core = core_signal(taiex)
    README_PATH.write_text(render(state, core), encoding='utf-8')
    print(f"[paper_trading] {date} 正二{'抱著' if core['on'] else '空手'}，"
          f"短線待買 {sum(t['status'] == 'pending' for t in state['trades'])} 檔")


if __name__ == '__main__':
    main()
