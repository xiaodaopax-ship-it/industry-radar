"""参考价格区间 (display only): deducted (扣非) EPS x the company's own 5-year PE quantiles, with anomaly flags.
Never part of the ③ priority score, the 基本面 / 交易 label, warn_n or the 对比池 score.

  eps_ded = TTM 扣非归母净利润 / total shares. TTM = latest YTD + last fiscal year - same YTD one year earlier
            (RPT_DMSK_FN_INCOME, fetched market-wide by `python -m cn valpct` and stored in the valpct file as "ded").
  quantiles = 10% / 20% / 50% / 80% of the positive daily PE(TTM) over the last 5 years (data/cn/valhist/<code>.json,
            the same store as the 5-year percentiles).
  zones: low = [eps x p10, eps x p20], mid = eps x p50; position of the price: below_low / low / mid_low (p20..p50) /
         above_mid (p50..p80) / high (> p80).
  flags (the page adds a DCF comparison with the live 估值参数):
    hist   history distorted: >= 20% of the 5-year days had PE <= 0 or > 100 (loss / tiny-profit years inflate the quantiles)
    short  fewer than 2 years of PE history
    nonrec 扣非 / 归母净利 < 0.7 (TTM) - reported profit depends on one-off items
    cyc    cyclical industry (build.RULES) or gross margin up > 8pt YoY - profit may be near a cycle peak
    lossd  TTM 扣非 <= 0: no range
    spike  YTD parent NP YoY > +100% - a profit jump (cycle peak or low base); the range built on it is probably too high
    far    price < 0.7 x the low end of the range - usually profit grew far faster than the price, or the old PE was
           inflated by low-profit years; the range is not a usable anchor until that is checked
"""
import json
import os

from . import em

DATA_DIR = os.path.join(em.ROOT, "data", "cn")
HDIR = os.path.join(DATA_DIR, "valhist")
REF_RULES = {"q": [10, 20, 50, 80], "hist_bad_share": 0.2, "pe_cap": 100.0, "min_days": 480, "nonrec_min": 0.7, "gm_jump_pp": 8.0,
             "spike_np_yoy": 100.0, "far_ratio": 0.7}


def quarter_dates(latest):
    """(latest YTD, last fiscal year end, same YTD one year earlier) as ISO strings."""
    y, md = int(latest[:4]), latest[5:]
    return latest, f"{y - 1}-12-31", f"{y - 1}-{md}"


def fetch_ded(latest, ttl=1.0):
    """{code: [ded_ttm, np_ttm]} market-wide (3 report dates); FY-end latest => the fiscal year itself."""
    a, fy, ly = quarter_dates(latest)
    dates = [a] if latest.endswith("12-31") else [a, fy, ly]
    V = {}
    ok = True
    for d in dates:
        rows, o = em.dc_report("RPT_DMSK_FN_INCOME", "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT",
                               f"(REPORT_DATE='{d}')", "SECURITY_CODE", "1", ttl=ttl, label=f"refprice/ded {d}")
        ok = ok and o
        V[d] = {c: (em.num(r.get("DEDUCT_PARENT_NETPROFIT")), em.num(r.get("PARENT_NETPROFIT")))
                for c, r in em._latest_by_code(rows, date_keys=("NOTICE_DATE",)).items()}
    out = {}
    for c, (d0, n0) in V[a].items():
        if len(dates) == 1:
            out[c] = [d0, n0]
            continue
        f, l = V[fy].get(c), V[ly].get(c)
        if not f or not l or None in (d0, f[0], l[0]):
            continue
        out[c] = [d0 + f[0] - l[0], None if None in (n0, f[1], l[1]) else n0 + f[1] - l[1]]
    return {"period": latest, "dates": dates, "ok": ok, "items": out}


def _q(vals, q):
    s = sorted(vals)
    k = (len(s) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def pe_hist(code):
    try:
        with open(os.path.join(HDIR, f"{code}.json"), encoding="utf-8") as f:
            return [r[1] for r in json.load(f)]
    except (OSError, ValueError):
        return None


def compute(row, total_shares, ded, cyclical_inds):
    """Pure-ish: the ref dict for one row (None when nothing can be said)."""
    R = REF_RULES
    price = row.get("price")
    fl = []
    if not price or not total_shares or not ded:
        return None
    ded_ttm, np_ttm = ded
    if ded_ttm is None:
        return None
    if ded_ttm <= 0:
        return {"f": ["lossd"]}
    eps = ded_ttm / total_shares
    pe = pe_hist(row["code"])
    if not pe:
        return {"eps": round(eps, 4), "f": ["short"]}
    allv = [v for v in pe if v is not None]
    pos = [v for v in allv if 0 < v <= R["pe_cap"]]
    bad = 1 - len(pos) / len(allv) if allv else 1
    if len(allv) < R["min_days"]:
        fl.append("short")
    if bad >= R["hist_bad_share"]:
        fl.append("hist")
    if np_ttm and np_ttm > 0 and ded_ttm / np_ttm < R["nonrec_min"]:
        fl.append("nonrec")
    if row.get("cyclical") or (row.get("industry") in cyclical_inds) or (row.get("gm_chg") or 0) > R["gm_jump_pp"]:
        fl.append("cyc")
    if (row.get("np_yoy") or 0) > R["spike_np_yoy"]:
        fl.append("spike")
    if len(pos) < 60:
        return {"eps": round(eps, 4), "f": fl + ["short"] if "short" not in fl else fl}
    qs = {q: _q(pos, q) for q in R["q"]}
    z = {q: eps * v for q, v in qs.items()}
    if price < R["far_ratio"] * z[10]:
        fl.append("far")
    where = ("below_low" if price < z[10] else "low" if price <= z[20] else "mid_low" if price <= z[50]
             else "above_mid" if price <= z[80] else "high")
    return {"eps": round(eps, 4), "pe_ded": round(price / eps, 1), "pq": [round(qs[q], 1) for q in R["q"]],
            "z": [round(z[q], 2) for q in R["q"]], "w": where, "bad": round(bad, 3), "n": len(allv), "f": fl}


def attach(rows, quotes, vp_doc, cyclical_inds):
    """r["ref"] for each row (in place). Returns counts for the build log and the methods table."""
    ded = ((vp_doc or {}).get("ded") or {}).get("items") or {}
    Q = quotes
    cnt = {"rows": len(rows), "with_range": 0, "no_ded": 0}
    for r in rows:
        q = Q.get(r["code"]) or {}
        d = ded.get(r["code"])
        if not d:
            cnt["no_ded"] += 1
        x = compute(r, q.get("total_shares"), d, cyclical_inds)
        r["ref"] = x
        if x and x.get("z"):
            cnt["with_range"] += 1
    cnt["period"] = ((vp_doc or {}).get("ded") or {}).get("period")
    return cnt
