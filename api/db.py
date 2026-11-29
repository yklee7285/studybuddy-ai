# Database connection, tables and setup
import os
from datetime import datetime

from dotenv import load_dotenv
from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, String, Text, create_engine, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker,
)

load_dotenv()

DATABASE_URL = os.environ["DATABASE_URL"]

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)  # call SessionLocal() to talk to the DB


class Base(DeclarativeBase):
    """Parent class for all table models."""


class Document(Base):
    """One uploaded file."""
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(100), default="General", server_default="General")
    num_chunks: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Deleting a document deletes its quizzes (and, through them, questions and attempts)
    quizzes: Mapped[list["Quiz"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class Quiz(Base):
    """One generated quiz."""
    __tablename__ = "quizzes"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    document: Mapped["Document"] = relationship(back_populates="quizzes")
    questions: Mapped[list["Question"]] = relationship(
        back_populates="quiz", order_by="Question.id", cascade="all, delete-orphan"
    )


class Question(Base):
    """One multiple-choice question belonging to a quiz."""
    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(primary_key=True)
    quiz_id: Mapped[int] = mapped_column(ForeignKey("quizzes.id"))
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[list[str]] = mapped_column(JSONB)  # the 4 answer options
    correct_index: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(String(255))

    quiz: Mapped["Quiz"] = relationship(back_populates="questions")
    attempts: Mapped[list["Attempt"]] = relationship(cascade="all, delete-orphan")


class Attempt(Base):
    """One submitted answer to one question."""
    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id"))
    chosen_index: Mapped[int] = mapped_column(Integer)
    is_correct: Mapped[bool] = mapped_column(Boolean)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


def init_db():
    """Enable pgvector, create missing tables and add columns introduced later."""
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        # create_all() never changes existing tables, so new columns are added here
        conn.execute(text(
            "ALTER TABLE documents "
            "ADD COLUMN IF NOT EXISTS subject VARCHAR(100) NOT NULL DEFAULT 'General'"
        ))


def get_pgvector_version():
    """Return the installed pgvector version, or None if missing."""
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        ).scalar()