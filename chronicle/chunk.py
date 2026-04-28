"""Chunk: the atomic unit of agent context.

A chunk is a single, typed, identified piece of context. Chunks are
append-only — they change state but are never destructively overwritten.

This module defines the data model only. Persistence is in store.py.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ChunkType(str, Enum):
    """The kind of content a chunk holds.

    The set is open — adding new types is non-breaking. Renderers and
    transforms key off these values.
    """

    SYSTEM_DIRECTIVE = "system_directive"
    TOOL_SCHEMA = "tool_schema"
    USER_MESSAGE = "user_message"
    ASSISTANT_MESSAGE = "assistant_message"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    MEMORY_RECALL = "memory_recall"
    SKILL_DEFINITION = "skill_definition"
    CONSTRAINT = "constraint"
    TODO_STATE = "todo_state"
    SUBAGENT_REPORT = "subagent_report"
    COMPACTION_SUMMARY = "compaction_summary"
    FOLD_MARKER = "fold_marker"
    FINDING = "finding"  # Subagent-produced structured finding


class Role(str, Enum):
    """The conversational role this chunk plays when rendered.

    Distinct from ChunkType: a CONSTRAINT may render with role=system,
    a SUBAGENT_REPORT may render with role=user or assistant depending on
    the adapter.
    """

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ChunkState(str, Enum):
    """Lifecycle state of a chunk.

    All transitions are reversible via `restore`.
    """

    LIVE = "live"
    ARCHIVED = "archived"  # Compacted out; queryable but not rendered
    FOLDED = "folded"  # Replaced by a fold marker in render
    SUPERSEDED = "superseded"  # A newer chunk has taken its place


@dataclass
class Chunk:
    """A single context chunk.

    Construct via `ContextStore.append()` rather than directly — the store
    assigns IDs, turn numbers, and audit metadata.
    """

    id: str
    session_id: str
    turn: int
    type: ChunkType
    role: Role
    payload: dict[str, Any]
    tokens: int

    parent_id: str | None = None
    thread_id: str | None = None
    created_at: int = field(default_factory=lambda: int(time.time() * 1000))
    importance: float = 0.5
    state: ChunkState = ChunkState.LIVE
    archived_by: str | None = None
    superseded_by: str | None = None
    render_cache_key: str | None = None
    source: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict form for JSON serialisation and audit log."""
        d = asdict(self)
        d["type"] = self.type.value
        d["role"] = self.role.value
        d["state"] = self.state.value
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Chunk:
        """Build a Chunk from a SQLite row dict."""
        return cls(
            id=row["id"],
            session_id=row["session_id"],
            turn=row["turn"],
            type=ChunkType(row["type"]),
            role=Role(row["role"]),
            parent_id=row["parent_id"],
            thread_id=row["thread_id"],
            payload=json.loads(row["payload_json"]),
            tokens=row["tokens"],
            created_at=row["created_at"],
            importance=row["importance"],
            state=ChunkState(row["state"]),
            archived_by=row["archived_by"],
            superseded_by=row["superseded_by"],
            render_cache_key=row["render_cache_key"],
            source=row["source"] or "",
            metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else {},
        )


@dataclass
class ChunkInput:
    """Caller-facing struct for creating a new chunk.

    All fields except `type` and `payload` are optional; the store fills
    in defaults (id, turn, created_at, etc.).
    """

    type: ChunkType
    payload: dict[str, Any]
    role: Role | None = None  # Inferred from type if omitted
    parent_id: str | None = None
    thread_id: str | None = None
    tokens: int | None = None  # Estimated if omitted
    importance: float | None = None
    source: str = ""
    metadata: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Conventions: which Role each ChunkType defaults to.
# ---------------------------------------------------------------------------

DEFAULT_ROLE: dict[ChunkType, Role] = {
    ChunkType.SYSTEM_DIRECTIVE: Role.SYSTEM,
    ChunkType.TOOL_SCHEMA: Role.SYSTEM,
    ChunkType.USER_MESSAGE: Role.USER,
    ChunkType.ASSISTANT_MESSAGE: Role.ASSISTANT,
    ChunkType.TOOL_CALL: Role.ASSISTANT,
    ChunkType.TOOL_RESULT: Role.TOOL,
    ChunkType.MEMORY_RECALL: Role.SYSTEM,
    ChunkType.SKILL_DEFINITION: Role.SYSTEM,
    ChunkType.CONSTRAINT: Role.SYSTEM,
    ChunkType.TODO_STATE: Role.SYSTEM,
    ChunkType.SUBAGENT_REPORT: Role.USER,
    ChunkType.COMPACTION_SUMMARY: Role.SYSTEM,
    ChunkType.FOLD_MARKER: Role.SYSTEM,
    ChunkType.FINDING: Role.SYSTEM,
}


def infer_role(chunk_type: ChunkType, override: Role | None = None) -> Role:
    """Pick a sensible role for a chunk type unless overridden."""
    if override is not None:
        return override
    return DEFAULT_ROLE.get(chunk_type, Role.USER)


# ---------------------------------------------------------------------------
# Conventions: default importance score per ChunkType.
#
# Scale: 0.0 = expendable, 0.5 = neutral, 1.0 = pinned (never shed).
# These are starting baselines; callers can override with store.pin() /
# store.set_importance().
# ---------------------------------------------------------------------------

DEFAULT_IMPORTANCE: dict[ChunkType, float] = {
    ChunkType.SYSTEM_DIRECTIVE: 1.0,  # pinned: core persona / instructions
    ChunkType.TOOL_SCHEMA: 0.9,  # near-pinned: required for tool calls
    ChunkType.CONSTRAINT: 0.9,  # hard rules shouldn't be shed
    ChunkType.SKILL_DEFINITION: 0.8,  # task-specific but important
    ChunkType.MEMORY_RECALL: 0.7,  # recalled facts — valuable
    ChunkType.FINDING: 0.7,  # agent-produced findings
    ChunkType.TODO_STATE: 0.6,  # current task state
    ChunkType.SUBAGENT_REPORT: 0.5,  # delegation results — neutral
    ChunkType.COMPACTION_SUMMARY: 0.5,  # already compressed
    ChunkType.FOLD_MARKER: 0.5,  # compressed range marker
    ChunkType.USER_MESSAGE: 0.5,  # conversational — neutral
    ChunkType.ASSISTANT_MESSAGE: 0.4,  # responses can be shed before inputs
    ChunkType.TOOL_CALL: 0.4,
    ChunkType.TOOL_RESULT: 0.3,  # results are context, lowest priority
}


def infer_importance(chunk_type: ChunkType, override: float | None = None) -> float:
    """Return a default importance score for a chunk type, unless overridden."""
    if override is not None:
        return override
    return DEFAULT_IMPORTANCE.get(chunk_type, 0.5)


def estimate_tokens(payload: dict[str, Any]) -> int:
    """Cheap token estimate based on serialised JSON length.

    Replaceable: pass `tokens=` explicitly when you have a real tokenizer.
    The 4-chars-per-token heuristic is good enough for capacity planning.
    """
    text = json.dumps(payload, ensure_ascii=False)
    return max(1, len(text) // 4)


__all__ = [
    "Chunk",
    "ChunkInput",
    "ChunkType",
    "ChunkState",
    "Role",
    "DEFAULT_ROLE",
    "DEFAULT_IMPORTANCE",
    "infer_role",
    "infer_importance",
    "estimate_tokens",
]
