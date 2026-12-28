# Weekly refresh of both industry-radar dashboards (run by Task Scheduler every Monday).
#   US:    radar fetch (SEC + Yahoo, also rebuilds site/index.html) -> radar valuation (cash-flow valuation inputs, rebuilds again;
#          fetch-only, skipped under -SkipFetch; a failure keeps the previous valuation file and does not fail the US result)
#          -> radar heat (market-wide heat + lookup) -> radar quality (value channel) -> radar px (intersection price lines) -> radar overseas (Korean memory watch list)
#          -> radar regime -> radar milestones -> radar research (SEC filing excerpts) -> deep-dive intel
#          -> radar pead (only when the last run is >= 28 days old; ~70 min)
#          -> radar ledger (appends the weekly valuation snapshot; same rules as valuation) -> radar forward (tag forward tracking file)
#   CN:    cn fetch (quotes + financials + cards) -> cn ranges -> cn holders -> cn valuation -> cn quality -> cn valpct -> cn qcheck
#          -> cn ledger -> cn forward -> cn cards -> cn ranges -> cn instbt (backtest tables) -> cn build -> cn.smoke
#          (cn ledger failure is logged but does not block cn build)
#   Then:  make_packages.py (new dated zips in this folder) -> push_site.ps1 (dashboards to the PRIVATE repo industry-radar-site)
# The two markets are independent: a failure in one does not stop the other.
# A failed step leaves the previous dashboard in place (build only runs after a successful fetch).
# Network steps (fetch / valuation / heat / quality / px / overseas / milestones and the cn fetch steps) are retried
# up to -Retries times: after a failure the script checks Yahoo / SEC / Eastmoney every 5 minutes (at most -RetryWaitMin)
# and retries as soon as the source answers (VPN back). Log lines: FAIL -> WAIT / NET -> RETRY -> OK or GIVE UP.
# Log: industry-radar_export\logs\weekly_<date>.log
param(
  [switch]$SkipFetch,       # test mode: rebuild + package only, no network
  [switch]$CopyToOneDrive,  # also copy the mobile zip to %OneDrive%\industry-radar (off by default)
  [switch]$PushSite,        # with -SkipFetch: still push the dashboards to the private repo (normal runs always push)
  [int]$Retries = 2,        # network steps: extra attempts after a failure (0 = no retry)
  [int]$RetryWaitMin = 30,  # longest wait before a retry; the wait ends early once the data sources answer again
  [switch]$Resume,          # catch-up trigger (log on / daily): only runs when this week's update is missing or unfinished
  [switch]$Fresh            # ignore this week's checkpoint and run every step again
)
# Checkpoint / resume: every successful step is recorded in logs\weekly_state.json under this week's Monday. A run that
# was killed (restart, shutdown, closed window) is continued by the next run of the same week: finished steps are skipped
# (log line SKIP), the rest run normally. -Resume exits at once when this week is already complete, or after 4 runs.
# While the job runs the computer is kept awake (SetThreadExecutionState); closing the lid or a forced restart still stops it.
$ErrorActionPreference = "Continue"
# $Root (repository), $Export (zips + logs), $Py, $PushEnabled, SEC_USER_AGENT: ops\common.ps1 + ops\local.json
. "$PSScriptRoot\common.ps1"

New-Item -ItemType Directory -Force -Path "$Export\logs" | Out-Null

# ---- one run at a time (the weekly task and the catch-up task share this lock)
$Lock = "$Export\logs\weekly.lock"
# The lock file is held open exclusively for the whole run (released by Windows even if the process is killed), so two
# runs started in the same second (the Monday task delayed by a powered-off PC + the log-on catch-up) cannot both pass.
try {
  $LockFs = [IO.File]::Open($Lock, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::Read)
} catch { Write-Host "another weekly run is active (lock $Lock is held); exiting"; exit 0 }
$LockFs.SetLength(0); $lb = [Text.Encoding]::ASCII.GetBytes("$PID"); $LockFs.Write($lb, 0, $lb.Length); $LockFs.Flush()
function ReleaseLock { if ($script:LockFs) { $script:LockFs.Dispose(); $script:LockFs = $null }; Remove-Item $Lock -ErrorAction SilentlyContinue }

