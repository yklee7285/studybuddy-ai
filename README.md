# 📚 StudyBuddy AI

A study assistant that turns your lecture notes into a **chat tutor** and a **quiz generator**.
Upload PDF, Word or PowerPoint notes; ask questions and get answers **only from your notes, with page
citations**; take auto-generated quizzes and see your weakest topics.

![Chat with citations](docs/screenshots/chat.png)

## Features

- **RAG chat:** answers grounded in your notes with `[file, page]` citations; says
  "I couldn't find that in your notes" instead of guessing
- **Quiz generator:** multiple-choice questions created with structured LLM output and validated
  before saving; answers are hidden until you submit
- **Progress tracking:** accuracy per topic, weakest topic first, one-click practice quiz
- **Notes management:** upload several files at once, organise by subject, delete with everything
  linked to a document (chunks, quizzes, answers)
- **Swappable LLM provider:** Gemini (free tier) or OpenAI, chosen in `.env`

## Tech stack

| Area | Technology |
|---|---|
| Backend / REST API | Python, FastAPI, Pydantic |
| LLM / RAG | LangChain, Google Gemini API (or OpenAI API), embeddings |
| Vector database | PostgreSQL + pgvector (Docker), SQLAlchemy |
| Frontend | Streamlit, Altair |
| Version control | Git, GitHub |

## Architecture

![Architecture](docs/architecture.png)

The Streamlit UI never touches the database or the LLM; it only calls the REST API. Notes are
split into ~1,000-character chunks, embedded, and stored in pgvector. A question is embedded, the
4 most similar chunks are retrieved, and the LLM answers from those chunks only.

## Evaluation

Tested on a 58-page decision tree lecture.

| Metric | Result |
|---|---|
| Retrieval hit rate @4 (15 reworded questions) | 15/15 (100%) |
| Mean reciprocal rank | 0.97 |
| Average search time | 0.52 s |
| Quiz questions correct (manually checked) | 10/10 |
| Quiz questions clear | 9/10 |

The one non-rank-1 hit came from two slides sharing the same example table. The lecture PDF also
contains 11 duplicate animation pages, so for repeated slides the top 4 results can all be copies of
one slide; de-duplicating chunks at indexing is a planned improvement. One quiz question was
ambiguous because the notes list several valid answers.

Run it yourself: `python -m eval.eval_retrieval` and `python eval/quiz_review.py <document_ids>`.

## Getting started

**Requirements:** Python 3.11+, Docker Desktop, a free
[Gemini API key](https://aistudio.google.com) (or an OpenAI key).

```bash
# 1. Database (PostgreSQL + pgvector)
docker run -d --name studybuddy-db -e POSTGRES_PASSWORD=study -e POSTGRES_DB=studybuddy -p 5432:5432 pgvector/pgvector:pg16

# 2. Python environment
python -m venv .venv
.venv\Scripts\activate            # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 3. Settings: copy .env.example to .env and add your key and model IDs

# 4. Run (two terminals)
uvicorn api.main:app --reload     # API + Swagger docs at http://localhost:8000/docs
streamlit run ui/app.py           # App at http://localhost:8501
```

## API

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/documents` | Upload and index a file (with subject) |
| POST | `/documents/from-path` | Index a file already on disk |
| GET | `/documents` | List documents |
| PATCH | `/documents/{id}` | Change a document's subject |
| DELETE | `/documents/{id}` | Delete a document and everything linked to it |
| POST | `/chat` | Ask a question about your notes |
| POST | `/quizzes` | Generate a quiz |
| GET | `/quizzes/{id}` | Get a quiz (answers hidden) |
| POST | `/quizzes/{id}/submit` | Submit answers and get the score |
| GET | `/progress` | Accuracy per topic |
| GET | `/health` | Service status |

## Project structure

```text
api/          FastAPI app: main.py, rag.py, quiz.py, db.py, schemas.py
ui/           Streamlit app
eval/         Retrieval test set and evaluation scripts
docs/         Architecture diagram and screenshots
.streamlit/   UI theme
```

## Design decisions

- **Grounded answers:** the prompt allows only retrieved context and requires citations.
- **Structured output + validation:** quiz JSON follows a Pydantic schema and is re-checked before saving.
- **Honest error codes:** AI failures return 429 / 502 / 504 with readable messages instead of a bare 500.
- **Atomic deletes:** a document's chunks and database rows are deleted in one transaction.
- **One vector collection per provider:** embeddings from different models can't be mixed.

## Future improvements

- De-duplicate identical chunks at indexing
- Quiz history page with past scores and retakes
- Rename, merge and remove subjects
- Broader, reusable quiz topics for more meaningful progress stats
- Power Automate "Notes Inbox" flow (API endpoint already built)
- Chat memory for follow-up questions, and streaming answers

## Author

yklee7285