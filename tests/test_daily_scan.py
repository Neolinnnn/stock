"""daily_scan 的純函式測試（不打網路）。"""
import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
ds = runpy.run_path(str(ROOT / 'scripts' / 'daily_scan.py'), run_name='daily_scan_test')


def test_chip_concentration_converts_lots_to_shares():
    # 法人近5日買超 2,000 張 = 2,000,000 股；5日成交 20,000,000 股 → 10%
    assert ds['chip_concentration'](2000, 20_000_000) == 10.0
    assert ds['chip_concentration'](-500, 10_000_000) == -5.0


def test_chip_concentration_missing_volume():
    assert ds['chip_concentration'](100, None) is None
    assert ds['chip_concentration'](100, 0) is None


def test_indicators_importable_from_scan(tmp_path):
    """模擬 CI 的 `python scripts/daily_scan.py`：sys.path[0] 只有 scripts/，且 cwd 不在 repo。

    在 pytest 行程內測不出來（pytest 已把 repo 根目錄放進 sys.path），故開子行程。
    """
    code = (
        "import runpy, sys\n"
        f"sys.path[0] = {str(ROOT / 'scripts')!r}\n"
        f"runpy.run_path({str(ROOT / 'scripts' / 'daily_scan.py')!r}, run_name='probe')\n"
        "from indicators.chip import chip_tier\n"
        "from indicators.broker import main_force_score\n"
    )
    r = subprocess.run([sys.executable, '-c', code], cwd=tmp_path,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]


def test_suspended_stock_does_not_fill_with_old_bar():
    """停牌個股拿到的是前一根 K 棒，不可當成今日開盤價成交；當日有 K 棒的照常。"""
    gate = {'signal': 'BUY', 'price': 101.0, 'ma5': 100.0, 'ma10': 100.0, 'ma20': 98.0, 'ma60': 95.0, 'open': 100.5}
    summary = {'strong_sectors': [], 'sectors': {'X': {'stocks': [{'id': 'A', 'name': 'A', **gate}, {'id': 'B', 'name': 'B', **gate}]}}}
    results = {'X': [_res('A', '2026-12-24', None), _res('B', '2026-12-23', None)]}
    lookup, gate_buys = ds['positions_input'](summary, results, '2026-12-24', True)
    assert list(lookup) == ['A'] and lookup['A']['open'] == 100.5
    assert [g['id'] for g in gate_buys] == ['A', 'B']


def _res(sid, price_date, chip_date):
    return {'id': sid, 'price_date': price_date,
            'chip': {'date': chip_date, '合計': 1} if chip_date else {}}


def test_freshness_rejects_previous_day_prices():
    # 20261023 案例：K 棒全停在前一日
    res = {'A': [_res(str(i), '2026-10-22', '2026-10-22') for i in range(10)]}
    ok, _ = ds['check_freshness']('2026-10-23', res)
    assert not ok


def test_freshness_rejects_stale_chips():
    # 20261104 案例：K 棒已更新、法人表尚未（77/105 停在前一日）
    res = {'A': [_res(str(i), '2026-11-04', '2026-11-04' if i < 3 else '2026-11-03')
                 for i in range(10)]}
    ok, msg = ds['check_freshness']('2026-11-04', res)
    assert not ok and '法人為當日 3/10' in msg


def test_freshness_tolerates_few_laggards_and_dedupes():
    stocks = [_res(str(i), '2026-11-05', '2026-11-05') for i in range(9)]
    stocks.append(_res('9', '2026-11-04', '2026-11-04'))   # 停牌一檔
    res = {'A': stocks, 'B': [stocks[0], {'id': 'x', 'error': 'boom'}]}
    ok, msg = ds['check_freshness']('2026-11-05', res)
    assert ok and '9/10' in msg


def test_drop_stale_chips_only_clears_old_dates():
    res = {'A': [_res('1', '2026-11-05', '2026-11-05'),
                 dict(_res('2', '2026-11-05', '2026-11-04'), chip_tier='strong')]}
    assert ds['drop_stale_chips']('2026-11-05', res) == 1
    assert res['A'][0]['chip'] and res['A'][1]['chip'] == {}
    assert res['A'][1]['chip_tier'] == 'neutral'


