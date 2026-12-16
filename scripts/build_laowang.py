"""老王框架每日燈號：docs/stocks/*.json（＋大盤）→ docs/laowang/status.json

依 skills/laowang-ta/references/rules.md 的判讀條件，只描述「哪些條件成立」，
不產生買賣訊號、不回測。前端 docs/laowang.html 讀這份 JSON。

用法：
    python scripts/build_laowang.py              # 個股 + 大盤（大盤需 FinMind）
    python scripts/build_laowang.py --no-market  # 只算個股（本機無 FinMind 時）

資料限制：docs/stocks/<id>.json 只有約 90 日 K 線，所以個股最多算到季線（60 日），
20 週線（約 100 日）與 60 週線（約 300 日）一律標「無資料」，不用短資料硬算。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / 'docs'
OUT = DOCS / 'laowang' / 'status.json'

TW = timezone(timedelta(hours=8))

# 框架中改看月線／季線的大型權值股（rules.md §4-1 點名的四檔）
LARGE_CAPS = {'2330', '2317', '2303', '5347'}

GAP_LOOKBACK = 30        # 缺口只看近 30 根
VOL_LOOKBACK = 30        # 爆大量只看近 30 根
VOL_BASE = 20            # 爆量基準：前 20 日均量
VOL_RATIO = 2.0          # 量 ≥ 前 20 日均量 2 倍＝爆大量
HL_LOOKBACK = 60         # 前高／前低：今日以前 60 根
NEAR_PCT = 0.5           # 收盤距均線 0.5% 以內＝「壓在均線上」

STATE_ORDER = ['四海遊龍', '三陽開泰', '均線糾結', '三生無奈', '四面楚歌', '無資料']


# ── 基本計算 ────────────────────────────────────────────

def _num(x):
    """轉 float；None／NaN／非數字回 None。"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def sma(values: list, n: int):
    """最後 n 筆簡單平均；資料不足或含缺值回 None（不硬算）。"""
    if n <= 0 or len(values) < n:
        return None
    window = values[-n:]
    if any(v is None for v in window):
        return None
    return sum(window) / n


def classify_state(close, ma5, ma10, ma20, ma60):
    """依收盤與均線位置回傳框架狀態名稱。

    四海遊龍：站上三短均＋季線；三陽開泰：站上三短均、季線下（或季線無資料）
    四面楚歌：跌破三短均＋季線；三生無奈：跌破三短均、季線上（或季線無資料）
    其餘＝均線糾結。三短均任一缺值＝無資料。
    """
    shorts = [ma5, ma10, ma20]
    if close is None or any(m is None for m in shorts):
        return '無資料'
    above = all(close > m for m in shorts)
    below = all(close < m for m in shorts)
    if above:
        return '四海遊龍' if ma60 is not None and close > ma60 else '三陽開泰'
    if below:
        return '四面楚歌' if ma60 is not None and close < ma60 else '三生無奈'
    return '均線糾結'


def find_gaps(dates, highs, lows, closes, lookback=GAP_LOOKBACK):
    """找近 lookback 根內的跳空缺口，並以收盤判斷是否封閉。

    多方缺口：今低 > 昨高，缺口區＝[昨高, 今低]；之後任一收盤 < 昨高＝封閉。
    空方缺口：今高 < 昨低，缺口區＝[今高, 昨低]；之後任一收盤 > 昨低＝封閉。
    """
    n = len(closes)
    gaps = []
    for i in range(max(1, n - lookback), n):
        h0, l0, h1, l1 = highs[i - 1], lows[i - 1], highs[i], lows[i]
        if None in (h0, l0, h1, l1):
            continue
        if l1 > h0:
            direction, bottom, top = 'up', h0, l1
        elif h1 < l0:
            direction, bottom, top = 'down', h1, l0
        else:
            continue
        closed_on = None
        for j in range(i + 1, n):
            c = closes[j]
            if c is None:
                continue
            if (direction == 'up' and c < bottom) or (direction == 'down' and c > top):
                closed_on = dates[j]
                break
        gaps.append({
            'date': dates[i], 'dir': direction,
            'bottom': round(bottom, 2), 'top': round(top, 2),
            'closed': closed_on is not None, 'closed_on': closed_on,
        })
    return gaps


