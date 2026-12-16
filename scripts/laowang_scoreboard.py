"""老王命中率計分板：data/laowang/calls.json → docs/laowang/scoreboard.json

把老王可用收盤價驗證的判斷（calls.json），在判斷日後第 5、10 個交易日用實際收盤對答案，
按判斷種類（看多／看空／支撐）與依據（均線、缺口、持股水位…）統計命中率。

判定（皆以收盤價，與 rules.md「以收盤判斷」一致）：
- 看多：第 h 個交易日收盤 > 判斷日收盤＝對；持平或更低＝錯
- 看空：第 h 個交易日收盤 < 判斷日收盤＝對
- 支撐：判斷日之後 h 個交易日的收盤都沒有低於支撐價＝對。
  支撐價為 level，或判斷日當天的 ma 日均線（固定為當天數值，不隨之後移動）

價格來源（依序合併，同一天以後者為準）：
1. data/laowang/prices.json（本程式的快取，每次執行後寫回，資料只增不減）
2. daily_reports/*/summary.json 的加權指數／櫃買指數收盤、docs/stocks/<id>.json 的日 K
3. FinMind 日 K（加 --fetch；只在 GitHub Actions 有 token 時可用）

交易日以價格序列本身的日期為準。只有第 2 種來源時，掃描漏跑的交易日會讓「第 h 個交易日」
往後錯一天；第一次在 Actions 以 --fetch 執行時會從最早的判斷日補齊整段 FinMind 資料。

用法：
    python scripts/laowang_scoreboard.py           # 只用 repo 內資料
    python scripts/laowang_scoreboard.py --fetch   # 另抓 FinMind（每日掃描用）
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALLS = ROOT / 'data' / 'laowang' / 'calls.json'
CACHE = ROOT / 'data' / 'laowang' / 'prices.json'
OUT = ROOT / 'docs' / 'laowang' / 'scoreboard.json'

TW = timezone(timedelta(hours=8))
HORIZONS = (5, 10)
SMALL_SAMPLE = 10        # 樣本少於這個數，前端標「樣本少，僅供參考」
MA_PAD_DAYS = 45         # 抓 FinMind 時往前多抓的日曆天，供判斷日的 20 日均線
INDEX_NAMES = {'TAIEX': '加權指數', 'TPEx': '櫃買指數'}


# ── 價格資料 ────────────────────────────────────────────

def load_cache(path: Path = CACHE) -> dict:
    """{'series': {symbol: {date: close}}, 'finmind_through': {symbol: date}}"""
    try:
        d = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        d = {}
    return {'series': d.get('series') or {}, 'finmind_through': d.get('finmind_through') or {}}


def save_cache(cache: dict, path: Path = CACHE):
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {
        '_說明': '老王計分板用的日收盤快取（未還原價）。由 scripts/laowang_scoreboard.py 維護，請勿手改。',
        'finmind_through': cache['finmind_through'],
        'series': {s: dict(sorted(v.items())) for s, v in sorted(cache['series'].items())},
    }
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')


def _close(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def repo_index_closes(root: Path = ROOT) -> dict:
    """每日掃描報告裡的加權／櫃買收盤：{'TAIEX': {date: close}, 'TPEx': {...}}"""
    out = {'TAIEX': {}, 'TPEx': {}}
    for p in glob.glob(str(root / 'daily_reports' / '[0-9]*' / 'summary.json')):
        try:
            m = json.loads(Path(p).read_text(encoding='utf-8')).get('market') or {}
        except (OSError, ValueError):
            continue
        # 較舊的報告沒有「資料日期」欄，改用目錄名（掃描日，與資料日相同）
        folder = Path(p).parent.name
        day = m.get('資料日期') or f'{folder[:4]}-{folder[4:6]}-{folder[6:8]}'
        for sym, key in (('TAIEX', '加權指數'), ('TPEx', '櫃買指數')):
            c = _close(m.get(key))
            if c is not None:
                out[sym][str(day)[:10]] = c
    return out


def repo_stock_closes(sid: str, root: Path = ROOT) -> dict:
    """docs/stocks/<id>.json 的日 K 收盤（約 90 個交易日）。"""
    try:
        o = json.loads((root / 'docs' / 'stocks' / f'{sid}.json').read_text(encoding='utf-8'))['ohlcv']
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {str(d)[:10]: c for d, c in zip(o.get('date', []), map(_close, o.get('close', []))) if c is not None}


def fetch_finmind(sid: str, start: str) -> dict:
    sys.path.insert(0, str(ROOT / 'scripts'))
    from datafeed import finmind_fetch  # 延遲匯入：不加 --fetch 時不需要 FinMind
    df = finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date=start)
    if df is None or len(df) == 0:
        return {}
    return {str(d)[:10]: c for d, c in zip(df['date'].tolist(), map(_close, df['close'].tolist())) if c is not None}


def update_prices(cache: dict, calls: list, fetch: bool = False, root: Path = ROOT) -> dict:
    """把 repo 內資料（與 FinMind）併進快取；回傳快取本身。"""
    series = cache['series']
    need = {}
    for c in calls:
        if c.get('scored'):
            need[c['target']] = min(need.get(c['target'], c['date']), c['date'])

    idx = repo_index_closes(root)
    for sym in need:
        local = idx.get(sym) if sym in idx else repo_stock_closes(sym, root)
        s = series.setdefault(sym, {})
        for d, v in (local or {}).items():
            s.setdefault(d, v)   # 只補缺的日期；FinMind 已有的值優先

    if fetch:
        for sym, first in sorted(need.items()):
            start = (date.fromisoformat(first) - timedelta(days=MA_PAD_DAYS)).isoformat()
            done = cache['finmind_through'].get(sym)
            s = series.setdefault(sym, {})
            covered = done and s and min(s) <= start
            if covered:   # 已補齊過整段：只抓最近幾天，順便覆蓋掃描來源的值
                start = (date.fromisoformat(done) - timedelta(days=10)).isoformat()
            try:
                got = fetch_finmind(sym, start)
            except Exception as e:  # FinMind 不通、額度滿：沿用快取
                print(f'[scoreboard] {sym} FinMind 抓取失敗：{e}', file=sys.stderr)
                continue
            if not got:
                print(f'[scoreboard] {sym} FinMind 沒有資料（{start} 起）', file=sys.stderr)
                continue
            s.update(got)
            cache['finmind_through'][sym] = max(got)
    return cache


# ── 對答案 ──────────────────────────────────────────────

def evaluate(call: dict, closes: dict, horizons=HORIZONS) -> dict:
    """回傳 {h: result}；result['status'] 為 hit／miss／pending／no_data。"""
    dates = sorted(closes)
    out = {}
    if call['date'] not in closes:
        reason = '判斷日沒有收盤資料' if dates and dates[0] <= call['date'] <= dates[-1] else '缺這段期間的價格資料'
        return {h: {'status': 'no_data', 'detail': reason} for h in horizons}
    i = dates.index(call['date'])
    base = closes[call['date']]

    level = call.get('level')
    if call['kind'] == '支撐' and level is None:
        n = int(call.get('ma') or 0)
        if n <= 0 or i + 1 < n:
            return {h: {'status': 'no_data', 'detail': f'判斷日前不足 {n} 天收盤，算不出均線'} for h in horizons}
        level = round(sum(closes[d] for d in dates[i - n + 1:i + 1]) / n, 2)

    for h in horizons:
        if i + h >= len(dates):
            out[h] = {'status': 'pending', 'detail': f'還差 {i + h - len(dates) + 1} 個交易日'}
            continue
        end = dates[i + h]
        r = {'base_date': call['date'], 'base_close': base, 'end_date': end, 'end_close': closes[end],
             'change_pct': round((closes[end] / base - 1) * 100, 2)}
        if call['kind'] == '看多':
            r['status'] = 'hit' if closes[end] > base else 'miss'
        elif call['kind'] == '看空':
            r['status'] = 'hit' if closes[end] < base else 'miss'
        elif call['kind'] == '支撐':
            window = dates[i + 1:i + h + 1]
            low_d = min(window, key=lambda d: closes[d])
            broken = next((d for d in window if closes[d] < level), None)
            r.update(level=level, min_close=closes[low_d], min_date=low_d, broken_on=broken,
                     status='miss' if broken else 'hit')
        else:
            r = {'status': 'no_data', 'detail': f'不認得的判斷種類 {call["kind"]}'}
        out[h] = r
    return out


def _tally(rows: list, key, horizons=HORIZONS) -> dict:
    groups = {}
    for row in rows:
        k = key(row)
        g = groups.setdefault(k, {str(h): {'n': 0, 'hit': 0} for h in horizons})
        for h in horizons:
            st = row['results'][str(h)]['status']
            if st in ('hit', 'miss'):
                g[str(h)]['n'] += 1
                g[str(h)]['hit'] += st == 'hit'
    for g in groups.values():
        for v in g.values():
            v['rate'] = round(v['hit'] / v['n'] * 100, 1) if v['n'] else None
            v['small_sample'] = v['n'] < SMALL_SAMPLE
    return groups


def summarize(rows: list, horizons=HORIZONS) -> dict:
    return {
        'overall': _tally(rows, lambda r: '全部', horizons)['全部'] if rows else
        {str(h): {'n': 0, 'hit': 0, 'rate': None, 'small_sample': True} for h in horizons},
        'by_kind': _tally(rows, lambda r: r['kind'], horizons),
        'by_basis': _tally(rows, lambda r: r['basis'], horizons),
        'by_target': _tally(rows, lambda r: r['target'], horizons),
    }


def _names(root: Path = ROOT) -> dict:
    names = dict(INDEX_NAMES)
    try:
        for x in json.loads((root / 'docs' / 'stocks_index.json').read_text(encoding='utf-8')):
            names.setdefault(str(x.get('id')), x.get('name', ''))
    except (OSError, ValueError, TypeError):
        pass
    return names


def build(calls: list, cache: dict, horizons=HORIZONS, root: Path = ROOT) -> dict:
    names = _names(root)
    scored, unscored = [], []
    for c in calls:
        row = {k: c.get(k) for k in ('id', 'date', 'target', 'kind', 'basis', 'statement', 'source',
                                     'level', 'ma', 'date_note') if c.get(k) is not None}
        row['target_name'] = names.get(c['target'], '')
        if not c.get('scored'):
            row['unscored_reason'] = c.get('unscored_reason', '')
            unscored.append(row)
            continue
        res = evaluate(c, cache['series'].get(c['target'], {}), horizons)
        row['results'] = {str(h): v for h, v in res.items()}
        scored.append(row)
    scored.sort(key=lambda r: (r['date'], r['id']), reverse=True)

    coverage = {}
    for sym, s in sorted(cache['series'].items()):
        if s:
            coverage[sym] = {'name': names.get(sym, ''), 'first': min(s), 'last': max(s), 'days': len(s),
                             'finmind_through': cache['finmind_through'].get(sym)}
    status_count = {str(h): {} for h in horizons}
    for r in scored:
        for h in horizons:
            st = r['results'][str(h)]['status']
            status_count[str(h)][st] = status_count[str(h)].get(st, 0) + 1
    return {
        'generated_at': datetime.now(TW).strftime('%Y-%m-%d %H:%M'),
        'horizons': list(horizons),
        'small_sample': SMALL_SAMPLE,
        'summary': summarize(scored, horizons),
        'status_count': status_count,
        'coverage': coverage,
        'calls': scored,
        'unscored': unscored,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--fetch', action='store_true', help='另抓 FinMind 日 K')
    args = ap.parse_args(argv)
    calls = json.loads(CALLS.read_text(encoding='utf-8'))['calls']
    cache = update_prices(load_cache(), calls, fetch=args.fetch)
    save_cache(cache)
    out = build(calls, cache)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for h in HORIZONS:
        o = out['summary']['overall'][str(h)]
        print(f'[scoreboard] {h} 日：{o["hit"]}/{o["n"]}　狀態 {out["status_count"][str(h)]}')


if __name__ == '__main__':
    main()
