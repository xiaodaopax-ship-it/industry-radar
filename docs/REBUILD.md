# 从零搭建两个看板（照仓库原样运行）

这份说明给两类读者：想在另一台电脑上自己跑出看板的人，以及被要求"根据这个仓库把看板搭出来"的 AI 助手（DeepSeek、WorkBuddy 等）。

研究工具，不是投资建议。

## 先说结论

- 这个仓库只有代码。抓取的数据（`data/`）和生成的页面（`site/`）都不在仓库里，需要自己运行命令抓取、生成。
- 用同一个提交（commit）的代码，筛选规则、阈值、页面结构完全一样；数字会因为抓取时间不同而不同。
- 依赖历史积累的部分（估值台账的"本期变化"、前向跟踪、"本周变化"、标签变化记录）第一次运行时是空的，要每周运行才会慢慢出现。
- **请原样运行仓库里的命令，不要重写代码，不要改阈值。** 重写出来的"类似看板"规则不会一样，结果没有可比性。

## 给 AI 助手的要求

1. 用 `git clone` 拿到代码，`git checkout <提交号>` 固定版本（要和别人对照时，双方用同一个提交）。
2. 只运行下面列出的命令。不要改 `config/`、`cn/build.py` 的 `RULES`、`cn/qcheck.py` 的 `QC_RULES`、`cn/refprice.py` 的 `REF_RULES` 等阈值，不要"简化"或"优化"规则。
3. 命令失败时报告错误原文，不要用编造或模型记忆里的数字补齐。
4. 生成的页面含第三方数据（东方财富、巨潮、Yahoo、SEC），只供个人使用，不要公开发布，不要提交到公开仓库，不要开 GitHub Pages。
5. 跑完后运行两个自检（见"检查结果"），把通过数报告出来。

## 环境

| 项目 | 要求 |
|---|---|
| Python | 3.9 及以上，只用标准库，不需要 `pip install` |
| SEC | 必须设置联系方式：`SEC_USER_AGENT="industry-radar 你的邮箱"`，每秒不超过 10 次请求（代码已限速） |
| Yahoo Finance | 中国大陆网络通常返回 403，需要能访问境外网站的网络；GitHub 托管的 runner 会被 Yahoo 返回 429，所以不能用 GitHub Actions 代跑 |
| 东方财富 / 巨潮 | 大陆网络可直接访问；不是开放 API，有频率限制，代码串行请求并带缓存 |
| 输出编码 | Windows 建议设 `PYTHONIOENCODING=utf-8` |

```bash
git clone https://github.com/xiaodaopax-ship-it/industry-radar.git
cd industry-radar
export SEC_USER_AGENT="industry-radar you@yourmail.com"   # PowerShell: $env:SEC_USER_AGENT="..."
export PYTHONIOENCODING=utf-8                              # PowerShell: $env:PYTHONIOENCODING="utf-8"
```

美股的"当前季度"在 `config/config.json` 里是 `"current_quarter": "auto"`：自动取已经过去 45 天以上、SEC 数据覆盖上一季 90% 以上公司的最新季度，不需要手动改。

## 在另一台电脑上接着跑（Windows，和作者电脑完全一样的每周更新）

作者电脑上的每周更新用的就是仓库里的 `ops/` 脚本，所以只要装好环境、填一份本机配置、装上定时任务，新电脑的流程、规则、重试和自检都和作者电脑一样。

### 1. 装环境

| 项目 | 说明 |
|---|---|
| Windows 10 / 11 | `ops/` 脚本是 Windows PowerShell 5.1 脚本，系统自带 |
| Python 3.9+ | 只用标准库。作者电脑是 3.13 |
| Git | 拉代码、推送网站用 |
| Microsoft Edge | 系统自带。测试页面和研究文档转 PDF 时用无界面模式 |
| GitHub CLI `gh` | 只有要推送私有网站仓库时才需要；运行 `gh auth login` 登录自己的账号，凭据留在本机，不进仓库 |
| 能访问 Yahoo 的网络 | 大陆网络需要 VPN，每周一 07:00 前要连着 |

### 2. 拿代码、填配置

```powershell
git clone https://github.com/xiaodaopax-ship-it/industry-radar.git
cd industry-radar
copy ops\local.example.json ops\local.json
notepad ops\local.json
```

`ops/local.json` 只在本机，不会提交（已在 `.gitignore`）。各项：

