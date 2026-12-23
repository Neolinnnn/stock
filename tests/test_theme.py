"""深淺色色票：兩套都要讀得清楚，頁面不可另立色票（spec 驗收 12）。"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
CSS = (ROOT / 'docs/assets/theme.css').read_text(encoding='utf-8')
PAGES = ['index', 'backtest', 'homework', 'laowang', 'radar']


def _tokens(selector):
    body = re.search(re.escape(selector) + r'\{(.*?)\}', CSS, re.S).group(1)
    return dict(re.findall(r'--([\w-]+):([^;]+);', body))


DARK, LIGHT = _tokens(':root'), _tokens(':root[data-theme=light]')


def _luminance(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb)
    return .2126 * r + .7152 * g + .0722 * b


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def test_both_themes_define_the_same_tokens():
    assert set(DARK) == set(LIGHT)


@pytest.mark.parametrize('theme', [DARK, LIGHT], ids=['dark', 'light'])
def test_text_contrast(theme):
    """文字色在頁面、卡片與內嵌底色上的對比至少 4.5:1。"""
    low = [(fg, bg, round(_contrast(theme[fg], theme[bg]), 2))
           for fg in ('text', 'sub', 'up', 'dn', 'green', 'red', 'yellow', 'blue', 'purple')
           for bg in ('bg', 'card', 'inset') if _contrast(theme[fg], theme[bg]) < 4.5]
    assert low == []


@pytest.mark.parametrize('page', PAGES)
def test_pages_use_the_shared_palette(page):
    html = (ROOT / f'docs/{page}.html').read_text(encoding='utf-8')
    assert './assets/theme.css' in html and './assets/theme.js' in html
    assert not re.search(r'--(bg|card|text|green|red)\s*:', html)


def test_agents_page_palette():
    """靜態頁連到共用色票；單檔預覽不在 docs/ 底下，須內嵌。"""
    from agents.build_preview import _render
    data = {'date': '20261223'}
    page = _render(data, None, ['20261223'], back_link=True)
    assert '../assets/theme.css' in page and '../assets/dashboard.css' in page and '← 回主站' in page
    assert not re.search(r'--(bg|card|text|green|red)\s*:', page)
    preview = _render(data, None, ['20261223'], back_link=False)
    assert '../assets/' not in preview and '回主站' not in preview
    assert '--card:#161a22' in preview and '.sdash .quotebar' in preview and 'stock-theme' in preview
