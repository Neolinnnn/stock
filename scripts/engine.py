"""回測引擎：回測頁與各實驗室共用的唯一算法，入口是 simulate()；統計用 summarize()、
walk_forward()，投組報酬用 portfolio()。

- 進場：訊號日的下一個交易日開盤。進場隔天起，每天用收盤價判斷要不要賣
- 出場：觸發後的下一個交易日開盤成交。收盤後才看得到訊號，當天已來不及用收盤價賣
- 停牌或缺價的日子不算交易日，進出場自動順延
- 同一檔賣出前不重複進場；同時持有上限用 max_positions 指定，名額不足時取 CV 夏普較高者
- 報酬一律扣來回成本，賺賠也以扣完成本判定；0050 對照為同一天開盤買、同一天開盤賣，另扣自己的成本
- 未平倉的交易不算進勝率，以最後收盤價評價，另列「含未平倉」平均

做法的決定見 docs/superpowers/specs/2026-12-23-strategy-engine-rules-design.md。
"""
from bisect import bisect_right
from statistics import median

import rules
from benchmark import Benchmark
from position_tracker import step_holding

MAX_HOLD_DAYS = 60   # 最長持有的交易日數；HYBRID 照正式規則，沒有上限
HALF = 'HALF'        # 出場方式回傳此值＝隔天開盤先賣一半，剩下的續抱


# ── 出場方式：每天收盤後呼叫一次，回傳出場原因或 None（續抱）────────────────────

def _fixed(tp, sl):
    def step(pos, close, ma5, ma10):
        if close >= pos['entry_price'] * (1 + tp):
            return 'TP'
        return 'SL' if close <= pos['entry_price'] * (1 - sl) else None
    return step


def _trailing(sl):
    def step(pos, close, ma5, ma10):
        pos['high_watermark'] = max(pos['high_watermark'], close)
        return 'TRAIL' if close <= pos['high_watermark'] * (1 - sl) else None
    return step


def _ma_half(pos, close, ma5, ma10):
    if ma10 is not None and close < ma10:
        return 'MA10'
    return HALF if 'half_price' not in pos and ma5 is not None and close < ma5 else None


def _hybrid(pos, close, ma5, ma10):
    return step_holding(pos, close, ma10)   # 與正式持倉同一個判斷函式


# 代號 → (顯示名稱, 判斷函式, 最長持有交易日)
EXIT_RULES = {
    **{f'TP{tp}_SL{sl}': (f'停利{tp}% / 停損{sl}%', _fixed(tp / 100, sl / 100), MAX_HOLD_DAYS)
       for tp in (15, 18, 20) for sl in (10, 12, 15)},
    **{f'TRAIL{sl}': (f'追蹤停損{sl}%（不停利）', _trailing(sl / 100), MAX_HOLD_DAYS) for sl in (10, 12, 15)},
    'MA5_MA10': ('跌破MA5賣半 / 跌破MA10清倉', _ma_half, MAX_HOLD_DAYS),
    'HYBRID': ('HYBRID（正式持倉的出場）', _hybrid, None),
}


# ── 單筆交易 ──────────────────────────────────────────────────────────────────

def _tradable(bars: dict) -> tuple[list, list, list]:
    """只留開收盤都有價的日子（NaN > 0 為 False，一併排除）。"""
    days = [d for d in sorted(bars) if (bars[d]['open'] or 0) > 0 and (bars[d]['close'] or 0) > 0]
    return days, [bars[d]['open'] for d in days], [bars[d]['close'] for d in days]


def _trade(signal: dict, prices: tuple, step, max_hold: int | None, bench: Benchmark,
           exit_days: frozenset | set) -> dict | None:
    """一筆訊號從進場走到出場；訊號日之後沒有交易日時回傳 None。"""
    days, opens, closes = prices
    i = bisect_right(days, signal['date'])
    if i == len(days):
        return None
    entry = opens[i]
    pos = {'entry_price': entry, 'phase': 1, 'high_watermark': entry, 'days_since_high': 0}

    def ma(n, j):
        return sum(closes[j - n + 1:j + 1]) / n if j + 1 >= n else None

    reason, j = None, i
    for j in range(i, len(days)):
        if j > i:   # 個股條件從進場隔天開始判斷；大盤轉弱連進場當天也看
            reason = step(pos, closes[j], ma(5, j), ma(10, j))
        if reason == HALF:
            if j + 1 < len(days):
                pos['half_price'] = opens[j + 1]
            reason = None
        if reason is None and max_hold and j - i >= max_hold:
            reason = 'MAX'
        if reason is None and days[j] in exit_days:
            reason = 'MARKET'
        if reason:
            break

    sold = reason is not None and j + 1 < len(days)
    price = opens[j + 1] if sold else closes[-1]
    if 'half_price' in pos:
        price = (pos['half_price'] + price) / 2
    gross = (price / entry - 1) * 100
    exit_date = days[j + 1] if sold else None
    bench_gross = bench.open_ret_pct(days[i], exit_date) if sold else None
    return {
        'stock_id': signal['stock_id'], 'stock_name': signal['stock_name'], 'signal_date': signal['date'],
        'entry_date': days[i], 'entry_price': round(entry, 2),
        'trigger_date': days[j] if reason else None, 'reason': reason,
        'exit_date': exit_date, 'exit_price': round(price, 2) if sold else None,
        'gross_pct': round(gross, 3), 'ret_pct': round(gross - rules.ROUND_TRIP_COST_PCT, 3),
        'bench_pct': None if bench_gross is None else round(bench_gross - rules.BENCH_COST_PCT, 3),
        'days': (j + 1 if sold else len(days) - 1) - i, 'open': not sold,
        **({'half_price': pos['half_price']} if 'half_price' in pos and not sold else {}),
    }


