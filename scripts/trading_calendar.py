"""台股交易日曆：判斷某日是否為當週最後一個交易日。

休市日來源：證交所網站「市場開休市日期」（免認證），須指定年度。openapi 的同名資料只給最新公布的年度，
隔年清單一公布就查不到當年剩下的休市日（2026-12-24 即因此漏產週報），故不使用。
清單中「開始交易日／最後交易日」是交易日的公告，不是休市日。
取不到清單時退回「週五＝最後交易日」，與原排程行為一致。

本模組只是排程的第一道過濾：清單取不到時每個平日都算交易日，颱風假等臨時休市
也不在清單內（2026-10-23 即以前一日資料產出重複報告）。資料是否真為當日，
由 daily_scan.check_freshness 依實際 K 棒與法人資料日期把關。

用法：python scripts/trading_calendar.py [YYYYMMDD]
      → 印出「是否交易日 是否當週最後交易日」，例：true false
      python scripts/trading_calendar.py --missed YYYYMMDD
      → 印出漏跑待補建的前一交易日（YYYYMMDD），沒有則印空行
"""
import json
import sys
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from ssl_ctx import SSL_CTX

HOLIDAY_URL = 'https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?response=json&date={}0101'


def fetch_holidays(d: date) -> set[date] | None:
    """d 前後一週所屬年度的休市日；跨年前後要看兩個年度，其中一年失敗仍保留另一年。"""
    out = set()
    for year in sorted({(d + timedelta(days=n)).year for n in (-7, 7)}):
        # 證交所憑證缺 SKI，TLS 設定見 ssl_ctx
        try:
            with urllib.request.urlopen(HOLIDAY_URL.format(year), timeout=20, context=SSL_CTX) as r:
                rows = json.load(r)['data']
            out |= {date.fromisoformat(day) for day, name, _ in rows
                    if '開始交易' not in name and '最後交易' not in name}
        except Exception as e:
            print(f'[trading_calendar] {year} 年休市日清單取得失敗：{e}', file=sys.stderr)
    if not any(h.year == d.year for h in out):
        print(f'[trading_calendar] 沒有 {d.year} 年休市日清單，退回週五規則', file=sys.stderr)
        return None
    return out


def is_trading_day(d: date, holidays: set[date] | None) -> bool:
    return d.weekday() < 5 and d not in (holidays or ())


def is_last_trading_day_of_week(d: date, holidays: set[date] | None) -> bool:
    """d 為交易日，且 d 之後到週五都休市。"""
    if holidays is None:
        return d.weekday() == 4
    if not is_trading_day(d, holidays):
        return False
    return all(not is_trading_day(d + timedelta(days=i), holidays)
               for i in range(1, 5 - d.weekday()))


def missed_report_date(d: date, holidays: set[date] | None, reports: set[str]) -> date | None:
    """d 的前一交易日若沒有報告則回傳該日，否則 None。

    已有同日或更新的報告時不補：持倉依日期推進，回頭補建會打亂進出場。
    """
    prev = d - timedelta(days=1)
    while not is_trading_day(prev, holidays):
        prev -= timedelta(days=1)
    return None if any(r >= prev.strftime('%Y%m%d') for r in reports) else prev


if __name__ == '__main__':
    if sys.argv[1:2] == ['--missed']:
        reports = {p.parent.name for p in Path('daily_reports').glob('2*/summary.json')}
        d = datetime.strptime(sys.argv[2], '%Y%m%d').date()
        missed = missed_report_date(d, fetch_holidays(d), reports)
        print(missed.strftime('%Y%m%d') if missed else '')
        sys.exit()
    d = datetime.strptime(sys.argv[1], '%Y%m%d').date() if len(sys.argv) > 1 else date.today()
    hol = fetch_holidays(d)
    fmt = lambda b: 'true' if b else 'false'   # noqa: E731
    print(fmt(is_trading_day(d, hol)), fmt(is_last_trading_day_of_week(d, hol)))
