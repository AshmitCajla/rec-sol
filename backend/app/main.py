import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from app.config import get_settings
from app.database import engine
from app.redis_client import get_redis, close_redis
from app.routers import auth, interviews, candidates, evaluations, dashboard, recordings, org, campaigns, imports, review
from app.websocket import interview_ws

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_runtime()
    from app.services.jobs import register_local_handler
    from app.services.resume_pipeline import process_resume_upload
    from app.services.email_service import deliver
    register_local_handler("resume", process_resume_upload)
    register_local_handler("email", deliver)
    from app.services.candidate_import import run_import_job
    from app.services.campaign import run_campaign_job
    register_local_handler("import", run_import_job)
    register_local_handler("campaign", run_campaign_job)
    yield
    await close_redis()
    await engine.dispose()


app = FastAPI(title="Rec-sol", description="AI Technical Screening Platform", version="1.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Segment-Started-At", "Range"],
    expose_headers=["X-Total-Count", "Content-Range", "Accept-Ranges", "Content-Length"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response

MAX_BODY_BYTES = 60 * 1024 * 1024


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Request body too large"})
    except ValueError:
        return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length"})
    return await call_next(request)


app.include_router(auth.router)
app.include_router(interviews.router)
app.include_router(candidates.router)
app.include_router(evaluations.router)
app.include_router(dashboard.router)
app.include_router(recordings.router)
app.include_router(org.router)
app.include_router(campaigns.router)
app.include_router(imports.router)
app.include_router(review.router)
app.include_router(interview_ws.router)


@app.get("/api/health")
async def health():
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/api/ready")
async def ready():
    """Readiness: dependencies reachable. Load balancers should route on this."""
    checks = {}
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"error: {type(e).__name__}"
    redis = get_redis()
    if redis is None:
        checks["redis"] = "not_configured"
    else:
        try:
            await redis.ping()
            checks["redis"] = "ok"
        except Exception as e:
            checks["redis"] = f"error: {type(e).__name__}"
    ok = checks["database"] == "ok" and checks["redis"] in ("ok", "not_configured")
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "degraded", **checks})


def _require_metrics_access(request: Request) -> None:
    import hmac
    from fastapi import HTTPException
    token = settings.metrics_token
    if not token:
        if settings.environment in ("development", "test"):
            return
        raise HTTPException(404, "Not found")
    supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "Metrics token required")


async def _ops_summary() -> dict:
    from app.services.observability import failure_summary
    from app.database import async_session
    async with async_session() as db:
        return await failure_summary(db, hours=24)


@app.get("/api/metrics")
async def metrics(request: Request):
    _require_metrics_access(request)
    from app.services.sessions import sessions
    from app.services.llm_service import llm_gateway
    from app.services.eval_queue import queue_depth
    from app.services import jobs
    from app.services import voice_metrics
    from app.services.stt_service import stt_service
    from app.services.tts_service import tts_service
    pool = engine.pool
    return {
        "connected_sessions": await sessions.count(),
        "llm_slots_in_use": await llm_gateway.limiter.in_use(),
        "llm_capacity": llm_gateway.limiter.capacity,
        "evaluation_queue_depth": await queue_depth(),
        "resume_queue_depth": await jobs.depth("resume"),
        "email_queue_depth": await jobs.depth("email"),
        "import_queue_depth": await jobs.depth("import"),
        "campaign_queue_depth": await jobs.depth("campaign"),
        "operations_24h": await _ops_summary(),
        "db_pool": {"size": pool.size(), "checked_out": pool.checkedout(), "overflow": pool.overflow()},
        "stt_slots_in_use": await stt_service.limiter.in_use(),
        "tts_slots_in_use": await tts_service.limiter.in_use(),
        "turn_latency_ms_24h": await voice_metrics.summary(24),
        "providers": {"gnani_stt": {"mode": stt_service.mode, **stt_service.breaker.state()},
                      "gnani_tts": {"mode": tts_service.mode, **tts_service.breaker.state()}},
    }