# ── 統計 ──────────────────────────────────────────────────────────────────────

def wilson_lb(wins: int, n: int, z: float = 1.96) -> float:
    """勝率的 Wilson 95% 下界，避免小樣本過度樂觀。"""
    if not n:
        return 0.0
    p = wins / n
    margin = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return (p + z * z / (2 * n) - margin) / (1 + z * z / n)


def summarize(trades: list[dict]) -> dict:
    """勝率、報酬與 vs 0050 只看已結算的交易；沒有可算的項目為 None。"""
    closed = [t for t in trades if not t['open']]
    rets = [t['ret_pct'] for t in closed]
    n, wins = len(rets), sum(r > 0 for r in rets)
    gains, losses = sum(r for r in rets if r > 0), -sum(r for r in rets if r <= 0)
    pairs = [(t['ret_pct'], t['bench_pct']) for t in closed if t['bench_pct'] is not None]

    def mean(xs, digits=2):
        return round(sum(xs) / len(xs), digits) if xs else None

    return {
        'n': n, 'wins': wins, 'losses': n - wins,
        'win_rate': round(wins / n, 4) if n else None,
        'wilson_lb': round(wilson_lb(wins, n), 4) if n else None,
        'avg_ret': mean(rets), 'median_ret': round(median(rets), 2) if n else None,
        'profit_factor': None if not n else round(gains / losses, 2) if losses else 99,
        'worst': round(min(rets), 2) if n else None, 'best': round(max(rets), 2) if n else None,
        'avg_days': mean([t['days'] for t in closed], 1),
        'open_count': len(trades) - n, 'avg_ret_with_open': mean([t['ret_pct'] for t in trades]),
        'bench_n': len(pairs), 'bench_avg_return': mean([b for _, b in pairs]),
        'excess_return': mean([r - b for r, b in pairs]), 'beat_rate': mean([r > b for r, b in pairs], 4),
    }


def walk_forward(trades: list[dict], mid: str) -> dict:
    """全期統計，另附以訊號日 mid（含）為界的前段 wf_front、後段 wf_back。"""
    return {**summarize(trades),
            'wf_front': summarize([t for t in trades if t['signal_date'] <= mid]),
            'wf_back': summarize([t for t in trades if t['signal_date'] > mid])}


def portfolio(trades: list[dict], bars: dict, dates: list[str], max_positions: int) -> dict:
    """等權投組在 dates 期間的累計報酬 port_ret 與最大回撤 port_dd（%）。

    每檔固定用 1/max_positions 本金、不複利，閒置資金不計息。持有中以收盤價評價，賣出當天起改記扣成本後的報酬。
    """
    curve = [100.0] * len(dates)
    for t in trades:
        prices, pnl = bars[t['stock_id']], 0.0
        for i, d in enumerate(dates):
            if d < t['entry_date']:
                continue
            if not t['open'] and d >= t['exit_date']:
                pnl = t['ret_pct']
            elif d in prices and (prices[d]['close'] or 0) > 0:   # 停牌日沿用前一日
                pnl = (prices[d]['close'] / t['entry_price'] - 1) * 100
            curve[i] += pnl / max_positions
    peak, worst = 100.0, 0.0
    for v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return {'port_ret': round(curve[-1] - 100, 1), 'port_dd': round(worst * 100, 1)}


# ── 入口 ──────────────────────────────────────────────────────────────────────

def simulate(signals: list[dict], bars: dict, exit_rule: str, bench: Benchmark,
             max_positions: int | None = None, exit_days: frozenset | set = frozenset()) -> dict:
    """以同一批訊號跑一種出場方式，回傳 {'trades': [...], 'stats': {...}}。

    signals    [{date, stock_id, stock_name, sharpe}]；sharpe 只在名額不足時用來排序
    bars       {代號: {YYYYMMDD: {open, high, low, close}}}，含息還原價，須含進場前資料供均線暖身
    exit_rule  EXIT_RULES 的代號
    exit_days  這些日子收盤後，不論個股條件一律賣出（原因 MARKET），供大盤轉弱比較用
    """
    _, step, max_hold = EXIT_RULES[exit_rule]
    prices, trades = {}, []
    busy = {}   # 代號 → 最近一筆的觸發日；還沒觸發為 '99999999'
    for s in sorted(signals, key=lambda s: (s['date'], -(s.get('sharpe') or 0))):
        sid = s['stock_id']
        # 觸發當天仍視為持有；觸發日的賣出與新訊號的買進同在隔天開盤，所以名額可以給別檔
        if busy.get(sid, '') >= s['date']:
            continue
        if max_positions and sum(d > s['date'] for d in busy.values()) >= max_positions:
            continue
        if sid not in prices:
            prices[sid] = _tradable(bars.get(sid) or {})
        trade = _trade(s, prices[sid], step, max_hold, bench, exit_days)
        if trade:
            busy[sid] = trade['trigger_date'] or '99999999'
            trades.append(trade)
    return {'trades': trades, 'stats': summarize(trades)}
