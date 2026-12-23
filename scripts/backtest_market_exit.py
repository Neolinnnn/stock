# -*- coding: utf-8 -*-
"""大盤轉弱規則：現行 vs 新規則並排比較（僅供比較，尚未採用）。

現行規則只在加權指數跌破 MA60 時擋新進場，手上部位沒有大盤出場條件。新規則改為：
- 進場：加權指數收盤同時站上 MA60 與 MA20
- 出場：加權指數收盤跌到 MA60 以下，次一交易日開盤全部出場

其餘（BUY 訊號、CV、多頭排列、乖離、持倉上限與名額排序）兩套相同，沿用 backtest_signal_lab：
全期間以現行選股規則逐日重算，只用當日以前的資料；進場以次一交易日收盤成交，個股停損停利以
觸發日收盤成交（與正式持倉的記帳方式相同），報酬已扣來回成本。

用法：python scripts/backtest_market_exit.py
輸出：docs/market_exit.json（回測頁「大盤轉弱規則」區塊）
規格：docs/superpowers/specs/2026-12-23-market-exit-compare-design.md
"""
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

import backtest_signal_lab as lab
import rules
from backtest import fetch_price_data
from benchmark import BENCH_ID
from datafeed import fallback_note, finmind_fetch

ROOT = Path(__file__).parent.parent
FETCH_START = lab.FETCH_START     # CV 需約 500 根暖身
EXITS = {
    'HYBRID': ('正式持倉的出場', lab.sim_hybrid),
    'TP15SL10': ('停利 15%／停損 10%', lambda s, t: lab.sim_tpsl(s, t, 0.15, 0.10)),
}
# 加權指數的多空段：收盤自高點回落逾 20% 為空頭段、自低點回升逾 20% 為多頭段，切在高低點上，
# 才不會在大跌前就先結算。新的一段確認後在此加一列，並補上前一段的結束日
LEGS = [
    ('多頭段', '20231031', '20240711'),
    ('空頭段', '20240711', '20250409'),
    ('多頭段', '20250409', '20261006'),
    ('空頭段', '20261006', None),
]


def market_flags(rows: list[dict]) -> tuple[set, set, set]:
    """加權指數日 K → (可進場：> MA60, 新規則可進場：> MA60 且 > MA20, 該出場：≤ MA60) 的日期集合。
    MA60 資料不足的日子三者皆不列入。"""
    closes = [r['close'] for r in rows]
    bull, strong, weak = set(), set(), set()
    for r, c, ma20, ma60 in zip(rows, closes, lab.sma(closes, 20), lab.sma(closes, rules.TAIEX_MA_DAYS)):
        if ma60 is None:
            continue
        if c <= ma60:
            weak.add(r['date'])
            continue
        bull.add(r['date'])
        if c > ma20:
            strong.add(r['date'])
    return bull, strong, weak


def with_market_exit(sim, weak: set):
    """替出場模擬加上大盤條件：持有中（含進場日）遇到 weak 日，次一交易日開盤出場。"""
    def run(s, t):
        r = sim(s, t)
        e = t + 1
        for u in range(e, r['exit_i'] if r else len(s.close) - 1):
            if s.dates[u] in weak:
                return {'ret': lab._net(s.open[u + 1], s.close[e]), 'days': u + 1 - e,
                        'why': 'MARKET', 'exit_i': u + 1}
        return r
    return run


def hold_stats(closes: list[float]) -> dict:
    """整段持有的報酬與最大回撤（%），欄名同 lab.portfolio_stats。"""
    peak = worst = 0.0
    for c in closes:
        peak = max(peak, c)
        worst = min(worst, c / peak - 1)
    return {'port_ret': round((closes[-1] / closes[0] - 1) * 100, 1), 'port_dd': round(worst * 100, 1)}


def _run(hits: list[tuple], dates: list[str], sim, bench: dict[str, dict]) -> dict:
    """持倉上限內的交易統計＋投組報酬與回撤＋每筆對 0050 同期的平均超額（百分點，兩邊各扣成本）。"""
    trades, _, port = lab.simulate_capped(hits, rules.MAX_CONCURRENT, sim=sim, dates=dates)
    series = {s.id: s for _, s, _, _ in hits}
    excess = []
    for tr in trades:
        if tr['ret'] is None:
            continue
        s = series[tr['id']]
        e = s.idx[tr['date']] + 1
        # 0050 與個股同時點成交：大盤出場在開盤，其餘進出場在收盤
        exit_px = bench['open' if tr['why'] == 'MARKET' else 'close'][s.dates[e + tr['days']]]
        hold = exit_px / bench['close'][s.dates[e]] - 1
        excess.append(tr['ret'] * 100 - (hold * 100 - rules.BENCH_COST_PCT))
    return {**lab.summarize(trades), **port,
            'market_exits': sum(tr['why'] == 'MARKET' for tr in trades),
            'excess': round(sum(excess) / len(excess), 2) if excess else None}


def compare(hits: list[tuple], dates: list[str], flags: tuple[set, set, set], bench: dict[str, dict]) -> dict:
    """hits：[(訊號日, 個股序列, 索引, CV 夏普)]，已過個股條件、未套大盤條件；
    bench：0050 的 {'open': {日期: 價}, 'close': {日期: 價}}。"""
    bull, strong, weak = flags
    return {key: {
        'label': label,
        'current': _run([h for h in hits if h[0] in bull], dates, sim, bench),
        'new': _run([h for h in hits if h[0] in strong], dates, with_market_exit(sim, weak), bench),
    } for key, (label, sim) in EXITS.items()}


