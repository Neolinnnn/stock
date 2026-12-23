"""台股價格／籌碼取數的統一資料層。

把原先散落在 daily_scan.py 等檔的「FinMind token 輪替 + 價格快取 +
yfinance 備援」整併於此，作為全專案唯一的取數入口，避免各檔各自重造。

對外 API：
    collect_tokens() / make_dataloader()   — FinMind DataLoader（自動帶 token）
    finmind_fetch(method, **kwargs)         — 呼叫 FinMind 方法，額度滿自動換 token，全滿改用備援來源
    fallback_note(sid=None)                 — 今天用過哪些備援來源的說明文字，供頁面標示
    load_price_cache(sid) / save_price_cache(...) — price_cache/{sid}.json 讀寫
    yf_history(sid, start, end)             — yfinance 備援（與 FinMind 同欄位）
    get_history(sid, data_days)             — 抓取/增量更新 K 棒，回傳 CachedStock
    CachedStock                              — twstock.Stock 的 duck-type
"""
import os
import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

# 快取目錄：repo 根目錄下的 price_cache/（與 daily_scan 原行為一致）
PRICE_CACHE_DIR = Path(__file__).parent.parent / 'price_cache'

# FinMind token 輪替
_FINMIND_TOKENS: list = []
_finmind_token_idx = 0


# FinMind 對「帳號等級不足」回的是永久性拒絕，不是暫時性失敗。
# 重試只是白等退避時間、白燒 API 次數，結果一定一樣。
_PERMANENT_ERR = ('your level is', 'please update your user level')


def _is_permanent(e) -> bool:
    """判斷是否為重試也不會變的錯誤。"""
    s = str(e).lower()
    return any(k in s for k in _PERMANENT_ERR)


# 額度滿／IP 被封時，同一組 token 立刻重試結果一定一樣，只會多燒請求。
# 額度滿交給 finmind_fetch 換 token；IP 被封則觸發熔斷（見 finmind_fetch）。
# 前例：2026-12-15 額度滿後逐檔重試，打了 1,443 次（平常約 650 次）並被封 IP，
# daily_scan 步驟從 8 分鐘拖到 25 分鐘。
_QUOTA_ERR = ('upper limit', 'quota')
_BANNED_ERR = ('ip banned',)


def _is_quota(e) -> bool:
    s = str(e).lower()
    # KeyError('data') = FinMind 回傳無 data 欄位，通常是限流的另一種表現
    return (any(k in s for k in _QUOTA_ERR)
            or (isinstance(e, KeyError) and str(e) == "'data'"))


def _is_banned(e) -> bool:
    s = str(e).lower()
    return any(k in s for k in _BANNED_ERR)


def _no_retry(e) -> bool:
    """重試也不會變、且只會多燒請求的錯誤。KeyError('data') 不在此列，
    因它也可能是暫時性異常，維持原本的重試行為。"""
    if isinstance(e, KeyError):
        return _is_permanent(e) or _is_banned(e)
    return _is_permanent(e) or _is_quota(e) or _is_banned(e)


def retry(fn, *args, max_retries: int = 3, base_delay: float = 3.0, **kwargs):
    """對 fn(*args, **kwargs) 執行最多 max_retries 次重試，
    每次等待 base_delay * 2^attempt 秒（指數退避）。

    永久性錯誤直接拋出不重試——例如集保資料需要贊助等級帳號，
    免費帳號重試三次還是三次拒絕，只是讓每檔個股多花 10 秒、多燒 2 次呼叫。"""
    for attempt in range(max_retries + 1):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if attempt == max_retries or _no_retry(e):
                raise
            wait = base_delay * (2 ** attempt)
            print(f'    [retry {attempt+1}/{max_retries}] {fn.__name__ if hasattr(fn,"__name__") else "call"} 失敗，{wait:.0f}s 後重試…（{e}）')
            time.sleep(wait)


def collect_tokens():
    global _FINMIND_TOKENS
    if _FINMIND_TOKENS:
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).parent.parent / '.env')
    except ImportError:
        pass
    tokens = []
    for key in ['FINMIND_TOKEN'] + [f'FINMIND_TOKEN_{i}' for i in range(1, 5)]:
        t = os.environ.get(key, '')
        if t and t not in tokens:
            tokens.append(t)
    _FINMIND_TOKENS = tokens
    if tokens:
        print(f'[FinMind] 載入 {len(tokens)} 組 token')


