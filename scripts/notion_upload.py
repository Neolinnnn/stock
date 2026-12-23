"""
Notion 上傳模組 - 純文字段落頁面（非資料庫表格）
"""
import os
from pathlib import Path


PARENT_PAGE_ID = '346b36de-a4bc-8188-ab97-f684f47124fc'


def _load_env():
    env_path = Path(__file__).parent.parent / '.env'
    if env_path.exists():
        for line in env_path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip())


def get_notion_client():
    _load_env()
    token = os.environ.get('NOTION_TOKEN')
    if not token:
        raise ValueError("NOTION_TOKEN 未設定")
    from notion_client import Client
    return Client(auth=token)


# ── 輔助：建立 block ──────────────────────────────────────────────────────────

def _h1(text): return {"object":"block","type":"heading_1","heading_1":{"rich_text":[{"type":"text","text":{"content":text}}]}}
def _h2(text): return {"object":"block","type":"heading_2","heading_2":{"rich_text":[{"type":"text","text":{"content":text}}]}}
def _h3(text): return {"object":"block","type":"heading_3","heading_3":{"rich_text":[{"type":"text","text":{"content":text}}]}}
def _p(text):  return {"object":"block","type":"paragraph","paragraph":{"rich_text":[{"type":"text","text":{"content":text[:2000]}}]}}
def _li(text): return {"object":"block","type":"bulleted_list_item","bulleted_list_item":{"rich_text":[{"type":"text","text":{"content":text[:2000]}}]}}
def _div():    return {"object":"block","type":"divider","divider":{}}


def _chip_str(chip: dict) -> str:
    if not chip:
        return '籌碼：無資料'
    parts = []
    for key in ('外資', '投信', '自營', '合計'):
        v = chip.get(key)
        if v is not None:
            sign = '+' if v >= 0 else ''
            parts.append(f"{key} {sign}{v:,}")
    date = chip.get('date', '')
    return f"籌碼({date})：{'  '.join(parts)}"


# ── 每日掃描 ──────────────────────────────────────────────────────────────────

