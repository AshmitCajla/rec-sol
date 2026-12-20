#!/bin/sh
# Single-container start for small deployments (e.g. Render free tier): migrate, run both workers, serve the API.
# Larger deployments should run the workers as separate services (see DEPLOYMENT notes in the README).
set -e
alembic upgrade head
python -m app.workers.evaluation_worker &
python -m app.workers.jobs_worker &
# Trust X-Forwarded-For only from proxies in front of us: the platform's private network (Render's load balancer)
# and Cloudflare's edge (Render is served through Cloudflare; ranges from https://www.cloudflare.com/ips/).
# The client address is then the right-most entry appended by one of them; anything a client wrote further left is
# ignored. "*" would let any client spoof its address and get round per-IP rate limits.
CLOUDFLARE="173.245.48.0/20,103.21.244.0/22,103.22.200.0/22,103.31.4.0/22,141.101.64.0/18,108.162.192.0/18,190.93.240.0/20,188.114.96.0/20,197.234.240.0/22,198.41.128.0/17,162.158.0.0/15,104.16.0.0/13,104.24.0.0/14,172.64.0.0/13,131.0.72.0/22,2400:cb00::/32,2606:4700::/32,2803:f800::/32,2405:b500::/32,2405:8100::/32,2a06:98c0::/29,2c0f:f248::/32"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.1,$CLOUDFLARE}"
