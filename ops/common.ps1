# Shared settings for the ops scripts (dot-sourced by weekly_update.ps1 and push_site.ps1). Keep this file ASCII only:
# Windows PowerShell 5.1 reads scripts without a BOM as the system code page.
# Paths are derived from where the repository is; machine-specific values come from ops\local.json (not committed;
# copy ops\local.example.json). No secrets live here: pushing uses the machine's own `gh auth login`.
$Root = Split-Path -Parent $PSScriptRoot
$CfgFile = Join-Path $PSScriptRoot "local.json"
if (-not (Test-Path $CfgFile)) {
  Write-Host "ABORT: $CfgFile not found. Copy ops\local.example.json to ops\local.json and fill it in (see docs\REBUILD.md)."
  exit 1
}
try { $Cfg = Get-Content $CfgFile -Raw -Encoding UTF8 | ConvertFrom-Json } catch { Write-Host "ABORT: $CfgFile is not valid JSON: $_"; exit 1 }
function CfgOr($v, $d) { if ($null -ne $v -and "$v" -ne "") { $v } else { $d } }
$Parent = Split-Path -Parent $Root
$Export = CfgOr $Cfg.export_dir (Join-Path $Parent ((Split-Path -Leaf $Root) + "_export"))
$Py = CfgOr $Cfg.python ((Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1).Source)
if (-not $Py -or -not (Test-Path $Py)) { Write-Host "ABORT: Python not found (set ""python"" in ops\local.json)"; exit 1 }
if (-not $Cfg.sec_user_agent -or "$($Cfg.sec_user_agent)" -match "example\.com") {
  Write-Host "ABORT: set ""sec_user_agent"" in ops\local.json to a real contact, e.g. ""industry-radar you@yourmail.com"" (SEC fair access)"
  exit 1
}
$env:SEC_USER_AGENT = "$($Cfg.sec_user_agent)"
$env:PYTHONIOENCODING = "utf-8"
$env:IR_EXPORT = $Export                 # read by ops\make_packages.py
$PushEnabled = [bool]$Cfg.push_site
$SiteRepo = "$($Cfg.site_repo)"
$SiteClone = CfgOr $Cfg.site_clone (Join-Path $Parent "industry-radar-site")
$GitName = CfgOr $Cfg.git_name "$(& git config user.name 2>$null)".Trim()
$GitMail = CfgOr $Cfg.git_email "$(& git config user.email 2>$null)".Trim()
