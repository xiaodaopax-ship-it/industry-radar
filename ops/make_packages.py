"""Build two zip packages of industry-radar outside the repo (stdout English only).

1. industry-radar_mobile_<date>.zip  - the two dashboards (self-contained HTML) for phone / offline viewing
2. industry-radar_full_<date>.zip    - code at git HEAD + generated site + all dated data snapshots

Excluded on purpose: HTTP caches (data/cache, data/cn/cache; rebuildable by re-fetching), headless browser
profiles, screenshots and logs, Python bytecode.
"""
import datetime as dt
import os
import pathlib
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]                     # the repository (this file is ops/make_packages.py)
OUT = pathlib.Path(os.environ.get("IR_EXPORT") or ROOT.parent / (ROOT.name + "_export"))   # set by ops/common.ps1
TODAY = dt.date.today().strftime("%Y%m%d")

SNAP_PATTERNS = ["raw_*.json", "heat_*.json", "research_auto_*.json",
                 "cn/snap_*.json", "cn/cards_*.json", "cn/ranges_*.json", "cn/holders_*.json",
                 # valuation inputs + the append-only ledgers (history that cannot be re-fetched) + forward-tracking files
                 "valuation_*.json", "cn/valuation_*.json", "cn/quality_*.json", "quality_*.json",
                 "ledger/*.jsonl", "ledger/*.json", "ledger/archive/*", "cn/ledger/*.jsonl", "cn/ledger/*.json", "cn/ledger/archive/*",
                 # view-membership history (本周变化 / changes), display files, checks and backtests, 5-year PE history store
                 "membership*.json", "cn/membership*.json", "quarter.json", "checks_*.json", "pead_*.json", "px_*.json",
                 "regime_*.json", "overseas_*.json", "milestones_*.json", "cn/qcheck_*.json", "cn/valpct_*.json",
                 "cn/instbt_*.json", "cn/valhist/*.json"]

README_MOBILE = """Industry Radar 看板（离线版）

打开方式
- 解压后保持目录结构：index.html 是美股看板，cn/index.html 是 A 股看板，两者互相有链接。
- 用手机浏览器（Safari / Chrome / Edge）打开 index.html。微信、QQ 等 App 内置预览通常不运行页面脚本，会显示空白或无法筛选。
- 数据已嵌在页面里，不需要联网。

数据时点
- 见两个页面顶部（美股：SEC 财报期和 Yahoo 行情日期；A 股：财报期、行情日期、前十大流通股东报告期）。
- 页面不会自动更新。要新数据需在电脑上重新抓取、构建，再重新拷贝。

备注与对比池
- 保存在当前浏览器的本地存储里，手机和电脑各存一份，不会互相同步。
- 备注可在"备注"面板底部导出 / 导入 JSON；对比池可导出 CSV。

研究工具，不构成投资建议。数据来自 SEC、Yahoo、东方财富、巨潮资讯，仅供个人使用，请勿公开转发。
"""

README_FULL = """Industry Radar 完整备份（{date}）

目录
- code/      代码（git {commit}，与 GitHub 仓库 main 一致）
- site/      已生成的两个看板（直接用浏览器打开 site/index.html、site/cn/index.html）
- data/      全部带日期的数据快照
    raw_*.json            美股公司财务与行情快照（每次 python -m radar fetch 一份）
    heat_*.json           美股全市场行业热度
    research_auto_*.json  美股财报文本自动抽取
    cn/snap_*.json        A 股全市场行情与财务快照
    cn/cards_*.json       A 股评估卡个股资料（F10、一致预期、研报目标价）
    cn/ranges_*.json      A 股 52 周前复权区间
    cn/holders_*.json     A 股前十大流通股东（机构动向）
    valuation_*.json、cn/valuation_*.json   现金流估值输入
    ledger/、cn/ledger/   估值台账（只追加的历史记录，含归档）和前向跟踪结果，丢了无法重建

没有打包的
- 接口缓存 data/cache、data/cn/cache（约 580 MB）：重新抓取时会自动生成，丢了不影响历史快照。
- 截图、日志、浏览器临时目录。
- 浏览器里的备注和对比池：请在看板里自己导出（备注 → 导出 JSON；对比池 → 导出 CSV）。

恢复
1. 把 code/ 的内容放到一个目录，例如 industry-radar/
2. 把 data/ 放进 industry-radar/data/
3. python -m radar build、python -m cn build 即可从快照重新生成看板（不需要联网）
4. 换电脑继续每周更新：见 code/docs/REBUILD.md 的“在另一台电脑上接着跑”

注意：data/ 是历史记录，删了无法重新抓回过去某天的快照，建议长期保存。
研究工具，不构成投资建议。数据仅供个人使用，请勿公开发布。
"""


def add_tree(z, src, arc_prefix, skip=lambda p: False):
    n = 0
    for p in sorted(src.rglob("*")):
        if p.is_file() and not skip(p):
            z.write(p, f"{arc_prefix}/{p.relative_to(src).as_posix()}")
            n += 1
    return n


def main():
    OUT.mkdir(exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    raws = sorted((ROOT / "data").glob("raw_*.json"))
    us_date = raws[-1].name[4:12] if raws else "unknown"
    us_date = f"{us_date[:4]}-{us_date[4:6]}-{us_date[6:]}"

    mob = OUT / f"industry-radar_mobile_{TODAY}.zip"
    with zipfile.ZipFile(mob, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        n = add_tree(z, ROOT / "site", "industry-radar")
        z.writestr("industry-radar/使用说明.txt", README_MOBILE)
    print(f"mobile: {mob.name} files={n + 1} size={mob.stat().st_size / 1e6:.1f} MB")

    full = OUT / f"industry-radar_full_{TODAY}.zip"
    code_zip = OUT / "_code.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(code_zip), "HEAD"], cwd=ROOT, check=True)
    with zipfile.ZipFile(full, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        with zipfile.ZipFile(code_zip) as c:
            nc = 0
            for info in c.infolist():
                if not info.is_dir():
                    z.writestr(f"industry-radar_full/code/{info.filename}", c.read(info))
                    nc += 1
        ns = add_tree(z, ROOT / "site", "industry-radar_full/site")
        nd, mb = 0, 0
        for pat in SNAP_PATTERNS:
            for p in sorted((ROOT / "data").glob(pat)):
                z.write(p, f"industry-radar_full/data/{p.relative_to(ROOT / 'data').as_posix()}")
                nd += 1
                mb += p.stat().st_size / 1e6
        z.writestr("industry-radar_full/README.txt", README_FULL.format(date=TODAY, commit=commit))
    code_zip.unlink()
    print(f"full: {full.name} code={nc} site={ns} data={nd} ({mb:.0f} MB raw) size={full.stat().st_size / 1e6:.1f} MB")

    for f in (mob, full):
        with zipfile.ZipFile(f) as z:
            bad = z.testzip()
            names = z.namelist()
        leaks = [n for n in names if any(k in n.lower() for k in ("cache/", "edge_", ".env", "cookie", ".png"))]
        print(f"check {f.name}: entries={len(names)} crc_ok={bad is None} suspicious={leaks[:5]}")


if __name__ == "__main__":
    main()
