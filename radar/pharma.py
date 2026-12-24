"""盈利医药重新定价 (display only): profitable US health-care companies with a low valuation and improving fundamentals,
the pattern of IRWD before its 2026-11 re-rating. Never part of the sector screen, factors, levels, PEG or any score.
    python -m radar pharma     current panel -> data/pharma_<ts>.json, then rebuild
    python -m radar pharmabt   research: point-in-time backtest of the panel's signals -> data/pharmabt_<ts>.json, then rebuild
Universe: every SEC filer in the full-market lookup classified into the 医药与医疗 sector (lookup "seg" health.*).
Current panel inputs:
  SEC frames (calendar quarters, same TTM rule as radar/us: annual CY{y-1} + YTD quarters - prior-year quarters):
    TTM net income and revenue now and one year earlier; stockholders' equity at the quarter end.
    Non-calendar fiscal years often miss a frame: companyfacts (FY + YTD - prior YTD) fills those.
  Yahoo quoteSummary: price, market cap, enterprise value, EBITDA, operating cash flow, debt, consensus EPS trend.
  SEC 8-K Item 2.02 exhibit 99 (earnings release): "raises / increases ... guidance / outlook" in the first 5,000
  characters (headline and highlights), for the last two releases.
Backtest (point in time, SEC frames + Yahoo closes, same calendar / entry rule as radar/pead): quarter Q, entry = first
trading day after Q end + 50 days (Q4: + 90); TTM from frames of Q; guidance raise = an 8-K 2.02 release filed between
Q end and entry. Excess = 3 / 6-month return minus the equal-weight mean of the health universe in the same size quintile.
Biases: only companies that still have a ticker today (survivorship; acquired companies, often winners, are missing too),
price only (no dividends), no costs, overlapping holding periods. stdout English only.
"""
import datetime as dt
import glob
import html as H
import json
import math
import os
import re
import statistics as st

from .net import Yahoo, raw as yraw, sec
from .paths import CACHE, DATA

RX_RULES = {
    "rev_min_musd": 20,          # TTM revenue floor for the current panel (USD millions)
    "pe_cheap": 15.0,            # cheap = 0 < P/E (market cap / TTM net income) <= 15
    "raise_days": 120,           # guidance raise counts when the release is at most 120 days old
    "debt_ebitda_warn": 3.0,     # (debt - cash) / EBITDA above this -> flag
    "price_max_default": 50,     # page default filter (adjustable on the page)
    "bt_first": "CY2021Q1", "bt_last": "CY2026Q2", "lag_q": 50, "lag_fy": 90, "horizons": [63, 126],
    "bt_rev_min": 10e6, "price_min": 2.0, "quintiles": 5,
}
BT_LABELS = {"all": "医药全部（基准）", "prof": "TTM 盈利", "cheap": "盈利且 P/E ≤ 15", "nig": "盈利且净利 TTM 同比为正",
             "raise": "盈利且最新财报上调指引", "cheap_nig": "P/E ≤ 15 且净利增长", "cheap_raise": "P/E ≤ 15 且上调指引",
             "cheap_nig_raise": "P/E ≤ 15、净利增长且上调指引", "cheap_raise_u50": "P/E ≤ 15、上调指引且股价 < 50",
             "prof_u50": "盈利且股价 < 50", "cheap_u50": "P/E ≤ 15 且股价 < 50"}
RAISE_RE = [re.compile(r"\b(rais|increas|boost|lift)(es|ed|ing|e)?\b[^.;:]{0,110}?\b(guidance|outlook|forecast)", re.I),
            re.compile(r"\b(guidance|outlook)\b[^.;:]{0,50}?\b(raised|increased|lifted)\b", re.I),
            re.compile(r"\braised?\b[^.;:]{0,30}\b(full[- ]year|fy|annual|20\d\d)\b[^.;:]{0,60}\b(guidance|outlook|expectations)", re.I)]


def log(m):
    print(m, flush=True)


# ----------------------------------------------------------------------------- SEC helpers
def subs(cik):
    from .research import _cached_json
    d = _cached_json(f"subfull_{cik}.json", f"https://data.sec.gov/submissions/CIK{cik:010d}.json", 3) or {}
    r = (d.get("filings") or {}).get("recent") or {}
    n = len(r.get("form", []))
    return [{"form": r["form"][i], "date": r["filingDate"][i], "acc": r["accessionNumber"][i],
             "items": (r.get("items") or [""] * n)[i] or ""} for i in range(n)]


