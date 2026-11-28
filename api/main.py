# StudyBuddy AI - FastAPI entry point
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.db import get_pgvector_version, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # runs once when the server starts
    yield      # server runs here; code after yield would run on shutdown


app = FastAPI(title="StudyBuddy AI API", version="0.1.0", lifespan=lifespan)


@app.get("/health")
def health():
    """Report whether the database, pgvector and OpenAI key are ready."""
    try:
        pgvector = get_pgvector_version()
        db_ok = True
    except Exception:
        pgvector, db_ok = None, False

    ready = db_ok and pgvector is not None and bool(os.getenv("OPENAI_API_KEY"))
    return {
        "status": "ok" if ready else "not ready",
        "database": db_ok,
        "pgvector": pgvector,
        "openai_key_set": bool(os.getenv("OPENAI_API_KEY")),
    }