def find_volume_spike(dates, highs, lows, closes, volumes,
                      lookback=VOL_LOOKBACK, base=VOL_BASE, ratio=VOL_RATIO):
    """近 lookback 根內最近一次爆大量（量 ≥ 前 base 日均量 × ratio），回傳其高低點與目前位置。"""
    n = len(closes)
    for i in range(n - 1, max(base, n - lookback) - 1, -1):
        v = volumes[i]
        avg = sma(volumes[:i], base)
        if v is None or not avg:
            continue
        r = v / avg
        if r < ratio:
            continue
        lo, hi, last = lows[i], highs[i], closes[-1]
        if None in (lo, hi, last):
            return None
        if last < lo:
            pos = 'below_low'
        elif last > hi and i < n - 1:
            pos = 'above_high'
        else:
            pos = 'inside'
        return {'date': dates[i], 'ratio': round(r, 1), 'low': round(lo, 2),
                'high': round(hi, 2), 'position': pos}
    return None


def prior_high_low(highs, lows, closes, lookback=HL_LOOKBACK):
    """今日以前 lookback 根的前高／前低，與收盤距離（%）。"""
    hs = [h for h in highs[-lookback - 1:-1] if h is not None]
    ls = [l for l in lows[-lookback - 1:-1] if l is not None]
    last = closes[-1] if closes else None
    if not hs or not ls or not last:
        return None
    hi, lo = max(hs), min(ls)
    return {
        'high': round(hi, 2), 'low': round(lo, 2),
        'to_high_pct': round((last / hi - 1) * 100, 1),
        'to_low_pct': round((last / lo - 1) * 100, 1),
        'broke_high': last > hi, 'broke_low': last < lo,
    }


def streak(values: list):
    """從最後一天往回數同號連續天數；正＝連買、負＝連賣、0 或無資料＝0。"""
    vals = [_num(v) for v in values]
    if not vals or vals[-1] is None or vals[-1] == 0:
        return 0
    sign = 1 if vals[-1] > 0 else -1
    k = 0
    for v in reversed(vals):
        if v is None or v == 0 or (v > 0) != (sign > 0):
            break
        k += 1
    return sign * k


# ── 條件句（只描述框架條件，不下買賣命令）────────────────

LINE_LABELS = (('ma5', '5 日線'), ('ma10', '10 日線'), ('ma20', '月線'), ('ma60', '季線'))


def crossings(close, mas: dict, prev_close, prev_mas: dict):
    """今天收盤相對昨天的均線穿越：{'ma5': 'down'|'up'}，只列有變化的線。"""
    out = {}
    if prev_close is None:
        return out
    for key, _ in LINE_LABELS:
        m, pm = mas.get(key), prev_mas.get(key)
        if m is None or pm is None:
            continue
        if prev_close >= pm and close < m:
            out[key] = 'down'
        elif prev_close <= pm and close > m:
            out[key] = 'up'
    return out


def _sp(label: str) -> str:
    """數字開頭的線名前後補空白（「站回 5 日線」），中文線名不補（「站回月線」）。"""
    return f' {label} ' if label[:1].isdigit() else label


