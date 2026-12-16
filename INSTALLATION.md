# Installation

## Requirements

- Python **3.12+** (built and tested with 3.13)
- Node.js **20.9+** (built with Node 26; the Docker image uses Node 24)
- Optional: Docker + Docker Compose (for PostgreSQL / production)

## Option A — Local (SQLite, paper mode)

### 1. Backend

Windows (PowerShell or Git Bash):
```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt
copy ..\.env.example .env          # Git Bash / Linux: cp ../.env.example .env
```
Linux/macOS: use `.venv/bin/...` instead of `.venv/Scripts/...`.

Edit `backend/.env`:
- `API_KEY` — generate one: `python -c "import secrets;print(secrets.token_urlsafe(48))"`
- `DATABASE_URL=sqlite+aiosqlite:///./grokbot.db`
- leave `LIVE_TRADING_ENABLED=false`

Create the database and start:
```bash
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app_factory --factory --host 127.0.0.1 --port 8000
```
Check: `curl http://127.0.0.1:8000/health` → `{"status":"ok","database":true,"supervisor_running":true,...}`

The supervisor starts automatically and begins scanning in **PAPER** mode.

### 2. Frontend

```bash
cd frontend
npm ci
```
Create `frontend/.env.local`:
```
BACKEND_URL=http://127.0.0.1:8000
BOT_API_KEY=<exactly the same value as API_KEY in backend/.env>
```
Then:
```bash
npm run build
npm start            # http://localhost:3000
# or for development: npm run dev
```

### 3. Verify

```bash
cd backend && .venv/Scripts/python -m pytest -q        # all tests should pass
cd frontend && npm test
.venv/Scripts/python scripts/smoke_cycle.py            # one real scan against live APIs (paper)
.venv/Scripts/python scripts/smoke_paper_broker.py     # simulated $50 BONK round-trip with real quotes
```

## Option B — Docker Compose (PostgreSQL)

```bash
cp .env.example .env
# set API_KEY, BOT_API_KEY (= API_KEY), POSTGRES_PASSWORD, optionally DASHBOARD_USER/PASSWORD
docker compose up -d --build
docker compose logs -f backend
```
The backend container applies migrations (`alembic upgrade head`) on start. Dashboard:
http://127.0.0.1:3000. Ports bind to localhost only — see DEPLOYMENT.md for public access.

> The Docker setup was written but **not executed** on the build machine (Docker was not
> installed there). If you hit a build problem, see TROUBLESHOOTING.md.

## Activating paper trading

Paper trading is the default and needs nothing else: the supervisor runs autonomously, opening
and closing simulated positions from a virtual $10,000 balance (`paper_starting_balance_usd`).
To keep it analysing but not opening positions, untick **Autonomous execution** in Settings.
