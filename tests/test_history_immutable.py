"""擋下事後改寫歷史報告（前視偏差）。

daily_reports/*/summary.json 是回測的訊號來源。a5f7aaf34、adc7426d6 曾以事後資料覆寫兩百多份
舊報告，使回測勝率虛高。舊報告只可新增欄位，不可更動或刪除原有內容。
"""
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TODAY = '20261223'
OLD = {'date': '20260511', 'qualified': [{'id': '2330', 'signal': 'BUY', 'cv_sharpe': 0.4}]}


HOW_TO_FIX = (
    '規則改了只往後生效，請還原舊報告（git checkout origin/main -- <檔案>）。若是更正誤植等正當修改，'
    '在 commit 訊息加一行「更正歷史報告：20260511 20260512 原因」，列出日期並寫明原因'
)
CORRECTION = re.compile(r'^更正歷史報告[:：]((?:[\s,、]*\d{8})+)[\s,、]+\S', re.M)


def changed_paths(old, new, path=''):
    """回傳原有內容被更動或刪除的位置；新增的欄位不算。"""
    if isinstance(old, dict) and isinstance(new, dict):
        return [p for k, v in old.items()
                for p in (changed_paths(v, new[k], f'{path}.{k}') if k in new else [f'{path}.{k}'])]
    # 清單增減項目會改變當天的訊號，視為改寫
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [p for i, (a, b) in enumerate(zip(old, new))
                for p in changed_paths(a, b, f'{path}[{i}]')]
    both_nan = old != old and new != new    # NaN 不等於自己，兩邊都是 NaN 才算沒改
    return [] if old == new or both_nan else [path]


def history_rewrites(root, today):
    """比對工作目錄與 origin/main 的分岔點，回傳被改寫的舊報告。"""
    base = git(root, 'merge-base', 'origin/main', 'HEAD').strip()
    files = git(root, 'diff', '--name-only', '--no-renames', '--diff-filter=MD', base,
                '--', 'daily_reports/*/summary.json').splitlines()
    corrected = {date for dates in CORRECTION.findall(git(root, 'log', '--format=%B', f'{base}..HEAD'))
                 for date in re.findall(r'\d{8}', dates)}
    problems = []
    for name in files:
        date = name.split('/')[1]
        if date >= today or date in corrected:      # 當日重跑可覆蓋當日報告
            continue
        path = root / name
        if not path.exists():
            problems.append(f'{name} 被刪除')
            continue
        changed = changed_paths(json.loads(git(root, 'show', f'{base}:{name}')),
                                json.loads(path.read_text(encoding='utf-8')))
        if changed:
            where = '、'.join(p.lstrip('.') for p in changed[:3])
            problems.append(f'{name} 改了 {len(changed)} 處原有內容：{where}')
    return problems


def git(root, *args):
    return subprocess.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
        cwd=root, stdout=subprocess.PIPE, text=True, encoding='utf-8', check=True,
    ).stdout


def write(root, date, report):
    path = root / 'daily_reports' / date / 'summary.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-q')
    write(tmp_path, '20260511', OLD)
    write(tmp_path, TODAY, OLD)
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'base')
    git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    return tmp_path


def test_changed_value_is_reported(repo):
    # a5f7aaf34：以事後資料重算 CV
    write(repo, '20260511', {**OLD, 'qualified': [{**OLD['qualified'][0], 'cv_sharpe': 1.2}]})
    problems = history_rewrites(repo, TODAY)
    assert len(problems) == 1
    assert '20260511' in problems[0] and 'qualified[0].cv_sharpe' in problems[0]


@pytest.mark.parametrize('report', [
    {**OLD, 'qualified': []},                                           # 刪掉個股
    {**OLD, 'qualified': OLD['qualified'] + [{'id': '2317'}]},          # 補進當天沒有的個股
    {'date': '20260511'},                                               # 刪掉欄位
])
def test_removed_or_inserted_entries_are_reported(repo, report):
    write(repo, '20260511', report)
    assert len(history_rewrites(repo, TODAY)) == 1


def test_deleted_report_is_reported(repo):
    (repo / 'daily_reports/20260511/summary.json').unlink()
    assert history_rewrites(repo, TODAY) == ['daily_reports/20260511/summary.json 被刪除']


def test_committed_rewrite_is_reported(repo):
    write(repo, '20260511', {**OLD, 'date': 'x'})
    git(repo, 'commit', '-qam', '修正歷史資料')
    assert len(history_rewrites(repo, TODAY)) == 1


def test_new_fields_new_reports_and_same_day_rerun_are_allowed(repo):
    # 1ff06d307：舊報告補上 chip_summary，其他欄位未動
    write(repo, '20260511', {**OLD, 'chip_summary': {'n': 1},
                             'qualified': [{**OLD['qualified'][0], 'chip': 5}]})
    write(repo, '20260512', OLD)                    # 補建漏跑的報告
    write(repo, TODAY, {**OLD, 'qualified': []})    # 當日重跑
    assert history_rewrites(repo, TODAY) == []


def test_unchanged_nan_is_not_a_rewrite(repo):
    # 有舊報告含 NaN；NaN != NaN，未處理會把「只新增欄位」誤判為改寫
    write(repo, '20260511', {**OLD, 'rsi': float('nan')})
    git(repo, 'commit', '-qam', 'nan')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    write(repo, '20260511', {**OLD, 'rsi': float('nan'), 'chip': 5})
    assert history_rewrites(repo, TODAY) == []
    for rewritten in (50.0, 'NaN', None):
        write(repo, '20260511', {**OLD, 'rsi': rewritten})
        assert len(history_rewrites(repo, TODAY)) == 1


@pytest.mark.parametrize('line, allowed', [
    ('更正歷史報告：20260511 聯陽代號誤植', True),
    ('更正歷史報告: 20260510、20260511 聯陽代號誤植', True),
    ('更正歷史報告：20260511', False),               # 沒寫原因
    ('更正歷史報告：20260512 聯陽代號誤植', False),   # 日期不符
])
def test_correction_needs_date_and_reason(repo, line, allowed):
    write(repo, '20260511', {**OLD, 'date': 'x'})
    git(repo, 'commit', '-qam', f'data: 更正\n\n{line}')
    assert (history_rewrites(repo, TODAY) == []) is allowed


def test_no_history_rewrite():
    today = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')
    problems = history_rewrites(ROOT, today)
    assert not problems, '\n' + '\n'.join([*problems[:10], f'共 {len(problems)} 份。{HOW_TO_FIX}'])
