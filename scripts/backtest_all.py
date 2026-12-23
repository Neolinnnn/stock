"""一次重跑回測頁的 12 份 backtest_results/backtest_results*.json（資料更新到今天），股價共用。

每週最後一個交易日由 weekly_backtest workflow 呼叫，之後 build_backtest_docs.py
彙整成 docs/backtest_summary*.json。6 個期間 × 2 種訊號來源（_al 為只用今日行動清單進場），
每份都含 14 種出場與「現行規則」。

安全閥：
- 任一訊號股、加權指數（大盤開關）或 0050（同期比較基準）抓不到股價即中止。
  backtest.fetch_price_data 失敗時回空資料，照跑會把少了部分交易或缺 0050 比較的
  殘缺結果發佈上網站（FinMind 額度用完時最常見）。
- 12 份全數成功才覆寫，避免新舊結果混雜。

用法：python scripts/backtest_all.py
"""
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = 'backtest_results'   # 12 份結果所在的子資料夾（相對 ROOT）
sys.path.insert(0, str(ROOT / 'scripts'))
import backtest  # noqa: E402

# (輸出檔名, 回溯月數, 額外旗標)
CONFIGS = [('backtest_results' + ('' if m == 1 else f'_{m}m') + suffix, m, flags)
           for suffix, flags in (('', []), ('_al', ['--action-list']))
           for m in (1, 3, 6, 9, 12, 36)]


def start_of(months: int, today: date) -> str:
    return (pd.Timestamp(today) - pd.DateOffset(months=months)).strftime('%Y%m%d')


def main() -> int:
    today = date.today()
    earliest = min(start_of(m, today) for _, m, _ in CONFIGS)
    fetch_from = (pd.Timestamp(earliest) - pd.Timedelta(days=backtest.WARMUP_DAYS)).strftime('%Y-%m-%d')
    cache: dict = {}
    fetch = backtest.fetch_price_data

    def fetch_shared(dl, stock_ids, start, end):
        missing = [s for s in stock_ids if s not in cache]
        if missing:
            cache.update(fetch(dl, missing, fetch_from, end))
        empty = [s for s in stock_ids if not cache.get(s)]
        if empty:
            raise RuntimeError(f'股價抓取失敗 {len(empty)} 檔：{empty[:10]}，中止且不覆寫回測結果')
        lo, hi = start.replace('-', ''), end.replace('-', '')
        return {s: {d: v for d, v in cache[s].items() if lo <= d <= hi} for s in stock_ids}

    backtest.fetch_price_data = fetch_shared
    tmp = Path(tempfile.mkdtemp(prefix='backtest_all_'))
    for name, months, flags in CONFIGS:
        print(f'\n##### {name}（近 {months} 個月）', flush=True)
        sys.argv = ['backtest.py', '--no-notion',
                    '--start', start_of(months, today), '--output', str(tmp / f'{name}.json')] + flags
        backtest.main()
        if not (tmp / f'{name}.json').exists():
            print(f'❌ {name} 未產出結果（無訊號？），中止且不覆寫', file=sys.stderr)
            return 1
    (ROOT / OUT_DIR).mkdir(exist_ok=True)
    for name, _, _ in CONFIGS:
        shutil.move(tmp / f'{name}.json', ROOT / OUT_DIR / f'{name}.json')
    print(f'\n✅ {len(CONFIGS)} 份回測已更新至 {today:%Y-%m-%d}（{len(cache)} 檔股價）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
