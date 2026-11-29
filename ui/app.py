# StudyBuddy AI - Streamlit frontend that talks to the FastAPI backend
import os

import altair as alt
import pandas as pd
import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
LETTERS = "ABCD"
MIN_ANSWERS = 3  # a topic needs this many answers before it is ranked
EXAMPLE_QUESTIONS = [
    "Summarise the main ideas of these notes",
    "Explain the key terms with simple examples",
    "What are the most important points to remember for an exam?",
]

st.set_page_config(page_title="StudyBuddy AI", page_icon="📚")


# ---------- API helpers ----------

def request_api(method: str, path: str, timeout: int = 120, **kwargs):
    """Call the backend. Returns (data, None) on success or (None, error message) on failure."""
    try:
        response = requests.request(method, f"{API_URL}{path}", timeout=timeout, **kwargs)
    except requests.ConnectionError:
        return None, "Can't reach the API. Is uvicorn running on port 8000?"
    except requests.Timeout:
        return None, "The request took too long. Please try again."

    if response.ok:
        return response.json(), None

    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    if isinstance(detail, list):  # validation errors (422) arrive as a list
        detail = "; ".join(item.get("msg", str(item)) for item in detail)
    return None, f"{detail} (HTTP {response.status_code})"


def api(method: str, path: str, timeout: int = 120, **kwargs):
    """Call the backend and show any error on the page. Returns the data or None."""
    data, error = request_api(method, path, timeout=timeout, **kwargs)
    if error:
        st.error(error)
    return data


@st.cache_data(ttl=30, show_spinner=False)
def fetch_documents() -> list[dict]:
    """Document list, cached for 30 seconds so reruns don't call the API every time."""
    response = requests.get(f"{API_URL}/documents", timeout=10)
    response.raise_for_status()
    return response.json()


def load_documents() -> list[dict]:
    """Cached document list; returns [] with an error message if the API can't be reached."""
    try:
        return fetch_documents()
    except requests.RequestException:
        st.error("Can't load documents. Is uvicorn running on port 8000?")
        return []


@st.cache_data(ttl=15, show_spinner=False)
def api_is_up() -> bool:
    """Health check for the sidebar, cached for 15 seconds."""
    try:
        return requests.get(f"{API_URL}/health", timeout=3).json().get("status") == "ok"
    except (requests.RequestException, ValueError):
        return False


def subjects_of(docs: list[dict]) -> list[str]:
    return sorted({d["subject"] for d in docs})


def doc_name(document_id: int) -> str:
    """Filename for a document id, from the cached list."""
    for d in load_documents():
        if d["id"] == document_id:
            return d["filename"]
    return f"Document #{document_id}"


def format_date(iso_text: str) -> str:
    return pd.to_datetime(iso_text).strftime("%d %b %Y, %H:%M")


def pick_document(key: str, allow_all: bool = False):
    """Dropdown of documents grouped by subject. Returns an id, or None for 'All documents'."""
    docs = load_documents()
    if not docs:
        st.info("Add some notes first on the My notes page.")
        st.stop()

    docs = sorted(docs, key=lambda d: (d["subject"].lower(), d["filename"].lower()))
    options = {f"{d['subject']} · {d['filename']} (#{d['id']})": d["id"] for d in docs}
    if allow_all:
        options = {"All documents": None, **options}
    label = st.selectbox("Document", list(options), key=key)
    return options[label]


def go_to(name: str):
    st.switch_page(PAGES[name])


# ---------- Shared pieces ----------

def show_sources(sources):
    """Collapsible list of the note chunks an answer came from."""
    if not sources:
        return
    with st.expander(f"Sources ({len(sources)})"):
        for s in sources:
            page = f", p.{s['page']}" if s["page"] else ""
            st.markdown(f"**{s['filename']}{page}**")
            st.caption(s["text"])


