"""Event study: do 北向 / 社保 increases in the top-10 float holders predict the next 3 / 6 months? (research only)

    python -m cn instbt   -> data/cn/instbt_<ts>.json (English stdout summary)

Nothing here feeds any score, label, rank or page. Point-in-time design (no look-ahead):
  signal period P = Q1 / H1 / Q3 quarter ends 2021-03-31 .. 2026-03-31 (annual reports share the 04-30 deadline with Q1
  and are only used as a step in the holder history);
  signal date = statutory deadline of P (cn/holders.deadline), entry = close of the first trading day AFTER it, so every
  company's report is public at entry;
  forward return = close at entry + 91 / 182 calendar days (last trading day on or before), dividends and 送转 adjusted
  with RPT_SHAREBONUS_DET (same formula as cn/ranges.derived_qfq_closes); 配股 not adjusted;
  prior return = entry - 91 days -> entry (is the signal chasing past winners?).
Holder steps between consecutive quarter ends a -> b (company disclosed a top-10 float list at both):
  up = new in the top 10 at b, or shares at b > shares at a x 送转 factor; down = dropped out, or fewer shares.
  streak at P = consecutive up steps ending at P (1 = this quarter, 2 = two quarters in a row, ...).
Universe at entry: price at entry, top-10 list disclosed at P and the quarter before, name without "ST".
Benchmarks: equal-weight mean of the universe (market) and of the same total-mcap quintile at entry (size), because
北向 prefers large caps. Excess = stock return - benchmark.
Pools (point-in-time proxies, the real 新兴筛选 / 成长 × 低估 need data we do not have for past dates):
  growth = YTD revenue YoY >= 20% and revenue >= 1亿 per quarter at P (the 新兴筛选 entry rule, cn/build.RULES);
  growth x cheap = growth and 0 < PE(TTM) <= the median positive PE(TTM) of its Eastmoney industry at entry;
  基本面 proxy = YTD parent NP > 0, YTD OCF / NP >= 0.8, not a cyclical industry (the page label also needs a 5-year PE
      percentile <= 50% and no unlock / selling / regulatory trigger; those have no point-in-time history here);
  价值通道 = cn/quality.channel rules on the 5 fiscal years published before the signal date (FY y-5 .. y-1 from the
      latest quality file, i.e. as restated today), YTD revenue / NP of P, price and total shares (mcap / price) at entry;
  价值 × 低估 = channel, not cyclical, YTD NP YoY > -30%, reverse-DCF implied growth (China 10y at entry + 5%) at least
      5pt below the 4-year revenue CAGR (cn/changes.VU_RULES), same engine as the page.
Sources (Eastmoney datacenter-web, market-wide paged queries, cached 30 days): RPT_F10_EH_FREEHOLDERS (per rule x
END_DATE, plus HOLDER_RANK=1 for disclosure coverage), RPT_VALUEANALYSIS_DET (per TRADE_DATE), RPT_LICO_FN_CPD (per
REPORTDATE), RPT_SHAREBONUS_DET. stdout is English only.
"""
import datetime as dt
import json
import math
import os
import statistics

from . import em
from .holders import HOLDER_RULES, deadline, match_rule, bonus_factor
from .ranges import bonus_events

ROOT = em.ROOT
DATA_DIR = os.path.join(ROOT, "data", "cn")
BT_RULES = {"first": "2021-03-31", "last": "2026-03-31", "horizons": (91, 182), "pre_days": 91, "keys": ("hkscc", "ssf"),
            "growth_yoy_min": 20.0, "revenue_floor_per_quarter": 1e8, "flat_rel": 1e-4, "ttl": 30.0, "quintiles": 5}


def log(msg):
    print(msg, flush=True)


def qends(a, b):
    """Quarter ends in [a, b] ascending (ISO strings)."""
    out, y = [], int(a[:4])
    while True:
        for m, d in ((3, 31), (6, 30), (9, 30), (12, 31)):
            s = f"{y}-{m:02d}-{d:02d}"
            if s > b:
                return out
            if s >= a:
                out.append(s)
        y += 1


def prev_q(p, n=1):
    d = dt.date.fromisoformat(p)
    y, m = d.year, d.month - 3 * n
    while m <= 0:
        m, y = m + 12, y - 1
    return dt.date(y, m, 31 if m in (3, 12) else 30).isoformat()


# ----------------------------------------------------------------------------- data
def trade_date(d, after=False):
    """Last trading day <= d (or first > d when after=True), from 000001's daily valuation rows; None if none."""
    f = f"(SECURITY_CODE=\"000001\")(TRADE_DATE{'>' if after else '<='}'{d}')"
    rows, _ = em.dc_report("RPT_VALUEANALYSIS_DET", "TRADE_DATE", f, "TRADE_DATE", "1" if after else "-1", page_size=1,
                           max_pages=1, ttl=BT_RULES["ttl"], label=f"instbt/tdate {d}", warn_truncated=False)
    return em.day(rows[0].get("TRADE_DATE")) if rows else None


