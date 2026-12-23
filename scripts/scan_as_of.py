"""以「截至指定日」的資料補建漏跑的每日掃描報告。

用法：
    python scripts/scan_as_of.py 20261130

情境：外部排程沒觸發、備援排程又延遲跨過 UTC 午夜被跳過，導致某交易日沒有報告。
daily_scan 只會以 datetime.now() 產出「當天」，本腳本在不改動 daily_scan 的前提下，
把它的取數與日期替換成 as-of 版本後執行 run_daily_scan()。

前視偏差防護（CLAUDE.md「歷史報告不得事後改寫」）：
- FinMind 所有資料集：end_date 截到 as-of，回傳列再以 date <= as-of 過濾
- K 棒：改用暫存快取目錄整段重抓（不讀 CI 快取），回傳前再截到 as-of
- 無歷史資料時直接記為錯誤，不讓 analyze_stock 退回 twstock 抓最新資料
- 分點（histock 只給最新一日）與新聞（鉅亨 API 無日期上限）無法回溯，一律留空
- docs 只產當日單頁，trend_analysis／product_mix／signalFlips 留空
  （這些欄位讀 docs/stocks 最新個股檔，非當日資料；build_docs 對缺值即留空）

限制：
- 必須在下一個交易日的掃描之前執行。update_positions 依序推進持倉，
  補建日不晚於 positions.json 的 updated 時會打亂進出場，main() 直接中止
- Notion 不上傳；產銷組合、多代理分析、突破掃描等後續步驟不補
- summary.json 另加 backfill 欄位標明補建時間與留空項目
"""
import sys
import tempfile
import types
from datetime import datetime as _real_datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

_TPE = timezone(timedelta(hours=8))
# 與主排程同一時點（台灣 20:30）：法人表 20:00 已更新
_SCAN_HOUR, _SCAN_MINUTE = 20, 30


