# Pydantic models: the shape of data going in and out of the API
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# ---------- Documents and chat ----------

class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # allows building from a DB object

    id: int
    filename: str
    subject: str
    num_chunks: int
    uploaded_at: datetime


class PathRequest(BaseModel):
    path: str
    subject: str = "General"


class DocumentUpdate(BaseModel):
    subject: str = Field(min_length=1, max_length=100)


class DeleteResult(BaseModel):
    document_id: int
    chunks_deleted: int
    quizzes_deleted: int


class ChatRequest(BaseModel):
    question: str
    document_id: int | None = None  # None = search all documents


class Source(BaseModel):
    filename: str
    page: int | None
    text: str


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source]


# ---------- Quizzes ----------

class QuizRequest(BaseModel):
    document_id: int
    num_questions: int = Field(default=5, ge=1, le=10)
    topic: str | None = None  # optional: focus the quiz on one topic


class QuestionOut(BaseModel):
    """A question as the student sees it: no correct answer included."""
    id: int
    question: str
    options: list[str]
    topic: str


class QuizOut(BaseModel):
    quiz_id: int
    document_id: int
    questions: list[QuestionOut]


class SubmitRequest(BaseModel):
    answers: list[int]  # chosen option index (0-3) for each question, in order


class QuestionResult(BaseModel):
    question_id: int
    question: str
    options: list[str]
    chosen_index: int
    correct_index: int
    is_correct: bool
    explanation: str
    topic: str


class SubmitResult(BaseModel):
    quiz_id: int
    score: int
    total: int
    results: list[QuestionResult]


class TopicStat(BaseModel):
    topic: str
    answered: int
    correct: int
    accuracy: float  # 0.0 to 1.0