# Load test report

Date: 2026-12-20. Harness: [`backend/loadtest/run_load.py`](../backend/loadtest/run_load.py). Raw results: [`backend/loadtest/results.jsonl`](../backend/loadtest/results.jsonl).

## What was measured

Two different numbers, which must not be confused:

| Term | Meaning | What limits it |
|---|---|---|
| **Connected sessions** | Authenticated WebSocket interviews that have started and stay open, sending only keepalive pings | Memory, file descriptors, Redis, how many sockets each instance can hold |
| **Simultaneous active turns** | Candidate answers submitted *at the same instant*. Each one needs two LLM calls, plus STT/TTS in voice mode | **LLM, STT and TTS provider quota.** Infrastructure is not the limit. |

In a real hiring pipeline, 20,000 people in interviews at once produce far fewer simultaneous turns. Each candidate spends most of the time thinking or talking. At one answer every 60 to 90 s, 20,000 sessions works out to about 220 to 330 turns per second, steady state.

## Setup

- **One MacBook (8 cores, 16 GB)** ran everything: 4 backend instances (uvicorn, ports 8101 to 8104), Postgres 16, Redis 7, and 6 load-generator processes. The load generator and the servers competed for the same CPU, so the numbers are pessimistic for the servers.
- **Horizontal scaling was real:** the 4 instances shared one Postgres and one Redis. Session registry, global session cap, per-candidate locks and the LLM concurrency limiter all go through Redis.
- **DB budget:** 4 instances × (pool 10 + overflow 10) = 80 connections, below Postgres `max_connections=100`.
- **LLM: mock provider, 1.5 s per call, 200 global concurrent slots** (`LLM_MAX_CONCURRENCY=200`). The mock stands in for a paid provider tier, and the slot cap is the provider-quota knob. No real Groq, OpenRouter or Gnani calls were made during load tests; see "Real provider limits".
- **Each session:** connect → authenticate → `start_interview` (one row-locked DB transaction) → hold with pings. The "active" subset all submit one answer at the same instant, and retry automatically on `busy`.

## Results (final code)

| Sessions | Connected | Started | Alive at end | Simultaneous turns | Turns OK | Turn p50 | Turn p95 | Backpressure signals | Server errors |
|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| 100 | 100 | 100 | 100 | 100 | 100 | 3.2 s | 3.2 s | none | 0 |
| 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 1,000 | 9.5 s | 15.7 s | none | 0 |
| 5,000 | 5,000 | 5,000 | 5,000 | 2,000 | 2,000 | 18.4 s | 30.9 s | 432 turns told `busy`, all succeeded on retry | 0 |
| 20,000 (run 3) | 20,000 | 20,000 | 20,000 | 1,000 | 1,000 | 11.5 s | 16.5 s | 268 `start` retries (DB pool saturated) | 0 |
| 20,000 (run 4) | 20,000 | 20,000 | 20,000 | 1,000 | 1,000 | 11.5 s | 16.9 s | 245 `start` retries | 0 |
| 20,000 (run 2) | 20,000 | 20,000 | **17,764** | 1,000 | **707** | 6.9 s | 16.4 s | 187 `start` retries | 0 logged |

Other measurements:
- **Global LLM slots** peaked at exactly **200**, the configured cap, across all 4 instances in the 5,000 run. The Redis limiter holds under load.
- **Redis session count** reported **20,000** during the 20k runs, so the global registry was accurate.
- **Server memory:** about 4.0 GB RSS across the 4 instances at 20,000 sessions, roughly 200 KB per session. Peak was 1.7 GB at 5,000.
- **Host CPU** was saturated (1.4% idle) during the 20k connect ramp.

### How to read the turn latency

Turn latency is quota-bound by design. At 200 slots and 1.5 s per call, the system finishes about 66 turns per second. 1,000 simultaneous answers therefore drain in about 15 s (p95 16 s), and 2,000 in about 30 s. Answers that wait in line longer than `LLM_QUEUE_TIMEOUT_SECONDS=20` get a `busy` reply. The client retries with the same `turn_id`, so a retry can't duplicate a turn, and every one of those 432 retried turns succeeded. More capacity is a provider-quota setting: raise `LLM_MAX_CONCURRENCY` to match the plan you buy.