def upload_daily_report(summary: dict) -> str:
    notion = get_notion_client()
    date_str = summary['date']
    title = f"📊 每日掃描 {date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

    strong = summary.get('strong_sectors', [])
    weak   = summary.get('weak_sectors', [])
    mkt    = summary.get('market', {})
    qualified = summary.get('qualified', [])
    alerts    = summary.get('alerts', [])

    blocks = []

    # ── 大盤 ──
    blocks.append(_h2('大盤概況'))
    if mkt.get('加權指數'):
        sign = '+' if mkt.get('漲跌幅', 0) >= 0 else ''
        blocks.append(_p(f"加權指數：{mkt['加權指數']:.0f}　漲跌幅：{sign}{mkt['漲跌幅']:.2f}%"))
    else:
        blocks.append(_p('加權指數：資料未取得'))

    # ── 族群強弱 ──
    blocks.append(_div())
    blocks.append(_h2('族群強弱'))
    blocks.append(_li(f"強勢：{'、'.join(strong) if strong else '無'}"))
    blocks.append(_li(f"弱勢：{'、'.join(weak) if weak else '無'}"))

    # ── 籌碼面摘要（三大法人合計買賣超排行） ──
    blocks.append(_div())
    blocks.append(_h2('籌碼面：三大法人'))
    chip_rows = []
    for sector, data in summary.get('sectors', {}).items():
        for st in data.get('stocks', []):
            chip = st.get('chip', {})
            total = chip.get('合計', 0)
            if total != 0:
                chip_rows.append((st['id'], st['name'], sector, chip))
    chip_rows.sort(key=lambda x: x[3].get('合計', 0), reverse=True)

    if chip_rows:
        blocks.append(_p('▲ 買超前段'))
        for sid, name, sector, chip in chip_rows[:5]:
            if chip.get('合計', 0) > 0:
                blocks.append(_li(f"{sid} {name}（{sector}）  {_chip_str(chip)}"))
        blocks.append(_p('▼ 賣超前段'))
        for sid, name, sector, chip in reversed(chip_rows[-5:]):
            if chip.get('合計', 0) < 0:
                blocks.append(_li(f"{sid} {name}（{sector}）  {_chip_str(chip)}"))
    else:
        blocks.append(_p('三大法人資料未取得'))

    # ── 推薦買進 ──
    blocks.append(_div())
    blocks.append(_h2(f'雙條件達標推薦（{len(qualified)} 檔）'))
    if qualified:
        for q in qualified:
            blocks.append(_li(
                f"{q['id']} {q['name']}（{q['sector']}）  "
                f"現價 {q['price']}  RSI {q['rsi']}  CV夏普 {q['cv_sharpe']}"
            ))
    else:
        blocks.append(_p('今日無符合雙條件個股'))

    # ── HYBRID 策略訊號（進場閘門 + 持倉追蹤出場，回測勝率63%/avg+8.6%/PF2.83）──
    pos = summary.get('positions')
    if pos:
        blocks.append(_div())
        import rules
        from position_tracker import market_label
        bull = market_label(pos.get('taiex_bull'))
        blocks.append(_h2(f'HYBRID 策略訊號（大盤{bull}）'))
        gate = pos.get('gate_buys', [])
        blocks.append(_h3(f'🟢 進場閘門 BUY（{len(gate)} 檔）'))
        if gate:
            for g in gate:
                blocks.append(_li(f"{g['id']} {g.get('name','')}（{g.get('sector','')}）  現價 {g.get('price')}"))
        else:
            blocks.append(_p('無'))
        exits = pos.get('new_exits', [])
        if exits:
            blocks.append(_h3(f'🔴 出場訊號（{len(exits)} 檔）'))
            for e in exits:
                blocks.append(_li(
                    f"{e['id']} {e.get('name','')}  {e.get('return_pct'):+.1f}%  "
                    f"（{e.get('exit_reason')}，持有約{e.get('holding_days','?')}日）"))
        hold = pos.get('holding', [])
        if hold:
            blocks.append(_h3(f'📌 持有中（{len(hold)} 檔）'))
            for h in hold:
                ph = f'Phase2（已達{rules.PROFIT_TRIGGER:.0%}抱MA10）' if h.get('phase') == 2 else 'Phase1'
                blocks.append(_li(f"{h['id']} {h.get('name','')}  進場 {h.get('entry_price')}  {ph}"))

    # ── 風險警示 ──
    blocks.append(_div())
    blocks.append(_h2('風險警示'))
    if alerts:
        for a in alerts[:15]:
            blocks.append(_li(f"{a['id']} {a['name']}（{a['sector']}）— {a['type']} {a['detail']}"))
    else:
        blocks.append(_p('無'))

    # ── 各族群明細 ──
    blocks.append(_div())
    blocks.append(_h2('各族群明細'))

    for sector, data in summary.get('sectors', {}).items():
        blocks.append(_h3(
            f"{sector}　20日均報酬 {data['avg_ret_20d']:+.1f}%　"
            f"RSI {data['avg_rsi']:.1f}　BUY {data['buy_count']} 檔"
        ))
        for st in data.get('stocks', []):
            ret = f"{st['ret_20d']:+.1f}%" if st.get('ret_20d') is not None else 'N/A'
            line = (
                f"{st['id']} {st['name']}　現價 {st['price']}　"
                f"RSI {st['rsi']}　20d {ret}　{st['signal']}　CV夏普 {st['cv_sharpe']}"
            )
            chip = st.get('chip', {})
            if chip:
                line += f"\n  {_chip_str(chip)}"
            news = st.get('news', [])
            if news:
                line += '\n  ' + ' ／ '.join(f"[{n['source']}] {n['title']}" for n in news[:2])
            blocks.append(_li(line))

    # Notion 單次上限 100 blocks，分批上傳
    page = notion.pages.create(
        parent={"page_id": PARENT_PAGE_ID},
        properties={"title": {"title": [{"text": {"content": title}}]}},
        children=blocks[:100],
    )
    page_id = page['id']

    # 超過 100 blocks 的部分追加
    for i in range(100, len(blocks), 100):
        notion.blocks.children.append(page_id, children=blocks[i:i+100])

    return page_id


# ── 週報 ──────────────────────────────────────────────────────────────────────

