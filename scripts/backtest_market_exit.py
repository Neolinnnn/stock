# -*- coding: utf-8 -*-
"""大盤轉弱規則：只擋買進（現行做法）vs 轉弱就全賣（新做法），僅供比較、尚未採用。

現行做法只在加權指數跌破 MA60 時擋新進場，手上部位沒有大盤出場條件。新做法改為：
- 進場：加權指數收盤同時站上 MA60 與 MA20
- 出場：加權指數收盤跌到 MA60 以下，次一交易日開盤全部出場

其餘（BUY 訊號、CV、多頭排列、乖離、持倉上限與名額排序）兩套相同，進出場與統計由 engine 計算。
訊號以現在的選股規則與追蹤名單回頭逐日重算（只用當日以前的價格），名單含後見之明，結果偏樂觀；
「現行規則」的正式成績以當時每日報告的訊號為準，見回測頁（backtest.CURRENT）。

用法：python scripts/backtest_market_exit.py
輸出：docs/market_exit.json（回測頁「大盤轉弱規則」區塊）
規格：docs/superpowers/specs/2026-12-23-market-exit-compare-design.md
"""
import json
from datetime import date
from pathlib import Path

import pandas as pd

import backtest_signal_lab as lab
import rules
from backtest import fetch_price_data
from benchmark import BENCH_ID, Benchmark
from datafeed import fallback_note, finmind_fetch
from engine import portfolio, simulate

ROOT = Path(__file__).parent.parent
FETCH_START = lab.FETCH_START     # CV 需約 500 根暖身
EXITS = {
    'HYBRID': ('正式持倉的出場', 'HYBRID'),
    'TP15SL10': ('停利 15%／停損 10%', 'TP15_SL10'),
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


def hold_stats(closes: list[float]) -> dict:
    """整段持有的報酬與最大回撤（%），欄名同 engine.portfolio。"""
    peak = worst = 0.0
    for c in closes:
        peak = max(peak, c)
        worst = min(worst, c / peak - 1)
    return {'port_ret': round((closes[-1] / closes[0] - 1) * 100, 1), 'port_dd': round(worst * 100, 1)}


def _run(signals: list[dict], bars: dict, dates: list[str], rule: str, bench: Benchmark,
         exit_days: set = frozenset()) -> dict:
    """持倉上限內的交易統計＋投組報酬與回撤＋因大盤轉弱賣出的筆數。"""
    r = simulate(signals, bars, rule, bench, rules.MAX_CONCURRENT, exit_days)
    return {**r['stats'], **portfolio(r['trades'], bars, dates, rules.MAX_CONCURRENT),
            'market_exits': sum(t['reason'] == 'MARKET' and not t['open'] for t in r['trades'])}


def compare(signals: list[dict], bars: dict, dates: list[str], flags: tuple[set, set, set], bench: Benchmark) -> dict:
    """signals 已過個股條件、未套大盤條件；current 只擋買進，new 另在轉弱隔天全部賣出。"""
    bull, strong, weak = flags
    return {key: {
        'label': label,
        'current': _run([s for s in signals if s['date'] in bull], bars, dates, rule, bench),
        'new': _run([s for s in signals if s['date'] in strong], bars, dates, rule, bench, weak),
    } for key, (label, rule) in EXITS.items()}


def gate_signals(stocks: list, dates: list[str]) -> list[dict]:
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
                hits.append({'date': d, 'stock_id': s.id, 'stock_name': s.name, 'sharpe': sharpe})
    return hits


def load_data(today: date) -> tuple[list, list[dict], dict]:
    """(個股序列, 加權指數日 K, 0050 日 K)；任一檔抓不到即拋錯，不以缺價結果覆寫已發佈的檔案。"""
    end = today.isoformat()
    universe = json.loads((ROOT / 'docs' / 'stocks_index.json').read_text(encoding='utf-8'))
    ids = [u['id'] for u in universe] + [BENCH_ID]
    prices = fetch_price_data(ids, FETCH_START, end)
    empty = [i for i in ids if not prices.get(i)]
    if empty:
        raise RuntimeError(f'股價抓取失敗 {len(empty)} 檔：{empty[:10]}，中止且不覆寫')
    index = finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date=FETCH_START, end_date=end)
    taiex = [{'date': str(d).replace('-', '')[:8], 'close': float(c)}
             for d, c in zip(index['date'], index['close']) if float(c) > 0]
    stocks = []
    for u in universe:
        bars = prices[u['id']]
        stocks.append(lab.Series(u['id'], u['name'], u['sector'], [{'date': d, **bars[d]} for d in sorted(bars)]))
    return stocks, taiex, prices[BENCH_ID]


def main() -> None:
    today = date.today()
    stocks, taiex, etf = load_data(today)
    flags = market_flags(taiex)
    bench = Benchmark(etf)
    bars = {s.id: s.bars for s in stocks}
    # 整段持有 0050：停牌日沿用前一日收盤
    etf_close = pd.Series({d: bench.bars[d]['close'] for d in bench.days}).reindex(
        sorted({*bench.days, *(r['date'] for r in taiex)})).ffill()

    last = taiex[-1]['date']
    start_3y = (pd.Timestamp(today) - pd.DateOffset(months=36)).strftime('%Y%m%d')
    windows = [('近 3 年', start_3y, last)]
    windows += [(label, max(a, start_3y), b or last) for label, a, b in LEGS if (b or last) > start_3y]
    days = [r['date'] for r in taiex if r['date'] >= start_3y]
    signals = gate_signals(stocks, days)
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
            'bench': hold_stats(list(etf_close[span])),
            'exits': compare([s for s in signals if start <= s['date'] <= end], bars, span, flags, bench),
        })
    (ROOT / 'docs' / 'market_exit.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    for w in out['windows']:
        print(f"\n{w['label']} {w['start']}～{w['end']}  0050 {w['bench']}")
        for ex in w['exits'].values():
            for name in ('current', 'new'):
                x = ex[name]
                print(f"  {ex['label']} {name:7s} 投組 {x['port_ret']:+.1f}% 回撤 {x['port_dd']:.1f}% "
                      f"{x['n']} 筆 勝率 {x['win_rate'] or 0:.1%} 平均 {x['avg_ret']}% vs0050 {x['excess_return']} "
                      f"大盤出場 {x['market_exits']}")


if __name__ == '__main__':
    main()
