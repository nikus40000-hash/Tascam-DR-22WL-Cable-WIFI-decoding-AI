# Собирает Tascam Notes в dist\TascamNotes и (по желанию) установщик.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build-exe.ps1 -Installer
#
# Требуется .venv313 с pyinstaller, pystray, pillow и бэкендами расшифровки.

param(
    [switch]$Installer,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv313\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Не найден $python. Создайте .venv313 и установите зависимости сборки."
}

& $python -c "import PyInstaller, pystray, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Установите зависимости сборки: $python -m pip install pyinstaller pystray pillow"
}

& $python scripts\make_icon.py

if ($Clean) {
    Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
}

Write-Host "Сборка приложения (это может занять 10–20 минут)…" -ForegroundColor Cyan
& $python -m PyInstaller packaging\tascam-notes.spec --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller завершился с ошибкой." }

$appDir = Join-Path $root "dist\TascamNotes"
$appExe = Join-Path $appDir "TascamNotes.exe"
if (-not (Test-Path $appExe)) { throw "Не найден $appExe" }

Write-Host "Готово: $appExe" -ForegroundColor Green

if ($Installer) {
    Write-Host "Сборка установщика…" -ForegroundColor Cyan
    & $python -m PyInstaller packaging\installer.spec --noconfirm
    if ($LASTEXITCODE -ne 0) { throw "Не удалось собрать установщик." }
    $setup = Join-Path $root "dist\TascamNotesSetup.exe"
    if (Test-Path $setup) {
        Write-Host "Установщик: $setup" -ForegroundColor Green
    }
}
