# -*- coding: utf-8 -*-
"""
領頭羊突破系統回測（Breakout Lab）
==================================
獨立於雙篩選的 bottom-up 選股：不看族群排名，直接抓「自己先動」的領頭羊。

進場條件（全部成立才進場，訊號日次日開盤買入）：
  0. 市場開關：TAIEX 收盤 > MA60
  1. 突破：收盤創 20 日新高
  2. 量能驗證：量比 ≥ 1.5（當日量 / 20日均量）
  3. 籌碼同向：外資+投信近 5 日淨買超 > 0
  4. 結構健康：收盤 > MA20、MA20 上揚、乖離 MA20 ≤ 10%

倉位規則：同股有未出場倉位時不重複進場。
出場：追蹤停損 15%（主）/ TP18SL15、MA5賣半+MA10清倉（對照），最長 60 日；由 engine 計算，與回測頁同一套。
0050 同期：每筆以相同進出場日改買 0050，報酬差取平均＝excess_return（回測標準③）。

範圍：追蹤池（docs/stocks/）、2024-10 起暖身、訊號期 2025-01 ~ 今。
後見之明：追蹤池是 2026-05 起才陸續選定，多半是已經漲過的股票；拿它回測 2025 年等於先知道答案。
故另以「股票首次出現在即時報告」為界分前後兩段（pool_split），只有後段可當作可執行的績效。
用法：python scripts/backtest_breakout_lab.py [--refresh]
輸出：docs/breakout_lab.json + console 報告
"""
import json
import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import pandas as pd

from backtest_entry_lab import EXITS, compute_indicators, fetch_chip, fetch_ohlcv, load_benchmark, to_bars
from datafeed import fallback_note
from engine import simulate, summarize, walk_forward
from regime_exit_analysis import clean_ohlcv

SIGNAL_START = '20250101'
VOL_RATIO_MIN = 1.5
DIST_MA20_MAX = 0.10
CHIP_DAYS = 5
LIVE_FROM = '20260511'    # 此日起的 daily_reports 為當日即時產出，之前為事後補建（同 docs/backtest.html）


def load_universe() -> list[str]:
    return sorted(p.stem for p in (ROOT / 'docs' / 'stocks').glob('*.json'))


def pool_since() -> dict:
    """{代號: 首次出現在即時每日報告的日期}，視為該股進入追蹤池的日子。"""
    since = {}
    for p in sorted((ROOT / 'daily_reports').glob('2*/summary.json')):
        if p.parent.name < LIVE_FROM:
            continue
        for sec in json.loads(p.read_text(encoding='utf-8')).get('sectors', {}).values():
            for st in sec.get('stocks', []):
                since.setdefault(st['id'], p.parent.name)
    return since


def taiex_bull_map(taiex: pd.DataFrame) -> dict:
    """date -> TAIEX 收盤 > MA60"""
    t = taiex.copy()
    t['ma60'] = t['close'].rolling(60).mean()
    return {r['date']: bool(r['close'] > r['ma60']) for _, r in t.iterrows() if pd.notna(r['ma60'])}


def find_signals(sid: str, df: pd.DataFrame, chip: pd.DataFrame, bull: dict) -> list[dict]:
    """逐日掃描突破訊號（嚴格使用 ≤ 當日資料）。"""
    sigs = []
    chip_net = {}
    if chip is not None and not chip.empty:
        chip_net = dict(zip(chip['date'], chip['net']))
    dates = list(df['date'])
    closes = list(df['close'])
    for i in range(60, len(df)):
        d = dates[i]
        if d < SIGNAL_START:
            continue
        if not bull.get(d, False):
            continue
        r = df.iloc[i]
        c = r['close']
        # 1. 突破 20 日收盤新高
        if c < max(closes[i - 20:i]):
            continue
        # 2. 量比
        if not r['vol_ma20'] or r['volume'] / r['vol_ma20'] < VOL_RATIO_MIN:
            continue
        # 3. 法人 5 日淨買超
        c5 = sum(chip_net.get(dd, 0) for dd in dates[max(0, i - CHIP_DAYS + 1):i + 1])
        if c5 <= 0:
            continue
        # 4. 結構：> MA20、MA20 上揚、乖離 ≤ 10%
        if pd.isna(r['ma20']) or c <= r['ma20']:
            continue
        if df.iloc[i - 5]['ma20'] and r['ma20'] <= df.iloc[i - 5]['ma20']:
            continue
        if (c - r['ma20']) / r['ma20'] > DIST_MA20_MAX:
            continue
        sigs.append({
            'date': d, 'stock_id': sid, 'stock_name': sid, 'close': float(c),
            'vol_ratio': round(float(r['volume'] / r['vol_ma20']), 2),
            'chip5': float(c5),
            'dist_ma20': round(float((c - r['ma20']) / r['ma20'] * 100), 2),
        })
    return sigs


def build_trades(signals: list[dict], bars: dict, bench) -> dict:
    """{出場方式: 交易}；同股未賣出前不重複進場，各出場方式各自判斷。"""
    return {ex: simulate(signals, bars, rule, bench)['trades'] for ex, rule in EXITS.items()}


