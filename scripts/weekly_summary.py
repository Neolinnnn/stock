"""
週報生成（當週最後一個交易日，由 daily_scan workflow 觸發）

先對帳、再看下週：
  一句結論 → 上週名單對帳 → 族群本週漲跌 → 下週看什麼 → 本月名單累計 → 持倉動態 → 週評（Gemini）

數字全部由 daily_reports/*/summary.json 的收盤價算出，同一份 dict 寫進 weekly.json、
docs/weekly.json、weekly.md 與 Notion，各處不另外計算。股價為未還原價，除息當週略為偏低。

用法：
  python scripts/weekly_summary.py
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import rules

ROOT = Path(__file__).parent.parent
LOOKBACK_DAYS = 60            # 足夠涵蓋整個月，以及隔著春節連假的前兩個交易週
DAY_LIMIT = (0.89, 1.11)      # 相鄰交易日超出漲跌停（±10%，留檔位誤差）視為分割或大額除權


# ── 讀取與日期 ────────────────────────────────────────────────────────────────

def load_reports(today, base_dir=None):
    """讀 today 以前 LOOKBACK_DAYS 天的每日報告，由舊到新。"""
    base_dir = base_dir or ROOT / 'daily_reports'
    out = []
    for i in range(LOOKBACK_DAYS, -1, -1):
        p = base_dir / f'{today - timedelta(days=i):%Y%m%d}' / 'summary.json'
        if p.exists():
            out.append(json.loads(p.read_text(encoding='utf-8')))
    return out


def _iso(d):
    return f'{d[:4]}-{d[4:6]}-{d[6:]}'


def _split_weeks(reports):
    """依 ISO 週分組（跨年週與第 53 週都算同一週），由舊到新。"""
    weeks = {}
    for r in reports:
        weeks.setdefault(datetime.strptime(r['date'], '%Y%m%d').isocalendar()[:2], []).append(r)
    return list(weeks.values())


# ── 漲跌計算 ──────────────────────────────────────────────────────────────────

def _prices(report):
    return {s['id']: s['price'] for sec in report['sectors'].values() for s in sec['stocks']
            if isinstance(s.get('price'), (int, float)) and s['price'] > 0}


def _change(prices, sid, start, end):
    """prices[start] → prices[end] 的漲跌幅（%）；當日無價則往前找最近一日。

    回傳 (漲跌幅, 是否疑似分割)；沒有價格或疑似分割時漲跌幅為 None。
    """
    first = next((i for i in range(start, -1, -1) if sid in prices[i]), None)
    if first is None:
        return None, False
    days = [i for i in range(first, end + 1) if sid in prices[i]]
    for a, b in zip(days, days[1:]):
        ratio = prices[b][sid] / prices[a][sid]
        if not DAY_LIMIT[0] ** (b - a) <= ratio <= DAY_LIMIT[1] ** (b - a):
            return None, True
    return (prices[days[-1]][sid] / prices[first][sid] - 1) * 100, False


def _index_change(reports, start, end, key='加權指數'):
    a, b = ((reports[i].get('market') or {}).get(key) for i in (start, end))
    return (b / a - 1) * 100 if a and b else None


def _round(v, n=2):
    return None if v is None else round(v, n)


def _mean(values):
    return sum(values) / len(values) if values else None


def _sector_returns(prices, sectors, start, end):
    """{族群: 成分股平均漲跌幅}；沒有可用個股的族群不列。"""
    out = {}
    for name, data in sectors.items():
        rets = [r for s in data['stocks'] if (r := _change(prices, s['id'], start, end)[0]) is not None]
        if rets:
            out[name] = _mean(rets)
    return out


def _versus_market(rows):
    """名單統計。rows 的 ret／mkt 為未四捨五入值，None 表示沒有結果或缺大盤。"""
    done = [r for r in rows if r['ret'] is not None]
    pairs = [(r['ret'], r['mkt']) for r in done if r['mkt'] is not None]
    comparable = bool(pairs) and len(pairs) == len(done)
    avg, mkt = _mean([r['ret'] for r in done]), _mean([m for _, m in pairs]) if comparable else None
    return {
        'avg_pct': _round(avg), 'market_avg_pct': _round(mkt),
        'diff_pct': _round(avg - mkt) if comparable else None,
        'beat': sum(r > m for r, m in pairs) if comparable else None,
    }


def _public(row):
    """輸出用的列：四捨五入，並補上和大盤的差距。"""
    ret, mkt = row.pop('ret'), row.pop('mkt')
    return {**row, 'ret_pct': _round(ret),
            'diff_pct': _round(ret - mkt) if ret is not None and mkt is not None else None}


def _track_list(reports, prices, listed, starts, end):
    """把入選名單換算成漲跌與大盤比較。starts[代號] = 起算日的索引。"""
    rows, excluded = [], []
    for sid, q in listed.items():
        start = starts[sid]
        ret, split = _change(prices, sid, start, end) if start < end else (None, False)
        if split:
            excluded.append(f"{sid} {q['name']}")
            continue
        rows.append({'id': sid, 'name': q['name'], 'sector': q.get('sector', ''),
                     'date': _iso(reports[start]['date']), 'ret': ret,
                     'mkt': _index_change(reports, start, end)})
    stats = _versus_market(rows)
    rows = sorted(map(_public, rows), key=lambda r: (r['ret_pct'] is None, -(r['ret_pct'] or 0)))
    return {'count': len(rows), **stats, 'rows': rows, 'excluded': excluded}


# ── 持倉與下週條件 ────────────────────────────────────────────────────────────

def _positions(week, last_prices):
    """本週進出場與期末持倉。掛單與隔日成交是同一筆進場，只列一次。"""
    entries, exits, seen = [], [], set()
    for r in week:
        pos = r.get('positions') or {}
        for e in pos.get('new_entries', []):
            row = {'id': e['id'], 'name': e['name'], 'entry_price': e.get('entry_price'), 'date': _iso(r['date'])}
            pending = next((i for i, x in enumerate(entries)
                            if x['id'] == e['id'] and x['entry_price'] is None), None)
            if pending is None:
                entries.append(row)
            else:
                entries[pending] = row
        for x in pos.get('new_exits', []):
            if (x['id'], r['date']) in seen:
                continue
            seen.add((x['id'], r['date']))
            row = {'id': x['id'], 'name': x['name'], 'return_pct': x.get('return_pct'),
                   'exit_reason': x.get('exit_reason', ''), 'date': _iso(r['date']),
                   **({'pending': True} if x.get('status') == 'pending_exit' else {})}
            pending = next((i for i, e in enumerate(exits) if e['id'] == x['id'] and e.get('pending')), None)
            if pending is None:
                exits.append(row)
            else:
                exits[pending] = row
    holding = {}
    for p in (week[-1].get('positions') or {}).get('holding', []):
        price, entry = last_prices.get(p['id']), p.get('entry_price')
        holding[p['id'], p.get('signal_date')] = {
            'id': p['id'], 'name': p['name'], 'entry_price': entry, 'price': price,
            'pnl_pct': _round((price / entry - 1) * 100) if price and entry else None,
            'phase': p.get('phase'), 'days_since_high': p.get('days_since_high')}
    return {'entries': entries, 'exits': exits, 'holding': list(holding.values())}


def fmt_price(v):
    return '—' if v is None else f'{v:,.0f}' if v >= 1000 else f'{v:,.1f}' if v >= 100 else f'{v:,.2f}'


def _watch(last, holding):
    """下週規則會動作的條件。只列條件，不預測漲跌。"""
    pos = last.get('positions') or {}
    close, ma60 = (last.get('market') or {}).get('加權指數'), pos.get('taiex_ma60')
    if not close or not ma60:
        market = '資料缺漏，補齊前正式持倉不會新買'
    elif pos.get('taiex_bull'):
        market = f'收盤跌破 {ma60:,.0f}（60 日均線，目前高 {(close / ma60 - 1) * 100:.1f}%），正式持倉就暫停新買'
    else:
        market = f'收盤站回 {ma60:,.0f}（60 日均線，還差 {(ma60 / close - 1) * 100:.1f}%），正式持倉才會恢復新買'
    lines = [{'label': '大盤', 'text': market}]
    for h in holding:
        e = h['entry_price']
        if not e:
            continue
        if h['phase'] == 2:
            text = (f'收盤跌到 {fmt_price(e * (1 + rules.PROFIT_FLOOR))}、跌破 10 日均線，'
                    f'或 {rules.PHASE2_TIMEOUT} 個交易日沒有新高（目前 {h["days_since_high"]} 天）就出場')
        else:
            text = (f'收盤跌到 {fmt_price(e * (1 - rules.PHASE1_SL))} 停損；'
                    f'漲到 {fmt_price(e * (1 + rules.PROFIT_TRIGGER))} 改為保護獲利')
        lines.append({'label': f"{h['name']}（持有中）", 'text': text})

    ma10 = {s['id']: s.get('ma10') for sec in last['sectors'].values() for s in sec['stocks']}
    pullback = [{'id': q['id'], 'name': q['name'], 'price': q['price'], 'bias_ma10': q['bias_ma10'],
                 'need_price': _round(ma10[q['id']] * (1 + rules.MAX_BIAS_MA10 / 100))}
                for q in last.get('dual_filter', []) if not q.get('passes_bias') and ma10.get(q['id'])]
    pullback.sort(key=lambda q: q['bias_ma10'])
    if pullback:
        lines.append({'label': f'等回檔的 {len(pullback)} 檔', 'text': '其他條件都符合，只是股價離 10 日均線太遠'})
    return {'lines': lines, 'pullback': pullback}


# ── 組裝 ──────────────────────────────────────────────────────────────────────

def _move(v):
    return f"{'漲' if v >= 0 else '跌'} {abs(v):.1f}%"


def _measured(block):
    """名單裡已有漲跌結果的檔數；剛入選或缺價的還沒有，不算進「N 檔平均」。"""
    return sum(r['ret_pct'] is not None for r in block['rows'])


def _headline(market_pct, last):
    if not _measured(last):
        return f"{f'大盤{_move(market_pct)}，' if market_pct is not None else ''}上週{'名單尚無結果' if last['count'] else '沒有入選個股'}"
    if last['beat'] is None:
        return f"上週名單平均{_move(last['avg_pct'])}（缺大盤資料，無法比較）"
    return (f"大盤{_move(market_pct)}，上週名單平均{_move(last['avg_pct'])}，"
            f"{_measured(last)} 檔裡 {last['beat']} 檔贏大盤")


def build_weekly(reports):
    """由每日報告（由舊到新，最後一份所在的週即本週）算出整份週報。"""
    weeks = _split_weeks(reports)
    week, last = weeks[-1], reports[-1]
    prices = [_prices(r) for r in reports]
    end = len(reports) - 1
    base = end - len(week)                       # 上週最後一個交易日；-1 表示沒有更早的報告

    # 上週名單：上週任一天入選者，從上週最後收盤起算
    prev_week = weeks[-2] if base >= 0 else []
    listed = {}
    for r in prev_week:
        for q in r.get('qualified', []):
            listed.setdefault(q['id'], q)
    last_list = _track_list(reports, prices, listed, dict.fromkeys(listed, base), end)
    last_list['range'] = [_iso(prev_week[0]['date']), _iso(prev_week[-1]['date'])] if prev_week else None

    # 族群本週漲跌與名次升降（以目前成分股計算兩週，名次才可比）
    market_pct = _index_change(reports, base, end) if base >= 0 else None
    now = _sector_returns(prices, last['sectors'], base, end) if base >= 0 else {}
    prev_base = base - len(prev_week)
    before = _sector_returns(prices, last['sectors'], prev_base, base) if prev_base >= 0 else {}
    rank_before = {k: i for i, k in enumerate(sorted(before, key=before.get, reverse=True))}
    sectors = [{'sector': k, 'ret_pct': _round(now[k]),
                'beat': now[k] > market_pct if market_pct is not None else None,
                'rank_change': rank_before[k] - i if k in rank_before else None}
               for i, k in enumerate(sorted(now, key=now.get, reverse=True))]

    # 本月名單：從各自首次入選日的收盤起算
    listed, starts = {}, {}
    for i, r in enumerate(reports):
        if r['date'][:6] == last['date'][:6]:
            for q in r.get('qualified', []):
                listed.setdefault(q['id'], q)
                starts.setdefault(q['id'], i)
    month = _track_list(reports, prices, listed, starts, end)

    positions = _positions(week, prices[-1])
    market, pos = last.get('market') or {}, last.get('positions') or {}
    close, ma60 = market.get('加權指數'), pos.get('taiex_ma60')
    if close and ma60:
        side = '上方' if close > ma60 else '下方'
        subline = (f'大盤在 60 日均線{side} {abs(close / ma60 - 1) * 100:.1f}%，'
                   f"正式持倉{'可以' if pos.get('taiex_bull') else '暫停'}新買。")
    else:
        subline = ''
    # 文字先組好放進資料，網頁、weekly.md、Notion 直接顯示，不各寫各的
    last_list['note'], month['note'] = _list_note(last_list, '上週'), _list_note(month, '本月')
    positions['lines'] = _position_lines(positions)
    return {
        'week_start': _iso(week[0]['date']), 'week_ending': _iso(last['date']), 'days_covered': len(week),
        'headline': _headline(market_pct, last_list), 'subline': subline,
        'market': {'taiex_close': close, 'taiex_week_pct': _round(market_pct),
                   'otc_close': market.get('櫃買指數'),
                   'otc_week_pct': _round(_index_change(reports, base, end, '櫃買指數')) if base >= 0 else None},
        'last_list': last_list, 'sectors': sectors, 'watch': _watch(last, positions['holding']),
        'month': month, 'positions': positions, 'narrative': '',
    }


# ── 週評（Gemini）─────────────────────────────────────────────────────────────

def make_writer():
    sys.path.insert(0, str(ROOT))
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')
    except ImportError:
        pass                                     # CI 直接用環境變數，不需要 dotenv
    from gemini_writer import GeminiWriter
    return GeminiWriter()


def generate_narrative(writer, weekly):
    """3 句以內的解讀；失敗回傳空字串，頁面不顯示週評。"""
    data = {k: weekly[k] for k in ('headline', 'subline', 'market', 'sectors', 'last_list', 'month')}
    extra = ('只寫一段、最多 3 句，說明「反彈或下跌集中在哪些族群」與「名單贏或輸大盤的可能原因」。'
             'ret_pct 是漲跌幅（%），diff_pct 是和大盤的差距（百分點），beat 是贏大盤，兩者不可混用。'
             '結論與數字已列在頁面上，不要重抄；不推薦個股、不預測下週漲跌、不使用標題與開場白。'
             '只能根據資料內容，資料沒有的原因不要猜。')
    try:
        return writer.generate(task='weekly_report',
                               context={'date': weekly['week_ending'], 'data': data, 'extra': extra}).strip()
    except Exception as e:
        print(f'   ⚠ Gemini 週評生成失敗，略過：{e}')
        return ''


# ── 輸出 ──────────────────────────────────────────────────────────────────────

def pct(v, unit='%'):
    return '—' if v is None else f'{v:+.2f}{unit}'


def _list_note(block, what):
    """名單的一行摘要。"""
    if not block['count']:
        return f'{what}沒有入選個股'
    done = _measured(block)
    if not done:
        return f"{block['count']} 檔剛入選，尚無結果"
    text = f"{done} 檔平均 {pct(block['avg_pct'])}"
    if block['beat'] is not None:
        text += (f"，同期大盤 {pct(block['market_avg_pct'])}，差距 {pct(block['diff_pct'], ' 個百分點')}；"
                 f"{block['beat']} 檔贏大盤")
    if done < block['count']:
        text += f"。另 {block['count'] - done} 檔尚無結果"
    if block['excluded']:
        text += f"。疑似分割或大額除權，不列入：{'、'.join(block['excluded'])}"
    return text


def _position_lines(positions):
    """持倉動態的文字；本週沒有動作也沒有持倉時為空。"""
    lines = [f"進場：{e['id']} {e['name']}（{'待次日成交' if e['entry_price'] is None else fmt_price(e['entry_price'])}）"
             for e in positions['entries']]
    lines += [f"出場：{x['id']} {x['name']}（{'待次日成交，以收盤估 ' if x.get('pending') else ''}{pct(x['return_pct'])}，"
              f"{x['exit_reason']}）" for x in positions['exits']]
    lines += [f"持有：{h['id']} {h['name']}（{pct(h['pnl_pct'])}）" for h in positions['holding']]
    return lines


def render_markdown(w):
    md = [f"# 週報 {w['week_start']}～{w['week_ending']}（{w['days_covered']} 個交易日）\n\n",
          f"**{w['headline']}**\n"]
    if w['subline']:
        md.append(f"\n{w['subline']}\n")
    m = w['market']
    md.append('\n| 指數 | 收盤 | 本週 |\n|---|---|---|\n')
    md.append(f"| 加權指數 | {fmt_price(m['taiex_close'])} | {pct(m['taiex_week_pct'])} |\n")
    if m['otc_close'] is not None:
        md.append(f"| 櫃買指數 | {fmt_price(m['otc_close'])} | {pct(m['otc_week_pct'])} |\n")

    def stock_table(block):
        md.append('\n| 股票 | 族群 | 漲跌 | 比大盤（百分點） |\n|---|---|---|---|\n')
        md.extend(f"| {r['id']} {r['name']} | {r['sector']} | {pct(r['ret_pct'])} | {pct(r['diff_pct'], '')} |\n"
                  for r in block['rows'])

    md.append(f"\n## 上週名單對帳\n\n{w['last_list']['note']}\n")
    if w['last_list']['rows']:
        stock_table(w['last_list'])
    md.append('\n## 族群本週漲跌\n\n')
    if w['sectors']:
        md.append('| 族群 | 本週 | 贏大盤 | 名次變化 |\n|---|---|---|---|\n')
        for s in w['sectors']:
            beat = '—' if s['beat'] is None else '✔' if s['beat'] else ''
            rank = '—' if not s['rank_change'] else f"{'▲' if s['rank_change'] > 0 else '▼'} {abs(s['rank_change'])}"
            md.append(f"| {s['sector']} | {pct(s['ret_pct'])} | {beat} | {rank} |\n")
    else:
        md.append('沒有上週資料可以比較\n')
    md.append('\n## 下週看什麼\n\n')
    md.extend(f"- **{x['label']}**：{x['text']}\n" for x in w['watch']['lines'])
    if w['watch']['pullback']:
        md.append('\n| 股票 | 收盤 | 離均線 | 回到這裡才符合 |\n|---|---|---|---|\n')
        md.extend(f"| {p['id']} {p['name']} | {fmt_price(p['price'])} | {p['bias_ma10']:.1f}% | "
                  f"{fmt_price(p['need_price'])} |\n" for p in w['watch']['pullback'])
    md.append(f"\n## 本月名單累計\n\n{w['month']['note']}\n")
    if w['month']['rows']:
        stock_table(w['month'])
    if w['positions']['lines']:
        md.append('\n## 持倉動態\n\n' + ''.join(f'- {x}\n' for x in w['positions']['lines']))
    if w['narrative']:
        md.append(f"\n## 週評\n\n{w['narrative']}\n")
    return ''.join(md)


def run_weekly_summary(as_of=None, upload_notion=True):
    today = as_of or datetime.now()
    reports = load_reports(today, ROOT / 'daily_reports')
    # 最新報告不在本週（整週休市或掃描失敗）就不產出，避免把上週當成本週
    if not reports or datetime.strptime(reports[-1]['date'], '%Y%m%d').isocalendar()[:2] != today.isocalendar()[:2]:
        print('⚠ 本週沒有每日報告，無法生成週報')
        return None

    weekly = build_weekly(reports)
    try:
        weekly['narrative'] = generate_narrative(make_writer(), weekly)
    except Exception as e:
        print(f'   ⚠ 週評模組載入失敗，略過：{e}')

    out_dir = ROOT / 'daily_reports' / f'weekly_{today:%Y%m%d}'
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(weekly, ensure_ascii=False, indent=2)
    for path in (out_dir / 'weekly.json', ROOT / 'docs' / 'weekly.json'):
        path.write_text(text, encoding='utf-8')
        print(f'   {path}')
    (out_dir / 'weekly.md').write_text(render_markdown(weekly), encoding='utf-8')
    print(f"✅ 週報完成：{weekly['headline']}")

    if upload_notion:
        try:
            from notion_upload import upload_weekly_report
            print(f'   Notion：{upload_weekly_report(weekly)}')
        except Exception as e:
            print(f'   Notion 上傳失敗：{e}')
    return weekly


if __name__ == '__main__':
    run_weekly_summary()
