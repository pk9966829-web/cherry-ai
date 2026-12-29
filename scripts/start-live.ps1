# Start the CHERRY AI live loop on Windows.
# Secrets in backend/.env are checked for presence only and are never printed.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Find-Python {
    foreach ($candidate in @("py -3.12", "py -3", "python")) {
        try {
            $version = Invoke-Expression "$candidate -c `"import sys; print(sys.version_info.major, sys.version_info.minor)`""
            if ($version -match "^3\.(1[2-9]|[2-9][0-9])") { return $candidate }
        } catch {
            continue
        }
    }
    throw "Python 3.12 or newer is required."
}

function Find-Node {
    $node = Get-Command node -ErrorAction SilentlyContinue
    $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if (-not $node -or -not $npm) { throw "Node.js and npm are required for the Tauri app." }
    $major = [int]((node -v).TrimStart("v").Split(".")[0])
    if ($major -lt 20) { throw "Node.js 20 or newer is required." }
}

function Read-EnvMap([string]$Path) {
    $map = @{}
    if (-not (Test-Path $Path)) { return $map }
    Get-Content $Path | ForEach-Object {
        $line = $_.Trim()
        if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) { return }
        $name, $value = $line.Split("=", 2)
        $map[$name.Trim()] = $value.Trim().Trim('"')
    }
    return $map
}

Find-Node
$Python = Find-Python
$VenvPython = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating backend virtual environment."
    Invoke-Expression "$Python -m venv `"$Root\backend\.venv`""
}
& $VenvPython -m pip install -q -r (Join-Path $Root "backend\requirements.txt") -r (Join-Path $Root "desktop\requirements.txt")

$EnvPath = Join-Path $Root "backend\.env"
if (-not (Test-Path $EnvPath)) {
    throw "backend/.env is missing. Copy backend/.env.example and add the VOSI_NVIDIA_* values."
}
$EnvMap = Read-EnvMap $EnvPath
$Required = @("VOSI_NVIDIA_API_KEY", "VOSI_NVIDIA_BASE_URL", "VOSI_NVIDIA_MODEL")
$Missing = @()
foreach ($name in $Required) {
    $value = [string]$EnvMap[$name]
    if (-not $value -or $value -match "^(replace|your_|changeme)") { $Missing += $name }
}
if ($Missing.Count -gt 0) {
    throw ("backend/.env is missing required settings: " + ($Missing -join ", "))
}
Write-Host "backend/.env has VOSI_NVIDIA_API_KEY, VOSI_NVIDIA_BASE_URL, and VOSI_NVIDIA_MODEL."
if (-not $EnvMap["VOSI_NVIDIA_VISION_MODEL"]) {
    Write-Host "VOSI_NVIDIA_VISION_MODEL is unset. Frames will use the default Nano Omni vision model, then OCR fallback."
}

$Backend = Start-Process -FilePath $VenvPython -ArgumentList "-m","uvicorn","main:app","--host","127.0.0.1","--port","8001" -WorkingDirectory (Join-Path $Root "backend") -PassThru
Write-Host "Backend starting on http://127.0.0.1:8001 (pid $($Backend.Id))."

$Screen = Join-Path $Root "screen ai"
if (-not (Test-Path (Join-Path $Screen "node_modules"))) {
    Push-Location $Screen
    npm.cmd ci
    Pop-Location
}
Start-Process -FilePath "npm.cmd" -ArgumentList "run","tauri","dev" -WorkingDirectory $Screen
Write-Host "Tauri is starting. Use the live panel Self-check button after the backend is up."
Write-Host "GET http://127.0.0.1:8001/live/selfcheck"
