"""
每日收盤後掃描 - 7 大族群技術/基本/籌碼/消息面綜合
Daily Post-Market Sector Scan

輸出：
  - daily_reports/YYYYMMDD/summary.json  （Notion 上傳用）
  - daily_reports/YYYYMMDD/summary.md    （人類可讀）
  - daily_reports/YYYYMMDD/*.png         （族群比較圖 / 個股圖表）

用法：
  python scripts/daily_scan.py                 # 資料非當日即中止
  python scripts/daily_scan.py --allow-stale   # 休市日手動補跑
"""
import sys, os, json, math
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 載入主引擎
_main = os.path.join(os.path.dirname(__file__), 'batch_scan.py')
with open(_main, encoding='utf-8') as f:
    code = f.read()
code = code.split("if __name__ == '__main__':")[0]
exec(code, globals())

import time
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


# 以 `python scripts/daily_scan.py` 執行時 sys.path[0] 是 scripts/，repo 根目錄不在其中，
# `from indicators.xxx import` 會 ModuleNotFoundError。scan_sector 把它當可選模組吞掉，
# 結果 2026-07-03 起分點、主力分數、籌碼分層全數靜默為 None。放最前面優先於同名外部套件。
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# 取數統一走 datafeed（FinMind token 輪替 + 價格快取 + yfinance 備援）
import datafeed
from datafeed import finmind_fetch as _finmind_fetch


# 支援中文（跨平台自動偵測，CI 用 Noto CJK）
from cjk_font import setup_cjk_font
setup_cjk_font()

# 進場乖離率上限：qualified 推薦只取「貼近 MA10」的個股，避免追高。
# 依據 2026 全市場回測（136 筆訊號）：乖離 MA10 ≤2% 勝率 27% / 平均 +0.1%，
# 對照全收 19% / -2.5%；乖離 2~6% 區間勝率僅 9~10%（追高重災區）。
MAX_BIAS_MA10 = 2.0

# 族群 regime 閘門：qualified 推薦只取「所屬族群正強勢」（avg_ret > 3，與
# strong_sectors 同一定義）的個股。2026 回測顯示大盤 regime 無效（指數全程
# 站上 MA60、127/128 筆皆多頭），真正有效的是族群強弱疊加乖離率：
#   乖離≤2% 單獨        → 45 筆 勝率 27% / 平均 +0.1%
#   乖離≤2% + 族群強勢  → 21 筆 勝率 38% / 平均 +3.1%
# 代價是訊號數大幅縮減（更挑）。設 False 可關閉此閘門。
#
# 2026-09-24 改為 False（族群強弱只當標籤，不擋訊號）。以現行規則重建 2025-01~2026-06
# 逐筆回測（雙篩選命中 670 筆）：族群閘門在 TP15/SL15 下無差別（留 71%/+7.4% vs 擋 69%/+7.3%），
# 搭配建議出場「追蹤停損15%」反而扣分（留 +17.3% vs 被擋 +27.3%），且砍掉 84% 訊號；
# 2026-07~09 樣本外亦未見加分（留 70% vs 擋 76%）。上述 21 筆為小樣本、同期資料。
REQUIRE_STRONG_SECTOR = False

# ── 7 大族群定義 ──────────────────────────────────────────────────────────────
SECTORS = {
    '光通訊': {
        '4979': '華星光', '3450': '聯鈞',
        '3105': '穩懋', '8086': '宏捷科', '2455': '全新',
        '4906': '正文', '2345': '智邦',
    },
    '記憶體': {
        '2408': '南亞科', '2337': '旺宏', '2344': '華邦電',
        '3006': '晶豪科', '2451': '創見', '5289': '宜鼎',
        '4967': '十銓', '3260': '威剛', '6770': '力積電',
        '8299': '群聯',
    },
    'AI伺服器': {
        '2317': '鴻海', '2382': '廣達', '3231': '緯創',
        '2376': '技嘉', '4938': '和碩', '2357': '華碩',
        '3665': '貿聯-KY',  # 產銷 55% HPC 資料中心線束/電源互連（自光通訊移入）
        '6278': '台表科',   # 伺服器/顯卡板卡 SMT 組裝（原小摩名單）
    },
    '封測': {
        '3711': '日月光投控', '2449': '京元電子', '6510': '精測',
        '2441': '超豐', '6257': '矽格', '6239': '力成',
        '8150': '南茂', '6147': '頎邦', '3264': '欣銓', '2369': '菱生',
        # 2025-05 補充
        '2329': '華泰',   # 傳統 OSAT，Wire Bond / Flip Chip 封裝
        '6271': '同欣電', # SiP 先進封裝、相機模組整合
        # 2481 強茂已移除（2026-07）：功率元件 IDM 非封測代工，產業動能與 OSAT 不同步
    },
    '光學': {
        '3008': '大立光', '3406': '玉晶光',
    },
    'IC設計': {
        '2454': '聯發科', '3034': '聯詠', '4966': '譜瑞-KY',
        '4919': '新唐', '2388': '威盛', '2379': '瑞昱',
        '6415': '矽力-KY', '5269': '祥碩', '2458': '義隆', '3014': '聯陽',
    },
    '車用電子': {
        '3552': '同致', '1533': '車王電', '2497': '怡利電',
    },
    '綠能環保': {
        '5292': '華懋',
    },
    'CoPoS封裝': {
        '6789': '采鈺', '3535': '晶彩科', '3680': '家登',
        '6664': '群翊', '2467': '志聖', '7734': '印能科技',
        '5443': '均豪', '6640': '均華', '6187': '萬潤',
        '3131': '弘塑', '3583': '辛耘',
        '3711': '日月光投控', '2449': '京元電子', '6239': '力成',
    },
    'ABF載板': {
        '3037': '欣興',
        '8046': '南電',
        '3189': '景碩',
    },
    '銅箔/CCL': {
        '8358': '金居', '2383': '台光電', '6213': '聯茂',
        '2368': '金像電',
        '6274': '台燿',  # CCL 廠（原小摩名單）
        '6672': '騰輝電子-KY',  # CCL 廠（2026-10 補入）
        '1303': '南亞',  # 電子材料（CCL／玻纖布／銅箔）為事業之一，股價亦受石化景氣牽動（2026-10 補入）
    },
    # PCB 硬板/軟板製造（2026-07 解散小摩AI供應鏈後新設，臻鼎自 ABF載板移入：
    # 產銷以 FPC 軟板為主，ABF 載板僅其中一項）
    'PCB': {
        '4958': '臻鼎-KY', '6269': '台郡', '2313': '華通',
        '2367': '燿華', '5469': '瀚宇博', '3044': '健鼎',
        '3715': '定穎投控',
    },
    'AI ASIC/IP': {
        '2330': '台積電', '3443': '創意', '3661': '世芯-KY',
        '3529': '力旺', '6643': 'M31',
    },
    'AI 散熱': {
        '3017': '奇鋐', '3324': '雙鴻', '3653': '健策',
        '8210': '勤誠', '8996': '高力',
        '2421': '建準',  # 散熱風扇（原小摩名單）
    },
    'AI 電源': {
        '2308': '台達電', '2301': '光寶科', '6412': '群電',
    },
    '被動元件': {
        '2327': '國巨', '2492': '華新科',
        '2478': '大毅',  # 電阻（原小摩名單）
    },
    # 2026-07 新設：解散「小摩AI供應鏈」主題族群後，獨有個股依產業歸類
    '測試設備': {
        '2360': '致茂', '7769': '鴻勁',
    },
    '顯示': {
        '8069': '元太', '6176': '瑞儀',
    },
    # 「小摩AI供應鏈」已解散（2026-07）：主題與產業族群重疊 11 檔造成重複計算，
    # 獨有個股已分流至 PCB／銅箔CCL／被動元件／AI散熱／AI伺服器／測試設備／顯示
}