def upload_weekly_report(weekly: dict) -> str:
    from weekly_summary import fmt_price, pct

    notion = get_notion_client()
    blocks = [_p(f"{weekly['week_start']}～{weekly['week_ending']}（{weekly['days_covered']} 個交易日）"),
              _h2(weekly['headline'])]
    if weekly['subline']:
        blocks.append(_p(weekly['subline']))

    def stock_table(rows):
        # Notion 單一表格最多 100 列（含標題）
        return _table([['股票', '族群', '漲跌', '比大盤（百分點）']] +
                      [[f"{r['id']} {r['name']}", r['sector'], pct(r['ret_pct']), pct(r['diff_pct'], '')]
                       for r in rows[:99]], has_row_header=False)

    blocks += [_div(), _h2('上週名單對帳'), _p(weekly['last_list']['note'])]
    if weekly['last_list']['rows']:
        blocks.append(stock_table(weekly['last_list']['rows']))
    blocks += [_div(), _h2('族群本週漲跌')]
    blocks += [_li(f"{s['sector']}：{pct(s['ret_pct'])}") for s in weekly['sectors']]
    blocks += [_div(), _h2('下週看什麼')]
    blocks += [_li(f"{x['label']}：{x['text']}") for x in weekly['watch']['lines']]
    blocks += [_li(f"{p['id']} {p['name']}：收盤 {fmt_price(p['price'])}，回到 {fmt_price(p['need_price'])} 才符合")
               for p in weekly['watch']['pullback']]
    blocks += [_div(), _h2('本月名單累計'), _p(weekly['month']['note'])]
    if weekly['month']['rows']:
        blocks.append(stock_table(weekly['month']['rows']))
    if weekly['positions']['lines']:
        blocks += [_div(), _h2('持倉動態')] + [_li(x) for x in weekly['positions']['lines']]
    if weekly['narrative']:
        blocks += [_div(), _h2('週評'), _p(weekly['narrative'])]

    # 單次建立上限 100 個 block，其餘追加
    page = notion.pages.create(
        parent={"page_id": PARENT_PAGE_ID},
        properties={"title": {"title": [{"text": {"content": f"📅 週報 {weekly['week_ending']}"}}]}},
        children=blocks[:100],
    )
    for i in range(100, len(blocks), 100):
        notion.blocks.children.append(page['id'], children=blocks[i:i + 100])
    return page['id']


# ── 回測結果 ──────────────────────────────────────────────────────────────────

def _table_row(cells: list):
    """建立 Notion table_row block。"""
    return {
        "object": "block",
        "type": "table_row",
        "table_row": {
            "cells": [
                [{"type": "text", "text": {"content": c}}]
                for c in cells
            ]
        }
    }


def _table(rows: list, has_col_header=True, has_row_header=True):
    """建立 Notion table block（含 children）。"""
    width = max(len(r) for r in rows)
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": has_col_header,
            "has_row_header": has_row_header,
            "children": [_table_row(r) for r in rows]
        }
    }


def _open_positions_blocks(combos: dict, latest_prices: dict | None = None,
                           price_date: str = '') -> list:
    """
    建立「未實現倉位明細」區塊。
    latest_prices: {stock_id: close_price}，用於計算當下損益。
    每個 TP/SL 組合各一個小表，列出所有 result==OPEN 的交易。
    """
    tp_list = [15, 18, 20]
    sl_list = [10, 12, 15]
    latest_prices = latest_prices or {}
    price_label   = f"（{price_date} 收盤）" if price_date else ''

    blocks = []
    blocks.append(_h2(f"📂 未實現倉位明細{price_label}（尚未觸發 TP/SL）"))
    blocks.append(_p("資料末端仍在持倉中，尚未出場；不計入勝率統計。"))

    for tp in tp_list:
        for sl in sl_list:
            key    = f"TP{tp}_SL{sl}"
            trades = combos.get(key, {}).get('trades', [])
            opens  = [t for t in trades if t.get('result') == 'OPEN']
            blocks.append(_h3(f"TP {tp}% / SL {sl}%　（{len(opens)} 筆未實現）"))
            if not opens:
                blocks.append(_p("無未實現倉位"))
                continue

            has_price = bool(latest_prices)
            header = ["訊號日", "進場日", "代號", "名稱", "進場價", "持有天數", "狀態"]
            if has_price:
                header += ["現價", "損益%"]
            rows = [header]
            for t in sorted(opens, key=lambda x: x.get('signal_date', '')):
                sid         = t.get('stock_id', '')
                entry_price = t.get('entry_price') or 0
                row = [
                    t.get('signal_date', ''),
                    t.get('entry_date',  ''),
                    sid,
                    t.get('stock_name',  ''),
                    str(entry_price),
                    str(t.get('holding_days', '')),
                    t.get('exit_state', 'HOLDING'),
                ]
                if has_price:
                    cur = latest_prices.get(sid)
                    if cur and entry_price:
                        pnl = (cur - entry_price) / entry_price * 100
                        sign = '+' if pnl >= 0 else ''
                        row += [str(cur), f"{sign}{pnl:.1f}%"]
                    else:
                        row += ['N/A', 'N/A']
                rows.append(row)
            blocks.append(_table(rows))

    return blocks


