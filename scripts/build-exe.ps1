# Builds Tascam Notes into dist\TascamNotes and, optionally, the installer.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1 -Installer
#
# Requires .venv313 with pyinstaller, pystray, pillow and the transcription backends.

param(
    [switch]$Installer,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv313\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Not found: $python. Create .venv313 and install the build dependencies."
}

& $python -c "import PyInstaller, pystray, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Install the build dependencies: $python -m pip install pyinstaller pystray pillow"
}

& $python scripts\make_icon.py

if ($Clean) {
    Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
}

Write-Host "Building the application (this may take 10-20 minutes)..." -ForegroundColor Cyan
& $python -m PyInstaller packaging\tascam-notes.spec --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$appDir = Join-Path $root "dist\TascamNotes"
$appExe = Join-Path $appDir "TascamNotes.exe"
if (-not (Test-Path $appExe)) { throw "Not found: $appExe" }

# Licenses must sit next to the EXE (and inside the installer payload),
# not only in _internal, so they are visible without unpacking.
Remove-Item (Join-Path $appDir "licenses") -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root "licenses") $appDir -Recurse -Force
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md") $appDir -Force
Copy-Item (Join-Path $root "LICENSE") $appDir -Force

Write-Host "Ready: $appExe" -ForegroundColor Green

if ($Installer) {
    Write-Host "Building the installer..." -ForegroundColor Cyan
    & $python -m PyInstaller packaging\installer.spec --noconfirm
    if ($LASTEXITCODE -ne 0) { throw "Failed to build the installer." }
    $setup = Join-Path $root "dist\TascamNotesSetup.exe"
    if (Test-Path $setup) {
        Write-Host "Installer: $setup" -ForegroundColor Green
    }
}
