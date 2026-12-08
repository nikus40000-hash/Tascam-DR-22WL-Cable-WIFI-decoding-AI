# Регистрирует ежедневную задачу в Планировщике задач Windows.
# Это отдельный сценарий «раз в сутки»; интервальный таймер настраивается
# в GUI или командой `tascam-notes autosync on`.
param(
    [string]$Time = "19:00",
    [string]$TaskName = "Tascam Notes Daily"
)

$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "daily.ps1"
if (-not (Test-Path $script)) {
    throw "Не найден $script"
}

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""

$trigger = New-ScheduledTaskTrigger -Daily -At $Time

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "Tascam DR-22WL -> архив -> расшифровка -> Obsidian" `
    -Force | Out-Null

Write-Host ('Задача "{0}" зарегистрирована: ежедневно в {1}.' -f $TaskName, $Time)
Write-Host ('Проверить: Get-ScheduledTask -TaskName "{0}"' -f $TaskName)
Write-Host ('Удалить:   Unregister-ScheduledTask -TaskName "{0}" -Confirm:$false' -f $TaskName)
