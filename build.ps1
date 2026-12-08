# Builds "NavGuard Ground Control.exe" (single file, no Python needed on the target laptop).
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    throw "Expected virtual environment at $py"
}

& $py tools/make_icon.py | Out-Null
if ($LASTEXITCODE -ne 0) { throw "make_icon.py failed" }

# On an Anaconda-based Python, extension modules load DLLs from Library\bin.
$base = & $py -c "import sys; print(sys.base_prefix)"
$lib = Join-Path $base "Library\bin"
if (Test-Path $lib) { $env:PATH = "$lib;$env:PATH" }

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name "NavGuard Ground Control" `
    --icon "$PSScriptRoot\host\dashboard\icon.ico" `
    --add-data "$PSScriptRoot\host\dashboard\index.html;host\dashboard" `
    --add-data "$PSScriptRoot\host\dashboard\style.css;host\dashboard" `
    --add-data "$PSScriptRoot\host\dashboard\app.js;host\dashboard" `
    --add-data "$PSScriptRoot\host\dashboard\icon.png;host\dashboard" `
    --add-data "$PSScriptRoot\host\dashboard\icon.ico;host\dashboard" `
    --hidden-import host.ngproto `
    --hidden-import host.bridge.qnx_bridge `
    --hidden-import host.dashboard.flight_loop `
    --hidden-import host.dashboard.server `
    --hidden-import host.dev.fake_target `
    --hidden-import host.simulator.drone_sim `
    --hidden-import host.simulator.scenarios `
    --hidden-import PIL.Image --hidden-import PIL.ImageDraw `
    --exclude-module matplotlib --exclude-module tkinter --exclude-module playwright `
    --exclude-module IPython --exclude-module pandas `
    --distpath dist --workpath build/pyinstaller --specpath build `
    app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "`nBuilt: $PSScriptRoot\dist\NavGuard Ground Control.exe"