def upload_backtest_results(results: dict) -> str:
    """
    上傳回測結果到 Notion。
    輸出：勝率矩陣 + 平均報酬矩陣 + 各組詳細統計 + 未實現倉位明細表。
    回傳 page_id。
    """
    notion = get_notion_client()
    dr    = results.get('date_range', {})
    start = dr.get('start', '')
    end   = dr.get('end', '')
    title = f"📈 回測結果 TP×SL 勝率矩陣 {start}~{end}"

    combos  = results.get('combinations', {})
    tp_list = [15, 18, 20]
    sl_list = [10, 12, 15]
    header  = ["停利 ↓ / 停損 →"] + [f"SL {sl}%" for sl in sl_list]

    blocks = []
    blocks.append(_p(f"資料範圍：{start} ~ {end}"))
    blocks.append(_p(
        f"總 BUY 訊號：{results.get('total_signals', 0)} 筆"
    ))
    blocks.append(_p("* 未實現倉位（資料末端尚未觸發 TP/SL）不計入勝率統計"))

    # ── 勝率矩陣 ──
    blocks.append(_div())
    blocks.append(_h2("勝率矩陣（WIN/(WIN+LOSS)）"))
    matrix_rows = [header]
    for tp in tp_list:
        row = [f"TP {tp}%"]
        for sl in sl_list:
            key   = f"TP{tp}_SL{sl}"
            stats = combos.get(key, {}).get('stats', {})
            wr    = stats.get('win_rate', 0)
            total = stats.get('total', 0)
            row.append(f"{wr:.1%} ({total}筆)")
        matrix_rows.append(row)
    blocks.append(_table(matrix_rows))

    # ── 平均報酬矩陣 ──
    blocks.append(_div())
    blocks.append(_h2("平均報酬矩陣（已出場）"))
    ret_rows = [header]
    for tp in tp_list:
        row = [f"TP {tp}%"]
        for sl in sl_list:
            key      = f"TP{tp}_SL{sl}"
            stats    = combos.get(key, {}).get('stats', {})
            avg_ret  = stats.get('avg_return', 0)
            avg_hold = stats.get('avg_holding_days', 0)
            row.append(f"{avg_ret:+.1f}% / {avg_hold:.0f}天")
        ret_rows.append(row)
    blocks.append(_table(ret_rows))

    # ── 各組詳細統計 ──
    blocks.append(_div())
    blocks.append(_h2("各組詳細統計"))
    for tp in tp_list:
        for sl in sl_list:
            key   = f"TP{tp}_SL{sl}"
            stats = combos.get(key, {}).get('stats', {})
            blocks.append(_h3(f"TP {tp}% / SL {sl}%"))
            blocks.append(_li(
                f"勝率：{stats.get('win_rate', 0):.1%}　"
                f"勝/敗/未實現：{stats.get('wins',0)} / "
                f"{stats.get('losses',0)} / {stats.get('open_count',0)}"
            ))
            blocks.append(_li(
                f"平均報酬：{stats.get('avg_return', 0):+.2f}%　"
                f"平均持有：{stats.get('avg_holding_days', 0):.1f} 天"
            ))

    # ── 未實現倉位明細（抓最新收盤價計算損益） ──
    if combos:
        blocks.append(_div())
        # 收集所有 OPEN 倉位的 stock_id
        open_ids: set = set()
        for v in combos.values():
            for t in v.get('trades', []):
                if t.get('result') == 'OPEN':
                    open_ids.add(t['stock_id'])

        latest_prices: dict = {}
        price_date = ''
        if open_ids:
            try:
                from finmind_client import get_dataloader
                from datetime import date as _date
                dl  = get_dataloader()
                today_str = _date.today().strftime('%Y-%m-%d')
                # 往回找最近 5 個交易日
                from datetime import timedelta
                for delta in range(5):
                    d = (_date.today() - timedelta(days=delta)).strftime('%Y-%m-%d')
                    for sid in list(open_ids):
                        if sid in latest_prices:
                            continue
                        df = dl.taiwan_stock_daily(stock_id=sid, start_date=d, end_date=d)
                        if df is not None and not df.empty:
                            latest_prices[sid] = float(df.iloc[0]['close'])
                            price_date = d.replace('-', '/')
                    if len(latest_prices) == len(open_ids):
                        break
            except Exception as e:
                print(f"  ⚠️  抓最新收盤價失敗：{e}")

        blocks += _open_positions_blocks(combos, latest_prices, price_date)

    # 上傳（Notion 單次上限 100 blocks，分批）
    page = notion.pages.create(
        parent={"page_id": PARENT_PAGE_ID},
        properties={"title": {"title": [{"text": {"content": title}}]}},
        children=blocks[:100],
    )
    page_id = page['id']
    for i in range(100, len(blocks), 100):
        notion.blocks.children.append(page_id, children=blocks[i:i+100])
    return page_id


