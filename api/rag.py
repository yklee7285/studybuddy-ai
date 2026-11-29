# RAG engine: load files, chunk, embed, store, retrieve and answer
import os
from pathlib import Path

from langchain_community.document_loaders import Docx2txtLoader, PyPDFLoader
from langchain_core.documents import Document as LCDocument
from langchain_core.prompts import ChatPromptTemplate
from langchain_postgres import PGVector
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pptx import Presentation

from api.db import DATABASE_URL

from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

SUPPORTED_TYPES = {".pdf", ".docx", ".pptx"}

# Choose the LLM provider from .env: "gemini" (free tier) or "openai"
PROVIDER = os.getenv("LLM_PROVIDER", "gemini")

if PROVIDER == "openai":
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings

    embeddings = OpenAIEmbeddings(model=os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small"))
    llm = ChatOpenAI(
        model=os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini"),
        temperature=0,
        timeout=60,
        max_retries=1,
    )
else:
    from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings

    embeddings = GoogleGenerativeAIEmbeddings(model=os.environ["GEMINI_EMBED_MODEL"])
    llm = ChatGoogleGenerativeAI(
        model=os.environ["GEMINI_CHAT_MODEL"],
        temperature=0,
        timeout=60,      # give up after 60 seconds instead of waiting forever
        max_retries=1,   # retry once, then show the real error
    )

# One collection per provider: vectors from different embedding models can't be mixed
COLLECTION_NAME = f"study_notes_{PROVIDER}"

vector_store = PGVector(
    embeddings=embeddings,
    collection_name=COLLECTION_NAME,
    connection=DATABASE_URL,
    use_jsonb=True,  # store metadata as JSONB so we can filter on it
)
splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)


# ---------- Indexing ----------

def load_pages(path: Path) -> list[LCDocument]:
    """Extract text from a file as a list of pages/slides with page numbers."""
    ext = path.suffix.lower()

    if ext == ".pdf":
        pages = PyPDFLoader(str(path)).load()
        for p in pages:
            p.metadata["page"] = p.metadata.get("page", 0) + 1  # 0-based -> 1-based
        return pages

    if ext == ".docx":
        docs = Docx2txtLoader(str(path)).load()  # Word has no fixed pages
        for d in docs:
            d.metadata["page"] = None
        return docs

    if ext == ".pptx":
        slides = []
        for number, slide in enumerate(Presentation(str(path)).slides, start=1):
            text = "\n".join(
                shape.text_frame.text for shape in slide.shapes if shape.has_text_frame
            )
            if text.strip():
                slides.append(LCDocument(page_content=text, metadata={"page": number}))
        return slides

    raise ValueError(f"Unsupported file type: {ext}")


def index_file(path: Path, document_id: int, filename: str) -> int:
    """Load, chunk, embed and store a file. Returns the number of chunks."""
    pages = load_pages(path)
    chunks = splitter.split_documents(pages)

    # Keep only the metadata we need, plus the document id for filtering
    for chunk in chunks:
        chunk.metadata = {
            "document_id": document_id,
            "filename": filename,
            "page": chunk.metadata.get("page"),
        }

    if chunks:
        vector_store.add_documents(chunks)  # embeds + inserts into pgvector
    return len(chunks)

def delete_document_chunks(session: Session, document_id: int) -> int:
    """Delete every stored chunk of one document, inside the caller's transaction."""
    result = session.execute(
        sql_text("DELETE FROM langchain_pg_embedding WHERE cmetadata ->> 'document_id' = :doc_id"),
        {"doc_id": str(document_id)},
    )
    return result.rowcount

# ---------- Answering ----------

SYSTEM_PROMPT = """You are StudyBuddy, a patient tutor helping a university student revise.
Answer ONLY using the context from the student's notes below.

Rules:
- After each fact, cite its source in the form [filename, p.N].
- If the context does not contain the answer, reply exactly:
  "I couldn't find that in your notes."
- Explain clearly and simply, using short paragraphs or bullet points.

Context:
{context}"""

prompt = ChatPromptTemplate.from_messages(
    [("system", SYSTEM_PROMPT), ("human", "{question}")]
)
chat_chain = prompt | llm  # LangChain "pipe": fill the prompt, then call the LLM


def to_text(content) -> str:
    """Return plain text from an LLM reply (some models return a list of content blocks)."""
    if isinstance(content, str):
        return content
    return "".join(
        part.get("text", "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )


def format_context(chunks: list[LCDocument]) -> str:
    """Join retrieved chunks into one block, each labelled with its source."""
    parts = []
    for c in chunks:
        label = c.metadata["filename"]
        if c.metadata.get("page"):
            label += f", p.{c.metadata['page']}"
        parts.append(f"[{label}]\n{c.page_content}")
    return "\n\n---\n\n".join(parts)


def answer_question(question: str, document_id: int | None = None, k: int = 4):
    """Retrieve the k most relevant chunks and ask the LLM to answer from them."""
    search_filter = {"document_id": {"$eq": document_id}} if document_id else None
    chunks = vector_store.similarity_search(question, k=k, filter=search_filter)

    if not chunks:
        return "I couldn't find that in your notes.", []

    reply = chat_chain.invoke({"context": format_context(chunks), "question": question})
    return to_text(reply.content), chunks