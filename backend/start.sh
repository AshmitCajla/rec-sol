#!/bin/sh
# Single-container start for small deployments (e.g. Render free tier): migrate, run both workers, serve the API.
# Larger deployments should run the workers as separate services (see DEPLOYMENT notes in the README).
set -e
alembic upgrade head
python -m app.workers.evaluation_worker &
python -m app.workers.jobs_worker &
# Trust X-Forwarded-For only from the platform's private network (Render's proxy). "*" would let any client spoof
# its address and get round per-IP rate limits.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.1}"
