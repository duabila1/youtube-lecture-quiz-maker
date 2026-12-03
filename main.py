"""FastAPI application entry point for YouTube Lecture Transcript Quiz Maker."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Header, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.lecture_service import (
    FetchCancelledError,
    LectureFetchError,
    fetch_lecture,
    progress_store,
)
from app.models import LectureFetchRequest, QuizGenerateRequest
from app.quiz_service import QuizGenerationError, generate_quiz

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="QUIZ MANIA ByDuaBilal",
    version="1.0.0",
    description="Convert YouTube lecture videos and study notes into A-D multiple-choice quizzes.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    """Serve the single-page workspace."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health_check() -> dict:
    """Simple readiness probe."""
    return {"status": "ok"}


@app.get("/api/lecture/progress/{request_id}")
async def get_fetch_progress(request_id: str) -> dict:
    """Return the latest in-flight step status for a lecture fetch."""
    return progress_store.get(
        request_id,
        {"step": "pending", "message": "Preparing lecture fetch..."},
    )


@app.post("/api/lecture/fetch")
async def api_fetch_lecture(
    payload: LectureFetchRequest,
    request: Request,
    x_gemini_api_key: Optional[str] = Header(default=None),
):
    """Fetch YouTube metadata, chapters, and transcript (with audio fallback & speech check)."""
    try:
        result = await fetch_lecture(
            youtube_url=payload.youtubeUrl,
            request_id=payload.requestId,
            gemini_api_key=x_gemini_api_key,
            cancel_check=request.is_disconnected,
        )
        return result
    except FetchCancelledError:
        return Response(status_code=499)
    except LectureFetchError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.detail)


@app.post("/api/quiz/generate")
async def api_generate_quiz(
    payload: QuizGenerateRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
):
    """Generate an A-D multiple-choice quiz from lecture sections or pasted notes."""
    try:
        return await generate_quiz(payload, gemini_api_key=x_gemini_api_key)
    except QuizGenerationError as exc:
        return JSONResponse(status_code=exc.status_code, content={"message": exc.message})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
