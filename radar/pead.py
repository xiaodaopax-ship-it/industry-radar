"""Research only: do US companies whose quarterly revenue growth ACCELERATES outperform after the filing deadline?
(a simple post-earnings drift test on revenue; nothing here feeds the screen, factors, levels, PEG or any score)

    python -m radar pead   SEC XBRL frames (revenue, net income, shares) + Yahoo daily closes -> data/pead_<ts>.json

Point-in-time design: calendar quarter Q (SEC frames align fiscal quarters to calendar quarters); entry = first SPY
trading day after Q end + 50 days (Q1-Q3: 10-Q deadline 40 / 45 days) or + 90 days (Q4: 10-K deadline 60 / 75 / 90
days), so the quarter is public at entry for (almost) every filer. Exit = 63 / 126 trading days later. Price only
(Yahoo closes are split-adjusted, not dividend-adjusted).
Signals: yoy = revenue Q / revenue Q-4 - 1; accel = yoy(Q) - yoy(Q-1) in percentage points; profit = net income Q > 0.
Universe at entry: a current SEC ticker (company_tickers_exchange.json, NYSE / Nasdaq / NYSE American), revenue of Q-4
>= $10M, price >= $2, shares outstanding from the dei frame at Q. Benchmark: equal-weight mean of the universe in the
same market-cap quintile at entry. Excess = stock return - benchmark.
Bias: tickers that no longer exist (delisted, acquired) are missing (survivorship); no transaction costs.
stdout is English only.
"""
import datetime as dt
import glob
import json
import math
import os
import statistics as st
import time

from .net import sec
from .paths import CACHE, CFG, DATA

PEAD_RULES = {"first": "CY2021Q1", "last": "CY2026Q1", "lag_q": 50, "lag_fy": 90, "horizons": [63, 126], "rev_min": 1e7,
              "price_min": 2.0, "yoy_min": 20.0, "accel_pp": 10.0, "quintiles": 5,
              "labels": {"all": "全部（基准）", "g20": "营收同比 ≥ 20%", "acc": "≥ 20% 且加速 ≥ 10pt", "dec": "≥ 20% 但减速 ≥ 10pt",
                         "g20_flat": "≥ 20%，增速变化在 ±10pt 内", "acc_any": "任意增速，加速 ≥ 10pt",
                         "g20p": "≥ 20% 且当季盈利", "accp": "≥ 20%、加速 ≥ 10pt 且当季盈利", "hi50": "营收同比 ≥ 50%"},
              "note": "季度按日历季度对齐（SEC frames）；买入日 = 季度结束后 50 天（四季度 90 天）的下一个交易日，保证财报已发布；"
                      "只算价格不含分红；只包含现在仍有代码的公司（退市、被收购的缺失，结果偏乐观）；未扣交易成本；"
                      "t 值按季度均值计算，持有期重叠时 t 值偏高。研究用途，不是买卖建议。"}
FDIR = os.path.join(CACHE, "frames")


def log(msg):
    print(msg, flush=True)