| 字段 | 填什么 | 留空时 |
|---|---|---|
| `python` | python.exe 的完整路径 | 用 PATH 里的 `python` |
| `sec_user_agent` | `industry-radar research (你的邮箱)`，SEC 要求带联系方式 | 必填，留着示例邮箱脚本会停下 |
| `export_dir` | 放打包文件和日志的目录 | 仓库旁边的 `<仓库名>_export` |
| `push_site` | 是否推送到私有网站仓库。**两台电脑不要同时为 true**，否则会互相覆盖；备用电脑填 `false` | `false` |
| `site_repo` | 私有网站仓库，如 `你的用户名/industry-radar-site`；脚本每次都会确认它是 Private，不是就不推 | `push_site` 为 true 时必填 |
| `site_clone` | 网站仓库的本地克隆目录（第一次推送时自动克隆） | 仓库旁边的 `industry-radar-site` |
| `git_name` / `git_email` | 网站仓库的提交身份，建议用 GitHub 的 noreply 邮箱 | 用 `git config user.name / user.email` |

### 3. 历史数据：从零开始，或者带上作者电脑的历史

- **从零开始**：什么都不用做。第一次运行会抓全部数据（首次约 3–5 小时，之后有缓存，约 1–2 小时）。规则相同，但估值台账、本周变化、前向跟踪要从第一周重新积累。
- **带上历史**：作者电脑每周在打包目录生成 `industry-radar_full_<日期>.zip`。把它拷到新电脑，解压后把里面的 `data/` 整个放进新仓库的 `data/`。台账、名单历史、前向跟踪、5 年估值历史就接上了。这个包含第三方数据，只能自己拷贝，不要上传到公开的地方。接口缓存不在包里，第一次运行会重新抓。

### 4. 先手动跑一次，再装定时任务

```powershell
powershell -ExecutionPolicy Bypass -File ops\weekly_update.ps1            # 完整跑一遍（几个小时）
powershell -ExecutionPolicy Bypass -File ops\weekly_update.ps1 -SkipFetch # 只重建页面和打包，不联网，几分钟，用来检查配置
powershell -ExecutionPolicy Bypass -File ops\install_tasks.ps1            # 装两个定时任务（不需要管理员）
```

`install_tasks.ps1` 装的两个任务和作者电脑一样：

- **IndustryRadar Weekly Update**：每周一 07:00，会唤醒电脑；错过时（关机）开机后补跑；最长 12 小时。
- **IndustryRadar Weekly Catch-up**：登录 10 分钟后、每天 12:30 各检查一次，本周没跑完就接着跑（已完成的步骤跳过），跑完了就直接退出。

删除任务：`powershell -ExecutionPolicy Bypass -File ops\install_tasks.ps1 -Remove`。

### 5. 每次运行做了什么

`ops/weekly_update.ps1` 按下面"每周顺序"的表一步步跑，另外：

- 每一步是一个子进程，有时间上限；联网的步骤失败后每 5 分钟检查一次数据源，最多等 30 分钟再重试，共 3 次；
- 每完成一步记到 `<export_dir>\logs\weekly_state.json`，中断后再跑会跳过已完成的步骤；
- 运行期间阻止电脑休眠（合盖或强制重启仍会中断）；
- 最后跑两个自检、打包（`ops/make_packages.py`）、按 `push_site` 推送网站（`ops/push_site.ps1`）；
- 日志在 `<export_dir>\logs\weekly_<时间>.log`，最后一行汇总各部分是否成功。

## 每周顺序（和作者电脑上的定时任务一致）

按顺序运行（`ops/weekly_update.ps1` 自动做；不用 Windows 的话也可以手动按表运行）。某一步失败时，后面依赖它的步骤跳过，已有的旧文件保留。时间是大致的首次运行时间，之后有缓存会快很多。

### 美股（`site/index.html`）

| 顺序 | 命令 | 作用 | 首次大约 |
|---|---|---|---|
| 1 | `python -m radar fetch` | 抓取 SEC 和 Yahoo 数据并生成页面（其余步骤都依赖它） | 30–60 分钟 |
| 2 | `python -m radar valuation` | 现金流估值输入、10 年期国债 | 10 分钟以上 |
| 3 | `python -m radar heat` | 全市场行业热度、全市场速查 | 较慢，有缓存 |
| 4 | `python -m radar quality` | 价值通道 | 约 120 次请求 |
| 5 | `python -m radar px` | 交集视图的一年周线 | 数分钟 |
| 6 | `python -m radar overseas` | 海外对照（韩国存储等） | 数分钟 |
| 7 | `python -m radar regime` | 市场状态面板 | 数分钟 |
| 8 | `python -m radar milestones` | 单公司里程碑（SEC 原文） | 数分钟 |
| 9 | `python -m radar research` | 评估卡的申报原文摘录（10-K 业务、客户、竞争、风险小标题，8-K 5.02，研发占比） | 最长 40 分钟 |
| 9b | `python -m radar checks` | 数据核实：用 Form 4（10b5-1）、XBRL 股份变动、融资申报、两年复合增速、一致预期修正回答评估卡的部分“要验证”问题 | 首次约 10–20 分钟，之后有缓存 |
| 9c | `python -m radar pharma` | 医药行业页的“盈利医药重新定价”面板：盈利医药公司的估值、净利增长、8-K 财报新闻稿里的指引上调、一致预期变化 | 约 30–60 分钟（首次），之后有缓存 |
| 9d | `python -m radar pharmabt` | 这个面板的历史检验；上次运行满 28 天才跑 | 约 1 小时（首次） |
| 10 | `python deep-dive/intel/build.py` | Intel 单公司深度看板 | 数分钟 |
| 11 | `python -m radar pead` | 营收加速的财报后漂移检验（历史检验面板）。上次运行满 28 天才跑，新季度数据每个财报季才出现一次 | 约 70 分钟 |
| 12 | `python -m radar ledger` | 估值台账（只追加）并重新生成页面 | 数分钟 |
| 13 | `python -m radar forward` | 前向跟踪审计文件 | 不联网 |

