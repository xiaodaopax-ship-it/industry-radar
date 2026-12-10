"""季报体检 (quarterly health check), display + 逐层筛选 only: never part of the ③ priority score, the 基本面 / 交易 label,
warn_n or the 对比池 score.

    python -m cn qcheck   market-wide fundamentals for the 6 report dates needed for single quarters and TTM
                          (em.financials + RPT_DMSK_FN_INCOME 扣非) -> data/cn/qcheck_<ts>.json

Single quarter Q = YTD(Q) - YTD(previous quarter of the same year) (Q1 = YTD). TTM = YTD(L) + FY(L.year-1) - YTD(L one year
earlier). Single-quarter gross margin = gross profit difference / revenue difference (gross profit = revenue x YTD margin).
Penalty points per row (QC_RULES); tier 1 = 0 points, 2 = 1, 3 = 2-3, 4 = >= 4:
  3  lossd    TTM 扣非 <= 0
  2  yoydn    latest single-quarter 扣非 below the same quarter a year earlier
  2  nonrec   TTM 扣非 / TTM 归母净利 < 0.7
  2  highpe   扣非 PE > 60
  2  pbroe    PB > 3 and 扣非 ROE < 6%
  1  lowbase  same quarter a year earlier 扣非 <= 0 and now > 0
  1  weakcf   TTM operating cash flow / TTM 扣非 < 0.5
  1  negfcf   TTM (operating cash flow - capex) / market cap < -3%
  1  gmjump   single-quarter gross margin up > 8pt YoY
  1  gmdrop   single-quarter gross margin down > 4pt QoQ
  1  qoqdn    single-quarter 扣非 down > 30% QoQ
  1  spike    single-quarter 扣非 up > 200% YoY (cycle peak or tiny base: check before using growth or PE)
  1  cyc      cyclical industry (build.RULES)
  1  warn2    >= 2 risk-gate warnings
stdout is English only.
"""
import datetime as dt
import glob
import json
import os

from . import em

DATA_DIR = os.path.join(em.ROOT, "data", "cn")
QC_RULES = {"nonrec_min": 0.7, "highpe": 60.0, "pbroe_pb": 3.0, "pbroe_roe": 6.0, "weakcf": 0.5, "negfcf": -3.0, "gmjump": 8.0,
            "gmdrop": -4.0, "qoqdn": -30.0, "spike": 200.0, "warn2": 2, "ttl_closed": 30.0, "ttl_recent": 1.0}
QC_POINTS = {"lossd": 3, "yoydn": 2, "nonrec": 2, "highpe": 2, "pbroe": 2, "lowbase": 1, "weakcf": 1, "negfcf": 1, "gmjump": 1,
             "gmdrop": 1, "qoqdn": 1, "spike": 1, "cyc": 1, "warn2": 1}
KEYS = ("rev", "np", "gm", "ocf", "cx", "ded", "eq")


def log(msg):
    print(msg, flush=True)


def qend(y, q):
    return f"{y}-{q * 3:02d}-{31 if q in (1, 4) else 30}"


def prevq(d):
    y, q = int(d[:4]), int(d[5:7]) // 3
    return qend(y, q - 1) if q > 1 else qend(y - 1, 4)


def yago(d):
    return f"{int(d[:4]) - 1}{d[4:]}"


def plan(latest):
    """Report dates needed: latest, previous quarter, the same two one year earlier, last fiscal year end."""
    # prevq(prevq(L)): the previous single quarter is itself a YTD difference (QoQ change of 扣非 and gross margin)
    out = {latest, prevq(latest), prevq(prevq(latest)), yago(latest), prevq(yago(latest)), f"{int(latest[:4]) - 1}-12-31"}
    return sorted(out)


def fetch(snap_path=None):
    from .build import latest_snap
    sp = snap_path or latest_snap()
    with open(sp, encoding="utf-8") as f:
        snap = json.load(f)
    L = snap["periods"]["latest"]
    dates = plan(L)
    t0 = dt.datetime.now(em.CST)
    log(f"qcheck: latest {L}, report dates {dates}")
    items, ok_all = {}, True
    for d in dates:
        ttl = QC_RULES["ttl_recent"] if d >= prevq(L) else QC_RULES["ttl_closed"]
        rows = em.financials(d, ttl=ttl)
        ded, ok = em.dc_report("RPT_DMSK_FN_INCOME", "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,DEDUCT_PARENT_NETPROFIT",
                               f"(REPORT_DATE='{d}')", "SECURITY_CODE", "1", ttl=ttl, label=f"qcheck/ded {d}")
        dm = {c: em.num(r.get("DEDUCT_PARENT_NETPROFIT")) for c, r in em._latest_by_code(ded, date_keys=("NOTICE_DATE",)).items()}
        ok_all = ok_all and ok and bool(rows)
        for r in rows:
            items.setdefault(r["code"], {})[d] = [r.get("revenue"), r.get("parent_net_profit"), r.get("gross_margin_pct"),
                                                   r.get("operating_cash_flow"), r.get("capex"), dm.get(r["code"]), r.get("parent_equity")]
        log(f"  {d}: financials {len(rows)} ded {len(dm)} ok={ok}")
    path = os.path.join(DATA_DIR, f"qcheck_{t0.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"fetched_at": t0.strftime("%Y-%m-%d %H:%M"), "snap": os.path.basename(sp), "latest": L, "dates": dates,
                   "keys": KEYS, "complete": ok_all, "items": items}, f)
    os.replace(path + ".tmp", path)
    log(f"saved {os.path.relpath(path, em.ROOT)}: codes={len(items)} complete={ok_all}")
    return path if items else None