def exit_stats(trades: dict) -> tuple[dict, str]:
    """各出場方式的全期統計（含 vs 0050）與 walk-forward 前後段；回傳 (stats, 分割日)。
    分割日取主出場（追蹤停損15%）交易的訊號日中位數，各出場共用。"""
    dates = sorted(t['signal_date'] for t in trades['TRAIL15'])
    mid = dates[len(dates) // 2] if dates else ''
    return {ex: walk_forward(ts, mid) for ex, ts in trades.items()}, mid


def pool_split(trades: dict, since: dict) -> dict:
    """依訊號日在入池之前（before，含後見之明）或之後（after）分開統計。"""
    def joined(t):
        return t['signal_date'] >= since.get(t['stock_id'], '99999999')
    return {'before': {ex: summarize([t for t in ts if not joined(t)]) for ex, ts in trades.items()},
            'after': {ex: summarize([t for t in ts if joined(t)]) for ex, ts in trades.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--refresh', action='store_true')
    args = ap.parse_args()

    universe = load_universe()
    print(f'追蹤池 {len(universe)} 檔')

    taiex = fetch_ohlcv('TAIEX', args.refresh)
    bull = taiex_bull_map(taiex)
    bench = load_benchmark(args.refresh)

    all_signals, bars = [], {}
    for n, sid in enumerate(universe, 1):
        # 濾掉 0 價缺口列，否則持倉跨過該日會被假停損成 −100%
        df = clean_ohlcv(fetch_ohlcv(sid, args.refresh))
        if df.empty or len(df) < 80:
            continue
        df = compute_indicators(df)
        bars[sid] = to_bars(df)
        chip = fetch_chip(sid, args.refresh)
        sigs = find_signals(sid, df, chip, bull)
        all_signals.extend(sigs)
        if n % 20 == 0:
            print(f'  進度 {n}/{len(universe)}，累計訊號 {len(all_signals)}')

    all_signals.sort(key=lambda s: s['date'])
    print(f'原始訊號 {len(all_signals)} 筆')

    trades = build_trades(all_signals, bars, bench)
    main_trades = trades['TRAIL15']
    print(f'實際進場 {len(main_trades)} 筆（同股不重複）')
    out_exits, mid = exit_stats(trades)
    split = pool_split(trades, pool_since())

    # 報告
    print('\n════════ 領頭羊突破系統 ════════')
    for ex, s in out_exits.items():
        if not s['n']:
            continue
        f, b = s['wf_front'], s['wf_back']
        vs = '—（無 0050 資料）' if s['excess_return'] is None else f"{s['excess_return']:+.2f}pp"
        print(f"{ex}: n={s['n']} 勝率={s['win_rate']:.0%} (Wilson下界 {s['wilson_lb']:.0%}) "
              f"平均={s['avg_ret']}% PF={s['profit_factor']} 持有={s['avg_days']}天 vs0050={vs}")
        print(f"  walk-forward: 前段 {f['win_rate'] or 0:.0%}(n={f['n']}) / 後段 {b['win_rate'] or 0:.0%}(n={b['n']})")

    for k, label in (('before', '入池前（後見之明）'), ('after', '入池後')):
        print(f'{label}：' + '｜'.join(f"{ex} n={s['n']} 平均={s['avg_ret']}%" for ex, s in split[k].items()))

    # 交易明細（給 UI）
    sig_of = {(s['stock_id'], s['date']): s for s in all_signals}
    trade_rows = []
    for t in main_trades:
        sig = sig_of[t['stock_id'], t['signal_date']]
        trade_rows.append({
            **{k: t[k] for k in ('stock_id', 'signal_date', 'entry_date', 'entry_price')},
            'vol_ratio': sig['vol_ratio'], 'chip5': sig['chip5'],
            'ret_pct': None if t['open'] else t['ret_pct'], 'exit_date': t['exit_date'],
            'days': None if t['open'] else t['days'], 'why': 'OPEN' if t['open'] else t['reason'],
        })

    out = {
        'generated_at': pd.Timestamp.now().strftime('%Y-%m-%d %H:%M'),
        'rules': {
            'gate': 'TAIEX > MA60', 'breakout': '收盤創20日新高',
            'volume': f'量比 ≥ {VOL_RATIO_MIN}', 'chip': f'法人{CHIP_DAYS}日淨買超 > 0',
            'structure': f'收盤>MA20、MA20上揚、乖離≤{int(DIST_MA20_MAX*100)}%',
            'exit': '追蹤停損15%（最長60日）',
        },
        'period': {'start': SIGNAL_START, 'signals': len(main_trades), 'wf_split': mid,
                   'universe': len(universe)},
        # 0050 整段買進持有，僅供大盤背景；勝負以各出場的逐筆超額報酬（excess_return）為準
        'benchmark': bench.period(main_trades[0]['entry_date'], taiex['date'].max()) if main_trades else None,
        'exits': out_exits,
        'pool_split': split,
        'trades': trade_rows,
        'source_note': fallback_note(),
    }
    (ROOT / 'docs' / 'breakout_lab.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print('\n已輸出 docs/breakout_lab.json')


if __name__ == '__main__':
    main()
