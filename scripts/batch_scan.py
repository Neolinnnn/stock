"""
台股量化交易 - 範本 #3：多股批次掃描 + 走步前向交叉驗證
Batch Scanner with Walk-Forward Cross-Validation

策略：MA 黃金交叉 + RSI 雙重確認
驗證：時間序列 Walk-Forward CV（5 折）

用法：
    python strategy_templates/03_batch_scan_with_cv.py
"""

import twstock
from twstock import Stock
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings('ignore')


# ── 觀察清單（依族群分散） ───────────────────────────────────────────────────
WATCH_LIST = {
    # AI / 半導體先進製程 & 封裝
    '2330': '台積電',
    '3711': '日月光投控',
    '2303': '聯電',
    '6488': '環球晶',

    # AI 伺服器 ODM / 網通
    '2382': '廣達',
    '2357': '華碩',
    '3231': '緯創',
    '2345': '智邦',

    # 電力 / 散熱 / 基建
    '2308': '台達電',
    '1605': '華新',
    '3017': '奇鋐',

    # 金融（利率 + 殖利率防禦）
    '2881': '富邦金',
    '2882': '國泰金',

    # 傳產強勢 / 分散風險
    '1301': '台塑',
    '2912': '統一超',
    '9910': '豐泰',

    # 光通訊（CPO / 矽光子 / 光收發模組 / 砷化鎵）
    '3450': '聯鈞',
    '4979': '華星光',
    '3363': '上詮',
    '2455': '全新',
    '8086': '宏捷科',
    '3105': '穩懋',
}

# ── 策略參數 ─────────────────────────────────────────────────────────────────
MA_SHORT    = 5
MA_LONG     = 20
RSI_PERIOD  = 5        # 短線 RSI（與主流 5T 一致）
RSI_PERIOD2 = 10       # 中線 RSI
RSI_OVERSOLD   = 35
RSI_OVERBOUGHT = 65
# 趨勢延續 BUY：原規則只認「MA5 上穿 MA20 的那一根」，交叉當日 RSI5 恰好過熱
# 被擋、之後卻沿 MA20 一路續攻的個股（6271 同欣電 2026-08-10 交叉、RSI5=72.2）
# 此後 MA5 未再跌破 MA20，就再也拿不到 BUY。改判「當下狀態」後解除此死角。
# 依 scripts/backtest_signal_lab.py（100 檔族群股、2024-01~2026-09、658 個交易
# 日）：HYBRID 進場閘門軌 33 筆／勝率 63.6%／PF 1.78 → 380 筆／61.6%／PF 2.11；
# 搭配 position_tracker.MAX_CONCURRENT=12 後為 171 筆／64.3%／PF 2.36。
# 追高防線仍由 daily_scan 的乖離 MA10 ≤2% 閘門負責。設 False 即回到原規則。
ENABLE_TREND_CONTINUATION_BUY = True

CV_FOLDS    = 3      # 折數減少，每折測試期更長（更多訊號機會）
DATA_DAYS   = 500    # 取 ~2年資料
INITIAL_CAPITAL = 1_000_000   # 100萬，搭配 5% position sizing 即可交易所有價位
MAX_POSITION_PCT = 0.05       # 單次買入不超過總資產 5%（零股交易）
TRANSACTION_COST = 0.001425   # 單邊手續費（未計證交稅 0.3%）


# ── 計算工具函式 ──────────────────────────────────────────────────────────────

def sma(prices: list, window: int) -> list:
    result = [None] * (window - 1)
    for i in range(window - 1, len(prices)):
        result.append(sum(prices[i - window + 1:i + 1]) / window)
    return result


