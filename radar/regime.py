"""市场状态 (display only): where the US market stands, measured with prices only, no forecasts and no political or
event judgement. Never part of the screen, factors, levels, PEG, the ledger or the basket score.

    python -m radar regime   Yahoo daily closes -> data/regime_<ts>.json, then rebuild

Blocks:
  drawdown   S&P 500 (^GSPC, from 1950) and Nasdaq 100 (^NDX, from 1986): distance from the all-time closing high, the
             staged-entry zone (REGIME_RULES["zones"]) and an event study: every first close at least X% below the
             previous all-time high (an episode ends at a new high), then the index return 3 / 6 / 12 months later
             (63 / 126 / 252 trading days, price only, no dividends) and the further fall within the next year,
             compared with buying on any day.
  breadth    Russell 2000 (^RUT) and equal-weight S&P (RSP) against the S&P 500 ETF (SPY).
  volatility VIX level and its percentile over the last 10 years.
  rates      13-week bill (^IRX), 5 / 10 / 30-year Treasury yields (^FVX, ^TNX, ^TYX; Yahoo quotes them in percent),
             the 10-year minus 13-week spread and 1 / 3-month changes in percentage points.
  dollar     US dollar index (DX-Y.NYB): 3-month change and its 1-year percentile.
  sectors    SPDR sector ETFs plus SMH / IGV / XBI / IWM: return minus SPY over 1 / 3 / 6 months and whether the ETF
             closes above its 200-day average.
Yahoo closes are split-adjusted, not dividend-adjusted. stdout is English only.
"""
import datetime as dt
import glob
import json
import os
import statistics as st
import time

from .paths import DATA

REGIME_RULES = {"zones": [10, 20, 30], "horizons": {"3m": 63, "6m": 126, "1y": 252}, "vix_years": 10, "ma_days": 200,
                "dd_thresholds": [10, 15, 20, 30]}
INDEX = [("^GSPC", "标普 500", "1950-01-03"), ("^NDX", "纳斯达克 100", "1986-01-02")]
BREADTH = [("^RUT", "罗素 2000（小盘）"), ("RSP", "标普 500 等权")]
RATES = [("^IRX", "13 周国库券"), ("^FVX", "5 年期国债"), ("^TNX", "10 年期国债"), ("^TYX", "30 年期国债")]
SECTORS = [("XLK", "科技"), ("XLC", "通信服务"), ("XLY", "可选消费"), ("XLP", "必需消费"), ("XLV", "医疗"), ("XLF", "金融"),
           ("XLI", "工业"), ("XLE", "能源"), ("XLB", "材料"), ("XLU", "公用事业"), ("XLRE", "房地产"),
           ("SMH", "半导体"), ("IGV", "软件"), ("XBI", "生物科技（等权）"), ("IWM", "小盘股")]


def log(msg):
    print(msg, flush=True)


def _epoch(d):
    return int((dt.datetime.fromisoformat(d).replace(tzinfo=dt.timezone.utc) - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)).total_seconds())


def closes(yh, sym, start):
    """[[date, close], ...] oldest first, from `start` (ISO) to now."""
    d = yh._get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={_epoch(start)}"
                f"&period2={int(time.time()) // 86400 * 86400 + 86400}&interval=1d")
    try:
        r = d["chart"]["result"][0]
    except (TypeError, KeyError, IndexError):
        return []
    off = r["meta"].get("gmtoffset", 0)
    ep = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    return [[(ep + dt.timedelta(seconds=t + off)).date().isoformat(), round(c, 4)]
            for t, c in zip(r.get("timestamp") or [], r["indicators"]["quote"][0]["close"]) if c is not None]


def _ret(px, n):
    return round((px[-1][1] / px[-1 - n][1] - 1) * 100, 2) if len(px) > n else None


def drawdown_study(px):
    """Pure function (tested in smoke): ATH distance + first-cross event study on closes [[date, close], ...]."""
    c = [p[1] for p in px]
    n = len(c)
    H = REGIME_RULES["horizons"]
    base = {k: [c[i + h] / c[i] - 1 for i in range(n - h)] for k, h in H.items()}
    out = {"any_day": {k: {"mean": round(100 * st.mean(v), 2), "pos": round(sum(x > 0 for x in v) / len(v), 3)} for k, v in base.items() if v},
           "events": []}
    for thr in REGIME_RULES["dd_thresholds"]:
        ev, armed, hi = [], True, c[0]
        for i in range(1, n):
            if c[i] >= hi:
                hi, armed = c[i], True
            if armed and c[i] <= hi * (1 - thr / 100):
                ev.append(i)
                armed = False
        row = {"thr": thr, "n": len(ev), "dates": [px[i][0] for i in ev]}
        for k, h in H.items():
            v = [c[i + h] / c[i] - 1 for i in ev if i + h < n]
            row[k] = None if not v else {"mean": round(100 * st.mean(v), 2), "median": round(100 * st.median(v), 2),
                                         "pos": sum(x > 0 for x in v), "n": len(v), "worst": round(100 * min(v), 1)}
        dd = [min(c[i:i + 252]) / c[i] - 1 for i in ev]
        row["further"] = None if not dd else {"median": round(100 * st.median(dd), 1), "worst": round(100 * min(dd), 1)}
        out["events"].append(row)
    hi_i = max(range(n), key=lambda i: c[i])
    off = (c[-1] / c[hi_i] - 1) * 100
    # deepest point of the current episode (since the last all-time high)
    lo_i = min(range(hi_i, n), key=lambda i: c[i])
    zone = sum(1 for z in REGIME_RULES["zones"] if -off >= z)
    out.update({"last": px[-1], "ath": px[hi_i], "off_ath": round(off, 2), "episode_low": px[lo_i],
                "episode_low_off": round((c[lo_i] / c[hi_i] - 1) * 100, 2), "zone": zone,
                "r1m": _ret(px, 21), "r3m": _ret(px, 63), "r1y": _ret(px, 252),
                "above_ma200": c[-1] > st.mean(c[-200:]) if n >= 200 else None})
    return out