def releases(cik, since=None, until=None):
    """8-K Item 2.02 filings (earnings releases), newest first."""
    return [f for f in subs(cik) if f["form"] in ("8-K", "6-K") and "2.02" in f["items"]
            and (since is None or f["date"] > since) and (until is None or f["date"] <= until)]


def raise_of(text):
    t = text[:5000]
    for rx in RAISE_RE:
        m = rx.search(t)
        if m:
            a = max(0, m.start() - 60)
            return t[a:m.end() + 80].strip()
    return None


def release_check(cik, acc):
    """{"raise": bool, "snip": str, "url": str} for one earnings release (cached forever: filings do not change)."""
    p = os.path.join(CACHE, f"gr_{acc}.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
    try:
        idx = sec(base + "index.json")
    except Exception:  # noqa: BLE001 - SEC 5xx / timeout: not cached, retried next run
        return None
    names = [i["name"] for i in ((idx or {}).get("directory") or {}).get("item", [])]
    ex = [n for n in names if re.search(r"ex[-_]?99", n, re.I) and n.lower().endswith((".htm", ".html", ".txt"))]
    if not ex:
        return None
    try:
        t = sec(base + ex[0], as_json=False)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(t, bytes):
        t = t.decode("utf-8", "replace")
    if not t:
        return None
    t = re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", t)))
    s = raise_of(t)
    out = {"raise": bool(s), "snip": s, "url": base + ex[0]}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def health_universe():
    """[(ticker, cik, seg, name)] from the full-market lookup (sector 医药与医疗)."""
    from .build import latest_raw, model
    from .research import ticker_map
    D = model(latest_raw(), with_ledger=False)
    L = D["lookup"]
    tm = ticker_map()
    out = []
    for r in L["rows"]:
        x = dict(zip(L["cols"], r))
        if str(x.get("seg") or "").startswith("health.") and tm.get(x["ticker"].upper()):
            out.append({"ticker": x["ticker"], "cik": tm[x["ticker"].upper()], "seg": x["seg"].split(".", 1)[1],
                        "name": x.get("name"), "rev_lk": x.get("rev_ttm")})
    return out


def ttm_frames(series, y, q, cik):
    from .us import _ni_ttm_frames
    parts = [(series(lab).get(cik), s) for lab, s in _ni_ttm_frames(y, q)]
    return None if any(v is None for v, _ in parts) else sum(v * s for v, s in parts)


def qyq(lab):
    return int(lab[2:6]), int(lab[-1])


# ----------------------------------------------------------------------------- current panel
def run():
    from .pead import frame, revenue, qshift
    from .paths import CFG
    from . import checks as CK
    R = RX_RULES
    t0 = dt.datetime.now()
    U = health_universe()
    U = [u for u in U if (u["rev_lk"] or 0) >= R["rev_min_musd"]]
    P = CFG["current_quarter"]
    y, q = qyq(P)
    yl, ql = qyq(qshift(P, -4))
    NI = lambda lab: frame("us-gaap", "NetIncomeLoss", "USD", lab)
    REV = lambda lab: revenue(lab)
    EQ = frame("us-gaap", "StockholdersEquity", "USD", P + "I")
    log(f"pharma: {len(U)} health companies with TTM revenue >= ${R['rev_min_musd']}M; quarter {P}")
    yh = Yahoo()
    rows = []
    since_raise = (dt.date.today() - dt.timedelta(days=R["raise_days"])).isoformat()
    for i, u in enumerate(U, 1):
        c = u["cik"]
        ni, ni_ly = ttm_frames(NI, y, q, c), ttm_frames(NI, yl, ql, c)
        rv, rv_ly = ttm_frames(REV, y, q, c), ttm_frames(REV, yl, ql, c)
        src = "frames"
        if ni is None or rv is None:            # non-calendar fiscal year: companyfacts (FY + YTD - prior YTD)
            try:
                F, _ = CK.facts(c, ["NetIncomeLoss", "ProfitLoss"] + CK.REV_TAGS, "USD")
                nf = next((F[t] for t in ("NetIncomeLoss", "ProfitLoss") if F.get(t)), None)
                rf = next((F[t] for t in CK.REV_TAGS if F.get(t)), None)
                a, b = CK.ttm(nf), CK.ttm(rf)
                if a and b:
                    ni, rv, src = a["val"], b["val"], "facts"
                    cut = (CK._d(a["end"]) - dt.timedelta(days=300)).isoformat()
                    a2 = CK.ttm({k: v for k, v in nf.items() if k[1] <= cut})
                    b2 = CK.ttm({k: v for k, v in rf.items() if k[1] <= cut})
                    ni_ly = a2["val"] if a2 and abs(CK._days(a2["end"], a["end"]) - 365) <= 20 else None
                    rv_ly = b2["val"] if b2 and abs(CK._days(b2["end"], b["end"]) - 365) <= 20 else None
            except Exception:  # noqa: BLE001
                pass
        if ni is None or ni <= 0:
            continue
        if rv and ni > 20 * rv:                 # unit / tag error in the filing data (e.g. thousands vs units), not a result
            continue
        s = yh.summary(u["ticker"], "price,summaryDetail,financialData,defaultKeyStatistics,earningsTrend,assetProfile") or {}
        pr, fd, ks = s.get("price") or {}, s.get("financialData") or {}, s.get("defaultKeyStatistics") or {}
        if (pr.get("currency") or "USD") != "USD":
            continue
        px, mc = yraw(pr, "regularMarketPrice"), yraw(pr, "marketCap")
        if not px or not mc:
            continue
        ev, ebitda = yraw(ks, "enterpriseValue"), yraw(fd, "ebitda")
        debt, cash = yraw(fd, "totalDebt"), yraw(fd, "totalCash")
        tr = {t.get("period"): t for t in ((s.get("earningsTrend") or {}).get("trend") or [])}
        e0 = (tr.get("0y") or {}).get("epsTrend") or {}
        cur, d90 = yraw(e0, "current"), yraw(e0, "90daysAgo")
        rev90 = (cur / d90 - 1) * 100 if cur and d90 and cur > 0 and d90 > 0 else None
        rel = releases(c)[:2]
        chk = [release_check(c, f["acc"]) for f in rel]
        g = []
        for f, x in zip(rel, chk):
            if x:
                g.append({"date": f["date"], "raise": x["raise"], "snip": x["snip"], "url": x["url"]})
        flags = []
        eq = EQ.get(c)
        if eq is not None and eq < 0:
            flags.append("股东权益为负")
        if ebitda and ebitda > 0 and debt is not None and (debt - (cash or 0)) / ebitda > R["debt_ebitda_warn"]:
            flags.append(f"净负债 / EBITDA {(debt - (cash or 0)) / ebitda:.1f} 倍")
        nig = (ni / ni_ly - 1) * 100 if ni_ly and ni_ly > 0 else None
        rvg = (rv / rv_ly - 1) * 100 if rv and rv_ly and rv_ly > 0 else None
        if nig is not None and rvg is not None and nig > 30 and rvg < 10:
            flags.append("利润增速远高于营收增速：看是否靠降费、一次性收益或价格")
        if rv and ni > rv:
            flags.append("净利润高于营收：多半含一次性项目（递延所得税资产转回、资产出售、授权首付款），P/E 偏低不可信")
        elif rv and ni / rv > 0.6:
            flags.append("净利率 > 60%：可能含一次性收益或授权收入")
        if mc / ni < 2:
            flags.append("P/E < 2：先核对净利润是否含一次性项目或数据错误")
        summ = (((s.get("assetProfile") or {}).get("longBusinessSummary")) or "").strip()[:700]
        rows.append({"ticker": u["ticker"], "name": (pr.get("shortName") or u["name"] or "")[:40], "seg": u["seg"], "cik": c, "summary": summ,
                     "price": px, "mcap": mc, "pe": round(mc / ni, 1), "ev": ev, "ev_ebitda": round(ev / ebitda, 1) if ev and ebitda and ebitda > 0 else None,
                     "ni_ttm": ni, "ni_g": round(nig, 1) if nig is not None else None, "rev_ttm": rv, "rev_g": round(rvg, 1) if rvg is not None else None,
                     "ocf": yraw(fd, "operatingCashflow"), "fcf": yraw(fd, "freeCashflow"), "debt": debt, "cash": cash, "equity": eq,
                     "eps_rev90": round(rev90, 1) if rev90 is not None else None,
                     "guide": g, "raise_recent": bool(g and g[0]["raise"] and g[0]["date"] >= since_raise),
                     "raise_two": bool(len(g) >= 2 and g[0]["raise"] and g[1]["raise"]), "src": src, "flags": flags})
        if i % 50 == 0:
            log(f"  pharma {i}/{len(U)} rows={len(rows)}")
    path = os.path.join(DATA, f"pharma_{t0:%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"fetched_at": t0.isoformat(timespec="seconds"), "quarter": P, "rules": RX_RULES, "n_universe": len(U), "rows": rows},
                  f, ensure_ascii=False)
    log(f"saved {os.path.relpath(path, DATA)}: profitable rows={len(rows)} cheap={sum(1 for r in rows if r['pe'] <= R['pe_cheap'])} "
        f"raise_recent={sum(1 for r in rows if r['raise_recent'])}")
    return path


# ----------------------------------------------------------------------------- backtest
def tstat(xs):
    if len(xs) < 3:
        return None
    sd = st.stdev(xs)
    return None if sd == 0 else round(st.mean(xs) / (sd / math.sqrt(len(xs))), 2)


def backtest():
    from .pead import frame, revenue, qlist, qshift, qend
    from .regime import closes
    R = RX_RULES
    t0 = dt.datetime.now()
    U = health_universe()
    T = {u["cik"]: u["ticker"].replace(".", "-") for u in U}
    Qs = qlist(R["bt_first"], R["bt_last"])
    NIc, REVc = {}, {}
    NI = lambda lab: NIc.setdefault(lab, frame("us-gaap", "NetIncomeLoss", "USD", lab))
    REV = lambda lab: REVc.setdefault(lab, revenue(lab))
    SH = {p: frame("dei", "EntityCommonStockSharesOutstanding", "shares", p + "I") for p in Qs}
    yh = Yahoo()
    start = (qend(Qs[0]) - dt.timedelta(days=10)).isoformat()
    spy = closes(yh, "SPY", start)
    cal = [d for d, _ in spy]
    idx = {d: i for i, d in enumerate(cal)}
    PX = {}
    for i, (c, t) in enumerate(T.items(), 1):
        try:
            px = closes(yh, t, start)
        except (KeyError, IndexError, TypeError):   # delisted / no quote data
            px = []
        if px:
            PX[c] = dict(px)
        if i % 100 == 0:
            log(f"  prices {i}/{len(T)} ok={len(PX)}")
    log(f"pharmabt: health universe {len(T)}, prices {len(PX)}, quarters {Qs[0]}..{Qs[-1]}")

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
    G = list(BT_LABELS)
    obs = {g: [] for g in G}
    per_q = []
    nrel = 0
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
        y, q = qyq(P)
        yl, ql = qyq(qshift(P, -4))
        Uq, fl = [], {}
        for c in PX:
            r4 = REV(qshift(P, -4)).get(c)
            r0 = REV(P).get(c)
            if not r0 or not r4 or r4 < R["bt_rev_min"]:
                continue
            p0, sh = px_on(c, E), SH[P].get(c)
            if not p0 or p0 < R["price_min"] or not sh:
                continue
            mc = p0 * sh
            ni, ni_ly = ttm_frames(NI, y, q, c), ttm_frames(NI, yl, ql, c)
            rv = ttm_frames(REV, y, q, c)
            if ni is not None and rv and ni > 20 * rv:
                continue                           # unit / tag error
            prof = ni is not None and ni > 0
            oneoff = prof and rv is not None and ni > rv
            rz = False
            if prof:
                rel = releases(c, since=qend(P).isoformat(), until=E)
                for f in rel[:1]:
                    x = release_check(c, f["acc"])
                    nrel += 1
                    rz = bool(x and x["raise"])
            Uq.append(c)
            fl[c] = {"mc": mc, "p0": p0, "prof": prof, "pe": mc / ni if prof and not oneoff else None,
                     "nig": prof and ni_ly is not None and ni_ly > 0 and ni > ni_ly, "raise": rz}
        if len(Uq) < 60:
            continue
        mcs = sorted(Uq, key=lambda c: fl[c]["mc"])
        qn = {c: min(R["quintiles"] - 1, i * R["quintiles"] // len(mcs)) for i, c in enumerate(mcs)}
        ret = {h: {} for h in ex}
        for h, d in ex.items():
            for c in Uq:
                p1 = px_on(c, d)
                if p1:
                    r = p1 / fl[c]["p0"] - 1
                    if -0.95 < r < 10:
                        ret[h][c] = r
        bm = {h: {k: st.mean([ret[h][c] for c in ret[h] if qn[c] == k]) for k in range(R["quintiles"]) if any(qn[c] == k for c in ret[h])}
              for h in ex}
        cnt = {g: 0 for g in G}
        for c in Uq:
            x = fl[c]
            ch = x["prof"] and x["pe"] is not None and 1 <= x["pe"] <= R["pe_cheap"]
            u50 = x["p0"] < R["price_max_default"]
            m = {"all": True, "prof": x["prof"], "cheap": ch, "nig": x["nig"], "raise": x["prof"] and x["raise"],
                 "cheap_nig": ch and x["nig"], "cheap_raise": ch and x["raise"], "cheap_nig_raise": ch and x["nig"] and x["raise"],
                 "cheap_raise_u50": ch and x["raise"] and u50, "prof_u50": x["prof"] and u50, "cheap_u50": ch and u50}
            e = {h: ret[h][c] - bm[h][qn[c]] for h in ex if c in ret[h]}
            for g in G:
                if m[g]:
                    cnt[g] += 1
                    obs[g].append((P, T[c], e))
        per_q.append({"q": P, "entry": E, "universe": len(Uq), "n": cnt})
        log(f"  {P} entry {E} universe={len(Uq)} prof={cnt['prof']} cheap={cnt['cheap']} raise={cnt['raise']} cheap_raise={cnt['cheap_raise']}")

    def qmeans(g, h):
        b = {}
        for P, _, e in obs[g]:
            if h in e:
                b.setdefault(P, []).append(e[h])
        return {P: st.mean(v) for P, v in b.items()}
    summ, pairs = {}, {}
    for g in G:
        s = {"n_obs": len(obs[g]), "n_per_q": round(len(obs[g]) / max(1, len(per_q)), 1)}
        for h in R["horizons"]:
            xs = [e[h] for _, _, e in obs[g] if h in e]
            qm = list(qmeans(g, h).values())
            s[str(h)] = None if not xs else {"mean": round(st.mean(qm), 4), "median": round(st.median(xs), 4),
                                              "hit": round(sum(v > 0 for v in xs) / len(xs), 3), "qpos": sum(v > 0 for v in qm),
                                              "nq": len(qm), "t": tstat(qm), "n": len(xs)}
        summ[g] = s
    for a, b in (("prof", "all"), ("cheap", "prof"), ("raise", "prof"), ("cheap_raise", "cheap"), ("cheap_raise", "prof"),
                 ("cheap_nig", "cheap"), ("cheap_nig_raise", "cheap"), ("cheap_raise_u50", "cheap_raise"), ("cheap_u50", "cheap")):
        for h in R["horizons"]:
            A, B = qmeans(a, h), qmeans(b, h)
            d = [A[p] - B[p] for p in A if p in B]
            pairs[f"{a}-{b}@{h}"] = None if not d else {"mean": round(st.mean(d), 4), "pos": sum(v > 0 for v in d), "n": len(d), "t": tstat(d)}
    top = {g: sorted(((P, t, round(e.get(126, e.get(63, 0)), 3)) for P, t, e in obs[g]), key=lambda z: -z[2])[:12]
           for g in ("cheap_raise", "cheap_nig_raise")}
    doc = {"generated_at": t0.strftime("%Y-%m-%d %H:%M"), "rules": R, "labels": BT_LABELS, "quarters": [x["q"] for x in per_q],
           "per_q": per_q, "summary": summ, "pairs": pairs, "n_tickers": len(PX), "releases_checked": nrel, "top": top}
    path = os.path.join(DATA, f"pharmabt_{t0:%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    log(f"saved {os.path.relpath(path, DATA)} releases_checked={nrel}")
    for g in G:
        s = summ[g]; a, b = s.get("63") or {}, s.get("126") or {}
        log(f"{g:16s} {s['n_per_q']:6.1f} | 3m {a.get('mean', float('nan')):+.4f} t={a.get('t')} {a.get('qpos', 0)}/{a.get('nq', 0)} | "
            f"6m {b.get('mean', float('nan')):+.4f} t={b.get('t')} {b.get('qpos', 0)}/{b.get('nq', 0)} hit={b.get('hit', 0)} med={b.get('median')}")
    for k, v in pairs.items():
        if v:
            log(f"  {k:28s} {v['mean']:+.4f} {v['pos']}/{v['n']} t={v['t']}")
    return path


def latest(prefix="pharma"):
    fs = sorted(glob.glob(os.path.join(DATA, f"{prefix}_2*.json")))
    if not fs:
        return None
    with open(fs[-1], encoding="utf-8") as f:
        return json.load(f)