def clear_quiz_state():
    st.session_state.quiz = None
    st.session_state.quiz_result = None
    st.session_state.quiz_topic = None
    if "quiz" in st.query_params:
        del st.query_params["quiz"]


def start_quiz(document_id: int, num_questions: int, topic: str | None, switch_to: str | None = None):
    """Ask the API for a new quiz and store it in session state."""
    with st.spinner("Writing questions from your notes..."):
        quiz = api(
            "POST", "/quizzes", timeout=120,
            json={"document_id": document_id, "num_questions": num_questions, "topic": topic},
        )
    if quiz:
        st.session_state.quiz = quiz
        st.session_state.quiz_topic = topic
        st.session_state.quiz_result = None
        st.session_state.quiz_round += 1
        if switch_to:
            go_to(switch_to)
        st.rerun()


def reset_quiz():
    clear_quiz_state()
    st.rerun()


def retry_quiz():
    """Take the same quiz again with fresh, empty answers."""
    st.session_state.quiz_result = None
    st.session_state.quiz_round += 1  # new widget keys = cleared answers
    st.rerun()


def restore_quiz_from_url():
    """After a browser refresh, reload the quiz whose id is in the URL."""
    quiz_id = st.query_params.get("quiz")
    if st.session_state.quiz is None and quiz_id:
        quiz = api("GET", f"/quizzes/{quiz_id}", timeout=10)
        if quiz:
            st.session_state.quiz = quiz
        else:
            del st.query_params["quiz"]


# ---------- Managing notes ----------

def update_subject(doc: dict, subject: str | None):
    subject = (subject or "").strip()
    if not subject:
        st.warning("Choose or type a subject.")
        return
    if api("PATCH", f"/documents/{doc['id']}", timeout=10, json={"subject": subject}):
        fetch_documents.clear()
        st.session_state.notes_report = [("success", f"Moved {doc['filename']} to {subject}.")]
        st.rerun()


@st.dialog("Delete document?")
def confirm_delete(doc: dict):
    st.markdown(f"**{doc['filename']}** will be permanently removed, together with:")
    st.markdown(
        "- its text chunks (chat and quizzes stop using it)\n"
        "- every quiz made from it, including your answers and progress\n"
        "- the uploaded copy of the file"
    )
    st.warning("This can't be undone.")

    col1, col2 = st.columns(2)
    if col1.button("Cancel"):
        st.rerun()
    if col2.button("Delete", type="primary"):
        result, error = request_api("DELETE", f"/documents/{doc['id']}", timeout=30)
        if error:
            st.error(error)
            return
        fetch_documents.clear()
        quiz = st.session_state.quiz
        if quiz and quiz["document_id"] == doc["id"]:
            clear_quiz_state()  # the quiz being taken no longer exists
        st.session_state.notes_report = [(
            "success",
            f"Deleted {doc['filename']}: {result['chunks_deleted']} chunks and "
            f"{result['quizzes_deleted']} quiz(zes) removed.",
        )]
        st.rerun()


def upload_files(files, subject: str):
    """Upload and index files one by one, then reset the uploader and report results."""
    report = []
    progress = st.progress(0.0, text="Starting...")
    for i, f in enumerate(files):
        progress.progress(i / len(files), text=f"Indexing {f.name} ({i + 1}/{len(files)})...")
        doc, error = request_api(
            "POST", "/documents", timeout=300,
            files={"file": (f.name, f.getvalue(), f.type)},
            data={"subject": subject},
        )
        if doc:
            report.append(("success", f"Indexed {doc['filename']} into {doc['num_chunks']} chunks."))
        else:
            report.append(("error", f"{f.name}: {error}"))
    progress.progress(1.0, text="Done")

    fetch_documents.clear()                 # the cached list is now out of date
    st.session_state.uploader_round += 1    # new widget keys give an empty uploader
    st.session_state.notes_report = report
    st.rerun()


# ---------- Pages ----------

