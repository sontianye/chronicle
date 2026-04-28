"""Chronicle — SQLite for agent context.

A typed, queryable, append-only chunk store for agent working memory.

Quick start:

    from chronicle import ContextStore, ChunkType

    store = ContextStore.open("./session.db", session_id="s1")
    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})

    from chronicle.adapters.anthropic import to_anthropic_messages
    messages = to_anthropic_messages(store)
"""

from .chunk import (
    DEFAULT_ROLE,
    Chunk,
    ChunkInput,
    ChunkState,
    ChunkType,
    Role,
    estimate_tokens,
    infer_role,
)
from .query import ContextQuery
from .render import RenderedLayer, render_layers
from .store import ContextStore
from .ulid import generate_ulid

__version__ = "0.1.0"

__all__ = [
    "Chunk",
    "ChunkInput",
    "ChunkState",
    "ChunkType",
    "ContextQuery",
    "ContextStore",
    "DEFAULT_ROLE",
    "RenderedLayer",
    "Role",
    "estimate_tokens",
    "generate_ulid",
    "infer_role",
    "render_layers",
    "__version__",
]
