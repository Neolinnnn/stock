"""
全市場動能雷達（名單汰換掃描）
資料來源：證交所／櫃買「每日收盤行情」頁，指定日期各 1 次呼叫（免金鑰、零 LLM token）。
2026-12 前用 openapi：當晚回傳的上市行情是前一交易日、上櫃是當日，卻記在同一日期，且會漏日

用法：
  python scripts/rotation_radar.py --collect   # 每日收盤後累積全市場 close/成交值快取
  python scripts/rotation_radar.py --report    # （每週五）產出 docs/rotation_radar.json

--report 產出內容：
  - market：市場廣度（上漲家數比、動能中位數）
  - sectors：官方產業別動能排行（中位數報酬），標記與現有名單的重疊度
  - entry_candidates：動能前 10%、流動性夠、但不在 104 檔名單內的個股（進場候選）
  - exit_candidates：名單內動能落在全市場後 30% 的個股，含連續週數（汰除候選）
快取沒補到最近交易日或天數不足時不產出，保留舊檔並以非 0 結束。
名單增刪由使用者決定，本腳本只產生建議。
"""
import argparse
import json
import statistics
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from paper_trading import fetch_quotes
from ssl_ctx import SSL_CTX

ROOT = Path(__file__).parent.parent
DOCS_DIR = ROOT / 'docs'
CACHE_DIR = ROOT / 'data' / 'radar_cache'
HISTORY_PATH = CACHE_DIR / 'history.json'
INDUSTRY_PATH = CACHE_DIR / 'industry_map.json'
REPORT_PATH = DOCS_DIR / 'rotation_radar.json'

TWSE_REVENUE_URL = 'https://openapi.twse.com.tw/v1/opendata/t187ap05_L'
TPEX_REVENUE_URL = 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O'

BASIS = 'daily-page'      # 快取的行情來源；沒有此標記的舊快取日期錯位，整份重抓
KEEP_DAYS = 90            # 快取保留天數（60 日動能 + 緩衝）
MIN_DAYS = 61             # 產報告至少需要的天數（60 日動能）
FETCH_GAP = 3             # 連續補抓多日時每日間隔秒數
MAX_DAILY_MOVE = 0.11     # 台股單日漲跌幅上限 10%，超過即為分割／減資等公司行動
MIN_AVG_VALUE = 100_000   # 流動性門檻：20 日均成交值 ≥ 1 億（快取單位：千元）
ENTRY_PCT = 90            # 進場候選：動能百分位 ≥ 90
EXIT_PCT = 30             # 汰除候選：動能百分位 ≤ 30
SECTOR_MIN_N = 5          # 產業動能至少 5 檔成分股


def fetch_json(url: str, retries: int = 3):
    """抓 OpenAPI JSON；TPEx 憑證缺 SKI，TLS 設定見 ssl_ctx。"""
    import httpx
    last_err = None
    for i in range(retries):
        try:
            r = httpx.get(url, timeout=90, verify=SSL_CTX,
                          headers={'Accept': 'application/json'})
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last_err = e
        time.sleep(3 * (i + 1))
    raise RuntimeError(f'{url} 抓取失敗：{last_err}')


# ── 每日收集 ─────────────────────────────────────────────────────────────────

def load_history() -> dict:
    empty = {'basis': BASIS, 'dates': [], 'stocks': {}}
    try:
        hist = json.loads(HISTORY_PATH.read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f'[radar-collect] 無可用快取，重新收集：{e!r}')
        return empty
    return hist if hist.get('basis') == BASIS else empty


def _append_day(hist: dict, day: str, rows: dict):
    """加入一個交易日；rows 為 paper_trading.fetch_quotes 的個股部分（代號帶 .TW／.TWO）。"""
    n_before = len(hist['dates'])
    for ticker, q in rows.items():
        sid, suffix = ticker.split('.')
        s = hist['stocks'].setdefault(sid, {'name': q['name'], 'close': [None] * n_before,
                                            'value': [None] * n_before})
        s['name'] = q['name'] or s['name']
        s['mkt'] = 'twse' if suffix == 'TW' else 'tpex'
        s['close'].append(q['close'])
        s['value'].append(int((q['value'] or 0) / 1000))     # 元 → 千元
    # 當日停牌／下市者補 None 對齊
    for s in hist['stocks'].values():
        if len(s['close']) == n_before:
            s['close'].append(None)
            s['value'].append(None)
    hist['dates'].append(day)


def _save_history(hist: dict):
    """裁掉超過保留天數的舊資料；全 None（已下市）的個股移除。"""
    hist['dates'] = hist['dates'][-KEEP_DAYS:]
    for s in hist['stocks'].values():
        s['close'] = s['close'][-KEEP_DAYS:]
        s['value'] = s['value'][-KEEP_DAYS:]
    hist['stocks'] = {sid: s for sid, s in hist['stocks'].items()
                      if any(v is not None for v in s['close'])}
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_PATH.write_text(json.dumps(hist, ensure_ascii=False), encoding='utf-8')