# DataLoader 快取：每次新建都會 login_by_token，多打一次 user_info 請求，
# 且無法重用 HTTP 連線。以「執行緒 × token」為單位快取——daily_scan 以
# ThreadPoolExecutor 並行抓取，requests.Session 不保證跨執行緒安全，故不跨執行緒共用。
_dl_local = threading.local()

# 熔斷：IP 被封、或所有 token 額度皆滿時設定原因字串，本行程內後續呼叫一律
# 直接拋出 FinMindUnavailable，不再打 FinMind（呼叫端既有的快取／yfinance 備援照常接手）。
# 每個 workflow step 是獨立行程，下一步會重新嘗試一次。
_finmind_tripped = None
_trip_lock = threading.Lock()
_token_lock = threading.Lock()   # 保護 _finmind_token_idx 的讀取與輪替


class FinMindUnavailable(RuntimeError):
    """FinMind 已熔斷（IP 被封或額度耗盡），本行程不再呼叫。"""


def _trip(reason: str):
    global _finmind_tripped
    with _trip_lock:
        if _finmind_tripped is None:
            _finmind_tripped = reason
            print(f'  [FinMind] ⛔ 熔斷：{reason}；本行程後續請求改走快取／備援')


def make_dataloader():
    collect_tokens()
    if not _FINMIND_TOKENS:
        from FinMind.data import DataLoader
        return DataLoader()
    token = _FINMIND_TOKENS[_finmind_token_idx % len(_FINMIND_TOKENS)]
    cache = getattr(_dl_local, 'loaders', None)
    if cache is None:
        cache = _dl_local.loaders = {}
    dl = cache.get(token)
    if dl is None:
        from FinMind.data import DataLoader
        dl = DataLoader()
        try:
            dl.login_by_token(api_token=token)
        except Exception:
            pass
        cache[token] = dl
    return dl


def finmind_fetch(method_name: str, **kwargs):
    """呼叫 FinMind；IP 被封或所有 token 額度皆滿時改用備援來源，備援也沒有才拋 FinMindUnavailable。"""
    try:
        return _call_finmind(method_name, **kwargs)
    except FinMindUnavailable:
        try:
            df = _fallback(method_name, **kwargs)
        except Exception as e:
            print(f'  [備援] {method_name} {kwargs.get("stock_id", "")} 失敗：{e!r}')
            df = None
        if df is None or df.empty:
            raise
        return df


def _fallback(method_name: str, stock_id=None, start_date=None, end_date=None, **_):
    """FinMind 用不了時的替代來源，欄位與 FinMind 相同；沒有替代來源的資料表回 None。"""
    import official_feed
    end = end_date or datetime.now().strftime('%Y-%m-%d')
    if method_name == 'taiwan_stock_institutional_investors':
        df, source = official_feed.institutional(stock_id, start_date, end), 'inst'
    elif method_name != 'taiwan_stock_daily':
        return None
    elif stock_id in official_feed.INDEX_URLS:
        df, source = official_feed.index_history(stock_id, start_date, end), 'index'
    else:
        return yf_history(stock_id, start_date, end, fill=True)      # 自行記錄來源
    if not df.empty:
        _record_fallback(source, stock_id)
    return df


_fallback_lock = threading.Lock()


def _used_today() -> dict:
    """今天用過的備援 {來源: [代號]}。存檔是因為抓資料與產生頁面常在不同行程。"""
    path = PRICE_CACHE_DIR / 'official' / 'used.json'
    used = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    return used.get('sources', {}) if used.get('date') == datetime.now().strftime('%Y-%m-%d') else {}


def _record_fallback(source: str, sid: str):
    with _fallback_lock:
        used = _used_today()
        if sid in used.get(source, []):
            return
        used.setdefault(source, []).append(sid)
        path = PRICE_CACHE_DIR / 'official' / 'used.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'date': datetime.now().strftime('%Y-%m-%d'), 'sources': used}), encoding='utf-8')


