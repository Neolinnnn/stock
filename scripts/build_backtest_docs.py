"""
將 backtest_results/backtest_results*.json 整合為 docs/backtest_summary.json，
backtest_results*_al.json（只用今日行動清單進場）整合為 docs/backtest_summary_al.json，
並用 indicators/stock_analyzer 對所有持倉中的股票補充趨勢分析。

用法：
  python scripts/build_backtest_docs.py
"""
import csv
import json
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import pandas as pd
    from indicators.stock_analyzer import analyze_stock
    _ANALYZER_OK = True
except Exception as e:
    print(f'[WARN] 分析引擎載入失敗：{e}')
    _ANALYZER_OK = False

# 停損方式須與 backtest_all.CONFIGS 的 --fixed 一致；兩種不可互相比較，故寫在標籤上
PERIODS = [
    ('1m',  'backtest_results.json',       '近1個月（追蹤停損）'),
    ('3m',  'backtest_results_3m.json',    '近3個月（追蹤停損）'),
    ('6m',  'backtest_results_6m.json',    '近6個月（固定停損）'),
    ('9m',  'backtest_results_9m.json',    '近9個月（固定停損）'),
    ('12m', 'backtest_results_12m.json',   '近12個月（固定停損）'),
    ('36m', 'backtest_results_36m.json',   '近3年（追蹤停損）'),
]

TRAILING = [
    ('6m_tr',  'backtest_results_6m_trailing.json',  '近6個月（追蹤停損）'),
    ('9m_tr',  'backtest_results_9m_trailing.json',  '近9個月（追蹤停損）'),
    ('12m_tr', 'backtest_results_12m_trailing.json', '近12個月（追蹤停損）'),
]

COMBO_LABELS = {
    'TP15_SL10': '停利15% / 停損10%',
    'TP15_SL12': '停利15% / 停損12%',
    'TP15_SL15': '停利15% / 停損15%',
    'TP18_SL10': '停利18% / 停損10%',
    'TP18_SL12': '停利18% / 停損12%',
    'TP18_SL15': '停利18% / 停損15%',
    'TP20_SL10': '停利20% / 停損10%',
    'TP20_SL12': '停利20% / 停損12%',
    'TP20_SL15': '停利20% / 停損15%',
    'MA5_MA10':  '跌破MA5賣半 / 跌破MA10清倉',
}


def _load_stock_df(sid: str) -> 'pd.DataFrame | None':
    path = ROOT / 'docs' / 'stocks' / f'{sid}.json'
    if not path.exists():
        return None
    with open(path, encoding='utf-8') as f:
        st = json.load(f)
    ohlcv = st.get('ohlcv', {})
    if not ohlcv.get('date'):
        return None
    return pd.DataFrame({
        'date':   ohlcv['date'],
        'open':   ohlcv['open'],
        'high':   ohlcv['high'],
        'low':    ohlcv['low'],
        'close':  ohlcv['close'],
        'volume': ohlcv['volume'],
    })


_analysis_cache = {}

# Load latest daily context for sector strength and CV Sharpe
_daily_context: dict = {}
try:
    with open(ROOT / 'docs' / 'daily.json', encoding='utf-8') as _f:
        _daily_raw = json.load(_f)
    _strong = set(_daily_raw.get('meta', {}).get('強勢族群', '').split(', '))
    _weak   = set(_daily_raw.get('meta', {}).get('弱勢族群', '').split(', '))
    for _s in _daily_raw.get('stocks', []):
        _daily_context[_s['id']] = {
            'sector': _s.get('sector', ''),
            'sector_is_strong': _s.get('sector', '') in _strong or None,
        }
    # Mark weak sectors
    for _sid, _ctx in _daily_context.items():
        if _ctx['sector'] in _weak:
            _ctx['sector_is_strong'] = False
        elif _ctx['sector'] in _strong:
            _ctx['sector_is_strong'] = True
        else:
            _ctx['sector_is_strong'] = None
except Exception:
    pass


def _get_analysis(sid: str) -> dict:
    if sid in _analysis_cache:
        return _analysis_cache[sid]
    if not _ANALYZER_OK:
        return {}
    df = _load_stock_df(sid)
    if df is None:
        return {}
    ctx = _daily_context.get(sid, {})
    result = analyze_stock(df, sid, sector_is_strong=ctx.get('sector_is_strong'))
    d = result.to_dict()
    d['sector_is_strong'] = ctx.get('sector_is_strong')
    _analysis_cache[sid] = d
    return d


# ── 交易紀錄補充：現價 ────────────────────────────────────────────────────────
# 回測結果只有進出場，現價取 docs/stocks（每日更新）與 backtest_cache（回測抓價快取）日期較新者。

_ohlcv_cache: dict = {}


def _load_cache_ohlcv(sid: str) -> list[dict]:
    """backtest_cache/<sid>_ohlcv.csv → [{'date','close','volume'}]（日期升冪），無檔回空。"""
    if sid in _ohlcv_cache:
        return _ohlcv_cache[sid]
    rows = []
    path = ROOT / 'backtest_cache' / f'{sid}_ohlcv.csv'
    if path.exists():
        with open(path, encoding='utf-8') as f:
            for r in csv.DictReader(f):
                try:
                    rows.append({'date': r['date'], 'close': float(r['close']),
                                 'volume': float(r['volume'])})
                except (KeyError, ValueError):
                    continue
        rows.sort(key=lambda r: r['date'])
    _ohlcv_cache[sid] = rows
    return rows


