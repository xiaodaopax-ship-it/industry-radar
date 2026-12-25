"""Command line entry point.

    python -m radar fetch    fetch live data, save a snapshot, build the site
    python -m radar build    rebuild the site from the latest snapshot (no network)
    python -m radar heat     market-wide industry heat map (all SEC filers grouped by SIC), then rebuild
    python -m radar valuation  cash-flow valuation inputs (SEC companyfacts / Yahoo, 10y Treasury), resumable,
                             then rebuild; display only (add --refresh to ignore the per-company cache)
    python -m radar ledger   valuation ledger: append one record per US ticker (default parameters) for the latest raw +
                             valuation files to data/ledger/us_ledger.jsonl (append-only, idempotent), then rebuild
    python -m radar forward  forward tracking of the ledger tags: price return after each record vs the same-date median
                             (offline, from the ledger only) -> data/ledger/us_forward.json; display only
    python -m radar px       1-year weekly closes for the intersection view (Yahoo chart, value channel and screen), then
                             rebuild; display only
    python -m radar milestones  quarterly milestone tracker from SEC filings (segment revenue / operating income, external
                             revenue, guidance vs actual, new milestone statements) for radar/milestones.WATCH, then rebuild
    python -m radar regime   市场状态: index drawdown + event study, VIX, Treasury yields, dollar, sector ETFs vs SPY
                             (Yahoo closes), then rebuild; display only
    python -m radar pead     research only: revenue-acceleration event study (SEC frames + Yahoo closes), then rebuild
    python -m radar overseas overseas watch list (Korean memory makers, Korean semiconductor ETFs, KOSPI, USD/KRW with US
                             peers): Yahoo chart + quote summary, then rebuild; display only, outside the US screen
    python -m radar checks   数据核实: answer the checkable "要验证" questions of the cards with data (Form 4 10b5-1, XBRL share
                             movements, financing filings, two-year growth, consensus revisions), then rebuild; display only
    python -m radar pharma   盈利医药重新定价 panel (profitable health-care, valuation, guidance raises in 8-K releases, consensus
                             trend), then rebuild; display only
    python -m radar pharmabt research only: point-in-time backtest of that panel's signals, then rebuild
    python -m radar zh       list companies still shown with an English description -> data/zh_todo.json;
                             --apply FILE merges Chinese one-liners into config/profiles_zh.json, then rebuild
    python -m radar oppbt    research only: point-in-time backtest of the 全行业机会清单 composite score, then rebuild
    python -m radar research extract filing evidence (10-K, 8-K, XBRL R&D, Yahoo profile) for
                             research-priority pools, leaders and companies with research files
"""
import sys


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "fetch":
        from .us import resolve_quarter
        resolve_quarter()          # "current_quarter": "auto": pick the newest quarter the SEC frames already cover
        from .collect import run
        from .build import build
        build(run())
    elif cmd == "build":
        from .build import build, latest_raw
        build(latest_raw())
    elif cmd == "heat":
        from .heat import collect
        from .build import build, latest_raw
        collect()
        build(latest_raw())
    elif cmd == "valuation":
        from .valuation import run
        from .build import build, latest_raw
        run(refresh="--refresh" in sys.argv[2:])
        build(latest_raw())
    elif cmd == "ledger":
        from .ledger import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "quality":
        from .quality import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "checks":
        from .checks import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd in ("pharma", "pharmabt"):
        from . import pharma
        from .build import build, latest_raw
        pharma.run() if cmd == "pharma" else pharma.backtest()
        build(latest_raw())
    elif cmd == "zh":
        from . import zh
        if "--apply" in sys.argv:
            from .build import build, latest_raw
            zh.apply(sys.argv[sys.argv.index("--apply") + 1])
            build(latest_raw())
        else:
            zh.todo()
    elif cmd == "oppbt":
        from .oppbt import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "milestones":
        from .milestones import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "regime":
        from .regime import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "pead":
        from .pead import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "overseas":
        from .overseas import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "px":
        from .px import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    elif cmd == "forward":
        from .forward import us_run, summary
        print(summary(us_run()))
    elif cmd == "research":
        from .research import run
        from .build import build, latest_raw
        run()
        build(latest_raw())
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
