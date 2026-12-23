# Lets you start the bot from Telegram: runs backend\app\launcher.py in the background now and at every Windows login.
# Usage:   powershell -ExecutionPolicy Bypass -File "C:\Claude Bot\install-launcher.ps1"
# Remove:  add -Remove
param([switch]$Remove)

$ErrorActionPreference = "Stop"
$backend = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "backend"
$pythonw = Join-Path $backend ".venv\Scripts\pythonw.exe"
$link = Join-Path ([Environment]::GetFolderPath("Startup")) "GROK BOT launcher.lnk"

# Stop the running launcher, if any (also needed to load a new version of it)
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -like "*-m app.launcher*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

if ($Remove) {
    if (Test-Path $link) { Remove-Item $link }
    Write-Host "Launcher removed. The bot itself was not touched."
    exit 0
}
if (-not (Test-Path $pythonw)) { throw "Python venv missing. See INSTALLATION.md." }

$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m app.launcher"
$shortcut.WorkingDirectory = $backend
$shortcut.Save()
Start-Process $pythonw -ArgumentList "-m", "app.launcher" -WorkingDirectory $backend
Write-Host "Launcher installed. While the bot is off, open its Telegram chat and press the start button (or send /startbot)."
