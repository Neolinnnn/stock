"""證交所／櫃買中心官方資料，欄位同 FinMind。只在 FinMind 額度用完時由 datafeed.finmind_fetch 呼叫。

兩個網站都會封鎖過於頻繁的連線，故每站每 GAP 秒最多一次；過去的月份與交易日存檔於
price_cache/official/，不重抓。連不上時整個行程不再嘗試，免得上百檔各重試一輪。
規格：docs/superpowers/specs/2026-12-24-finmind-fallback-design.md
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd

import datafeed

GAP = 1.7
INDEX_URLS = {
    'TAIEX': 'https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={:%Y%m}01&response=json',
    'TPEx': 'https://www.tpex.org.tw/www/zh-tw/indexInfo/inx?date={:%Y/%m}/01&response=json',
}
TWSE_INST = 'https://www.twse.com.tw/rwd/zh/fund/T86?date={:%Y%m%d}&selectType=ALLBUT0999&response=json'
# EW＝不含權證：全部（AL）約 740 KB，GitHub 主機抓常逾時或斷線；EW 約 130 KB，股票內容相同
TPEX_INST = 'https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={:%Y/%m/%d}&response=json'
TWSE_QUOTES = 'https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date={:%Y%m%d}&type=ALLBUT0999'
TPEX_QUOTES = 'https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date={:%Y/%m/%d}&response=json'

# FinMind 的法人名稱 → (證交所欄名, 櫃買欄位位置)，各為買進、賣出股數。櫃買欄名重複，只能用位置
INSTITUTIONS = {
    'Foreign_Investor': (('外陸資買進股數(不含外資自營商)', '外陸資賣出股數(不含外資自營商)'), (2, 3)),
    'Foreign_Dealer_Self': (('外資自營商買進股數', '外資自營商賣出股數'), (5, 6)),
    'Investment_Trust': (('投信買進股數', '投信賣出股數'), (11, 12)),
    'Dealer_self': (('自營商買進股數(自行買賣)', '自營商賣出股數(自行買賣)'), (14, 15)),
    'Dealer_Hedging': (('自營商買進股數(避險)', '自營商賣出股數(避險)'), (17, 18)),
}
TPEX_COLUMNS = 24

_last_call: dict[str, float] = {}
_host_locks = {'www.twse.com.tw': threading.Lock(), 'www.tpex.org.tw': threading.Lock()}
_memo: dict[str, list | dict] = {}   # 檔名 → 內容，同一行程共用
_memo_lock = threading.Lock()       # 每日掃描多執行緒同時要同一天時，第一個抓、其餘等
_down: str | None = None           # 連不上的原因；設定後本行程不再連線


def _get(url: str) -> dict:
    global _down
    import httpx
    host = url.split('/')[2]
    with _host_locks[host]:
        if _down:
            raise ConnectionError(_down)
        time.sleep(max(0.0, _last_call.get(host, 0.0) + GAP - time.monotonic()))
        try:
            return datafeed.retry(lambda: httpx.get(url, timeout=60).raise_for_status().json())
        except Exception as e:
            _down = f'{host} 連不上（{e!r}）'
            raise
        finally:
            _last_call[host] = time.monotonic()


def _num(text) -> float:
    return float(str(text).replace(',', ''))


def _cached(name: str, final: bool, fetch):
    """同一行程只抓一次；final（結果不會再變）另存檔供之後的執行使用。"""
    with _memo_lock:
        if name not in _memo:
            path = datafeed.PRICE_CACHE_DIR / 'official' / f'{name}.json'
            if path.exists():
                _memo[name] = json.loads(path.read_text(encoding='utf-8'))
            else:
                data = fetch()
                if final:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(data, separators=(',', ':')), encoding='utf-8')
                _memo[name] = data
        return _memo[name]


def _cached_day(prefix: str, day: str, fetch) -> dict:
    """某交易日的全市場表；過去的日子不完整視為錯誤，當日則當作還沒公布。"""
    past = day < datetime.now().strftime('%Y-%m-%d')

    def attempt():
        try:
            return fetch(datetime.strptime(day, '%Y-%m-%d'))
        except ValueError:
            if past:
                raise
            return {}
    return _cached(f'{prefix}_{day.replace("-", "")}', past, attempt)


# ── 指數 ─────────────────────────────────────────────────────────────────────

def _index_month(sid: str, month: datetime) -> list[list]:
    """該月每日 [日期, 開, 高, 低, 收]。"""
    raw = _get(INDEX_URLS[sid].format(month))
    rows = raw.get('data') if sid == 'TAIEX' else raw['tables'][0]['data']
    out = []
    for r in rows or []:
        y, m, d = r[0].split('/')
        year = int(y) + 1911 if len(y) < 4 else int(y)      # 證交所用民國年
        out.append([f'{year}-{m}-{d}', *(_num(x) for x in r[1:5])])
    return out


def index_history(sid: str, start: str, end: str) -> pd.DataFrame:
    """加權指數（TAIEX）或櫃買指數（TPEx）日 K；官方表沒有成交量，補 0。"""
    now = datetime.now()
    rows = []
    for month in pd.period_range(start[:7], min(end, now.strftime('%Y-%m-%d'))[:7], freq='M'):
        first = month.to_timestamp()
        rows += _cached(f'{sid}_{first:%Y%m}', first.strftime('%Y%m') < now.strftime('%Y%m'),
                        lambda: _index_month(sid, first))
    df = pd.DataFrame(rows, columns=['date', 'open', 'max', 'min', 'close'])
    return df[(df['date'] >= start) & (df['date'] <= end)].assign(stock_id=sid, Trading_Volume=0).reset_index(drop=True)


def trading_days(start: str, end: str) -> list[str]:
    """交易日＝加權指數有收盤的日子。"""
    return index_history('TAIEX', start, end)['date'].tolist()


# ── 個股每日行情（補 Yahoo 缺的日子） ────────────────────────────────────────

def _quote_rows(table: dict, code: str, cols: tuple) -> dict[str, list[float]]:
    pos = [table['fields'].index(c) for c in (code, *cols)]
    return {r[pos[0]].strip(): [_num(r[i]) for i in pos[1:]] for r in table['data']
            if len(r[pos[0]].strip()) == 4 and r[pos[-2]].strip().replace(',', '').replace('.', '').isdigit()}


def _fetch_quotes(day: datetime) -> dict[str, list[float]]:
    with ThreadPoolExecutor(2) as ex:
        twse, tpex = ex.map(_get, (TWSE_QUOTES.format(day), TPEX_QUOTES.format(day)))
    listed = next((t for t in twse.get('tables', []) if '證券代號' in (t.get('fields') or [])), None)
    otc = tpex['tables'][0]
    if listed is None or not otc.get('data'):
        raise ValueError(f'{day:%Y-%m-%d} 官方每日行情不完整')
    return {**_quote_rows(listed, '證券代號', ('開盤價', '最高價', '最低價', '收盤價', '成交股數')),
            **_quote_rows(otc, '代號', ('開盤', '最高', '最低', '收盤', '成交股數'))}


def quotes(day: str) -> dict[str, list[float]]:
    """全市場當日 {代號: [開, 高, 低, 收, 量]}；沒有成交的個股不列。"""
    return _cached_day('quotes', day, _fetch_quotes)


# ── 三大法人 ─────────────────────────────────────────────────────────────────

def _parse_day(rows: list[list], pos: list[int], total: int) -> dict[str, list[float]]:
    """{代號: 各法人買、賣股數}，只收四碼股票；分項合計須等於官方合計，否則代表欄位錯位。"""
    out = {}
    for r in rows:
        code = r[0].strip()
        if len(code) != 4 or not code.isdigit():
            continue
        v = [_num(r[i]) for i in pos]
        if sum(v[::2]) - sum(v[1::2]) != _num(r[total]):
            raise ValueError(f'{code} 三大法人分項與合計不符，官方表格格式可能已變更')
        out[code] = v
    return out


def _fetch_day(day: datetime) -> dict[str, list[float]]:
    with ThreadPoolExecutor(2) as ex:
        twse, tpex = ex.map(_get, (TWSE_INST.format(day), TPEX_INST.format(day)))
    listed, otc = {}, {}
    if twse.get('data'):
        f = twse['fields']
        listed = _parse_day(twse['data'], [f.index(c) for cols, _ in INSTITUTIONS.values() for c in cols],
                            f.index('三大法人買賣超股數'))
    table = tpex['tables'][0]
    if table.get('data'):
        if len(table['fields']) != TPEX_COLUMNS:
            raise ValueError('櫃買三大法人表欄位數改變')
        otc = _parse_day(table['data'], [i for _, cols in INSTITUTIONS.values() for i in cols], TPEX_COLUMNS - 1)
    if bool(listed) != bool(otc):      # 兩市場同步開休市，只有一邊有資料是抓取不完整
        raise ValueError(f'{day:%Y-%m-%d} 只有一個市場有三大法人資料')
    return {**listed, **otc}


def institutional(sid: str, start: str, end: str) -> pd.DataFrame:
    """三大法人每日買進、賣出股數（同 FinMind 每日每類別一列）；休市日沒有資料。"""
    today = datetime.now().strftime('%Y-%m-%d')
    rows = []
    for day in pd.bdate_range(start, min(end, today)).strftime('%Y-%m-%d'):
        v = _cached_day('inst', day, _fetch_day).get(sid)
        if v:
            rows += [{'date': day, 'stock_id': sid, 'name': n, 'buy': v[2 * i], 'sell': v[2 * i + 1]}
                     for i, n in enumerate(INSTITUTIONS)]
    return pd.DataFrame(rows, columns=['date', 'stock_id', 'name', 'buy', 'sell'])
