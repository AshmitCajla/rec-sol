"""WebSocket load test for Rec-sol.

  setup:  python -m loadtest.run_load setup --n 20000
  run:    python -m loadtest.run_load run --n 5000 --active 1000 --hosts 127.0.0.1:8101,127.0.0.1:8102 --procs 4

Measures two different things, reported separately:
  connected sessions  - authenticated sockets that have started an interview and stay open (pings only)
  active turns        - candidate answers submitted at the same instant, each needing 2 LLM calls

Runs against LLM_PROVIDER=mock with configurable latency; real provider quotas are the binding
limit in production and are covered in docs/LOAD_TEST.md, not simulated here.
"""
import argparse
import asyncio
import json
import multiprocessing as mp
import os
import resource
import statistics
import time
import uuid

LOAD_DB = os.environ.get("LOAD_DATABASE_URL", "postgresql://ashmitcajla@localhost:5433/recsol_load")
START = time.time()
IDS_FILE = os.path.join(os.path.dirname(__file__), ".candidates.json")


async def setup(n: int) -> None:
    import asyncpg
    from app.auth import create_candidate_token
    from app.services.blueprint import default_blueprint, DEFAULT_WEIGHTS

    conn = await asyncpg.connect(LOAD_DB)
    await conn.execute("TRUNCATE proctoring_violations, messages, conversations, candidates, candidate_batches, "
                       "evaluation_evidence, evaluations, recruiter_reviews, audit_logs, interviews, users, organizations CASCADE")
    org, user, interview = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await conn.execute("INSERT INTO organizations (id, name, slug) VALUES ($1, 'Load', $2)", org, f"load-{org.hex[:6]}")
    await conn.execute("INSERT INTO users (id, email, name, password_hash, org_id, role, is_active) "
                       "VALUES ($1, $2, 'Load', 'x', $3, 'ADMIN', true)", user, f"load-{user.hex[:6]}@example.test", org)
    await conn.execute(
        "INSERT INTO interviews (id, org_id, created_by, title, role, status, criteria, question_bank, competency_weights, "
        "time_budget_minutes, blueprint_status, proctoring_mode, uses_count, max_uses) "
        "VALUES ($1,$2,$3,'Load','Backend Developer','ACTIVE','[]',$4,$5,60,'approved','off',0,0)",
        interview, org, user, json.dumps(default_blueprint("Backend Developer", [])), json.dumps(DEFAULT_WEIGHTS))
    cands = [(uuid.uuid4(),) for _ in range(n)]
    await conn.copy_records_to_table("candidates", records=[(c, interview, f"Load {i}", "PENDING", 0, False)
                                                            for i, (c,) in enumerate(cands)],
                                     columns=["id", "interview_id", "name", "status", "attempts_used", "proctoring_accommodation"])
    await conn.execute("UPDATE candidates SET consent_given_at = now() WHERE interview_id = $1", interview)
    await conn.copy_records_to_table("conversations", records=[(uuid.uuid4(), c, "CONSENT", 0, 1, 0, 0, 0, "{}") for (c,) in cands],
                                     columns=["id", "candidate_id", "state", "time_elapsed_seconds", "version",
                                              "last_sequence_number", "current_question_index", "current_followups", "coverage"])
    await conn.close()
    with open(IDS_FILE, "w") as f:
        from types import SimpleNamespace
        json.dump([[str(c), create_candidate_token(SimpleNamespace(id=c, interview_id=interview, session_epoch=0))]
                   for (c,) in cands], f)
    print(f"created {n} candidates")


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p))], 1)


def bound_socket(src_port: int):
    import socket
    for offset in range(0, 25000, 997):
        port = 20000 + (src_port + offset) % 25000
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", port))
            return sock
        except OSError:
            sock.close()
    raise OSError("no free source port")


