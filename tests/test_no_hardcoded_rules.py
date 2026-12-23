"""擋下 scripts/rules.py 以外寫死的門檻（spec 驗收 4）。

同一條規則曾散在每日掃描、回測、三個實驗室與兩個網頁，改了一處其他沒跟上：
首頁說明在族群閘門取消三個月後仍寫著「且所屬族群強勢」。
"""
import ast
import re
import subprocess
from pathlib import Path

import pytest

import rules

ROOT = Path(__file__).resolve().parent.parent

# 不檢查的檔案與原因；第 4 批刪除舊腳本後，對應的列要一起刪掉
EXEMPT = {
    'scripts/rules.py': '規則本身',
    'scripts/paper_trading.py': '正二＋短線模擬交易，規則不同',
    'scripts/sector_rotation_backtest.py': '族群輪動，交易方式不同',
    'scripts/strategies/04_optical_comm_scan.py': '已無法執行（要讀的 03_batch_scan_with_cv.py 不存在）',
    'indicators/stock_analyzer.py': '趨勢評分的級距，不是進場門檻',
    **{f'scripts/{n}.py': '第 4 批刪除' for n in (
        'backtest_combo_search', 'backtest_final_strategy', 'regime_exit_analysis', 'exit_variant_replay',
        'backtest_strategy_compare', 'backtest_ma10', 'check_signals_2026', 'update_tp15_sl15_roi')},
}
NAMES = {n for n in vars(rules) if n.isupper()}
COSTS = {rules.ROUND_TRIP_COST_PCT, rules.BENCH_COST_PCT,
         round(rules.ROUND_TRIP_COST_PCT / 100, 6), round(rules.BENCH_COST_PCT / 100, 6)}
GATE_FIELD = re.compile(r'cv_sharpe|cv_win_rate|cv_max_dd|\bsharpe\b|\bwin\b|\bdd\b|bias|ma10')
GATE_VALUES = {rules.CV_SHARPE_MIN, rules.CV_WIN_RATE_MIN, rules.CV_MAX_DD_MAX,
               rules.MAX_BIAS_MA10, rules.MAX_BIAS_MA10 / 100}


def _number(node):
    ok = isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)
    return node.value if ok else None


def hardcoded(source):
    """回傳 [(行號, 說明)]：另立同名常數、寫死的成本、拿 CV 或乖離和寫死的門檻比較。"""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and _number(node.value) is not None:
            found += [(node.lineno, f'另立常數 {t.id}') for t in node.targets
                      if isinstance(t, ast.Name) and t.id in NAMES]
        elif isinstance(node, ast.arguments):
            args = node.posonlyargs + node.args
            pairs = list(zip(args[len(args) - len(node.defaults):], node.defaults))
            pairs += [(a, d) for a, d in zip(node.kwonlyargs, node.kw_defaults) if d is not None]
            found += [(d.lineno, f'參數預設值 {a.arg}={d.value}') for a, d in pairs
                      if _number(d) in GATE_VALUES and GATE_FIELD.search(a.arg)]
        elif isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            if (any(_number(s) in GATE_VALUES for s in sides)
                    and any(GATE_FIELD.search(ast.unparse(s)) for s in sides if _number(s) is None)):
                found.append((node.lineno, f'寫死門檻 {ast.unparse(node)}'))
        elif _number(node) in COSTS:
            found.append((node.lineno, f'寫死成本 {node.value}'))
    return found


@pytest.mark.parametrize('code', [
    'MAX_BIAS_MA10 = 2.0',
    "ok = s['cv_sharpe'] >= 0.3",
    "ok = df[(df['cv_max_dd'] <= 0.20)]",
    'ok = (c - ma10) / ma10 * 100 <= 2.0',
    "ok = f['dist_ma10'] <= 0.02",
    'def f(px, max_bias=2.0): pass',
    'net = gross - 0.585',
    'COST = 0.00585',
])
def test_detects(code):
    assert hardcoded(code)


@pytest.mark.parametrize('code', [
    'ok = bias <= rules.MAX_BIAS_MA10', "ok = s['cv_sharpe'] >= 1.0", 'time.sleep(0.3)', "ok = s['cv_sharpe'] < 0"])
def test_ignores(code):
    assert not hardcoded(code)


def test_no_hardcoded_rules():
    files = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', 'scripts/*.py', 'agents/*.py', 'indicators/*.py'],
                           cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    bad = [f'{f}:{line} {why}' for f in files if f not in EXEMPT and (ROOT / f).exists()
           for line, why in hardcoded((ROOT / f).read_text(encoding='utf-8'))]
    assert not bad, '\n門檻請改讀 scripts/rules.py：\n' + '\n'.join(bad)


def test_web_pages_take_rule_text_from_rules_json():
    """網頁的現行規則文字由 docs/rules.json 帶入；提到日期的歷史說明除外。"""
    rule = re.compile(r'CV夏普 ?≥ ?0?\.\d+|CV勝率 ?≥|CV最大回檔 ?≤|乖離 ?MA10 ?≤|上限 ?\d+ ?檔')
    bad = []
    for page in ('index', 'backtest'):
        for i, text in enumerate((ROOT / f'docs/{page}.html').read_text(encoding='utf-8').splitlines(), 1):
            if rule.search(re.sub(r'20\d\d-\d\d-\d\d 起加乖離MA10≤2%', '', text)):
                bad.append(f'docs/{page}.html:{i} {text.strip()[:80]}')
    assert not bad, '\n' + '\n'.join(bad)