def frame(taxonomy, tag, unit, period):
    """{cik: val} for one frame, cached on disk (closed periods do not change much; 30 days)."""
    os.makedirs(FDIR, exist_ok=True)
    p = os.path.join(FDIR, f"{taxonomy}_{tag}_{unit}_{period}.json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 30 * 86400:
        with open(p, encoding="utf-8") as f:
            return {int(k): v for k, v in json.load(f).items()}
    d = sec(f"https://data.sec.gov/api/xbrl/frames/{taxonomy}/{tag}/{unit}/{period}.json")
    out = {r["cik"]: r["val"] for r in (d or {}).get("data", [])}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return out


def qlist(a, b):
    y, q = int(a[2:6]), int(a[-1])
    out = []
    while True:
        lab = f"CY{y}Q{q}"
        out.append(lab)
        if lab == b:
            return out
        y, q = (y, q + 1) if q < 4 else (y + 1, 1)


def qshift(lab, n):
    y, q = int(lab[2:6]), int(lab[-1])
    k = y * 4 + (q - 1) + n
    return f"CY{k // 4}Q{k % 4 + 1}"


def qend(lab):
    y, q = int(lab[2:6]), int(lab[-1])
    return dt.date(y, q * 3, 31 if q in (1, 4) else 30)


def revenue(period):
    out = {}
    for t in CFG["revenue_tags"]:            # earlier tags take precedence (same rule as radar/us._merged)
        for c, v in frame("us-gaap", t, "USD", period).items():
            out.setdefault(c, v)
    return out


def tstat(xs):
    if len(xs) < 3:
        return None
    sd = st.stdev(xs)
    return None if sd == 0 else round(st.mean(xs) / (sd / math.sqrt(len(xs))), 2)


def run():
    from .net import Yahoo
    from .regime import closes
    R = PEAD_RULES
    t0 = dt.datetime.now()
    Qs = qlist(R["first"], R["last"])
    need = qlist(qshift(R["first"], -5), R["last"])
    log(f"pead: quarters {Qs[0]}..{Qs[-1]} ({len(Qs)}), frames {need[0]}..{need[-1]}")
    REV = {p: revenue(p) for p in need}
    NI = {p: frame("us-gaap", "NetIncomeLoss", "USD", p) for p in Qs}
    SH = {p: frame("dei", "EntityCommonStockSharesOutstanding", "shares", p + "I") for p in Qs}
    log("  frames: " + " ".join(f"{p}={len(REV[p])}" for p in need[::4]))
    tk = sec("https://www.sec.gov/files/company_tickers_exchange.json")
    f = tk["fields"]
    T = {}
    for row in tk["data"]:
        r = dict(zip(f, row))
        if r.get("exchange") in ("NYSE", "Nasdaq", "NYSE American", "NYSE Arca") and r.get("ticker") and r["cik"] not in T:
            T[r["cik"]] = r["ticker"].replace(".", "-")
    # every cik with a ticker and revenue >= rev_min in any base quarter
    ciks = sorted({c for p in Qs for c, v in REV[qshift(p, -4)].items() if c in T and (v or 0) >= R["rev_min"]})
    log(f"  universe candidates with a ticker: {len(ciks)}")
    yh = Yahoo()
    start = (qend(Qs[0]) - dt.timedelta(days=10)).isoformat()
    spy = closes(yh, "SPY", start)
    cal = [d for d, _ in spy]
    PX, fails = {}, []
    for i, c in enumerate(ciks, 1):
        px = closes(yh, T[c], start)
        if px:
            PX[c] = dict(px)
        else:
            fails.append(T[c])
        if i % 250 == 0:
            log(f"  prices {i}/{len(ciks)} ok={len(PX)} failed={len(fails)}")
    log(f"  prices ok={len(PX)} failed={len(fails)}")
    idx = {d: i for i, d in enumerate(cal)}

    def px_on(c, d):
        """close on trading day d, or the last close within 5 trading days before it (halts / thin trading)."""
        m = PX.get(c)
        if not m:
            return None
        i = idx[d]
        for j in range(i, max(-1, i - 6), -1):
            v = m.get(cal[j])
            if v:
                return v
        return None

    G = list(R["labels"])
    obs = {g: [] for g in G}       # (quarter, cik, {h: excess})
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
        U, fl = [], {}
        for c in ciks:
            r0, r4 = REV[P].get(c), REV[qshift(P, -4)].get(c)
            r1, r5 = REV[qshift(P, -1)].get(c), REV[qshift(P, -5)].get(c)
            if not r0 or not r4 or r4 < R["rev_min"] or r0 <= 0:
                continue
            p0 = px_on(c, E)
            sh = SH[P].get(c)
            if not p0 or p0 < R["price_min"] or not sh:
                continue
            yoy = (r0 / r4 - 1) * 100
            yoy1 = (r1 / r5 - 1) * 100 if r1 and r5 and r5 > 0 else None
            acc = yoy - yoy1 if yoy1 is not None else None
            ni = NI[P].get(c)
            U.append(c)
            fl[c] = {"yoy": yoy, "acc": acc, "prof": ni is not None and ni > 0, "mc": p0 * sh, "p0": p0}
        if len(U) < 100:
            continue
        mc = sorted(U, key=lambda c: fl[c]["mc"])
        qn = {c: min(R["quintiles"] - 1, i * R["quintiles"] // len(mc)) for i, c in enumerate(mc)}
        ret = {h: {} for h in ex}
        for h, d in ex.items():
            for c in U:
                p1 = px_on(c, d)
                if p1:
                    r = p1 / fl[c]["p0"] - 1
                    if -0.95 < r < 10:
                        ret[h][c] = r
        bm = {h: {q: st.mean([ret[h][c] for c in ret[h] if qn[c] == q]) for q in range(R["quintiles"]) if any(qn[c] == q for c in ret[h])} for h in ex}
        cnt = {g: 0 for g in G}
        for c in U:
            x = fl[c]
            g20, a = x["yoy"] >= R["yoy_min"], x["acc"]
            m = {"all": True, "g20": g20, "acc": g20 and a is not None and a >= R["accel_pp"],
                 "dec": g20 and a is not None and a <= -R["accel_pp"], "g20_flat": g20 and a is not None and abs(a) < R["accel_pp"],
                 "acc_any": a is not None and a >= R["accel_pp"] and x["yoy"] > 0, "g20p": g20 and x["prof"],
                 "accp": g20 and x["prof"] and a is not None and a >= R["accel_pp"], "hi50": x["yoy"] >= 50}
            e = {h: ret[h][c] - bm[h][qn[c]] for h in ex if c in ret[h]}
            for g in G:
                if m[g]:
                    cnt[g] += 1
                    obs[g].append((P, c, e))
        per_q.append({"q": P, "entry": E, "exits": ex, "universe": len(U), "n": cnt})
        log(f"  {P} entry {E} universe={len(U)} g20={cnt['g20']} acc={cnt['acc']} dec={cnt['dec']} accp={cnt['accp']}")
    summ, pairs = {}, {}

    def qmeans(g, h):
        b = {}
        for P, _, e in obs[g]:
            if h in e:
                b.setdefault(P, []).append(e[h])
        return {P: st.mean(v) for P, v in b.items()}
    for g in G:
        s = {"n_obs": len(obs[g]), "n_per_q": round(len(obs[g]) / max(1, len(per_q)), 1)}
        for h in R["horizons"]:
            xs = [e[h] for _, _, e in obs[g] if h in e]
            qm = list(qmeans(g, h).values())
            s[str(h)] = None if not xs else {"mean": round(st.mean(qm), 4), "median": round(st.median(xs), 4),
                                              "hit": round(sum(x > 0 for x in xs) / len(xs), 3), "qpos": sum(x > 0 for x in qm),
                                              "nq": len(qm), "t": tstat(qm), "n": len(xs)}
        summ[g] = s
    for a, b in (("acc", "g20"), ("acc", "dec"), ("g20", "all"), ("accp", "g20p"), ("acc_any", "all"), ("g20p", "g20"), ("hi50", "g20")):
        for h in R["horizons"]:
            A, B = qmeans(a, h), qmeans(b, h)
            d = [A[p] - B[p] for p in A if p in B]
            pairs[f"{a}-{b}@{h}"] = None if not d else {"mean": round(st.mean(d), 4), "pos": sum(x > 0 for x in d), "n": len(d), "t": tstat(d)}
    doc = {"generated_at": t0.strftime("%Y-%m-%d %H:%M"), "rules": R, "quarters": [x["q"] for x in per_q], "per_q": per_q,
           "summary": summ, "pairs": pairs, "n_tickers": len(PX), "price_failed": len(fails)}
    path = os.path.join(DATA, f"pead_{t0.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    log(f"saved {os.path.relpath(path, DATA)}")
    log("group       n/q   | 3m mean  t    pos/Q | 6m mean  t    pos/Q  hit")
    for g in G:
        s = summ[g]; a, b = s.get("63") or {}, s.get("126") or {}
        log(f"{g:10s} {s['n_per_q']:6.1f} | {a.get('mean', float('nan')):+.4f} {a.get('t') or 0:5.2f} {a.get('qpos', 0):2d}/{a.get('nq', 0):2d} | "
            f"{b.get('mean', float('nan')):+.4f} {b.get('t') or 0:5.2f} {b.get('qpos', 0):2d}/{b.get('nq', 0):2d} {b.get('hit', 0):.2f}")
    for k, v in pairs.items():
        if v:
            log(f"  {k:22s} {v['mean']:+.4f} {v['pos']:2d}/{v['n']:2d} t={v['t']}")
    return path