def collect(today: date | None = None):
    """由快取最後一日的隔天逐日補到今天，漏跑的交易日會一起補齊，不留缺口。"""
    today = today or date.today()
    hist = load_history()
    day = (datetime.strptime(hist['dates'][-1], '%Y%m%d').date() + timedelta(days=1) if hist['dates']
           else today - timedelta(days=KEEP_DAYS * 3 // 2))
    added = 0
    try:
        while day <= today:
            if day.weekday() < 5:
                index, rows = fetch_quotes(day)
                if index:     # None＝休市或尚未公布
                    if not any(t.endswith('.TWO') for t in rows):
                        raise RuntimeError(f'{day} 上櫃行情尚未公布，本日不收，下次再補')
                    _append_day(hist, f'{day:%Y%m%d}', rows)
                    added += 1
                if day < today:
                    time.sleep(FETCH_GAP)
            day += timedelta(days=1)
    finally:
        if added:             # 中途失敗也保留已收到的日子
            _save_history(hist)
    refresh_industry_map()
    print(f'[radar-collect] 新增 {added} 日，快取共 {len(hist["dates"])} 日 '
          f'{len(hist["stocks"])} 檔，最新 {hist["dates"][-1] if hist["dates"] else "無"}')


def refresh_industry_map(max_age_days: int = 30):
    """以月營收彙總表的「產業別」欄建立 sid → 產業名稱對照（30 天更新一次）。"""
    try:
        cached = json.loads(INDUSTRY_PATH.read_text(encoding='utf-8'))
        fetched = datetime.strptime(cached.get('fetched_at', ''), '%Y-%m-%d')
        if (datetime.now() - fetched).days < max_age_days:
            return
    except Exception:
        pass
    mapping = {}
    for url in (TWSE_REVENUE_URL, TPEX_REVENUE_URL):
        try:
            for r in fetch_json(url):
                sid = str(r.get('公司代號', '')).strip()
                ind = str(r.get('產業別', '')).strip()
                if sid and ind:
                    mapping[sid] = ind
        except Exception as e:
            print(f'[WARN] 產業別對照抓取失敗 {url}：{e}')
    if mapping:
        INDUSTRY_PATH.write_text(json.dumps({
            'fetched_at': datetime.now().strftime('%Y-%m-%d'),
            'map': mapping,
        }, ensure_ascii=False), encoding='utf-8')
        print(f'[radar-collect] 產業別對照更新：{len(mapping)} 檔')


# ── 週報表 ───────────────────────────────────────────────────────────────────

def _adjust(close: list) -> list:
    """還原分割、減資等公司行動：相鄰交易日變動超過漲跌幅限制時，把之前的價格乘上該比例。

    shortcut: 當天報酬視為 0（最多誤差一根漲跌停）；一般除權息未還原；新上市前 5 日無漲跌幅限制，
    其大漲大跌會被當成公司行動。要精確時改用 price_adjust 的事件表。
    """
    out, factor, later = list(close), 1.0, None
    for i in range(len(close) - 1, -1, -1):   # 由新到舊
        if not close[i]:
            continue
        if later and abs(later / close[i] - 1) > MAX_DAILY_MOVE:
            factor *= later / close[i]
        out[i], later = close[i] * factor, close[i]
    return out


def _ret(close: list, window: int):
    """近 window 日報酬率（%）；頭尾任一端無值則回 None。"""
    if len(close) < window + 1:
        return None
    a, b = close[-window - 1], close[-1]
    if not a or not b:
        return None
    return round((b - a) / a * 100, 2)


def report():
    hist = load_history()
    dates = hist['dates']
    # 最近交易日以每日掃描的報告為準：掃描已確認當日有 K 棒，休市日清單則可能漏列
    latest = max(p.parent.name for p in (ROOT / 'daily_reports').glob('2*/summary.json'))
    if len(dates) < MIN_DAYS or dates[-1] < latest:
        raise RuntimeError(f'快取不完整：{len(dates)} 日（至少 {MIN_DAYS}），最新 {dates[-1] if dates else "無"}'
                           f'，最近交易日 {latest}。保留舊報告，先跑 --collect 補齊')
    out = {
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'data_start': dates[0],
        'data_end': dates[-1],
        'days_collected': len(dates),
    }
    window = 20
    try:
        ind_map = json.loads(INDUSTRY_PATH.read_text(encoding='utf-8'))['map']
    except Exception:
        ind_map = {}
    try:
        watch = {s['id']: s for s in
                 json.loads((DOCS_DIR / 'stocks_index.json').read_text(encoding='utf-8'))}
    except Exception:
        watch = {}

    # 個股動能 + 流動性
    universe = []
    for sid, s in hist['stocks'].items():
        close = _adjust(s['close'])
        r = _ret(close, window)
        if r is None:
            continue
        vals = [v for v in s['value'][-window:] if v]
        avg_value = int(sum(vals) / len(vals)) if vals else 0
        universe.append({
            'id': sid, 'name': s['name'], 'mkt': s['mkt'],
            'industry': ind_map.get(sid, '未分類'),
            'ret': r, 'ret60': _ret(close, 60), 'avg_value': avg_value,
        })

    # 動能百分位（只在流動性達標的池內排名，避免殭屍股干擾）
    liquid = [u for u in universe if u['avg_value'] >= MIN_AVG_VALUE]
    liquid.sort(key=lambda u: u['ret'])
    n = len(liquid)
    for i, u in enumerate(liquid):
        u['pct'] = round(i / max(n - 1, 1) * 100, 1)

    # 市場廣度
    rets = [u['ret'] for u in liquid]
    out.update({
        'status': 'ok',
        'window': window,
        'universe_size': n,
        'market': {
            'breadth_pos_ratio': round(sum(1 for r in rets if r > 0) / n * 100, 1) if n else None,
            'median_ret': round(statistics.median(rets), 2) if rets else None,
        },
    })

    # 產業動能排行
    by_ind = {}
    for u in liquid:
        by_ind.setdefault(u['industry'], []).append(u)
    sectors = []
    for ind, members in by_ind.items():
        if ind == '未分類' or len(members) < SECTOR_MIN_N:
            continue
        r60s = [m['ret60'] for m in members if m['ret60'] is not None]
        sectors.append({
            'industry': ind,
            'n': len(members),
            'median_ret': round(statistics.median([m['ret'] for m in members]), 2),
            'median_ret60': round(statistics.median(r60s), 2) if r60s else None,
            'watchlist_n': sum(1 for m in members if m['id'] in watch),
            'leaders': [{'id': m['id'], 'name': m['name'], 'ret': m['ret']}
                        for m in sorted(members, key=lambda x: -x['ret'])[:3]],
        })
    sectors.sort(key=lambda s: -s['median_ret'])
    out['sectors'] = sectors

    # 進場候選：動能前段班且不在名單
    out['entry_candidates'] = sorted(
        [{k: u[k] for k in ('id', 'name', 'mkt', 'industry', 'ret', 'ret60', 'avg_value', 'pct')}
         for u in liquid if u['pct'] >= ENTRY_PCT and u['id'] not in watch],
        key=lambda u: -u['ret'])[:30]

    # 汰除候選：名單內動能後段班，累計連續週數
    # 同一週重跑時從上週的週數重算，不可再加一次
    iso_week = lambda d: list(datetime.strptime(d, '%Y%m%d').isocalendar()[:2])   # noqa: E731
    prev = json.loads(REPORT_PATH.read_text(encoding='utf-8')) if REPORT_PATH.exists() else {}
    rerun = bool(prev.get('data_end')) and iso_week(prev['data_end']) == iso_week(dates[-1])
    prev_streak = prev.get('prev_streak' if rerun else 'low_streak', {})
    liquid_map = {u['id']: u for u in liquid}
    low_streak, exit_candidates = {}, []
    for sid, info in watch.items():
        u = liquid_map.get(sid)
        if u is None:
            continue  # 流動性不足或無資料，不評分
        if u['pct'] <= EXIT_PCT:
            low_streak[sid] = prev_streak.get(sid, 0) + 1
            exit_candidates.append({
                'id': sid, 'name': info.get('name', u['name']),
                'sector': info.get('sector', ''), 'industry': u['industry'],
                'ret': u['ret'], 'ret60': u['ret60'], 'pct': u['pct'],
                'weeks_low': low_streak[sid],
            })
    exit_candidates.sort(key=lambda x: (-x['weeks_low'], x['pct']))
    out['exit_candidates'] = exit_candidates
    out['low_streak'] = low_streak
    out['prev_streak'] = prev_streak

    REPORT_PATH.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
    print(f'[radar-report] window={window} 池={n} 檔，產業 {len(sectors)} 類，'
          f'進場候選 {len(out["entry_candidates"])}、汰除候選 {len(exit_candidates)}')


def main():
    ap = argparse.ArgumentParser(description='全市場動能雷達')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--collect', action='store_true', help='每日收集全市場行情快取')
    g.add_argument('--report', action='store_true', help='產出 docs/rotation_radar.json')
    args = ap.parse_args()
    if args.collect:
        collect()
    else:
        report()


if __name__ == '__main__':
    main()
