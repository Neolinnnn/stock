"""
產銷組合資料抓取腳本
讀公司自己公告的文件（最近一場法說會簡報 → 沒有佔比才看年報「營業比重」），由 Gemini 整理，
程式核對後寫入 docs/fundamentals/{sid}.json 的 product_mix 欄位。

佔比要全部符合才採用，否則保留舊值：
  1. 數字印在該頁的文字層上（圖表是圖片時略過此項，check 記為 image）
  2. 只給那一頁再讀一次，類別與數字和第一次完全一致
  3. 分母是公司合併總營收，加總約 100%（只揭露部分時，其餘標為「其他（未揭露明細）」）

用法：
  python scripts/enrich_product_mix.py --sids 2330 2345 2379
  python scripts/enrich_product_mix.py --all          # 掃描所有 fundamentals
  python scripts/enrich_product_mix.py --qualified    # 只處理今日 qualified 股票
  python scripts/enrich_product_mix.py --stale --limit 20   # 尚無、未核對或逾期未查者
  python scripts/enrich_product_mix.py --force --sids 2345  # 強制重新讀取
"""
import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import company_filings
from gemini_writer import GeminiWriter

DOCS_DIR = ROOT / "docs"
FUND_DIR = DOCS_DIR / "fundamentals"
REFRESH_DAYS = 30  # 每隔幾天查一次公司有沒有新文件

DOC_LABEL = {"investor_conference": "簡報", "annual_report": "年報"}


def _load_fund(sid: str) -> dict:
    path = FUND_DIR / f"{sid}.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_fund(sid: str, data: dict) -> None:
    path = FUND_DIR / f"{sid}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_stale(pm: dict | None) -> bool:
    """超過 REFRESH_DAYS 天沒查過公司文件。舊制 AI 搜尋的資料沒有 checked_at，一律視為過期。"""
    try:
        checked = datetime.strptime((pm or {}).get("checked_at", ""), "%Y-%m-%d").date()
    except ValueError:
        return True
    return (date.today() - checked).days > REFRESH_DAYS


def _parse_json_from_text(text: str) -> dict:
    """從 Gemini 回覆中萃取 JSON（防止被 markdown 包住）"""
    # 先嘗試直接 parse
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 嘗試從 code block 中抽取
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass
    # 嘗試找最外層的 { }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    return {}


# ── 佔比核對 ──────────────────────────────────────────────────────────────────

_NUM = r"\d+(?:\.\d+)?"
_RANGE = rf"({_NUM})(?:\s*[-–~～]\s*({_NUM}))?"


def _parse_share(text) -> tuple[float, float] | None:
    """'74.7%' → (74.7, 74.7)；'25-30%' → (25, 30)；不是 0～100 的百分比回傳 None。"""
    m = re.fullmatch(rf"[~約]?\s*{_RANGE}\s*[%％]?", str(text).strip())
    if not m:
        return None
    lo = float(m[1])
    hi = float(m[2] or m[1])
    return (lo, hi) if lo <= hi <= 100 else None


def _page_numbers(text: str) -> set[float]:
    """頁面文字中可當佔比的數字：帶 % 者，或有小數者（表格常只在表頭標 %）。"""
    nums = {float(n) for pair in re.findall(rf"(?<![\d.,]){_RANGE}\s*[%％]", text) for n in pair if n}
    return nums | {float(n) for n in re.findall(r"(?<![\d.,])\d+\.\d+(?![\d.,])", text)}


def _parse_lines(table: dict | None) -> list[dict]:
    """統一成 name／min／max／yoy；略去合計列、0% 與沒印出百分比的類別。"""
    lines = []
    for raw in (table or {}).get("lines") or []:
        if re.sub(r"\s+", "", str(raw.get("name"))).lower() in ("合計", "總計", "total"):
            continue
        share = _parse_share(raw.get("share"))
        if share is None or share[1] == 0 or not raw.get("name"):
            continue
        yoy = re.search(rf"[-+−]?\s*{_NUM}", str(raw.get("yoy") or ""))
        lines.append({
            "name": str(raw["name"]).strip(), "name_zh": str(raw.get("name_zh") or "").strip(),
            "min": share[0], "max": share[1],
            "yoy": float(yoy[0].replace("−", "-").replace(" ", "")) if yoy else None,
        })
    return lines