def gate_hits(stocks: list, dates: list[str]) -> list[tuple]:
    """逐日找出通過正式持倉個股條件的訊號（大盤條件留給 compare）。"""
    signal = lab.VARIANTS['D'][1]        # 與線上 BUY 相同：交叉視窗或多頭延續
    hits = []
    for d in dates:
        for s in stocks:
            t = s.idx.get(d)
            if t is None or t < 60 or not signal(s, t):
                continue
            stock = {'signal': 'BUY', 'price': s.close[t], 'ma5': s.ma5[t], 'ma10': s.ma10[t],
                     'ma20': s.ma20[t], 'ma60': s.ma60[t]}
            if not rules.passes_gate(stock, True):
                continue
            sharpe = s.cv(t)[0]
            if sharpe >= 0:              # analyze_stock：CV 夏普 < 0 降為 HOLD
                hits.append((d, s, t, sharpe))
    return hits


def load_data(today: date) -> tuple[list, list[dict], dict]:
    """(個股序列, 加權指數日 K, 0050 日 K)；任一檔抓不到即拋錯，不以缺價結果覆寫已發佈的檔案。"""
    end = today.isoformat()
    universe = json.loads((ROOT / 'docs' / 'stocks_index.json').read_text(encoding='utf-8'))
    ids = [u['id'] for u in universe] + [BENCH_ID]
    # 走 finmind_fetch：額度用盡會自動換 token
    dl = SimpleNamespace(taiwan_stock_daily=lambda **kw: finmind_fetch('taiwan_stock_daily', **kw))
    prices = fetch_price_data(dl, ids, FETCH_START, end)
    empty = [i for i in ids if not prices.get(i)]
    if empty:
        raise RuntimeError(f'股價抓取失敗 {len(empty)} 檔：{empty[:10]}，中止且不覆寫')
    index = finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date=FETCH_START, end_date=end)
    taiex = [{'date': str(d).replace('-', '')[:8], 'close': float(c)}
             for d, c in zip(index['date'], index['close']) if float(c) > 0]
    stocks = []
    for u in universe:
        bars = prices[u['id']]
        s = lab.Series(u['id'], u['name'], u['sector'], [{'date': d, **bars[d]} for d in sorted(bars)])
        s.open = [bars[d]['open'] or bars[d]['close'] for d in s.dates]   # 開盤價缺漏（0）時用收盤價
        stocks.append(s)
    return stocks, taiex, prices[BENCH_ID]


def main() -> None:
    today = date.today()
    stocks, taiex, etf = load_data(today)
    flags = market_flags(taiex)
    # 0050 停牌日的開盤、收盤都沿用前一日收盤
    every_day = sorted({d for s in stocks for d in s.dates} | {r['date'] for r in taiex})
    px = pd.DataFrame({d: etf.get(d, {}) for d in every_day}, index=['open', 'close'], dtype=float).T
    px = px.where(px > 0)
    px['close'] = px['close'].ffill()
    bench = {'close': px['close'].to_dict(), 'open': px['open'].fillna(px['close']).to_dict()}

    last = taiex[-1]['date']
    start_3y = (pd.Timestamp(today) - pd.DateOffset(months=36)).strftime('%Y%m%d')
    windows = [('近 3 年', start_3y, last)]
    windows += [(label, max(a, start_3y), b or last) for label, a, b in LEGS if (b or last) > start_3y]
    days = [r['date'] for r in taiex if r['date'] >= start_3y]
    hits = gate_hits(stocks, days)
    out = {'generated_at': f'{pd.Timestamp.now():%Y-%m-%d %H:%M}', 'universe': len(stocks),
           'max_positions': rules.MAX_CONCURRENT, 'windows': [], 'source_note': fallback_note(),
           'rules': {
               'current': f'加權指數收盤站上 {rules.TAIEX_MA_DAYS} 日均線才進場；買進後不看大盤，只等個股停利停損。',
               'new': f'加權指數收盤同時站上 {rules.TAIEX_MA_DAYS} 日與 20 日均線才進場；'
                      f'跌到 {rules.TAIEX_MA_DAYS} 日均線以下，隔天開盤全部出場。'}}
    for label, start, end in windows:
        span = [d for d in days if start <= d <= end]
        out['windows'].append({
            'label': label, 'start': span[0], 'end': span[-1],
            'bench': hold_stats([bench['close'][d] for d in span]),
            'exits': compare([h for h in hits if start <= h[0] <= end], span, flags, bench),
        })
    (ROOT / 'docs' / 'market_exit.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    for w in out['windows']:
        print(f"\n{w['label']} {w['start']}～{w['end']}  0050 {w['bench']}")
        for ex in w['exits'].values():
            for name in ('current', 'new'):
                x = ex[name]
                print(f"  {ex['label']} {name:7s} 投組 {x['port_ret']:+.1f}% 回撤 {x['port_dd']:.1f}% "
                      f"{x['n']} 筆 勝率 {x.get('win_rate')}% 平均 {x.get('avg_ret')}% vs0050 {x['excess']} "
                      f"大盤出場 {x['market_exits']}")


if __name__ == '__main__':
    main()