def latest():
    fs = sorted(glob.glob(os.path.join(DATA_DIR, "qcheck_*.json")))
    if not fs:
        return None
    try:
        with open(fs[-1], encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ----------------------------------------------------------------------------- pure functions (tested in smoke)
def _v(it, d, k):
    x = (it.get(d) or [None] * len(KEYS))
    return x[KEYS.index(k)]


def single(it, d, k):
    a = _v(it, d, k)
    if a is None:
        return None
    if d[5:7] == "03":
        return a
    b = _v(it, prevq(d), k)
    return None if b is None else a - b


def single_gm(it, d):
    ra, ga = _v(it, d, "rev"), _v(it, d, "gm")
    if ra is None or ga is None:
        return None
    if d[5:7] == "03":
        return ga
    p = prevq(d)
    rb, gb = _v(it, p, "rev"), _v(it, p, "gm")
    if rb is None or gb is None or ra - rb <= 0:
        return None
    return 100 * (ra * ga - rb * gb) / 100 / (ra - rb)


def ttm(it, L, k):
    a, f, l = _v(it, L, k), _v(it, f"{int(L[:4]) - 1}-12-31", k), _v(it, yago(L), k)
    if L.endswith("12-31"):
        return a
    return None if None in (a, f, l) else a + f - l


def compute(it, L, mcap, pb, cyclical, warn_n):
    """{"t": tier, "s": points, "f": [flag keys], "m": metrics} for one company."""
    R = QC_RULES
    if not it or L not in it:
        return None
    dq, dly, dpq = single(it, L, "ded"), single(it, yago(L), "ded"), single(it, prevq(L), "ded")
    rq, rly = single(it, L, "rev"), single(it, yago(L), "rev")
    gq, gly, gpq = single_gm(it, L), single_gm(it, yago(L)), single_gm(it, prevq(L))
    np_t, ded_t, ocf_t, cx_t = ttm(it, L, "np"), ttm(it, L, "ded"), ttm(it, L, "ocf"), ttm(it, L, "cx")
    eq = _v(it, L, "eq")
    m = {"rev_yoy": None if rq is None or not rly or rly <= 0 else 100 * (rq / rly - 1),
         "ded_yoy": None if dq is None or not dly or dly <= 0 else 100 * (dq / dly - 1),
         "ded_qoq": None if dq is None or not dpq or dpq <= 0 else 100 * (dq / dpq - 1),
         "gm_q": gq, "gm_yoy": None if gq is None or gly is None else gq - gly, "gm_qoq": None if gq is None or gpq is None else gq - gpq,
         "ded_ttm": ded_t, "ded_share": None if not np_t or np_t <= 0 or ded_t is None else ded_t / np_t,
         "ded_pe": None if not mcap or not ded_t or ded_t <= 0 else mcap / ded_t,
         "roe": None if not eq or eq <= 0 or ded_t is None else 100 * ded_t / eq,
         "cf": None if not ded_t or ded_t <= 0 or ocf_t is None else ocf_t / ded_t,
         "fcfy": None if not mcap or ocf_t is None or cx_t is None else 100 * (ocf_t - cx_t) / mcap}
    f = []
    if ded_t is None or ded_t <= 0: f.append("lossd")
    if m["ded_yoy"] is not None and m["ded_yoy"] < 0: f.append("yoydn")
    if dly is not None and dly <= 0 and (dq or 0) > 0: f.append("lowbase")
    if m["ded_share"] is not None and m["ded_share"] < R["nonrec_min"]: f.append("nonrec")
    if m["cf"] is not None and m["cf"] < R["weakcf"]: f.append("weakcf")
    if m["fcfy"] is not None and m["fcfy"] < R["negfcf"]: f.append("negfcf")
    if m["gm_yoy"] is not None and m["gm_yoy"] > R["gmjump"]: f.append("gmjump")
    if m["gm_qoq"] is not None and m["gm_qoq"] < R["gmdrop"]: f.append("gmdrop")
    if m["ded_qoq"] is not None and m["ded_qoq"] < R["qoqdn"]: f.append("qoqdn")
    if m["ded_yoy"] is not None and m["ded_yoy"] > R["spike"]: f.append("spike")
    if m["ded_pe"] is not None and m["ded_pe"] > R["highpe"]: f.append("highpe")
    if m["roe"] is not None and pb and m["roe"] < R["pbroe_roe"] and pb > R["pbroe_pb"]: f.append("pbroe")
    if cyclical: f.append("cyc")
    if (warn_n or 0) >= R["warn2"]: f.append("warn2")
    s = sum(QC_POINTS[k] for k in f)
    t = 1 if s == 0 else 2 if s <= 1 else 3 if s <= 3 else 4
    r = lambda v, d=1: None if v is None else round(v, d)
    return {"t": t, "s": s, "f": f, "m": {k: (r(v / 1e8, 2) if k == "ded_ttm" and v is not None else r(v, 2 if k == "cf" else 1)) for k, v in m.items()}}


def attach(rows, doc, quotes, snap_latest, cyc_inds):
    """r["qc"] in place for rows with a code; returns counts. Skipped when the file is for another report period."""
    if not doc or doc.get("latest") != snap_latest:
        return None
    items = doc.get("items") or {}
    cnt = {1: 0, 2: 0, 3: 0, 4: 0, None: 0}
    for r in rows:
        q = quotes.get(r["code"]) or {}
        x = compute(items.get(r["code"]), snap_latest, q.get("total_mcap"), q.get("pb"),
                    bool(r.get("cyclical")) or (r.get("industry") in cyc_inds), r.get("warn_n"))
        r["qc"] = x
        cnt[x["t"] if x else None] += 1
    return cnt
