"""数据核实 (display only): answers some of the evaluation cards' "下一步要验证" questions with data, per company.
Never part of the screen, factors, levels, conclusions, PEG, the ledger or the basket score.
    python -m radar checks   -> data/checks_<ts>.json, then rebuild

Only the questions a company's card actually asks are checked (the question text comes from radar/score.verify):
  insider   "内部人卖出是计划内减持（10b5-1）还是主动离场"
            Form 4 filings in the same lookback as the card (CFG form4.lookback_days), open-market sales (code S);
            a filing counts as planned when its 10b5-1 box (aff10b5One) is ticked or a footnote mentions Rule 10b5-1.
  dilution  "股数增加的原因"
            XBRL share movements of the last twelve months (FY + YTD - prior YTD): new issues, share-based compensation
            (awards, option exercises, ESPP), acquisitions, conversions, buybacks; as % of the shares outstanding (dei).
            Plus registration / prospectus filings (S-1, S-3, F-1, F-3, 424B*) of the last 365 days.
  runway    "现金还能撑多久，有没有融资计划"
            quarters of cash from the card (cash / TTM loss) and the same filing list.
  slowdown  "增速放缓：是去年基数高，还是需求在变弱"
            two-year revenue growth (this quarter vs two years earlier, annualised) now vs one quarter earlier, from
            companyfacts 3-month facts (Q4 = FY - 9-month YTD). Unchanged two-year growth = base effect.
  revisions "EPS 低于预期的原因，管理层是否下调了指引" and "前瞻与历史 PEG 背离"
            consensus EPS now vs 30 / 90 days ago and analyst up / down revisions (Yahoo earningsTrend). Guidance text
            itself is not parsed; a falling consensus after the report is the measurable trace of a cut.
Verdict per check: risk (风险成立) / ok (风险不成立) / mixed (部分成立) / na (数据不足), always with the numbers and a source link.
Thresholds in CHECK_RULES. Rules are fixed and not backtested; they describe the data, they are not buy / sell signals.
"""
import datetime as dt
import glob
import json
import os
import xml.etree.ElementTree as ET

from .net import Yahoo, raw as yraw, sec
from .paths import CACHE, CFG, DATA

CHECK_RULES = {
    "planned_ok": 0.7,          # >= 70% of sold value under a 10b5-1 plan -> mostly planned
    "planned_risk": 0.3,        # <= 30% -> mostly discretionary
    "form4_max": 15,            # Form 4 filings read per company (newest first)
    "runway_risk_q": 4,         # < 4 quarters of cash -> risk
    "runway_ok_q": 8,           # >= 8 quarters -> ok
    "g2_ok_pp": -3.0,           # two-year growth down by at most 3pt vs last quarter -> base effect
    "g2_risk_pp": -8.0,         # down by 8pt or more -> demand slowing
    "rev_risk_pct": -3.0,       # consensus EPS 30 days down >= 3% -> cut
    "rev_ok_pct": 1.0,          # up >= 1% (and 90 days not down >= 3%, upgrades >= downgrades) -> raised
    "rev90_risk_pct": -10.0,    # 90 days down >= 10% -> cut even when the last 30 days are flat
    "fin_forms": ["S-1", "S-1/A", "S-3", "S-3/A", "S-3ASR", "F-1", "F-1/A", "F-3", "F-3/A", "F-3ASR",
                  "424B1", "424B3", "424B4", "424B5", "424B7"],
}
# question text (prefix) -> check key; the cards' questions come from radar/score.verify / _fin_verify
QMAP = [("内部人卖出是计划内减持", "insider"), ("股数增加的原因", "dilution"), ("现金还能撑多久", "runway"),
        ("增速放缓：是去年基数高", "slowdown"), ("EPS 低于预期的原因", "revisions"), ("前瞻与历史 PEG 背离", "peg")]
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
SUB_URL = "https://data.sec.gov/submissions/CIK{:010d}.json"
SHARE_TAGS = {
    "new": ["StockIssuedDuringPeriodSharesNewIssues"],
    "sbc": ["StockIssuedDuringPeriodSharesShareBasedCompensation", "StockIssuedDuringPeriodSharesRestrictedStockAwardNetOfForfeitures",
            "StockIssuedDuringPeriodSharesStockOptionsExercised", "StockIssuedDuringPeriodSharesEmployeeStockPurchasePlans",
            "StockIssuedDuringPeriodSharesVestingOfRestrictedStockUnits"],
    "acq": ["StockIssuedDuringPeriodSharesAcquisitions"],
    "conv": ["StockIssuedDuringPeriodSharesConversionOfConvertibleSecurities", "ConversionOfStockSharesIssued1"],
    "buy": ["StockRepurchasedDuringPeriodShares", "TreasuryStockSharesAcquired"],
}
SHARE_T = {"new": "增发", "sbc": "股权激励（授予、期权行权、员工持股）", "acq": "并购发股", "conv": "可转债 / 优先股转股", "buy": "回购"}
REV_TAGS = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenueFromContractWithCustomerIncludingAssessedTax",
            "SalesRevenueNet"]


