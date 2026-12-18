# syntax=docker/dockerfile:1
# EstateIQ production image: the Flask API (gunicorn) and the static frontend
# served by the bundled Node server, both supervised by one container command.
#
#   docker build -t estateiq .
#   docker run --env-file .env -p 8000:8000 -v estateiq-data:/data estateiq

# ---------- frontend build stage (no compiler needed: the UI is plain ES5) ----------
FROM node:20-alpine AS frontend
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev || npm install --omit=dev
COPY assets ./assets
COPY pages ./pages
COPY tools ./tools
COPY index.html login.html register.html forgot.html public-inquiry.html ./

# ---------- runtime ----------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NODE_ENV=production \
    PORT=8000 \
    ESTATEIQ_ENV=production \
    ESTATEIQ_DATABASE=/data/estateiq.sqlite3 \
    ESTATEIQ_SEED_DEMO_DATA=0 \
    ESTATEIQ_COOKIE_SECURE=1 \
    ESTATEIQ_API_TARGET=http://127.0.0.1:5000

# Node is required only to serve the static frontend; tini reaps the two children.
RUN apt-get update \
 && apt-get install -y --no-install-recommends nodejs tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 estateiq

WORKDIR /app
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Application code. backend/scoring.py imports ml.pipeline to build model
# inputs, so the pipeline module must ship beside the trained artifact.
COPY backend ./backend
COPY ml/__init__.py ml/pipeline.py ./ml/
COPY ml/artifacts ./ml/artifacts
COPY --from=frontend /app/assets ./assets
COPY --from=frontend /app/pages ./pages
COPY --from=frontend /app/tools ./tools
COPY --from=frontend /app/index.html /app/login.html /app/register.html /app/forgot.html /app/public-inquiry.html ./
COPY --from=frontend /app/package.json ./package.json

RUN mkdir -p /data && chown -R estateiq:estateiq /data /app
USER estateiq
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/api/health', timeout=3).status == 200 else 1)"

# start.sh runs gunicorn (API, loopback only) and the Node static/proxy server (public).
COPY --chown=estateiq:estateiq tools/start.sh /app/tools/start.sh
RUN chmod +x /app/tools/start.sh
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/tools/start.sh"]
