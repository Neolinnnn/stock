"""每日掃描 workflow 的最後一步：有步驟失敗就以非 0 結束，讓整次執行標紅。

各步驟設了 continue-on-error，失敗不擋報告發佈，但也因此一路顯示綠燈
（分點資料曾靜默失效三個多月）。發佈完成後才檢查，報告不受影響。

環境變數：STEPS＝toJSON(steps)（只含有設 id 的步驟）；DOCS_FAILED＝網頁資料是否更新失敗。
"""
import json
import os
import sys


def failed_steps(steps: dict) -> list[str]:
    # continue-on-error 的步驟失敗時 conclusion 仍是 success，要看 outcome
    return [k for k, v in steps.items() if v.get('outcome') == 'failure']


if __name__ == '__main__':
    failed = failed_steps(json.loads(os.environ['STEPS']))
    if os.environ.get('DOCS_FAILED') == 'true':
        failed.append('build_docs（網頁停在前一日）')
    if failed:
        print(f"::error::報告已發佈，但這些步驟失敗：{'、'.join(failed)}")
        sys.exit(1)
    print('所有步驟皆成功')