def _make_fake_datetime(as_of):
    """回傳 now() 固定為 as-of 當日 20:30（台灣）的 datetime 子類別。"""
    fixed_tpe = _real_datetime(as_of.year, as_of.month, as_of.day,
                               _SCAN_HOUR, _SCAN_MINUTE, tzinfo=_TPE)

    class _AsOfDatetime(_real_datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                # daily_scan 以 naive now() 命名輸出目錄，取台灣日期即可
                return fixed_tpe.replace(tzinfo=None)
            return fixed_tpe.astimezone(tz)

    return _AsOfDatetime


def _clip_df(df, as_of_iso):
    """FinMind 回傳的 DataFrame 只留 date <= as-of 的列。"""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty or 'date' not in df.columns:
        return df
    return df[df['date'].astype(str).str[:10] <= as_of_iso].reset_index(drop=True)


def _truncate_hist(hist, as_of_date):
    """CachedStock 截到 as-of（含）為止。"""
    from datafeed import CachedStock
    n = sum(1 for d in hist.date
            if (d.date() if isinstance(d, _real_datetime) else d) <= as_of_date)
    vol = list(hist.volume)[:n] if hist.volume else []
    return CachedStock(list(hist.price)[:n], list(hist.date)[:n],
                       list(hist.high)[:n], list(hist.low)[:n], vol, list(hist.open)[:n])


def install_as_of(ds, as_of):
    """把 daily_scan 模組（ds）的取數換成 as-of 版本。回傳 backfill 說明 dict。"""
    import datafeed
    import build_docs
    import indicators.broker as broker

    as_of_iso = as_of.strftime('%Y-%m-%d')
    date_str = as_of.strftime('%Y%m%d')

    # 1) 日期：daily_scan 內所有 datetime.now()（輸出目錄、取數區間、持倉日期）
    ds.datetime = _make_fake_datetime(as_of)

    # 2) FinMind：截 end_date，並過濾回傳列
    real_fetch = datafeed.finmind_fetch

    def fetch_as_of(method_name, **kwargs):
        if kwargs.get('end_date') and kwargs['end_date'] > as_of_iso:
            kwargs['end_date'] = as_of_iso
        return _clip_df(real_fetch(method_name, **kwargs), as_of_iso)

    datafeed.finmind_fetch = fetch_as_of      # get_history 經模組全域呼叫
    ds._finmind_fetch = fetch_as_of           # daily_scan 匯入時綁定的別名

    real_yf = datafeed.yf_history
    datafeed.yf_history = lambda sid, start, end: _clip_df(real_yf(sid, start, end), as_of_iso)

    # 3) K 棒：暫存快取目錄 → 整段重抓，不吃到 CI／本機快取裡 as-of 之後的 K 棒
    datafeed.PRICE_CACHE_DIR = Path(tempfile.mkdtemp(prefix='price_cache_asof_'))

    def get_history_as_of(sid):
        hist = _truncate_hist(datafeed.get_history(sid, ds.DATA_DAYS), as_of)
        if not hist.price:
            raise ValueError(f'{sid} 無 {as_of_iso} 以前的 K 棒')
        return hist

    ds._get_history = get_history_as_of

    # analyze_stock 在 hist=None 時會用 twstock 抓最新資料，as-of 模式下改為直接失敗
    real_analyze = ds.analyze_stock

    def analyze_as_of(sid, name, *args, hist=None, **kwargs):
        if hist is None:
            raise ValueError(f'{sid} 無歷史資料（as-of 模式不退回 twstock 最新資料）')
        return real_analyze(sid, name, *args, hist=hist, **kwargs)

    ds.analyze_stock = analyze_as_of

    # 4) 無法回溯的資料源：留空
    ds.fetch_news = lambda sid, name, days=3: []
    broker_note = 'as-of 補建：分點來源只有最新一日，無法回溯'
    broker.fetch_broker_top15 = lambda sid, period='5': {
        'top_buyers': [], 'top_sellers': [], 'net_concentration': 0,
        'source': None, 'error': broker_note,
    }

    # 5) 外部上傳不做
    for mod_name in ('notion_upload',):
        stub = types.ModuleType(mod_name)

        def _skip(*_a, _m=mod_name, **_k):
            raise RuntimeError(f'as-of 補建不上傳 {_m}')

        stub.upload_daily_report = _skip
        sys.modules[mod_name] = stub

    # 6) docs：只產當日單頁；as-of 欄位留空（frozen={} → 不讀最新個股檔重算）
    def build_single_day():
        import json
        summary_path = Path('daily_reports') / date_str / 'summary.json'
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        payload = build_docs.build_daily_payload(summary, frozen={})
        out = Path('docs') / f'{date_str}.json'
        out.write_text(json.dumps(build_docs._sanitize(payload), ensure_ascii=False,
                                  separators=(',', ':')), encoding='utf-8')
        dates = sorted((f.stem for f in Path('docs').glob('[0-9]*.json') if len(f.stem) == 8),
                       reverse=True)
        Path('docs/dates.json').write_text(json.dumps(dates, ensure_ascii=False), encoding='utf-8')
        print(f'  docs/{date_str}.json 已產出（as-of 欄位留空）')

    build_docs.build_all = build_single_day

    # 7) summary 標記補建
    backfill = {
        'as_of': date_str,
        'generated_at': _real_datetime.now(_TPE).strftime('%Y-%m-%d %H:%M'),
        'missing': ['news', 'broker', 'trend_analysis', 'product_mix', 'signalFlips'],
        'note': '漏跑補建：FinMind 資料截至當日；分點與新聞無法回溯故留空',
    }
    real_build_summary = ds.build_summary

    def build_summary_as_of(*args, **kwargs):
        s = real_build_summary(*args, **kwargs)
        s['backfill'] = backfill
        return s

    ds.build_summary = build_summary_as_of
    return backfill


def main(argv):
    if len(argv) != 1 or not (argv[0].isdigit() and len(argv[0]) == 8):
        print(__doc__)
        return 2
    as_of = _real_datetime.strptime(argv[0], '%Y%m%d').date()
    if as_of >= _real_datetime.now(_TPE).date():
        print('as-of 日期須早於今天；當天請直接跑 daily_scan.py')
        return 2
    if (Path('daily_reports') / argv[0] / 'summary.json').exists():
        print(f'daily_reports/{argv[0]} 已存在，不覆寫（歷史報告不得事後改寫）')
        return 2
    from position_tracker import load_positions
    updated = load_positions().get('updated', '')
    if updated and argv[0] <= updated:
        print(f'positions.json 已推進到 {updated}，補建 {argv[0]} 會打亂持倉進出場，中止')
        return 2

    import daily_scan as ds
    install_as_of(ds, as_of)
    ds.run_daily_scan(allow_stale=False)   # 新鮮度檢查照跑：資料須為 as-of 當日
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