def fallback_note(sid: str | None = None) -> str:
    """今天用過的備援來源說明；給 sid 只看該檔。沒用到回空字串。"""
    parts, used = [], _used_today()
    # 股價已標示 Yahoo 的個股，除權息不重複列
    used['events'] = [s for s in used.get('events', []) if s not in used.get('price', [])]
    for source, text in (('price', '股價取自 Yahoo 股市'), ('events', '除權息取自 Yahoo 股市'),
                         ('index', '指數取自證交所／櫃買中心'), ('inst', '三大法人買賣超取自證交所／櫃買中心')):
        sids = used.get(source, [])
        if sid is None and sids:
            parts.append(text if source == 'index' else f'{len(sids)} 檔{text}')
        elif sid in sids:
            parts.append(text)
    return f'FinMind 額度用完或無法使用，本次{"、".join(parts)}' if parts else ''


def _call_finmind(method_name: str, **kwargs):
    """呼叫 FinMind DataLoader 方法；額度超限時自動輪替 token。

    IP 被封或所有 token 額度皆滿時熔斷，之後的呼叫直接拋 FinMindUnavailable。"""
    global _finmind_token_idx
    if _finmind_tripped:
        raise FinMindUnavailable(_finmind_tripped)
    collect_tokens()
    n = max(1, len(_FINMIND_TOKENS))
    last_err = None
    all_hard_quota = True   # 每組都明確回「額度滿」（不含 KeyError('data') 這種曖昧訊號）
    # 以本次呼叫實際試過的 token 判定「全部額度滿」：daily_scan 多執行緒共用
    # _finmind_token_idx，別的執行緒可能在兩次嘗試之間把它轉走，單純數次數
    # 會重複打同一組、漏掉仍可用的 token，進而誤觸熔斷。
    tried = set()
    while True:
        with _token_lock:
            if _finmind_token_idx in tried:
                untried = [i for i in range(n) if i not in tried]
                if not untried:
                    break
                _finmind_token_idx = untried[0]
            cur = _finmind_token_idx
            # 在鎖內取 loader，確保拿到的就是 cur 這組 token
            dl = make_dataloader()
        tried.add(cur)
        method = getattr(dl, method_name)
        try:
            return retry(method, max_retries=2, base_delay=2.0, **kwargs)
        except Exception as e:
            last_err = e
            if _is_banned(e):
                _trip(f'IP 被封（{e}）')
                raise FinMindUnavailable(_finmind_tripped) from e
            if not _is_quota(e):
                raise
            if isinstance(e, KeyError):
                all_hard_quota = False
            if n > 1:
                with _token_lock:
                    if _finmind_token_idx == cur:   # 別的執行緒已轉走就不再轉
                        _finmind_token_idx = (cur + 1) % n
                        print(f'  [FinMind] 額度已滿，切換至 token[{_finmind_token_idx}]')
    # KeyError('data') 也可能只是單檔異常，不足以讓整個行程停用 FinMind
    if not all_hard_quota:
        raise last_err
    # 每組 token 都回額度滿：繼續打只會被封 IP
    _trip(f'{n} 組 token 額度皆滿（{last_err}）')
    raise FinMindUnavailable(_finmind_tripped) from last_err


class CachedStock:
    """Duck-type for twstock.Stock backed by local price cache."""
    __slots__ = ('price', 'date', 'high', 'low', 'volume', 'open')

    def __init__(self, price, date, high, low, volume=None, opens=None):
        self.price = price
        self.date = date
        self.high = high
        self.low = low
        self.volume = volume or []
        self.open = opens or []


def load_price_cache(sid: str):
    path = PRICE_CACHE_DIR / f'{sid}.json'
    if not path.exists():
        return None
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        dates = [datetime.strptime(x, '%Y-%m-%d').date() for x in d['dates']]
        return {
            'dates': dates,
            'prices': d['prices'],
            'highs': d.get('highs', []),
            'lows': d.get('lows', []),
            'volumes': d.get('volumes', []),
            'opens': d.get('opens', []),   # 2026-12 前的快取沒有
        }
    except Exception:
        return None


