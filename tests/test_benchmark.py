"""benchmark：0050 分割還原、同期報酬、超額報酬統計。"""
import math

from benchmark import Benchmark, adjust_splits


def bar(o, c, vol=1000):
    return {'open': o, 'high': max(o, c), 'low': min(o, c), 'close': c, 'volume': vol}


# 0050 2025-06 一拆四：06-10 收 188.65，停牌至 06-17，06-18 以約四分之一價開出
SPLIT_BARS = {
    '20250609': bar(186.0, 187.0),
    '20250610': bar(187.5, 188.65),
    '20250618': bar(47.2, 47.5),
    '20250619': bar(47.5, 48.0),
}


def test_adjust_splits_divides_pre_split_prices_only():
    adj = adjust_splits(SPLIT_BARS)
    assert math.isclose(adj['20250610']['close'], 188.65 / 4)
    assert math.isclose(adj['20250609']['open'], 186.0 / 4)
    assert adj['20250618']['open'] == 47.2          # 分割後不動
    assert adj['20250609']['volume'] == 1000        # 非價格欄位不動
    assert SPLIT_BARS['20250610']['close'] == 188.65  # 不改原資料


def test_adjust_splits_ignores_normal_limit_down():
    bars = {'20260101': bar(100, 100), '20260102': bar(90, 90)}   # 跌停 10%
    assert adjust_splits(bars) == bars


def test_adjust_splits_detects_split_across_zero_filled_halt():
    bars = dict(SPLIT_BARS, **{'20250611': bar(0, 0), '20250612': bar(0, 0)})
    adj = adjust_splits(bars)
    assert math.isclose(adj['20250610']['close'], 188.65 / 4)


def test_open_ret_pct_across_split_is_real_return_not_minus_75():
    r = Benchmark(SPLIT_BARS).open_ret_pct('20250609', '20250619')   # 186/4=46.5 → 47.5
    assert math.isclose(r, (47.5 / 46.5 - 1) * 100)


def test_open_ret_pct_entry_during_halt_uses_next_open():
    r = Benchmark(SPLIT_BARS).open_ret_pct('20250612', '20250619')
    assert math.isclose(r, (47.5 / 47.2 - 1) * 100)


def test_open_ret_pct_exit_during_halt_uses_last_price_before_exit():
    """策略在 0050 停牌期間賣出：取停牌前最後收盤，不可用復牌後的價格。"""
    b = Benchmark(SPLIT_BARS)
    assert math.isclose(b.open_ret_pct('20250609', '20250612'), (188.65 / 186.0 - 1) * 100)
    assert b.open_ret_pct('20250612', '20250613') is None   # 整段都在停牌期間


def test_open_ret_pct_out_of_range():
    assert Benchmark(SPLIT_BARS).open_ret_pct('20250620', '20250630') is None   # 進場在資料之後
    assert Benchmark({}).open_ret_pct('20250609', '20250619') is None


def test_period_buy_and_hold():
    p = Benchmark(SPLIT_BARS).period('20250601', '20250630')
    assert p == {'id': '0050', 'start': '20250609', 'end': '20250619',
                 'return_pct': round((48.0 / 46.5 - 1) * 100, 2)}
