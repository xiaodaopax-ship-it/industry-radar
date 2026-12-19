"""US data-layer self check (offline): python -m radar.smoke
Covers the value channel (radar/quality.py metrics / fails / channel) and the full-market lookup on the local files."""
import json
import sys

N_FAIL = []


def check(name, ok, detail=""):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {detail}".rstrip())
    if not ok:
        N_FAIL.append(name)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    from . import quality as Q, heat
    from .build import latest_raw, model
    ys = ["2021", "2022", "2023", "2024", "2025"]
    it = {"eq": {"2020": 90.0, "2021": 100.0, "2022": 110.0, "2023": -5.0, "2024": 120.0, "2025": 130.0},
          "bs": {"cash": 50.0, "ltd": 80.0, "gw": 10.0}}
    for i, y in enumerate(ys):
        it[y] = {"rev": 1000.0 * 1.05 ** i, "ni": 20.0, "ocf": 30.0, "cx": 10.0, "div": 5.0, "bb": 5.0}
    m = Q.metrics(it, ys)
    check("metrics: ROE on average equity, equity <= 0 years skipped, FCF, conversion, CAGR, net debt / FCF",
          abs(m["roe"][0] - 20 / 95 * 100) < 1e-9 and m["roe"][2] is None and abs(m["roe"][3] - 20 / 120 * 100) < 1e-9
          and m["n_roe"] == 4 and m["fcf_pos"] == 5
          and abs(m["conv"] - 1.5) < 1e-12 and abs(m["cagr"] - 5.0) < 1e-9 and abs(m["nd_fcf"] - 1.5) < 1e-12,
          str({k: m[k] for k in ("n_roe", "roe_med", "conv", "cagr", "nd_fcf")}))
    check("fails: revenue below $200M is the only failing rule of the synthetic company", Q.fails(m) == ["small"], str(Q.fails(m)))
    m2 = Q.metrics({**it, "2025": {**it["2025"], "ni": -1.0}}, ys)
    check("fails: a loss in the latest fiscal year fails 'np'", "np" in Q.fails(m2), str(Q.fails(m2)))
    from .us import margin_pair
    fr = lambda d: {"q0": {k: {"val": v} for k, v in d.get("q0", {}).items()}, "q0_ly": {k: {"val": v} for k, v in d.get("q0_ly", {}).items()}}
    srcs = [("gp", False, fr({"q0": {1: 40}, "q0_ly": {3: 30}})), ("cor", True, fr({"q0": {1: 70, 2: 60, 3: 50}, "q0_ly": {1: 65, 2: 55, 3: 45}}))]
    a, b, c = margin_pair(1, srcs, 100, 100), margin_pair(2, srcs, 100, 100), margin_pair(3, srcs, 100, 100)
    check("margin_pair: one source per filer (both quarters first), revenue minus cost when the margin tag is missing",
          a == (30.0, 35.0, "cor") and b == (40.0, 45.0, "cor") and c == (50.0, 55.0, "cor")
          and margin_pair(1, srcs[:1], 100, 100) == (40.0, None, "gp") and margin_pair(9, srcs, 100, 100) == (None, None, None),
          str((a, b, c)))
    from . import changes as CH
    doc = {"keys": [{"k": "2026-10-20", "sets": {"vc": {"A": "a", "B": "b"}}}, {"k": "2026-10-27", "sets": {"vc": {"A": "a", "C": "c"}}}]}
    d = CH.diff(doc, "2026-11-03", {"vc": {"A": "a", "D": "d"}})
    check("changes.diff: compares with the latest earlier date; entered / left lists",
          d["prev"] == "2026-10-27" and d["views"]["vc"]["in"] == [["D", "d"]] and d["views"]["vc"]["out"] == [["C", "c"]]
          and CH.diff({"keys": []}, "2026-11-03", {"vc": {"A": "a"}})["views"]["vc"]["in"] == [], json.dumps(d["views"]))
    check("changes.is_vu: gap rule, cyclical / recent revenue drop excluded, financial uses implied ROE",
          CH.is_vu({"ig_gap": -6}) and not CH.is_vu({"ig_gap": -4}) and not CH.is_vu({"ig_gap": -20, "cyclical": True})
          and not CH.is_vu({"ig_gap": -20}, -15) and CH.is_vu({"group": "fin", "iroe": 8, "roe_med": 12}) and CH.is_vu({"igs": "lo"}))
    big = [("cor", True, fr({"q0": {1: 900}, "q0_ly": {1: 120}}))]
    check("margin_pair: a cost line far above revenue is dropped (different scope)", margin_pair(1, big, 100, 100, cap_low=-100)[0] is None)
    # coverage of Yahoo-sourced blocks in the latest raw snapshot: Yahoo can stop filling a field without an error
    # (2026-12-08: TotalRevenue / DilutedAverageShares came back empty and every leader lost its fundamentals)
    raw = latest_raw()
    Ld = (raw or {}).get("leaders") or {}
    n = len(Ld)
    cov = {k: sum(1 for v in Ld.values() if v.get(k)) for k in ("mkt", "fund", "px")}
    check("leaders coverage (latest raw): market data, fundamentals and 1-year prices each for >= 50% of the leader symbols",
          n > 0 and all(c >= 0.5 * n for c in cov.values()), f"symbols={n} " + " ".join(f"{k}={c}" for k, c in cov.items()))
    fnd = [v["fund"] for v in Ld.values() if v.get("fund")]
    check("leaders fundamentals (latest raw): revenue YoY and TTM revenue present for >= 80% of the rows that have fundamentals",
          bool(fnd) and sum(1 for f in fnd if f.get("yoy") is not None and f.get("rev_ttm")) >= 0.8 * len(fnd),
          f"rows={len(fnd)} with_yoy_ttm={sum(1 for f in fnd if f.get('yoy') is not None and f.get('rev_ttm'))}")
    # 数据核实 (radar/checks.py): question mapping, quarterly values with a derived Q4, TTM from four quarters
    from . import checks as CK
    d = {("2025-01-01", "2025-03-31"): 10.0, ("2025-04-01", "2025-06-30"): 11.0, ("2025-07-01", "2025-09-30"): 12.0,
         ("2025-01-01", "2025-09-30"): 33.0, ("2025-01-01", "2025-12-31"): 46.0, ("2026-01-01", "2026-03-31"): 14.0}
    check("checks: qkey maps the verify() question texts; Q4 = FY - 9-month YTD; TTM from four quarters",
          CK.qkey("股数增加的原因：增发、并购还是股权激励") == "dilution" and CK.qkey("内部人卖出是计划内减持（10b5-1）还是主动离场") == "insider"
          and CK.qkey("增速放缓：是去年基数高，还是需求在变弱") == "slowdown" and CK.qkey("两分钟故事：x") is None
          and CK.q_val(d, "2025-12-31") == 13.0 and CK.q_val(d, "2026-03-31") == 14.0
          and (CK.ttm({k: v for k, v in d.items() if CK._days(*k) < 100}) or {}).get("val") is None
          and CK.ttm({**{k: v for k, v in d.items() if CK._days(*k) < 100}, ("2025-10-01", "2025-12-31"): 13.0})["val"] == 50.0,
          str(CK.q_val(d, "2025-12-31")))
    doc, path = Q.latest()
    if not doc:
        check("quality file present (run python -m radar quality)", False)
    else:
        D = model(latest_raw(), with_ledger=False)
        V = D["vc"]
        R = Q.VALUE_RULES
        std = [r for r in V["rows"] if r["group"] == "std"]
        fin = [r for r in V["rows"] if r["group"] == "fin"]
        bad = [r["ticker"] for r in std if not (r["roe_med"] >= R["roe_median_min"] - 0.05 and r["roe_min"] >= R["roe_min_min"] - 0.05
               and r["fcf_pos"] >= R["fcf_pos_min"] and r["conv"] >= R["conv_min"] - 0.005 and r["cagr"] >= -0.05
               and (r["nd_fcf"] is None or r["nd_fcf"] <= R["nd_fcf_max"] + 0.05))]
        ranks = sorted(r["rank"] for r in std if r.get("rank"))
        check("value channel (real file): every standard row meets every rule, cyclical unranked, ranks 1..n, rows have market cap",
              not bad and ranks == list(range(1, V["n_ranked"] + 1)) and all(not r.get("rank") for r in std if r["cyclical"])
              and all(r["mcap"] for r in V["rows"]) and all(len(r["fy"]) == 5 for r in V["rows"]), f"pass={V['n_pass']} ranked={V['n_ranked']} bad={bad[:5]}")
        F = Q.FIN_RULES
        badf = [r["ticker"] for r in fin if not (r["eq"] >= F["eq_min"] and r["ni_pos"] >= F["ni_pos_min"] and r["roe_med"] >= F["roe_median_min"] - 0.05
                and r["roe_min"] >= F["roe_min_min"] - 0.05 and r["eq_cagr"] >= -0.05 and str(r["sic"]).zfill(4)[:2] in ("60", "61", "62", "63", "64", "67")
                and r["sic"] not in (6770, 6798, 6726))]
        fr = sorted(r["rank"] for r in fin if r.get("rank"))
        check("value channel financial (real file): every row is SIC 60-67 (not REIT / SPAC / fund) and meets the financial rules, ranks 1..n",
              not badf and fr == list(range(1, V["n_ranked_fin"] + 1)) and V["n_fin"] == len(fin), f"fin={len(fin)} bad={badf[:5]}")
        L = D["lookup"]
        ent = {e["ticker"] for e in D["entries"]}
        scr = {r[0] for r in L["rows"] if r[8] == "screen"}
        check("lookup: 'screen' rows == dashboard entries; every heat row with a US ticker is listed once",
              scr == ent and len({r[0] for r in L["rows"]}) == len(L["rows"]), f"rows={len(L['rows'])} screen={len(scr)} entries={len(ent)}")
        ko = next((r for r in L["rows"] if r[0] == "KO"), None)
        check("lookup real data: KO present and not in the screen (beverages are not a configured segment)",
              ko is not None and ko[8] == "no_seg", str(ko and ko[8]))
    print(f"SUMMARY: {'all' if not N_FAIL else len(N_FAIL)} {'checks passed' if not N_FAIL else 'checks FAILED: ' + '; '.join(N_FAIL)}")
    return 1 if N_FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