def log(m):
    print(m, flush=True)


def _cached(name, url, days):
    from .research import _cached_json
    return _cached_json(name, url, days)


def _d(s):
    return dt.date.fromisoformat(s[:10])


def _days(a, b):
    return (_d(b) - _d(a)).days


def qkey(text):
    return next((k for p, k in QMAP if str(text).startswith(p)), None)


# ----------------------------------------------------------------------------- SEC pieces
def facts(cik, tags, unit):
    """{tag: {(start, end): val}} for duration facts of the tags (latest filing wins)."""
    d = _cached(f"facts_{cik}.json", FACTS_URL.format(cik), 7) or {}
    g = ((d.get("facts") or {}).get("us-gaap") or {})
    out = {}
    for t in tags:
        best = {}
        for f in ((g.get(t) or {}).get("units") or {}).get(unit, []):
            if f.get("start") and f.get("end") and f.get("val") is not None:
                k = (f["start"], f["end"])
                if k not in best or (f.get("filed") or "") >= best[k][1]:
                    best[k] = (f["val"], f.get("filed") or "")
        if best:
            out[t] = {k: v for k, (v, _) in best.items()}
    dei = ((d.get("facts") or {}).get("dei") or {}).get("EntityCommonStockSharesOutstanding") or {}
    so = sorted(((f.get("end") or "", f.get("val")) for f in (dei.get("units") or {}).get("shares", []) if f.get("val")), reverse=True)
    if not so:
        cs = (g.get("CommonStockSharesOutstanding") or {}).get("units", {}).get("shares", [])
        so = sorted(((f.get("end") or "", f.get("val")) for f in cs if f.get("val")), reverse=True)
    return out, (so[0] if so else None)


def ttm(d):
    """Twelve months to the latest period: FY if the latest period is annual, else FY + YTD - prior YTD, else the sum of
    four 3-month values (Q4 = FY - 9-month YTD)."""
    from .valuation import _ttm_one
    if not d:
        return None
    x = _ttm_one(d)
    if x:
        return x
    end = max(e for _, e in d)
    e0 = _d(end)
    qs = [q_val(d, (e0 - dt.timedelta(days=91 * i)).isoformat()) for i in range(4)]
    if all(v is not None for v in qs):
        return {"end": end, "val": sum(qs), "how": "4 quarters"}
    return None


def q_val(d, end, tol=20):
    """3-month value of a duration concept for the quarter ending near `end` (Q4 = FY - 9-month YTD)."""
    near = [(abs(_days(e, end)), s, e, v) for (s, e), v in d.items() if abs(_days(e, end)) <= tol]
    q = sorted(x for x in near if 80 <= _days(x[1], x[2]) <= 100)
    if q:
        return q[0][3]
    fy = sorted(x for x in near if 350 <= _days(x[1], x[2]) <= 380)
    if fy:
        _, s, e, v = fy[0]
        n9 = [v2 for (s2, e2), v2 in d.items() if abs(_days(s2, s)) <= 7 and 255 <= _days(s2, e2) <= 290]
        if n9:
            return v - n9[0]
    return None


