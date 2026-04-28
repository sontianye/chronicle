"""Test helpers shared across the suite."""

import tempfile
from pathlib import Path

from chronicle import ContextStore


def make_store(session_id: str = "test_session") -> ContextStore:
    tmp = Path(tempfile.mkdtemp())
    return ContextStore.open(tmp / "session.db", session_id=session_id)