def _locate(page, lines: list[dict], texts: list[str]) -> tuple[int, str] | None:
    """
    找出數字實際所在頁。文字層印有全部數字回傳 (頁碼, "text")；圖表是圖片、文字層沒有其他百分比
    回傳 (頁碼, "image")；與原文牴觸回傳 None。模型報的頁碼可能差一兩頁，故允許就近修正。
    """
    if not isinstance(page, int) or not 1 <= page <= len(texts):
        return None
    need = {n for l in lines for n in (l["min"], l["max"])}
    near = [n for n in range(max(1, page - 2), min(len(texts), page + 2) + 1)
            if need <= _page_numbers(texts[n - 1])]
    if near:
        return min(near, key=lambda n: abs(n - page)), "text"
    return (page, "image") if _page_numbers(texts[page - 1]) <= need else None


def _agree(first: list[dict], second: list[dict]) -> bool:
    """兩次讀取的類別名稱與佔比完全一致（名稱忽略大小寫、空白、標點，以及圖上分不清的 I 與 l）。"""
    def key(lines):
        return sorted((re.sub(r"\W+", "", l["name"]).lower().replace("l", "i"), l["min"], l["max"]) for l in lines)
    a, b = key(first), key(second)
    if len(a) == len(b) == 1:   # 單一數字沒有對調的問題，標題取長取短都算同一項
        return a[0][1:] == b[0][1:] and (a[0][0] in b[0][0] or b[0][0] in a[0][0])
    return bool(a) and a == b


def _complete(lines: list[dict]) -> list[dict] | None:
    """加總約 100% 才算完整；公司只揭露過半的部分類別時，由程式補上未揭露的剩餘。"""
    lo, hi = sum(l["min"] for l in lines), sum(l["max"] for l in lines)
    if lo <= 103 and hi >= 97:
        return lines
    if lo == hi and 50 <= lo < 97:
        rest = round(100 - lo, 2)
        return lines + [{"name": "其他（未揭露明細）", "min": rest, "max": rest}]
    return None


def share_total(lines: list[dict]) -> tuple[float, float] | None:
    """product_lines 佔比加總的（下限, 上限）；空清單或有缺值回傳 None。"""
    pairs = [(l.get("share_min", l.get("share_pct")), l.get("share_max", l.get("share_pct"))) for l in lines]
    if not pairs or any(None in p for p in pairs):
        return None
    return sum(p[0] for p in pairs), sum(p[1] for p in pairs)


def _period(text) -> str:
    """期間寫法統一：3Q26、Q3_26 → 2026Q3，2026年第三季 → 2026Q3，1-3Q26 → 2026前三季，1H26 → 2026H1，114年度 → 2025年度。"""
    s = re.sub(r"[\s_,]+", "", str(text or ""))
    s = re.sub(r"^([1-4])([QH])(?:20)?(\d\d)$", r"20\3\2\1", s)
    s = re.sub(r"^([QH])([1-4])(?:20)?(\d\d)$", r"20\3\1\2", s)
    s = re.sub(r"^(?:Q?1-Q?3Q?(?:20)?(\d\d)|20(\d\d)(?:年前三季|(?:Q1)?[-~]Q?3))$",
               lambda m: f"20{m[1] or m[2]}前三季", s)
    s = re.sub(r"^(1\d\d)(?=年)", lambda m: str(int(m[1]) + 1911), s)
    return re.sub(r"^(20\d\d)年第([一二三四])季$", lambda m: f"{m[1]}Q{'一二三四'.index(m[2]) + 1}", s)