def calc_rsi(prices: list, period: int = 14) -> list:
    """Wilder's smoothed RSI（與主流股票軟體一致）。"""
    if len(prices) < period + 1:
        return [None] * len(prices)

    changes = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
    gains = [max(c, 0) for c in changes]
    losses = [abs(min(c, 0)) for c in changes]

    # 第一個值用簡單平均初始化
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    rsi = [None] * period   # 第一個值對應 prices[period]
    rs = avg_gain / avg_loss if avg_loss else (100 if avg_gain else 0)
    rsi.append(100 - 100 / (1 + rs))

    # 之後用 Wilder's 平滑法（alpha = 1/period）
    for i in range(period, len(changes)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        rs = avg_gain / avg_loss if avg_loss else (100 if avg_gain else 0)
        rsi.append(100 - 100 / (1 + rs))

    return rsi


def generate_signals(prices, dates, short_ma, long_ma, rsi,
                     rsi_low=RSI_OVERSOLD, rsi_high=RSI_OVERBOUGHT,
                     initial_entry=False):
    """MA 黃金交叉 + RSI 雙重確認信號

    initial_entry=True: 測試期開頭若已在多頭排列 (MA5>MA20 且未超買)，
    視為策略已持倉，直接從第一個有效點進場，避免漏計強趨勢股。
    """
    signals = []

    if initial_entry:
        # 訓練期已按規則進場，測試期開頭若仍在多頭排列 (MA5>MA20) 視為持倉繼承
        # 不再重複過 RSI，因為 RSI 是新進場的過濾條件，不適用於已持有部位
        for i in range(len(prices)):
            if any(v is None for v in [short_ma[i], long_ma[i]]):
                continue
            if short_ma[i] > long_ma[i]:
                signals.append({'date': dates[i], 'price': prices[i], 'signal': 'BUY'})
            break  # 只在第一個有效點判斷一次

    for i in range(1, len(prices)):
        if any(v is None for v in [short_ma[i], short_ma[i-1],
                                    long_ma[i],  long_ma[i-1],
                                    rsi[i]]):
            continue

        ma_cross_up   = short_ma[i-1] <= long_ma[i-1] and short_ma[i] > long_ma[i]
        ma_cross_down = short_ma[i-1] >= long_ma[i-1] and short_ma[i] < long_ma[i]
        rsi_ok_buy    = rsi[i] < rsi_high
        rsi_ok_sell   = rsi[i] > rsi_low

        if ma_cross_up and rsi_ok_buy:
            signals.append({'date': dates[i], 'price': prices[i], 'signal': 'BUY'})
        elif ma_cross_down and rsi_ok_sell:
            signals.append({'date': dates[i], 'price': prices[i], 'signal': 'SELL'})
    return signals


def backtest(signals, initial_capital=INITIAL_CAPITAL, cost=TRANSACTION_COST):
    """零股回測：每次買入 ≤ 總資產 5%，SELL 時全部賣出"""
    capital  = initial_capital
    shares   = 0
    avg_cost = 0.0   # 加權平均持倉成本
    equity   = [initial_capital]
    wins     = 0
    round_trips = 0  # 完整買賣次數（以 SELL 為準）

    for sig in signals:
        price    = sig['price']
        total_eq = capital + shares * price

        if sig['signal'] == 'BUY' and capital > 0:
            # 5% position sizing，零股（最小 1 股）
            num = int(total_eq * MAX_POSITION_PCT / price)
            if num == 0:
                continue
            outflow = num * price * (1 + cost)
            if outflow > capital:          # 資金不足時盡量買
                num = int(capital / (price * (1 + cost)))
                if num == 0:
                    continue
                outflow = num * price * (1 + cost)
            # 更新加權平均成本
            avg_cost = (avg_cost * shares + price * num) / (shares + num)
            capital -= outflow
            shares  += num

        elif sig['signal'] == 'SELL' and shares > 0:
            capital += shares * price * (1 - cost)
            if price > avg_cost:
                wins += 1
            round_trips += 1
            shares   = 0
            avg_cost = 0.0

        equity.append(capital + shares * price)

    final    = equity[-1]
    ret      = (final - initial_capital) / initial_capital
    eq_arr   = np.array(equity)
    peak     = np.maximum.accumulate(eq_arr)
    drawdown = np.max((peak - eq_arr) / np.where(peak == 0, 1, peak))
    # 權益只在交易時點取值，單筆賺 2% 與賺 40% 的夏普相近：此值可分辨賺賠，不能比較賺多賺少。
    # 2026-12-22 以訊號實驗室試過改逐日權益＋證交稅，選股績效無實質差異（12 檔上限每筆
    # +7.08% → +6.86%、PF 2.03 → 2.00），故維持原算法
    rets     = np.diff(eq_arr) / eq_arr[:-1]
    sharpe   = (rets.mean() / rets.std() * np.sqrt(252)) if rets.std() > 0 else 0
    win_rate = wins / round_trips if round_trips > 0 else 0

    return {
        'return':   ret,
        'sharpe':   sharpe,
        'max_dd':   drawdown,
        'win_rate': win_rate,
        'trades':   round_trips,
    }


# ── Walk-Forward 交叉驗證 ─────────────────────────────────────────────────────

def walk_forward_cv(prices, dates, n_folds=CV_FOLDS):
    """
    時間序列走步前向交叉驗證。

    將資料切成 n_folds 段，每次以前段訓練、後段測試，
    確保未來資料不洩漏到訓練期（無 data leakage）。

    返回每折測試期績效的平均與標準差。
    """
    n = len(prices)
    fold_size = n // (n_folds + 1)
    results = []

    for fold in range(1, n_folds + 1):
        train_end = fold * fold_size
        test_end  = train_end + fold_size

        # 訓練期：用來決定參數是否穩定（本範本固定參數，可擴展）
        train_prices = prices[:train_end]
        train_dates  = dates[:train_end]

        # 測試期：評估真實績效
        test_prices = prices[train_end:test_end]
        test_dates  = dates[train_end:test_end]

        if len(test_prices) < MA_LONG + RSI_PERIOD2:
            continue

        s_ma  = sma(test_prices, MA_SHORT)
        l_ma  = sma(test_prices, MA_LONG)
        rsi_v = calc_rsi(test_prices, RSI_PERIOD)

        sigs = generate_signals(test_prices, test_dates, s_ma, l_ma, rsi_v,
                               initial_entry=True)
        if not sigs:
            continue  # 無訊號的 fold 不納入統計

        # 強制在 fold 結束時平倉，確保每個有開倉的 fold 都能完整計算報酬
        sigs.append({'date': test_dates[-1], 'price': test_prices[-1], 'signal': 'SELL'})

        perf = backtest(sigs)
        if perf['trades'] == 0:
            continue  # 有訊號但完全沒成交（如只有 SELL 卻無持倉）

        perf['fold'] = fold
        results.append(perf)

    return results


# ── 單股完整分析 ──────────────────────────────────────────────────────────────

def analyze_stock(stock_id, name, days=DATA_DAYS, hist=None):
    """取得資料、產生當前信號、執行 Walk-Forward CV

    hist：可傳入已抓取的 twstock Stock 物件（含 .price/.date），避免重複抓取；
          為 None 時自行抓取（維持獨立執行 batch_scan 的行為）。
    """
    try:
        if hist is not None:
            stock = hist
        else:
            stock = Stock(stock_id)
            # 回抓 ~14 個月資料，保證 CV 有足夠樣本
            start = datetime.now() - timedelta(days=int(days * 1.6))
            stock.fetch_from(start.year, start.month)
        raw_prices = list(stock.price[-days:])
        raw_dates  = list(stock.date[-days:])
        # twstock 偶爾回傳 None，過濾掉避免 sma/rsi 計算出錯
        pairs  = [(p, d) for p, d in zip(raw_prices, raw_dates) if p is not None]
        prices = [p for p, _ in pairs]
        dates  = [d for _, d in pairs]
    except Exception as e:
        return {'id': stock_id, 'name': name, 'error': str(e)}

    if len(prices) < MA_LONG + RSI_PERIOD2 + 10:
        return {'id': stock_id, 'name': name, 'error': '資料不足'}

    s_ma   = sma(prices, MA_SHORT)
    l_ma   = sma(prices, MA_LONG)
    rsi5_v = calc_rsi(prices, RSI_PERIOD)
    rsi10_v = calc_rsi(prices, RSI_PERIOD2)

    # 當前狀態
    latest_price   = prices[-1]
    latest_short   = s_ma[-1]
    latest_long    = l_ma[-1]
    latest_rsi5    = rsi5_v[-1]
    latest_rsi10   = rsi10_v[-1]

    # 當前信號（最後 5 根，用 RSI-5 確認）
    recent_sigs = generate_signals(prices[-6:], dates[-6:],
                                   s_ma[-6:], l_ma[-6:], rsi5_v[-6:])
    current_signal = recent_sigs[-1]['signal'] if recent_sigs else 'HOLD'
    # BUY 需當下仍為多頭結構（MA5>MA20）。防止「過期 BUY」：黃金交叉後隨即死叉，
    # 但因 RSI 超賣抑制 SELL，暴跌股帶著數日前的舊 BUY 進入雙篩選推薦
    if (current_signal == 'BUY' and latest_short is not None
            and latest_long is not None and latest_short <= latest_long):
        current_signal = 'HOLD'
    # SELL 對稱處理：若最新 MA5 已回升到 MA20 之上（趨勢仍偏多），
    # 視死叉為短暫雜訊，SELL 降為 HOLD，避免主升段股票被洗出假減碼訊號
    if (current_signal == 'SELL' and latest_short is not None
            and latest_long is not None and latest_short > latest_long):
        current_signal = 'HOLD'
    # 趨勢延續 BUY：多頭延續中（MA5>MA20）、未過熱（RSI5<65）、且收盤仍站上 MA5。
    # 不要求近期有黃金交叉——回測驗證此式與「交叉後 MA5 未跌破 MA20」完全等價
    # （65,412 個 bar-day 零差異），因為 MA5>MA20 的區間本來就始於一次黃金交叉。
    if (ENABLE_TREND_CONTINUATION_BUY and current_signal != 'BUY'
            and None not in (latest_short, latest_long, latest_rsi5)
            and latest_short > latest_long
            and latest_rsi5 < RSI_OVERBOUGHT
            and latest_price > latest_short):
        current_signal = 'BUY'

    # Walk-Forward CV
    cv_results = walk_forward_cv(prices, dates, CV_FOLDS)
    if cv_results:
        avg_ret    = np.mean([r['return']   for r in cv_results])
        avg_sharpe = np.mean([r['sharpe']   for r in cv_results])
        avg_dd     = np.mean([r['max_dd']   for r in cv_results])
        avg_wr     = np.mean([r['win_rate'] for r in cv_results])
        std_ret    = np.std( [r['return']   for r in cv_results])
    else:
        avg_ret = avg_sharpe = avg_dd = avg_wr = std_ret = 0

    # CV 夏普 < 0 時降為 HOLD：技術訊號需歷史績效支撐才算有效 BUY
    if current_signal == 'BUY' and avg_sharpe < 0:
        current_signal = 'HOLD'
    # SELL 對稱處理：CV 夏普 > 0（策略近期仍賺錢）時降為 HOLD，避免過早出場
    if current_signal == 'SELL' and avg_sharpe > 0:
        current_signal = 'HOLD'

    return {
        'id':           stock_id,
        'name':         name,
        'price':        latest_price,
        'ma5':          round(latest_short, 2) if latest_short else None,
        'ma20':         round(latest_long,  2) if latest_long  else None,
        'rsi':          round(latest_rsi5,  1) if latest_rsi5  else None,
        'rsi10':        round(latest_rsi10, 1) if latest_rsi10 else None,
        'signal':       current_signal,
        'cv_return':    avg_ret,
        'cv_sharpe':    avg_sharpe,
        'cv_max_dd':    avg_dd,
        'cv_win_rate':  avg_wr,
        'cv_ret_std':   std_ret,      # 越小代表策略越穩定
        'cv_folds':     len(cv_results),
    }


# ── 批次掃描 ─────────────────────────────────────────────────────────────────

def batch_scan(watch_list: dict):
    print(f"\n{'='*70}")
    print(f"  台股批次掃描 + Walk-Forward 交叉驗證（{CV_FOLDS} 折）")
    print(f"  策略：MA({MA_SHORT}/{MA_LONG}) 黃金交叉 + RSI({RSI_PERIOD}) 雙重確認")
    print(f"  掃描時間：{datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*70}\n")

    all_results = []

    for stock_id, name in watch_list.items():
        print(f"  分析中... {stock_id} {name}", end='\r')
        result = analyze_stock(stock_id, name)
        all_results.append(result)

    # ── 結果表格 ──────────────────────────────────────────────────────────────
    ok  = [r for r in all_results if 'error' not in r]
    err = [r for r in all_results if 'error' in r]

    df = pd.DataFrame(ok)
    if df.empty:
        print("沒有可用資料")
        return

    df = df.sort_values('cv_sharpe', ascending=False)

    # 當前信號欄位美化
    signal_map = {'BUY': '★ 買入', 'SELL': '▼ 賣出', 'HOLD': '─ 觀望'}
    df['signal_label'] = df['signal'].map(signal_map)

    # ── 印出完整結果 ──────────────────────────────────────────────────────────
    print(f"\n{'─'*70}")
    print(f"{'代碼':<6}{'名稱':<10}{'現價':>7}{'RSI':>6}{'信號':<8}"
          f"{'CV報酬':>8}{'CV夏普':>8}{'CV勝率':>8}{'最大回撤':>9}{'穩定度':>8}")
    print(f"{'─'*70}")

    for _, r in df.iterrows():
        print(
            f"{r['id']:<6}{r['name']:<10}{r['price']:>7.1f}"
            f"{r['rsi']:>6.1f}{r['signal_label']:<8}"
            f"{r['cv_return']:>8.1%}{r['cv_sharpe']:>8.2f}"
            f"{r['cv_win_rate']:>8.1%}{r['cv_max_dd']:>9.1%}"
            f"{r['cv_ret_std']:>8.3f}"
        )

    print(f"{'─'*70}")
    print("  穩定度 = CV 報酬標準差（越小越穩）")

    # ── 推薦清單 ──────────────────────────────────────────────────────────────
    buy_candidates = df[
        (df['signal'] == 'BUY') &
        (df['cv_sharpe'] >= 0.3) &
        (df['cv_max_dd'] <= 0.20) &
        (df['cv_win_rate'] >= 0.40)
    ]

    print(f"\n{'='*70}")
    print(f"  近期買入候選（符合全部過濾條件）")
    print(f"{'='*70}")

    if buy_candidates.empty:
        print("  目前沒有同時滿足條件的標的，建議持續觀望。")

        # 給出最接近條件的前三名
        near = df[df['signal'] == 'BUY'].head(3)
        if not near.empty:
            print("\n  訊號為 BUY 但 CV 條件未全達標（可留意）：")
            for _, r in near.iterrows():
                print(f"  {r['id']} {r['name']}  夏普={r['cv_sharpe']:.2f}"
                      f"  勝率={r['cv_win_rate']:.1%}  最大回撤={r['cv_max_dd']:.1%}")
    else:
        for _, r in buy_candidates.iterrows():
            print(f"\n  ✅ {r['id']} {r['name']}")
            print(f"     現價={r['price']:.1f}  RSI={r['rsi']:.1f}")
            print(f"     CV 夏普={r['cv_sharpe']:.2f}  CV 勝率={r['cv_win_rate']:.1%}"
                  f"  最大回撤={r['cv_max_dd']:.1%}  穩定度={r['cv_ret_std']:.3f}")

    # ── 錯誤清單 ──────────────────────────────────────────────────────────────
    if err:
        print(f"\n  ⚠ 以下股票資料取得失敗：")
        for r in err:
            print(f"  {r['id']} {r['name']} → {r['error']}")

    print(f"\n{'='*70}\n")
    return df


# ── 主程式 ────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    result_df = batch_scan(WATCH_LIST)

    # 儲存結果到 CSV
    if result_df is not None:
        out_path = 'scan_result.csv'
        result_df.to_csv(out_path, index=False, encoding='utf-8-sig')
        print(f"  結果已儲存至 {out_path}\n")