def _row(sid):
    return {'id': sid, 'name': sid, 'price': 100.0, 'rsi': 50.0, 'rsi10': 50.0,
            'ret_20d': 0.01, 'signal': 'HOLD', 'cv_sharpe': 0.1, 'cv_win_rate': 0.3,
            'cv_max_dd': 0.1, 'ma10': 100.0, 'chip': {}}


def test_coverage_counts_stocks_not_sectors():
    # 每族群都有一檔成功，舊算法（以族群計）會是 100%
    res = {'A': [_row('1'), {'id': '2', 'name': '2', 'error': 'x'}],
           'B': [_row('3'), {'id': '4', 'name': '4', 'error': 'x'}],
           'C': [_row('1')]}   # 跨族群重複只計一次
    s = ds['build_summary']('20261111', {}, res, None)
    assert s['scan_coverage'] == 50
    assert s['partial_sectors'] == {'A': 1, 'B': 1}


def test_coverage_zero_when_all_failed():
    res = {'A': [{'id': '1', 'name': '1', 'error': 'x'}]}
    assert ds['build_summary']('20261111', {}, res, None)['scan_coverage'] == 0


def test_chip_lots_truncate_toward_zero(monkeypatch):
    import pandas as pd
    df = pd.DataFrame([
        # 外資兩列合計 -500+(-400) = -900 股 → 0 張（舊算法逐列 //1000 得 -2）
        {'date': '2026-11-05', 'name': 'Foreign_Investor', 'buy': 0, 'sell': 500},
        {'date': '2026-11-05', 'name': 'Foreign_Dealer_Self', 'buy': 0, 'sell': 400},
        {'date': '2026-11-05', 'name': 'Investment_Trust', 'buy': 2500, 'sell': 0},
        {'date': '2026-11-05', 'name': 'Dealer_self', 'buy': 0, 'sell': 1500},
    ])
    # run_path 回傳的是 globals 副本，須改函式實際使用的 __globals__（否則會真的打 FinMind）
    monkeypatch.setitem(ds['fetch_chip_data'].__globals__, '_finmind_fetch',
                        lambda *a, **k: df)
    c = ds['fetch_chip_data']('2330')
    # 自營 -1500 股 → -1 張（向零），外資不會因兩列各自取整變成 -2
    assert (c['外資'], c['投信'], c['自營'], c['合計']) == (0, 2, -1, 1)


def test_summary_keeps_zero_and_drops_nan():
    import json
    import math
    a, b = _row('1'), _row('2')
    a['ret_20d'] = 0.0                       # 持平是有效值，不是缺值
    b['ret_20d'] = None                      # 經 DataFrame 變 NaN
    a['atr14'], b['atr14'] = 3.2, None
    s = ds['build_summary']('20261111', {}, {'A': [a, b]}, None)
    st = {x['id']: x for x in s['sectors']['A']['stocks']}
    assert st['1']['ret_20d'] == 0.0
    assert st['2']['ret_20d'] is None
    assert isinstance(st['2']['atr14'], float) and math.isnan(st['2']['atr14'])
    text = json.dumps(ds['_json_safe'](s))
    assert 'NaN' not in text


def test_summary_stores_open_and_drawdown():
    """回測要用次日開盤成交、重算雙篩選要用最大回檔，隨報告存下。"""
    row = {**_row('1'), 'open': 99.5, 'cv_max_dd': 0.20491}
    st = ds['build_summary']('20261224', {}, {'A': [row]}, None)['sectors']['A']['stocks'][0]
    assert (st['open'], st['cv_max_dd']) == (99.5, 0.2049)


def test_title_mentions_disambiguates_prefix_collision():
    names = {'南亞', '南亞科', '台積電', '日月光投控'}
    m = ds['_title_mentions']
    assert not m('南亞科DRAM報價大漲', '1303', '南亞', names)
    assert m('南亞科DRAM報價大漲', '2408', '南亞科', names)
    assert m('南亞Q3獲利回升', '1303', '南亞', names)
    assert not m('南亞Q3獲利回升', '2408', '南亞科', names)
    assert m('日月光先進封裝擴產', '3711', '日月光投控', names)   # 無撞名仍用前 2 字
    assert m('2330 法說會', '2330', '台積電', names)