def _num(x: float) -> int | float:
    return int(x) if x == int(x) else x


def _output_line(line: dict) -> dict:
    """轉成網頁使用的欄位。公司只給區間時 share_pct 為 None，改用 share_min／share_max。"""
    name, zh = line["name"], line.get("name_zh")
    is_foreign = not re.search("[\u4e00-\u9fff]", name)
    label = f"{zh}（{name}）" if is_foreign and zh and zh != name else name
    out = {"name": re.sub(r"[*＊]|[(（]註\d*[)）]", "", label)}   # 去掉註腳記號
    if line["min"] == line["max"]:
        out["share_pct"] = _num(line["min"])
    else:
        out |= {"share_pct": None, "share_min": _num(line["min"]), "share_max": _num(line["max"])}
    return out


# ── 讀取文件 ──────────────────────────────────────────────────────────────────

def _ask(writer: GeminiWriter, task: str, context: dict, pdf: bytes) -> dict:
    raw = writer.generate(task=task, context=context, pdfs=[pdf])
    reply = _parse_json_from_text(raw)
    if not reply:
        raise RuntimeError(f"Gemini 回覆不是 JSON：{raw[:200]}")
    return reply


def read_mix(sid: str, name: str, pdf: bytes, doc: dict, writer: GeminiWriter) -> dict | None:
    """由一份公司文件讀出產銷組合；挑到的表核對不過時換一張，最多試三次。"""
    avoid = []
    while len(avoid) < 3:
        mix, rejected = _read_once(sid, name, pdf, doc, writer, avoid)
        if mix or not rejected or rejected in avoid:
            return mix
        avoid.append(rejected)
    return None


def _read_once(sid: str, name: str, pdf: bytes, doc: dict, writer: GeminiWriter,
               avoid: list[int]) -> tuple[dict | None, int | None]:
    """回傳 (產銷組合, 核對不過的頁碼)；文件裡沒有佔比表時兩者皆為 None。"""
    label = DOC_LABEL[doc["type"]]
    first = _ask(writer, "product_mix", {
        "data": f"{sid} {name}", "date": date.today().isoformat(),
        "extra": f"{doc['date']} 公告的{label}" + (f"；第 {'、'.join(map(str, avoid))} 頁的表不合用，請改選其他表" if avoid else ""),
    }, pdf)

    texts = list(company_filings.page_texts(pdf))
    tables = []   # (表, 類別, 頁碼, 核對方式)；第一張必為產品，地區可有可無
    for key in ("product", "region"):
        table = first.get(key)
        lines = _parse_lines(table)
        is_node = any(re.search(r"\d\s*(奈米|nm)", l["name"], re.I) for l in lines)   # 製程別不是產品組合
        usable = lines and not is_node and table.get("of_total_revenue") is True
        found = _locate(table["page"], lines, texts) if usable else None
        if found:
            tables.append((table, lines, *found))
        elif key == "product":
            page = table["page"] if lines else None
            print(f"  [{sid}] {label}" + (f"第 {page} 頁的表不是產品別、分母不是總營收，或數字對不上原文" if page else "沒有產品佔比"))
            return None, page

    second = _ask(writer, "product_mix_check", {"data": "\n".join(
        f"{i}. 附件第 {i} 頁「{t.get('title', '')}」，期間 {t.get('period', '')}"
        for i, (t, *_) in enumerate(tables, 1)
    )}, company_filings.slice_pages(pdf, [page for _, _, page, _ in tables])).get("tables") or []

    checked = []
    for (table, lines, page, how), again in zip(tables, second):
        reread = _parse_lines(again)
        if again.get("of_total_revenue") is not True or not _agree(lines, reread):
            checked.append(None)
            continue
        # 年增率另外核對：印在該頁且兩次相同才採用，查不到就不顯示
        printed = _page_numbers(texts[page - 1])
        yoy2 = {l["name"]: l["yoy"] for l in reread}
        for l in lines:
            if l["yoy"] is None or l["yoy"] != yoy2.get(l["name"]) or abs(l["yoy"]) not in printed:
                l["yoy"] = None
        checked.append((table, lines, page, how))

    product = checked[0] if checked else None
    lines = _complete(product[1]) if product else None
    if not lines:
        print(f"  [{sid}] {label}第 {tables[0][2]} 頁的佔比兩次讀取不一致或加總不合理，不採用")
        return None, tables[0][2]
    region = checked[1] if len(checked) > 1 else None

    table, _, page, how = product
    if doc["type"] == "annual_report":
        where = f"{doc['date'].replace('-', '/')} 公告的年報「營業比重」"
    else:
        where = f"{doc['date'].replace('-', '/')} 公告的簡報第 {page} 頁"
    mix = {
        "product_lines": [
            _output_line(l) | {"yoy_growth": l.get("yoy") and _num(l["yoy"]),
                               "trend": "flat" if not l.get("yoy") else "up" if l["yoy"] > 0 else "down"}
            for l in lines
        ],
        "regions": [_output_line(l) for l in region[1]] if region and _complete(region[1]) == region[1] else [],
        "customers": [c for c in first.get("customers") or []
                      if not re.fullmatch(r"[A-Z]|[A-Z]{1,3}\s*(公司|客戶)|(公司|客戶)\s*\w", str(c))],   # 年報的匿名代號
        # 敘述文字沒有逐字核對，夾帶百分比的一律不用
        **{k: "" if re.search("[%％]", str(first.get(k) or "")) else str(first.get(k) or "")
           for k in ("biz_model", "moat", "summary")},
        "source_type": doc["type"],
        "source": where,
        "source_url": doc["url"],
        "source_file": doc["file"],
        "source_date": doc["date"],
        "data_period": _period(table.get("period")),
        "check": how,
        "updated_at": date.today().isoformat(),
    }
    return mix, None