def _atr_stop_loss(highs, lows, closes, period=14, multiplier=2.0):
    """以 ATR(14) ×2 計算動態停損價（Wilder 平均）。

    Returns:
        (atr_value, stop_price) 或 (None, None) 資料不足時
    """
    if len(closes) < period + 1:
        return None, None
    trs = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    # Wilder smoothing: 第一個 ATR = SMA of first `period` TRs
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return round(atr, 2), round(closes[-1] - multiplier * atr, 1)


def _get_history(sid):
    """抓取/更新 K 棒歷史（委派 datafeed.get_history，帶入 DATA_DAYS）。"""
    return datafeed.get_history(sid, DATA_DAYS)


def fetch_price_stats(sid, hist=None):
    """取近期價格資料，回傳 ret_20d + 估值目標價 + ATR 停損

    短期：布林上軌（技術壓力位）
    中期：P/E 均值回歸（相對估值；PE 不可用時改用 P/B）
    長期：40% P/E + 40% PEG + 20% 技術 加權合成（依指南結論）
    停損：ATR(14) × 2 動態停損
    """
    try:
        from twstock import Stock
        import statistics
        from datetime import date
        if hist is not None:
            s = hist
        else:
            s = Stock(sid)
            st = datetime.now() - timedelta(days=120)
            s.fetch_from(st.year, st.month)
        p = list(s.price)
        if len(p) < 21:
            return None, None, None, None, None, None
        price = p[-1]
        ret_20d = (p[-1] - p[-21]) / p[-21]
        # ATR 停損（需要 high/low 資料）
        try:
            highs = list(s.high)
            lows = list(s.low)
            atr_val, stop_price = _atr_stop_loss(highs, lows, p)
        except Exception:
            atr_val, stop_price = None, None

        # 短期：布林上軌（技術壓力位）
        p20 = p[-20:]
        ma20 = sum(p20) / 20
        sigma = statistics.stdev(p20)
        t_short = round(ma20 + 2 * sigma, 1)

        # 中期 + 長期：基本面估值（P/E + PEG），FinMind 免費 api
        try:
            import pandas as _pd
            one_yr_ago = (date.today() - timedelta(days=365)).strftime("%Y-%m-%d")
            per_df = _finmind_fetch('taiwan_stock_per_pbr', stock_id=sid, start_date=one_yr_ago)

            if per_df.empty:
                raise ValueError("no per data")
            valid_pe = per_df[per_df["PER"] > 0]["PER"]
            valid_pb = per_df[per_df["PBR"] > 0]["PBR"]
            cur_pe = float(per_df.iloc[-1]["PER"])
            cur_pb = float(per_df.iloc[-1]["PBR"])
            med_pe = float(valid_pe.median()) if not valid_pe.empty else 0
            med_pb = float(valid_pb.median()) if not valid_pb.empty else 0

            # 中期：P/E 均值回歸（上下限 ±50%）
            if cur_pe > 0 and med_pe > 0:
                t_mid = round(price * max(0.85, min(med_pe / cur_pe, 1.5)), 1)
            elif cur_pb > 0 and med_pb > 0:
                t_mid = round(price * max(0.85, min(med_pb / cur_pb, 1.5)), 1)
            else:
                hi60 = max(p[-60:]) if len(p) >= 60 else max(p)
                t_mid = round(hi60 * 1.03, 1)

            # 長期：40% P/E + 40% PEG + 20% 技術
            pe_target = price * max(0.85, min(med_pe / cur_pe, 1.5)) if cur_pe > 0 and med_pe > 0 else price * 1.10
            peg_g = min(cur_pe, 30) / 100 if cur_pe > 0 else 0.10  # PEG=1 隱含成長率
            peg_target = price * (1 + peg_g)
            t_long = round(0.4 * pe_target + 0.4 * peg_target + 0.2 * t_short, 1)

        except Exception:
            # Fallback：純技術
            hi60 = max(p[-60:]) if len(p) >= 60 else max(p)
            t_mid = round(hi60 * 1.03, 1)
            daily_rets = [(p[i] - p[i-1]) / p[i-1] for i in range(1, len(p))]
            vol = statistics.stdev(daily_rets[-20:]) if len(daily_rets) >= 20 else 0.02
            t_long = round(price * (1 + vol * 15), 1)

        return ret_20d, t_short, t_mid, t_long, atr_val, stop_price
    except Exception:
        return None, None, None, None, None, None


def fetch_20d_return(sid):
    """向後相容的薄包裝"""
    ret, *_ = fetch_price_stats(sid)
    return ret


def fetch_market_overview():
    """抓取大盤數據（FinMind：加權指數 TAIEX + 櫃買指數 TPEx）"""
    overview = {}
    start = (datetime.now() - timedelta(days=15)).strftime('%Y-%m-%d')
    for sid, key in [('TAIEX', '加權指數'), ('TPEx', '櫃買指數')]:
        chg_key = '漲跌幅' if key == '加權指數' else '櫃買漲跌幅'
        try:
            df = _finmind_fetch('taiwan_stock_daily', stock_id=sid, start_date=start)
            if df is not None and len(df) >= 1:
                cur = float(df.iloc[-1]['close'])
                prev = float(df.iloc[-2]['close']) if len(df) >= 2 else cur
                overview[key] = cur
                overview[chg_key] = (cur - prev) / prev * 100 if prev else None
                if sid == 'TAIEX':
                    overview['資料日期'] = str(df.iloc[-1]['date'])[:10]
            else:
                overview[key] = None
                overview[chg_key] = None
        except Exception:
            overview[key] = None
            overview[chg_key] = None
    return overview


def fetch_taiex_ma60():
    """抓 TAIEX 近 ~130 日，回傳 (收盤, MA60, 是否站上 MA60)。

    進場閘門用。資料不足時預設多頭（與回測 build_features 一致），避免單次
    資料異常就把當日所有閘門 BUY 全擋掉。
    """
    start = (datetime.now() - timedelta(days=130)).strftime('%Y-%m-%d')
    try:
        df = _finmind_fetch('taiwan_stock_daily', stock_id='TAIEX', start_date=start)
        if df is None or len(df) < 60:
            return None, None, True
        closes = [float(x) for x in df['close'].tolist()]
        cur  = closes[-1]
        ma60 = sum(closes[-60:]) / 60
        return round(cur, 2), round(ma60, 2), bool(cur > ma60)
    except Exception:
        return None, None, True


# 新聞抓取健檢：整場掃描累計，結束時印出。
# 新聞曾整批靜默歸零（下游多代理分析的基本面因此空轉一個月無人察覺），
# 故區分「API 掛了」與「API 正常但標題過濾後沒東西」兩種空手而歸。
# _scan_one 在 ThreadPoolExecutor 中並行，dict 的 += 非原子操作，需上鎖
import threading as _threading
_NEWS_LOCK = _threading.Lock()
NEWS_STATS = {
    'attempted': 0,      # 呼叫次數
    'with_news': 0,      # 至少抓到 1 則
    'api_items': 0,      # API 實際回傳的原始則數（未過濾）
    'api_failed': 0,     # 兩個端點都拋錯
    'filtered_out': 0,   # API 有回東西，但時效／標題比對後全數濾掉
}


_NEWS_ERR_SEEN = set()


def _news_err(stock_id, endpoint, exc):
    """同類錯誤只印第一次，避免 100+ 檔洗版，但不再讓失敗完全無聲。"""
    key = (endpoint, type(exc).__name__, str(exc)[:80])
    with _NEWS_LOCK:
        if key in _NEWS_ERR_SEEN:
            return
        _NEWS_ERR_SEEN.add(key)
    print(f"  ⚠ 新聞 API（{endpoint}）失敗，首見於 {stock_id}：{type(exc).__name__}: {exc}")


