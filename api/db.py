# Database connection and setup
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()  # reads .env into environment variables

DATABASE_URL = os.environ["DATABASE_URL"]

# One shared engine for the whole app; pool_pre_ping reconnects if the DB restarted
engine = create_engine(DATABASE_URL, pool_pre_ping=True)


def init_db():
    """Enable the pgvector extension (safe to run every startup)."""
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))


def get_pgvector_version():
    """Return the installed pgvector version, or None if missing."""
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        ).scalar()