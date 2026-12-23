# -*- coding: utf-8 -*-
"""
領頭羊突破每日掃描（第二訊號源）
================================
與雙篩選互補的 bottom-up 訊號：抓「自己先動、籌碼同向」的領頭羊。
條件與回測一致（scripts/backtest_breakout_lab.py；回測數字於掃描時從
docs/breakout_lab.json 讀入 backtest_ref，與策略實驗室同源，重跑回測即自動同步）：

  0. TAIEX > MA60   1. 收盤創20日新高   2. 量比 ≥ 1.5
  3. 法人5日淨買超 > 0   4. >MA20、MA20上揚、乖離 ≤ 10%

資料來源：price_cache/（每日掃描後最新）；籌碼只查通過技術條件的候選股。
輸出：docs/breakout.json
用法：python scripts/breakout_scan.py
"""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

import rules
from datafeed import finmind_fetch as _finmind_fetch  # 統一取數層（token 輪替）

PRICE_CACHE = ROOT / 'price_cache'
VOL_RATIO_MIN = 1.5
DIST_MA20_MAX = 0.10
CHIP_DAYS = 5
BACKTEST_JSON = ROOT / 'docs' / 'breakout_lab.json'


def _load_cache(sid: str) -> dict | None:
    p = PRICE_CACHE / f'{sid}.json'
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return None


def _taiex_bull() -> bool:
    start = (datetime.now() - timedelta(days=120)).strftime('%Y-%m-%d')
    df = _finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date=start)
    n = rules.TAIEX_MA_DAYS
    if df is None or len(df) < n:
        return False  # 大盤狀態不明時不出訊號，與 daily_scan.fetch_taiex_ma60 一致
    closes = list(df['close'])
    return closes[-1] > sum(closes[-n:]) / n


def _chip5(sid: str) -> float:
    start = (datetime.now() - timedelta(days=14)).strftime('%Y-%m-%d')
    try:
        df = _finmind_fetch('taiwan_stock_institutional_investors',
                            stock_id=sid, start_date=start)
        if df is None or df.empty:
            return 0.0
        df = df[df['name'].isin(['Foreign_Investor', 'Investment_Trust'])]
        df = df.assign(net=df['buy'] - df['sell'])
        daily = df.groupby('date')['net'].sum()
        return float(daily.tail(CHIP_DAYS).sum())
    except Exception:
        return 0.0


def _tech_pass(d: dict) -> dict | None:
    """條件 1/2/4（純 price_cache，不打 API）。回傳特徵或 None。"""
    closes = d.get('prices', [])
    vols = d.get('volumes', [])
    if len(closes) < 60 or len(vols) < 21 or not vols[-1]:
        return None
    c = closes[-1]
    # 1. 突破 20 日收盤新高
    if c < max(closes[-21:-1]):
        return None
    # 2. 量比
    vma20 = sum(vols[-20:]) / 20
    if not vma20 or vols[-1] / vma20 < VOL_RATIO_MIN:
        return None
    # 4. 結構
    ma20 = sum(closes[-20:]) / 20
    ma20_prev = sum(closes[-25:-5]) / 20
    if c <= ma20 or ma20 <= ma20_prev:
        return None
    dist = (c - ma20) / ma20
    if dist > DIST_MA20_MAX:
        return None
    return {
        'close': round(c, 2),
        'vol_ratio': round(vols[-1] / vma20, 2),
        'dist_ma20': round(dist * 100, 2),
        'ret20': round((c / closes[-21] - 1) * 100, 2) if len(closes) >= 21 else None,
        'last_date': d.get('dates', [''])[-1],
    }


def load_backtest_ref() -> dict:
    """從 docs/breakout_lab.json 摘出前端顯示的回測數字（期間、進場筆數、TP18SL15 勝率、
    追蹤停損15% 平均與 PF）。檔案缺少或格式不符時回空 dict，前端顯示「—」，不中斷每日掃描。"""
    try:
        b = json.loads(BACKTEST_JSON.read_text(encoding='utf-8'))
        tp, tr = b['exits']['TP18SL15'], b['exits']['TRAIL15']
        start, gen = b['period']['start'], b['generated_at']
        after = b.get('pool_split', {}).get('after', {}).get('TRAIL15', {})   # 入池後才是可執行的績效
        return {
            'n': b['period']['signals'], 'tp18sl15_win': tp['win_rate'],
            'trail15_avg': tr['avg_ret'], 'trail15_pf': tr['profit_factor'],
            'period': f'{start[:4]}/{start[4:6]}~{gen[:4]}/{gen[5:7]}',
            'after_n': after.get('n'), 'after_avg': after.get('avg_ret'),
        }
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f'[breakout_scan] ⚠️ 讀不到回測摘要 {BACKTEST_JSON.name}：{e}')
        return {}

def main():
    # 股名對照
    names = {}
    try:
        idx = json.loads((ROOT / 'docs' / 'stocks_index.json').read_text(encoding='utf-8'))
        names = {s['id']: s.get('name', s['id']) for s in idx}
    except Exception:
        pass

    bull = _taiex_bull()
    print(f'[breakout_scan] 大盤多頭開關：{"開" if bull else "關（今日不出訊號）"}')

    picks = []
    if bull:
        sids = sorted(p.stem for p in PRICE_CACHE.glob('*.json'))
        candidates = []
        for sid in sids:
            d = _load_cache(sid)
            if not d:
                continue
            feat = _tech_pass(d)
            if feat:
                candidates.append({'id': sid, **feat})
        print(f'[breakout_scan] 技術條件通過 {len(candidates)} 檔，查籌碼…')
        for cand in candidates:
            chip5 = _chip5(cand['id'])
            if chip5 > 0:
                cand['chip5'] = chip5
                cand['name'] = names.get(cand['id'], cand['id'])
                picks.append(cand)
        picks.sort(key=lambda x: -(x.get('ret20') or 0))

    out = {
        'date': datetime.now().strftime('%Y%m%d'),
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'taiex_bull': bull,
        'picks': picks,
        'backtest_ref': load_backtest_ref(),
    }
    (ROOT / 'docs' / 'breakout.json').write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'[breakout_scan] 今日領頭羊 {len(picks)} 檔 → docs/breakout.json')
    for p in picks:
        print(f"  {p['id']} {p.get('name','')} 量比{p['vol_ratio']} 法人5日{p['chip5']:+,.0f} 乖離{p['dist_ma20']}%")


if __name__ == '__main__':
    main()