def enrich_one(sid: str, name: str, writer: GeminiWriter, force: bool = False) -> bool:
    """
    更新單一股票的產銷組合。回傳 True 表示有更新；False 表示略過或公司文件沒有可用的佔比（保留舊值）。
    連線或 Gemini 失敗會拋出例外，且不記為「已查過」，下次仍會重試。
    """
    fund = _load_fund(sid)
    old = fund.get("product_mix") or {}
    # shortcut: 招股書的資料是人工對過公司文件的產品別，自動流程不覆寫；要換新須先手動移除
    if old.get("source_type") == "prospectus":
        print(f"  [{sid}] {name} — 招股書資料為人工核對，不自動覆寫")
        return False
    if not force and not _is_stale(old):
        print(f"  [{sid}] {name} — {old['checked_at']} 查過，略過")
        return False

    mix = None
    doc = company_filings.find_conference(sid)
    if doc and doc["file"] == old.get("source_file") and not force:
        print(f"  [{sid}] {name} — 公司沒有新簡報（最近一份 {doc['date']}）")
    else:
        if doc:
            mix = read_mix(sid, name, company_filings.download(doc), doc, writer)
        # 年報較舊也較粗，只在還沒有核對過的簡報資料時使用
        if not mix and (force or old.get("source_type") != "investor_conference" or "source_file" not in old):
            doc = company_filings.find_annual_report(sid)
            if doc and (force or doc["file"] != old.get("source_file")):
                section = company_filings.business_section(company_filings.download(doc))
                if section:
                    mix = read_mix(sid, name, section, doc, writer)
                else:
                    print(f"  [{sid}] 年報抽不出營業比重文字")

    fund["product_mix"] = (mix or old) | {"checked_at": date.today().isoformat()}
    _save_fund(sid, fund)
    if mix:
        print(f"  [{sid}] {name} 完成 — {len(mix['product_lines'])} 條產品線，{mix['data_period']}，{mix['source']}")
    return bool(mix)


