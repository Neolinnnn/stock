"""選股與進出場規則：門檻、交易成本、出場參數的唯一來源。

每日掃描、正式持倉、回測、實驗室與網頁文字都讀這裡，其他檔案不可再寫死同樣的數字
（tests/test_no_hardcoded_rules.py 把關）。要改規則只改這個檔案，且只往後生效。
使用端一律寫 rules.XXX、不要 from rules import XXX，才會在執行時讀到目前的值。
"""

import math
import numbers

CV_SHARPE_MIN = 0.3
CV_WIN_RATE_MIN = 0.4
CV_MAX_DD_MAX = 0.2
MAX_BIAS_MA10 = 2.0          # 乖離 MA10 上限（%）
TAIEX_MA_DAYS = 60           # 大盤開關用的均線天數
ROUND_TRIP_COST_PCT = 0.585  # 個股來回成本（%）
BENCH_COST_PCT = 0.385       # 0050 來回成本（%）
PROFIT_TRIGGER = 0.15        # HYBRID：獲利達 15% 進入第二階段
PROFIT_FLOOR = 0.07          # HYBRID：第二階段利潤地板 7%
PHASE1_SL = 0.15             # HYBRID：第一階段停損 15%
PHASE2_TIMEOUT = 25          # HYBRID：第二階段未創新高的天數上限
MAX_CONCURRENT = 12          # 同時持倉上限（檔）


def _num(value):
    """數值轉成 float；None、NaN、無限大、bool、字串等不能比較的一律回傳 None。"""
    # bool 是 int 的子類別，要先排除；numpy 數值有註冊到 numbers.Real
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def bias_ma10(price, ma10) -> float | None:
    """乖離 MA10（%），不四捨五入；任一值無效或 ma10 為 0 時回傳 None。"""
    price, ma10 = _num(price), _num(ma10)
    if price is None or not ma10:
        return None
    return (price - ma10) / ma10 * 100


def _near_ma10(stock) -> bool:
    """乖離算不出來視為不通過。"""
    bias = bias_ma10(stock.get('price'), stock.get('ma10'))
    return bias is not None and bias <= MAX_BIAS_MA10


def passes_dual_filter(stock) -> bool:
    """雙篩選：BUY 訊號，且 CV 夏普、勝率、最大回檔都達標。"""
    if stock.get('signal') != 'BUY':
        return False
    sharpe, win_rate = _num(stock.get('cv_sharpe')), _num(stock.get('cv_win_rate'))
    if sharpe is None or win_rate is None:
        return False
    # 2026-12 前的報告沒有 cv_max_dd 這個鍵，不檢查；有鍵但值無效則不通過
    if 'cv_max_dd' in stock:
        max_dd = _num(stock.get('cv_max_dd'))
        if max_dd is None or max_dd > CV_MAX_DD_MAX:
            return False
    return sharpe >= CV_SHARPE_MIN and win_rate >= CV_WIN_RATE_MIN


def in_action_list(stock) -> bool:
    """今日行動清單：雙篩選，且貼近 MA10。"""
    return passes_dual_filter(stock) and _near_ma10(stock)


def passes_gate(stock, taiex_bull) -> bool:
    """正式持倉的進場閘門：大盤多頭＋BUY＋多頭排列＋貼近 MA10；不看 CV。

    taiex_bull 為 None 表示大盤資料抓不到，視同不可進場。
    """
    if not taiex_bull or stock.get('signal') != 'BUY':
        return False
    line = [_num(stock.get(k)) for k in ('price', 'ma5', 'ma20', 'ma60')]
    if None in line:
        return False
    price, ma5, ma20, ma60 = line
    return price > ma5 > ma20 > ma60 and _near_ma10(stock)
