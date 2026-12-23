"""
每日報告訊號的回測：同一批訊號跑 14 種出場，另加一組「現行規則」。
算法全部在 engine.py，這裡只負責收集訊號、抓股價、存檔。

用法：python scripts/backtest.py [--start YYYYMMDD] [--action-list] [--no-notion] [--output 檔名]
"""
import argparse
import json
from pathlib import Path
from datetime import datetime

import pandas as pd

import engine
import rules
from benchmark import BENCH_ID, Benchmark
from datafeed import fallback_note, finmind_fetch
from price_adjust import adjust_bars, fetch_events

BACKTEST_START = '20260301'
WARMUP_DAYS = 120        # 起始日前多抓的日曆天數：動能標籤與閘門需 60 根 K 棒
CURRENT = 'CURRENT'      # 結果中「現行規則」的代號：正式持倉的閘門＋HYBRID＋持倉上限


# ── 信號收集 ──────────────────────────────────────────────────────────────────

def _reports(reports_dir: str, start_date: str):
    """依日期產出每日報告 (YYYYMMDD, summary)。"""
    p = Path(reports_dir)
    if not p.is_dir():
        print(f"  ⚠️  找不到報告目錄：{reports_dir}")
        return
    for f in sorted(p.glob('*/summary.json')):
        date_str = f.parent.name
        if len(date_str) != 8 or not date_str.isdigit() or date_str < start_date:
            continue
        try:
            yield date_str, json.loads(f.read_text(encoding='utf-8'))
        except ValueError as e:
            print(f"  ⚠️  {date_str} 讀取失敗：{e}")


def load_buy_signals(reports_dir: str = 'daily_reports',
                     start_date: str = BACKTEST_START,
                     action_list: bool = False) -> list[dict]:
    """
    讀所有 daily_reports/*/summary.json，回傳 BUY 訊號清單（已去重）。
    action_list=True 以現行行動清單規則重建：雙篩選（族群強勢自 2026-09-24 起只當標籤、不過濾，
    見 daily_scan.REQUIRE_STRONG_SECTOR）；乖離率閘門需股價，由 filter_bias_ma10() 於抓價後套用。
    不直接讀 summary['qualified']：2026-07 前存下的清單是加閘門前的舊定義，前後不一致。
    （舊 summary 無 cv_max_dd，雙篩選不檢查這一項。）
    回傳格式：[{'date', 'stock_id', 'stock_name', 'signal_close', 'cv_sharpe', 'cv_win_rate'}, ...]
    """
    signals = []
    seen = set()   # (date, stock_id)
    for date_str, summary in _reports(reports_dir, start_date):
        stocks = [st for sec in summary.get('sectors', {}).values()
                  for st in sec.get('stocks', []) if st.get('signal') == 'BUY']
        for stock in stocks:
            stock_id = stock.get('id')
            stock_name = stock.get('name', '')
            signal_close = stock.get('price')
            cv_sharpe = stock.get('cv_sharpe', 0) or 0
            cv_win_rate = stock.get('cv_win_rate', 0) or 0
            if not stock_id or signal_close is None:
                continue
            if action_list and not rules.passes_dual_filter(stock):
                continue
            key = (date_str, stock_id)
            if key in seen:
                continue
            seen.add(key)
            signals.append({
                'date': date_str,
                'stock_id': stock_id,
                'stock_name': stock_name,
                'signal_close': signal_close,
                'cv_sharpe': cv_sharpe,
                'cv_win_rate': cv_win_rate,
                **({'cv_max_dd': stock['cv_max_dd']} if 'cv_max_dd' in stock else {}),
            })

    label = '行動清單（未套乖離）' if action_list else '全 BUY'
    print(f"  📋 {label}：共 {len(signals)} 筆訊號（{start_date} 起）")
    return signals


def filter_bias_ma10(signals: list[dict], price_data: dict) -> list[dict]:
    """行動清單乖離率閘門：訊號日收盤相對 MA10 乖離 ≤ rules.MAX_BIAS_MA10（%）。
    MA10 資料不足者剔除（與 daily_scan 缺值保守剔除一致）。
    price_data 為還原價；daily_scan 用未還原價，MA10 窗口內遇除權息時乖離會略有差異。"""
    out = []
    for s in signals:
        px = price_data.get(s['stock_id'], {})
        closes = [px[d]['close'] for d in sorted(px) if d <= s['date']]
        if s['date'] not in px or len(closes) < 10:
            continue
        ma10 = sum(closes[-10:]) / 10
        if rules.bias_ma10(closes[-1], ma10) <= rules.MAX_BIAS_MA10:
            out.append(s)
    print(f"  📋 行動清單（套乖離≤{rules.MAX_BIAS_MA10}%）：{len(out)} 筆")
    return out


