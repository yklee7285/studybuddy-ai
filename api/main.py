# StudyBuddy AI - FastAPI entry point
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from sqlalchemy import select

from api.db import Document, SessionLocal, get_pgvector_version, init_db
from api.rag import SUPPORTED_TYPES, answer_question, index_file
from api.schemas import ChatRequest, ChatResponse, DocumentOut, PathRequest, Source

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="StudyBuddy AI API", version="0.2.0", lifespan=lifespan)


# ---------- Helpers ----------

def check_file_type(filename: str):
    """Reject files we can't read."""
    if Path(filename).suffix.lower() not in SUPPORTED_TYPES:
        raise HTTPException(400, f"Only {', '.join(sorted(SUPPORTED_TYPES))} files are supported")


def raise_ai_error(exc: Exception):
    """Turn an AI provider error into a clear HTTP error."""
    message = str(exc)
    lowered = message.lower()
    if "429" in message or "resource_exhausted" in lowered or "quota" in lowered:
        raise HTTPException(429, "AI rate limit reached. Wait a minute and try again.")
    if "504" in message or "deadline" in lowered or "timeout" in lowered:
        raise HTTPException(504, "The AI model took too long to answer. Please try again.")
    raise HTTPException(502, f"AI service error: {message[:300]}")


def register_and_index(path: Path, filename: str) -> DocumentOut:
    """Create a documents row, index the file, and save the chunk count."""
    with SessionLocal() as session:
        doc = Document(filename=filename)
        session.add(doc)
        session.commit()  # commit first so the row gets an id

        try:
            doc.num_chunks = index_file(path, doc.id, filename)
        except ValueError as exc:  # unreadable or unsupported file
            session.delete(doc)
            session.commit()
            raise HTTPException(400, str(exc))
        except Exception as exc:  # embedding/API failure
            session.delete(doc)  # don't leave a half-indexed document behind
            session.commit()
            raise_ai_error(exc)

        session.commit()
        session.refresh(doc)
        return DocumentOut.model_validate(doc)


# ---------- Endpoints ----------

@app.get("/health")
def health():
    """Report whether the database, pgvector and an LLM key are ready."""
    try:
        pgvector = get_pgvector_version()
        db_ok = True
    except Exception:
        pgvector, db_ok = None, False

    key_set = bool(os.getenv("OPENAI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    ready = db_ok and pgvector is not None and key_set
    return {
        "status": "ok" if ready else "not ready",
        "database": db_ok,
        "pgvector": pgvector,
        "llm_key_set": key_set,
    }


@app.post("/documents", response_model=DocumentOut)
def upload_document(file: UploadFile = File(...)):
    """Upload a PDF, DOCX or PPTX file and index it."""
    check_file_type(file.filename)
    safe_name = Path(file.filename).name  # strip any folder parts from the name
    dest = UPLOAD_DIR / safe_name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    return register_and_index(dest, safe_name)


@app.post("/documents/from-path", response_model=DocumentOut)
def index_from_path(req: PathRequest):
    """Index a file that is already on this computer (used by Power Automate)."""
    path = Path(req.path)
    if not path.is_file():
        raise HTTPException(404, f"File not found: {req.path}")
    check_file_type(path.name)
    return register_and_index(path, path.name)


@app.get("/documents", response_model=list[DocumentOut])
def list_documents():
    """List all indexed documents, newest first."""
    with SessionLocal() as session:
        docs = session.scalars(select(Document).order_by(Document.uploaded_at.desc())).all()
        return [DocumentOut.model_validate(d) for d in docs]


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    """Answer a question using only the uploaded notes."""
    try:
        answer, chunks = answer_question(req.question, req.document_id)
    except Exception as exc:
        raise_ai_error(exc)

    sources = [
        Source(
            filename=c.metadata["filename"],
            page=c.metadata.get("page"),
            text=c.page_content[:300],  # short preview for the UI
        )
        for c in chunks
    ]
    return ChatResponse(answer=answer, sources=sources)