def get_sids_from_fundamentals() -> list[tuple[str, str]]:
    """從所有 fundamentals JSON 取得 (sid, name) 清單"""
    result = []
    for path in sorted(FUND_DIR.glob("*.json")):
        sid = path.stem
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            name = d.get("name", sid)
            result.append((sid, name))
        except Exception:
            pass
    return result


def get_sids_from_qualified() -> list[tuple[str, str]]:
    """從最近一份每日 JSON 取得 qualified 股票的 (sid, name)"""
    date_jsons = sorted(DOCS_DIR.glob("????????.json"), reverse=True)
    for path in date_jsons[:5]:
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            qualified = d.get("qualified", [])
            if qualified:
                return [(q["id"], q.get("name", q["id"])) for q in qualified if "id" in q]
        except Exception:
            continue
    return []


def get_sids_stale_pm() -> list[tuple[str, str]]:
    """尚無產銷組合、未經公司文件核對，或逾期未查的 (sid, name)，由每日排程分批處理。"""
    return [(sid, name) for sid, name in get_sids_from_fundamentals()
            if (pm := _load_fund(sid).get("product_mix") or {}).get("source_type") != "prospectus" and _is_stale(pm)]


def run(targets: list[tuple[str, str]], writer: GeminiWriter, force: bool) -> int:
    """逐檔處理，回傳結束碼：全部失敗、或連續 3 檔失敗而提前停止時為 1，讓每日掃描標紅。"""
    updated = failed = in_row = 0
    for sid, name in targets:
        try:
            updated += enrich_one(sid, name, writer, force=force)
            in_row = 0
        except Exception as e:
            failed += 1
            in_row += 1
            print(f"  [{sid}] {name} 失敗：{str(e)[:300]}")
            if in_row == 3:   # 對方服務異常時每檔要重試數分鐘，不拖住整份報告
                print("[WARN] 連續 3 檔失敗，本次先停，其餘下次再處理")
                return 1
    print(f"\n[完成] 更新 {updated}/{len(targets)} 支，失敗 {failed} 支")
    return 1 if targets and failed == len(targets) else 0


def main():
    parser = argparse.ArgumentParser(description="產銷組合資料抓取")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="處理所有 fundamentals 股票")
    group.add_argument("--stale", action="store_true", help="只處理尚無、未經公司文件核對或逾期未查的股票")
    group.add_argument("--qualified", action="store_true", help="只處理今日 qualified 股票")
    group.add_argument("--sids", nargs="+", metavar="SID", help="指定股票代碼")
    parser.add_argument("--force", action="store_true", help="強制重新讀取（忽略時效與是否為同一份文件）")
    parser.add_argument("--limit", type=int, default=0, metavar="N",
                        help="每次最多處理 N 支（用於每日分批，預設不限）")
    args = parser.parse_args()

    # 建立 Gemini writer
    try:
        writer = GeminiWriter()
    except ValueError as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    # 決定目標清單
    if args.all:
        targets = get_sids_from_fundamentals()
    elif args.stale:
        targets = get_sids_stale_pm()
        if not targets:
            print("[INFO] 所有股票近期都查過公司文件，無需更新")
            sys.exit(0)
    elif args.qualified:
        targets = get_sids_from_qualified()
        if not targets:
            print("[WARN] 找不到 qualified 股票")
            sys.exit(0)
    elif args.sids:
        fund_map = {sid: name for sid, name in get_sids_from_fundamentals()}
        targets = [(sid, fund_map.get(sid, sid)) for sid in args.sids]
    else:
        parser.print_help()
        sys.exit(0)

    if args.limit > 0:
        targets = targets[: args.limit]

    print(f"[enrich_product_mix] 共 {len(targets)} 支股票，force={args.force}")
    sys.exit(run(targets, writer, args.force))


if __name__ == "__main__":
    main()
