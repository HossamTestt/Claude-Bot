# Starts GROK BOT locally: applies DB migrations, then opens the backend (API + agents + Telegram)
# and the dashboard in two PowerShell windows. Close a window (or Ctrl+C in it) to stop that part.
# Usage:  powershell -ExecutionPolicy Bypass -File "C:\Claude Bot\start-bot.ps1"

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
$alembic = Join-Path $backend ".venv\Scripts\alembic.exe"

if (-not (Test-Path (Join-Path $backend ".env"))) { throw "backend\.env is missing. Copy .env.example to backend\.env and fill it in." }
if (-not (Test-Path $python)) { throw "Python venv missing. See INSTALLATION.md (python -m venv .venv; pip install -r requirements-dev.txt)." }

function Test-PortUsed($port) { [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }
if (Test-PortUsed 8000) { throw "Port 8000 is already in use. Is the bot already running? Close its window first." }
# The dashboard takes the first free port, so another project on 3000 does not block the bot.
$dashPort = 3000..3010 | Where-Object { -not (Test-PortUsed $_) } | Select-Object -First 1
if (-not $dashPort) { throw "Ports 3000 to 3010 are all in use: no free port for the dashboard." }

Write-Host "Applying database migrations..."
Push-Location $backend
& $alembic upgrade head
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "alembic upgrade failed" }
# Which preset to run with (your presets are in backend\presets.json). Enter keeps the current settings.
& $python -m app.engine.presets
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "the preset could not be loaded (reason above); nothing was changed" }
Pop-Location

# Always rebuild: `npm start` serves the last build, so without this every dashboard change stays invisible.
Write-Host "Building the dashboard (about a minute)..."
Push-Location $frontend
npm run build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "frontend build failed" }
Pop-Location

Start-Process powershell -WorkingDirectory $backend -ArgumentList "-NoExit", "-Command",
    "`$Host.UI.RawUI.WindowTitle='GROK BOT backend'; & '$python' -m uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000"
# The dashboard can control the bot, so by default it listens on this computer only (127.0.0.1) and needs no password.
# To open it to other devices: set DASHBOARD_USER and DASHBOARD_PASSWORD (12+ characters) and DASHBOARD_HOST=0.0.0.0
# in the environment before running this script (then a password is required on every request).
$dashHost = if ($env:DASHBOARD_HOST) { $env:DASHBOARD_HOST } else { "127.0.0.1" }
$authMode = if ($env:DASHBOARD_USER -and $env:DASHBOARD_PASSWORD) { "" } else { "local-only" }
if ($dashHost -ne "127.0.0.1" -and $authMode -eq "local-only") {
    throw "DASHBOARD_HOST=$dashHost opens the dashboard to the network: set DASHBOARD_USER and DASHBOARD_PASSWORD first."
}
Start-Process powershell -WorkingDirectory $frontend -ArgumentList "-NoExit", "-Command",
    "`$Host.UI.RawUI.WindowTitle='GROK BOT dashboard'; `$env:DASHBOARD_AUTH_DISABLED='$authMode'; `$env:DASHBOARD_BIND_HOST='$dashHost'; npm start -- -p $dashPort -H $dashHost"

Write-Host ""
Write-Host "Backend:   http://127.0.0.1:8000/health"
Write-Host "Dashboard: http://localhost:$dashPort"
Write-Host "Telegram:  send /menu to your bot (if TELEGRAM_BOT_TOKEN is set in backend\.env)"
