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

foreach ($port in 8000, 3000) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Is the bot already running? Close its window first."
    }
}

Write-Host "Applying database migrations..."
Push-Location $backend
& $alembic upgrade head
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "alembic upgrade failed" }
Pop-Location

# Always rebuild: `npm start` serves the last build, so without this every dashboard change stays invisible.
Write-Host "Building the dashboard (about a minute)..."
Push-Location $frontend
npm run build
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "frontend build failed" }
Pop-Location

Start-Process powershell -WorkingDirectory $backend -ArgumentList "-NoExit", "-Command",
    "`$Host.UI.RawUI.WindowTitle='GROK BOT backend'; & '$python' -m uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000"
Start-Process powershell -WorkingDirectory $frontend -ArgumentList "-NoExit", "-Command",
    "`$Host.UI.RawUI.WindowTitle='GROK BOT dashboard'; npm start -- -p 3000"

Write-Host ""
Write-Host "Backend:   http://127.0.0.1:8000/health"
Write-Host "Dashboard: http://localhost:3000"
Write-Host "Telegram:  send /menu to your bot (if TELEGRAM_BOT_TOKEN is set in backend\.env)"