def test_title_mentions_ignores_numbers_that_look_like_a_code():
    names = {'旺宏', '晶彩科', '均華'}
    m = ds['_title_mentions']
    assert not m('穆迪估美國每戶家庭多支出2337美元', '2337', '旺宏', names)
    assert not m('力旺(3529)股價拉至漲停，漲停價3535.0元', '3535', '晶彩科', names)
    assert not m('6640億訂單 vs 股價跌六成', '6640', '均華', names)
    assert m('記憶體雙雄(2337-TW)同漲', '2337', '旺宏', names)


def test_search_results_need_the_code_when_the_name_is_a_common_word(monkeypatch):
    """關鍵字搜尋會把「算力成本」配給力成；這類名稱須帶代號。個股端點已由鉅亨標記，不受限。"""
    import time
    now = int(time.time())

    def items(*titles):
        return {'items': {'data': [{'newsId': i, 'title': x, 'publishAt': now - 60} for i, x in enumerate(titles, 1)]}}
    _mock_cnyes(monkeypatch, {'/symbolNews': items(), '/media/api/v1/search?': items(
        'AI長期發展離不開算<mark>力成</mark>本下降', '<mark>力成</mark>(<mark>6239</mark>)11月營收年增')})
    assert [n['title'] for n in ds['fetch_news']('6239', '力成')] == ['力成(6239)11月營收年增']
    _mock_cnyes(monkeypatch, {'/symbolNews': items('力成11月營收91.98億元')})
    assert len(ds['fetch_news']('6239', '力成')) == 1


def test_news_time_is_taipei(monkeypatch):
    import json as _json
    ts = 1762790400   # 2025-11-10 16:00 UTC = 2025-11-11 00:00 台灣
    body = _json.dumps({'items': {'data': [
        {'publishAt': ts, 'title': '台積電 擴產', 'newsId': 1}]}}).encode()

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return body
    import urllib.request
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **k: R())
    real_dt = ds['datetime']

    class FakeDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt.fromtimestamp(ts + 3600, tz)
    monkeypatch.setitem(ds['fetch_news'].__globals__, 'datetime', FakeDT)
    news = ds['fetch_news']('2330', '台積電', days=3)
    assert news and news[0]['datetime'] == '2025-11-11 00:00'


def _mock_cnyes(monkeypatch, routes):
    """依 URL 路徑片段回傳假回應；值為 dict 回 JSON，為 int 拋該 HTTP 錯誤碼。"""
    import io
    import json as _json
    import urllib.error
    import urllib.request
    calls = []

    class R:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return self.body

    def fake_urlopen(req, timeout=None):
        url = req.full_url
        calls.append(url)
        for frag, resp in routes.items():
            if frag in url:
                if isinstance(resp, int):
                    raise urllib.error.HTTPError(url, resp, 'Not Found', {},
                                                 io.BytesIO(b''))
                return R(_json.dumps(resp).encode())
        raise AssertionError(f'未預期的 URL：{url}')
    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    return calls


def _news_stats_delta(fn):
    before = dict(ds['NEWS_STATS'])
    out = fn()
    return out, {k: ds['NEWS_STATS'][k] - before[k] for k in before}


def test_news_uses_symbol_news_endpoint(monkeypatch):
    """主端點為 newslist/TWS:<id>:STOCK/symbolNews（舊 tw_stock_id 已 404）。"""
    import time
    now = int(time.time())
    # symbolNews 實際回應欄位：無 media，標題不一定提到該股
    calls = _mock_cnyes(monkeypatch, {'/symbolNews': {'items': {'data': [
        {'newsId': 11, 'title': '外資近5日賣超個股', 'publishAt': now - 60,
         'categoryName': '台股新聞', 'market': []},
        {'newsId': 12, 'title': '台積電法說會釋利多', 'publishAt': now - 120,
         'categoryName': '台股新聞', 'market': []},
    ]}}})
    news, d = _news_stats_delta(lambda: ds['fetch_news']('2330', '台積電'))
    assert calls == ['https://api.cnyes.com/media/api/v1/newslist/'
                     'TWS:2330:STOCK/symbolNews?limit=10']     # 有結果就不打備援
    assert [n['title'] for n in news] == ['台積電法說會釋利多']
    assert set(news[0]) == {'date', 'datetime', 'title', 'source', 'url'}
    assert news[0]['source'] == '鉅亨網'
    assert news[0]['url'] == 'https://news.cnyes.com/news/id/12'
    assert d['with_news'] == 1 and d['api_items'] == 2 and d['api_failed'] == 0


