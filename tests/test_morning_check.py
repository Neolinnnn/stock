"""開盤核對：清單日期、報價異常與價格計算（不連網、不登入永豐）。"""
import ast
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import morning_check as mc
import rules

TODAY = date(2026, 12, 31)
STOCK = {'id': '2317', 'name': '鴻海', 'price': 225.5}


def _summary(*stocks, bull=False):
    return {'date': '20261230', 'qualified': [dict(s) for s in stocks],
            'sectors': {'AI伺服器': {'stocks': [{'id': s['id'], 'ma10': 222.6} for s in stocks]}},
            'positions': {'taiex_bull': bull, 'taiex_close': 39075.91, 'taiex_ma60': 42174.91}}


def _quote(open_=227.0, reference=225.5, day=TODAY):
    return {'open': open_, 'reference': reference, 'day': day}


def _report(summary, quotes, day='20261230', missed=None):
    return mc.build_report(day, summary, quotes, TODAY, missed)


def test_lists_price_gap_bias_and_stop():
    out = _report(_summary(STOCK), {'2317': _quote()})
    assert '2317 鴻海' in out
    assert '開盤 227' in out
    assert '+0.67%' in out                       # 227 / 225.5
    assert '+1.98%' in out and '未超過' in out    # 227 / 222.6
    assert '192.95' in out                       # 227 × 0.85


def test_open_too_far_above_ma10_is_flagged():
    out = _report(_summary(STOCK), {'2317': _quote(open_=230.0)})
    assert f'已超過 {rules.MAX_BIAS_MA10:g}%' in out


def test_empty_list_says_none_today():
    assert '今日無' in _report(_summary(), {})


@pytest.mark.parametrize('quote, message', [
    (None, '抓不到報價'),
    (_quote(open_=0), '還沒有開盤價'),
    (_quote(day=date(2026, 12, 30)), '不是今天的報價'),
])
def test_bad_quote_is_stated_and_not_calculated(quote, message):
    out = _report(_summary(STOCK), {'2317': quote} if quote else {})
    assert message in out
    assert '停損價' not in out


def test_missing_ma10_is_stated():
    summary = _summary(STOCK)
    summary['sectors'] = {}
    out = _report(summary, {'2317': _quote()})
    assert '沒有 MA10' in out and '192.95' in out


def test_reference_differs_from_last_close_warns_ex_dividend():
    out = _report(_summary(STOCK), {'2317': _quote(open_=215.0, reference=215.5)})
    assert '除權息' in out
    assert '-0.23%' in out                       # 跳空以參考價計，不是昨收


def test_stale_list_warns():
    assert '20261230' in _report(_summary(STOCK), {'2317': _quote()}, day='20261229', missed=date(2026, 12, 30))
    assert '⚠' not in _report(_summary(STOCK, bull=True), {'2317': _quote()})


def test_market_state():
    assert '季線下' in _report(_summary(), {})
    assert '季線上' in _report(_summary(bull=True), {})
    unknown = _summary()
    unknown['positions'] = {}
    assert '大盤狀態不明' in _report(unknown, {})


def test_missing_qualified_is_an_error_not_an_empty_list():
    with pytest.raises(KeyError):
        _report({'date': '20261230', 'sectors': {}}, {})


def test_uses_latest_report_before_today():
    days = {'20261229', '20261230', '20261231'}
    assert mc.latest_before(TODAY, days) == '20261230'   # 當晚重跑不會拿到明天要用的清單
    with pytest.raises(SystemExit):
        mc.latest_before(TODAY, set())


class FakeApi:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []
        # 合約只供識別，參考價要另外用 info() 取得
        self.contracts = SimpleNamespace(get={'2317': SimpleNamespace(code='2317')}.get,
                                         info=lambda c: SimpleNamespace(code=c.code, reference=225.5))

    def set_event_callback(self, func):
        self.calls.append('mute')

    def login(self, **kw):
        self.calls.append('login')

    def snapshots(self, contracts):
        self.calls.append([c.code for c in contracts])
        if self.fail:
            raise RuntimeError('timeout')
        # 永豐的 ts 是把台灣時間當成 UTC 的奈秒數
        ts = int(datetime(2026, 12, 31, 9, 1, tzinfo=timezone.utc).timestamp()) * 10**9
        return [SimpleNamespace(code='2317', open=227.0, ts=ts)]

    def logout(self):
        self.calls.append('logout')


def test_fetch_quotes_queries_once_skips_unknown_codes_and_logs_out():
    api = FakeApi()
    assert mc.fetch_quotes(api, ['2317', '9999'], 'k', 's') == {'2317': _quote()}
    assert api.calls == ['mute', 'login', ['2317'], 'logout']   # 連線訊息含身分證字號，登入前就要關


def test_fetch_quotes_logs_out_on_error():
    api = FakeApi(fail=True)
    with pytest.raises(RuntimeError):
        mc.fetch_quotes(api, ['2317'], 'k', 's')
    assert api.calls[-1] == 'logout'


def test_script_never_touches_orders_or_accounts():
    tree = ast.parse(Path(mc.__file__).read_text(encoding='utf-8'))
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    banned = {'place_order', 'update_order', 'cancel_order', 'Order', 'activate_ca',
              'list_positions', 'account_balance', 'list_accounts'}
    assert not used & banned