def framework_notes(close, mas: dict, large_cap: bool, spike, gaps, hl, cross=None, state=None,
                    recent_dates=None):
    """把成立的框架條件寫成條件句。均線只報「今天剛穿越」的線，避免長期空頭股每天重複同一句。"""
    notes = []
    cross = cross or {}
    ma10, ma20 = mas.get('ma10'), mas.get('ma20')

    def near(m):
        return m is not None and abs(close / m - 1) * 100 <= NEAR_PCT

    if large_cap:
        notes.append('大型權值股：框架短線看月線、長線看季線／20 週線；多頭時 5 日線只代表強弱')
        if cross.get('ma20') == 'down':
            notes.append('今天收盤跌破月線：框架中「外資賣壓開始有效」的條件成立')
        elif cross.get('ma20') == 'up':
            notes.append('今天收盤站回月線')
    else:
        if cross.get('ma5') == 'down':
            notes.append('今天收盤跌破 5 日線：框架中強勢股「短線轉弱、減碼一半」的條件成立')
        if cross.get('ma10') == 'down':
            if ma20 is not None and abs(ma10 / ma20 - 1) * 100 <= 1.0:
                notes.append('今天收盤跌破 10 日線，但 10 日線與月線很近：框架改看月線＋爆量低點，兩者都破才算')
            else:
                notes.append('今天收盤跌破 10 日線：框架中「波段結束」的條件成立')
        ups = [lab for key, lab in LINE_LABELS if cross.get(key) == 'up' and key in ('ma5', 'ma10')]
        if ups:
            notes.append(f"今天收盤站回 {'、'.join(ups)}")
    if cross.get('ma60') == 'down':
        notes.append('今天收盤跌破季線')
    elif cross.get('ma60') == 'up':
        notes.append('今天收盤站上季線：框架中站上季線才算全面翻多')
    if state == '四面楚歌':
        notes.append('已跌破所有均線：框架要求重新站回所有均線，才考慮買回')
    for key, label in LINE_LABELS:
        m = mas.get(key)
        if near(m):
            notes.append(f'收盤壓在{_sp(label)}附近：框架要求下一個交易日再確認'.replace('  ', ' '))
            break
    if spike:
        if spike['position'] == 'below_low':
            notes.append(f"收盤跌破 {spike['date']} 爆量低點 {spike['low']}：框架視為凶多吉少的條件")
        elif spike['position'] == 'above_high':
            notes.append(f"收盤站上 {spike['date']} 爆量高點 {spike['high']}：框架視為換手成功的條件")
    open_up = [g for g in gaps if g['dir'] == 'up' and not g['closed']]
    open_dn = [g for g in gaps if g['dir'] == 'down' and not g['closed']]
    # 被封閉的多方缺口只報近 10 根內封閉的，舊事不每天重複
    recent = set(recent_dates or [])
    closed_up = [g for g in gaps if g['dir'] == 'up' and g['closed'] and g['closed_on'] in recent]
    if closed_up:
        g = closed_up[-1]
        notes.append(f"{g['date']} 的多方缺口已在 {g['closed_on']} 被收盤封閉")
    if open_dn:
        notes.append(f'近 {GAP_LOOKBACK} 日有 {len(open_dn)} 個空方缺口尚未封閉')
    if open_up:
        notes.append(f'近 {GAP_LOOKBACK} 日有 {len(open_up)} 個多方缺口仍守住')
    if hl:
        if hl['broke_low']:
            notes.append('收盤跌破近 60 日前低：框架視為續弱的條件')
        elif hl['broke_high']:
            notes.append('收盤突破近 60 日前高：之後看頸線、5 日、10 日線是否守住，同破才算假突破')
    return notes


# ── 單一標的 ────────────────────────────────────────────

def analyze_series(dates, opens, highs, lows, closes, volumes, large_cap=False):
    """回傳單一標的的框架判讀 dict；資料不足的欄位為 None。"""
    closes = [_num(x) for x in closes]
    highs = [_num(x) for x in highs]
    lows = [_num(x) for x in lows]
    volumes = [_num(x) for x in volumes] if volumes else [None] * len(closes)
    n = len(closes)
    if n == 0 or closes[-1] is None:
        return None
    close = closes[-1]
    mas = {
        'ma5': sma(closes, 5), 'ma10': sma(closes, 10),
        'ma20': sma(closes, 20), 'ma60': sma(closes, 60),
        'ma100': sma(closes, 100), 'ma300': sma(closes, 300),
    }
    state = classify_state(close, mas['ma5'], mas['ma10'], mas['ma20'], mas['ma60'])
    gaps = find_gaps(dates, highs, lows, closes)
    spike = find_volume_spike(dates, highs, lows, closes, volumes) if any(volumes) else None
    hl = prior_high_low(highs, lows, closes)
    prev_close = closes[-2] if n >= 2 else None
    prev = closes[:-1]
    prev_mas = {'ma5': sma(prev, 5), 'ma10': sma(prev, 10), 'ma20': sma(prev, 20), 'ma60': sma(prev, 60)}
    cross = crossings(close, mas, prev_close, prev_mas)
    above = {k: (None if v is None else close > v) for k, v in mas.items()}
    return {
        'date': dates[-1],
        'close': round(close, 2),
        'state': state,
        'ma': {k: (None if v is None else round(v, 2)) for k, v in mas.items()},
        'above': above,
        'gaps': gaps,
        'volume_spike': spike,
        'prior': hl,
        'cross': cross,
        'notes': framework_notes(close, mas, large_cap, spike, gaps, hl, cross, state,
                                 recent_dates=dates[-10:]),
    }


