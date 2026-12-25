"""Research only: point-in-time backtest of the 全行业机会清单 composite score (the page's score, rebuilt from what SEC
frames held at each entry date). Nothing here feeds the screen, factors, levels, PEG or any score.
    python -m radar oppbt    SEC XBRL frames + Yahoo daily closes -> data/oppbt_<ts>.json, then rebuild
Calendar / entry rule as radar/pead: quarter Q, entry = first trading day after Q end + 50 days (Q4: + 90 days), exits
63 / 126 trading days later; benchmark = equal-weight mean of the universe in the same market-cap quintile.
Universe at entry: current NYSE / Nasdaq ticker, revenue of Q-4 >= $10M, price >= $2, shares outstanding (dei frame).
Score parts, each metric a percentile inside the company's SIC 2-digit group (groups < 5: whole universe):
  quality   ROE median and minimum of the last 4 fiscal years (net income / year-end equity), cash conversion (4-year
            operating cash flow / net income), latest-quarter operating margin
  valuation earnings yield (TTM net income / market cap; P/E < 2 gets none), FCF yield (last fiscal year OCF - capex)
  recent    latest-quarter revenue YoY, TTM net income YoY
  penalty   revenue YoY <= -10% (3), cyclical SIC 10/12/13/29/33/44 (3), revenue YoY > 300% (3), P/E < 2 (2)
Missing part = 50 (neutral), as on the page. Not in the backtest (no point-in-time history): DCF gap, implied growth,
EPS surprise, consensus revisions, data checks, goodwill. Weights are the page's (35 / 35 / 20).
Biases: survivorship (only companies with a ticker today), price only, no costs, overlapping holding periods. stdout English.
"""
import datetime as dt
import json
import math
import os
import statistics as st

from .net import sec
from .paths import DATA

OB_RULES = {"first": "CY2021Q1", "last": "CY2026Q2", "lag_q": 50, "lag_fy": 90, "horizons": [63, 126], "rev_min": 10e6,
            "price_min": 2.0, "quintiles": 5, "w": {"q": 35, "v": 35, "r": 20}, "cyc_sic2": ["10", "12", "13", "29", "33", "44"]}
PARTS = {"q": ["roe_med", "roe_min", "conv", "opm"], "v": ["ey", "fcfy"], "r": ["yoy", "nig"]}
LABELS = {"all": "全部（基准）", "s1": "综合分最高 1/5", "s2": "第 2 档", "s3": "第 3 档", "s4": "第 4 档", "s5": "综合分最低 1/5",
          "q1": "只看质量：最高 1/5", "v1": "只看估值：最高 1/5", "r1": "只看近期：最高 1/5", "qv1": "质量 + 估值（各半）：最高 1/5",
          "s1_u50": "综合分最高 1/5 且股价 < 50", "s1_prof": "综合分最高 1/5 且 TTM 盈利", "s1_health": "综合分最高 1/5 · 医药（SIC 28/38/80）"}


def log(m):
    print(m, flush=True)


def tstat(xs):
    if len(xs) < 3:
        return None
    sd = st.stdev(xs)
    return None if sd == 0 else round(st.mean(xs) / (sd / math.sqrt(len(xs))), 2)


