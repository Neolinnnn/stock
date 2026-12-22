"""擋下「攔截所有例外卻不留原因」的寫法。

同一類錯誤發生過多次：分點與籌碼模組載入失敗四個多月無人察覺、新聞整批歸零一個月、
大盤抓不到時被當成多頭而買進。既有的處數記在 KNOWN_SILENT，只能減少。
"""
import ast
import subprocess
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# 導入本檢查時既有的處數。修掉一處就把數字調低（歸零則刪除該列），不可調高
KNOWN_SILENT = {
    'agents/pipeline.py': 2,
    'app.py': 15,
    'indicators/broker.py': 2,
    'qlib_factors.py': 1,
    'scripts/audit_docs.py': 1,
    'scripts/backtest_combo_search.py': 1,
    'scripts/backtest_strategy_compare.py': 1,
    'scripts/breakout_scan.py': 3,
    'scripts/build_backtest_docs.py': 1,
    'scripts/build_docs.py': 4,
    'scripts/check_signals_2026.py': 1,
    'scripts/datafeed.py': 4,
    'scripts/enrich_product_mix.py': 5,
    'scripts/fundamental_homework.py': 4,
    'scripts/fundamentals_event_update.py': 1,
    'scripts/fundamentals_fetcher.py': 4,
    'scripts/position_tracker.py': 1,
    'scripts/rotation_radar.py': 5,
    'scripts/scan_one_stock.py': 3,
    'scripts/strategies/04_optical_comm_scan.py': 1,
}

HOW_TO_FIX = (
    "改用 `except Exception as e:`，並印出原因（print(f'⚠ ……失敗：{e!r}')）或往上拋；"
    "若只是預期中的格式問題，改攔特定例外（如 ValueError）"
)


def silent_handlers(source):
    """回傳攔截所有例外、卻既不往上拋也沒用到例外內容的 except 行號。"""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ExceptHandler):
            continue
        types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        if not any(t is None or getattr(t, 'id', None) in ('Exception', 'BaseException')
                   for t in types):
            continue
        inner = [x for stmt in node.body for x in ast.walk(stmt)]
        if any(isinstance(x, ast.Raise) for x in inner):
            continue
        if node.name and any(isinstance(x, ast.Name) and x.id == node.name for x in inner):
            continue
        lines.append(node.lineno)
    return sorted(lines)


# 四個真實錯誤修正前的寫法（CI 只抓最新 commit，無法從 git 歷史讀取，故節錄於此）
PAST_BUGS = {
    '5b7e07b60 分點模組載入失敗': """
try:
    from indicators.broker import fetch_broker_top15, main_force_score
except Exception:
    fetch_broker_top15 = None
    main_force_score = None
""",
    'ddb2b879d 新聞抓取失敗': """
def fetch_news(q):
    try:
        return _parse_items(_get(q))
    except Exception:
        return []
""",
    '5b7e07b60 大盤抓不到當成多頭': """
def fetch_taiex_ma60():
    try:
        return _calc(_finmind_fetch('taiwan_stock_daily', stock_id='TAIEX'))
    except Exception:
        return None, None, True
""",
    '2ea08b6d7 分點網站 403': """
def _http_get(url):
    try:
        return urllib.request.urlopen(url).read()
    except Exception:
        return None
""",
}


@pytest.mark.parametrize('source', PAST_BUGS.values(), ids=PAST_BUGS.keys())
def test_catches_past_bugs(source):
    assert len(silent_handlers(source)) == 1


@pytest.mark.parametrize('body', [
    'except:\n    pass',
    'except (ValueError, Exception):\n    pass',
    'except Exception as e:\n    pass',
    'except Exception:\n    x = max(1, 2)',      # 靜靜換成另一種算法
])
def test_catches_other_silent_forms(body):
    assert silent_handlers(f'try:\n    f()\n{body}\n') == [3]


@pytest.mark.parametrize('body', [
    "except Exception as e:\n    print(f'抓取失敗：{e!r}')",
    "except Exception as e:\n    r = {'error': str(e)}",
    'except Exception:\n    raise',
    'except ValueError:\n    pass',
])
def test_allows_reported_or_specific_exceptions(body):
    assert silent_handlers(f'try:\n    f()\n{body}\n') == []


def test_no_new_silent_except():
    # 含尚未 git add 的新檔；core.quotepath=off 讓中文檔名照原樣輸出
    files = subprocess.run(
        ['git', '-c', 'core.quotepath=off', 'ls-files', '--cached', '--others',
         '--exclude-standard', '*.py'],
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8', check=True,
    ).stdout.splitlines()
    found = defaultdict(list)
    for name in files:
        path = ROOT / name
        if name.startswith(('tests/', 'test_examples/')) or not path.exists():
            continue
        lines = silent_handlers(path.read_text(encoding='utf-8'))
        if lines:
            found[name] = lines

    problems = []
    for name in sorted(found.keys() | KNOWN_SILENT.keys()):
        lines, limit = found[name], KNOWN_SILENT.get(name, 0)
        if len(lines) > limit:
            where = '、'.join(f'{name}:{n}' for n in lines)
            problems.append(f'{name} 有 {len(lines)} 處不留原因的 except，上限 {limit}：{where}\n'
                            f'  → {HOW_TO_FIX}')
        elif len(lines) < limit:
            problems.append(f'{name} 已減為 {len(lines)} 處，請把 KNOWN_SILENT 的 {limit} 調低')
    assert not problems, '\n' + '\n'.join(problems)
