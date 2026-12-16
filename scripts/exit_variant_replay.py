# -*- coding: utf-8 -*-
"""
出場變體重放（不需 FinMind）
============================
以 repo 內既有資料，對「現行正式流程的進場」比較 HYBRID 出場的修改方案。

- 進場：docs/signal_lab.json 中 D 變體（趨勢延續 BUY，即現行規則）× gate 閘門 ×
  乖離 MA10≤2% 的交易明細（訊號日、個股）。進出場規則與 position_tracker 相同。
- 價格：daily_reports/*/summary.json 每日掃描記錄的收盤價（未還原），缺價最多前補 3 日。
  只保留「以本價格重放現行 HYBRID 可得到同出場原因、報酬差 <2 個百分點」的交易，
  確認價格序列與 FinMind 一致後，才在同一批交易上比較變體。
- 成本：來回 0.585%（手續費 0.1425%×2 未折讓＋證交稅 0.3%）。

限制：
  1. 只有收盤價，無法模擬盤中觸價與次日開盤成交，停損實際成交通常比收盤更差。
  2. 進場清單固定：變體持有較短時，實務上會多出「出場後再進場」的機會，此處未計入。
  3. 組合模擬同日候選以代號排序（正式流程依 CV 夏普排序，資料中無此欄）。

用法：python scripts/exit_variant_replay.py
輸出：console 表格 + 回測數據/出場變體重放_{起}~{迄}.md
"""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parent.parent
COST = 0.001425 * 2 + 0.003

# HYBRID 參數（與 position_tracker 同值）
TRIGGER, FLOOR, SL, TIMEOUT = 0.15, 0.07, 0.15, 25
CAP = 12

# 事前列出的少量變體，避免在小樣本上大範圍調參
VARIANTS = {
    '現行 HYBRID（未扣成本）': dict(cost=0.0),
    '現行 HYBRID': dict(),
    'Phase1 滿 20 日未達 +5% 出場': dict(p1_days=20, p1_min=0.05),
    'Phase1 滿 30 日未達 +5% 出場': dict(p1_days=30, p1_min=0.05),
    'Phase1 滿 40 日未達 +5% 出場': dict(p1_days=40, p1_min=0.05),
    'Phase1 滿 30 日未獲利出場': dict(p1_days=30, p1_min=0.0),
    '停損 -12%': dict(sl=0.12),
    '停損 -10%': dict(sl=0.10),
    '停損 -12% ＋ 30 日未達 +5%': dict(sl=0.12, p1_days=30, p1_min=0.05),
}


# ── 資料 ─────────────────────────────────────────────────────────────────────

def load_closes() -> pd.DataFrame:
    """每日掃描報告中的收盤價，index 為 YYYYMMDD、欄為個股代號。"""
    rows = {}
    for f in sorted(ROOT.glob('daily_reports/[0-9]*/summary.json')):
        d = json.loads(f.read_text(encoding='utf-8'))
        for sec in (d.get('sectors') or {}).values():
            for s in sec.get('stocks', []):
                if s.get('price'):
                    rows.setdefault(f.parent.name, {})[s['id']] = s['price']
    px = pd.DataFrame(rows).T.sort_index()
    # 個股偶爾一兩日未入掃描：前補最多 3 日，但不延伸到最後一筆之後
    return px.ffill(limit=3).where(px.bfill().notna())


def load_entries() -> list[dict]:
    lab = json.loads((ROOT / 'docs' / 'signal_lab.json').read_text(encoding='utf-8'))
    return lab['variants']['D']['bias']['2']['gate/HYBRID']['trades']


# ── 模擬 ─────────────────────────────────────────────────────────────────────

def sim_hybrid(c, ma10, e, sl=SL, p1_days=None, p1_min=None):
    """收盤價逐日推進 HYBRID；p1_days/p1_min 為 Phase 1 時間停損。

    回傳 (出場索引, 毛報酬, 出場原因)；價格中斷或尚未出場回傳 None。
    """
    entry = c[e]
    phase, hwm, flat = 1, entry, 0
    for u in range(e + 1, len(c)):
        p = c[u]
        if np.isnan(p):
            return None
        if phase == 1:
            if p <= entry * (1 - sl):
                return u, p / entry - 1, 'SL'
            if p >= entry * (1 + TRIGGER):
                phase, hwm, flat = 2, p, 0
                continue
            if p1_days and u - e >= p1_days and p < entry * (1 + p1_min):
                return u, p / entry - 1, 'P1TIME'
            continue
        if p > hwm:
            hwm, flat = p, 0
        else:
            flat += 1
        if p <= entry * (1 + FLOOR):
            return u, p / entry - 1, 'FLOOR'
        if not np.isnan(ma10[u]) and p < ma10[u]:
            return u, p / entry - 1, 'MA10'
        if flat >= TIMEOUT:
            return u, p / entry - 1, 'TIME'
    return None


