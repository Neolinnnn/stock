# scripts/strategies/07_analyzer_framework.py
"""
Analyzer Framework 每日選股：MA多頭排列 + 偏離度 + 縮量回踩。
由 scripts/analyzer_daily.py 呼叫 scan_daily()，結果上傳 Notion。
"""
import sys
import pandas as pd
from pathlib import Path
from datetime import timedelta, date as dt_date

sys.path.insert(0, str(Path(__file__).parent.parent))

from datafeed import finmind_fetch

# ── 股票池 ────────────────────────────────────────────────────────────────────
SECTORS = {
    '光通訊': {
        '4979': '華星光', '3450': '聯鈞', '3665': '貿聯-KY',
        '3105': '穩懋', '8086': '宏捷科', '2455': '全新',
        '4906': '正文', '2345': '智邦',
    },
    '記憶體': {
        '2408': '南亞科', '2337': '旺宏', '2344': '華邦電',
        '3006': '晶豪科', '2451': '創見', '5289': '宜鼎',
        '4967': '十銓', '3260': '威剛', '6770': '力積電', '8299': '群聯',
    },
    'AI伺服器': {
        '2317': '鴻海', '2382': '廣達', '3231': '緯創',
        '2376': '技嘉', '4938': '和碩', '2357': '華碩',
    },
    '封測': {
        '3711': '日月光投控', '2449': '京元電子', '6510': '精測',
        '2441': '超豐', '6257': '矽格', '6239': '力成',
        '8150': '南茂', '6147': '頎邦', '3264': '欣銓', '2369': '菱生',
    },
    '光學': {'3008': '大立光', '3406': '玉晶光'},
    'IC設計': {
        '2454': '聯發科', '3034': '聯詠', '4966': '譜瑞-KY',
        '4919': '新唐', '2388': '威盛', '2379': '瑞昱',
        '6415': '矽力-KY', '5269': '祥碩', '2458': '義隆', '3014': '聯陽',
    },
    '車用電子': {'3552': '同致', '1533': '車王電', '2497': '怡利電'},
    '被動元件': {'2327': '國巨', '2492': '華新科'},
}

STOCK_NAME    = {sid: name for sec in SECTORS.values() for sid, name in sec.items()}
ALL_STOCK_IDS = list(STOCK_NAME.keys())



# ── 指標計算 ──────────────────────────────────────────────────────────────────

def compute_ma_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """新增 ma5、ma20、vol_ma20 欄位並回傳新 DataFrame。"""
    df = df.copy()
    df['ma5']      = df['close'].rolling(5).mean()
    df['ma20']     = df['close'].rolling(20).mean()
    df['vol_ma20'] = df['volume'].rolling(20).mean()
    return df


# ── 訊號產生 ──────────────────────────────────────────────────────────────────

def generate_signals_a(
    stock_id: str,
    df: pd.DataFrame,
    stock_name: str = '',
) -> list[dict]:
    """
    規則A：4 條件全中才發訊。
      1. MA5 > MA20
      2. (close - MA5) / MA5 < 0.05
      3. volume < vol_ma20 * 0.8
      4. MA5 * 0.97 <= close <= MA5 * 1.03

    df 需已含 ma5、ma20、vol_ma20（先呼叫 compute_ma_indicators）。
    回傳格式與 backtest.py load_buy_signals() 相容。
    """
    signals = []
    for _, row in df.iterrows():
        ma5      = row.get('ma5')
        ma20     = row.get('ma20')
        vol_ma20 = row.get('vol_ma20')
        close    = row['close']
        volume   = row['volume']

        if pd.isna(ma5) or pd.isna(ma20) or pd.isna(vol_ma20) or ma5 == 0:
            continue

        c1 = ma5 > ma20
        c2 = (close - ma5) / ma5 < 0.05
        c3 = volume < vol_ma20 * 0.8
        c4 = ma5 * 0.97 <= close <= ma5 * 1.03

        if c1 and c2 and c3 and c4:
            date_str = str(row['date']).replace('-', '')
            signals.append({
                'date':         date_str,
                'stock_id':     stock_id,
                'stock_name':   stock_name,
                'signal_close': float(close),
                'amount':       3000.0,
            })
    return signals


def generate_signals_b(
    stock_id: str,
    df: pd.DataFrame,
    inst_df: pd.DataFrame,
    stock_name: str = '',
) -> list[dict]:
    """
    規則B：規則A + 三大法人過濾。
      條件5：(外資買進股 - 外資賣出股) + (投信買進股 - 投信賣出股) > 0

    inst_df 欄位：date（YYYY-MM-DD）、name（FinMind 英文代碼）、buy（股）、sell（股）
    inst_df 為空（抓取失敗或查無資料）時無從判定，回傳空清單。
    """
    signals_a = generate_signals_a(stock_id, df, stock_name)
    if not signals_a or inst_df.empty:
        return []

    filt = inst_df[inst_df['name'].isin(['Foreign_Investor', 'Investment_Trust'])].copy()
    filt['net'] = filt['buy'] - filt['sell']
    daily_net = filt.groupby('date')['net'].sum()
    net_by_date = {str(d).replace('-', ''): float(v) for d, v in daily_net.items()}

    return [s for s in signals_a if net_by_date.get(s['date'], 0) > 0]


# ── 資料抓取 ──────────────────────────────────────────────────────────────────