def news_health_line():
    """回傳一行新聞抓取健檢摘要（供掃描結束時輸出）。"""
    s = NEWS_STATS
    n = s['attempted']
    if not n:
        return "📰 新聞：本次未抓取"
    line = (f"📰 新聞抓取：{s['with_news']}/{n} 檔有新聞"
            f"｜API 原始回傳 {s['api_items']} 則"
            f"｜API 失敗 {s['api_failed']} 檔"
            f"｜過濾後歸零 {s['filtered_out']} 檔")
    if s['with_news'] == 0:
        line += ("\n   ⚠ 全數為空。"
                 + ("API 兩個端點皆失敗，疑似端點變更或網路封鎖。"
                    if s['api_failed'] >= n
                    else "API 有回應但全被時效/標題比對濾掉，檢查 days 與標題比對條件。")
                 + " 影響：agents 多代理分析的個股新聞面板與新聞情緒微調。")
    return line


# 新聞時間一律以台灣時間處理：CI runner 是 UTC，fromtimestamp() 不帶時區會晚 8 小時
_TPE = timezone(timedelta(hours=8))


def _title_mentions(title, stock_id, stock_name, all_names):
    """標題是否提到目標個股：代號，或名稱前 2 字。

    前 2 字與其他追蹤股撞名時（南亞／南亞科）改比全名，並先把以該字串開頭的
    其他較長名稱從標題移除，避免「南亞科」的新聞算到「南亞」頭上。
    """
    if stock_id in title:
        return True
    short = stock_name[:2] if len(stock_name) >= 2 else stock_name
    others = [n for n in all_names if n != stock_name]
    key = stock_name if any(n.startswith(short) for n in others) else short
    for n in others:
        if len(n) > len(key) and n.startswith(key):
            title = title.replace(n, '')
    return key in title


def broker_health_line(all_results):
    """分點抓取健檢：成功檔數與首見錯誤。分點曾整批失效三個多月無人察覺。"""
    tried = ok = 0
    first_err = None
    seen = set()
    for results in all_results.values():
        for r in results:
            br = r.get('broker')
            if br is None or r.get('id') in seen:
                continue
            seen.add(r.get('id'))
            tried += 1
            if br.get('source'):
                ok += 1
            elif first_err is None:
                first_err = br.get('error')
    if not tried:
        return '🏦 分點：本次未抓取'
    line = f'🏦 分點抓取：{ok}/{tried} 檔成功'
    if ok == 0:
        line += f'\n   ⚠ 全數失敗（{first_err}）。影響：主力分數與籌碼分層一律為中性'
    return line


def fetch_news(stock_id, stock_name, days=3):
    """抓取個股最新新聞（鉅亨網 API，免費無需 token）"""
    import urllib.request, json as _json
    cutoff = datetime.now(_TPE) - timedelta(days=days)
    all_names = {n for stocks in SECTORS.values() for n in stocks.values()}
    with _NEWS_LOCK:
        NEWS_STATS['attempted'] += 1
    raw_seen = 0
    api_ok = False

    def _parse_items(items):
        result = []
        for it in items:
            pub_dt = datetime.fromtimestamp(it.get('publishAt', 0), _TPE)
            if pub_dt < cutoff:
                continue
            title = it.get('title', '')
            if not _title_mentions(title, stock_id, stock_name, all_names):
                continue
            result.append({
                'date': pub_dt.strftime('%Y-%m-%d'),
                'datetime': pub_dt.strftime('%Y-%m-%d %H:%M'),
                'title': title,
                'source': it.get('media', {}).get('name', '鉅亨網'),
                'url': (f"https://news.cnyes.com/news/id/{it.get('newsId')}"
                        if it.get('newsId') else ''),
            })
            if len(result) >= 3:
                break
        return result

    def _record(result):
        """收尾統計：把「API 掛了」與「抓到了但被濾光」分開記。"""
        with _NEWS_LOCK:
            NEWS_STATS['api_items'] += raw_seen
            if result:
                NEWS_STATS['with_news'] += 1
            elif not api_ok:
                NEWS_STATS['api_failed'] += 1
            elif raw_seen:
                NEWS_STATS['filtered_out'] += 1
        return result

    # 主要：個股新聞端點（鉅亨網個股頁 www.cnyes.com/twstock/<id>/news 自用）
    # 舊端點 newslist/category/tw_stock_id/<id> 於 2026-11 起回 404
    try:
        url = (f'https://api.cnyes.com/media/api/v1/newslist/TWS:{stock_id}:STOCK'
               f'/symbolNews?limit=10')
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = _json.loads(r.read())
        items = data.get('items', {}).get('data', [])
        api_ok = True
        raw_seen += len(items)
        result = _parse_items(items)
        if result:
            return _record(result)
    except Exception as e:
        _news_err(stock_id, 'symbolNews', e)

    # 備援：關鍵字搜尋
    try:
        import urllib.parse
        q = urllib.parse.quote(f'{stock_id} {stock_name}')
        # 舊端點 newslist/search 已 404；新端點忽略 limit，固定回 20 則
        url = f'https://api.cnyes.com/media/api/v1/search?q={q}&limit=10'
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = _json.loads(r.read())
        items = data.get('items', {}).get('data', [])
        api_ok = True
        raw_seen += len(items)
        return _record(_parse_items(items))
    except Exception as e:
        _news_err(stock_id, 'search', e)
        return _record([])


_CHIP_MAP = {
    'Foreign_Investor':    '外資',
    'Foreign_Dealer_Self': '外資',
    'Investment_Trust':    '投信',
    'Dealer_self':         '自營',
    'Dealer_Hedging':      '自營',
}


def fetch_chip_data(stock_id, days=5):
    """抓取三大法人買賣超（FinMind）：最新一日明細 + 近 N 日累計/連買天數。

    回傳欄位（單位：張，與 build_docs._chip_series 一致）：
      date/外資/投信/自營/合計 — 最新一日明細
      近5日/近5日外資/近5日投信 — N 日累計
      連買日/投信連買日 — 自最新一日起連續買超天數
    累計與連買欄位供籌碼分層顯示用，不影響訊號與進場閘門。
    """
    try:
        end = datetime.now().strftime('%Y-%m-%d')
        # 曆日回看要容得下長假：days+5 在春節（休市約 9 個曆日）後只剩 1~2 個交易日，
        # 「近5日」與連買日會少算。單次請求，多抓幾天不增加呼叫次數
        start = (datetime.now() - timedelta(days=days * 2 + 10)).strftime('%Y-%m-%d')
        df = _finmind_fetch('taiwan_stock_institutional_investors', stock_id=stock_id, start_date=start, end_date=end)
        if df.empty:
            return {}
        df = df.sort_values('date', ascending=False)

        # 每日各類別淨額（新→舊，取近 N 個交易日）
        daily = []
        for d in sorted(df['date'].unique(), reverse=True)[:days]:
            day_df = df[df['date'] == d]
            agg = {'外資': 0, '投信': 0, '自營': 0}
            for _, row in day_df.iterrows():
                zh = _CHIP_MAP.get(str(row.get('name', '')))
                if zh:
                    agg[zh] += int(row.get('buy', 0) - row.get('sell', 0))
            # FinMind 的 buy/sell 單位是股，除 1000 轉為張。先以股累加、最後換成張並向零截斷：逐列 // 1000 會把 -500 股算成 -1 張、+500 股算成 0，偏向賣超
            for k in ('外資', '投信', '自營'):
                agg[k] = int(agg[k] / 1000)
            agg['合計'] = agg['外資'] + agg['投信'] + agg['自營']
            daily.append(agg)

        def _streak(key):
            s = 0
            for d in daily:
                if d[key] <= 0:
                    break
                s += 1
            return s

        latest = daily[0]
        return {
            'date': str(df['date'].iloc[0]),
            '外資': latest['外資'], '投信': latest['投信'],
            '自營': latest['自營'], '合計': latest['合計'],
            '近5日':     sum(d['合計'] for d in daily),
            '近5日外資': sum(d['外資'] for d in daily),
            '近5日投信': sum(d['投信'] for d in daily),
            '連買日':     _streak('合計'),
            '投信連買日': _streak('投信'),
        }
    except Exception:
        return {}


def chip_concentration(net_lots, vol_shares):
    """5日籌碼集中度（%）＝法人近5日買賣超 ÷ 近5日總成交量。

    net_lots 為張（fetch_chip_data 的單位），vol_shares 為股（K 棒成交量），
    先把張換回股再除。成交量缺漏或為 0 時回 None。
    """
    if not vol_shares:
        return None
    return round(net_lots * 1000 / vol_shares * 100, 1)


