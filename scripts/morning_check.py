# /// script
# requires-python = ">=3.11"
# dependencies = ["shioaji>=1.8.1", "python-dotenv>=1.0.0", "certifi"]
# ///
"""開盤核對：讀前一交易日的今日行動清單，向永豐 Shioaji 查一次報價，列出跳空、乖離 MA10 與停損價。

只查行情：不下單、不讀帳務。金鑰放 .env 的 SJ_API_KEY、SJ_SEC_KEY，申請時不要勾「交易」權限。
清單取自 GitHub 的 main，與本機目前在哪個分支、有沒有 pull 無關。

用法（09:00 開盤後）：uv run scripts/morning_check.py
"""
import json
import os
import subprocess
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import rules
import trading_calendar

ROOT = Path(__file__).parent.parent
MARKET_OPEN = time(9, 0)


# ── 清單 ──────────────────────────────────────────────────────────────────────

def _git(*args) -> str:
    return subprocess.run(['git', *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding='utf-8').stdout


def report_days() -> set[str]:
    _git('fetch', '--quiet', 'origin', 'main')
    names = (Path(p).name for p in _git('ls-tree', '--name-only', 'origin/main', 'daily_reports/').split())
    return {n for n in names if len(n) == 8 and n.isdigit()}


def latest_before(today: date, days: set[str]) -> str:
    past = [d for d in days if d < today.strftime('%Y%m%d')]
    if not past:
        raise SystemExit('找不到今天以前的掃描報告')
    return max(past)


# ── 報價 ──────────────────────────────────────────────────────────────────────

def fetch_quotes(api, ids: list[str], api_key: str, secret_key: str) -> dict[str, dict]:
    """代碼 → 開盤價、參考價、報價日；查無代碼或沒有回傳的不列入。"""
    # shioaji 預設把連線事件印到畫面，內容含登入者的身分證字號
    api.set_event_callback(lambda *_: None)
    api.login(api_key=api_key, secret_key=secret_key, subscribe_trade=False)
    try:
        contracts = {c.code: c for c in map(api.contracts.get, ids) if c}
        snapshots = api.snapshots(list(contracts.values())) if contracts else []
        return {s.code: {
            'open': s.open,
            'reference': api.contracts.info(contracts[s.code]).reference,
            # 永豐的 ts 是把台灣時間當成 UTC 的奈秒數，照 UTC 解讀才會得到台灣日期
            'day': datetime.fromtimestamp(s.ts / 1e9, timezone.utc).date(),
        } for s in snapshots}
    finally:
        api.logout()


# ── 報告 ──────────────────────────────────────────────────────────────────────

def _market_line(summary: dict) -> str:
    pos = summary.get('positions') or {}
    bull = pos.get('taiex_bull')
    if bull is None:
        return '大盤狀態不明（報告沒有資料）'
    side = '季線上' if bull else '季線下，正式持倉規則此時不進場'
    return f"大盤 {pos['taiex_close']:,.0f}，季線 {pos['taiex_ma60']:,.0f}：{side}"


def _stock_lines(stock: dict, ma10: float | None, quote: dict | None, today: date) -> list[str]:
    head = f"{stock['id']} {stock['name']}｜昨收 {stock['price']:g}"
    if quote is None:
        return [head, '  ⚠ 抓不到報價']
    if quote['day'] != today:
        return [head, f"  ⚠ 不是今天的報價（{quote['day']}）"]
    if not quote['open']:
        return [head, '  ⚠ 還沒有開盤價，稍後再跑一次']

    price, reference = quote['open'], quote['reference']
    lines = [f"{head}｜開盤 {price:g}｜跳空 {(price / reference - 1) * 100:+.2f}%"]
    if abs(reference - stock['price']) > 0.001:
        lines.append(f'  ⚠ 今日參考價 {reference:g} 與昨收不同，可能是除權息；跳空以參考價計，MA10 未還原')
    bias = rules.bias_ma10(price, ma10)
    if bias is None:
        lines.append('  ⚠ 報告沒有 MA10，無法算乖離')
    else:
        verdict = '已超過' if bias > rules.MAX_BIAS_MA10 else '未超過'
        lines.append(f'  乖離 MA10 {bias:+.2f}%，{verdict} {rules.MAX_BIAS_MA10:g}%（MA10 {ma10:g}，前一日）')
    lines.append(f'  停損價 {price * (1 - rules.PHASE1_SL):.2f}（以開盤價買進計，收盤跌到才算）')
    return lines


def build_report(day: str, summary: dict, quotes: dict, today: date, missed: date | None) -> str:
    ma10 = {s['id']: s.get('ma10') for sec in summary['sectors'].values() for s in sec['stocks']}
    lines = [f'開盤核對 {today}｜清單來自 {day}', _market_line(summary)]
    if missed:
        lines.append(f'⚠ 缺少前一交易日 {missed:%Y%m%d} 的報告，以下是舊清單')
    if not summary['qualified']:
        lines += ['', '今日無（清單是空的）']
    for stock in summary['qualified']:
        lines += ['', *_stock_lines(stock, ma10.get(stock['id']), quotes.get(stock['id']), today)]
    return '\n'.join(lines)


def main() -> None:
    now = datetime.now(ZoneInfo('Asia/Taipei'))
    today = now.date()
    holidays = trading_calendar.fetch_holidays(today)
    if not trading_calendar.is_trading_day(today, holidays):
        raise SystemExit(f'{today} 休市')

    days = report_days()
    day = latest_before(today, days)
    summary = json.loads(_git('show', f'origin/main:daily_reports/{day}/summary.json'))
    ids = [s['id'] for s in summary['qualified']]

    quotes = {}
    if ids:
        if now.time() < MARKET_OPEN:
            raise SystemExit(f"還沒開盤，09:00 後再跑。今天要看：{'、'.join(ids)}")
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')
        api_key, secret_key = os.getenv('SJ_API_KEY'), os.getenv('SJ_SEC_KEY')
        if not (api_key and secret_key):
            raise SystemExit('.env 缺少 SJ_API_KEY 或 SJ_SEC_KEY')
        import shioaji
        quotes = fetch_quotes(shioaji.Shioaji(), ids, api_key, secret_key)

    missed = trading_calendar.missed_report_date(today, holidays, {day})
    print(build_report(day, summary, quotes, today, missed))


if __name__ == '__main__':
    main()
