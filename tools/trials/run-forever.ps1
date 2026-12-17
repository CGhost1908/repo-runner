# Deneme dongusu bekcisi: dongu cokerse 30 sn sonra yeniden baslatir; docs/trial-runs/STOP gorulunce biter.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$stop = Join-Path $root "docs\trial-runs\STOP"
$log = Join-Path $env:USERPROFILE ".repo-runner\trial-logs\watchdog.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
Set-Location $root
while (-not (Test-Path $stop)) {
    Add-Content $log "$(Get-Date -Format s) dongu basliyor"
    & uv run --frozen python -m tools.trials.loop --workers 3 @args *>> (Join-Path $env:USERPROFILE ".repo-runner\trial-logs\loop.out")
    Add-Content $log "$(Get-Date -Format s) dongu bitti (exit $LASTEXITCODE)"
    if (Test-Path $stop) { break }
    Start-Sleep -Seconds 30
}
Add-Content $log "$(Get-Date -Format s) STOP goruldu, bekci bitti"