def scan_sector(sector_name, stocks, cache=None):
    """掃描單一族群。

    cache：跨族群共用的 {sid: 結果}。同一檔列在多個族群（3711／2449／6239 同在封測與
    CoPoS封裝）時只抓一次，不重複消耗 FinMind 額度與分點請求。回傳淺拷貝，各族群互不影響。
    """
    # 分點爬蟲模組（延遲匯入避免循環依賴與測試時拖慢啟動）
    # 匯入失敗時照樣降級，但要印出來：曾因路徑問題靜默失效三個多月無人察覺
    try:
        from indicators.broker import fetch_broker_top15, main_force_score
    except Exception as e:
        print(f"  ⚠ 分點模組載入失敗，本次不抓分點：{e!r}")
        fetch_broker_top15 = None
        main_force_score = None
    try:
        from indicators.chip import chip_tier
    except Exception as e:
        print(f"  ⚠ 籌碼分層模組載入失敗，本次不分層：{e!r}")
        chip_tier = None

    def _scan_one(sid, name):
        """單檔完整抓取：twstock 抓一次共用，再補新聞/籌碼/分點。"""
        if cache is not None and sid in cache:
            return dict(cache[sid])
        r = _scan_one_uncached(sid, name)
        if cache is not None and 'error' not in r:
            cache[sid] = r
            return dict(r)
        return r

    def _scan_one_uncached(sid, name):
        try:
            # twstock 抓一次（涵蓋 26 個月），analyze_stock 與 fetch_price_stats 共用
            try:
                hist = _get_history(sid)
            except Exception:
                hist = None
            r = analyze_stock(sid, name, hist=hist)
            try:
                r['price_date'] = str(hist.date[-1])[:10] if hist is not None else None
            except Exception:
                r['price_date'] = None
            # 當日成交值（元）≈ 收盤 × 成交股數，供首頁熱力圖決定方塊面積
            try:
                r['trade_value'] = (round(float(hist.price[-1]) * float(hist.volume[-1]))
                                    if hist is not None and len(hist.volume) else None)
            except Exception:
                r['trade_value'] = None
            # 補算 MA10/MA60（analyze_stock 僅提供 MA5/MA20），供進場閘門與持倉出場追蹤
            try:
                _p = [x for x in list(hist.price) if x is not None] if hist is not None else []
                r['ma10'] = round(sum(_p[-10:]) / 10, 2) if len(_p) >= 10 else None
                r['ma60'] = round(sum(_p[-60:]) / 60, 2) if len(_p) >= 60 else None
            except Exception:
                r['ma10'] = r.get('ma10')
                r['ma60'] = None
            ret_20d, t_short, t_mid, t_long, atr_val, stop_price = fetch_price_stats(sid, hist=hist)
            r['ret_20d'] = ret_20d
            r['target_short'] = t_short
            r['target_mid']   = t_mid
            r['target_long']  = t_long
            r['atr14']        = atr_val
            r['stop_loss']    = stop_price   # ATR(14) × 2 動態停損價
            r['news'] = fetch_news(sid, name, days=3)
            r['chip'] = fetch_chip_data(sid, days=5)

            # 5日籌碼集中度 = 法人近5日買賣超 / 近5日總成交量。
            # 單位不同：chip 為「張」（fetch_chip_data 已 ÷1000），成交量為「股」，須先把
            # 法人換回股再除。2026-09-21 起漏換，集中度小 1000 倍、全部顯示 0.0。
            # 土洋同買 = 外資與投信近5日皆買超。兩者供籌碼分層顯示用。
            _c = r.get('chip') or {}
            if _c:
                try:
                    _v5 = [v for v in list(hist.volume)[-5:] if v] if hist is not None else []
                    _vol5 = sum(_v5) if len(_v5) == 5 else None
                except Exception:
                    _vol5 = None
                _c['集中度'] = chip_concentration(_c.get('近5日', 0), _vol5)
                _c['土洋同買'] = bool(_c.get('近5日外資', 0) > 0
                                    and _c.get('近5日投信', 0) > 0)

            # 分點資料：只對「值得關注」的個股抓取，避免過度頻繁請求
            #   條件：BUY 訊號 或 RSI 落於 50~75 趨勢中段 或 三大法人淨買 > 0
            chip_total = (r.get('chip') or {}).get('合計', 0)
            worth_chip = (
                r.get('signal') == 'BUY'
                or (50 <= (r.get('rsi') or 0) <= 75)
                or chip_total > 0
            )
            if worth_chip and fetch_broker_top15 is not None:
                br = fetch_broker_top15(sid, period='5')
                total_buyer_net = sum(b['net'] for b in br.get('top_buyers', [])) or 1
                total_seller_net = sum(abs(s['net']) for s in br.get('top_sellers', [])) or 1
                r['broker'] = {
                    'top_buyers': [
                        {'name': b['name'], 'lots': b['net'],
                         'pct': round(b['net'] / total_buyer_net * 100, 1)}
                        for b in br.get('top_buyers', [])[:5]
                    ],
                    'top_sellers': [
                        {'name': se['name'], 'lots': se['net'],
                         'pct': round(abs(se['net']) / total_seller_net * 100, 1)}
                        for se in br.get('top_sellers', [])[:5]
                    ],
                    'net_concentration': br.get('net_concentration', 0),
                    'source': br.get('source'),
                    'error': br.get('error'),
                }
                r['main_force'] = main_force_score(br)
            else:
                r['broker'] = None
                r['main_force'] = None

            # 籌碼分層（顯示用，不影響訊號與 passes_gate）：
            # 集中度 × 土洋同買 × 主力分數（門檻校準見 indicators/chip.py）
            r['chip_tier'] = chip_tier(
                (r.get('chip') or {}).get('集中度'),
                (r.get('chip') or {}).get('土洋同買', False),
                (r.get('main_force') or {}).get('score'),
            ) if chip_tier else None
            return r
        except Exception as e:
            return {'id': sid, 'name': name, 'error': str(e)}

    # 4 線程並發（網路 I/O 密集）：較直列快約 4～5 倍；
    # executor.map 保留輸入順序，TWSE/FinMind 偶發限流由各 fetch 自行降級。
    from concurrent.futures import ThreadPoolExecutor
    items = list(stocks.items())
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda it: _scan_one(*it), items))
    return results


def generate_sector_chart(all_results, out_dir):
    """族群相對強弱圖"""
    sector_data = []
    for sector, results in all_results.items():
        ok = [r for r in results if 'error' not in r and r.get('ret_20d') is not None]
        if ok:
            avg_ret = np.mean([r['ret_20d'] for r in ok]) * 100
            avg_rsi = np.mean([r['rsi'] for r in ok])
            avg_sharpe = np.mean([r['cv_sharpe'] for r in ok])
            sector_data.append({
                'sector': sector, 'ret_20d': avg_ret,
                'rsi': avg_rsi, 'sharpe': avg_sharpe, 'count': len(ok)
            })

    if not sector_data:
        return None

    df = pd.DataFrame(sector_data).sort_values('ret_20d', ascending=True)

    fig, axes = plt.subplots(1, 2, figsize=(14, 5))

    # 左：20 日報酬
    colors = ['#e74c3c' if x < 0 else '#27ae60' for x in df['ret_20d']]
    axes[0].barh(df['sector'], df['ret_20d'], color=colors)
    axes[0].set_xlabel('近 20 日平均報酬 (%)')
    axes[0].set_title('族群相對強弱')
    axes[0].axvline(0, color='black', linewidth=0.5)
    for i, v in enumerate(df['ret_20d']):
        axes[0].text(v, i, f' {v:+.1f}%', va='center',
                     ha='left' if v >= 0 else 'right')

    # 右：RSI 分布
    rsi_colors = ['#e74c3c' if r > 70 else '#f39c12' if r > 60 else '#27ae60' if 40 <= r <= 60 else '#3498db'
                  for r in df['rsi']]
    axes[1].barh(df['sector'], df['rsi'], color=rsi_colors)
    axes[1].set_xlabel('RSI (5)')
    axes[1].set_title('族群 RSI 熱度')
    axes[1].axvline(70, color='red', linestyle='--', linewidth=0.7, alpha=0.5)
    axes[1].axvline(30, color='green', linestyle='--', linewidth=0.7, alpha=0.5)
    axes[1].set_xlim(0, 100)

    plt.tight_layout()
    path = out_dir / '01_sector_strength.png'
    plt.savefig(path, dpi=100, bbox_inches='tight')
    plt.close()
    return str(path)