def prices(d):
    """{code: {p, mcap, pe, ind, name}} for one trading date (all A shares)."""
    rows, ok = em.dc_report("RPT_VALUEANALYSIS_DET", "SECURITY_CODE,SECURITY_NAME_ABBR,CLOSE_PRICE,TOTAL_MARKET_CAP,PE_TTM,BOARD_NAME",
                            f"(TRADE_DATE='{d}')", "SECURITY_CODE", "1", ttl=BT_RULES["ttl"], label=f"instbt/px {d}")
    out = {}
    for r in rows:
        c = r.get("SECURITY_CODE")
        p = em.num(r.get("CLOSE_PRICE"))
        if em.is_a_code(c) and p:
            out[c] = {"p": p, "mcap": em.num(r.get("TOTAL_MARKET_CAP")), "pe": em.num(r.get("PE_TTM")),
                      "ind": r.get("BOARD_NAME"), "name": r.get("SECURITY_NAME_ABBR") or ""}
    return out, ok


def holders_period(p):
    """(reported codes, {key: {code: shares}}) for one END_DATE; several rows of one rule are summed."""
    rows, ok1 = em.dc_report("RPT_F10_EH_FREEHOLDERS", "SECURITY_CODE", f"(END_DATE='{p}')(HOLDER_RANK=1)", "SECURITY_CODE", "1",
                             ttl=BT_RULES["ttl"], label=f"instbt/reported {p}")
    rep = {r["SECURITY_CODE"] for r in rows if em.is_a_code(r.get("SECURITY_CODE"))}
    out, ok = {}, ok1
    for k in BT_RULES["keys"]:
        rule = HOLDER_RULES[k]
        rows, okk = em.dc_report("RPT_F10_EH_FREEHOLDERS", "SECURITY_CODE,HOLDER_NAME,HOLDER_RANK,HOLD_NUM,SHARES_TYPE",
                                 f"{rule['query']}(END_DATE='{p}')", "SECURITY_CODE,HOLDER_RANK", "1,1", ttl=BT_RULES["ttl"],
                                 label=f"instbt/{k} {p}")
        ok = ok and okk
        m, seen = {}, set()
        for r in rows:
            c, nm = r.get("SECURITY_CODE"), r.get("HOLDER_NAME")
            if not em.is_a_code(c) or "A股" not in str(r.get("SHARES_TYPE") or "A股") or not match_rule(rule, nm):
                continue
            dk = (c, nm, r.get("HOLDER_RANK"))
            if dk in seen:
                continue
            seen.add(dk)
            rep.add(c)
            m[c] = m.get(c, 0) + (em.num(r.get("HOLD_NUM")) or 0)
        out[k] = m
    return rep, out, ok


def growth_period(p):
    """{code: (revenue_yoy_pct, revenue, notice_date, parent_np, np_yoy_pct, ocf)} at report date p (YTD):
    业绩报表 RPT_LICO_FN_CPD + 现金流量表摘要 RPT_DMSK_FN_CASHFLOW (NETCASH_OPERATE)."""
    rows, ok = em.dc_report("RPT_LICO_FN_CPD", "SECURITY_CODE,REPORTDATE,NOTICE_DATE,YSTZ,TOTAL_OPERATE_INCOME,PARENT_NETPROFIT,SJLTZ,XSMLL",
                            f"(REPORTDATE='{p}')(SECURITY_TYPE_CODE=\"058001001\")", "SECURITY_CODE", "1", ttl=BT_RULES["ttl"],
                            label=f"instbt/cpd {p}")
    cf, ok2 = em.dc_report("RPT_DMSK_FN_CASHFLOW", "SECURITY_CODE,REPORT_DATE,NETCASH_OPERATE", f"(REPORT_DATE='{p}')",
                           "SECURITY_CODE", "1", ttl=BT_RULES["ttl"], label=f"instbt/cf {p}")
    ocf = {}
    for r in cf:
        if em.is_a_code(r.get("SECURITY_CODE")):
            ocf[r["SECURITY_CODE"]] = em.num(r.get("NETCASH_OPERATE"))
    dd, ok3 = em.dc_report("RPT_DMSK_FN_INCOME", "SECURITY_CODE,REPORT_DATE,NOTICE_DATE,DEDUCT_PARENT_NETPROFIT", f"(REPORT_DATE='{p}')",
                           "SECURITY_CODE", "1", ttl=BT_RULES["ttl"], label=f"instbt/ded {p}")
    ded = {c: em.num(r.get("DEDUCT_PARENT_NETPROFIT")) for c, r in em._latest_by_code(dd, date_keys=("NOTICE_DATE",)).items()}
    out = {}
    for r in rows:
        c = r.get("SECURITY_CODE")
        if em.is_a_code(c):
            # (rev YoY, rev, notice date, parent NP, NP YoY, OCF, gross margin, 扣非) - all YTD at p
            out[c] = (em.num(r.get("YSTZ")), em.num(r.get("TOTAL_OPERATE_INCOME")), em.day(r.get("NOTICE_DATE")),
                      em.num(r.get("PARENT_NETPROFIT")), em.num(r.get("SJLTZ")), ocf.get(c), em.num(r.get("XSMLL")), ded.get(c))
    return out, ok and ok2 and ok3


