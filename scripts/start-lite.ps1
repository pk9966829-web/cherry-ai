# Production-style start for the owner's PC. No uvicorn --reload watcher.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$env:VOSI_LITE_MODE = "true"
& (Join-Path $PSScriptRoot "start-live.ps1")