# ── 資料新鮮度檢查 ────────────────────────────────────────────────────────────
# FinMind 官方更新：日 K 17:30、個股法人買賣表 20:00。跑太早或遇休市（颱風假等臨時
# 休市不在證交所清單內），拿到的是前一交易日資料，卻會以今天日期產出報告：
#   20261023 與 20261022 收盤價 102/102 檔相同；20261104 有 77/105 檔籌碼停在 11-03。
# 這些報告是回測訊號來源，且存在後備援排程即跳過，錯誤會永久留下，故寧可中止。
FRESH_MIN_RATIO = 0.8
MIN_COVERAGE = 50       # 個股掃描成功率（%）低於此值即中止，不產出殘缺報告   # 至少 8 成個股的 K 棒與法人資料須為當日（容許個別停牌）


def check_freshness(today_iso, all_results):
    """檢查掃描結果是否為當日資料。

    Args:
        today_iso: 當日 YYYY-MM-DD
        all_results: {族群: [scan 結果]}；結果含 price_date 與 chip.date

    Returns:
        (ok, 說明文字)。同一檔跨族群只計一次。
    """
    seen, price_ok, chip_ok, chip_n = set(), 0, 0, 0
    for results in all_results.values():
        for r in results:
            if 'error' in r or r['id'] in seen:
                continue
            seen.add(r['id'])
            price_ok += r.get('price_date') == today_iso
            chip_date = (r.get('chip') or {}).get('date')
            if chip_date:
                chip_n += 1
                chip_ok += chip_date == today_iso
    n = len(seen)
    if not n:
        return False, '無任何成功掃描的個股'
    # 法人只計有資料者：抓取失敗（額度用盡等）回空值，與「資料落後」不同，照舊降級為無籌碼；
    # 日期落後才代表跑太早。全數抓取失敗時此項不判定，由 K 棒日期把關
    msg = (f'K 棒為當日 {price_ok}/{n} 檔、法人為當日 {chip_ok}/{chip_n} 檔'
           f'（{n - chip_n} 檔抓取失敗）')
    ok = price_ok >= n * FRESH_MIN_RATIO and chip_ok >= chip_n * FRESH_MIN_RATIO
    return ok, msg


def drop_stale_chips(today_iso, all_results):
    """法人資料日期早於當日的個股清空籌碼，不沿用前一日（回傳清空檔數）。

    fetch_chip_data 抓不到當日時會回前一日資料，若照用會把昨天的法人買賣超
    當成今天顯示、計入集中度與籌碼分層。
    """
    n = 0
    for results in all_results.values():
        for r in results:
            chip = r.get('chip') or {}
            if chip and chip.get('date') != today_iso:
                r['chip'] = {}
                if r.get('chip_tier') is not None:
                    r['chip_tier'] = 'neutral'   # 無籌碼資料時 chip_tier() 的回傳值
                n += 1
    return n


TWSE_INST_URL = 'https://www.twse.com.tw/rwd/zh/fund/BFI82U?response=json&dayDate={}&type=day'
# 證交所表上的列名 → 外資／投信／自營（相加須等於表上的「合計」）
_INST_ROWS = {'外資': ('外資及陸資(不含外資自營商)', '外資自營商'),
              '投信': ('投信',),
              '自營': ('自營商(自行買賣)', '自營商(避險)')}


def parse_market_institutional(payload, date):
    """解析證交所三大法人買賣金額統計表（BFI82U），買賣差額換算為億元。

    資料日期不是 date（YYYYMMDD）、格式不對、或三類相加對不上合計時回傳 {}，
    寧可不顯示也不顯示錯的數字。
    """
    if not payload or payload.get('stat') != 'OK' or payload.get('date') != date:
        return {}
    try:
        net = {row[0]: int(str(row[3]).replace(',', '')) for row in payload.get('data', [])}
        out = {k: sum(net[n] for n in names) for k, names in _INST_ROWS.items()}
        total = net['合計']
    except (KeyError, IndexError, ValueError):
        return {}
    if sum(out.values()) != total:
        return {}
    out = {k: round(v / 1e8, 2) for k, v in out.items()}
    return {'date': f'{date[:4]}-{date[4:6]}-{date[6:]}', **out, '合計': round(total / 1e8, 2)}


def fetch_market_institutional(date):
    """抓上市三大法人當日買賣超金額（億元）；失敗回傳 {}，不中斷掃描。"""
    import httpx
    from datafeed import retry
    try:
        payload = retry(lambda: httpx.get(TWSE_INST_URL.format(date), timeout=30)
                        .raise_for_status().json())
    except Exception as e:
        print(f"  ⚠ 三大法人金額抓取失敗：{e}")
        return {}
    return parse_market_institutional(payload, date)


def build_chip_summary(sectors, market_inst, date_iso, top=5):
    """當日籌碼摘要：上市法人金額＋追蹤股外資、投信各自的買賣超排行（張）。

    sectors 為 summary['sectors']。同一檔出現在多個族群只算一次；
    法人資料不是 date_iso 當日（含已被清空）的個股不列入。
    """
    rows = {}
    for sector, data in sectors.items():
        for st in data.get('stocks', []):
            chip = st.get('chip') or {}
            if st['id'] in rows or chip.get('date') != date_iso:
                continue
            rows[st['id']] = {'id': st['id'], 'name': st['name'], 'sector': sector,
                              '外資': chip.get('外資') or 0, '投信': chip.get('投信') or 0}
    tracked = {}
    for key in ('外資', '投信'):
        ranked = sorted(rows.values(), key=lambda r: r[key], reverse=True)
        fmt = lambda r: {'id': r['id'], 'name': r['name'], 'sector': r['sector'], 'lots': r[key]}
        tracked[key] = {
            'buy': [fmt(r) for r in ranked if r[key] > 0][:top],
            'sell': [fmt(r) for r in reversed(ranked) if r[key] < 0][:top],
            'n_buy': sum(r[key] > 0 for r in rows.values()),
            'n_sell': sum(r[key] < 0 for r in rows.values()),
        }
    return {'market': market_inst, 'n_tracked': len(rows), 'tracked': tracked}


def _abort_stale(msg):
    print(f"\n❌ 資料非當日，中止且不產出報告：{msg}")
    print("   跑太早（法人表 20:00 更新）或今日休市；確定要用現有資料產出請加 --allow-stale")
    sys.exit(1)