def rf_at(d):
    """China 10-year government bond yield % on the last date <= d (RPTA_WEB_TREASURYYIELD EMM00166466)."""
    rows, _ = em.dc_report("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE,EMM00166466", f"(SOLAR_DATE<='{d}')", "SOLAR_DATE", "-1",
                           page_size=10, max_pages=1, ttl=BT_RULES["ttl"], label=f"instbt/rf {d}", warn_truncated=False)
    r = next((x for x in rows if em.num(x.get("EMM00166466")) is not None), None)
    return em.num(r.get("EMM00166466")) if r else None


def value_flags(q, g, it, years, rf, floor):
    """Point-in-time 价值通道 / 价值 × 低估 for one company (cn/quality.channel rules on the 5 fiscal years published
    before the signal date; latest YTD figures at the signal period). Returns (in_channel, vu, ig_gap)."""
    from .quality import metrics, implied_growth, VALUE_RULES as VR
    from .build import FIN_INDUSTRY_WORDS
    from .changes import VU_RULES
    if not it or not g or any(w in (q.get("ind") or "") for w in FIN_INDUSTRY_WORDS):
        return False, False, None
    if (g[1] or 0) < floor or (g[3] or 0) <= 0:
        return False, False, None
    m = metrics(it, years)
    ok = (m["n_roe"] >= VR["roe_years_min"] and m["roe_med"] >= VR["roe_median_min"] and m["roe_min"] >= VR["roe_min_min"]
          and m["n_fcf"] >= VR["fcf_pos_min"] and m["fcf_pos"] >= VR["fcf_pos_min"] and m["conv"] is not None
          and m["conv"] >= VR["conv_min"] and m["cagr"] is not None and m["cagr"] >= 0 and m["de"] is not None
          and m["de"] <= VR["de_max"] and not (m["gw_pct"] is not None and m["gw_pct"] > VR["goodwill_max_pct"]))
    if not ok:
        return False, False, None
    shares = q["mcap"] / q["p"] if q.get("mcap") and q.get("p") else None
    ig, igs = implied_growth(m, {"total_shares": shares, "price": q["p"]}, rf)
    gap = ig - m["cagr"] if ig is not None else None
    recent_drop = g[4] is not None and g[4] <= VR["recent_np_drop"]
    low = gap <= VU_RULES["ig_gap_max"] if gap is not None else igs == "below"
    return True, bool(low and not recent_drop), gap


# ----------------------------------------------------------------------------- pure helpers
def step(sa, sb, rep_a, rep_b, factor):
    """'up' | 'down' | 'flat' | None for one holder between two periods (None = not measurable / not involved)."""
    if not (rep_a and rep_b):
        return None
    if sa is None and sb is None:
        return None
    if sa is None:
        return "new"
    if sb is None:
        return "out"
    a = sa * factor
    if abs(sb - a) <= BT_RULES["flat_rel"] * max(a, sb, 1):
        return "flat"
    return "add" if sb > a else "cut"


def streak(steps):
    """Consecutive up steps (new / add) at the end of `steps` (oldest first)."""
    n = 0
    for s in reversed(steps):
        if s in ("new", "add"):
            n += 1
        else:
            break
    return n


def adj_return(p0, d0, p1, d1, events):
    """Total return d0 -> d1 with dividends / 送转 between them (ex-date in (d0, d1])."""
    for e in sorted(events or [], key=lambda x: x["ex_date"]):
        if d0 < e["ex_date"] <= d1:
            p0 = (p0 - (e.get("cash_per10") or 0) / 10) / (1 + (e.get("bonus_it_per10") or 0) / 10)
    return p1 / p0 - 1 if p0 and p0 > 0 else None


def tstat(xs):
    if len(xs) < 3:
        return None
    sd = statistics.stdev(xs)
    return None if sd == 0 else statistics.mean(xs) / (sd / math.sqrt(len(xs)))