# ---- checkpoint of this week (Monday date as the key)
$StateFile = "$Export\logs\weekly_state.json"
$Week = (Get-Date).Date.AddDays(-(([int](Get-Date).DayOfWeek + 6) % 7)).ToString("yyyy-MM-dd")
$State = $null
if (-not $SkipFetch -and (Test-Path $StateFile)) { try { $State = Get-Content $StateFile -Raw | ConvertFrom-Json } catch { $State = $null } }
$sameWeek = ($State -ne $null) -and ($State.week -eq $Week)
if ($Resume -and $sameWeek -and ($State.complete -or [int]$State.runs -ge 4)) {
  ReleaseLock
  Write-Host "week $Week already complete or gave up (runs=$($State.runs)); nothing to resume"; exit 0
}
$Done = New-Object System.Collections.Generic.HashSet[string]
if ($sameWeek -and -not $Fresh) { foreach ($d in @($State.done)) { if ($d) { [void]$Done.Add([string]$d) } } }
$Runs = $(if ($sameWeek) { [int]$State.runs + 1 } else { 1 })
function SaveState([bool]$complete) {
  if ($SkipFetch) { return }
  $o = [ordered]@{ week = $Week; runs = $Runs; complete = $complete; done = @($Done); updated = (Get-Date -Format "yyyy-MM-dd HH:mm:ss") }
  ($o | ConvertTo-Json -Depth 3) | Set-Content -Path "$StateFile.tmp" -Encoding ASCII
  Move-Item -Force "$StateFile.tmp" $StateFile
}
SaveState $false

# ---- keep the computer awake while the job runs (ES_CONTINUOUS | ES_SYSTEM_REQUIRED); reset at the end
Add-Type -Namespace Radar -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);' -ErrorAction SilentlyContinue
try { $null = [Radar.Power]::SetThreadExecutionState([uint32]2147483649) } catch { }

