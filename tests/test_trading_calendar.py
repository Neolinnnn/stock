"""交易日曆：休市日清單的年度、當週最後交易日判斷（不連網，以固定休市日驗證）。"""
import io
import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))
import trading_calendar
from trading_calendar import fetch_holidays, is_last_trading_day_of_week, is_trading_day, missed_report_date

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


@pytest.fixture
def twse(monkeypatch):
    """證交所清單：指定年度就給該年度，沒指定則給最新公布的年度（2026-12-24 的實際行為）。"""
    lists = {
        '2026': [['2026-12-25', '行憲紀念日', '依規定放假1日。']],
        '2027': [['2027-01-01', '中華民國開國紀念日', '依規定放假1日。'],
                 ['2027-01-04', '國曆新年開始交易日', '國曆新年開始交易。']],
    }

    def urlopen(url, **_):
        asked = re.search(r'date=(\d{4})', url)
        rows = lists.get(asked[1], []) if asked else lists[max(lists)]
        if rows is None:
            raise ConnectionError('斷線')
        return io.BytesIO(json.dumps({'stat': 'ok', 'data': rows}).encode())
    monkeypatch.setattr(trading_calendar.urllib.request, 'urlopen', urlopen)
    return lists


def test_this_years_holidays_survive_next_years_list(twse):
    # 2026-12-24 實例：2027 年清單公布後查不到 12/25，當週週報沒有產出
    assert is_last_trading_day_of_week(date(2026, 12, 24), fetch_holidays(date(2026, 12, 24)))
    assert not is_trading_day(date(2026, 12, 25), fetch_holidays(date(2026, 12, 25)))
    assert missed_report_date(date(2026, 12, 28), fetch_holidays(date(2026, 12, 28)), {'20261224'}) is None


def test_week_across_new_year_uses_both_lists(twse):
    assert is_last_trading_day_of_week(date(2026, 12, 31), fetch_holidays(date(2026, 12, 31)))
    hol = fetch_holidays(date(2027, 1, 4))
    assert is_trading_day(date(2027, 1, 4), hol)      # 「開始交易日」不是休市日
    assert missed_report_date(date(2027, 1, 4), hol, {'20261230'}) == date(2026, 12, 31)


def test_list_without_the_year_is_unavailable(twse, capsys):
    twse['2026'] = []
    assert fetch_holidays(date(2026, 12, 24)) is None
    assert '2026' in capsys.readouterr().err


def test_adjacent_year_failure_keeps_this_years_list(twse, capsys):
    twse['2027'] = None      # 只有隔年清單斷線：12/25 仍要認得
    assert not is_trading_day(date(2026, 12, 25), fetch_holidays(date(2026, 12, 25)))
    assert '2027' in capsys.readouterr().err
