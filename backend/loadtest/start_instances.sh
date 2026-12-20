#!/bin/sh
# Start N backend instances sharing one Postgres + Redis (horizontal scaling on one host).
# Usage: loadtest/start_instances.sh 4 [llm_concurrency] [mock_latency_ms]
set -e
cd "$(dirname "$0")/.."
N=${1:-4}
export ENVIRONMENT=development
export DATABASE_URL=postgresql+asyncpg://ashmitcajla@localhost:5433/recsol_load
export REDIS_URL=redis://localhost:6379/1
export JWT_SECRET_KEY=load-test-secret-key-0123456789abcdefghij
export LLM_PROVIDER=mock
export LLM_MAX_CONCURRENCY=${2:-200}
export LLM_MOCK_LATENCY_MS=${3:-1500}
export LLM_QUEUE_TIMEOUT_SECONDS=20
export DB_POOL_SIZE=10
export DB_MAX_OVERFLOW=10
export REDIS_MAX_CONNECTIONS=100
export MAX_WS_SESSIONS=${MAX_WS_SESSIONS:-20000}
ulimit -n 60000
redis-cli -n 1 flushdb >/dev/null
for i in $(seq 1 "$N"); do
  port=$((8100 + i))
  nohup venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$port" --no-access-log --log-level warning \
    --ws-ping-interval 30 --ws-ping-timeout 30 --backlog 4096 > "/tmp/load_instance_$port.log" 2>&1 &
  echo $! >> /tmp/load_instances.pids
done
sleep 4
for i in $(seq 1 "$N"); do curl -sf "http://127.0.0.1:$((8100 + i))/api/ready" >/dev/null && echo "instance $((8100 + i)) ready"; done