def _latest_close(sid: str) -> dict | None:
    """最新收盤 {'close', 'date'(YYYYMMDD)}，docs/stocks 與 backtest_cache 取較新者。"""
    best = None
    path = ROOT / 'docs' / 'stocks' / f'{sid}.json'
    if path.exists():
        with open(path, encoding='utf-8') as f:
            o = json.load(f).get('ohlcv', {})
        if o.get('date') and o.get('close'):
            best = {'close': o['close'][-1], 'date': o['date'][-1].replace('-', '')}
    rows = _load_cache_ohlcv(sid)
    if rows and (best is None or rows[-1]['date'] > best['date']):
        best = {'close': rows[-1]['close'], 'date': rows[-1]['date']}
    return best


def pick_best(combos) -> str:
    """最佳組合：有賺的依 勝率×平均報酬；虧損的直接比平均報酬——
    負報酬乘上勝率時，勝率愈低分數反而愈高，曾選出勝率 0% 的組合。已結算不足 5 筆不參選。"""
    def score(c):
        s = c['stats']
        if s['settled'] < 5:
            return float('-inf')
        return s['avg_return'] * (s['win_rate_settled'] if s['avg_return'] > 0 else 1)
    return max(combos, key=score)['id']


def _process_period(fname: str, label: str) -> dict | None:
    path = ROOT / 'backtest_results' / fname
    if not path.exists():
        return None
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)

    combos_out = {}
    all_open_ids = set()

    for combo_id, combo_data in raw.get('combinations', {}).items():
        stats = combo_data['stats']
        trades_raw = combo_data.get('trades', [])

        trades = []
        for t in trades_raw:
            trades.append({
                'stock_id':    t['stock_id'],
                'stock_name':  t['stock_name'],
                'result':      t['result'],
                'entry_date':  t['entry_date'],
                'entry_price': t['entry_price'],
                'exit_date':   t.get('exit_date'),
                'exit_price':  t.get('exit_price'),
                'return_pct':  t.get('return_pct'),
                'holding_days': t.get('holding_days'),
                'signal_date': t.get('signal_date'),
                'bench_return_pct': t.get('bench_return_pct'),
            })
            if t['result'] == 'OPEN':
                all_open_ids.add(t['stock_id'])

        wins_n  = stats['wins']
        losses_n = stats['losses']
        open_n  = stats['open_count']
        settled = wins_n + losses_n
        total_all = settled + open_n

        # 已結算勝率（WIN / (WIN+LOSS)）— 不含持倉中
        wr_settled = wins_n / settled if settled else 0
        # 悲觀勝率（假設持倉中全部虧損）
        wr_pessimistic = wins_n / total_all if total_all else 0
        # 樂觀勝率（假設持倉中全部獲利）
        wr_optimistic = (wins_n + open_n) / total_all if total_all else 0

        combos_out[combo_id] = {
            'id':    combo_id,
            'label': COMBO_LABELS.get(combo_id, combo_id),
            'stats': {
                # 已結算
                'wins':              wins_n,
                'losses':            losses_n,
                'settled':           settled,
                'win_rate_settled':  round(wr_settled, 4),
                # 持倉中
                'open_count':        open_n,
                'total_all':         total_all,
                # 區間勝率（持倉中尚未知結果）
                'win_rate_pessimistic': round(wr_pessimistic, 4),
                'win_rate_optimistic':  round(wr_optimistic, 4),
                # 其他
                'avg_return':       round(stats['avg_return'], 2),
                'avg_holding_days': round(stats['avg_holding_days'], 1),
                # 0050 同期比較（回測標準：超額報酬 > 0）；舊版結果無此欄
                **{k: stats[k] for k in ('bench_n', 'bench_avg_return', 'excess_return', 'beat_rate')
                   if k in stats},
            },
            'trades': trades,
        }

    # Run analysis on all open-position stocks
    open_analysis = {}
    for sid in all_open_ids:
        a = _get_analysis(sid)
        if a:
            open_analysis[sid] = a

    # 現價：本期間所有出現過的個股（含已出場，供對照出場後走勢）
    prices = {}
    for sid in sorted({t['stock_id'] for c in combos_out.values() for t in c['trades']}):
        px = _latest_close(sid)
        if px:
            prices[sid] = px

    best_id = pick_best(combos_out.values()) if combos_out else None

    return {
        'label':       label,
        'date_range':  raw.get('date_range', {}),
        'benchmark':   raw.get('benchmark'),
        'best_combo':  best_id,
        'combos':      combos_out,
        'open_analysis': open_analysis,
        'prices':      prices,
        'signal_tags': raw.get('signal_tags', {}),   # '<stock_id>_<signal_date>' → 參考訊號（backtest.signal_tags）
    }


def build(suffix: str = '', dest_name: str = 'backtest_summary.json'):
    """suffix：回測結果檔名後綴（'_al' = 只用今日行動清單進場，見 backtest.py --action-list）。"""
    out = {'periods': {}}

    for key, fname, label in PERIODS + TRAILING:
        result = _process_period(fname.replace('.json', suffix + '.json'), label)
        if result:
            out['periods'][key] = result
            print(f'  [{key}] {label} — {len(result["combos"])} 組合, '
                  f'最佳: {result["best_combo"]}')
        else:
            print(f'  [{key}] 檔案不存在，跳過')

    dest = ROOT / 'docs' / dest_name
    with open(dest, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print(f'\ndocs/{dest_name} 已寫入（{dest.stat().st_size // 1024} KB）')


if __name__ == '__main__':
    build()
    build('_al', 'backtest_summary_al.json')