# ----------------------------------------------------------------------------- study
def run():
    R = BT_RULES
    t0 = dt.datetime.now(em.CST)
    sig = [p for p in qends(R["first"], R["last"]) if p[5:7] in ("03", "06", "09")]
    hper = qends(prev_q(sig[0], 3), sig[-1])
    log(f"instbt: signal periods {len(sig)} ({sig[0]}..{sig[-1]}), holder periods {len(hper)}")

    H, REP = {}, {}
    for p in hper:
        REP[p], H[p], ok = holders_period(p)
        log(f"  holders {p}: reported={len(REP[p])} " + " ".join(f"{k}={len(H[p][k])}" for k in R["keys"]) + f" ok={ok}")
    last_px = trade_date(t0.date().isoformat())
    events, ev_ok = bonus_events(hper[0], last_px, R["ttl"])
    log(f"  dividend / bonus events {hper[0]}..{last_px}: {sum(len(v) for v in events.values())} rows ok={ev_ok}")

    px_cache = {}

    def px(d):
        if d not in px_cache:
            px_cache[d], ok = prices(d)
            log(f"  prices {d}: {len(px_cache[d])} ok={ok}")
        return px_cache[d]

    from .quality import load_latest as q_latest
    from .build import RULES as BR
    qdoc, _ = q_latest()
    QI = (qdoc or {}).get("items") or {}
    CYC = set(BR["cyclical_industries"])
    GROUPS = ["all", "hk_up1", "hk_new", "hk_add", "hk_up2", "hk_up3", "hk_down1", "ss_up1", "ss_new", "ss_add", "ss_up2",
              "ss_up3", "ss_down1", "any_up2", "g", "g_nosig", "g_hk_up1", "g_hk_up2", "g_ss_up1", "g_ss_up2", "g_any_up2",
              "gv", "gv_nosig", "gv_any_up1", "gv_any_up2", "nog_any_up2",
              # strict growth funnel: g -> 基本面 proxy -> 价值通道 -> 低估 -> 机构
              "g_f", "g_f_nosig", "g_f_up2", "g_f_vc", "g_f_vc_low", "g_f_vc_low_up2",
              # value track: 价值通道 -> 价值 × 低估 -> 基本面 proxy -> 机构
              "vc", "vc_up2", "vu", "vu_nosig", "vu_up2", "vu_f", "vu_f_nosig", "vu_f_up1", "vu_f_up2",
              # revenue acceleration (post-report drift): growth proxy with YTD YoY up / down >= 10pt vs the previous report
              "g_acc", "g_dec", "g_f_acc",
              # funnel v2: growth -> 季报体检 proxy -> valuation (PE <= industry median or 扣非 PEG <= 1); value -> vu -> 体检 -> institution
              "g_q", "g_q_v", "g_q_v_nosig", "g_q_v_up2", "vu_q", "vu_q_nosig", "vu_q_up2",
              "g_first", "g_new", "g_q_v_up1", "g_q_v_first", "g_q_v_new",
              # candidate layers on top of the growth final layer (2026-12 test): 3-month price momentum tercile before entry
              # (whole universe), market-cap group, industry heat (industry median revenue YoY now vs a year earlier),
              # gross margin up YoY in this and the previous report
              "g_q_v_mlo", "g_q_v_mmid", "g_q_v_mhi", "g_q_v_small", "g_q_v_midcap", "g_q_v_large",
              "g_q_v_iup", "g_q_v_idn", "g_q_v_gm2", "g_q_v_nogm2", "g_gm2", "g_iup",
              # 2.2 研究优先级 proxy: eligible (growth, NP > 0, OCF known, not cyclical; the risk gates have no point-in-time
              # history), 60 by growth / acceleration / OCF-NP percentiles, then top 30 adding PE (lower = better; the page uses
              # the own 5-year PE percentile, not stored historically)
              "pr_elig", "pr_short", "pr_top", "pr_top3", "pr_top_qv", "pr_top_noqv",
              # 扣非 PEG terciles (cut points over every growth-screen stock with a PEG that period) inside the growth final layer
              "g_q_v_peglo", "g_q_v_pegmid", "g_q_v_peghi", "g_q_v_nopeg"]
    obs = {g: [] for g in GROUPS}          # stock-level rows: (period, code, {h: (ex_mkt, ex_size)}, pre_ex)
    per_date = []
    for P in sig:
        dl = deadline(P).isoformat()
        E = trade_date(dl, after=True)
        exits = {h: trade_date((dt.date.fromisoformat(E) + dt.timedelta(days=h)).isoformat()) for h in R["horizons"]}
        exits = {h: d for h, d in exits.items() if d and (dt.date.fromisoformat(E) + dt.timedelta(days=h)).isoformat() <= last_px}
        pre = trade_date((dt.date.fromisoformat(E) - dt.timedelta(days=R["pre_days"])).isoformat())
        p0, ppre = px(E), px(pre)
        p1 = {h: px(d) for h, d in exits.items()}
        steps = [prev_q(P, 3), prev_q(P, 2), prev_q(P, 1), P]
        G, _ = growth_period(P)
        G1, _ = growth_period(prev_q(P))   # previous report: YTD revenue YoY one quarter earlier (Q1: the annual report)
        G4, _ = growth_period(prev_q(P, 4))   # the same report one year earlier (扣非 YoY, gross margin YoY)
        G5, _ = growth_period(prev_q(P, 5))   # the previous report one year earlier (gross margin YoY of the previous report)
        nq = int(P[5:7]) // 3
        y = int(P[:4])
        fyears = [str(x) for x in range(y - 5, y)]       # 5 fiscal years published by the signal date (FY y-1 by 04-30)
        rf = rf_at(E)
        floor = R["revenue_floor_per_quarter"] * nq
        # universe and per-stock signal flags
        U, flags = [], {}
        for c, q in p0.items():
            if "ST" in q["name"].upper() or c not in REP[P] or c not in REP[prev_q(P)]:
                continue
            f = {}
            for k in R["keys"]:
                ss = []
                for a, b in zip(steps, steps[1:]):
                    fac = bonus_factor(events.get(c), a, b)
                    ss.append(step(H[a][k].get(c), H[b][k].get(c), c in REP[a], c in REP[b], fac))
                f[k] = (ss[-1], streak(ss))
            g = G.get(c)
            f["g"] = bool(g and g[0] is not None and g[0] >= R["growth_yoy_min"] and (g[1] or 0) >= R["revenue_floor_per_quarter"] * nq
                          and (g[2] or "9999") <= E)
            cyc = q.get("ind") in CYC
            g1 = G1.get(c)
            # revenue acceleration: YTD YoY at P minus YTD YoY of the previous report, percentage points
            f["acc"] = g[0] - g1[0] if g and g1 and g[0] is not None and g1[0] is not None else None
            # 基本面 proxy (the page label also needs a 5-year PE percentile and no unlock / selling / regulatory trigger,
            # which have no point-in-time history here): YTD parent NP > 0, YTD OCF / NP >= 0.8, not cyclical
            f["fund"] = bool(g and (g[3] or 0) > 0 and g[5] is not None and g[5] / g[3] >= BR["value_ocf_np_min"] and not cyc)
            # 季报体检 proxy (YTD figures at P; the page uses single quarters and TTM, which need more history than stored here):
            # 扣非 > 0 and not below a year earlier, 扣非 / NP >= 0.7, OCF / 扣非 >= 0.5, gross margin not up > 8pt YoY and
            # not down > 4pt vs the previous report, 0 < PE <= 60, not cyclical
            g4 = G4.get(c)
            dd_, np_ = (g[7], g[3]) if g else (None, None)
            pe_ = q.get("pe")
            f["qc"] = bool(g and dd_ and dd_ > 0 and np_ and np_ > 0 and dd_ / np_ >= 0.7 and g[5] is not None and g[5] / dd_ >= 0.5
                           and not (g4 and g4[7] is not None and g4[7] > 0 and dd_ < g4[7])
                           and not (g4 and g[6] is not None and g4[6] is not None and g[6] - g4[6] > 8)
                           and not (g1 and g[6] is not None and g1[6] is not None and prev_q(P)[:4] == P[:4] and g[6] - g1[6] < -4)
                           and pe_ and 0 < pe_ <= 60 and not cyc)
            dyoy = 100 * (dd_ / g4[7] - 1) if g and g4 and dd_ and g4[7] and g4[7] > 0 else None
            f["qc"] = f["qc"] and not (dyoy is not None and dyoy > 200)        # 利润暴增 flag of the page
            f["peg"] = pe_ / dyoy if pe_ and pe_ > 0 and dyoy and 0 < dyoy <= 100 else None
            vc_, vu_, gap = value_flags(q, g, QI.get(c), fyears, rf, floor)
            f["vc"], f["vu"], f["gap"] = vc_, vu_ and not cyc, gap   # cyclical: in the channel, never in 价值 × 低估
            U.append(c)
            flags[c] = f
        # industry median positive PE at entry, size quintiles
        ind_pe = {}
        for c in U:
            q = p0[c]
            if q["pe"] and q["pe"] > 0:
                ind_pe.setdefault(q["ind"], []).append(q["pe"])
        ind_med = {k: statistics.median(v) for k, v in ind_pe.items() if len(v) >= 5}
        mc = sorted((p0[c]["mcap"] or 0, c) for c in U)
        quint = {c: min(R["quintiles"] - 1, i * R["quintiles"] // len(mc)) for i, (_, c) in enumerate(mc)}
        ret = {h: {} for h in exits}
        for h, d in exits.items():
            for c in U:
                if c in p1[h]:
                    r = adj_return(p0[c]["p"], E, p1[h][c]["p"], d, events.get(c))
                    if r is not None and -0.95 < r < 20:
                        ret[h][c] = r
        bm = {}
        for h in exits:
            rs = ret[h]
            bm[h] = {"mkt": statistics.mean(rs.values()) if rs else None,
                     "q": {qq: statistics.mean([rs[c] for c in rs if quint[c] == qq]) for qq in range(R["quintiles"])
                           if any(quint[c] == qq for c in rs)}}
        prer = {c: adj_return(ppre[c]["p"], pre, p0[c]["p"], E, events.get(c)) for c in U if c in ppre}
        prer = {c: v for c, v in prer.items() if v is not None and -0.95 < v < 20}
        pre_m = statistics.mean(prer.values()) if prer else 0
        # candidate-layer inputs (all known at the entry date)
        ps_ = sorted(prer, key=lambda c: prer[c])
        mom_t = {c: min(2, i * 3 // len(ps_)) for i, c in enumerate(ps_)} if ps_ else {}
        iy_now, iy_ago = {}, {}
        for c in U:
            ind_ = p0[c].get("ind")
            gn, ga = G.get(c), G4.get(c)
            if ind_ and gn and gn[0] is not None:
                iy_now.setdefault(ind_, []).append(gn[0])
            if ind_ and ga and ga[0] is not None:
                iy_ago.setdefault(ind_, []).append(ga[0])
        ind_heat = {k: statistics.median(iy_now[k]) - statistics.median(iy_ago[k]) for k in iy_now
                    if len(iy_now[k]) >= 5 and len(iy_ago.get(k, [])) >= 5}

        # 研究优先级 proxy (same steps as cn/build.py, point-in-time inputs only)
        def _pct(d):
            ks = sorted((k for k in d if d[k] is not None), key=lambda k: d[k])
            n = len(ks)
            return {k: (100.0 * i / (n - 1) if n > 1 else 50.0) for i, k in enumerate(ks)}
        el = []
        for c in U:
            g_, f_ = G.get(c), flags[c]
            if f_["g"] and g_ and (g_[3] or 0) > 0 and g_[5] is not None and p0[c].get("ind") not in CYC:
                el.append(c)
        ocfnp = {c: G[c][5] / G[c][3] for c in el}
        p1_ = [_pct({c: G[c][0] for c in el}), _pct({c: flags[c]["acc"] for c in el}), _pct(ocfnp)]
        sc1 = {c: statistics.mean([x[c] for x in p1_ if c in x]) for c in el if any(c in x for x in p1_)}
        short = sorted(sc1, key=lambda c: -sc1[c])[:60]
        p2_ = [_pct({c: G[c][0] for c in short}), _pct({c: flags[c]["acc"] for c in short}), _pct({c: ocfnp[c] for c in short})]
        pe_s = _pct({c: p0[c]["pe"] for c in short if p0[c].get("pe") and p0[c]["pe"] > 0})
        p2v = p2_ + [{c: 100 - v for c, v in pe_s.items()}]
        sc2 = {c: statistics.mean([x[c] for x in p2v if c in x]) for c in short if any(c in x for x in p2v)}
        sc3 = {c: statistics.mean([x[c] for x in p2_ if c in x]) for c in short if any(c in x for x in p2_)}
        PR = {"elig": set(el), "short": set(short), "top": set(sorted(sc2, key=lambda c: -sc2[c])[:30]),
              "top3": set(sorted(sc3, key=lambda c: -sc3[c])[:30])}

        pegs = sorted(flags[c]["peg"] for c in U if flags[c]["g"] and flags[c]["peg"] is not None)
        peg_cut = (pegs[len(pegs) // 3], pegs[2 * len(pegs) // 3]) if len(pegs) >= 30 else None

        def gm2_of(c):
            a, b, a1, b1 = G.get(c), G4.get(c), G1.get(c), G5.get(c)
            vals = [x and x[6] for x in (a, b, a1, b1)]
            if any(v is None for v in vals):
                return None
            return vals[0] > vals[1] and vals[2] > vals[3]

        def member(c):
            f = flags[c]
            hk, ss = f["hkscc"], f["ssf"]
            up = lambda x, n: x[1] >= n
            gv = f["g"] and p0[c]["pe"] and p0[c]["pe"] > 0 and p0[c]["ind"] in ind_med and p0[c]["pe"] <= ind_med[p0[c]["ind"]]
            any1, any2 = up(hk, 1) or up(ss, 1), up(hk, 2) or up(ss, 2)
            m = {"all": True, "hk_up1": up(hk, 1), "hk_new": hk[0] == "new", "hk_add": hk[0] == "add", "hk_up2": up(hk, 2),
                 "hk_up3": up(hk, 3), "hk_down1": hk[0] in ("cut", "out"), "ss_up1": up(ss, 1), "ss_new": ss[0] == "new",
                 "ss_add": ss[0] == "add", "ss_up2": up(ss, 2), "ss_up3": up(ss, 3), "ss_down1": ss[0] in ("cut", "out"),
                 "any_up2": any2, "g": f["g"], "g_nosig": f["g"] and not any1, "g_hk_up1": f["g"] and up(hk, 1),
                 "g_hk_up2": f["g"] and up(hk, 2), "g_ss_up1": f["g"] and up(ss, 1), "g_ss_up2": f["g"] and up(ss, 2),
                 "g_any_up2": f["g"] and any2, "gv": bool(gv), "gv_nosig": bool(gv) and not any1,
                 "gv_any_up1": bool(gv) and any1, "gv_any_up2": bool(gv) and any2, "nog_any_up2": (not f["g"]) and any2}
            gf = f["g"] and f["fund"]
            gfv = gf and f["vc"]
            gfl = gfv and f["vu"]
            vuf = f["vu"] and f["fund"]
            gq = f["g"] and f["qc"]
            cheap = (p0[c]["pe"] and p0[c]["pe"] > 0 and p0[c]["ind"] in ind_med and p0[c]["pe"] <= ind_med[p0[c]["ind"]]) or \
                    (f["peg"] is not None and f["peg"] <= 1)
            gqv = gq and bool(cheap)
            vq = f["vu"] and f["qc"]
            m.update({"g_q": gq, "g_q_v": gqv, "g_q_v_nosig": gqv and not any1, "g_q_v_up2": gqv and any2,
                      "vu_q": vq, "vu_q_nosig": vq and not any1, "vu_q_up2": vq and any2})
            # first buying quarter: a tracked holder bought this quarter (new / add) but no holder has a 2-quarter streak;
            # new = a tracked holder entered the top 10 this quarter (no 2-quarter streak either)
            first = any1 and not any2
            new_ = (hk[0] == "new" or ss[0] == "new") and not any2
            m.update({"g_first": f["g"] and first, "g_new": f["g"] and new_, "g_q_v_up1": gqv and any1,
                      "g_q_v_first": gqv and first, "g_q_v_new": gqv and new_})
            mt, qn, ih, gm2 = mom_t.get(c), quint[c], ind_heat.get(p0[c].get("ind")), gm2_of(c)
            m.update({"g_q_v_mlo": gqv and mt == 0, "g_q_v_mmid": gqv and mt == 1, "g_q_v_mhi": gqv and mt == 2,
                      "g_q_v_small": gqv and qn <= 1, "g_q_v_midcap": gqv and qn == 2, "g_q_v_large": gqv and qn >= 3,
                      "g_q_v_iup": gqv and ih is not None and ih > 0, "g_q_v_idn": gqv and ih is not None and ih <= 0,
                      "g_q_v_gm2": gqv and gm2 is True, "g_q_v_nogm2": gqv and gm2 is False,
                      "g_gm2": f["g"] and gm2 is True, "g_iup": f["g"] and ih is not None and ih > 0})
            pg_ = f["peg"]
            pgt = None if pg_ is None or not peg_cut else 0 if pg_ < peg_cut[0] else 1 if pg_ < peg_cut[1] else 2
            m.update({"g_q_v_peglo": gqv and pgt == 0, "g_q_v_pegmid": gqv and pgt == 1, "g_q_v_peghi": gqv and pgt == 2,
                      "g_q_v_nopeg": gqv and pg_ is None})
            m.update({"pr_elig": c in PR["elig"], "pr_short": c in PR["short"], "pr_top": c in PR["top"], "pr_top3": c in PR["top3"],
                      "pr_top_qv": c in PR["top"] and gqv, "pr_top_noqv": c in PR["top"] and not gqv})
            ac = f["acc"]
            m.update({"g_acc": f["g"] and ac is not None and ac >= 10, "g_dec": f["g"] and ac is not None and ac <= -10,
                      "g_f_acc": gf and ac is not None and ac >= 10})
            m.update({"g_f": gf, "g_f_nosig": gf and not any1, "g_f_up2": gf and any2, "g_f_vc": gfv, "g_f_vc_low": gfl,
                      "g_f_vc_low_up2": gfl and any2, "vc": f["vc"], "vc_up2": f["vc"] and any2, "vu": f["vu"],
                      "vu_nosig": f["vu"] and not any1, "vu_up2": f["vu"] and any2, "vu_f": vuf, "vu_f_nosig": vuf and not any1,
                      "vu_f_up1": vuf and any1, "vu_f_up2": vuf and any2})
            return [g for g in GROUPS if m[g]]

        cnt = {g: 0 for g in GROUPS}
        for c in U:
            ex = {}
            for h in exits:
                if c in ret[h] and bm[h]["mkt"] is not None:
                    ex[h] = (ret[h][c] - bm[h]["mkt"], ret[h][c] - bm[h]["q"][quint[c]])
            pe_ = prer[c] - pre_m if c in prer else None
            for g in member(c):
                cnt[g] += 1
                obs[g].append((P, c, ex, pe_))
        per_date.append({"period": P, "entry": E, "exits": exits, "pre": pre, "universe": len(U), "n": cnt,
                         "mkt": {h: bm[h]["mkt"] for h in exits}})
        log(f"  {P} entry {E} rf={rf} universe={len(U)} hk_up1={cnt['hk_up1']} hk_up2={cnt['hk_up2']} ss_up1={cnt['ss_up1']} "
            f"g={cnt['g']} gv={cnt['gv']} g_f={cnt['g_f']} g_f_vc={cnt['g_f_vc']} g_f_vc_low={cnt['g_f_vc_low']} "
            f"vc={cnt['vc']} vu={cnt['vu']} vu_f={cnt['vu_f']} vu_f_up2={cnt['vu_f_up2']} mkt3m={bm.get(91, {}).get('mkt')}")

    # summary per group x horizon x benchmark
    summ = {}
    for g in GROUPS:
        s = {"n_obs": len(obs[g]), "n_per_date": round(len(obs[g]) / len(sig), 1)}
        pres = [o[3] for o in obs[g] if o[3] is not None]
        s["pre_ex_mean"] = round(statistics.mean(pres), 4) if pres else None
        for h in R["horizons"]:
            for bi, bn in ((0, "mkt"), (1, "size")):
                xs = [o[2][h][bi] for o in obs[g] if h in o[2]]
                byd = {}
                for o in obs[g]:
                    if h in o[2]:
                        byd.setdefault(o[0], []).append(o[2][h][bi])
                dm = [statistics.mean(v) for v in byd.values()]
                s[f"{h}_{bn}"] = None if not xs else {
                    "mean": round(statistics.mean(dm), 4), "median": round(statistics.median(xs), 4),
                    "hit": round(sum(1 for x in xs if x > 0) / len(xs), 3), "dates_pos": sum(1 for x in dm if x > 0),
                    "dates": len(dm), "t": None if tstat(dm) is None else round(tstat(dm), 2), "n": len(xs)}
        summ[g] = s
    # paired differences on the same signal dates (group A minus group B, size-adjusted excess)
    def date_means(g, h):
        byd = {}
        for o in obs[g]:
            if h in o[2]:
                byd.setdefault(o[0], []).append(o[2][h][1])
        return {p: statistics.mean(v) for p, v in byd.items()}
    PAIRS = [("hk_add", "hk_down1"), ("hk_up2", "hk_down1"), ("ss_up1", "ss_down1"), ("g_any_up2", "g_nosig"),
             ("g_hk_up2", "g_nosig"), ("gv_any_up2", "gv_nosig"), ("gv_any_up1", "gv_nosig"), ("g", "all"), ("gv", "g"),
             ("g_any_up2", "nog_any_up2"),
             ("g_f", "g"), ("g_f_up2", "g_f_nosig"), ("g_f_vc", "g_f"), ("g_f_vc_low", "g_f"),
             ("vc", "all"), ("vu", "vc"), ("vu", "all"), ("vu_up2", "vu_nosig"), ("vu_f", "vu"), ("vu_f_up2", "vu_f_nosig"),
             ("vu_f_up1", "vu_f_nosig"), ("vc_up2", "vc"), ("g_acc", "g"), ("g_acc", "g_dec"), ("g_f_acc", "g_f"),
             ("g_q", "g"), ("g_q_v", "g_q"), ("g_q_v", "g"), ("g_q_v", "g_f"), ("g_q_v", "g_f_vc_low"), ("g_q_v_up2", "g_q_v_nosig"),
             ("vu_q", "vu"), ("vu_q_up2", "vu_q_nosig"), ("vu_q_up2", "vu_f_up2"), ("vu_q_up2", "vc"),
             ("g_first", "g_nosig"), ("g_new", "g_nosig"), ("g_q_v_first", "g_q_v_nosig"), ("g_q_v_new", "g_q_v_nosig"),
             ("g_q_v_first", "g_q_v_up2"), ("g_q_v_up1", "g_q_v_nosig"),
             ("g_q_v_mhi", "g_q_v_mlo"), ("g_q_v_mlo", "g_q_v"), ("g_q_v_mhi", "g_q_v"),
             ("g_q_v_small", "g_q_v_large"), ("g_q_v_small", "g_q_v"),
             ("g_q_v_iup", "g_q_v_idn"), ("g_q_v_iup", "g_q_v"), ("g_q_v_gm2", "g_q_v_nogm2"), ("g_q_v_gm2", "g_q_v"),
             ("g_gm2", "g"), ("g_iup", "g"),
             ("pr_elig", "g"), ("pr_short", "g"), ("pr_top", "g"), ("pr_top", "pr_elig"), ("pr_top", "g_q_v"), ("pr_top3", "pr_top"),
             ("pr_top_qv", "pr_top_noqv"),
             ("g_q_v_peglo", "g_q_v_peghi"), ("g_q_v_peglo", "g_q_v"), ("g_q_v_nopeg", "g_q_v")]
    pairs = {}
    for a, b in PAIRS:
        for h in R["horizons"]:
            A, Bm = date_means(a, h), date_means(b, h)
            d = [A[p] - Bm[p] for p in A if p in Bm]
            pairs[f"{a}-{b}@{h}"] = None if not d else {"mean": round(statistics.mean(d), 4), "pos": sum(1 for x in d if x > 0),
                                                        "dates": len(d), "t": None if tstat(d) is None else round(tstat(d), 2)}
    doc = {"pairs": pairs,"generated_at": t0.strftime("%Y-%m-%d %H:%M"), "rules": {k: list(v) if isinstance(v, tuple) else v for k, v in R.items()},
           "signal_periods": sig, "per_date": per_date, "summary": summ, "events_ok": ev_ok, "http": dict(em.STATS),
           "obs": {g: [[o[0], o[1]] for o in obs[g]] for g in ("gv_any_up2", "g_any_up2", "vu_f_up2", "g_f_vc_low", "g_f_vc_low_up2")}}
    path = os.path.join(DATA_DIR, f"instbt_{t0.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    log(f"saved {os.path.relpath(path, ROOT)} http={em.STATS}")
    log("group            n/date  pre91  | 3m mkt mean  t   pos/T  hit | 3m size mean t  | 6m size mean  t   pos/T  hit")
    for g in GROUPS:
        s = summ[g]
        a, b, c = s.get("91_mkt") or {}, s.get("91_size") or {}, s.get("182_size") or {}
        log(f"{g:16s} {s['n_per_date']:7.1f} {s['pre_ex_mean'] if s['pre_ex_mean'] is not None else float('nan'):+.3f} | "
            f"{a.get('mean', float('nan')):+.4f} {a.get('t') or 0:5.2f} {a.get('dates_pos', 0):2d}/{a.get('dates', 0):2d} {a.get('hit', 0):.2f} | "
            f"{b.get('mean', float('nan')):+.4f} {b.get('t') or 0:5.2f} | "
            f"{c.get('mean', float('nan')):+.4f} {c.get('t') or 0:5.2f} {c.get('dates_pos', 0):2d}/{c.get('dates', 0):2d} {c.get('hit', 0):.2f}")
    log("paired (size-adjusted, same dates): A-B  mean  pos/dates  t")
    for k, v in pairs.items():
        if v:
            log(f"  {k:28s} {v['mean']:+.4f} {v['pos']:2d}/{v['dates']:2d} {v['t'] if v['t'] is not None else float('nan'):+.2f}")
    return path