def analyze_stock_file(path: Path, sectors: dict):
    d = json.loads(path.read_text(encoding='utf-8'))
    o = d.get('ohlcv') or {}
    dates = o.get('date') or []
    if not dates:
        return None
    sid = str(d.get('stock_id') or path.stem)
    res = analyze_series(dates, o.get('open') or [], o.get('high') or [], o.get('low') or [],
                         o.get('close') or [], o.get('volume') or [], large_cap=sid in LARGE_CAPS)
    if res is None:
        return None
    chip = d.get('chip') or {}
    res.update({
        'id': sid,
        'name': d.get('name') or '',
        'sector': sectors.get(sid) or d.get('industry') or '',
        'large_cap': sid in LARGE_CAPS,
        'chip': {
            'foreign_streak': streak(chip.get('foreign') or []),
            'trust_streak': streak(chip.get('trust') or []),
            'date': (chip.get('dates') or [None])[-1],
        },
    })
    return res


# ── 大盤（FinMind）─────────────────────────────────────

def fetch_index(stock_id: str, days: int = 460):
    """抓指數日 K（約 300 個交易日，供 60 週線）。失敗回 None。"""
    sys.path.insert(0, str(ROOT / 'scripts'))
    from datafeed import finmind_fetch  # 延遲匯入：--no-market 時不需要 FinMind
    start = (datetime.now(TW) - timedelta(days=days)).strftime('%Y-%m-%d')
    df = finmind_fetch('taiwan_stock_daily', stock_id=stock_id, start_date=start)
    if df is None or len(df) == 0:
        return None
    col = lambda *names: next((df[c].tolist() for c in names if c in df.columns), [None] * len(df))
    return {
        'date': [str(x)[:10] for x in df['date'].tolist()],
        'open': col('open'), 'high': col('max', 'high'), 'low': col('min', 'low'),
        'close': col('close'), 'volume': col('Trading_money', 'Trading_Volume'),
    }


def build_market():
    out = {}
    for sid, label in (('TAIEX', '加權指數'), ('TPEx', '櫃買指數')):
        try:
            s = fetch_index(sid)
        except Exception as e:  # FinMind 不通、額度滿等
            print(f'[laowang] {label} 抓取失敗：{e}', file=sys.stderr)
            s = None
        if not s:
            out[sid] = {'label': label, 'error': '無資料'}
            continue
        res = analyze_series(s['date'], s['open'], s['high'], s['low'], s['close'], s['volume'])
        if res:
            res['label'] = label
            # 大盤的條件句改用大盤語言：月線＝短線翻多、季線＝全面翻多
            res['notes'] = [n for n in res['notes'] if '強勢股' not in n and '波段結束' not in n
                            and '10 日線與月線' not in n]
            if res['above'].get('ma20') is False:
                res['notes'].insert(0, '收盤在月線之下：框架中還不算短線翻多')
            elif res['above'].get('ma60') is False:
                res['notes'].insert(0, '站上月線但在季線之下：框架視為跌深反彈，持股上限約三到五成')
        out[sid] = res or {'label': label, 'error': '無資料'}
    return out


# ── 主程式 ──────────────────────────────────────────────