def replayable(entries, px):
    """回傳可重放且與原回測一致的交易：[(原交易, 收盤, MA10, 進場索引)]。"""
    pos = {d: i for i, d in enumerate(px.index)}
    out = []
    for t in entries:
        if t['ret'] is None or t['id'] not in px or t['date'] not in pos:
            continue
        s = px[t['id']]
        c, ma10 = s.values.astype(float), s.rolling(10).mean().values
        e = pos[t['date']] + 1
        if e >= len(c) or np.isnan(c[e]) or np.isnan(ma10[e]):
            continue
        r = sim_hybrid(c, ma10, e)
        # signal_lab 2026-12 前未扣成本，原 ret 為毛報酬
        if r and r[2] == t['why'] and abs(r[1] - t['ret']) < 0.02:
            out.append((t, c, ma10, e))
    return out


# ── 統計 ─────────────────────────────────────────────────────────────────────

def wilson_lb(w, n, z=1.96):
    if n == 0:
        return 0.0
    p = w / n
    den = 1 + z * z / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / den


def run_variant(cases, kw):
    kw = dict(kw)
    cost = kw.pop('cost', COST)
    rows = []
    for t, c, ma10, e in cases:
        r = sim_hybrid(c, ma10, e, **kw)
        if r:
            u, ret, why = r
            rows.append({'date': t['date'], 'id': t['id'], 'e': e, 'u': u,
                         'ret': ret - cost, 'days': u - e, 'why': why})
    return pd.DataFrame(rows)


def portfolio(df, px, cap=CAP):
    """等權、最多 cap 檔、不複利；回傳 (累計報酬%, 最大回撤%, 成交筆數)。"""
    taken, busy = [], []
    for _, t in df.sort_values(['e', 'id']).iterrows():
        busy = [u for u in busy if u > t.e]
        if len(busy) < cap:
            busy.append(t.u)
            taken.append(t)
    eq = np.zeros(len(px))
    for t in taken:
        c = px[t.id].values.astype(float)
        path = pd.Series(c[t.e:t.u + 1] / c[t.e] - 1).ffill().to_numpy(copy=True)
        path[-1] = t.ret
        eq[t.e:t.u + 1] += path / cap
        eq[t.u + 1:] += t.ret / cap
    curve = 1 + eq
    mdd = (curve / np.maximum.accumulate(curve) - 1).min()
    return round((curve[-1] - 1) * 100, 1), round(mdd * 100, 1), len(taken)


def stats(df, px):
    r = df['ret']
    w, n = int((r > 0).sum()), len(r)
    gain, loss = r[r > 0].sum(), -r[r <= 0].sum()
    tot, mdd, n_cap = portfolio(df, px)
    row = {
        '筆數': n, '勝率%': round(100 * w / n, 1), 'Wilson下界%': round(100 * wilson_lb(w, n), 1),
        '平均%': round(100 * r.mean(), 2), 'PF': round(gain / loss, 2) if loss else 99.0,
        '持有日': round(df['days'].mean(), 1),
        '每持有日%': round(100 * r.sum() / df['days'].sum(), 3),
    }
    for y in sorted(df['date'].str[:4].unique()):
        row[f'{y}平均%'] = round(100 * r[df['date'].str[:4] == y].mean(), 2)
    row.update({f'上限{CAP}檔累計%': tot, f'上限{CAP}檔回撤%': mdd})
    return row


def main():
    px = load_closes()
    entries = load_entries()
    cases = replayable(entries, px)
    settled = sum(1 for t in entries if t['ret'] is not None)
    print(f'進場 {settled} 筆，可重放且與原回測一致 {len(cases)} 筆')
    table = pd.DataFrame({k: stats(run_variant(cases, kw), px) for k, kw in VARIANTS.items()}).T
    pd.set_option('display.width', 250)
    print(table.to_string())

    d0, d1 = min(t['date'] for t, *_ in cases), max(t['date'] for t, *_ in cases)
    out = ROOT / '回測數據' / f'出場變體重放_{d0}~{d1}.md'
    cols = list(table.columns)
    lines = [
        f'# 出場變體重放 {d0}～{d1}', '',
        f'- 進場：現行規則（D 趨勢延續 BUY × 閘門 × 乖離≤2%）{settled} 筆中，'
        f'可用每日掃描收盤價重放且與原回測一致的 **{len(cases)} 筆**',
        '- 報酬扣來回成本 0.585%（第一列除外）；組合欄為等權、最多 12 檔、不複利',
        '- 腳本：`scripts/exit_variant_replay.py`；限制見腳本 docstring', '',
        '| 出場 | ' + ' | '.join(cols) + ' |',
        '|------|' + '|'.join('-----:' for _ in cols) + '|',
    ]
    for name, row in table.iterrows():
        lines.append(f'| {name} | ' + ' | '.join(f'{row[c]:g}' for c in cols) + ' |')
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'\n已寫出 {out}')


if __name__ == '__main__':
    main()
