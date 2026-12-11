#!/bin/sh
# Container entrypoint: start the WSGI API, then the static frontend in front of it.
set -eu

: "${WORKERS:=3}"
: "${GUNICORN_TIMEOUT:=60}"

# Migrations and demo seeding are idempotent; run them once before serving.
python - <<'PY'
from backend.app import create_app
create_app()  # applies pending migrations, validates production configuration
print("database ready")
PY

gunicorn \
  --bind "127.0.0.1:5000" \
  --workers "$WORKERS" \
  --threads 4 \
  --timeout "$GUNICORN_TIMEOUT" \
  --access-logfile - \
  --error-logfile - \
  --forwarded-allow-ips "127.0.0.1" \
  backend.wsgi:app &

exec node tools/dev-server.mjs
