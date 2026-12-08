# Ежедневный запуск цепочки: sync -> transcribe -> notes.
# Используется Планировщиком задач Windows; можно запускать вручную.
param(
    [string]$Config = "",
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not $Python) {
    # Как и run.cmd: сначала venv, где реально установлен Whisper.
    foreach ($candidate in @(".venv", ".venv313")) {
        $exe = Join-Path $root "$candidate\Scripts\python.exe"
        if (Test-Path $exe) {
            $hasWhisper = $false
            try {
                & $exe -c "import whisper" *> $null
                $hasWhisper = ($LASTEXITCODE -eq 0)
            } catch {
                $hasWhisper = $false
            }
            if ($hasWhisper) {
                $Python = $exe
                break
            }
        }
    }
    if (-not $Python) {
        $venv = Join-Path $root ".venv\Scripts\python.exe"
        if (Test-Path $venv) {
            $Python = $venv
        } else {
            $Python = "python"
        }
    }
}

if (-not $Config) {
    $candidates = @(
        (Join-Path $root "config.toml"),
        (Join-Path $env:APPDATA "tascam-notes\config.toml")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            $Config = $candidate
            break
        }
    }
}

$env:PYTHONPATH = Join-Path $root "src"
$arguments = @("-m", "tascam_notes", "run")
if ($Config) {
    $arguments += @("-c", $Config)
}

$logDir = Join-Path $env:LOCALAPPDATA "tascam-notes\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "scheduler.log"
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Write-SchedulerLog([string]$text) {
    [System.IO.File]::AppendAllText($log, $text + [Environment]::NewLine, $utf8)
}

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Write-SchedulerLog "[$stamp] start: $Python $($arguments -join ' ')"

# Python пишет UTF-8; просим PowerShell декодировать вывод так же.
$previousEncoding = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $output = & $Python @arguments 2>&1 | Out-String
    $code = $LASTEXITCODE
} finally {
    [Console]::OutputEncoding = $previousEncoding
}

if ($output.Trim().Length -gt 0) {
    Write-SchedulerLog $output.TrimEnd()
}

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Write-SchedulerLog "[$stamp] exit: $code"

exit $code