### The failed 20k run (run 2)

2,236 idle sessions closed abnormally during the hold, with no application error logged on any instance. That pattern fits protocol-level ping timeouts (uvicorn `--ws-ping-timeout 30`) while one 8-core host ran 10 processes and 40,000 sockets at about 98% CPU. The two runs before and after it were fully clean, so it is load-generator/host contention, not a reproducible server fault. A real deployment would also handle it on its own: the frontend reconnects with backoff and resumes the interview without losing progress, which the integration tests cover. The cause is still not fully proven. **Repeat this test on separate client and server machines before relying on 20k.**

## Defects the load test found (all fixed and covered by tests)

1. **Unbounded Redis connection pool.** redis-py opens connections without limit by default, so a burst could exhaust Redis `maxclients`. Now a bounded `BlockingConnectionPool` (`REDIS_MAX_CONNECTIONS`).
2. **One Redis error killed the candidate's interview.** A connection reset during `touch()` raised out of the WebSocket loop. Now Redis calls retry with backoff, and a coordination error answers `busy` instead of dropping the session. Regression test: `test_transient_redis_error_does_not_drop_session`.
3. **DB pool exhaustion crashed sessions** (19 crashes in the first 20k run). It now answers `busy` (with `for: start_interview`) or closes with code 1013 ("try again"), and the client retries.

## Real provider limits (the actual ceiling)

Observed during the live browser test on 2026-12-20, using this project's free-tier keys:

- **Groq free tier:** `qwen/qwen3.8-27b` is capped at **1,000 output tokens per minute** for the whole organization. One interview turn uses about 300 to 600 output tokens, so the free tier sustains **about 2 interview turns per minute across all candidates**.
- **OpenRouter free model** (`google/gemma-4-31b-it:free`): returned HTTP 429 at the same time.
- **Gnani:** no API key is configured, so STT and TTS throughput is **untested**.

Under those limits the platform degrades as designed, and the live test showed it. Questions fell back to the approved blueprint wording, resume parsing fell back to basic extraction with a "check carefully" flag, and evaluations were retried by the worker until a provider answered. Nothing was fabricated.

**For 20,000 concurrent interviews you would need roughly 300 LLM turns per second (about 600 calls per second), plus matching STT and TTS throughput.** That requires paid enterprise quotas, possibly across several providers. It cannot be done on free tiers, and no code change alters that.

## What was not tested

- Real Gnani STT/TTS, at any load (no key).
- Real LLM providers at load (mock used; free-tier quota measured separately above).
- Separate client and server machines, a real load balancer, and PgBouncer.
- Long soak runs over hours, memory growth over time, and network partitions.
- Instance crash mid-turn. Recovery is covered logically (persisted state, idempotent turns, lease-based limiter) and by the reconnect integration test, but no process was killed under load.

## Reproduce

```bash
cd backend
createdb -p 5433 recsol_load
DATABASE_URL=postgresql+asyncpg://localhost:5433/recsol_load venv/bin/alembic upgrade head
DATABASE_URL=postgresql+asyncpg://localhost:5433/recsol_load JWT_SECRET_KEY=load-test-secret-key-0123456789abcdefghij \
  venv/bin/python -m loadtest.run_load setup --n 20000
loadtest/start_instances.sh 4 200 1500          # instances, LLM slots, mock latency ms
JWT_SECRET_KEY=load-test-secret-key-0123456789abcdefghij venv/bin/python -m loadtest.run_load run \
  --n 20000 --active 1000 --procs 6 --hold 60 --ramp 120 \
  --hosts 127.0.0.1:8101,127.0.0.1:8102,127.0.0.1:8103,127.0.0.1:8104
kill $(cat /tmp/load_instances.pids)
```
