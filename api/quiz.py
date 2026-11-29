# Quiz engine: pick chunks, generate structured MCQs, validate them
import random

from langchain_core.documents import Document as LCDocument
from langchain_core.exceptions import OutputParserException
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field
from sqlalchemy import text

from api.db import engine
from api.rag import COLLECTION_NAME, format_context, llm, vector_store


# ---------- Schema the LLM must follow ----------

class GeneratedQuestion(BaseModel):
    question: str = Field(description="The question text")
    options: list[str] = Field(description="Exactly 4 answer options")
    correct_index: int = Field(description="Index 0-3 of the single correct option")
    explanation: str = Field(description="1-2 sentences explaining why the answer is correct")
    topic: str = Field(description="Short 2-4 word label for the concept being tested")


class GeneratedQuiz(BaseModel):
    questions: list[GeneratedQuestion]


QUIZ_SYSTEM_PROMPT = """You are an exam setter creating revision questions for a university student.
Write multiple-choice questions using ONLY the notes below.

Rules:
- Each question has exactly 4 options and exactly one correct answer.
- correct_index is the 0-based position of the correct option.
- Wrong options must be plausible, not silly.
- Test understanding of concepts, not page numbers, file names or trivia.
- The explanation says why the answer is correct, based on the notes.
- topic is a short 2-4 word label, e.g. "Decision trees" or "TCP handshake".
- Cover different parts of the notes; do not repeat questions.

Notes:
{context}"""

quiz_prompt = ChatPromptTemplate.from_messages(
    [("system", QUIZ_SYSTEM_PROMPT), ("human", "Write {num_questions} questions.")]
)
quiz_chain = quiz_prompt | llm.with_structured_output(GeneratedQuiz)


# ---------- Choosing which notes to quiz on ----------

def get_document_chunks(document_id: int) -> list[LCDocument]:
    """Read every stored chunk of one document straight from pgvector's table."""
    sql = text("""
        SELECT e.document, e.cmetadata
        FROM langchain_pg_embedding e
        JOIN langchain_pg_collection c ON c.uuid = e.collection_id
        WHERE c.name = :collection
          AND e.cmetadata ->> 'document_id' = :doc_id
    """)
    with engine.connect() as conn:
        rows = conn.execute(
            sql, {"collection": COLLECTION_NAME, "doc_id": str(document_id)}
        ).all()
    return [LCDocument(page_content=r.document, metadata=r.cmetadata) for r in rows]


def pick_chunks(document_id: int, topic: str | None, max_chunks: int = 8) -> list[LCDocument]:
    """Topic given: the most relevant chunks. No topic: a random spread of the document."""
    if topic:
        return vector_store.similarity_search(
            topic, k=max_chunks, filter={"document_id": {"$eq": document_id}}
        )
    chunks = get_document_chunks(document_id)
    return random.sample(chunks, min(max_chunks, len(chunks)))


# ---------- Validating what the LLM returned ----------

def clean_questions(quiz: GeneratedQuiz | None, limit: int) -> list[GeneratedQuestion]:
    """Keep only well-formed, non-duplicate questions."""
    if quiz is None:
        return []

    seen, good = set(), []
    for q in quiz.questions:
        options = [o.strip() for o in q.options if o and o.strip()]
        key = q.question.strip().lower()

        if len(options) != 4:                          # must be exactly 4 options
            continue
        if len({o.lower() for o in options}) != 4:     # options must be different
            continue
        if not 0 <= q.correct_index <= 3:              # index must point at an option
            continue
        if not key or key in seen:                     # no empty or repeated questions
            continue

        seen.add(key)
        q.options = options
        q.topic = q.topic.strip() or "General"
        good.append(q)

    return good[:limit]


def generate_questions(document_id: int, num_questions: int, topic: str | None = None):
    """Generate and validate questions; retry once if the LLM output is unusable."""
    chunks = pick_chunks(document_id, topic)
    if not chunks:
        raise ValueError("No indexed text found for this document.")

    inputs = {"context": format_context(chunks), "num_questions": num_questions}

    for _ in range(2):  # first try + one retry
        try:
            result = quiz_chain.invoke(inputs)
        except OutputParserException:
            result = None  # the LLM returned JSON that didn't match the schema
        questions = clean_questions(result, num_questions)
        if questions:
            return questions

    raise RuntimeError("The AI did not return any valid questions. Please try again.")