def page_home():
    st.title("📚 StudyBuddy AI")
    st.write(
        "Turn your lecture notes into a personal tutor and quiz master. "
        "Every answer comes from your own notes, with page citations."
    )

    docs = load_documents()
    stats = api("GET", "/progress", timeout=10) or []
    answered = sum(s["answered"] for s in stats)
    correct = sum(s["correct"] for s in stats)

    col1, col2, col3 = st.columns(3)
    col1.metric("Documents", len(docs))
    col2.metric("Questions answered", answered)
    col3.metric("Accuracy", f"{correct / answered:.0%}" if answered else "–")

    st.subheader("How it works")
    steps = [
        ("1. Add notes", "Upload PDF, Word or PowerPoint notes by subject.", "Notes"),
        ("2. Ask", "Chat with your notes and get cited answers.", "Chat"),
        ("3. Practise", "Take quizzes and find your weak topics.", "Quiz"),
    ]
    for col, (title, text, page) in zip(st.columns(3), steps):
        with col, st.container(border=True):
            st.markdown(f"**{title}**")
            st.caption(text)
            if st.button("Open", key=f"home_{page}"):
                go_to(page)

    if not docs:
        st.info("Start by adding your first notes.")


def page_notes():
    st.header("My notes")

    for kind, message in st.session_state.pop("notes_report", []):
        getattr(st, kind)(message)  # st.success(...) or st.error(...)

    docs = load_documents()
    subjects = subjects_of(docs)

    # ----- Add notes -----
    with st.container(border=True):
        st.subheader("Add notes")
        files = st.file_uploader(
            "PDF, Word or PowerPoint (you can choose several)",
            type=["pdf", "docx", "pptx"],
            accept_multiple_files=True,
            key=f"uploader_{st.session_state.uploader_round}",
        )
        subject = st.selectbox(
            "Subject",
            subjects,
            index=None,
            placeholder="Choose a subject or type a new one",
            accept_new_options=True,
            key=f"upload_subject_{st.session_state.uploader_round}",
        )

        if files:
            existing = {d["filename"] for d in docs}
            duplicates = [f.name for f in files if f.name in existing]
            allow_duplicates = False
            if duplicates:
                st.warning(
                    "Already uploaded: " + ", ".join(duplicates) + ". Uploading again stores "
                    "the same notes twice, which skews search results and quizzes."
                )
                allow_duplicates = st.checkbox("Upload them again anyway")

            to_upload = [f for f in files if allow_duplicates or f.name not in existing]
            if to_upload and st.button(f"Upload and index {len(to_upload)} file(s)", type="primary"):
                upload_files(to_upload, (subject or "").strip() or "General")

    # ----- Your notes -----
    st.subheader("Your notes")
    if not docs:
        st.info("No notes yet.")
        return

    chosen = st.pills("Filter by subject", subjects, key="subject_filter")
    shown = [d for d in docs if chosen is None or d["subject"] == chosen]

    for subj in subjects_of(shown):
        st.markdown(f"#### {subj}")
        for d in sorted((x for x in shown if x["subject"] == subj), key=lambda x: x["filename"].lower()):
            with st.container(border=True):
                info, edit, delete = st.columns([6, 2, 2], vertical_alignment="center")
                info.markdown(f"**{d['filename']}**")
                info.caption(f"{d['num_chunks']} chunks · added {format_date(d['uploaded_at'])}")

                with edit.popover("Move"):
                    new_subject = st.selectbox(
                        "Subject",
                        subjects,
                        index=subjects.index(d["subject"]),
                        accept_new_options=True,
                        key=f"subject_{d['id']}",
                    )
                    if st.button("Save", key=f"save_{d['id']}", type="primary"):
                        update_subject(d, new_subject)

                if delete.button("Delete", key=f"delete_{d['id']}", icon=":material/delete:"):
                    confirm_delete(d)


