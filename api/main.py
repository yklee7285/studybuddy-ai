# StudyBuddy AI - FastAPI entry point
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from sqlalchemy import func, select, text

from api.db import Attempt, Document, Question, Quiz, SessionLocal, get_pgvector_version, init_db
from api.quiz import generate_questions
from api.rag import SUPPORTED_TYPES, answer_question, delete_document_chunks, index_file
from api.schemas import (
    ChatRequest, ChatResponse, DeleteResult, DocumentOut, DocumentUpdate, PathRequest,
    QuestionOut, QuestionResult, QuizOut, QuizRequest, Source, SubmitRequest, SubmitResult,
    TopicStat,
)

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="StudyBuddy AI API", version="0.4.0", lifespan=lifespan)


# ---------- Helpers ----------

def check_file_type(filename: str):
    """Reject files we can't read."""
    if Path(filename).suffix.lower() not in SUPPORTED_TYPES:
        raise HTTPException(400, f"Only {', '.join(sorted(SUPPORTED_TYPES))} files are supported")


def clean_subject(subject: str | None) -> str:
    """Trimmed subject name, or 'General' if empty."""
    return (subject or "").strip()[:100] or "General"


def raise_ai_error(exc: Exception):
    """Turn an AI provider error into a clear HTTP error."""
    message = str(exc)
    lowered = message.lower()
    if "429" in message or "resource_exhausted" in lowered or "quota" in lowered:
        raise HTTPException(429, "AI rate limit reached. Wait a minute and try again.")
    if "504" in message or "deadline" in lowered or "timeout" in lowered:
        raise HTTPException(504, "The AI model took too long to answer. Please try again.")
    raise HTTPException(502, f"AI service error: {message[:300]}")


def register_and_index(path: Path, filename: str, subject: str) -> DocumentOut:
    """Create a documents row, index the file, and save the chunk count."""
    with SessionLocal() as session:
        doc = Document(filename=filename, subject=clean_subject(subject))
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


def to_quiz_out(quiz: Quiz) -> QuizOut:
    """Build the student-facing quiz (no correct answers)."""
    return QuizOut(
        quiz_id=quiz.id,
        document_id=quiz.document_id,
        questions=[
            QuestionOut(id=q.id, question=q.question, options=q.options, topic=q.topic)
            for q in quiz.questions
        ],
    )


# ---------- Health ----------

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


# ---------- Documents ----------

@app.post("/documents", response_model=DocumentOut)
def upload_document(file: UploadFile = File(...), subject: str = Form("General")):
    """Upload a PDF, DOCX or PPTX file under a subject and index it."""
    check_file_type(file.filename)
    safe_name = Path(file.filename).name  # strip any folder parts from the name
    dest = UPLOAD_DIR / safe_name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    return register_and_index(dest, safe_name, subject)


@app.post("/documents/from-path", response_model=DocumentOut)
def index_from_path(req: PathRequest):
    """Index a file that is already on this computer (used by Power Automate)."""
    path = Path(req.path)
    if not path.is_file():
        raise HTTPException(404, f"File not found: {req.path}")
    check_file_type(path.name)
    return register_and_index(path, path.name, req.subject)


@app.get("/documents", response_model=list[DocumentOut])
def list_documents():
    """List all indexed documents, newest first."""
    with SessionLocal() as session:
        docs = session.scalars(select(Document).order_by(Document.uploaded_at.desc())).all()
        return [DocumentOut.model_validate(d) for d in docs]


@app.patch("/documents/{document_id}", response_model=DocumentOut)
def update_document(document_id: int, req: DocumentUpdate):
    """Move a document to another subject."""
    with SessionLocal() as session:
        doc = session.get(Document, document_id)
        if doc is None:
            raise HTTPException(404, f"Document {document_id} not found")
        doc.subject = clean_subject(req.subject)
        session.commit()
        session.refresh(doc)
        return DocumentOut.model_validate(doc)


