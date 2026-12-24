"""Chinese one-line company descriptions (config/profiles_zh.json) for US-dashboard companies.
    python -m radar zh            list companies that still show an English description -> data/zh_todo.json
                                  (entries of the dashboard + the 盈利医药重新定价 panel, with the English business summary)
    python -m radar zh --apply F  merge F ({ticker: "中文一句话"}) into config/profiles_zh.json, then rebuild
There is no translation service in this stdlib-only pipeline: the weekly run writes the to-do list and its count to the
log; the Chinese sentences are written by a person (or an assistant) from the English summary and merged with --apply.
Rule for the sentences: only the main business (what it sells, to whom), no judgement, about 20-45 Chinese characters.
"""
import json
import os
import re

from .paths import DATA, ROOT

ZH = os.path.join(ROOT, "config", "profiles_zh.json")
TODO = os.path.join(DATA, "zh_todo.json")


def load():
    with open(ZH, encoding="utf-8") as f:
        return json.load(f)


def todo():
    from .build import latest_raw, model
    from .net import Yahoo
    zh = load()
    D = model(latest_raw(), with_ledger=False)
    out = {}
    for e in D["entries"]:
        t = e["ticker"]
        if t in zh or e.get("oneliner_src") == "note" or t in out:
            continue
        s = (((e.get("mkt") or {}).get("profile") or {}).get("summary") or "").strip()
        out[t] = {"name": e.get("name"), "where": "看板", "en": s[:700]}
    from . import pharma
    rx = pharma.latest("pharma") or {}
    yh = None
    for r in rx.get("rows") or []:
        t = r["ticker"]
        if t in zh or t in out:
            continue
        s = r.get("summary") or ""
        if not s:
            yh = yh or Yahoo()
            p = (yh.summary(t, "assetProfile") or {}).get("assetProfile") or {}
            s = (p.get("longBusinessSummary") or "").strip()
        out[t] = {"name": r.get("name"), "where": "盈利医药", "en": s[:700]}
    with open(TODO, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"zh: {len(out)} companies without a Chinese description -> {os.path.relpath(TODO, ROOT)} "
          f"(with English text {sum(1 for v in out.values() if v['en'])})", flush=True)
    return out


def apply(path):
    with open(path, encoding="utf-8") as f:
        new = json.load(f)
    zh = load()
    n = 0
    for t, s in new.items():
        s = re.sub(r"\s+", " ", str(s or "")).strip()
        if t.startswith("_") or not s or len(re.findall(r"[\u4e00-\u9fff]", s)) < 6:   # skip empty / untranslated text
            continue
        zh[t] = s
        n += 1
    head = {k: zh[k] for k in zh if k.startswith("_")}
    body = {k: zh[k] for k in sorted(k for k in zh if not k.startswith("_"))}
    with open(ZH + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump({**head, **body}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(ZH + ".tmp", ZH)
    print(f"zh: merged {n} descriptions into config/profiles_zh.json (total {len(body)})", flush=True)
    return n