def pctile(vals, x):
    v = [a for a in vals if a is not None]
    return round(100 * sum(1 for a in v if a <= x) / len(v), 1) if v else None


def run():
    from .net import Yahoo
    yh = Yahoo()
    t0 = dt.datetime.now()
    two = (dt.date.today() - dt.timedelta(days=760)).isoformat()
    out, fails = {"rules": REGIME_RULES}, []
    idx = {}
    for s, name, start in INDEX:
        px = closes(yh, s, start)
        if len(px) < 1000:
            fails.append(s)
            continue
        idx[s] = {"name": name, "start": px[0][0], **drawdown_study(px)}
    out["index"] = idx
    spy = closes(yh, "SPY", two)
    if not spy:
        fails.append("SPY")
    rel = lambda px, n: None if not px or not spy or len(px) <= n or len(spy) <= n else round(_ret(px, n) - _ret(spy, n), 2)
    br = {}
    for s, name in BREADTH:
        px = closes(yh, s, two)
        if not px:
            fails.append(s)
            continue
        br[s] = {"name": name, "last": px[-1], "r1m": _ret(px, 21), "r3m": _ret(px, 63), "rel1m": rel(px, 21), "rel3m": rel(px, 63),
                 "rel6m": rel(px, 126), "off_hi": round((px[-1][1] / max(p[1] for p in px[-252:]) - 1) * 100, 2)}
    out["breadth"] = br
    out["spy"] = {"last": spy[-1] if spy else None, "r1m": _ret(spy, 21), "r3m": _ret(spy, 63), "r6m": _ret(spy, 126)}
    vix = closes(yh, "^VIX", (dt.date.today() - dt.timedelta(days=int(365.25 * REGIME_RULES["vix_years"]))).isoformat())
    if vix:
        vv = [p[1] for p in vix]
        out["vix"] = {"last": vix[-1], "pct10y": pctile(vv, vv[-1]), "median10y": round(st.median(vv), 2),
                      "max1y": max(vix[-252:], key=lambda p: p[1]), "chg1m": round(vv[-1] - vv[-22], 2) if len(vv) > 22 else None}
    else:
        fails.append("^VIX")
    rt = {}
    for s, name in RATES:
        px = closes(yh, s, two)
        if not px:
            fails.append(s)
            continue
        v = lambda n: round(px[-1][1] - px[-1 - n][1], 3) if len(px) > n else None
        rt[s] = {"name": name, "last": px[-1], "chg1m": v(21), "chg3m": v(63), "chg1y": v(252),
                 "hi1y": max(px[-252:], key=lambda p: p[1]), "lo1y": min(px[-252:], key=lambda p: p[1])}
    if "^TNX" in rt and "^IRX" in rt:
        rt["spread_10y_3m"] = round(rt["^TNX"]["last"][1] - rt["^IRX"]["last"][1], 3)
    out["rates"] = rt
    dx = closes(yh, "DX-Y.NYB", two)
    if dx:
        dv = [p[1] for p in dx[-252:]]
        out["dollar"] = {"last": dx[-1], "r1m": _ret(dx, 21), "r3m": _ret(dx, 63), "pct1y": pctile(dv, dv[-1])}
    else:
        fails.append("DX-Y.NYB")
    sec = []
    for s, name in SECTORS:
        px = closes(yh, s, two)
        if not px:
            fails.append(s)
            continue
        c = [p[1] for p in px]
        sec.append({"sym": s, "name": name, "last": px[-1], "r1m": _ret(px, 21), "r3m": _ret(px, 63), "r6m": _ret(px, 126),
                    "rel1m": rel(px, 21), "rel3m": rel(px, 63), "rel6m": rel(px, 126),
                    "above_ma200": c[-1] > st.mean(c[-200:]) if len(c) >= 200 else None,
                    "off_hi": round((c[-1] / max(c[-252:]) - 1) * 100, 2)})
    out["sectors"] = sec
    out.update({"fetched_at": t0.isoformat(timespec="seconds"), "failed": fails})
    path = os.path.join(DATA, f"regime_{t0.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    log(f"saved {os.path.relpath(path, DATA)}: index={list(idx)} sectors={len(sec)} failed={fails}")
    return path


def latest():
    fs = sorted(glob.glob(os.path.join(DATA, "regime_*.json")))
    if not fs:
        return None
    with open(fs[-1], encoding="utf-8") as f:
        return json.load(f)