def build(no_market: bool = False):
    try:
        idx = json.loads((DOCS / 'stocks_index.json').read_text(encoding='utf-8'))
        sectors = {str(x.get('id')): x.get('sector', '') for x in idx}
    except (OSError, ValueError):
        sectors = {}

    stocks = []
    for p in sorted((DOCS / 'stocks').glob('*.json')):
        try:
            r = analyze_stock_file(p, sectors)
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f'[laowang] 略過 {p.name}：{e}', file=sys.stderr)
            continue
        if r:
            stocks.append(r)

    # 資料日＝多數個股的最後一根日期（個別過期的股票前端會標出）
    data_date = Counter(s['date'] for s in stocks).most_common(1)[0][0] if stocks else None
    for s in stocks:
        s['stale'] = s['date'] != data_date

    # 今日掃描的日期；個股頁資料沒跟著更新時（例如 FinMind 額度用完），兩者會不同，
    # 前端據此標示「燈號不是今天的收盤」，而不是默默顯示舊價
    try:
        meta = json.loads((DOCS / 'daily.json').read_text(encoding='utf-8')).get('meta') or {}
        sd = str(meta.get('掃描日期') or '')
        scan_date = f'{sd[:4]}-{sd[4:6]}-{sd[6:8]}' if len(sd) == 8 else None
    except (OSError, ValueError, AttributeError):
        scan_date = None

    summary = {k: 0 for k in STATE_ORDER}
    for s in stocks:
        summary[s['state']] = summary.get(s['state'], 0) + 1

    return {
        'generated_at': datetime.now(TW).strftime('%Y-%m-%d %H:%M'),
        'data_date': data_date,
        'scan_date': scan_date,
        'params': {
            'gap_lookback': GAP_LOOKBACK, 'vol_lookback': VOL_LOOKBACK,
            'vol_ratio': VOL_RATIO, 'vol_base': VOL_BASE,
            'hl_lookback': HL_LOOKBACK, 'near_pct': NEAR_PCT,
        },
        'market': None if no_market else build_market(),
        'summary': summary,
        'stocks': stocks,
    }


DAILY_DIR = DOCS / 'laowang' / 'daily'
MA_KEYS = ('ma5', 'ma10', 'ma20', 'ma60')


def _flag(v):
    return None if v is None else (1 if v else 0)


def slim_daily(result: dict) -> dict:
    """今日掃描頁用的精簡版：每檔只留燈號、收盤、四條均線上下與前 3 則框架提示。

    以資料日存成 docs/laowang/daily/YYYYMMDD.json，日期選單切回舊日期時才對得上當天燈號。
    """
    market = {}
    for sid, m in (result.get('market') or {}).items():
        if not m or m.get('error'):
            continue
        market[sid] = {'label': m.get('label', sid), 'state': m.get('state'), 'close': m.get('close'),
                       'date': m.get('date'), 'a': [_flag((m.get('above') or {}).get(k)) for k in MA_KEYS],
                       'n': (m.get('notes') or [])[:2]}
    stocks = {}
    for s in result.get('stocks') or []:
        stocks[s['id']] = {'s': s.get('state'), 'c': s.get('close'), 'd': s.get('date'),
                           'a': [_flag((s.get('above') or {}).get(k)) for k in MA_KEYS],
                           'n': (s.get('notes') or [])[:3]}
    return {'data_date': result.get('data_date'), 'generated_at': result.get('generated_at'),
            'summary': result.get('summary'), 'market': market or None, 'stocks': stocks}


def write_daily(result: dict, daily_dir: Path = DAILY_DIR):
    """寫入當日精簡檔；資料日缺漏時不寫，回傳寫入路徑或 None。"""
    dd = result.get('data_date')
    if not dd:
        return None
    daily_dir.mkdir(parents=True, exist_ok=True)
    path = daily_dir / f"{dd.replace('-', '')}.json"
    path.write_text(json.dumps(slim_daily(result), ensure_ascii=False, separators=(',', ':')),
                    encoding='utf-8')
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--no-market', action='store_true', help='不抓大盤（無 FinMind 時）')
    ap.add_argument('--out', default=str(OUT))
    ap.add_argument('--daily-dir', default=str(DAILY_DIR), help='今日掃描頁用的逐日精簡檔目錄')
    args = ap.parse_args(argv)
    result = build(no_market=args.no_market)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"[laowang] {len(result['stocks'])} 檔，資料日 {result['data_date']}，"
          f"分佈 {result['summary']} → {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    daily = write_daily(result, Path(args.daily_dir))
    if daily:
        print(f'[laowang] 逐日精簡檔 → {daily.name}')


if __name__ == '__main__':
    main()
