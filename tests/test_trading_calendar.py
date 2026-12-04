"""交易日曆：當週最後交易日判斷（不連網，以固定休市日驗證）。"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
from trading_calendar import is_last_trading_day_of_week, is_trading_day, missed_report_date

# 2026 年實例：9/25（五）中秋；2/12~2/20 春節（含無交易結算日）
HOL = {date(2026, 9, 25), date(2026, 9, 28)} | {date(2026, 2, d) for d in range(12, 21)}


def test_friday_normal_week():
    assert is_last_trading_day_of_week(date(2026, 9, 18), HOL)


def test_thursday_when_friday_is_holiday():
    assert is_last_trading_day_of_week(date(2026, 9, 24), HOL)
    assert not is_last_trading_day_of_week(date(2026, 9, 23), HOL)


def test_holiday_itself_is_not_last_trading_day():
    assert not is_trading_day(date(2026, 9, 25), HOL)
    assert not is_last_trading_day_of_week(date(2026, 9, 25), HOL)


def test_wednesday_before_lunar_new_year():
    assert is_last_trading_day_of_week(date(2026, 2, 11), HOL)


def test_fallback_without_calendar_is_friday():
    assert is_last_trading_day_of_week(date(2026, 9, 25), None)
    assert not is_last_trading_day_of_week(date(2026, 9, 24), None)


def test_missed_report_delayed_past_midnight():
    # 2026-11-30 實例：備援延遲到 12/1 04:44 UTC 才跑，11/30 沒有報告
    assert missed_report_date(date(2026, 12, 1), HOL, {'20261126', '20261127'}) == date(2026, 11, 30)


def test_missed_report_none_when_previous_day_exists():
    assert missed_report_date(date(2026, 12, 1), HOL, {'20261127', '20261130'}) is None


def test_missed_report_skips_weekend_and_holidays():
    # 9/25（五）、9/28（一）休市 → 9/29 的前一交易日是 9/24
    assert missed_report_date(date(2026, 9, 29), HOL, {'20260923'}) == date(2026, 9, 24)


def test_missed_report_not_backfilled_after_newer_report():
    # 當日報告已產出：持倉已推進，回頭補前一日會打亂順序
    assert missed_report_date(date(2026, 12, 1), HOL, {'20261127', '20261201'}) is None