# ── Analyzer Framework 每日掃描 ───────────────────────────────────────────────

def chip_mark(sig: dict, b_ids: set) -> str:
    """規則A 個股的法人過濾標記：✅ 通過、○ 未通過、？ 法人資料缺漏。"""
    if sig['stock_id'] in b_ids:
        return '✅'
    return '？' if sig.get('chip_missing') else '○'


def upload_analyzer_daily(
    signals_a: list,
    signals_b: list,
    date_str: str,
) -> str:
    """
    上傳 Analyzer Framework 每日選股結果到 Notion。
    標題格式：analyzer framework MMDD（e.g. analyzer framework 0522）
    signals: list of {stock_id, stock_name, signal_close, sector, ...}
    date_str: YYYYMMDD
    """
    notion = get_notion_client()
    mmdd  = date_str[4:8]
    title = f"analyzer framework {mmdd}"

    date_disp = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}"

    # 規則B 是規則A 的子集，找出「B 有、A 有」和「只在A」
    b_ids = {s['stock_id'] for s in signals_b}

    blocks = []

    # ── 摘要 ──
    blocks.append(_h2(f"掃描日期：{date_disp}"))
    blocks.append(_p(f"規則A（純技術）觸發：{len(signals_a)} 檔"))
    blocks.append(_p(f"規則B（+法人買超）觸發：{len(signals_b)} 檔"))
    missing = sum(1 for s in signals_a if s.get('chip_missing'))
    if missing:
        blocks.append(_p(f"法人資料缺漏、未判定：{missing} 檔"))
    blocks.append(_p("條件：MA5>MA20 | 偏離度<5% | 縮量<vol_ma20×0.8 | 收盤回踩 MA5±3%"))
    blocks.append(_div())

    # ── 規則B（法人過濾後，優先顯示） ──
    blocks.append(_h2(f"規則B — 加三大法人過濾（{len(signals_b)} 檔）"))
    if signals_b:
        for sig in sorted(signals_b, key=lambda s: s.get('sector', '')):
            blocks.append(_li(
                f"{sig['stock_id']} {sig['stock_name']}"
                f"（{sig.get('sector', '')}）　收盤 {sig['signal_close']:.1f}"
            ))
    else:
        blocks.append(_p("今日無觸發"))

    blocks.append(_div())

    # ── 規則A（純技術，包含未通過法人過濾的） ──
    blocks.append(_h2(f"規則A — 純技術（{len(signals_a)} 檔）"))
    if signals_a:
        for sig in sorted(signals_a, key=lambda s: s.get('sector', '')):
            tag = chip_mark(sig, b_ids)
            blocks.append(_li(
                f"{tag} {sig['stock_id']} {sig['stock_name']}"
                f"（{sig.get('sector', '')}）　收盤 {sig['signal_close']:.1f}"
            ))
        blocks.append(_p("✅ = 同時通過法人過濾（規則B）　○ = 僅技術面觸發　？ = 法人資料缺漏"))
    else:
        blocks.append(_p("今日無觸發"))

    page = notion.pages.create(
        parent={"page_id": PARENT_PAGE_ID},
        properties={"title": {"title": [{"text": {"content": title}}]}},
        children=blocks[:100],
    )
    page_id = page['id']
    for i in range(100, len(blocks), 100):
        notion.blocks.children.append(page_id, children=blocks[i:i+100])
    return page_id