def page_chat():
    st.header("Chat with your notes")
    document_id = pick_document("chat_doc", allow_all=True)

    # A new document means a new conversation, so answers from different notes don't mix
    if document_id != st.session_state.chat_doc_last:
        if st.session_state.messages:
            st.toast("Switched document, so the chat was cleared.")
        st.session_state.messages = []
        st.session_state.chat_doc_last = document_id

    st.caption("Each question is answered on its own, so name the topic in follow-up questions.")

    pending = st.session_state.pop("pending_question", None)
    if not st.session_state.messages and not pending:
        st.markdown("**Try asking:**")
        for i, example in enumerate(EXAMPLE_QUESTIONS):
            if st.button(example, key=f"example_{i}"):
                st.session_state.pending_question = example
                st.rerun()
    elif st.session_state.messages and st.button("Clear chat"):
        st.session_state.messages = []
        st.rerun()

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            show_sources(message.get("sources"))

    question = st.chat_input("Ask a question about your notes") or pending
    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)

        with st.chat_message("assistant"):
            with st.spinner("Searching your notes..."):
                body = {"question": question}
                if document_id is not None:
                    body["document_id"] = document_id
                result = api("POST", "/chat", timeout=90, json=body)
            if result:
                st.markdown(result["answer"])
                show_sources(result["sources"])
                st.session_state.messages.append(
                    {"role": "assistant", "content": result["answer"], "sources": result["sources"]}
                )


def quiz_caption(quiz) -> str:
    topic = st.session_state.quiz_topic
    parts = [f"Quiz #{quiz['quiz_id']}", doc_name(quiz["document_id"])]
    if topic:
        parts.append(f"topic: {topic}")
    parts.append(f"{len(quiz['questions'])} questions")
    return " · ".join(parts)


def show_quiz_form(quiz):
    st.caption(quiz_caption(quiz))

    with st.form("quiz_form"):
        answers = []
        for number, q in enumerate(quiz["questions"], start=1):
            choice = st.pills(
                f"**{number}. {q['question']}**",
                options=list(range(len(q["options"]))),
                format_func=lambda i, opts=q["options"]: f"{LETTERS[i]}. {opts[i]}",
                selection_mode="single",
                key=f"answer_{quiz['quiz_id']}_{st.session_state.quiz_round}_{q['id']}",
            )
            answers.append(choice)
        submitted = st.form_submit_button("Submit answers", type="primary")

    if submitted:
        if None in answers:
            st.warning("Answer every question before submitting.")
        else:
            with st.spinner("Marking..."):
                result = api(
                    "POST", f"/quizzes/{quiz['quiz_id']}/submit", timeout=30,
                    json={"answers": answers},
                )
            if result:
                st.session_state.quiz_result = result
                st.rerun()

    if st.button("Cancel quiz"):
        reset_quiz()


def show_quiz_results(quiz, result):
    score, total = result["score"], result["total"]
    st.caption(quiz_caption(quiz))
    st.subheader(f"Score: {score}/{total}")
    st.progress(score / total)

    for number, r in enumerate(result["results"], start=1):
        mark = "✅" if r["is_correct"] else "❌"
        chosen, correct = r["chosen_index"], r["correct_index"]
        with st.expander(f"{mark} {number}. {r['question']}", expanded=not r["is_correct"]):
            st.markdown(f"**Your answer:** {LETTERS[chosen]}. {r['options'][chosen]}")
            if not r["is_correct"]:
                st.markdown(f"**Correct answer:** {LETTERS[correct]}. {r['options'][correct]}")
            st.info(r["explanation"])
            st.caption(f"Topic: {r['topic']}")

    col1, col2 = st.columns(2)
    if col1.button("Retry this quiz"):
        retry_quiz()
    if col2.button("New quiz", type="primary"):
        reset_quiz()


