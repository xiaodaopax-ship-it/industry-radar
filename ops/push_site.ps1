# Push the built dashboards to the PRIVATE repo set as "site_repo" in ops\local.json (personal use only).
#   Copies site\index.html, site\cn\index.html and site\deep-dive\ into a separate local clone, commits when something
#   changed and pushes. Refuses to push if the remote repository is not private (checked with gh on every run), so the
#   dashboards (which embed third-party data) never end up in a public repository.
# Normal commits (no force push). History grows ~1-2 MB per week compressed; prune manually if it ever matters.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File push_site.ps1      (also called by weekly_update.ps1)
# Exit codes: 0 pushed or nothing to push, 1 error, 2 target not confirmed private.
# Native commands are checked via $LASTEXITCODE (ErrorActionPreference Continue: Windows PowerShell 5.1 turns git's
# progress / warning text on stderr into errors otherwise).
$ErrorActionPreference = "Continue"
$env:GIT_TERMINAL_PROMPT = "0"     # never wait for a credential prompt in the scheduled task
# repository, clone folder, target repo and commit identity: ops\common.ps1 + ops\local.json
. "$PSScriptRoot\common.ps1"
$Clone, $Repo, $Name, $Mail = $SiteClone, $SiteRepo, $GitName, $GitMail
if (-not $Repo -or $Repo -match "your-github-user") { Write-Host "ABORT: set ""site_repo"" in ops\local.json"; exit 1 }
if (-not $Name -or -not $Mail) { Write-Host "ABORT: set git_name / git_email in ops\local.json (or git config user.name / user.email)"; exit 1 }

function G { $o = & git -C $Clone -c "user.name=$Name" -c "user.email=$Mail" @args 2>&1; $script:gc = $LASTEXITCODE; return $o }
function Fail($m) { Write-Host "ABORT: $m"; exit 1 }

# 1. safety: the target must be private
$vis = "$(& gh repo view $Repo --json visibility --jq .visibility 2>&1)".Trim()
if ($vis -ne "PRIVATE") { Write-Host "ABORT: $Repo is not confirmed PRIVATE (got '$vis'); nothing pushed"; exit 2 }

# 2. local clone (created on first run)
if (-not (Test-Path "$Clone\.git")) {
  $null = & git clone -q "https://github.com/$Repo.git" $Clone 2>&1
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path "$Clone\.git")) { Fail "clone failed" }
}
$null = G checkout -q -B main
$remoteMain = "$(G ls-remote origin refs/heads/main)"
if ($gc -ne 0) { Fail "cannot reach origin: $remoteMain" }
if ($remoteMain) { $o = G pull -q --ff-only origin main; if ($gc -ne 0) { Fail "pull failed: $o" } }

# 3. copy the dashboards (only the built pages; never data/, caches or logs)
foreach ($f in "index.html", "cn\index.html") {
  if (-not (Test-Path "$Root\site\$f")) { Fail "missing site\$f (build first)" }
  New-Item -ItemType Directory -Force -Path (Split-Path "$Clone\$f") | Out-Null
  Copy-Item "$Root\site\$f" "$Clone\$f" -Force
}
if (Test-Path "$Root\site\deep-dive") {
  if (Test-Path "$Clone\deep-dive") { Remove-Item -Recurse -Force "$Clone\deep-dive" }
  Copy-Item -Recurse "$Root\site\deep-dive" "$Clone\deep-dive"
}
# README text lives in site_repo_README.md (UTF-8; this script stays ASCII so Windows PowerShell 5.1 parses it)
Copy-Item "$PSScriptRoot\site_repo_README.md" "$Clone\README.md" -Force
if (-not (Test-Path "$Clone\.gitattributes")) { "*.html -diff" | Set-Content "$Clone\.gitattributes" -Encoding ASCII }
# Cloudflare Pages response headers: never indexed, always revalidated (a refresh shows the latest weekly build)
@("/*", "  X-Robots-Tag: noindex, nofollow", "  Cache-Control: no-cache", "  Referrer-Policy: no-referrer") | Set-Content "$Clone\_headers" -Encoding ASCII
"User-agent: *`nDisallow: /" | Set-Content "$Clone\robots.txt" -Encoding ASCII

# 4. commit + push when something changed
$null = G add -A
$null = G diff --cached --quiet
if ($gc -eq 0) { Write-Host "site repo: no changes"; exit 0 }
$stamp = Get-Date -Format "yyyy-MM-dd HH:mm"
$o = G commit -q -m "Dashboards $stamp"; if ($gc -ne 0) { Fail "commit failed: $o" }
$o = G push -q -u origin main; if ($gc -ne 0) { Fail "push failed: $o" }
$head = "$(G rev-parse HEAD)".Trim()
$remote = ("$(G ls-remote origin refs/heads/main)" -split "\s+")[0]
if ($remote -ne $head) { Write-Host "WARN: remote main $remote does not match local $head"; exit 1 }
Write-Host "site repo: pushed $($head.Substring(0, 7)) to $Repo (private)"
exit 0
