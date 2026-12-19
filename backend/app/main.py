import logging
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import get_settings
from app.routers import auth, interviews, candidates, evaluations
from app.websocket import interview_ws

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

app = FastAPI(title="Rec-sol", description="AI Technical Screening Platform", version="1.0.0")

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MAX_UPLOAD_SIZE = 50 * 1024 * 1024


@app.middleware("http")
async def limit_upload_size(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_UPLOAD_SIZE:
        return JSONResponse(status_code=413, content={"detail": "Upload too large (max 50MB)"})
    return await call_next(request)


app.include_router(auth.router)
app.include_router(interviews.router)
app.include_router(candidates.router)
app.include_router(evaluations.router)
app.include_router(interview_ws.router)


@app.get("/api/health")
async def health():
    from app.websocket.interview_ws import active_connections
    return {
        "status": "healthy",
        "service": "rec-sol",
        "active_interviews": len(active_connections),
    }