@app.delete("/documents/{document_id}", response_model=DeleteResult)
def delete_document(document_id: int):
    """Delete a document with its chunks, quizzes, answers and uploaded file."""
    with SessionLocal() as session:
        doc = session.get(Document, document_id)
        if doc is None:
            raise HTTPException(404, f"Document {document_id} not found")

        filename = doc.filename
        quizzes_deleted = len(doc.quizzes)
        chunks_deleted = delete_document_chunks(session, document_id)
        session.delete(doc)  # cascades to quizzes, questions and attempts
        session.commit()     # chunks and rows are removed together, or not at all

        same_name_left = session.scalar(
            select(func.count()).select_from(Document).where(Document.filename == filename)
        )

    # Remove the stored copy only if no other document still uses that filename
    if same_name_left == 0:
        (UPLOAD_DIR / filename).unlink(missing_ok=True)

    return DeleteResult(
        document_id=document_id, chunks_deleted=chunks_deleted, quizzes_deleted=quizzes_deleted
    )


# ---------- Chat ----------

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


# ---------- Quizzes ----------

@app.post("/quizzes", response_model=QuizOut)
def create_quiz(req: QuizRequest):
    """Generate a multiple-choice quiz from one document."""
    with SessionLocal() as session:
        if session.get(Document, req.document_id) is None:
            raise HTTPException(404, f"Document {req.document_id} not found")

    try:
        generated = generate_questions(req.document_id, req.num_questions, req.topic)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise_ai_error(exc)

    with SessionLocal() as session:
        quiz = Quiz(document_id=req.document_id, topic=req.topic)
        quiz.questions = [
            Question(
                question=g.question,
                options=g.options,
                correct_index=g.correct_index,
                explanation=g.explanation,
                topic=g.topic,
            )
            for g in generated
        ]
        session.add(quiz)  # cascade saves the questions too
        session.commit()
        session.refresh(quiz)
        return to_quiz_out(quiz)


@app.get("/quizzes/{quiz_id}", response_model=QuizOut)
def get_quiz(quiz_id: int):
    """Fetch an existing quiz (questions only, no answers)."""
    with SessionLocal() as session:
        quiz = session.get(Quiz, quiz_id)
        if quiz is None:
            raise HTTPException(404, f"Quiz {quiz_id} not found")
        return to_quiz_out(quiz)


@app.post("/quizzes/{quiz_id}/submit", response_model=SubmitResult)
def submit_quiz(quiz_id: int, req: SubmitRequest):
    """Grade answers, save each attempt, and return the score with explanations."""
    with SessionLocal() as session:
        quiz = session.get(Quiz, quiz_id)
        if quiz is None:
            raise HTTPException(404, f"Quiz {quiz_id} not found")
        if len(req.answers) != len(quiz.questions):
            raise HTTPException(
                400, f"Expected {len(quiz.questions)} answers, got {len(req.answers)}"
            )

        results = []
        for q, chosen in zip(quiz.questions, req.answers):
            is_correct = chosen == q.correct_index  # plain code grading, no AI needed
            session.add(Attempt(question_id=q.id, chosen_index=chosen, is_correct=is_correct))
            results.append(
                QuestionResult(
                    question_id=q.id,
                    question=q.question,
                    options=q.options,
                    chosen_index=chosen,
                    correct_index=q.correct_index,
                    is_correct=is_correct,
                    explanation=q.explanation,
                    topic=q.topic,
                )
            )
        session.commit()

    score = sum(r.is_correct for r in results)
    return SubmitResult(quiz_id=quiz_id, score=score, total=len(results), results=results)


# ---------- Progress ----------

@app.get("/progress", response_model=list[TopicStat])
def progress():
    """Accuracy per topic across all attempts, weakest first."""
    sql = text("""
        SELECT q.topic,
               COUNT(*) AS answered,
               SUM(CASE WHEN a.is_correct THEN 1 ELSE 0 END) AS correct
        FROM attempts a
        JOIN questions q ON q.id = a.question_id
        GROUP BY q.topic
    """)
    with SessionLocal() as session:
        rows = session.execute(sql).all()

    stats = [
        TopicStat(
            topic=r.topic,
            answered=r.answered,
            correct=r.correct,
            accuracy=round(r.correct / r.answered, 2),
        )
        for r in rows
    ]
    return sorted(stats, key=lambda s: (s.accuracy, -s.answered))  # weakest first