"""每日掃描 workflow：允許失敗的步驟失敗時，最後一步要讓整次執行標紅。"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_every_tolerated_step_has_id():
    """steps context 只列出有 id 的步驟，漏設 id 就等於失敗沒人知道。"""
    text = (ROOT / '.github/workflows/daily_scan.yml').read_text(encoding='utf-8')
    steps = re.split(r'\n      - (?=name:|uses:)', text)
    tolerated = [s for s in steps if 'continue-on-error: true' in s]
    assert tolerated
    assert [s.splitlines()[0] for s in tolerated if not re.search(r'\n        id: \w', s)] == []


@pytest.mark.parametrize('outcomes, docs_failed, code, shown', [
    ({'scan': 'success', 'weekly': 'skipped'}, '', 0, ''),
    ({'scan': 'success', 'fundamentals': 'failure'}, '', 1, 'fundamentals'),
    ({'scan': 'success'}, 'true', 1, 'build_docs'),
])
def test_run_turns_red_when_any_step_failed(outcomes, docs_failed, code, shown):
    # 比照 GitHub：continue-on-error 的步驟失敗時 outcome=failure、conclusion=success
    ctx = {k: {'outcome': v, 'conclusion': 'success', 'outputs': {}} for k, v in outcomes.items()}
    r = subprocess.run([sys.executable, str(ROOT / 'scripts/check_steps.py')],
                       capture_output=True, text=True,
                       env={**os.environ, 'STEPS': json.dumps(ctx), 'DOCS_FAILED': docs_failed})
    assert r.returncode == code, r.stderr
    assert shown in r.stdout
