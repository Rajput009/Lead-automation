# Deployment guide

EstateIQ runs as two processes behind a TLS reverse proxy: the Flask API under
gunicorn and the Node static/proxy server. The included `Dockerfile` and
`docker-compose.yml` wire both together with Caddy for certificates.

## 1. Prerequisites

- Docker Engine 24+ (or Python 3.10+, Node 18+, and a reverse proxy for a manual install)
- A domain that resolves to the host
- A persistent volume for the SQLite database

## 2. Configure

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # paste into the secret field
```

Non-negotiable production values (the API refuses to start otherwise when
`ESTATEIQ_ENV=production`):

| Variable | Value | Why |
|---|---|---|
| `ESTATEIQ_ENV` | `production` | Enables startup validation. |
| `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET` | random 32-byte string | Never the shipped default. |
| `ESTATEIQ_SEED_DEMO_DATA` | `0` | Does not create the published demo accounts. |
| `ESTATEIQ_DEMO_RESET` | `0` | Disables resetting to demo data. |
| `ESTATEIQ_COOKIE_SECURE` | `1` | Session cookie is HTTPS-only. |
| `ESTATEIQ_TRUSTED_PROXY_COUNT` | `1` with the bundled proxy | Rate limiting uses the real client IP. |

Also set `ESTATEIQ_DOMAIN` and `ACME_EMAIL` so Caddy can obtain a certificate,
and raise `ESTATEIQ_PASSWORD_MIN_LENGTH` if your policy requires more than 10.

## 3. Create the first administrator

The database starts empty — no demo accounts are created in production.

```bash
docker compose run --rm -e ESTATEIQ_ADMIN_PASSWORD='<strong-password>' app \
  python -m backend.cli create-admin --email ops@agency.com --name "Ops Lead" --title "Administrator"
```

The CLI applies the same password policy as the API (length, common-password
list, no email or name inside the password).

## 4. Start

```bash
docker compose up -d --build
docker compose ps
curl -fsS https://$ESTATEIQ_DOMAIN/api/health | python -m json.tool
```

`/api/health` must report `"status": "ok"` and `"schema": {"upToDate": true}`.
The container healthcheck fails otherwise.

## 5. Frontend session mode

Set `httpOnlySessions: true` in `assets/js/config.js` for a production build so
the bearer token is never written to browser storage; the HttpOnly cookie carries
the session. Rebuild the image after changing it.

## 6. Backups

The database is a single file on the `/data` volume. Take logical backups rather
than copying the live file:

```bash
docker compose exec app python -m backend.cli backup /data/backup-$(date +%F).sqlite3
docker compose cp app:/data/backup-$(date +%F).sqlite3 ./backups/
```

Run this from cron (or a scheduler) daily, copy off-host, and test a restore
quarterly:

```bash
docker compose stop app
docker compose run --rm -v "$PWD/backups:/restore:ro" app \
  python -c "import shutil; shutil.copy('/restore/backup-YYYY-MM-DD.sqlite3', '/data/estateiq.sqlite3')"
docker compose start app
```

## 7. Upgrades

```bash
git pull
docker compose build
docker compose run --rm app python -m backend.cli migrate   # applies pending migrations
docker compose up -d
```

Migrations are transactional and forward-only; a failed migration rolls back and
leaves the previous schema serving.

## 8. Manual (non-Docker) install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt

export ESTATEIQ_ENV=production ESTATEIQ_SEED_DEMO_DATA=0 ESTATEIQ_COOKIE_SECURE=1
python -m backend.cli migrate
python -m backend.cli create-admin --email ops@agency.com --name "Ops Lead"

gunicorn --bind 127.0.0.1:5000 --workers 3 --threads 4 \
  --forwarded-allow-ips 127.0.0.1 backend.wsgi:app
```

Put nginx/Caddy in front for TLS, serve the static frontend from `pages/`,
`assets/`, and the root HTML files, and proxy `/api/*` to gunicorn. Send
`X-Forwarded-For` from the proxy and set `ESTATEIQ_TRUSTED_PROXY_COUNT` to the
number of proxy hops.

## 9. Monitoring checklist

- Alert when `/api/health` stops returning 200 or `schema.upToDate` is false.
- Watch `429` rates per endpoint — a spike is either an attack or a too-strict limit.
- Watch the `estateiq.request` log for `status >= 500` and for slow `duration_ms`.
- Alert on disk space for the `/data` volume; SQLite needs headroom for WAL files.
- Rotate `ESTATEIQ_AUTH_RATE_LIMIT_HASH_SECRET` only during a maintenance window
  (it resets the in-flight rate-limit counters).

## 10. What is intentionally not automated

- Transactional email for password recovery: the API issues a reset token but
  does not deliver it, so recovery stays admin-driven until an email provider is
  configured. Do not expose `/api/auth/forgot` as self-service before that.
- Off-host backup shipping and certificate monitoring belong to your platform;
  the app provides the primitives (CLI backup, health endpoint, structured logs).

## Performance checks

`tools/benchmark.py` seeds a scratch database and reports p50/p95 for the hot
endpoints plus a 200-row import, so a change can be compared before and after:

```bash
.venv/bin/python -m tools.benchmark --leads 20000 --iterations 10
```

Use it after schema or query changes and before raising traffic expectations.
Two knobs control the ceilings it exercises:

| Variable | Default | Effect |
|---|---|---|
| `ESTATEIQ_MAX_UNBOUNDED_ROWS` | 10000 | Cap for legacy array responses; sets `X-EQ-Result-Truncated` when hit |
| `WORKERS` / threads | 3 workers, 4 threads | gunicorn concurrency (uses the `gthread` worker class) |

Remember that SQLite allows one writer at a time: import throughput is bounded by
write serialisation, not by worker count.
