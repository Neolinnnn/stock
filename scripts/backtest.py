"""
回測系統：9 種停利/停損組合勝率分析（進階出場邏輯）
用法：python scripts/backtest.py [--no-notion]
"""
import sys, os, json, argparse, math
import pandas as pd
from pathlib import Path
from datetime import datetime

import rules
from benchmark import BENCH_ID, Benchmark, excess_stats
from price_adjust import adjust_bars, fetch_events

# TP / SL 組合
TP_LIST = [0.15, 0.18, 0.20]
SL_LIST = [0.10, 0.12, 0.15]
BACKTEST_START = '20260301'
PER_TRADE = 3000         # 每筆投入
MAX_PER_STOCK = 10000    # 同一檔同時持有的投入上限；出場後釋放
WARMUP_DAYS = 120        # 起始日前多抓的日曆天數：動能標籤需 60 根 K 棒、均線出場需 MA10


# ── 工具函式 ──────────────────────────────────────────────────────────────────

def calc_next_trading_day(date_str: str, trading_days: list[str]) -> str | None:
    """取 date_str 之後的第一個交易日；若 date_str 不在清單也從清單找第一個比它大的。"""
    trading_days = sorted(trading_days)
    for d in trading_days:
        if d > date_str:
            return d
    return None


def simulate_position(
    entry_date: str,
    entry_price: float,
    amount: float,
    prices: dict,          # {date_str: close_price}
    trading_days: list[str],
    tp: float,
    sl: float,
) -> dict:
    """
    模擬單筆持倉，逐日用收盤價判斷 TP/SL。
    回傳 {'result': WIN/LOSS/OPEN, 'exit_date', 'exit_price', 'return_pct', 'holding_days'}
    """
    tp_price = entry_price * (1 + tp)
    sl_price = entry_price * (1 - sl)

    holding = 0
    for d in trading_days:
        if d <= entry_date:
            continue
        close = prices.get(d)
        if close is None:
            continue
        holding += 1
        if close >= tp_price:
            ret = (close - entry_price) / entry_price * 100
            return {'result': 'WIN', 'exit_date': d, 'exit_price': close,
                    'return_pct': round(ret, 2), 'holding_days': holding,
                    'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}
        if close <= sl_price:
            ret = (close - entry_price) / entry_price * 100
            return {'result': 'LOSS', 'exit_date': d, 'exit_price': close,
                    'return_pct': round(ret, 2), 'holding_days': holding,
                    'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}

    return {'result': 'OPEN', 'exit_date': None, 'exit_price': None,
            'return_pct': None, 'holding_days': None,
            'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}


def simulate_position_v2(
    entry_date: str,
    entry_price: float,
    amount: float,
    ohlc_prices: dict,       # {date_str: {'open','high','low','close'}}
    trading_days: list[str],
    tp: float,
    sl: float,
) -> dict:
    """
    追蹤止損出場邏輯（v2，已移除 20 天強制出場）：
    - 追蹤止損：每日更新最高收盤（high_watermark），
      trailing_sl = high_watermark × (1 − sl)，只升不降。
      收盤 <= trailing_sl → 出場（高於進場價=WIN，否則=LOSS）
    - TP：收盤觸及停利
        • 若當日 high > prev_close×1.05（盤中漲逾5%）且收盤仍強
          → PULLBACK 模式（等回吐 open×0.97 再出）
        • 否則 → 隔日開盤出場
    - PULLBACK 模式中追蹤止損同步更新，兩者皆可觸發出場
    """
    tp_price      = entry_price * (1 + tp)
    high_watermark = entry_price
    trailing_sl   = entry_price * (1 - sl)

    state      = 'HOLDING'   # 'HOLDING' | 'SELL_OPEN' | 'PULLBACK'
    prev_close = None
    holding    = 0

    active_days = [d for d in trading_days if d > entry_date]

    for d in active_days:
        px = ohlc_prices.get(d)
        if not px:
            continue
        o = px.get('open', 0)
        h = px.get('high', 0)
        l = px.get('low',  0)
        c = px.get('close', 0)
        if not o or not c or math.isnan(o) or math.isnan(c):
            if c:
                prev_close = c
            continue

        holding += 1

        def _ret(price):
            return round((price - entry_price) / entry_price * 100, 2)

        def _rec(result, price, hdays=holding):
            return {'result': result, 'exit_date': d, 'exit_price': round(price, 2),
                    'return_pct': _ret(price), 'holding_days': hdays,
                    'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}

        # ── 待售：隔日開盤賣 ──
        if state == 'SELL_OPEN':
            return _rec('WIN', o)

        # ── 更新追蹤止損 ──
        if c > high_watermark:
            high_watermark = c
            trailing_sl    = high_watermark * (1 - sl)

        # ── 回吐等待（TP 後追蹤模式） ──
        if state == 'PULLBACK':
            target = o * 0.97
            if l <= target:
                return _rec('WIN', target)
            if c <= trailing_sl:
                return _rec('WIN' if c > entry_price else 'LOSS', c)
            prev_close = c
            continue

        # ── HOLDING：追蹤止損 → TP ──
        if c <= trailing_sl:
            return _rec('WIN' if c > entry_price else 'LOSS', c)

        if c >= tp_price:
            intraday_strong = (prev_close is not None and h > 0
                               and (h - prev_close) / prev_close > 0.05)
            close_still_strong = (prev_close is not None
                                  and (c - prev_close) / prev_close >= 0.05)
            state = 'PULLBACK' if (intraday_strong and close_still_strong) else 'SELL_OPEN'

        prev_close = c

    return {'result': 'OPEN', 'exit_date': None, 'exit_price': None,
            'return_pct': None, 'holding_days': holding,
            'exit_state': state,
            'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}


def simulate_position_ma(
    entry_date: str,
    entry_price: float,
    amount: float,
    ohlc_prices: dict,       # {date_str: {'open','close',...}}，須含進場前資料供均線暖身
    trading_days: list[str],
) -> dict:
    """
    均線分批出場：收盤跌破 MA5 → 隔日開盤賣一半；收盤跌破 MA10 → 隔日開盤出清剩餘。
    兩條件同日成立則隔日全數出清。return_pct 為兩半部位平均報酬，
    exit_price 為兩半平均出場價。只賣出一半時仍視為 OPEN。
    """
    closes = []              # 至今收盤序列（含進場前），算均線用
    half_px = None
    pend_half = pend_all = False
    holding = 0
    for d in trading_days:
        px = ohlc_prices.get(d)
        if not px:
            continue
        o, c = px.get('open', 0), px.get('close', 0)
        if not c or math.isnan(c):
            continue
        if d > entry_date:
            holding += 1
            if pend_all and o:
                exit_px = o if half_px is None else (half_px + o) / 2
                ret = round((exit_px - entry_price) / entry_price * 100, 2)
                return {'result': 'WIN' if ret > 0 else 'LOSS', 'exit_date': d,
                        'exit_price': round(exit_px, 2), 'return_pct': ret,
                        'holding_days': holding, 'entry_date': entry_date,
                        'entry_price': entry_price, 'amount': amount}
            if pend_half and o:
                half_px, pend_half = o, False
        closes.append(c)
        if d <= entry_date:
            continue
        ma5 = sum(closes[-5:]) / 5 if len(closes) >= 5 else None
        ma10 = sum(closes[-10:]) / 10 if len(closes) >= 10 else None
        if ma10 is not None and c < ma10:
            pend_all = True
        elif half_px is None and ma5 is not None and c < ma5:
            pend_half = True
    return {'result': 'OPEN', 'exit_date': None, 'exit_price': None,
            'return_pct': None, 'holding_days': holding,
            'exit_state': 'HALF_SOLD' if half_px is not None else 'HOLDING',
            'entry_date': entry_date, 'entry_price': entry_price, 'amount': amount}


def calc_stats(trades: list) -> dict:
    """計算已出場交易的勝率、平均報酬、平均持有天數。OPEN 不計入。
    交易帶 bench_return_pct（0050 同期報酬）時另附超額報酬統計，見 benchmark.excess_stats。"""
    closed = [t for t in trades if t['result'] != 'OPEN']
    wins   = [t for t in closed if t['result'] == 'WIN']
    losses = [t for t in closed if t['result'] == 'LOSS']
    total  = len(closed)

    win_rate   = len(wins) / total if total else 0
    avg_return = sum(t['return_pct'] for t in closed) / total if total else 0
    avg_hold   = sum(t['holding_days'] for t in closed) / total if total else 0

    return {
        'total': total,
        'wins': len(wins),
        'losses': len(losses),
        'open_count': len(trades) - total,
        'win_rate': round(win_rate, 4),
        'avg_return': round(avg_return, 4),
        'avg_holding_days': round(avg_hold, 1),
        **excess_stats([(t['return_pct'], t.get('bench_return_pct')) for t in closed]),
    }


# ── 信號收集 ──────────────────────────────────────────────────────────────────

def load_buy_signals(reports_dir: str = 'daily_reports',
                     start_date: str = BACKTEST_START,
                     qualified_only: bool = False,
                     action_list: bool = False) -> list[dict]:
    """
    讀所有 daily_reports/*/summary.json，回傳 BUY 訊號清單（已去重）。
    qualified_only=True 時額外要求通過雙篩選（rules.passes_dual_filter）。
    action_list=True 以現行行動清單規則重建：雙篩選（族群強勢自 2026-09-24 起只當標籤、不過濾，
    見 daily_scan.REQUIRE_STRONG_SECTOR）；乖離率閘門需股價，由 filter_bias_ma10() 於抓價後套用。
    不直接讀 summary['qualified']：2026-07 前存下的清單是加閘門前的舊定義，前後不一致。
    （舊 summary 無 cv_max_dd，雙篩選不檢查這一項。）
    回傳格式：[{'date', 'stock_id', 'stock_name', 'signal_close', 'cv_sharpe', 'cv_win_rate'}, ...]
    """
    signals = []
    seen = set()   # (date, stock_id)

    p = Path(reports_dir)
    if not p.is_dir():
        print(f"  ⚠️  找不到報告目錄：{reports_dir}")
        return []

    for date_dir in sorted(p.iterdir()):
        if not date_dir.is_dir():
            continue
        date_str = date_dir.name
        if len(date_str) != 8 or not date_str.isdigit():
            continue
        if date_str < start_date:
            continue
        summary_file = date_dir / 'summary.json'
        if not summary_file.exists():
            continue

        try:
            summary = json.loads(summary_file.read_text(encoding='utf-8'))
        except Exception as e:
            print(f"  ⚠️  {date_str} 讀取失敗：{e}")
            continue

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
            if (qualified_only or action_list) and not rules.passes_dual_filter(stock):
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

    label = '行動清單（未套乖離）' if action_list else '雙條件達標' if qualified_only else '全 BUY'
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

def fetch_price_data(dl, stock_ids: list[str],
                     start: str, end: str) -> dict:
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
            df = dl.taiwan_stock_daily(stock_id=sid, start_date=start, end_date=end)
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


def get_sorted_trading_days(price_data: dict) -> list[str]:
    """從價格資料中萃取所有交易日（排序）。"""
    days = set()
    for stock_prices in price_data.values():
        days.update(stock_prices.keys())
    return sorted(days)


# ── 完整回測 ──────────────────────────────────────────────────────────────────

def run_backtest_combo(
    signals: list[dict],
    price_data: dict,
    trading_days: list[str],
    tp: float,
    sl: float,
    fixed: bool = False,
    ma_exit: bool = False,
    bench: Benchmark | None = None,
) -> dict:
    """
    執行單一 (TP, SL) 組合的完整回測。fixed=True 用固定停利停損（收盤判斷），否則追蹤止損。
    ma_exit=True 改用均線分批出場（忽略 tp/sl）。
    同一檔可重複買入，但同時持有的投入不超過 MAX_PER_STOCK；各組合出場日不同，故在此逐筆判斷。
    bench 有值時，已出場交易附 bench_return_pct（同一進出場日買 0050 的報酬）。
    回傳 {'stats': {...}, 'trades': [...]}
    """
    trades = []
    lots: dict[str, list[dict]] = {}   # 各股已進場的交易，用來計算進場日仍持有的投入
    for sig in sorted(signals, key=lambda s: s['date']):
        sid = sig['stock_id']
        signal_date = sig['date']

        # 找進場日（訊號日的下一交易日）
        entry_date = calc_next_trading_day(signal_date, trading_days)
        if entry_date is None:
            continue

        # 進場價（開盤價）
        stock_prices = price_data.get(sid, {})
        entry_info = stock_prices.get(entry_date)
        if not entry_info:
            print(f"    ⚠️  {sid} {entry_date} 開盤價缺失，跳過")
            continue
        entry_price = entry_info['open']
        if entry_price <= 0 or math.isnan(entry_price):
            continue

        held = sum(t['amount'] for t in lots.get(sid, [])
                   if not t['exit_date'] or t['exit_date'] >= entry_date)
        amount = min(PER_TRADE, MAX_PER_STOCK - held)
        if amount <= 0:
            continue

        # 收集進場日之後的 OHLC 序列
        ohlc_prices = {d: v for d, v in stock_prices.items() if d > entry_date}

        days = [d for d in trading_days if d >= entry_date]
        if ma_exit:
            trade = simulate_position_ma(entry_date, entry_price, amount,
                                         stock_prices, trading_days)
        elif fixed:
            trade = simulate_position(
                entry_date=entry_date, entry_price=entry_price, amount=amount,
                prices={d: v['close'] for d, v in ohlc_prices.items()},
                trading_days=days, tp=tp, sl=sl,
            )
        else:
            trade = simulate_position_v2(
                entry_date=entry_date,
                entry_price=entry_price,
                amount=amount,
                ohlc_prices=ohlc_prices,
                trading_days=days,
                tp=tp, sl=sl,
            )
        trade['stock_id'] = sid
        trade['stock_name'] = sig['stock_name']
        trade['signal_date'] = signal_date
        trade['tp'] = tp
        trade['sl'] = sl
        if bench is not None and trade['exit_date']:
            trade['bench_return_pct'] = bench.ret_pct(entry_date, trade['exit_date'])
        trades.append(trade)
        lots.setdefault(sid, []).append(trade)

    return {'stats': calc_stats(trades), 'trades': trades}


def run_all_backtests(
    signals: list[dict],
    price_data: dict,
    trading_days: list[str],
    fixed: bool = False,
    bench: Benchmark | None = None,
) -> dict:
    """執行全部 9 組 TP×SL 組合，回傳結果字典。"""
    combinations = {}
    for tp in TP_LIST:
        for sl in SL_LIST:
            key = f"TP{int(tp*100)}_SL{int(sl*100)}"
            print(f"  🔄 回測 {key} ...")
            result = run_backtest_combo(signals, price_data, trading_days, tp, sl, fixed,
                                        bench=bench)
            combinations[key] = result
            s = result['stats']
            vs = f"  vs 0050 {s['excess_return']:+.1f}pp" if 'excess_return' in s else ''
            print(f"      勝率 {s['win_rate']:.1%}  交易數 {s['total']}  "
                  f"未實現 {s['open_count']}  avg報酬 {s['avg_return']:+.1f}%{vs}")
    print("  🔄 回測 MA5_MA10（跌破MA5賣半、跌破MA10清倉）...")
    combinations['MA5_MA10'] = run_backtest_combo(
        signals, price_data, trading_days, None, None, ma_exit=True, bench=bench)
    return combinations


# ── 主程式 ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description='台股族群掃描回測')
    parser.add_argument('--no-notion',       action='store_true', help='跳過 Notion 上傳')
    parser.add_argument('--qualified-only',  action='store_true', help='只回測雙條件達標個股')
    parser.add_argument('--compare',         action='store_true', help='同時回測全BUY與雙條件，對比輸出')
    parser.add_argument('--start', default=BACKTEST_START, help='回測起始日 YYYYMMDD')
    parser.add_argument('--action-list', action='store_true', help='只用今日行動清單（summary qualified）進場')
    parser.add_argument('--fixed', action='store_true', help='固定停利停損（非追蹤止損）')
    parser.add_argument('--output', default='', help='結果輸出檔名（預設 backtest_results/backtest_results.json）')
    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"  台股回測系統  起始日：{args.start}")
    print(f"{'='*60}\n")

    # Step 1: 收集訊號
    print("【Step 1】收集 BUY 訊號")
    from datetime import date as dt_date

    signals_all  = load_buy_signals(start_date=args.start, action_list=args.action_list)
    signals_qual = (signals_all if args.action_list
                    else load_buy_signals(start_date=args.start, qualified_only=True))
    if not signals_all:
        print("  ❌ 無 BUY 訊號，終止")
        return

    # Step 2: 抓開盤價（兩組共用同一份價格資料；行動清單的乖離閘門也需要）
    print("\n【Step 2】抓取開盤/收盤價")
    from finmind_client import get_dataloader
    dl = get_dataloader()
    start_fmt = (datetime.strptime(args.start, '%Y%m%d') - pd.Timedelta(days=WARMUP_DAYS)).strftime('%Y-%m-%d')
    end_fmt = dt_date.today().strftime('%Y-%m-%d')
    price_data = fetch_price_data(dl, sorted({s['stock_id'] for s in signals_all}), start_fmt, end_fmt)
    trading_days = get_sorted_trading_days(price_data)
    print(f"  共 {len(trading_days)} 個交易日")
    # 回測標準：與 0050 同期績效比較（逐筆同進出場日），不併入 price_data 以免混入交易日
    bench = Benchmark(fetch_price_data(dl, [BENCH_ID], start_fmt, end_fmt).get(BENCH_ID, {}))
    if not bench.days:
        print(f"  ⚠️  {BENCH_ID} 股價抓取失敗，本次結果不含 0050 同期比較")

    if args.action_list:
        signals_all = signals_qual = filter_bias_ma10(signals_all, price_data)

    print(f"  全 BUY：{len(signals_all)} 筆　雙條件達標：{len(signals_qual)} 筆")
    if not signals_all:
        print("  ❌ 無訊號，終止")
        return

    # Step 3: 執行回測
    if args.qualified_only:
        # 只跑雙條件
        print("\n【Step 3】執行 9 組回測（雙條件達標）")
        combos_qual = run_all_backtests(signals_qual, price_data, trading_days, args.fixed, bench)
        combos_all  = None
    elif args.compare:
        # 兩組都跑
        print("\n【Step 3a】執行 9 組回測（全 BUY）")
        combos_all  = run_all_backtests(signals_all,  price_data, trading_days, args.fixed, bench)
        print("\n【Step 3b】執行 9 組回測（雙條件達標）")
        combos_qual = run_all_backtests(signals_qual, price_data, trading_days, args.fixed, bench)
    else:
        # 預設只跑全 BUY
        print("\n【Step 3】執行 9 組回測（全 BUY）")
        combos_all  = run_all_backtests(signals_all,  price_data, trading_days, args.fixed, bench)
        combos_qual = None

    # Step 4: 存檔
    out_path = Path(args.output) if args.output else Path('backtest_results/backtest_results.json')
    results = {
        'generated_at': datetime.now().isoformat(),
        'date_range': {'start': args.start, 'end': dt_date.today().strftime('%Y%m%d')},
        # 0050 整段買進持有，僅供標示大盤背景；勝負以各組合 stats 的逐筆超額報酬為準
        'benchmark': bench.period(args.start, dt_date.today().strftime('%Y%m%d')),
        'total_signals':         len(signals_all),
        'qualified_signals':     len(signals_qual),
        # 網頁交易紀錄的參考訊號；在此計算是因為 build_backtest_docs 執行時已沒有股價
        'signal_tags': {f"{s['stock_id']}_{s['date']}": signal_tags(s, price_data.get(s['stock_id'], {}))
                        for s in signals_all},
        'combinations': {
            k: {'stats': v['stats'], 'trades': v['trades']}
            for k, v in (combos_all or {}).items()
        },
        'combinations_qualified': {
            k: {'stats': v['stats'], 'trades': v['trades']}
            for k, v in (combos_qual or {}).items()
        } if combos_qual else {},
    }
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str),
                        encoding='utf-8')
    print(f"\n  ✅ 結果已存至 {out_path}")

    # Step 5: 上傳 Notion
    if not args.no_notion:
        print("\n【Step 5】上傳 Notion")
        from notion_upload import upload_backtest_results
        page_id = upload_backtest_results(results)
        print(f"  ✅ Notion 頁面：{page_id}")
    else:
        print("\n【Step 5】跳過 Notion 上傳")

    print(f"\n{'='*60}")
    print("  回測完成！")
    print(f"{'='*60}\n")


if __name__ == '__main__':
    main()
