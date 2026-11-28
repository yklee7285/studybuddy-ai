# Pydantic models: the shape of data going in and out of the API
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # allows building from a DB object

    id: int
    filename: str
    num_chunks: int
    uploaded_at: datetime


class PathRequest(BaseModel):
    path: str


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