$Log = "$Export\logs\weekly_$(Get-Date -Format yyyyMMdd_HHmm).log"
function Say($m) { $l = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"; Add-Content -Path $Log -Value $l -Encoding UTF8; Write-Host $l }
function Step($name, [string[]]$pyArgs, [int]$maxMin = 60) {
  if ($Done.Contains($name)) { Say "SKIP  $name (finished earlier this week)"; return $true }
  # each step runs as a child process with a time limit, so one stuck request cannot hang the whole job
  Say "START $name (limit $maxMin min)"
  $t = Get-Date
  $out = [IO.Path]::GetTempFileName(); $err = [IO.Path]::GetTempFileName()
  $argLine = ($pyArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
  $p = Start-Process -FilePath $Py -ArgumentList $argLine -WorkingDirectory $Root -NoNewWindow -PassThru `
       -RedirectStandardOutput $out -RedirectStandardError $err
  $null = $p.Handle   # cache the handle, otherwise ExitCode is empty after the process ends
  # $fin, not $done: PowerShell names are case-insensitive, a local $done would hide the script-level $Done set
  $fin = $p.WaitForExit($maxMin * 60 * 1000)
  if (-not $fin) { & taskkill /PID $p.Id /T /F *> $null; $code = "timeout" } else { $p.WaitForExit(); $code = $p.ExitCode }
  Get-Content $out, $err -Encoding UTF8 -ErrorAction SilentlyContinue | Add-Content -Path $Log -Encoding UTF8
  Remove-Item $out, $err -ErrorAction SilentlyContinue
  $ok = ($code -eq 0)
  Say ("{0} {1} ({2:N0} min, exit {3})" -f ($(if ($ok) { "OK   " } else { "FAIL " }), $name, ((Get-Date) - $t).TotalMinutes, $code))
  if ($ok) { [void]$Done.Add($name); SaveState $false }
  return $ok
}
# reachability of the data sources (VPN down / DNS failure / rate limit); returns the names that do not answer
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest progress bars slow PowerShell 5.1 down and clutter the log
function NetDown([string[]]$which) {
  $urls = @{
    yahoo = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5d&interval=1d"
    sec   = "https://data.sec.gov/submissions/CIK0000050863.json"
    em    = "https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_VALUEANALYSIS_DET&columns=TRADE_DATE&pageSize=1"
  }
  $down = @()
  foreach ($k in $which) {
    try { $null = Invoke-WebRequest -Uri $urls[$k] -UseBasicParsing -TimeoutSec 20 -Headers @{ "User-Agent" = $env:SEC_USER_AGENT } }
    catch { $down += $k }
  }
  return $down
}
# network step with retries: after a failure, wait (checking the sources every 5 minutes, at most $RetryWaitMin)
# and run the step again; a step that finally fails is handled exactly as before (previous files stay in place)
function StepR($name, [string[]]$pyArgs, [int]$maxMin, [string[]]$src) {
  if ($Done.Contains($name)) { Say "SKIP  $name (finished earlier this week)"; return $true }
  for ($try = 0; ; $try++) {
    if (Step $name $pyArgs $maxMin) { return $true }
    if ($try -ge $Retries) { Say "GIVE UP $name after $($try + 1) attempts"; return $false }
    $t0 = Get-Date
    do {
      $down = NetDown $src
      if (-not $down) { Say "NET   $name : sources reachable ($($src -join ', '))"; break }
      Say "WAIT  $name : not reachable: $($down -join ', ') (check the VPN); next check in 5 min"
      Start-Sleep -Seconds 300
    } while (((Get-Date) - $t0).TotalMinutes -lt $RetryWaitMin)
    # sources answered at once: the failure was probably a rate limit, so pause a little before retrying
    if (((Get-Date) - $t0).TotalMinutes -lt 1) { Start-Sleep -Seconds 120 }
    Say "RETRY $name (attempt $($try + 2) of $($Retries + 1))"
  }
}

Push-Location $Root
Say "weekly update begin (SkipFetch=$SkipFetch, week $Week, run $Runs, steps already done: $($Done.Count))"
$result = [ordered]@{}

# ---- US
if ($SkipFetch) { $result.US = Step "radar build" @("-m", "radar", "build") 10 }
else            { $result.US = StepR "radar fetch" @("-m", "radar", "fetch") 120 @("yahoo", "sec") }
# display-only valuation inputs; only after a successful fetch, logged separately so a failure does not mark the US dashboard failed
if (-not $SkipFetch -and $result.US) { $result.VAL = StepR "radar valuation" @("-m", "radar", "valuation") 60 @("yahoo", "sec") }
# market-wide heat (also feeds the full-market lookup) and the value channel (SEC frames + Yahoo for the passers);
# each rebuilds the site; a failure keeps the previous file and does not fail the US result
if (-not $SkipFetch -and $result.US) { $result.HEAT = StepR "radar heat" @("-m", "radar", "heat") 60 @("sec") }
if (-not $SkipFetch -and $result.US) { $result.QUAL = StepR "radar quality" @("-m", "radar", "quality") 30 @("yahoo", "sec") }
# 1-year weekly closes for the intersection view (display only); a failure keeps the previous file
if (-not $SkipFetch -and $result.US) { $null = StepR "radar px" @("-m", "radar", "px") 15 @("yahoo") }
# overseas watch list (Korean memory makers / ETFs, display only); a failure keeps the previous file
if (-not $SkipFetch -and $result.US) { $null = StepR "radar overseas" @("-m", "radar", "overseas") 10 @("yahoo") }
# market state panel (index drawdown + event study, VIX, yields, dollar, sector ETFs; display only); a failure keeps the previous file
if (-not $SkipFetch -and $result.US) { $null = StepR "radar regime" @("-m", "radar", "regime") 15 @("yahoo") }
# milestone tracker from SEC filings (INTC foundry, display only); parsed filings are cached, so normal weeks are fast
if (-not $SkipFetch -and $result.US) { $null = StepR "radar milestones" @("-m", "radar", "milestones") 15 @("sec") }
# filing excerpts for the evaluation cards (10-K business / customers / competition / risk headings, 8-K 5.02, R&D share);
# display only, a failure keeps the previous file
if (-not $SkipFetch -and $result.US) { $null = StepR "radar research" @("-m", "radar", "research") 40 @("sec", "yahoo") }
# single-company deep dive (Intel): prices, SEC filings, Form 4; a failure keeps the previous page
# data checks for the cards' questions (Form 4 10b5-1, XBRL share movements, financing filings, two-year growth,
# consensus revisions; display only, rebuilds the site); a failure keeps the previous file
if (-not $SkipFetch -and $result.US) { $null = StepR "radar checks" @("-m", "radar", "checks") 40 @("sec", "yahoo") }
# profitable health-care re-rating panel (SEC frames + 8-K guidance raises + Yahoo; display only, rebuilds the site)
if (-not $SkipFetch -and $result.US) { $null = StepR "radar pharma" @("-m", "radar", "pharma") 60 @("sec", "yahoo") }
# companies still shown with an English description -> data\zh_todo.json (count in the log); the Chinese one-liners are
# written by hand / by the assistant and merged with: python -m radar zh --apply FILE
if (-not $SkipFetch -and $result.US) { $null = Step "radar zh (to-do list)" @("-m", "radar", "zh") 15 }
# its backtest: new quarters arrive once per earnings season, so it runs when the newest data\pharmabt_*.json is >= 28 days old
# backtest of the cross-sector opportunity score (all US filers, ~1 hour), every 28 days like the other backtests
$ObLast = Get-ChildItem "$Root\data\oppbt_*.json" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $SkipFetch -and $result.US -and (-not $ObLast -or ((Get-Date) - $ObLast.LastWriteTime).TotalDays -ge 28)) { $null = StepR "radar oppbt" @("-m", "radar", "oppbt") 150 @("sec", "yahoo") }
$RxLast = Get-ChildItem "$Root\data\pharmabt_*.json" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $SkipFetch -and $result.US -and (-not $RxLast -or ((Get-Date) - $RxLast.LastWriteTime).TotalDays -ge 28)) { $null = StepR "radar pharmabt" @("-m", "radar", "pharmabt") 120 @("sec", "yahoo") }
if (-not $SkipFetch -and $result.US) { $null = StepR "deep-dive intel" @("$Root\deep-dive\intel\build.py") 20 @("yahoo", "sec") }
# revenue-acceleration event study (history panel): new quarters only arrive once per earnings season, so it runs when the
# newest data\pead_*.json is 28 days old or more (about 70 minutes)
$PeadLast = Get-ChildItem "$Root\data\pead_*.json" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
if (-not $SkipFetch -and $result.US -and (-not $PeadLast -or ((Get-Date) - $PeadLast.LastWriteTime).TotalDays -ge 28)) {
  $null = StepR "radar pead" @("-m", "radar", "pead") 120 @("yahoo", "sec")
}
# valuation ledger: appends this run's snapshot (idempotent) and rebuilds the site; a failure keeps the previous ledger
if (-not $SkipFetch -and $result.VAL) { $result.LDG = Step "radar ledger" @("-m", "radar", "ledger") 20 }
# forward tracking audit file (data/ledger/us_forward.json); the page computes the same aggregates at build time
if (-not $SkipFetch -and $result.LDG) { $null = Step "radar forward" @("-m", "radar", "forward") 10 }
# US data-layer self check (offline): value channel, lookup, and coverage of the Yahoo blocks (leaders) so a field that
# Yahoo silently stops filling shows up as FAIL here; logged, does not undo the build
if ($result.US) { $result.USSMOKE = Step "radar smoke" @("-m", "radar.smoke") 10 }

# ---- A-share
$cnOk = $true
if (-not $SkipFetch) {
  $cnOk = StepR "cn fetch (+cards)" @("-m", "cn", "fetch") 120 @("em")
  if ($cnOk) { $cnOk = StepR "cn ranges"  @("-m", "cn", "ranges") 90 @("em") }
  if ($cnOk) { $cnOk = StepR "cn holders" @("-m", "cn", "holders") 30 @("em") }
  if ($cnOk) { $cnOk = StepR "cn valuation" @("-m", "cn", "valuation") 30 @("em") }
  # value channel inputs (5 fiscal years + dividends, cached 30 days); a failure keeps the previous file and does not block
  if ($cnOk) { $result.CNQ = StepR "cn quality" @("-m", "cn", "quality") 30 @("em") }
  # 5-year PE / PB percentiles: value / dividend / long-term rows (display) and every emerging-screen row outside the
  # snapshot shortlist (feeds the valuation gate and the label). Runs before the ledger so the ledger sees this week's labels;
  # a failure keeps the previous file, whose quote date then no longer matches and is ignored by the labels
  if ($cnOk) { $null = StepR "cn valpct" @("-m", "cn", "valpct") 60 @("em") }
  # quarterly health check inputs (6 report dates, single quarters + TTM deducted profit) for the funnel; a failure keeps
  # the previous file, which is ignored by the build when its report period does not match the snapshot
  if ($cnOk) { $null = StepR "cn qcheck" @("-m", "cn", "qcheck") 30 @("em") }
  # ledger is logged separately: a failure does not block cn build
  if ($cnOk) { $result.CNLDG = Step "cn ledger" @("-m", "cn", "ledger") 20 }
  if ($result.CNLDG) { $null = Step "cn forward" @("-m", "cn", "forward") 10 }
  # the extra cards (long-term dividend, intersection view, value x undervalued view) depend on this week's quality file and ledger,
  # which run after "cn fetch": refresh them now (fields already fetched for this snapshot are reused), then the 52-week ranges of any new card code
  if ($cnOk) { $null = StepR "cn cards (refresh extras)" @("-m", "cn", "cards") 60 @("em") }
  if ($cnOk) { $null = StepR "cn ranges (new codes)" @("-m", "cn", "ranges") 30 @("em") }
  # backtest tables of the funnel / candidate layers (2021-2026, cached history, ~15 min); embedded by cn build below.
  # A failure keeps the previous file
  if ($cnOk) { $null = StepR "cn instbt" @("-m", "cn", "instbt") 45 @("em") }
}
if ($cnOk) { $cnOk = Step "cn build" @("-m", "cn", "build") 10 }
# smoke is a data-layer self check; a failure is logged but does not undo the build
if ($cnOk) { $result.SMOKE = Step "cn smoke" @("-m", "cn.smoke") 20 }
$result.CN = $cnOk

# ---- packages (always: they pick up whatever site/ now holds)
$result.PKG = Step "make packages" @("$PSScriptRoot\make_packages.py") 20

# push the dashboards to the PRIVATE repo industry-radar-site (aborts by itself if the repo is not private);
# skipped under -SkipFetch unless -PushSite is given; a failure is logged and does not fail the weekly job
if ((-not $SkipFetch -or $PushSite) -and $PushEnabled -and $result.US -and $result.CN) {
  Say "START push site (private repo)"
  $o = & powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\push_site.ps1" 2>&1
  $result.SITE = ($LASTEXITCODE -eq 0)
  $o | ForEach-Object { Say "  $_" }
  Say ("{0} push site (exit {1})" -f $(if ($result.SITE) { "OK   " } else { "FAIL " }), $LASTEXITCODE)
  if ($result.SITE) { [void]$Done.Add("push site") }
}
# "push_site": false in ops\local.json (e.g. a second machine) does not leave the week unfinished
SaveState ([bool]($result.US -and $result.CN -and $result.PKG -and ($result.SITE -or -not $PushEnabled)))
try { $null = [Radar.Power]::SetThreadExecutionState([uint32]2147483648) } catch { }
ReleaseLock

if ($CopyToOneDrive -and $env:OneDrive -and $result.PKG) {
  $dst = Join-Path $env:OneDrive "industry-radar"
  New-Item -ItemType Directory -Force -Path $dst | Out-Null
  $zip = Get-ChildItem "$Export\industry-radar_mobile_*.zip" | Sort-Object LastWriteTime | Select-Object -Last 1
  Copy-Item $zip.FullName $dst -Force
  Say "copied $($zip.Name) to $dst"
}

# keep the 8 newest zips of each kind and 26 newest logs
foreach ($pat in "industry-radar_mobile_*.zip", "industry-radar_full_*.zip") {
  Get-ChildItem "$Export\$pat" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 8 | Remove-Item -Force
}
Get-ChildItem "$Export\logs\weekly_*.log" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 26 | Remove-Item -Force

$sk = { param($v) if ($SkipFetch) { "skipped" } else { $v } }
Say ("weekly update end: US={0} valuation={1} ledger={2} us_smoke={8} CN={3} cn_ledger={4} smoke={5} packages={6} site={7}" -f $result.US, (& $sk $result.VAL), (& $sk $result.LDG), $result.CN, (& $sk $result.CNLDG), $result.SMOKE, $result.PKG, $(if ($null -eq $result.SITE) { "skipped" } else { $result.SITE }), $result.USSMOKE)
Pop-Location
if ($result.US -and $result.CN -and $result.PKG) { exit 0 } else { exit 1 }