def run_daily_scan(allow_stale=False):
    now = datetime.now()
    today = now.strftime('%Y%m%d')
    today_iso = now.strftime('%Y-%m-%d')
    out_dir = Path(f'daily_reports/{today}')

    print(f"\n{'='*78}")
    print(f"  每日掃描 | {datetime.now():%Y-%m-%d %H:%M}")
    print(f"  輸出目錄：{out_dir}")
    print(f"{'='*78}\n")

    # 1. 大盤
    print("📊 抓取大盤數據...")
    market = fetch_market_overview()
    # 先以加權指數判斷，休市日不必掃完 100 檔才發現（省 FinMind 額度）
    mkt_date = market.get('資料日期')
    if mkt_date and mkt_date != today_iso and not allow_stale:
        _abort_stale(f'加權指數最新 K 棒為 {mkt_date}')

    # 2. 掃描各族群
    all_results = {}
    scan_cache = {}
    for sector_name, stocks in SECTORS.items():
        print(f"\n🏭 掃描族群：{sector_name}（{len(stocks)} 檔）...")
        all_results[sector_name] = scan_sector(sector_name, stocks, cache=scan_cache)

    fresh, fresh_msg = check_freshness(today_iso, all_results)
    print(f"\n🕒 資料新鮮度：{fresh_msg}")
    if not fresh and not allow_stale:
        _abort_stale(fresh_msg)
    if not allow_stale:
        dropped = drop_stale_chips(today_iso, all_results)
        if dropped:
            print(f"  ⚠ {dropped} 檔法人資料非當日，已清空不沿用")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 3. 產生圖表
    print("\n📈 產生圖表...")
    chart_path = generate_sector_chart(all_results, out_dir)

    # 4. 整合摘要
    summary = build_summary(today, market, all_results, chart_path)
    if summary['scan_coverage'] < MIN_COVERAGE:
        # 大量失敗（額度耗盡、API 異常）時不產出：殘缺報告一旦 commit，備援排程就會跳過
        print(f"\n❌ 掃描涵蓋率僅 {summary['scan_coverage']}%（< {MIN_COVERAGE}%），中止且不產出報告")
        sys.exit(1)
    summary['chip_summary'] = build_chip_summary(
        summary['sectors'], fetch_market_institutional(today), today_iso)

    # 4.5 持倉追蹤 + 進場閘門（HYBRID 出場）
    try:
        from position_tracker import passes_gate, update_positions
        taiex_close, taiex_ma60, taiex_bull = fetch_taiex_ma60()
        strong_set = set(summary.get('strong_sectors', []))
        scan_lookup, gate_buys = {}, []
        for sector, data in summary['sectors'].items():
            # 族群強勢閘門：REQUIRE_STRONG_SECTOR=False 時不過濾
            sector_strong = (not REQUIRE_STRONG_SECTOR) or (sector in strong_set)
            for st in data['stocks']:
                scan_lookup[st['id']] = {
                    'price': st.get('price'), 'ma5': st.get('ma5'),
                    'ma10': st.get('ma10'), 'ma20': st.get('ma20'),
                    'ma60': st.get('ma60'),
                }
                if passes_gate(st, taiex_bull, sector_strong=sector_strong,
                               max_bias_ma10=MAX_BIAS_MA10):
                    gate_buys.append({'id': st['id'], 'name': st['name'],
                                      'price': st.get('price'), 'sector': sector,
                                      'sharpe': st.get('cv_sharpe')})
        track = update_positions(today, scan_lookup, taiex_bull, gate_buys)
        summary['positions'] = {
            'taiex_bull': taiex_bull, 'taiex_close': taiex_close, 'taiex_ma60': taiex_ma60,
            'gate_buys':   gate_buys,
            'new_entries': track['new_entries'],
            'new_exits':   track['new_exits'],
            'holding':     track['holding'],
            'track_record': track['track_record'],
        }
        print(f"  🎯 持倉追蹤｜大盤{'多頭' if taiex_bull else '空頭'}"
              f"｜閘門BUY {len(gate_buys)}｜新進場 {len(track['new_entries'])}"
              f"｜出場 {len(track['new_exits'])}｜持有 {len(track['holding'])}")
        for ex in track['new_exits']:
            print(f"     ⮕ 出場 {ex['id']} {ex['name']} {ex['return_pct']:+.1f}% ({ex['exit_reason']})")
    except Exception as e:
        print(f"  ⚠ 持倉追蹤失敗：{e}")

    # 5. 輸出 JSON + Markdown
    json_path = out_dir / 'summary.json'
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(_json_safe(summary), f, ensure_ascii=False, indent=2, default=str)

    md_path = out_dir / 'summary.md'
    with open(md_path, 'w', encoding='utf-8') as f:
        f.write(summary_to_markdown(summary))

    coverage = summary.get('scan_coverage', 100)
    failed = summary.get('failed_sectors', [])
    partial = summary.get('partial_sectors', {})
    if failed:
        print(f"\n⚠ 掃描不完整（{coverage}%）：{len(failed)} 族群完全失敗：{', '.join(failed)}")
    if partial:
        items = ', '.join(f"{k}({v}檔)" for k, v in partial.items())
        print(f"⚠ 部分失敗族群：{items}")
    print(f"\n{news_health_line()}")
    print(broker_health_line(all_results))
    print(f"\n✅ 完成（掃描涵蓋率 {coverage}%）")
    print(f"   JSON：{json_path}")
    print(f"   MD：  {md_path}")
    print(f"   圖表：{chart_path}")

    # Notion 上傳
    try:
        from notion_upload import upload_daily_report as notion_upload
        page_id = notion_upload(summary)
        print(f"   Notion：{page_id}")
    except Exception as e:
        print(f"   Notion 上傳失敗：{e}")

    # 寫入 GitHub Pages 靜態資料（含歷史每日 JSON）
    try:
        from build_docs import build_all as _build_docs
        _build_docs()
        print('  docs/ 歷史資料已更新')
    except Exception as e:
        docs_dir = Path(__file__).parent.parent / 'docs'
        docs_dir.mkdir(exist_ok=True)
        with open(docs_dir / 'daily.json', 'w', encoding='utf-8') as f:
            json.dump(_json_safe(build_daily_payload(summary)), f,
                      ensure_ascii=False, indent=2, default=str)
        print(f'  docs/daily.json 已更新（build_docs 失敗：{e}）')

    print(f"\n{'='*78}\n")
    return summary