def test_news_falls_back_to_search_endpoint(monkeypatch):
    """主端點失敗時改打 /media/api/v1/search，其回應格式同為 items.data。"""
    import time
    now = int(time.time())
    calls = _mock_cnyes(monkeypatch, {
        '/symbolNews': 404,
        '/media/api/v1/search?': {'items': {'per_page': 20, 'data': [
            {'newsId': 21, 'title': '鴻海10月營收創同期新高', 'publishAt': now - 60,
             'titleWithKwd': '<mark>鴻海</mark>10月營收', 'content': '...'},
            {'newsId': 22, 'title': '鴻海舊聞', 'publishAt': now - 10 * 86400},
        ]}},
    })
    news, d = _news_stats_delta(lambda: ds['fetch_news']('2317', '鴻海'))
    assert len(calls) == 2 and calls[1].startswith(
        'https://api.cnyes.com/media/api/v1/search?q=2317%20')
    assert [n['url'] for n in news] == ['https://news.cnyes.com/news/id/21']  # 舊聞被時效濾掉
    assert d['with_news'] == 1 and d['api_failed'] == 0


def test_news_both_endpoints_down_counts_api_failed(monkeypatch):
    _mock_cnyes(monkeypatch, {'/symbolNews': 404, '/media/api/v1/search?': 404})
    news, d = _news_stats_delta(lambda: ds['fetch_news']('2330', '台積電'))
    assert news == []
    assert d['api_failed'] == 1 and d['with_news'] == 0 and d['filtered_out'] == 0


def test_scan_cache_fetches_duplicate_stock_once(monkeypatch):
    g = ds['scan_sector'].__globals__
    calls = []

    def fake_analyze(sid, name, hist=None):
        calls.append(sid)
        return {'id': sid, 'name': name, 'signal': 'HOLD', 'rsi': 10}
    monkeypatch.setitem(g, 'analyze_stock', fake_analyze)
    monkeypatch.setitem(g, '_get_history', lambda sid: None)
    monkeypatch.setitem(g, 'fetch_price_stats', lambda sid, hist=None: (None,) * 6)
    monkeypatch.setitem(g, 'fetch_news', lambda *a, **k: [])
    monkeypatch.setitem(g, 'fetch_chip_data', lambda *a, **k: {})
    cache = {}
    a = ds['scan_sector']('封測', {'3711': '日月光投控', '2441': '超豐'}, cache=cache)
    b = ds['scan_sector']('CoPoS封裝', {'3711': '日月光投控'}, cache=cache)
    assert sorted(calls) == ['2441', '3711']
    assert b[0]['id'] == '3711' and b[0] is not a[0]


def test_freshness_ignores_failed_chip_fetch():
    # 額度用盡：一半個股法人抓取失敗（空值），其餘皆為當日 → 不應中止
    res = {'A': [_res(str(i), '2026-11-10', '2026-11-10' if i < 5 else None)
                 for i in range(10)]}
    ok, msg = ds['check_freshness']('2026-11-10', res)
    assert ok and '5/5' in msg and '5 檔抓取失敗' in msg


def test_broker_health_line_reports_total_failure():
    res = {'A': [{'id': '1', 'broker': {'source': None, 'error': 'fetch_failed: HTTPError: 403'}},
                 {'id': '2', 'broker': None}],
           'B': [{'id': '1', 'broker': {'source': None, 'error': 'x'}}]}
    line = ds['broker_health_line'](res)
    assert '0/1 檔成功' in line and '403' in line
    ok = {'A': [{'id': '1', 'broker': {'source': 'histock'}}]}
    assert ds['broker_health_line'](ok) == '🏦 分點抓取：1/1 檔成功'


# ── 當日籌碼摘要 ──────────────────────────────────────────────
# 證交所 BFI82U 2026-12-16 實際回傳（買進、賣出、買賣差額，單位：元）
_BFI82U_20261216 = {'stat': 'OK', 'date': '20261216', 'data': [
    ['自營商(自行買賣)', '13,084,969,034', '13,796,667,456', '-711,698,422'],
    ['自營商(避險)', '6,647,345,249', '2,560,902,614', '4,086,442,635'],
    ['投信', '36,747,188,250', '35,564,987,025', '1,182,201,225'],
    ['外資及陸資(不含外資自營商)', '359,428,404,347', '359,372,740,296', '55,664,051'],
    ['外資自營商', '0', '0', '0'],
    ['合計', '415,907,906,880', '411,295,297,391', '4,612,609,489']]}