def page_quiz():
    st.header("Quiz")
    restore_quiz_from_url()

    quiz, result = st.session_state.quiz, st.session_state.quiz_result
    if quiz is None:
        document_id = pick_document("quiz_doc")
        num_questions = st.slider("Number of questions", 3, 10, 5)
        topic = st.text_input("Topic (optional)", placeholder="e.g. decision trees")
        if st.button("Generate quiz", type="primary"):
            start_quiz(document_id, num_questions, topic.strip() or None)
        return

    st.query_params["quiz"] = str(quiz["quiz_id"])  # lets a browser refresh reload this quiz
    if result is None:
        show_quiz_form(quiz)
    else:
        show_quiz_results(quiz, result)


def page_progress():
    st.header("Progress")
    stats = api("GET", "/progress", timeout=10)
    if not stats:
        st.info("Take a quiz to see your progress.")
        return

    answered = sum(s["answered"] for s in stats)
    correct = sum(s["correct"] for s in stats)
    ranked = [s for s in stats if s["answered"] >= MIN_ANSWERS]  # API order: weakest first
    weakest = ranked[0] if ranked else None

    col1, col2, col3 = st.columns(3)
    col1.metric("Questions answered", answered)
    col2.metric("Overall accuracy", f"{correct / answered:.0%}")
    col3.metric("Weakest topic", weakest["topic"] if weakest else "Not enough data")

    df = pd.DataFrame(stats)
    df["status"] = [
        "Ranked" if n >= MIN_ANSWERS else f"Needs {MIN_ANSWERS - n} more" for n in df["answered"]
    ]

    chart = alt.Chart(df).mark_bar().encode(
        x=alt.X("accuracy:Q", title="Accuracy", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format="%")),
        y=alt.Y("topic:N", title=None, sort="x"),  # weakest at the top
        color=alt.Color("status:N", legend=alt.Legend(title=None, orient="bottom")),
        tooltip=[
            alt.Tooltip("topic:N", title="Topic"),
            alt.Tooltip("accuracy:Q", title="Accuracy", format=".0%"),
            alt.Tooltip("answered:Q", title="Answered"),
        ],
    )
    st.altair_chart(chart)

    st.dataframe(
        df.assign(accuracy=(df["accuracy"] * 100).round().astype(int).astype(str) + "%")
          .rename(columns={"topic": "Topic", "answered": "Answered", "correct": "Correct",
                           "accuracy": "Accuracy", "status": "Status"}),
        hide_index=True,
    )

    st.subheader("Practise your weakest topic")
    if not weakest:
        st.info(f"Answer at least {MIN_ANSWERS} questions on a topic before it's ranked.")
        return

    st.caption("Choose the document this topic comes from; the quiz searches it for the topic.")
    document_id = pick_document("progress_doc")
    if st.button(f"Quiz me on \"{weakest['topic']}\"", type="primary"):
        start_quiz(document_id, 5, weakest["topic"], switch_to="Quiz")


# ---------- App layout ----------

# Values that must survive reruns
defaults = {
    "messages": [], "quiz": None, "quiz_result": None, "quiz_topic": None,
    "quiz_round": 0, "uploader_round": 0, "chat_doc_last": "unset",
}
for key, value in defaults.items():
    st.session_state.setdefault(key, value)

PAGES = {
    "Home": st.Page(page_home, title="Home", icon=":material/home:", default=True),
    "Notes": st.Page(page_notes, title="My notes", icon=":material/folder:", url_path="notes"),
    "Chat": st.Page(page_chat, title="Chat", icon=":material/chat:", url_path="chat"),
    "Quiz": st.Page(page_quiz, title="Quiz", icon=":material/quiz:", url_path="quiz"),
    "Progress": st.Page(page_progress, title="Progress", icon=":material/insights:", url_path="progress"),
}

navigation = st.navigation(list(PAGES.values()))  # draws the sidebar menu

if api_is_up():
    st.sidebar.success("API connected")
else:
    st.sidebar.error("API offline")

navigation.run()