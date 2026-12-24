"""選股與進出場規則：門檻、交易成本、出場參數的唯一來源。

每日掃描、正式持倉、回測、實驗室與網頁文字都讀這裡，其他檔案不可再寫死同樣的數字
（tests/test_no_hardcoded_rules.py 把關）。要改規則只改這個檔案，且只往後生效。
使用端一律寫 rules.XXX、不要 from rules import XXX，才會在執行時讀到目前的值。
"""

import math
import numbers

# 雙篩選：個股以同一策略做 walk-forward 交叉驗證的績效下限
CV_SHARPE_MIN = 0.3
CV_WIN_RATE_MIN = 0.4
CV_MAX_DD_MAX = 0.2

# 進場乖離 MA10 上限（%）：只取貼近均線者，避免追高。
# 依據 2026 全市場回測（136 筆訊號）：乖離 ≤2% 勝率 27%／平均 +0.1%，對照全收 19%／-2.5%；
# 乖離 2~6% 區間勝率僅 9~10%。
MAX_BIAS_MA10 = 2.0
TAIEX_MA_DAYS = 60           # 大盤開關：加權指數收盤要站上這條均線

# 來回交易成本（%）：手續費 0.1425%×2 未折讓，加證交稅（個股 0.3%、ETF 0.1%）
ROUND_TRIP_COST_PCT = 0.585
BENCH_COST_PCT = 0.385       # 0050

# 正式持倉的 HYBRID 出場
PROFIT_TRIGGER = 0.15        # 獲利達 15% 進入第二階段
PROFIT_FLOOR = 0.07          # 第二階段利潤地板 7%
PHASE1_SL = 0.15             # 第一階段停損 15%
PHASE2_TIMEOUT = 25          # 第二階段未創新高的天數上限（交易日）

# 同時持倉上限（檔）。batch_scan 啟用趨勢延續 BUY 後，閘門候選由平均 3.6 檔暴增到
# 25.5 檔，不設限等於全倉押注。依 backtest_signal_lab 的上限掃描（6/8/10/12/15/20/不設限）：
# 12 檔 PF 2.36、勝率 64.3% 為最佳，不設限 PF 2.11；10~20 檔間表現平坦，取中間值。
# 名額有限時依夏普排序，也讓弱勢前半段（2024-01~2025-05）平均報酬由 -0.85% 轉正。
MAX_CONCURRENT = 12

# 「我的持倉」分頁（使用者實際買進）的出場：停利／停損／最長持有交易日，對應引擎的 TP15_SL15。
# 使用者 2026-12-24 指定用行動清單回測勝率最高者：近 3 年 14 種出場中 TP15_SL15 勝率 33.3%（120 筆）最高，
# 但平均 -7.0%，不是賠最少的（MA5_MA10 勝率 30.1%、平均 -1.8%）。與正式持倉的 HYBRID 無關。
MY_EXIT_TP = 0.15
MY_EXIT_SL = 0.15
MY_EXIT_MAX_HOLD = 60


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
    # 舊報告沒有 cv_max_dd 這個鍵，不檢查；有鍵但值無效則不通過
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


def web_text() -> dict:
    """網頁上的現行規則文字，建置網頁時存成 docs/rules.json。"""
    bias = f'乖離 MA10 ≤ {MAX_BIAS_MA10:g}%'
    return {
        'max_bias_ma10': MAX_BIAS_MA10,
        'dual': (f'BUY 訊號＋CV夏普 ≥ {CV_SHARPE_MIN:g}＋CV勝率 ≥ {CV_WIN_RATE_MIN:.0%}'
                 f'＋CV最大回檔 ≤ {CV_MAX_DD_MAX:.0%}'),
        'bias': bias,
        'gate': (f'大盤站上 MA{TAIEX_MA_DAYS}＋BUY 訊號＋個股多頭排列（收盤＞MA5＞MA20＞MA60）＋{bias}；'
                 f'同時最多持有 {MAX_CONCURRENT} 檔，超額時取 CV夏普 較高者'),
        'exit': (f'收盤跌到進場價 −{PHASE1_SL:.0%} 停損；收盤漲到 +{PROFIT_TRIGGER:.0%} 後改為保護獲利：'
                 f'跌破 MA10、回到 +{PROFIT_FLOOR:.0%}，或 {PHASE2_TIMEOUT} 個交易日沒有新高就賣'),
        # 網頁要拿來計算的數字（docs/assets/trades.js）
        'my_exit': {'id': f'TP{MY_EXIT_TP * 100:.0f}_SL{MY_EXIT_SL * 100:.0f}', 'max_hold': MY_EXIT_MAX_HOLD,
                    'text': (f'收盤漲到買進價 +{MY_EXIT_TP:.0%} 停利、跌到 −{MY_EXIT_SL:.0%} 停損，'
                             f'或抱滿 {MY_EXIT_MAX_HOLD} 個交易日；觸發後下一個交易日開盤賣出')},
        'cost_pct': ROUND_TRIP_COST_PCT,
        'cost': f'個股 {ROUND_TRIP_COST_PCT:g}%、0050 {BENCH_COST_PCT:g}%',
    }