def test_market_institutional_parses_twse_and_sums_to_total():
    m = ds['parse_market_institutional'](_BFI82U_20261216, '20261216')
    assert m == {'date': '2026-12-16', '外資': 0.56, '投信': 11.82, '自營': 33.75, '合計': 46.13}


def test_market_institutional_rejects_wrong_date_missing_row_or_mismatch():
    parse = ds['parse_market_institutional']
    assert parse(_BFI82U_20261216, '20261217') == {}          # 不是當日
    assert parse({'stat': '很抱歉，沒有符合條件的資料'}, '20261216') == {}
    rows = _BFI82U_20261216['data']
    missing = {**_BFI82U_20261216, 'data': [r for r in rows if r[0] != '自營商(自行買賣)']}
    assert parse(missing, '20261216') == {}                  # 少一列
    altered = {**_BFI82U_20261216, 'data': [r[:3] + ['1,000'] if r[0] == '投信' else r for r in rows]}
    assert parse(altered, '20261216') == {}                  # 三類相加對不上合計


def _chip_stock(sid, foreign, trust, date='2026-12-16'):
    return {'id': sid, 'name': f'股{sid}',
            'chip': {'date': date, '外資': foreign, '投信': trust} if date else {}}


def _chip_sectors():
    return {
        'A': {'stocks': [_chip_stock('1', 500, -30), _chip_stock('2', -800, 40),
                         _chip_stock('3', 0, 0), _chip_stock('6', 200, -10)]},
        'B': {'stocks': [_chip_stock('1', 500, -30),                    # 跨族群重複，只算一次
                         _chip_stock('4', 900, 10, date='2026-12-15'),  # 非當日，不列入
                         _chip_stock('5', 100, -200, date=None)]},      # 已清空，不列入
    }


def test_chip_summary_ranks_foreign_and_trust_separately():
    cs = ds['build_chip_summary'](_chip_sectors(), {}, '2026-12-16', top=1)
    assert cs['n_tracked'] == 4
    f, t = cs['tracked']['外資'], cs['tracked']['投信']
    assert f['buy'] == [{'id': '1', 'name': '股1', 'sector': 'A', 'lots': 500}]   # 只取前 1
    assert [r['id'] for r in f['sell']] == ['2']
    assert (f['n_buy'], f['n_sell']) == (2, 1)                 # 0 張不算買也不算賣
    assert [r['id'] for r in t['buy']] == ['2'] and [r['id'] for r in t['sell']] == ['1']
    assert (t['n_buy'], t['n_sell']) == (1, 2)


def test_chip_summary_markdown_shows_market_and_both_rankings():
    cs = ds['build_chip_summary'](
        _chip_sectors(), ds['parse_market_institutional'](_BFI82U_20261216, '20261216'), '2026-12-16')
    md = ''.join(ds['chip_summary_markdown'](cs))
    assert '外資 +0.56｜投信 +11.82｜自營 +33.75｜合計 +46.13' in md
    assert '外資買超前 2（張）：股1 +500、股6 +200' in md
    assert '投信賣超前 2（張）：股1 -30、股6 -10' in md
    assert '證交所資料未取得' in ''.join(ds['chip_summary_markdown']({**cs, 'market': {}}))
    assert ds['chip_summary_markdown'](None) == []              # 舊報告不加段落
    s = ds['build_summary']('20261216', {}, {'A': [_row('1')]}, None)
    assert '## 當日籌碼' not in ds['summary_to_markdown'](s)
    s['chip_summary'] = cs
    assert '## 當日籌碼' in ds['summary_to_markdown'](s)


def _long_target(monkeypatch, pe):
    """本益比全年持平在 pe 時的長期目標價。"""
    import types
    import pandas as pd
    px = [100.0 + (i % 2) for i in range(60)]
    hist = types.SimpleNamespace(price=px, high=[p + 1 for p in px], low=[p - 1 for p in px])
    fn = ds['fetch_price_stats']
    monkeypatch.setitem(fn.__globals__, '_finmind_fetch',
                        lambda *a, **k: pd.DataFrame({'PER': [pe] * 5, 'PBR': [2.0] * 5}))
    return fn('2330', hist=hist)[3]