def run():
    from .net import Yahoo
    from .pead import frame, revenue, qlist, qshift, qend
    from .regime import closes
    from .us import _ni_ttm_frames
    R = OB_RULES
    t0 = dt.datetime.now()
    Qs = qlist(R["first"], R["last"])
    C = {}

    def F(tag, p, unit="USD"):
        k = (tag, p, unit)
        if k not in C:
            C[k] = frame("us-gaap", tag, unit, p)
        return C[k]
    REV = {}
    rv = lambda p: REV.setdefault(p, revenue(p))
    tk = sec("https://www.sec.gov/files/company_tickers_exchange.json")
    T = {}
    for row in tk["data"]:
        r = dict(zip(tk["fields"], row))
        if r.get("exchange") in ("NYSE", "Nasdaq", "NYSE American") and r.get("ticker") and r["cik"] not in T:
            T[r["cik"]] = r["ticker"].replace(".", "-")
    ciks = sorted({c for p in Qs for c, v in rv(qshift(p, -4)).items() if c in T and (v or 0) >= R["rev_min"]})
    log(f"oppbt: quarters {Qs[0]}..{Qs[-1]}, candidates {len(ciks)}")
    # SIC from the SEC heat snapshot cache (submissions); fall back to unknown
    from .us import submissions
    SIC = {}
    for i, c in enumerate(ciks, 1):
        try:
            SIC[c] = str((submissions(c) or {}).get("sic") or "").zfill(4)[:2]
        except Exception:  # noqa: BLE001
            SIC[c] = ""
        if i % 500 == 0:
            log(f"  sic {i}/{len(ciks)}")
    yh = Yahoo()
    start = (qend(Qs[0]) - dt.timedelta(days=10)).isoformat()
    spy = closes(yh, "SPY", start)
    cal = [d for d, _ in spy]
    idx = {d: i for i, d in enumerate(cal)}
    PX = {}
    for i, c in enumerate(ciks, 1):
        try:
            px = closes(yh, T[c], start)
        except (KeyError, IndexError, TypeError):
            px = []
        if px:
            PX[c] = dict(px)
        if i % 250 == 0:
            log(f"  prices {i}/{len(ciks)} ok={len(PX)}")

    def px_on(c, d):
        m = PX.get(c)
        if not m:
            return None
        i = idx[d]
        for j in range(i, max(-1, i - 6), -1):
            v = m.get(cal[j])
            if v:
                return v
        return None

    def ttm(tag_fn, y, q, c):
        parts = [(tag_fn(lab).get(c), s) for lab, s in _ni_ttm_frames(y, q)]
        return None if any(v is None for v, _ in parts) else sum(v * s for v, s in parts)
    NI = lambda lab: F("NetIncomeLoss", lab)
    G = list(LABELS)
    obs = {g: [] for g in G}
    per_q = []
    for P in Qs:
        lag = R["lag_fy"] if P.endswith("Q4") else R["lag_q"]
        e0 = (qend(P) + dt.timedelta(days=lag)).isoformat()
        ei = next((i for i, d in enumerate(cal) if d > e0), None)
        if ei is None:
            continue
        E = cal[ei]
        ex = {h: cal[ei + h] for h in R["horizons"] if ei + h < len(cal)}
        if not ex:
            continue
        y, q = int(P[2:6]), int(P[-1])
        yl, ql = int(qshift(P, -4)[2:6]), int(qshift(P, -4)[-1])
        fy = y if q == 4 else y - 1                    # last fiscal year published at entry
        years = [str(fy - k) for k in range(4)]
        SH = frame("dei", "EntityCommonStockSharesOutstanding", "shares", P + "I")
        OP = F("OperatingIncomeLoss", P)
        U, m = [], {}
        for c in PX:
            r0, r4 = rv(P).get(c), rv(qshift(P, -4)).get(c)
            if not r0 or not r4 or r4 < R["rev_min"] or r0 <= 0:
                continue
            p0, sh = px_on(c, E), SH.get(c)
            if not p0 or p0 < R["price_min"] or not sh:
                continue
            mc = p0 * sh
            ni, ni_ly = ttm(NI, y, q, c), ttm(NI, yl, ql, c)
            roes, ocfs, nis = [], [], []
            for yr in years:
                a, e = F("NetIncomeLoss", "CY" + yr).get(c), F("StockholdersEquity", f"CY{yr}Q4I").get(c)
                if a is not None and e and e > 0:
                    roes.append(a / e * 100)
                o = F("NetCashProvidedByUsedInOperatingActivities", "CY" + yr).get(c)
                if o is not None and a is not None:
                    ocfs.append(o); nis.append(a)
            ocf0 = F("NetCashProvidedByUsedInOperatingActivities", "CY" + years[0]).get(c)
            cx0 = F("PaymentsToAcquirePropertyPlantAndEquipment", "CY" + years[0]).get(c)
            yoy = (r0 / r4 - 1) * 100
            pe = mc / ni if ni and ni > 0 else None
            x = {"roe_med": st.median(roes) if len(roes) >= 3 else None, "roe_min": min(roes) if len(roes) >= 3 else None,
                 "conv": sum(ocfs) / sum(nis) if len(nis) >= 3 and sum(nis) > 0 else None,
                 "opm": OP.get(c) / r0 * 100 if OP.get(c) is not None else None,
                 "ey": 100 / pe if pe and pe >= 2 else None,
                 "fcfy": (ocf0 - (cx0 or 0)) / mc * 100 if ocf0 is not None else None,
                 "yoy": max(-100, min(300, yoy)),
                 "nig": max(-100, min(200, (ni / ni_ly - 1) * 100)) if ni and ni_ly and ni_ly > 0 else None}
            for k in ("roe_med", "roe_min"):
                if x[k] is not None:
                    x[k] = max(-100, min(100, x[k]))
            if x["conv"] is not None:
                x["conv"] = max(-5, min(5, x["conv"]))
            pen = (3 if yoy <= -10 else 0) + (3 if SIC.get(c) in R["cyc_sic2"] else 0) + (3 if yoy > 300 else 0) + (2 if pe and pe < 2 else 0)
            U.append(c)
            m[c] = {"x": x, "pen": pen, "mc": mc, "p0": p0, "prof": bool(ni and ni > 0), "sic": SIC.get(c) or "na"}
        if len(U) < 300:
            continue
        grp = {}
        for c in U:
            grp.setdefault(m[c]["sic"], []).append(c)
        pct = {c: {} for c in U}
        for k in [k for ks in PARTS.values() for k in ks]:
            allv = sorted(m[c]["x"][k] for c in U if m[c]["x"][k] is not None)
            for g, cs in grp.items():
                vals = [m[c]["x"][k] for c in cs if m[c]["x"][k] is not None]
                ref = sorted(vals) if len(vals) >= 5 else allv
                n = len(ref)
                for c in cs:
                    v = m[c]["x"][k]
                    if v is None or n < 2:
                        continue
                    lo = sum(1 for z in ref if z < v)
                    eq = sum(1 for z in ref if z == v)
                    pct[c][k] = (lo + (eq - 1) / 2) / (n - 1) * 100
        for c in U:
            part = {}
            for p, ks in PARTS.items():
                vs = [pct[c][k] for k in ks if k in pct[c]]
                part[p] = st.mean(vs) if vs else 50.0
            W = R["w"]
            m[c]["part"] = part
            m[c]["s"] = sum(W[p] * part[p] for p in W) / sum(W.values()) - m[c]["pen"]
            m[c]["sqv"] = (part["q"] + part["v"]) / 2 - m[c]["pen"]

        def quint(key):
            o = sorted(U, key=lambda c: -m[c][key] if key in m[c] else -m[c]["part"][key[0]])
            return {c: i * 5 // len(o) for i, c in enumerate(o)}
        qs = quint("s")
        qq = {c: i * 5 // len(U) for i, c in enumerate(sorted(U, key=lambda c: -m[c]["part"]["q"]))}
        qv = {c: i * 5 // len(U) for i, c in enumerate(sorted(U, key=lambda c: -m[c]["part"]["v"]))}
        qr = {c: i * 5 // len(U) for i, c in enumerate(sorted(U, key=lambda c: -m[c]["part"]["r"]))}
        qqv = {c: i * 5 // len(U) for i, c in enumerate(sorted(U, key=lambda c: -m[c]["sqv"]))}
        mcs = sorted(U, key=lambda c: m[c]["mc"])
        sz = {c: min(4, i * 5 // len(mcs)) for i, c in enumerate(mcs)}
        ret = {h: {} for h in ex}
        for h, d in ex.items():
            for c in U:
                p1 = px_on(c, d)
                if p1:
                    r = p1 / m[c]["p0"] - 1
                    if -0.95 < r < 10:
                        ret[h][c] = r
        bm = {h: {k: st.mean([ret[h][c] for c in ret[h] if sz[c] == k]) for k in range(5) if any(sz[c] == k for c in ret[h])} for h in ex}
        cnt = {g: 0 for g in G}
        for c in U:
            s1 = qs[c] == 0
            mem = {"all": True, "s1": s1, "s2": qs[c] == 1, "s3": qs[c] == 2, "s4": qs[c] == 3, "s5": qs[c] == 4,
                   "q1": qq[c] == 0, "v1": qv[c] == 0, "r1": qr[c] == 0, "qv1": qqv[c] == 0,
                   "s1_u50": s1 and m[c]["p0"] < 50, "s1_prof": s1 and m[c]["prof"], "s1_health": s1 and m[c]["sic"] in ("28", "38", "80")}
            e = {h: ret[h][c] - bm[h][sz[c]] for h in ex if c in ret[h]}
            for g in G:
                if mem[g]:
                    cnt[g] += 1
                    obs[g].append((P, T[c], e))
        per_q.append({"q": P, "entry": E, "universe": len(U), "n": cnt})
        log(f"  {P} entry {E} universe={len(U)} top={cnt['s1']}")

    def qmeans(g, h):
        b = {}
        for P, _, e in obs[g]:
            if h in e:
                b.setdefault(P, []).append(e[h])
        return {P: st.mean(v) for P, v in b.items()}
    summ, pairs = {}, {}
    for g in G:
        s = {"n_per_q": round(len(obs[g]) / max(1, len(per_q)), 1)}
        for h in R["horizons"]:
            xs = [e[h] for _, _, e in obs[g] if h in e]
            qm = list(qmeans(g, h).values())
            s[str(h)] = None if not xs else {"mean": round(st.mean(qm), 4), "median": round(st.median(xs), 4), "hit": round(sum(v > 0 for v in xs) / len(xs), 3),
                                              "qpos": sum(v > 0 for v in qm), "nq": len(qm), "t": tstat(qm)}
        summ[g] = s
    for a, b in (("s1", "s5"), ("s1", "all"), ("q1", "all"), ("v1", "all"), ("r1", "all"), ("qv1", "all"), ("s1", "qv1"), ("s1_u50", "s1"), ("s1_health", "s1")):
        for h in R["horizons"]:
            A, B = qmeans(a, h), qmeans(b, h)
            d = [A[p] - B[p] for p in A if p in B]
            pairs[f"{a}-{b}@{h}"] = None if not d else {"mean": round(st.mean(d), 4), "pos": sum(v > 0 for v in d), "n": len(d), "t": tstat(d)}
    doc = {"generated_at": t0.strftime("%Y-%m-%d %H:%M"), "rules": R, "labels": LABELS, "quarters": [x["q"] for x in per_q], "per_q": per_q,
           "summary": summ, "pairs": pairs, "n_tickers": len(PX)}
    path = os.path.join(DATA, f"oppbt_{t0:%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    log(f"saved {os.path.relpath(path, DATA)}")
    for g in G:
        s = summ[g]; a, b = s.get("63") or {}, s.get("126") or {}
        log(f"{g:10s} {s['n_per_q']:7.1f} | 3m {a.get('mean', float('nan')):+.4f} t={a.get('t')} {a.get('qpos')}/{a.get('nq')} | "
            f"6m {b.get('mean', float('nan')):+.4f} t={b.get('t')} {b.get('qpos')}/{b.get('nq')} hit={b.get('hit')} med={b.get('median')}")
    for k, v in pairs.items():
        if v:
            log(f"  {k:22s} {v['mean']:+.4f} {v['pos']}/{v['n']} t={v['t']}")
    return path


def latest():
    import glob
    fs = sorted(glob.glob(os.path.join(DATA, "oppbt_*.json")))
    if not fs:
        return None
    with open(fs[-1], encoding="utf-8") as f:
        return json.load(f)
