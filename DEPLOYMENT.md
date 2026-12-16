# Deployment (VPS)

Target: a small Linux VPS (2 vCPU / 2–4 GB RAM) running Docker.

## 1. Prepare the host
```bash
sudo apt update && sudo apt install -y docker.io docker-compose-plugin ufw
sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable
git clone <your-private-repo> grokbot && cd grokbot
cp .env.example .env && chmod 600 .env
```
In `.env`, set `ENVIRONMENT=production`, `API_KEY`, `BOT_API_KEY` (same value), `POSTGRES_PASSWORD`,
`DASHBOARD_USER`/`DASHBOARD_PASSWORD`, and a private `SOLANA_RPC_URLS`. Keep `LIVE_TRADING_ENABLED=false` at first.

## 2. Start
```bash
docker compose up -d --build
docker compose ps                 # all healthy
curl -s 127.0.0.1:8000/health
```

## 3. TLS reverse proxy (Caddy example)
`/etc/caddy/Caddyfile`:
```
bot.example.com {
    reverse_proxy 127.0.0.1:3000
}
```
Only the dashboard is exposed publicly. The backend stays on localhost, and the dashboard reaches it over the compose network.

## 4. Operations
- Logs: `docker compose logs -f backend` (JSON lines). Audit data is in the `system_logs`, `risk_events`, `lifecycle_events`, `orders`, and `transactions` tables.
- Backups: `docker compose exec db pg_dump -U grokbot grokbot > backup-$(date +%F).sql` (schedule it with cron).
- Upgrades: `git pull && docker compose up -d --build`. Migrations run automatically.
- Graceful stop: `docker compose stop backend` (30 s grace period; loops stop cleanly and state is in Postgres). On restart, the supervisor reconciles any interrupted orders and positions.
- Run **one** backend instance only. It is the single writer for orders and positions.

## 5. Going live
Follow [CONFIGURATION.md → Enabling live trading safely](CONFIGURATION.md#enabling-live-trading-safely). Mount the wallet read-only, using the commented `volumes:` block in `docker-compose.yml`.