def test_long_target_not_raised_by_high_pe(monkeypatch):
    """本益比高低本身不代表成長：估值都在自身中位數時，長期目標應相同。"""
    assert _long_target(monkeypatch, 30.0) == _long_target(monkeypatch, 10.0)


def test_unknown_market_blocks_entries(monkeypatch):
    """20261215 案例：大盤資料抓不到時曾被當成多頭而買進；不明就不進場。"""
    import pandas as pd
    from rules import passes_gate
    stock = {'signal': 'BUY', 'price': 100, 'ma5': 99, 'ma10': 99, 'ma20': 95, 'ma60': 90}
    assert passes_gate(stock, True)
    fn = ds['fetch_taiex_ma60']

    def boom(*a, **k):
        raise RuntimeError('額度用完')
    for fetch in (boom, lambda *a, **k: None, lambda *a, **k: pd.DataFrame({'close': [1.0] * 59})):
        monkeypatch.setitem(fn.__globals__, '_finmind_fetch', fetch)
        assert fn() == (None, None, None)
        assert passes_gate(stock, fn()[2]) is False


def test_market_label_distinguishes_unknown_from_bear():
    from position_tracker import market_label
    assert (market_label(True), market_label(False)) == ('多頭', '空頭')
    assert '資料缺漏' in market_label(None)


def test_breakout_scan_closed_when_market_unknown(monkeypatch):
    import breakout_scan
    monkeypatch.setattr(breakout_scan, '_finmind_fetch', lambda *a, **k: None)
    assert not breakout_scan._taiex_bull()


def _boom(*a, **k):
    raise RuntimeError('額度用完')


def test_chip_failure_prints_reason(monkeypatch, capsys):
    fn = ds['fetch_chip_data']
    monkeypatch.setitem(fn.__globals__, '_finmind_fetch', _boom)
    assert fn('2330') == {}
    out = capsys.readouterr().out
    assert '2330' in out and '額度用完' in out


def test_market_overview_failure_prints_reason(monkeypatch, capsys):
    fn = ds['fetch_market_overview']
    monkeypatch.setitem(fn.__globals__, '_finmind_fetch', _boom)
    assert fn() == {'加權指數': None, '漲跌幅': None, '櫃買指數': None, '櫃買漲跌幅': None}
    out = capsys.readouterr().out
    assert '加權指數' in out and '櫃買指數' in out and '額度用完' in out


def test_valuation_fallback_prints_reason(monkeypatch, capsys):
    """本益比抓不到時目標價改用純技術算法，數字看起來正常，須印出才看得出來。"""
    import types
    px = [100.0 + (i % 2) for i in range(60)]
    hist = types.SimpleNamespace(price=px, high=[p + 1 for p in px], low=[p - 1 for p in px])
    fn = ds['fetch_price_stats']
    monkeypatch.setitem(fn.__globals__, '_finmind_fetch', _boom)
    assert fn('2330', hist=hist)[2] == round(101.0 * 1.03, 1)   # 60 日高 × 1.03
    out = capsys.readouterr().out
    assert '2330' in out and '額度用完' in out


def test_price_stats_failure_prints_reason(capsys):
    assert ds['fetch_price_stats']('2330', hist=object()) == (None,) * 6
    assert '2330' in capsys.readouterr().out


def test_history_failure_prints_reason_and_scan_continues(monkeypatch, capsys):
    fn = ds['scan_sector']
    g = fn.__globals__
    monkeypatch.setitem(g, '_get_history', _boom)
    monkeypatch.setitem(g, 'analyze_stock', lambda sid, name, hist=None: {'id': sid, 'hist': hist})
    monkeypatch.setitem(g, 'fetch_price_stats', lambda sid, hist=None: (None,) * 6)
    monkeypatch.setitem(g, 'fetch_news', lambda *a, **k: [])
    monkeypatch.setitem(g, 'fetch_chip_data', lambda *a, **k: {})
    r = fn('測試', {'2330': '台積電'})[0]
    assert 'error' not in r and r['hist'] is None and r['price_date'] is None
    out = capsys.readouterr().out
    assert '2330' in out and '額度用完' in out