async def session(host, cid, token, results, active_at, hold_until, connect_sem, src_port):
    import websockets
    r = {"connected": False, "started": False, "turn": None}
    try:
        async with connect_sem:
            t0 = time.monotonic()
            # Mirrors the real client: reconnect with backoff when the handshake is refused under burst.
            for attempt in range(6):
                try:
                    h, p = host.split(":")
                    sock = bound_socket(src_port)
                    sock.setblocking(False)
                    await asyncio.get_running_loop().sock_connect(sock, (h, int(p)))
                    ws = await asyncio.wait_for(websockets.connect(f"ws://{host}/ws/interview/{cid}", open_timeout=30,
                                                                   ping_interval=None, max_queue=64, sock=sock), 40)
                    await ws.send(json.dumps({"type": "auth", "token": token}))
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 30))
                    break
                except (OSError, EOFError, websockets.exceptions.InvalidMessage, websockets.exceptions.ConnectionClosed,
                        asyncio.TimeoutError):
                    if attempt == 5:
                        raise
                    r["connect_retries"] = attempt + 1
                    await asyncio.sleep(0.5 * 2 ** attempt)
            if msg.get("type") != "connected":
                r["error"] = msg.get("code") or msg.get("type")
                results.append(r)
                await ws.close()
                return
            r["connected"], r["connect_ms"] = True, (time.monotonic() - t0) * 1000
            t1 = time.monotonic()
            await ws.send(json.dumps({"type": "start_interview"}))
            while (m := json.loads(await asyncio.wait_for(ws.recv(), 60)))["type"] != "interviewer_message":
                if m["type"] == "busy":
                    r["start_busy"] = r.get("start_busy", 0) + 1
                    await asyncio.sleep(m.get("retry_after", 2))
                    await ws.send(json.dumps({"type": "start_interview"}))
            r["started"], r["start_ms"] = True, (time.monotonic() - t1) * 1000

        async def pinger():
            while True:
                await asyncio.sleep(20)
                await ws.send(json.dumps({"type": "ping"}))

        ping_task = asyncio.create_task(pinger())
        try:
            if active_at is not None:
                await asyncio.sleep(max(0, active_at - time.time()))
                turn_id, t2, busy = str(uuid.uuid4()), time.monotonic(), 0
                payload = json.dumps({"type": "candidate_answer", "turn_id": turn_id,
                                      "text": "I profiled the endpoint, found an N+1 query and replaced it with a join."})
                await ws.send(payload)
                deadline = t2 + 180
                while time.monotonic() < deadline:
                    m = json.loads(await asyncio.wait_for(ws.recv(), deadline - time.monotonic()))
                    if m["type"] == "interviewer_message" and m.get("turn_id") == turn_id:
                        r["turn"] = {"ok": True, "ms": (time.monotonic() - t2) * 1000, "busy": busy}
                        break
                    if m["type"] == "busy":
                        busy += 1
                        await asyncio.sleep(m.get("retry_after", 3))
                        await ws.send(payload)
                    elif m["type"] == "error":
                        r["turn"] = {"ok": False, "error": m.get("code"), "busy": busy}
                        break
                else:
                    r["turn"] = {"ok": False, "error": "timeout", "busy": busy}
            while time.time() < hold_until:
                m = json.loads(await asyncio.wait_for(ws.recv(), max(1, hold_until - time.time() + 5)))
                if m["type"] == "session_replaced":
                    r["error"] = "replaced"
                    break
        except asyncio.TimeoutError:
            pass
        finally:
            ping_task.cancel()
            r["alive_at_end"] = ws.state.name == "OPEN"
            await ws.close()
    except Exception as e:
        rcvd = getattr(e, "rcvd", None)
        sent = getattr(e, "sent", None)
        code = rcvd.code if rcvd else (f"local-{sent.code}" if sent else "no-close-frame")
        r["error"] = f"{type(e).__name__}:{code}" if hasattr(e, "rcvd") else type(e).__name__
        r["error_at_s"] = round(time.time() - START, 1)
    results.append(r)


def worker(args):
    pairs, hosts, active_ids, active_at, hold_until, out, base = args
    resource.setrlimit(resource.RLIMIT_NOFILE, (60000, 60000))

    async def main():
        results = []
        sem = asyncio.Semaphore(200)
        await asyncio.gather(*[
            session(hosts[i % len(hosts)], cid, tok, results, active_at if cid in active_ids else None, hold_until, sem,
                    base + i)
            for i, (cid, tok) in enumerate(pairs)
        ])
        with open(out, "w") as f:
            json.dump(results, f)

    asyncio.run(main())


def run(n, active, hosts, procs, hold, ramp_s, label):
    with open(IDS_FILE) as f:
        pairs = json.load(f)[:n]
    active_ids = {cid for cid, _ in pairs[:active]}
    start = time.time()
    active_at = start + ramp_s if active else None
    hold_until = start + ramp_s + hold
    chunks = [pairs[i::procs] for i in range(procs)]
    outs = [f"/tmp/load_{label}_{i}.json" for i in range(procs)]
    with mp.Pool(procs) as pool:
        pool.map(worker, [(c, hosts, active_ids, active_at, hold_until, o, k * len(chunks[0]))
                          for k, (c, o) in enumerate(zip(chunks, outs))])
    results = [r for o in outs for r in json.load(open(o))]

    connected = [r for r in results if r["connected"]]
    started = [r for r in results if r["started"]]
    turns = [r["turn"] for r in results if r.get("turn")]
    ok_turns = [t for t in turns if t["ok"]]
    errors = {}
    for r in results:
        if r.get("error"):
            errors[r["error"]] = errors.get(r["error"], 0) + 1
    report = {
        "label": label, "target_sessions": n, "connected": len(connected), "started": len(started),
        "alive_at_end": sum(1 for r in results if r.get("alive_at_end")),
        "connect_ms_p50": pct([r["connect_ms"] for r in connected], .5),
        "connect_ms_p95": pct([r["connect_ms"] for r in connected], .95),
        "start_ms_p50": pct([r["start_ms"] for r in started], .5),
        "start_ms_p95": pct([r["start_ms"] for r in started], .95),
        "active_turns": active, "turns_ok": len(ok_turns), "turns_failed": len(turns) - len(ok_turns),
        "turn_ms_p50": pct([t["ms"] for t in ok_turns], .5), "turn_ms_p95": pct([t["ms"] for t in ok_turns], .95),
        "turn_ms_max": round(max([t["ms"] for t in ok_turns]), 1) if ok_turns else None,
        "sessions_needing_connect_retry": sum(1 for r in results if r.get("connect_retries")),
        "start_busy_signals": sum(r.get("start_busy", 0) for r in results),
        "turns_that_got_busy": sum(1 for t in turns if t["busy"]),
        "busy_signals_total": sum(t["busy"] for t in turns),
        "errors": errors, "wall_s": round(time.time() - start, 1),
    }
    print(json.dumps(report))
    with open(os.path.join(os.path.dirname(__file__), "results.jsonl"), "a") as f:
        f.write(json.dumps(report) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["setup", "run"])
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--active", type=int, default=0)
    ap.add_argument("--hosts", default="127.0.0.1:8101")
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--hold", type=int, default=30)
    ap.add_argument("--ramp", type=int, default=0, help="seconds to wait before the synchronized active turn")
    ap.add_argument("--label", default="run")
    a = ap.parse_args()
    if a.cmd == "setup":
        asyncio.run(setup(a.n))
    else:
        ramp = a.ramp or max(10, a.n // 400)
        run(a.n, a.active, a.hosts.split(","), a.procs, a.hold, ramp, a.label)
