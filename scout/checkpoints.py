"""Where runs are saved: a SQLite file, so a paused run survives a restart of the program."""

import logging
import os
import sqlite3
import tempfile
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

logger = logging.getLogger("scout.graph")
# Anchored at the project, not the working directory, so --resume finds it from anywhere.
DEFAULT_DB = Path(__file__).resolve().parents[1] / ".scout" / "checkpoints.db"


def db_path() -> Path:
    """SCOUT_DB, or the default file in the project."""
    return Path(os.getenv("SCOUT_DB") or DEFAULT_DB)


def _open(path: Path) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)  # SQLite makes the file, not the folder
    # Streamlit reruns on other threads and shares this connection; SqliteSaver locks around it.
    saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False))
    saver.setup()  # create the tables now, so a folder that cannot be written fails here
    return saver


def sqlite_checkpointer(path: Path | None = None) -> SqliteSaver:
    """A checkpointer on disk. A host with a read-only project folder gets a temporary one."""
    path = path or db_path()
    try:
        return _open(path)
    except (OSError, sqlite3.Error) as error:
        if os.getenv("SCOUT_DB") or path != DEFAULT_DB:
            raise  # a path someone chose must not be swapped for another
        spare = Path(tempfile.gettempdir()) / "scout" / "checkpoints.db"
        logger.warning("Cannot write %s (%s); saving runs in %s", path, type(error).__name__, spare)
        return _open(spare)