def _nan_to_none(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _json_safe(obj):
    """遞迴把 NaN／inf 換成 None。

    掃描結果經 pandas DataFrame 後缺值變 NaN（atr14、stop_loss、目標價等），
    json.dump 會寫出非標準 JSON 的 NaN，瀏覽器的 JSON.parse 會整份讀取失敗。
    """
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def build_daily_payload(summary):
    sectors = []
    chips = []
    stocks = []
    main_force = []   # 獨立陣列，給「主力觀察」分頁使用
    for sector, data in summary.get('sectors', {}).items():
        sectors.append({
            'sector': sector,
            'ret20': _nan_to_none(data.get('avg_ret_20d', '')),
            'rsi': _nan_to_none(data.get('avg_rsi', '')),
            'buy': data.get('buy_count', 0),
            'hot': data.get('hot_count', 0),
        })
        for st in data.get('stocks', []):
            chip = st.get('chip', {})
            stocks.append({
                'date': summary['date'],
                'sector': sector,
                'id': st['id'],
                'name': st['name'],
                'price': _nan_to_none(st.get('price', '')),
                'rsi': _nan_to_none(st.get('rsi', '')),
                'rsi10': _nan_to_none(st.get('rsi10', '')),
                'ret20': _nan_to_none(st.get('ret_20d', '')),
                'signal': st.get('signal', ''),
                'sharpe': _nan_to_none(st.get('cv_sharpe', '')),
                'foreign': chip.get('外資', ''),
                'trust': chip.get('投信', ''),
                'dealer': chip.get('自營', ''),
                'chipTotal': chip.get('合計', ''),
                'chip5d': chip.get('近5日'),
                'chipDays': chip.get('連買日'),
                'chipConc': chip.get('集中度'),
                'chipDualBuy': chip.get('土洋同買'),
                'trustDays': chip.get('投信連買日'),
                'chipTier': st.get('chip_tier'),
                'news': ' / '.join(n['title'] for n in st.get('news', [])[:2]),
            })
            # 主力觀察資料（含 ATR 停損、分點、主力分）— 獨立給新分頁用
            mf = st.get('main_force') or {}
            br = st.get('broker') or {}
            if (
                st.get('atr14') is not None
                or st.get('stop_loss') is not None
                or mf.get('score') is not None
                or br.get('source')
            ):
                main_force.append({
                    'id': st['id'],
                    'name': st['name'],
                    'sector': sector,
                    'price': _nan_to_none(st.get('price', '')),
                    'signal': st.get('signal', ''),
                    'atr14': st.get('atr14'),
                    'stopLoss': st.get('stop_loss'),
                    'mainForceScore': mf.get('score'),
                    'mainForceLabel': mf.get('label'),
                    'top1Broker': mf.get('top1_broker'),
                    'top1Lots': mf.get('top1_lots'),
                    'top5BuyLots': mf.get('top5_buy_lots'),
                    'concentration': mf.get('concentration'),
                    'brokerNet': br.get('net_concentration'),
                    'topBuyers': br.get('top_buyers') or [],
                    'topSellers': br.get('top_sellers') or [],
                    'brokerSource': br.get('source'),
                    'brokerError': br.get('error'),
                })
            if chip.get('合計', 0):
                chips.append({
                    'id': st['id'], 'name': st['name'], 'sector': sector,
                    'total': chip.get('合計', 0),
                    'foreign': chip.get('外資', 0),
                    'trust': chip.get('投信', 0),
                    'dealer': chip.get('自營', 0),
                })
    mkt = summary.get('market', {})
    # 主力觀察依分數排序（高→低），分數 None 排最後
    main_force_sorted = sorted(
        main_force,
        key=lambda x: (x.get('mainForceScore') is None, -(x.get('mainForceScore') or 0)),
    )
    return {
        'meta': {
            '掃描日期': summary.get('date', ''),
            '加權指數': mkt.get('加權指數', ''),
            '漲跌幅%': mkt.get('漲跌幅', ''),
            '強勢族群': ', '.join(summary.get('strong_sectors', [])),
            '弱勢族群': ', '.join(summary.get('weak_sectors', [])),
        },
        'sectors': sectors,
        'chips': sorted(chips, key=lambda x: x['total'], reverse=True),
        'stocks': stocks,
        'mainForce': main_force_sorted,
        'positions': _build_positions_payload(summary.get('positions')),
        'chipSummary': summary.get('chip_summary'),   # 舊報告沒有此欄位→None
    }


def _build_positions_payload(pos):
    """將 summary['positions'] 轉成前端用的精簡結構（HYBRID 策略區塊）。"""
    if not pos:
        return None
    return {
        'taiexBull':  pos.get('taiex_bull'),
        'taiexClose': pos.get('taiex_close'),
        'taiexMa60':  pos.get('taiex_ma60'),
        'trackRecord': pos.get('track_record'),
        'gateBuys': [
            {'id': g['id'], 'name': g.get('name', ''),
             'sector': g.get('sector', ''), 'price': _nan_to_none(g.get('price'))}
            for g in pos.get('gate_buys', [])
        ],
        'newExits': [
            {'id': e['id'], 'name': e.get('name', ''),
             'returnPct': e.get('return_pct'), 'reason': e.get('exit_reason'),
             'holdingDays': e.get('holding_days')}
            for e in pos.get('new_exits', [])
        ],
        'holding': [
            {'id': h['id'], 'name': h.get('name', ''),
             'entryPrice': _nan_to_none(h.get('entry_price')),
             'phase': h.get('phase')}
            for h in pos.get('holding', [])
        ],
    }


def build_summary(date, market, all_results, chart_path):
    sectors_summary = {}
    all_strong = []  # 強勢股
    all_weak = []    # 弱勢股
    all_qualified = []  # 雙條件達標（含乖離率閘門；族群強勢閘門依 REQUIRE_STRONG_SECTOR，目前行動清單使用）
    _qualified_seen = set()  # 去重：同一個股只列一次
    all_dual_filter = []  # 雙篩選命中（僅 BUY+cv_sharpe+cv_win_rate+cv_max_dd，未套乖離率/族群閘門）
    _dual_filter_seen = set()
    all_alerts = []  # 風險警示
    failed_sectors = []   # 全部個股 API 失敗，整族群被跳過
    partial_sectors = {}  # 部分個股失敗 {sector: 失敗數}

    for sector, results in all_results.items():
        ok = [r for r in results if 'error' not in r]
        err_count = len(results) - len(ok)
        if not ok:
            failed_sectors.append(sector)
            continue
        if err_count > 0:
            partial_sectors[sector] = err_count
        df = pd.DataFrame(ok)

        avg_ret = df['ret_20d'].dropna().mean() * 100 if len(df['ret_20d'].dropna()) > 0 else 0
        avg_rsi = df['rsi'].mean()
        avg_sharpe = df['cv_sharpe'].mean()

        # 當日漲跌（從 analyze_stock 若有提供）
        buy_signals = df[df['signal'] == 'BUY']
        qualified = df[(df['cv_sharpe'] >= 0.3) & (df['cv_win_rate'] >= 0.4)]

        # 過熱個股
        hot = df[df['rsi'] > 70]

        sectors_summary[sector] = {
            'avg_ret_20d': round(avg_ret, 2),
            'avg_rsi': round(avg_rsi, 1),
            'avg_sharpe': round(avg_sharpe, 2),
            'stocks': [
                {
                    'id': r['id'], 'name': r['name'], 'price': r['price'],
                    'rsi': round(r['rsi'], 1),
                    # 經 DataFrame 後缺值為 NaN；0 是有效值，不可用真假值判斷
                    'rsi10': (round(r['rsi10'], 1)
                              if _nan_to_none(r.get('rsi10')) is not None else None),
                    'ret_20d': (round(r['ret_20d'] * 100, 1)
                                if _nan_to_none(r.get('ret_20d')) is not None else None),
                    'signal': r['signal'],
                    'ma5':  r.get('ma5'),
                    'ma10': r.get('ma10'),
                    'ma20': r.get('ma20'),
                    'ma60': r.get('ma60'),
                    'cv_sharpe': round(r['cv_sharpe'], 2),
                    'cv_win_rate': round(r['cv_win_rate'], 2),
                    'news': r.get('news', []),
                    'chip': r.get('chip', {}),
                    'chip_tier': r.get('chip_tier'),
                    'target_short': r.get('target_short'),
                    'target_mid':   r.get('target_mid'),
                    'target_long':  r.get('target_long'),
                    'atr14':        r.get('atr14'),
                    'stop_loss':    r.get('stop_loss'),
                    'broker':       r.get('broker'),
                    'main_force':   r.get('main_force'),
                    'trade_value':  _nan_to_none(r.get('trade_value')),
                }
                for _, r in df.iterrows()
            ],
            'hot_count': len(hot),
            'buy_count': len(buy_signals),
            'qualified_count': len(qualified),
        }

        # 整體強弱判定
        if avg_ret > 3:
            all_strong.append(sector)
        elif avg_ret < -3:
            all_weak.append(sector)

        # 推薦名單
        # 乖離率閘門：(price - MA10) / MA10；ma10 缺值→NaN→比較為 False，保守剔除。
        _ma10 = pd.to_numeric(df['ma10'], errors='coerce')
        _bias_ma10 = (pd.to_numeric(df['price'], errors='coerce') - _ma10) / _ma10 * 100
        final = df[(df['signal'] == 'BUY') & (df['cv_sharpe'] >= 0.3) &
                   (df['cv_win_rate'] >= 0.4) & (df['cv_max_dd'] <= 0.2) &
                   (_bias_ma10 <= MAX_BIAS_MA10)]
        # 族群非強勢時，整族群不納入推薦（regime 閘門）
        sector_strong = bool(avg_ret > 3)
        if REQUIRE_STRONG_SECTOR and not sector_strong:
            final = final.iloc[0:0]
        for _, r in final.iterrows():
            if r['id'] in _qualified_seen:
                continue
            _qualified_seen.add(r['id'])
            all_qualified.append({
                'sector': sector, 'id': r['id'], 'name': r['name'],
                'price': r['price'], 'rsi': round(r['rsi'], 1),
                'cv_sharpe': round(r['cv_sharpe'], 2),
                'bias_ma10': round(float(_bias_ma10.loc[r.name]), 1),
                'sector_strong': sector_strong,   # 標籤用（閘門關閉時不擋）
            })

        # 雙篩選命中（舊邏輯：BUY + cv_sharpe/cv_win_rate/cv_max_dd，不含乖離率與族群強勢閘門）
        # 用來讓前端分層顯示「加乖離率篩選前 vs 後」剩下哪些
        dual_hit = df[(df['signal'] == 'BUY') & (df['cv_sharpe'] >= 0.3) &
                      (df['cv_win_rate'] >= 0.4) & (df['cv_max_dd'] <= 0.2)]
        for _, r in dual_hit.iterrows():
            if r['id'] in _dual_filter_seen:
                continue
            _dual_filter_seen.add(r['id'])
            bias_v = round(float(_bias_ma10.loc[r.name]), 1)
            # 以未四捨五入值判斷，與上方 final 一致（2.04% 顯示為 2.0 但實際未過閘門）
            passes_bias = bool(_bias_ma10.loc[r.name] <= MAX_BIAS_MA10)
            all_dual_filter.append({
                'sector': sector, 'id': r['id'], 'name': r['name'],
                'price': r['price'], 'rsi': round(r['rsi'], 1),
                'cv_sharpe': round(r['cv_sharpe'], 2),
                'bias_ma10': bias_v,
                'sector_strong': sector_strong,
                'passes_bias': passes_bias,
                'passes_all': passes_bias and (sector_strong if REQUIRE_STRONG_SECTOR else True),
            })

        # 風險警示
        for _, r in hot.iterrows():
            all_alerts.append({
                'sector': sector, 'id': r['id'], 'name': r['name'],
                'type': 'RSI過熱', 'detail': f"RSI={r['rsi']:.1f}"
            })

    # 以個股計（跨族群重複者只計一次）。原本以族群計，一族群只要成功一檔就算數，
    # 個股大量失敗時仍顯示 100%
    stock_ok = {}
    for results in all_results.values():
        for r in results:
            stock_ok[r['id']] = stock_ok.get(r['id'], False) or 'error' not in r
    scan_coverage = (round(sum(stock_ok.values()) / len(stock_ok) * 100)
                     if stock_ok else 0)

    return {
        'date': date,
        'timestamp': datetime.now().isoformat(),
        'market': market,
        'sectors': sectors_summary,
        'strong_sectors': all_strong,
        'weak_sectors': all_weak,
        'qualified': all_qualified,
        'dual_filter': all_dual_filter,
        'alerts': all_alerts,
        'chart_path': chart_path,
        'failed_sectors': failed_sectors,
        'partial_sectors': partial_sectors,
        'scan_coverage': scan_coverage,
    }


def chip_summary_markdown(cs):
    """「當日籌碼」段落；舊報告沒有 chip_summary 時回傳空串列。"""
    if not cs:
        return []
    md = ["\n## 當日籌碼\n"]
    m = cs.get('market') or {}
    if m:
        md.append(f"- 上市三大法人（億元）：外資 {m['外資']:+.2f}｜投信 {m['投信']:+.2f}"
                  f"｜自營 {m['自營']:+.2f}｜合計 {m['合計']:+.2f}\n")
    else:
        md.append("- 上市三大法人金額：證交所資料未取得\n")
    lots = lambda rs: '、'.join(f"{r['name']} {r['lots']:+,}" for r in rs) or '無'
    for key, t in (cs.get('tracked') or {}).items():
        md.append(f"- 追蹤 {cs.get('n_tracked', 0)} 檔中{key}買超 {t['n_buy']} 檔、賣超 {t['n_sell']} 檔\n")
        md.append(f"  - {key}買超前 {len(t['buy'])}（張）：{lots(t['buy'])}\n")
        md.append(f"  - {key}賣超前 {len(t['sell'])}（張）：{lots(t['sell'])}\n")
    return md


def summary_to_markdown(s):
    md = [f"# 每日掃描 {s['date']}\n"]
    md.append(f"**時間**：{s['timestamp']}\n")

    if s['market'].get('加權指數'):
        md.append(f"\n## 大盤\n")
        md.append(f"- 加權指數：{s['market']['加權指數']:.2f}  "
                  f"({s['market']['漲跌幅']:+.2f}%)\n")

    md.extend(chip_summary_markdown(s.get('chip_summary')))

    coverage = s.get('scan_coverage', 100)
    failed = s.get('failed_sectors', [])
    partial = s.get('partial_sectors', {})
    if failed or partial:
        md.append(f"\n## ⚠ 掃描完整度：{coverage}%\n")
        if failed:
            md.append(f"- ❌ 完全失敗（整族群略過）：{', '.join(failed)}\n")
        if partial:
            items = ', '.join(f"{k}({v}檔失敗)" for k, v in partial.items())
            md.append(f"- ⚠ 部分失敗：{items}\n")
    else:
        md.append(f"\n## 掃描完整度：100%\n")

    md.append(f"\n## 族群強弱\n")
    md.append(f"- 🟢 強勢：{', '.join(s['strong_sectors']) or '無'}\n")
    md.append(f"- 🔴 弱勢：{', '.join(s['weak_sectors']) or '無'}\n")

    md.append(f"\n## 雙條件達標推薦（{len(s['qualified'])} 檔）\n")
    if s['qualified']:
        for q in s['qualified']:
            md.append(f"- [{q['sector']}] {q['id']} {q['name']}  "
                      f"價={q['price']}  RSI={q['rsi']}  夏普={q['cv_sharpe']}\n")
    else:
        md.append("- 無\n")

    # HYBRID 策略：進場閘門 + 持倉追蹤出場（回測勝率63%/avg+8.6%/PF2.83）
    pos = s.get('positions')
    if pos:
        bull = '多頭' if pos.get('taiex_bull') else '空頭'
        md.append(f"\n## HYBRID 策略訊號（大盤{bull}）\n")
        ge = pos.get('gate_buys', [])
        md.append(f"\n### 🟢 進場閘門 BUY（{len(ge)} 檔）— 大盤多頭+個股多頭排列\n")
        if ge:
            for g in ge:
                md.append(f"- [{g.get('sector','')}] {g['id']} {g['name']}  價={g.get('price')}\n")
        else:
            md.append("- 無\n")
        ex = pos.get('new_exits', [])
        if ex:
            md.append(f"\n### 🔴 出場訊號（{len(ex)} 檔）\n")
            for e in ex:
                md.append(f"- {e['id']} {e['name']}  {e['return_pct']:+.1f}%  "
                          f"（{e['exit_reason']}，持有約{e.get('holding_days','?')}日）\n")
        hold = pos.get('holding', [])
        if hold:
            md.append(f"\n### 📌 持有中（{len(hold)} 檔）\n")
            for h in hold:
                ph = 'Phase2(已達15%抱MA10)' if h.get('phase') == 2 else 'Phase1'
                md.append(f"- {h['id']} {h['name']}  進場={h.get('entry_price')}  {ph}\n")

    md.append(f"\n## 風險警示\n")
    if s['alerts']:
        for a in s['alerts'][:10]:
            md.append(f"- [{a['sector']}] {a['id']} {a['name']} — {a['type']} ({a['detail']})\n")
    else:
        md.append("- 無\n")

    md.append(f"\n## 各族群明細\n")
    for sector, data in s['sectors'].items():
        md.append(f"\n### {sector}\n")
        md.append(f"- 平均 20 日報酬：{data['avg_ret_20d']:+.1f}%\n")
        md.append(f"- 平均 RSI：{data['avg_rsi']:.1f}\n")
        md.append(f"- BUY 訊號：{data['buy_count']} 檔 | CV達標：{data['qualified_count']} 檔 | RSI>70：{data['hot_count']} 檔\n")
        md.append(f"\n| 代碼 | 名稱 | 現價 | RSI | 20日% | 信號 | CV夏普 |\n")
        md.append(f"|---|---|---|---|---|---|---|\n")
        for st in data['stocks']:
            ret = f"{st['ret_20d']:+.1f}" if st['ret_20d'] is not None else 'N/A'
            md.append(f"| {st['id']} | {st['name']} | {st['price']} | "
                      f"{st['rsi']} | {ret} | {st['signal']} | {st['cv_sharpe']} |\n")

    return ''.join(md)


if __name__ == '__main__':
    run_daily_scan(allow_stale='--allow-stale' in sys.argv[1:])
