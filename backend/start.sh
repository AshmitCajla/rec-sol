#!/bin/sh
# Single-container start for small deployments (e.g. Render free tier): migrate, run both workers, serve the API.
# Larger deployments should run the workers as separate services (see DEPLOYMENT notes in the README).
set -e
alembic upgrade head
python -m app.workers.evaluation_worker &
python -m app.workers.jobs_worker &
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="*"