### A 股（`site/cn/index.html`）

| 顺序 | 命令 | 作用 | 首次大约 |
|---|---|---|---|
| 1 | `python -m cn fetch` | 全市场快照 + 评估卡资料（其余步骤都依赖它） | 25 分钟 |
| 2 | `python -m cn ranges` | 52 周前复权高低点 | 40 分钟 |
| 3 | `python -m cn holders` | 北向、社保等前十大流通股东 5 个季报期 | 约 140 次请求 |
| 4 | `python -m cn valuation` | 现金流估值输入、中国 10 年期国债 | 约 170 次请求 |
| 5 | `python -m cn quality` | 价值通道、红利、长期红利（10 个财年） | 较慢，已结束财年缓存 30 天 |
| 6 | `python -m cn valpct` | 5 年 PE / PB 分位、扣非 TTM（参考价格区间用） | 最长 60 分钟 |
| 7 | `python -m cn qcheck` | 季报体检（6 个报告期的单季与 TTM） | 最长 30 分钟 |
| 8 | `python -m cn ledger` | 估值台账（只追加）并重新生成页面 | 不联网 |
| 9 | `python -m cn forward` | 前向跟踪 | 不联网 |
| 10 | `python -m cn cards` | 补抓新增评估卡的资料 | 最长 60 分钟 |
| 11 | `python -m cn ranges` | 新增代码的 52 周区间 | 较快 |
| 12 | `python -m cn instbt` | 本周候选、候选层、增长最快观察名单的历史检验（2021–2026 共 16 期） | 约 15 分钟（历史数据有缓存） |
| 13 | `python -m cn build` | 离线生成页面 | 1 分钟内 |

第 6、7 步的文件要和快照的报告期、行情日期一致才会被页面采用；不一致时页面会注明"本周没有数据"，不会混用旧数据。

全部步骤都在每周任务里，不需要手动运行。`cn instbt` 没跑过时，页面的"历史检验"表显示"还没有历史检验结果"，其余部分不受影响。

## 检查结果

```bash
python -m radar.smoke   # 美股数据层自检
python -m cn.smoke      # A 股数据层自检，最后一行是 "SUMMARY: N/N checks passed"
```

然后用浏览器直接打开 `site/index.html` 和 `site/cn/index.html`（不需要服务器，不需要联网）。

和别人的看板对照时：

- 先确认双方是同一个提交号；
- 再确认数据日期（页面顶部显示快照时间、行情日期、财报期）；
- 规则相同、数据日期不同时，名单和数字有差异是正常的。

## 和作者电脑上看板的差别

| 部分 | 第一次在新电脑上运行 | 作者电脑上 |
|---|---|---|
| 筛选、标签、估值、季报体检、参考价格区间、逐层筛选 | 规则相同，数据是你抓取当天的 | 每周一自动更新 |
| 估值台账"本期变化"、前向跟踪 | 只有"首次记录"，下周起才有变化 | 有过去各周的记录 |
| 本周变化（名单进出） | 第一次只记录名单 | 和上一周对比 |
| 历史检验 | 第一次运行就会生成 | 已有结果 |
| 估值台账、本周变化的历史 | 从零开始；或拷贝 `industry-radar_full_<日期>.zip` 里的 `data/` 接上 | 有过去各周的记录 |
| 研究笔记、备注、对比池 | 没有（备注和对比池存在浏览器本地，可在看板里导出 / 导入） | 作者自己的 |

## 数据和条款

- SEC 数据是公开数据，遵守 [SEC fair access](https://www.sec.gov/os/accessing-edgar-data)。
- Yahoo、东方财富、巨潮都不是开放 API，数据受各自服务条款约束。生成的页面不要公开发布或转发。
