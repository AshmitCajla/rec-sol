from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import get_settings
from app.routers import auth, interviews, candidates, evaluations
from app.websocket import interview_ws

app = FastAPI(title="Rec-sol", description="AI Technical Screening Platform", version="1.0.0")

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(interviews.router)
app.include_router(candidates.router)
app.include_router(evaluations.router)
app.include_router(interview_ws.router)


@app.get("/api/health")
async def health():
    return {"status": "healthy", "service": "rec-sol"}
