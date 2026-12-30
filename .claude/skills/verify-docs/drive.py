"""在真的瀏覽器操作 docs/ 網頁並留下證據。用法見同資料夾的 SKILL.md。"""
import argparse
import functools
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import Error, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
TIMEOUT_MS = 8_000


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class FakeBackend:
    """代替 Apps Script：真的那個會讀出使用者的自選清單，也會寫入試算表、觸發 GitHub Actions。"""

    def __init__(self):
        self.ids = ['2330', '2454']
        self.writes = []

    def reply(self, request):
        if request.method == 'GET':
            return {'stocks': [{'id': i, 'name': i} for i in self.ids]}
        body = json.loads(request.post_data)
        self.writes.append(body)
        action, stock = body['action'], body.get('id')
        if action == 'add':
            if stock in self.ids:
                return {'error': 'duplicate'}
            self.ids.append(stock)
            return {'ok': True, 'id': stock, 'name': stock}
        if action == 'remove':
            if stock not in self.ids:
                return {'error': 'not_found'}
            self.ids.remove(stock)
        return {'ok': True}


def git(*args):
    return subprocess.run(['git', '-C', ROOT, *args], capture_output=True, text=True, check=True).stdout.strip()


def build_info():
    return {'root': str(ROOT), 'branch': git('branch', '--show-current'), 'commit': git('rev-parse', '--short', 'HEAD'),
            'docs_changes': git('status', '--short', '--', 'docs').splitlines()}


def launch(playwright):
    try:
        return playwright.chromium.launch()
    except Error:
        # 本機的 playwright 沒有對應版本的 Chromium，改用已安裝的 Chrome（獨立的空白設定檔）
        return playwright.chromium.launch(channel='chrome')


def see(locator):
    locator.wait_for(state='visible')
    locator.scroll_into_view_if_needed()


def do_step(page, step, out, backend):
    verb, _, rest = step.partition(':')
    target, _, value = rest.partition('=>')
    if verb == 'shot':
        page.screenshot(path=out / f'{target}.png')
        (out / f'{target}.aria.txt').write_text(page.locator('body').aria_snapshot(), encoding='utf-8')
        return
    if verb == 'wrote':
        if not any(w['action'] == target and value in json.dumps(w) for w in backend.writes):
            raise AssertionError(f'後端沒有收到 {target} {value}，實際收到 {backend.writes}')
        return
    found = page.locator(target)
    if value and verb == 'see':
        found = found.filter(has_text=value)
    actions = {
        'click': lambda: found.first.click(),
        'fill': lambda: found.first.fill(value),
        'press': lambda: found.first.press(value),
        'select': lambda: found.first.select_option(value),
        'see': lambda: see(found.first),
        'gone': lambda: found.first.wait_for(state='hidden'),
    }
    actions[verb]()


def run(args):
    out = ROOT / 'logs' / 'verify' / f'{time.strftime("%Y%m%d-%H%M%S")}-{args.name}'
    out.mkdir(parents=True)
    backend, problems, steps = FakeBackend(), [], []

    server = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(ROOT / 'docs')))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}/'

    def guard(route):
        request = route.request
        if request.url.startswith(base):
            route.continue_()
        elif request.url.startswith('https://script.google.com/'):
            route.fulfill(json=backend.reply(request), headers={'access-control-allow-origin': '*'})
        elif request.method in ('GET', 'HEAD'):
            route.continue_()
        else:
            problems.append(f'擋下對外寫入 {request.method} {request.url}')
            route.abort()

    with sync_playwright() as playwright:
        browser = launch(playwright)
        context = browser.new_context(viewport={'width': 1280, 'height': 900}, device_scale_factor=2)
        context.set_default_timeout(TIMEOUT_MS)
        # 攔截與監聽都掛在 context 上，另開的分頁才涵蓋得到
        context.route('**/*', guard)
        context.on('dialog', lambda d: d.accept())
        context.on('weberror', lambda e: problems.append(f'頁面錯誤 {e.error}'))
        context.on('console', lambda m: m.type == 'error' and problems.append(f'console {m.text} {m.location.get("url", "")}'))
        context.on('response', lambda r: r.status >= 400 and problems.append(f'HTTP {r.status} {r.url}'))
        page = context.new_page()
        try:
            for step in [f'open:{args.page}', *args.steps, 'settle', 'shot:final']:
                try:
                    if step.startswith('open:'):
                        page.goto(base + args.page)
                    elif step == 'settle':
                        for opened in context.pages:
                            opened.wait_for_load_state('networkidle')
                    else:
                        do_step(page, step, out, backend)
                    steps.append(f'ok   {step}')
                except (Error, AssertionError, KeyError) as error:
                    steps.append(f'FAIL {step}：{str(error).splitlines()[0]}')
                    page.screenshot(path=out / 'failure.png')
                    break
        finally:
            browser.close()
            server.shutdown()

    unexpected = [p for p in problems if not any(a in p for a in args.allow)]
    passed = not unexpected and steps[-1].startswith('ok')
    report = {'passed': passed, 'page': args.page, **build_info(), 'steps': steps,
              'problems': unexpected, 'allowed': [p for p in problems if p not in unexpected],
              'backend_writes': backend.writes}
    (out / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(*steps, *(f'問題 {p}' for p in unexpected), f'{"PASS" if passed else "FAIL"} {out}', sep='\n')
    return passed


def doctor(_args):
    print(json.dumps(build_info(), ensure_ascii=False, indent=2))
    dates = json.loads((ROOT / 'docs' / 'dates.json').read_text(encoding='utf-8'))
    with sync_playwright() as playwright:
        browser = launch(playwright)
        print(f'最新兩個資料日 {dates[0]}、{dates[1]}｜瀏覽器 {browser.version}｜可以開始')
        browser.close()
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    commands.add_parser('doctor').set_defaults(call=doctor)
    runner = commands.add_parser('run')
    runner.add_argument('name', help='證據資料夾名稱')
    runner.add_argument('page', help='docs/ 底下的路徑，可帶 ?查詢 與 #錨點')
    runner.add_argument('steps', nargs='*', help='動詞:選擇器=>值')
    runner.add_argument('--allow', action='append', default=[], help='預期會出現的問題，填其中一段文字')
    runner.set_defaults(call=run)
    args = parser.parse_args()
    sys.exit(0 if args.call(args) else 1)


if __name__ == '__main__':
    main()