def load_gate_signals(price_data: dict, start_date: str, reports_dir: str = 'daily_reports') -> list[dict]:
    """現行規則的進場訊號：每日報告的 BUY 訊號，通過正式持倉閘門（rules.passes_gate）者。

    個股均線以報告為準；2026-06-17 前的報告沒有存均線，改由日 K 重算。
    大盤狀態一律由加權指數日 K 判斷：2026-12-15 的報告曾因資料抓不到而誤記為多頭。
    """
    taiex = _closes(price_data.get('TAIEX') or {})
    signals = {}
    for date_str, summary in _reports(reports_dir, start_date):
        ma = _ma(taiex, date_str, rules.TAIEX_MA_DAYS)
        bull = None if ma is None else taiex[date_str] > ma
        for sec in summary.get('sectors', {}).values():
            for st in sec.get('stocks', []):
                if st.get('signal') != 'BUY' or (date_str, st['id']) in signals:
                    continue
                stock = st
                if 'ma60' not in st:
                    closes = _closes(price_data.get(st['id']) or {})
                    stock = {**st, 'price': closes.get(date_str),
                             **{f'ma{n}': _ma(closes, date_str, n) for n in (5, 10, 20, 60)}}
                if rules.passes_gate(stock, bull):
                    signals[date_str, st['id']] = {'date': date_str, 'stock_id': st['id'],
                                                   'stock_name': st.get('name', ''), 'sharpe': st.get('cv_sharpe')}
    print(f"  📋 現行規則（正式持倉閘門）：{len(signals)} 筆")
    return list(signals.values())


def _closes(bars: dict) -> dict:
    """{日期: 收盤}，依日期排序並排除停牌日。"""
    return {d: bars[d]['close'] for d in sorted(bars) if bars[d]['close'] > 0}


def _ma(closes: dict, date_str: str, n: int) -> float | None:
    """date_str 當天的 n 日均線；當天沒有收盤或天數不足時為 None。"""
    window = [c for d, c in closes.items() if d <= date_str][-n:]
    return sum(window) / n if date_str in closes and len(window) == n else None


def _ema(values: list[float], span: int) -> list[float]:
    """同 pandas ewm(span, adjust=False)。"""
    a = 2 / (span + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(a * v + (1 - a) * out[-1])
    return out


def signal_tags(sig: dict, bars: dict) -> dict:
    """訊號日當天的參考訊號，定義與線上一致，供網頁交易紀錄標示：
      momentum    動能進場：量比≥1.2 或 MACD柱>0且增長（build_docs.entry_strategy）
      dual        雙篩選（rules.passes_dual_filter）
      action_list 今日行動清單：雙篩選＋乖離 MA10（filter_bias_ma10）
    值為 True/False；訊號日前股價不足以判定時為 None（前端顯示「?」），不當成未命中。"""
    dual = rules.passes_dual_filter({**sig, 'signal': 'BUY'})
    days = [d for d in sorted(bars) if d <= sig['date'] and bars[d]['close'] > 0]
    if not days or days[-1] != sig['date']:
        return {'momentum': None, 'dual': dual, 'action_list': None if dual else False}
    closes = [bars[d]['close'] for d in days]

    momentum = None
    if len(days) >= 60:                    # MACD 暖身，同 backtest_entry_lab.build_features
        vols = [bars[d].get('volume') or 0 for d in days[-20:]]
        vma20 = sum(vols) / 20
        macd = [f - s for f, s in zip(_ema(closes, 12), _ema(closes, 26))]
        hist = [m - s for m, s in zip(macd, _ema(macd, 9))]
        momentum = (vma20 > 0 and vols[-1] / vma20 >= 1.2) or (hist[-1] > 0 and hist[-1] > hist[-2])

    action_list = dual
    if dual:
        ma10 = sum(closes[-10:]) / 10
        action_list = rules.bias_ma10(closes[-1], ma10) <= rules.MAX_BIAS_MA10 if len(closes) >= 10 else None
    return {'momentum': momentum, 'dual': dual, 'action_list': action_list}


# ── 價格抓取 ──────────────────────────────────────────────────────────────────

def fetch_price_data(stock_ids: list[str], start: str, end: str) -> dict:
    """
    從 FinMind 批次下載 OHLC，回傳含息還原價（除權息、減資、分割、面額變更，見 price_adjust）：
    {stock_id: {date_str: {'open','high','low','close','volume': float}}}
    start/end 格式：'YYYY-MM-DD'
    FinMind 欄名：max=high, min=low
    股價或事件表任一抓取失敗即回空資料（backtest_all 據此中止，不發佈半還原的結果）。
    """
    print(f"  📥 下載 OHLC：{start} ~ {end}（{len(stock_ids)} 檔）")
    price_data: dict[str, dict] = {}
    for sid in stock_ids:
        try:
            # finmind_fetch：第一組金鑰額度用完會自動換下一組
            df = finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date=start, end_date=end)
            if df is None or df.empty:
                price_data[sid] = {}
                continue
            df['date'] = pd.to_datetime(df['date']).dt.strftime('%Y%m%d')
            bars = {
                row['date']: {
                    'open' : float(row['open']),
                    'high' : float(row.get('max', row['open'])),
                    'low'  : float(row.get('min', row['close'])),
                    'close': float(row['close']),
                    'volume': float(row.get('Trading_Volume') or 0),
                }
                for _, row in df.iterrows()
            }
            price_data[sid] = adjust_bars(bars, fetch_events(sid, start, end))
        except Exception as e:
            print(f"    ⚠️  {sid} 下載失敗：{e}")
            price_data[sid] = {}
    return price_data