def fetch_ohlc(stock_ids: list[str], start: str, end: str) -> dict:
    """
    回傳 {stock_id: {date_str(YYYYMMDD): {'open','high','low','close','volume'}}}
    start/end 格式：'YYYY-MM-DD'
    FinMind 欄名：max=high, min=low, Trading_Volume=volume
    """
    price_data: dict[str, dict] = {}
    for sid in stock_ids:
        try:
            raw = finmind_fetch('taiwan_stock_daily', stock_id=sid,
                                start_date=start, end_date=end)
            if raw is None or raw.empty:
                price_data[sid] = {}
                continue
            raw['_date'] = pd.to_datetime(raw['date']).dt.strftime('%Y%m%d')
            price_data[sid] = {
                row['_date']: {
                    'open':   float(row['open']),
                    'high':   float(row.get('max',  row['open'])),
                    'low':    float(row.get('min',  row['close'])),
                    'close':  float(row['close']),
                    'volume': float(row.get('Trading_Volume', 0)),
                }
                for _, row in raw.iterrows()
            }
        except Exception as e:
            print(f'    ⚠️  {sid} OHLC 失敗：{e}')
            price_data[sid] = {}
    return price_data


def fetch_institutional(stock_ids: list[str], start: str, end: str) -> dict:
    """
    回傳 {stock_id: DataFrame}，df 含 date(YYYY-MM-DD), name, buy, sell
    """
    result: dict[str, pd.DataFrame] = {}
    for sid in stock_ids:
        try:
            df = finmind_fetch('taiwan_stock_institutional_investors',
                               stock_id=sid, start_date=start, end_date=end)
            result[sid] = df if (df is not None and not df.empty) else pd.DataFrame()
        except Exception as e:
            print(f'    ⚠️  {sid} 法人資料失敗：{e}')
            result[sid] = pd.DataFrame()
    return result


# ── 訊號收集 ──────────────────────────────────────────────────────────────────

def collect_all_signals(
    price_data: dict,
    inst_data: dict | None = None,
    cutoff: str = '',
) -> tuple[list[dict], list[dict]]:
    """
    對所有個股產生規則A、規則B 訊號。
    cutoff：YYYYMMDD，只保留 >= cutoff 的訊號（排除 MA 預熱期）。
    回傳 (signals_a, signals_b)
    """
    signals_a, signals_b = [], []
    seen_a: set[tuple] = set()
    seen_b: set[tuple] = set()

    for sid, daily_ohlc in price_data.items():
        if not daily_ohlc:
            continue
        name = STOCK_NAME.get(sid, sid)

        rows = [{'date': d, **v} for d, v in sorted(daily_ohlc.items())]
        df = pd.DataFrame(rows)
        df['date'] = df['date'].apply(lambda x: f'{x[:4]}-{x[4:6]}-{x[6:]}')
        df = df.sort_values('date').reset_index(drop=True)
        df = compute_ma_indicators(df)

        inst_df = (inst_data or {}).get(sid, pd.DataFrame())

        for sig in generate_signals_a(sid, df, name):
            if cutoff and sig['date'] < cutoff:
                continue
            k = (sig['date'], sid)
            if k not in seen_a:
                seen_a.add(k)
                signals_a.append(sig)

        for sig in generate_signals_b(sid, df, inst_df, name):
            if cutoff and sig['date'] < cutoff:
                continue
            k = (sig['date'], sid)
            if k not in seen_b:
                seen_b.add(k)
                signals_b.append(sig)

    return signals_a, signals_b


# ── 每日掃描 ──────────────────────────────────────────────────────────────────

def scan_daily(no_institutional: bool = False) -> tuple[list[dict], list[dict], str]:
    """
    掃描最新交易日觸發的訊號，供每日自動化呼叫。
    回傳 (signals_a, signals_b, date_str)，date_str 為 YYYYMMDD；
    無資料時回傳 ([], [], '')。

    signals_a 的 chip_missing 表示該股訊號日沒有法人資料（規則B 未判定）。
    """
    today     = dt_date.today()
    start_str = (today - timedelta(days=70)).strftime('%Y-%m-%d')  # MA20 預熱 buffer
    end_str   = today.strftime('%Y-%m-%d')

    price_data = fetch_ohlc(ALL_STOCK_IDS, start_str, end_str)

    trading_days = {d for bars in price_data.values() for d in bars}
    if not trading_days:
        return [], [], ''
    latest = max(trading_days)  # YYYYMMDD

    signals_a, _ = collect_all_signals(price_data, cutoff=latest)
    signals_a = [s for s in signals_a if s['date'] == latest]

    # 法人資料只用來過濾規則A，僅抓觸發的個股，避免浪費 FinMind 額度
    inst_data = {}
    if not no_institutional:
        inst_data = fetch_institutional(
            [s['stock_id'] for s in signals_a], start_str, end_str)

    _, signals_b = collect_all_signals(price_data, inst_data, cutoff=latest)
    signals_b = [s for s in signals_b if s['date'] == latest]

    for sig in signals_a:
        inst_df = inst_data.get(sig['stock_id'], pd.DataFrame())
        sig['chip_missing'] = inst_df.empty or latest not in {
            str(d).replace('-', '') for d in inst_df['date']}

    # 加入族群欄位
    sector_of = {sid: sec for sec, stocks in SECTORS.items() for sid in stocks}
    for sig in signals_a:
        sig['sector'] = sector_of.get(sig['stock_id'], '')
    for sig in signals_b:
        sig['sector'] = sector_of.get(sig['stock_id'], '')

    return signals_a, signals_b, latest
