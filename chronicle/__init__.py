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
    DEFAULT_IMPORTANCE,
    DEFAULT_ROLE,
    Chunk,
    ChunkInput,
    ChunkState,
    ChunkType,
    Role,
    estimate_tokens,
    infer_importance,
    infer_role,
)
from .query import ContextQuery
from .render import RenderedLayer, render_layers
from .store import ContextStore
from .tools import anthropic_tools, openai_tools, run_tool
from .ulid import generate_ulid

__version__ = "0.3.0"

__all__ = [
    "Chunk",
    "ChunkInput",
    "ChunkState",
    "ChunkType",
    "ContextQuery",
    "ContextStore",
    "DEFAULT_IMPORTANCE",
    "DEFAULT_ROLE",
    "RenderedLayer",
    "Role",
    "anthropic_tools",
    "estimate_tokens",
    "generate_ulid",
    "infer_importance",
    "infer_role",
    "openai_tools",
    "render_layers",
    "run_tool",
    "__version__",
]