# ── 完整回測 ──────────────────────────────────────────────────────────────────

def run_all(signals: list[dict], gate_signals: list[dict], price_data: dict, bench: Benchmark) -> dict:
    """現行規則 1 組（不受訊號來源影響）＋ signals 的 14 種出場，回傳 {代號: {'stats', 'trades'}}。"""
    combos = {CURRENT: engine.simulate(gate_signals, price_data, 'HYBRID', bench, rules.MAX_CONCURRENT)}
    combos.update({rule: engine.simulate(signals, price_data, rule, bench) for rule in engine.EXIT_RULES})
    for key, combo in combos.items():
        s = combo['stats']
        if s['n']:
            vs = '' if s['excess_return'] is None else f"  vs 0050 {s['excess_return']:+.1f}pp"
            print(f"      {key:<10} 勝率 {s['win_rate']:.0%}  已結算 {s['n']}  未平倉 {s['open_count']}  "
                  f"平均 {s['avg_ret']:+.1f}%{vs}")
    return combos


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description='每日報告訊號的回測')
    parser.add_argument('--no-notion', action='store_true', help='跳過 Notion 上傳')
    parser.add_argument('--start', default=BACKTEST_START, help='回測起始日 YYYYMMDD')
    parser.add_argument('--action-list', action='store_true', help='只用今日行動清單進場')
    parser.add_argument('--output', default='backtest_results/backtest_results.json', help='結果輸出檔名')
    args = parser.parse_args()
    today = datetime.now()

    print("【Step 1】收集訊號")
    buys = load_buy_signals(start_date=args.start)
    if not buys:
        print("  ❌ 無 BUY 訊號，終止")
        return

    print("\n【Step 2】抓取股價")
    start_fmt = (datetime.strptime(args.start, '%Y%m%d') - pd.Timedelta(days=WARMUP_DAYS)).strftime('%Y-%m-%d')
    end_fmt = today.strftime('%Y-%m-%d')
    price_data = fetch_price_data(['TAIEX', *sorted({s['stock_id'] for s in buys})], start_fmt, end_fmt)
    bench = Benchmark(fetch_price_data([BENCH_ID], start_fmt, end_fmt).get(BENCH_ID, {}))
    if not bench.days:
        print(f"  ⚠️  {BENCH_ID} 股價抓取失敗，本次結果不含 0050 同期比較")
    if not price_data['TAIEX']:
        print("  ⚠️  加權指數抓取失敗，「現行規則」沒有進場訊號")

    print("\n【Step 3】執行回測")
    signals = buys
    if args.action_list:
        signals = filter_bias_ma10(load_buy_signals(start_date=args.start, action_list=True), price_data)
    combos = run_all(signals, load_gate_signals(price_data, args.start), price_data, bench)

    traded = {(t['stock_id'], t['signal_date']) for c in combos.values() for t in c['trades']}
    end = today.strftime('%Y%m%d')
    results = {
        'generated_at': today.isoformat(),
        'date_range': {'start': args.start, 'end': end},
        # 0050 整段買進持有，僅供標示大盤背景；勝負以各組合 stats 的逐筆超額報酬為準
        'benchmark': bench.period(args.start, end),
        'total_signals': len(signals),
        # 網頁交易紀錄的參考訊號；在此計算是因為 build_backtest_docs 執行時已沒有股價
        'signal_tags': {f"{s['stock_id']}_{s['date']}": signal_tags(s, price_data[s['stock_id']])
                        for s in buys if (s['stock_id'], s['date']) in traded},
        'combinations': combos,
        'source_note': fallback_note(),
    }
    Path(args.output).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print(f"\n  ✅ 結果已存至 {args.output}")

    if not args.no_notion:
        from notion_upload import upload_backtest_results
        print(f"  ✅ Notion 頁面：{upload_backtest_results(results)}")


if __name__ == '__main__':
    main()
