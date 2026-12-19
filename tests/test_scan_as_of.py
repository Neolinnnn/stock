"""as-of 補建：資料須截到補建日，不得混入其後的 K 棒或法人資料（前視偏差）。"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
import scan_as_of  # noqa: E402
from datafeed import CachedStock  # noqa: E402

AS_OF = date(2026, 11, 30)


def test_fake_now_is_as_of_evening_taipei():
    fake = scan_as_of._make_fake_datetime(AS_OF)
    assert fake.now().strftime('%Y%m%d %H:%M') == '20261130 20:30'
    # 帶時區時換算成同一時點（UTC 12:30）
    assert fake.now(timezone.utc).strftime('%Y-%m-%d %H:%M') == '2026-11-30 12:30'
    # 其他 datetime 功能照常
    assert fake.now() - timedelta(days=3) < fake.now()
    assert fake.strptime('20261127', '%Y%m%d') == datetime(2026, 11, 27)


def test_clip_df_drops_rows_after_as_of():
    df = pd.DataFrame({'date': ['2026-11-27', '2026-11-30', '2026-12-01'], 'close': [1, 2, 3]})
    out = scan_as_of._clip_df(df, '2026-11-30')
    assert out['date'].tolist() == ['2026-11-27', '2026-11-30']
    # 無 date 欄或空表原樣回傳
    assert scan_as_of._clip_df(pd.DataFrame({'x': [1]}), '2026-11-30')['x'].tolist() == [1]
    assert scan_as_of._clip_df(None, '2026-11-30') is None


def test_truncate_hist_keeps_as_of_day_inclusive():
    dates = [date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1)]
    hist = CachedStock([10, 11, 12], dates, [10.5, 11.5, 12.5], [9.5, 10.5, 11.5], [100, 200, 300])
    out = scan_as_of._truncate_hist(hist, AS_OF)
    assert out.date == dates[:2]
    assert out.price == [10, 11]
    assert out.high == [10.5, 11.5] and out.low == [9.5, 10.5]
    assert out.volume == [100, 200]


def test_refuses_existing_report_and_today(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'daily_reports' / '20261127').mkdir(parents=True)
    (tmp_path / 'daily_reports' / '20261127' / 'summary.json').write_text('{}')
    assert scan_as_of.main(['20261127']) == 2       # 已存在不覆寫
    today = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')
    assert scan_as_of.main([today]) == 2            # 當天走 daily_scan
    assert scan_as_of.main(['2026-11-30']) == 2     # 格式錯誤


def test_refuses_date_not_after_positions_updated(tmp_path, monkeypatch):
    """補建日不晚於 positions.json 的 updated → 中止，不打亂持倉進出場。"""
    import position_tracker
    monkeypatch.chdir(tmp_path)
    f = tmp_path / 'positions.json'
    f.write_text('{"updated": "20261130", "open": [], "closed": []}')
    monkeypatch.setattr(position_tracker, 'POSITIONS_FILE', f)
    assert scan_as_of.main(['20261127']) == 2
    assert scan_as_of.main(['20261130']) == 2