def filings(cik):
    """Recent filings (form, date, acc, doc) from the full submissions JSON (3-day cache, shared with radar/research)."""
    d = _cached(f"subfull_{cik}.json", SUB_URL.format(cik), 3) or {}
    rec = (d.get("filings") or {}).get("recent") or {}
    return [{"form": f, "date": a, "acc": b, "doc": c} for f, a, b, c in
            zip(rec.get("form", []), rec.get("filingDate", []), rec.get("accessionNumber", []), rec.get("primaryDocument", []))]


def form4_planned(cik, f):
    """Open-market sales of one Form 4 and whether the filing is marked as made under a Rule 10b5-1 plan (cached)."""
    path = os.path.join(CACHE, f"f4b_{f['acc']}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{f['acc'].replace('-', '')}/{f['doc'].split('/')[-1]}"
    try:
        root = ET.fromstring(sec(url, as_json=False))
    except Exception:  # noqa: BLE001
        return None
    flag = (root.findtext("aff10b5One") or "").strip().lower() in ("1", "true")
    notes = " ".join((n.text or "") for n in root.findall("footnotes/footnote")).lower()
    planned = flag or "10b5-1" in notes or "10b5 - 1" in notes
    val = 0.0
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        if (tx.findtext("transactionCoding/transactionCode") or "").strip() != "S":
            continue
        try:
            val += float(tx.findtext("transactionAmounts/transactionShares/value") or 0) * float(
                tx.findtext("transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
    out = {"date": f["date"], "planned": planned, "flag": flag, "sold": round(val)}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    return out


# ----------------------------------------------------------------------------- checks
R = CHECK_RULES
EDGAR = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type={t}&dateb=&owner=include&count=40"


def pct(x, d=0):
    return f"{x:+.{d}f}%"


def c_insider(cik, fl, since):
    f4 = [f for f in fl if f["form"] == "4" and f["date"] >= since][: R["form4_max"]]
    rows = [x for x in (form4_planned(cik, f) for f in f4) if x]
    sold = [x for x in rows if x["sold"] > 0]
    src = EDGAR.format(cik=cik, t="4")
    if not sold:
        return {"st": "na", "txt": f"近 {CFG['form4']['lookback_days']} 天读取的 {len(rows)} 份 Form 4 里没有公开市场卖出", "src": src}
    tot = sum(x["sold"] for x in sold)
    pl = sum(x["sold"] for x in sold if x["planned"])
    sh = pl / tot if tot else 0
    st = "ok" if sh >= R["planned_ok"] else "risk" if sh <= R["planned_risk"] else "mixed"
    lab = {"ok": "以计划内减持为主", "risk": "以主动卖出为主", "mixed": "计划内和主动卖出都有"}[st]
    return {"st": st, "txt": f"{lab}：近 {CFG['form4']['lookback_days']} 天 {len(sold)} 份 Form 4 卖出约 {tot / 1e6:.1f} 百万美元，"
                             f"其中 {sh * 100:.0f}% 标注 10b5-1 计划（读取最近 {len(rows)} 份）", "src": src,
            "n": {"sold_usd": round(tot), "planned_share": round(sh, 3), "filings": len(rows)}}


def fin_filings(fl):
    since = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    xs = [f for f in fl if f["form"] in R["fin_forms"] and f["date"] >= since]
    reg = [f for f in xs if not f["form"].startswith("424B")]
    pro = [f for f in xs if f["form"].startswith("424B")]
    parts = []
    if reg:
        parts.append(f"注册申报 {len(reg)} 份（最近 {reg[0]['form']} {reg[0]['date']}）")
    if pro:
        parts.append(f"招股说明书 424B {len(pro)} 份（最近 {pro[0]['date']}，可能是股票也可能是债券发行）")
    return xs, ("近 12 个月" + "；".join(parts)) if parts else "近 12 个月没有 S-1 / S-3 / F-1 / F-3 / 424B 申报"


def c_dilution(cik, fl, dil):
    tags = [t for v in SHARE_TAGS.values() for t in v]
    F, so = facts(cik, tags, "shares")
    comp = {}
    for k, ts in SHARE_TAGS.items():
        v = 0.0
        hit = False
        for t in ts:
            x = ttm(F.get(t))
            if x and x["val"]:
                v += x["val"]
                hit = True
        if hit:
            comp[k] = v
    _, ftxt = fin_filings(fl)
    src = EDGAR.format(cik=cik, t="10-Q")
    if not comp or not so:
        return {"st": "na", "txt": f"XBRL 里没有可用的股份变动科目（{'缺总股本' if not so else '没有增发 / 激励 / 并购发股科目'}）；{ftxt}", "src": src}
    base = so[1]
    p = {k: v / base * 100 for k, v in comp.items()}
    up = {k: v for k, v in p.items() if k != "buy" and v > 0}
    main = max(up, key=up.get) if up else None
    desc = "，".join(f"{SHARE_T[k]} {v:.1f}%" for k, v in sorted(p.items(), key=lambda kv: -kv[1]) if abs(v) >= 0.05)
    expl = sum(up.values())
    xs, _ = fin_filings(fl)
    part = dil is not None and dil > 0 and expl < 0.5 * dil
    if not main:
        st, lab = "na", "增加的来源没有对应科目"
    elif part:
        st = "risk" if xs else "na"
        lab = (f"打了标签的股份变动只解释约 {expl:.1f} 个百分点（卡片稀释 {pct(dil, 1)}）"
               + ("；有融资申报，未解释的部分可能是增发（如 ATM 市价增发）或并购" if xs else "，其余来源在 XBRL 里看不出来，要看 10-Q 权益变动表"))
    elif main in ("new", "acq", "conv"):
        st, lab = "risk", f"主要来自{SHARE_T[main]}"
    else:
        st, lab = "mixed", "主要来自股权激励（持续稀释，但不是融资）"
    tail = "" if part else f"（卡片上的稀释 {pct(dil or 0, 1)} 是稀释加权股数同比）"
    return {"st": st, "txt": f"{lab}。近 12 个月打了标签的股份变动占总股本：{desc}{tail}；{ftxt}",
            "src": src, "n": {k: round(v, 2) for k, v in p.items()}}


def c_runway(cik, fl, runway):
    xs, ftxt = fin_filings(fl)
    src = EDGAR.format(cik=cik, t="S-3")
    if runway is None:
        return {"st": "na", "txt": f"没有现金跑道数据（TTM 未亏损或缺现金）；{ftxt}", "src": src}
    st = "risk" if runway < R["runway_risk_q"] else "ok" if runway >= R["runway_ok_q"] else "mixed"
    lab = {"risk": "现金偏紧", "mixed": "现金够一到两年", "ok": "现金充足"}[st]
    plan = "（已有融资申报，后续可能增发稀释）" if xs else ("（没有融资申报，若亏损不收窄，可能要新融资）" if st != "ok" else "")
    return {"st": st, "txt": f"{lab}：现金约够 {runway} 个季度；{ftxt}{plan}", "src": src}


def c_slowdown(cik, q_end):
    F, _ = facts(cik, REV_TAGS, "USD")
    src = EDGAR.format(cik=cik, t="10-Q")
    if not q_end:
        return {"st": "na", "txt": "没有季度截止日", "src": src}
    e0 = _d(q_end)
    E = lambda days: (e0 - dt.timedelta(days=days)).isoformat()
    best = None
    for t in REV_TAGS:
        d = F.get(t)
        if not d:
            continue
        v = [q_val(d, x) for x in (q_end, E(365), E(730), E(91), E(456), E(821))]
        if v[0] and v[2] and v[3] and v[5]:
            best = (t, v)
            break
    if not best:
        return {"st": "na", "txt": "companyfacts 里凑不齐两年前的季度营收", "src": src}
    t, (r0, r1, r2, p0, p1, p2) = best
    g2 = ((r0 / r2) ** 0.5 - 1) * 100 if r2 > 0 and r0 > 0 else None
    g2p = ((p0 / p2) ** 0.5 - 1) * 100 if p2 > 0 and p0 > 0 else None
    yoy = (r0 / r1 - 1) * 100 if r1 else None
    yly = (r1 / r2 - 1) * 100 if r2 else None
    if g2 is None or g2p is None:
        return {"st": "na", "txt": "营收为负或为零，算不出两年复合增速", "src": src}
    dd = g2 - g2p
    st = "ok" if dd >= R["g2_ok_pp"] else "risk" if dd <= R["g2_risk_pp"] else "mixed"
    lab = {"ok": "两年复合增速没有明显下降，放缓主要是去年基数高", "risk": "两年复合增速也在下降，需求在变弱",
           "mixed": "两年复合增速小幅下降，部分是基数、部分是需求"}[st]
    if g2 < 0:
        st, lab = ("risk" if st == "risk" else "mixed"), lab + "；但两年复合增速为负，营收规模还没回到两年前"
    return {"st": st, "txt": f"{lab}：本季同比 {pct(yoy or 0)}，去年同季同比 {pct(yly or 0)}；两年复合增速 {g2:.0f}%，上一季 {g2p:.0f}%"
                             f"（{dd:+.0f}pt，SEC {t}）", "src": src,
            "n": {"yoy": round(yoy, 1) if yoy is not None else None, "yoy_ly": round(yly, 1) if yly is not None else None,
                  "g2": round(g2, 1), "g2_prev": round(g2p, 1)}}


def c_revisions(yh, ticker, key):
    s = yh.summary(ticker, "earningsTrend")
    tr = {t.get("period"): t for t in ((s or {}).get("earningsTrend") or {}).get("trend") or []}
    src = f"https://finance.yahoo.com/quote/{ticker}/analysis"
    out = {}
    for per in ("0q", "+1q", "0y", "+1y"):
        t = tr.get(per) or {}
        et, er = t.get("epsTrend") or {}, t.get("epsRevisions") or {}
        cur, d30, d90 = yraw(et, "current"), yraw(et, "30daysAgo"), yraw(et, "90daysAgo")
        out[per] = {"cur": cur, "d30": d30, "d90": d90, "up30": yraw(er, "upLast30days"), "dn30": yraw(er, "downLast30days")}
    per = "0y" if key == "revisions" else "+1y"
    x = out[per]
    if not x["cur"] or not x["d30"]:
        return {"st": "na", "txt": "Yahoo 没有可用的一致预期变化数据", "src": src}
    if x["d30"] > 0 and x["cur"] <= 0:
        return {"st": "risk", "txt": f"一致预期由盈转亏：{'本财年' if per == '0y' else '下一财年'} EPS 预期 30 天前 {x['d30']:.2f}，现在 {x['cur']:.2f}", "src": src}
    if x["cur"] <= 0 or x["d30"] <= 0:
        return {"st": "na", "txt": f"预期 EPS 为负或接近零（现在 {x['cur']:.2f}，30 天前 {x['d30']:.2f}），百分比变化没有意义", "src": src}
    c30 = (x["cur"] / x["d30"] - 1) * 100
    c90 = (x["cur"] / x["d90"] - 1) * 100 if x["d90"] and x["d90"] > 0 else None
    up, dn = int(x["up30"] or 0), int(x["dn30"] or 0)
    if c30 <= R["rev_risk_pct"] or (c90 is not None and c90 <= R["rev90_risk_pct"]) or (dn >= 3 and dn >= 2 * up):
        st = "risk"
    elif c30 >= R["rev_ok_pct"] and (c90 is None or c90 >= R["rev_risk_pct"]) and up >= dn:
        st = "ok"
    else:
        st = "mixed"
    name = "本财年" if per == "0y" else "下一财年"
    lab = {"risk": "一致预期被下修", "ok": "一致预期在上修", "mixed": "一致预期基本持平"}[st]
    ud = f"，近 30 天上调 {int(x['up30'] or 0)} 家、下调 {int(x['dn30'] or 0)} 家" if x["up30"] is not None or x["dn30"] is not None else ""
    return {"st": st, "txt": f"{lab}：{name} EPS 预期 30 天 {pct(c30, 1)}" + (f"，90 天 {pct(c90, 1)}" if c90 is not None else "") + ud
                             + "（指引原文没有解析，预期变化是指引调整的可量化痕迹）", "src": src,
            "n": {"per": per, "c30": round(c30, 2), "c90": round(c90, 2) if c90 is not None else None}}


def run():
    from .build import latest_raw, model
    t0 = dt.datetime.now()
    raw = latest_raw()
    D = model(raw, with_ledger=False)
    since = raw.get("form4_since") or (dt.date.today() - dt.timedelta(days=CFG["form4"]["lookback_days"])).isoformat()
    need = {}
    for e in D["entries"]:
        ks = {qkey(q) for q in e.get("verify") or []} - {None}
        if not ks:
            continue
        cik = e.get("cik") or ((e.get("eps_h") or {}).get("cik") if e.get("market") == "US" and "." not in e["ticker"] else None)
        x = need.setdefault(e["ticker"], {"cik": cik, "keys": set(), "e": e})
        x["keys"] |= ks
        x["cik"] = x["cik"] or cik
    log(f"checks: {len(need)} companies with checkable questions; keys "
        + str({k: sum(1 for v in need.values() if k in v["keys"]) for _, k in QMAP}))
    yh, yh_err = None, None
    prev = (latest() or {})
    prev_items, prev_at = prev.get("items") or {}, (prev.get("fetched_at") or "")[:10]
    items, cnt, failed = {}, {}, {}
    for i, (t, x) in enumerate(sorted(need.items()), 1):
        e, cik, res = x["e"], x["cik"], {}
        fl = None
        if os.environ.get("CHECKS_TRACE"):
            log(f"  {i} {t} cik={cik} keys={sorted(x['keys'])}")
        # each check on its own: a failed source (Yahoo without VPN, an SEC timeout) only affects its own checks, and the
        # previous run's verdict is carried over with its date instead of leaving the question unanswered
        for k in sorted(x["keys"]):
            try:
                if k in ("revisions", "peg"):
                    if yh is None and yh_err is None:
                        try:
                            yh = Yahoo()
                        except Exception as err:  # noqa: BLE001
                            yh_err = f"{type(err).__name__}: {err}"
                            log(f"  Yahoo unavailable ({yh_err}); revision checks carried over from the previous file")
                    if yh is None:
                        raise RuntimeError(yh_err)
                    res[k] = c_revisions(yh, t, k)
                elif not cik:
                    res[k] = {"st": "na", "txt": "不是 SEC 申报公司（没有 CIK），这一项只能看当地交易所的原始披露", "src": None}
                else:
                    if fl is None:
                        fl = filings(cik)
                    if k == "insider":
                        res[k] = c_insider(cik, fl, since)
                    elif k == "dilution":
                        res[k] = c_dilution(cik, fl, e.get("dilution"))
                    elif k == "runway":
                        res[k] = c_runway(cik, fl, (e.get("d") or {}).get("runway"))
                    elif k == "slowdown":
                        res[k] = c_slowdown(cik, e.get("q_end"))
            except Exception as err:  # noqa: BLE001
                failed[k] = failed.get(k, 0) + 1
                old = (prev_items.get(t) or {}).get(k)
                if old:
                    res[k] = {**old, "txt": old["txt"].split("（沿用 ")[0] + f"（沿用 {old.get('as_of') or prev_at} 的核实结果，本次 {type(err).__name__}）",
                              "as_of": old.get("as_of") or prev_at}
                if yh_err is None or k not in ("revisions", "peg"):
                    log(f"  {t} {k}: {type(err).__name__}: {err}")
        for k, v in res.items():
            cnt.setdefault(k, {}).setdefault(v["st"], 0)
            cnt[k][v["st"]] += 1
        items[t] = res
        if i % 25 == 0:
            log(f"  checks {i}/{len(need)}")
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, f"checks_{t0:%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"fetched_at": t0.isoformat(timespec="seconds"), "raw_quarter": raw.get("quarter"), "rules": CHECK_RULES,
                   "qmap": QMAP, "counts": cnt, "failed": failed, "items": items}, f, ensure_ascii=False)
    log(f"saved {os.path.relpath(path)}: companies={len(items)} verdicts={cnt} failed={failed}")
    return path


def latest():
    fs = sorted(glob.glob(os.path.join(DATA, "checks_*.json")))
    if not fs:
        return None
    with open(fs[-1], encoding="utf-8") as f:
        return json.load(f)


def attach(entries, doc):
    """e["vchk"][i] = verdict for e["verify"][i] (None when the question is not checkable or was not checked)."""
    it = (doc or {}).get("items") or {}
    n = 0
    for e in entries:
        res = it.get(e["ticker"]) or {}
        e["vchk"] = [res.get(qkey(q)) for q in e.get("verify") or []]
        n += sum(1 for v in e["vchk"] if v)
    return n