def save_price_cache(sid: str, dates, prices, highs, lows, volumes, opens):
    PRICE_CACHE_DIR.mkdir(exist_ok=True)
    path = PRICE_CACHE_DIR / f'{sid}.json'
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({
            'sid': sid,
            'updated_at': datetime.now().strftime('%Y-%m-%d'),
            'dates': [d.strftime('%Y-%m-%d') if hasattr(d, 'strftime') else str(d)
                      for d in dates],
            'prices': prices,
            'highs': highs,
            'lows': lows,
            'volumes': volumes,
            'opens': opens,
        }, f, separators=(',', ':'))


def _yf_bars(sid: str, start: str, end: str):
    """Yahoo 日 K（價量已依分割調整），另附 after＝該日之後的分割倍數連乘積。上市 .TW → 上櫃 .TWO 依序嘗試，
    無資料回 None。yfinance 為軟依賴（macro/requirements.txt 已含）。"""
    try:
        import yfinance as yf
    except ImportError:
        return None
    end_plus = (datetime.strptime(end, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y-%m-%d')
    for suffix in ('.TW', '.TWO'):
        try:
            h = yf.Ticker(sid + suffix).history(start=start, end=end_plus, auto_adjust=False)
        except Exception:
            continue
        if h is None or h.empty:
            continue
        h = h[h['Close'] > 0].copy()
        h['split'] = h['Stock Splits'].where(h['Stock Splits'] > 0, 1.0)
        h['after'] = h['split'][::-1].cumprod()[::-1] / h['split']
        return h
    return None


def yf_history(sid: str, start: str, end: str, fill: bool = False):
    """yfinance 備援（FinMind 額度耗盡/失敗時用）：回傳與 FinMind 同欄位的未還原日 K。

    fill：Yahoo 常缺最新一天，部分上櫃股也缺過去幾天，以官方每日行情補上；官方抓不到則拋錯。"""
    h = _yf_bars(sid, start, end)
    if h is None or h.empty:
        return None
    import pandas as _pd
    first = h.index[0].strftime('%Y-%m-%d')
    # 停牌期間 Yahoo 以前一日收盤、零成交量填補；FinMind 沒有這些列
    h = h[~((h['Volume'].fillna(0) == 0) & (h['High'] == h['Low']))]
    df = _pd.DataFrame({
        'date': [d.strftime('%Y-%m-%d') for d in h.index],
        **{k: (h[c] * h['after']).round(2).values
           for k, c in (('open', 'Open'), ('close', 'Close'), ('max', 'High'), ('min', 'Low'))},
        'Trading_Volume': (h['Volume'].fillna(0) / h['after']).round().values,
    })
    if fill:
        import official_feed
        # 零成交的填補列也可能是 Yahoo 漏資料，一併向官方查；官方也沒有才是真停牌
        have = set(df['date'])
        missing = [d for d in official_feed.trading_days(first, end) if d not in have]
        rows = [[d, o, c, hi, lo, v] for d in missing
                for o, hi, lo, c, v in [official_feed.quotes(d).get(sid) or [None] * 5] if c]
        if rows:
            df = _pd.concat([df, _pd.DataFrame(rows, columns=df.columns)]).sort_values('date', ignore_index=True)
    print(f'    [{sid}] FinMind 失敗，改用 yfinance 備援（{len(df)} 筆）')
    _record_fallback('price', sid)
    return df


def yf_events(sid: str, start: str, end: str) -> list[dict] | None:
    """yfinance 的除息與分割（含減資、面額變更），格式同 price_adjust.parse_events；無資料回 None。"""
    h = _yf_bars(sid, start, end)
    if h is None or h.empty:
        return None
    ratio = h['Adj Close'] / h['Close']
    events = []
    for prev, cur, day, dividend, split in zip(ratio, ratio[1:], h.index[1:], h['Dividends'][1:], h['split'][1:]):
        if dividend > 0:
            events.append({'date': day.strftime('%Y%m%d'), 'factor': float(prev / cur), 'shares': False})
        if split != 1:
            events.append({'date': day.strftime('%Y%m%d'), 'factor': float(1 / split), 'shares': True})
    _record_fallback('events', sid)
    return events


def get_history(sid, data_days: int):
    """抓取/更新 K 棒歷史，快取於 price_cache/{sid}.json。
    使用 FinMind taiwan_stock_daily（不受 TWSE IP 封鎖）；失敗時 yfinance 備援。
    非週一時只補快取末日後 7 天，每次掃描僅 ~88 次 FinMind 請求。

    data_days：所需最少天數（原 daily_scan 的 DATA_DAYS）。"""
    today = datetime.now()
    is_monday = today.weekday() == 0
    cached = None if is_monday else load_price_cache(sid)

    def _df_to_arrays(df):
        df = df.dropna(subset=['close']).sort_values('date').reset_index(drop=True)
        if df.empty:
            raise ValueError('close 全為 NaN')
        dates  = [datetime.strptime(str(d), '%Y-%m-%d').date() for d in df['date']]
        prices = [float(v) for v in df['close']]
        highs  = [float(v) for v in df['max']]
        lows   = [float(v) for v in df['min']]
        vols   = [int(v) for v in df['Trading_Volume']]
        opens  = [float(v) for v in df['open']]
        return dates, prices, highs, lows, vols, opens

    if cached is None or len(cached['prices']) < data_days:
        start = (today - timedelta(days=int(data_days * 1.6))).strftime('%Y-%m-%d')
        end = today.strftime('%Y-%m-%d')
        try:
            df = finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date=start, end_date=end)
        except Exception:
            df = None
        if df is None or df.empty:
            df = yf_history(sid, start, end)
        if df is None or df.empty:
            raise ValueError(f'{sid} FinMind 與 yfinance 均無資料')
        dates, prices, highs, lows, vols, opens = _df_to_arrays(df)
        save_price_cache(sid, dates, prices, highs, lows, vols, opens)
        return CachedStock(prices, dates, highs, lows, vols, opens)

    # 增量：只補快取末日後（重疊 5 天確保無缺口）
    last_date = cached['dates'][-1]
    fetch_start = (last_date - timedelta(days=5)).strftime('%Y-%m-%d')
    fetch_end = today.strftime('%Y-%m-%d')

    try:
        df = finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date=fetch_start, end_date=fetch_end)
        if df is None or df.empty:
            raise ValueError(f'{sid} 增量抓取空資料')
        new_dates, new_prices, new_highs, new_lows, new_vols, new_opens = _df_to_arrays(df)
    except Exception as e:
        df = yf_history(sid, fetch_start, fetch_end)
        if df is None or df.empty:
            print(f'    [{sid}] 增量抓取失敗（{e}），使用快取（{last_date}）')
            return CachedStock(cached['prices'], cached['dates'],
                               cached['highs'], cached['lows'], cached['volumes'], cached['opens'])
        new_dates, new_prices, new_highs, new_lows, new_vols, new_opens = _df_to_arrays(df)

    # 合併去重（以日期字串為鍵，新資料覆蓋舊資料）
    dm: dict = {}
    for i, d in enumerate(cached['dates']):
        dk = d.strftime('%Y-%m-%d') if hasattr(d, 'strftime') else str(d)
        dm[dk] = (
            cached['prices'][i],
            cached['highs'][i] if i < len(cached['highs']) else None,
            cached['lows'][i] if i < len(cached['lows']) else None,
            cached['volumes'][i] if i < len(cached['volumes']) else None,
            cached['opens'][i] if i < len(cached['opens']) else None,
        )
    for i, d in enumerate(new_dates):
        dk = d.strftime('%Y-%m-%d') if hasattr(d, 'strftime') else str(d)
        dm[dk] = (
            new_prices[i] if i < len(new_prices) else None,
            new_highs[i] if i < len(new_highs) else None,
            new_lows[i] if i < len(new_lows) else None,
            new_vols[i] if i < len(new_vols) else None,
            new_opens[i] if i < len(new_opens) else None,
        )

    keys = sorted(dk for dk, v in dm.items() if v[0] is not None)
    m_dates = [datetime.strptime(k, '%Y-%m-%d').date() for k in keys]
    m_prices = [dm[k][0] for k in keys]
    m_highs = [dm[k][1] for k in keys]
    m_lows = [dm[k][2] for k in keys]
    m_vols = [dm[k][3] for k in keys]
    m_opens = [dm[k][4] for k in keys]

    save_price_cache(sid, m_dates, m_prices, m_highs, m_lows, m_vols, m_opens)
    return CachedStock(m_prices, m_dates, m_highs, m_lows, m_vols, m_opens)
