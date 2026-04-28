"""ContextStore: the SQLite-backed chunk database.

This module is the heart of Chronicle. It owns persistence, atomicity,
mutation rules, and pairing constraints.

Append-only philosophy: nothing is ever destructively deleted. State
transitions (archive, fold, supersede) are reversible. Every mutation
writes an audit-log entry.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .chunk import (
    Chunk,
    ChunkInput,
    ChunkState,
    ChunkType,
    Role,
    estimate_tokens,
    infer_importance,
    infer_role,
)
from .ulid import generate_ulid

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id              TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL,
    turn            INTEGER NOT NULL,
    type            TEXT NOT NULL,
    role            TEXT NOT NULL,
    parent_id       TEXT,
    thread_id       TEXT,
    payload_json    TEXT NOT NULL,
    tokens          INTEGER NOT NULL,
    created_at      INTEGER NOT NULL,
    importance      REAL NOT NULL DEFAULT 0.5,
    state           TEXT NOT NULL DEFAULT 'live',
    archived_by     TEXT,
    superseded_by   TEXT,
    render_cache_key TEXT,
    source          TEXT,
    metadata_json   TEXT
);

CREATE INDEX IF NOT EXISTS idx_session_turn       ON chunks(session_id, turn);
CREATE INDEX IF NOT EXISTS idx_session_state_type ON chunks(session_id, state, type);
CREATE INDEX IF NOT EXISTS idx_parent             ON chunks(parent_id);
CREATE INDEX IF NOT EXISTS idx_thread             ON chunks(thread_id);

-- FTS5 virtual table — stores chunk id + searchable text content.
-- We use a normal (non-contentless) FTS5 table so id is a real column
-- and can be used in JOINs after a MATCH query.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    id,
    text_content,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS audit_log (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   INTEGER NOT NULL,
    session_id  TEXT NOT NULL,
    action      TEXT NOT NULL,
    actor       TEXT,
    reason      TEXT,
    affected    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_log(session_id, seq);

CREATE TABLE IF NOT EXISTS turn_counter (
    session_id  TEXT PRIMARY KEY,
    next_turn   INTEGER NOT NULL DEFAULT 0
);
"""


class ContextStore:
    """A typed, queryable, append-only context database.

    Open one store per session directory. The default backing is a single
    SQLite file plus a JSONL append log for crash recovery.

    Usage:
        store = ContextStore.open("./session.db", session_id="my_session")
        store.append(type=ChunkType.USER_MESSAGE, payload={"text": "hi"})
        results = store.query.types(ChunkType.USER_MESSAGE).fetch()
    """

    def __init__(
        self,
        db_path: str | Path,
        session_id: str,
        events_path: str | Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.session_id = session_id
        self.events_path = (
            Path(events_path) if events_path else self.db_path.with_suffix(".events.jsonl")
        )
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- factory ----------------------------------------------------------

    @classmethod
    def open(
        cls,
        db_path: str | Path,
        session_id: str,
        events_path: str | Path | None = None,
    ) -> ContextStore:
        """Open or create a store at db_path bound to session_id."""
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        return cls(db_path, session_id, events_path)

    @classmethod
    def replay(
        cls,
        events_path: str | Path,
        db_path: str | Path,
        session_id: str,
    ) -> ContextStore:
        """Rebuild a SQLite store by replaying its append-log JSONL.

        Use this when SQLite is corrupted or missing but the JSONL events
        log survives. The events log is the source of truth — SQLite is
        a materialised cache.

        Replays append / archive / fold / supersede / restore in order.
        Truncated trailing lines (from a mid-write crash) are skipped.

        Returns the freshly populated store.
        """
        events_path = Path(events_path)
        db_path = Path(db_path)
        if db_path.exists():
            db_path.unlink()  # rebuild from scratch

        store = cls.open(db_path, session_id, events_path=events_path)
        if not events_path.exists():
            return store

        # Suppress mirror writes while replaying — events.jsonl is the source.
        original_append_event = store._append_event
        store._append_event = lambda _event: None  # type: ignore[method-assign,assignment]
        try:
            with open(events_path, encoding="utf-8") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        evt = json.loads(raw)
                    except json.JSONDecodeError:
                        # Truncated final line from a mid-write crash.
                        continue
                    store._apply_event(evt)
        finally:
            store._append_event = original_append_event  # type: ignore[method-assign]

        return store

    def _apply_event(self, evt: dict[str, Any]) -> None:
        """Replay a single event onto this store. See replay()."""
        action = evt.get("action")
        if action == "append":
            chunk_dict = evt["chunk"]
            chunk = Chunk.from_row(_chunk_dict_to_row(chunk_dict))
            with self._tx():
                self._insert(chunk)
                # Bump turn counter past replayed turn.
                self._bump_turn_to(chunk.turn + 1)
        elif action == "archive":
            with self._tx():
                self._update_state(
                    evt["ids"], ChunkState.ARCHIVED, archived_by=evt.get("by") or None
                )
        elif action == "fold":
            ids = evt["ids"]
            with self._tx():
                self._update_state(ids, ChunkState.FOLDED, archived_by=evt.get("marker_id"))
            # Marker chunk itself was emitted as a separate "append" event.
        elif action == "supersede":
            new_chunk_dict = evt["new"]
            if isinstance(new_chunk_dict, dict):
                chunk = Chunk.from_row(_chunk_dict_to_row(new_chunk_dict))
                with self._tx():
                    self._insert(chunk)
                    self._update_state([evt["old"]], ChunkState.SUPERSEDED, superseded_by=chunk.id)
                    self._bump_turn_to(chunk.turn + 1)
        elif action == "restore":
            with self._tx():
                self._update_state(evt["ids"], ChunkState.LIVE, clear_refs=True)
        # Unknown actions are ignored to keep replay forward-compatible.

    def _bump_turn_to(self, n: int) -> None:
        """Ensure turn_counter for this session is at least n."""
        cur = self._conn.execute(
            "SELECT next_turn FROM turn_counter WHERE session_id = ?",
            (self.session_id,),
        ).fetchone()
        if cur is None:
            self._conn.execute(
                "INSERT INTO turn_counter (session_id, next_turn) VALUES (?, ?)",
                (self.session_id, n),
            )
        elif cur["next_turn"] < n:
            self._conn.execute(
                "UPDATE turn_counter SET next_turn = ? WHERE session_id = ?",
                (n, self.session_id),
            )

    # -- queryside surface ----------------------------------------------

    @property
    def query(self):
        """Return a fluent query builder scoped to this session."""
        from .query import ContextQuery

        return ContextQuery(self)

    # -- writeside: append ------------------------------------------------

    def append(
        self,
        type: ChunkType,
        payload: dict[str, Any],
        *,
        role: Role | None = None,
        parent_id: str | None = None,
        thread_id: str | None = None,
        tokens: int | None = None,
        importance: float | None = None,
        source: str = "",
        metadata: dict[str, Any] | None = None,
        actor: str = "",
    ) -> Chunk:
        """Append a new chunk to this session.

        Returns the persisted Chunk with assigned ID and turn number.

        Pairing rule: if `type` is TOOL_RESULT, `parent_id` must reference
        an existing TOOL_CALL chunk in the same session.
        """
        chunk = self._build_chunk(
            type=type,
            payload=payload,
            role=role,
            parent_id=parent_id,
            thread_id=thread_id,
            tokens=tokens,
            importance=importance,
            source=source,
            metadata=metadata,
        )
        with self._tx():
            self._insert(chunk)
            self._audit("append", actor=actor, reason="", affected=[chunk.id])
            self._append_event(
                {"action": "append", "chunk": chunk.to_dict(), "ts": chunk.created_at}
            )

        return chunk

    def _build_chunk(
        self,
        *,
        type: ChunkType,
        payload: dict[str, Any],
        role: Role | None = None,
        parent_id: str | None = None,
        thread_id: str | None = None,
        tokens: int | None = None,
        importance: float | None = None,
        source: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Chunk:
        """Validate inputs + assemble a Chunk without persisting it.

        Used by `append` and `supersede` so both share the pairing rules
        without double-writing audit/event entries.
        """
        if type is ChunkType.TOOL_RESULT and not parent_id:
            raise ValueError("TOOL_RESULT must have parent_id pointing to a TOOL_CALL")
        if parent_id is not None:
            parent = self._get_chunk(parent_id)
            if parent is None:
                raise ValueError(f"parent_id {parent_id!r} does not exist")
            if parent.session_id != self.session_id:
                raise ValueError("cross-session parent reference is forbidden")

        return Chunk(
            id=generate_ulid(),
            session_id=self.session_id,
            turn=self._next_turn(),
            type=type,
            role=infer_role(type, role),
            payload=payload,
            tokens=tokens if tokens is not None else estimate_tokens(payload),
            parent_id=parent_id,
            thread_id=thread_id,
            importance=infer_importance(type, importance),
            source=source,
            metadata=metadata or {},
        )

    # -- writeside: state transitions ------------------------------------

    def archive(
        self,
        chunk_ids: list[str],
        *,
        by: str = "",
        reason: str = "",
        actor: str = "",
    ) -> None:
        """Mark chunks as archived. Cascades to TOOL_RESULT children of TOOL_CALLs.

        Used by compaction. Archived chunks are queryable but not rendered.
        """
        ids = self._expand_pairs(chunk_ids)
        with self._tx():
            self._update_state(ids, ChunkState.ARCHIVED, archived_by=by)
            self._audit("archive", actor=actor, reason=reason, affected=ids)
            self._append_event({"action": "archive", "ids": ids, "by": by, "ts": _now_ms()})

    def fold(
        self,
        chunk_ids: list[str],
        summary: str,
        *,
        reason: str,
        actor: str = "",
        active_tail_turns: int = 6,
    ) -> Chunk:
        """Fold a contiguous range into a FOLD_MARKER chunk.

        Returns the new FOLD_MARKER chunk. Cache-prefix safe: the marker
        is appended; the folded chunks are state=folded; renderers replace
        the range with the marker in place.

        Guard rails (per DESIGN.md):
        - Range must not touch the active tail (last `active_tail_turns`
          conversational turns). Folding the tail would invalidate the
          model's most recent context window.
        - Already-folded / archived / superseded chunks are silently
          skipped — folding is idempotent.

        See chronicle.chunk.ChunkType.FOLD_MARKER for the marker format.
        """
        if not chunk_ids:
            raise ValueError("fold requires at least one chunk_id")

        ids = self._expand_pairs(chunk_ids)
        rows = [c for c in self._many(ids) if c.state is ChunkState.LIVE]
        if not rows:
            raise ValueError("fold requires at least one LIVE chunk")
        rows.sort(key=lambda c: c.turn)

        # Active-tail guard: refuse to fold anything that overlaps the tail.
        convo_types = {
            ChunkType.USER_MESSAGE,
            ChunkType.ASSISTANT_MESSAGE,
            ChunkType.TOOL_CALL,
            ChunkType.TOOL_RESULT,
        }
        all_convo_turns = sorted(
            {
                c.turn
                for c in self.all_chunks()
                if c.type in convo_types and c.state is ChunkState.LIVE
            }
        )
        if len(all_convo_turns) >= active_tail_turns:
            tail_cutoff = all_convo_turns[-active_tail_turns]
            if any(c.turn >= tail_cutoff for c in rows):
                raise ValueError(
                    f"fold range overlaps the active tail "
                    f"(turns ≥ {tail_cutoff}); folding the tail would "
                    f"invalidate the most recent model context"
                )

        ids = [c.id for c in rows]  # narrow to actually-folded ids
        fold_id: str = generate_ulid()
        marker_payload: dict[str, Any] = {
            "fold_id": fold_id,
            "covers_chunks": ids,
            "covers_turns": [rows[0].turn, rows[-1].turn],
            "n_turns": len(rows),
            "tokens_reclaimed": sum(c.tokens for c in rows),
            "summary": summary,
            "reason": reason,
        }

        with self._tx():
            self._update_state(ids, ChunkState.FOLDED, archived_by=fold_id)
            marker = Chunk(
                id=generate_ulid(),
                session_id=self.session_id,
                turn=self._next_turn(),
                type=ChunkType.FOLD_MARKER,
                role=Role.SYSTEM,
                payload=marker_payload,
                tokens=estimate_tokens(marker_payload),
                source="fold",
                metadata={"fold_id": fold_id},
            )
            self._insert(marker)
            self._audit(
                "fold",
                actor=actor,
                reason=reason,
                affected=ids + [marker.id],
            )
            self._append_event(
                {
                    "action": "fold",
                    "ids": ids,
                    "marker_id": marker.id,
                    "reason": reason,
                    "ts": _now_ms(),
                }
            )
        return marker

    def supersede(
        self,
        old_id: str,
        new: ChunkInput,
        *,
        reason: str = "",
        actor: str = "",
    ) -> Chunk:
        """Replace `old_id` with a freshly appended chunk.

        Used for things like TODO_STATE updates: instead of mutating the
        old chunk, the new chunk supersedes it. The old chunk stays
        queryable in state=superseded.

        Atomic: insert + state-flip + audit + event are written as a
        single audit entry with action="supersede" — no double-counting.
        """
        old = self._get_chunk(old_id)
        if old is None:
            raise ValueError(f"old_id {old_id!r} does not exist")
        if old.session_id != self.session_id:
            raise ValueError("cross-session supersede is forbidden")

        new_chunk = self._build_chunk(
            type=new.type,
            payload=new.payload,
            role=new.role,
            parent_id=new.parent_id,
            thread_id=new.thread_id,
            tokens=new.tokens,
            importance=new.importance,
            source=new.source,
            metadata=new.metadata,
        )
        with self._tx():
            self._insert(new_chunk)
            self._update_state(
                [old_id],
                ChunkState.SUPERSEDED,
                superseded_by=new_chunk.id,
            )
            self._audit(
                "supersede",
                actor=actor,
                reason=reason,
                affected=[old_id, new_chunk.id],
            )
            self._append_event(
                {
                    "action": "supersede",
                    "old": old_id,
                    "new": new_chunk.to_dict(),
                    "reason": reason,
                    "ts": _now_ms(),
                }
            )
        return new_chunk

    def restore(
        self,
        chunk_ids: list[str],
        *,
        reason: str = "",
        actor: str = "",
    ) -> None:
        """Reverse archive / fold / supersede on the given chunks.

        Tool pairs cascade: restoring a TOOL_CALL also restores its
        TOOL_RESULT children, and vice versa. This is the inverse of
        archive's pair expansion.
        """
        ids = self._expand_pairs(chunk_ids)
        with self._tx():
            self._update_state(ids, ChunkState.LIVE, clear_refs=True)
            self._audit("restore", actor=actor, reason=reason, affected=ids)
            self._append_event({"action": "restore", "ids": ids, "ts": _now_ms()})

    # -- readside: helpers ------------------------------------------------

    def get(self, chunk_id: str) -> Chunk | None:
        """Return a chunk by ID, or None."""
        return self._get_chunk(chunk_id)

    def all_chunks(self) -> list[Chunk]:
        """Return all chunks in this session, ordered by turn."""
        rows = self._conn.execute(
            "SELECT * FROM chunks WHERE session_id = ? ORDER BY turn ASC",
            (self.session_id,),
        ).fetchall()
        return [Chunk.from_row(dict(r)) for r in rows]

    # -- agentic surface (delegate to chronicle.inspect) ------------------

    def inspect(self, *, stale_after_turns: int = 40) -> dict[str, Any]:
        """Snapshot of token use, duplicates, stale chunks. See inspect.inspect()."""
        from . import inspect as _inspect

        return _inspect.inspect(self, stale_after_turns=stale_after_turns)

    def view(self, chunk_id: str) -> dict[str, Any] | None:
        from . import inspect as _inspect

        return _inspect.view(self, chunk_id)

    def audit(self, chunk_id: str) -> dict[str, Any]:
        from . import inspect as _inspect

        return _inspect.audit(self, chunk_id)

    def dedup(
        self,
        *,
        dedup_key: str | None = None,
        chunk_type: ChunkType | None = None,
        types: list[ChunkType] | None = None,
        actor: str = "context_dedup",
    ) -> dict[str, Any]:
        from . import inspect as _inspect

        return _inspect.dedup(
            self,
            dedup_key=dedup_key,
            chunk_type=chunk_type,
            types=types,
            actor=actor,
        )

    def explain(self, chunk_id: str) -> dict[str, Any]:
        from . import inspect as _inspect

        return _inspect.explain(self, chunk_id)

    def search(
        self,
        query: str,
        *,
        types: list[ChunkType] | None = None,
        states: list[ChunkState] | None = None,
        limit: int = 20,
    ) -> list[Chunk]:
        """Full-text search over chunk payload text.

        Uses SQLite FTS5 (unicode61 tokeniser). Returns chunks ordered by
        relevance (BM25 rank, best first).

        Args:
            query: FTS5 match expression, e.g. ``"machine learning"`` or
                ``"machine OR learning"``.
            types: optional filter by ChunkType.
            states: optional filter by ChunkState (default: live only).
            limit: maximum number of results.

        Returns:
            list[Chunk] ordered by FTS5 BM25 relevance.
        """
        if not query or not query.strip():
            return []

        active_states = states or [ChunkState.LIVE]
        state_placeholders = ",".join("?" * len(active_states))
        state_vals = [s.value for s in active_states]

        # FTS5 contentless index — join back to chunks for full row data.
        # Note: contentless FTS5 only supports MATCH in WHERE; all other filters
        # must be on the joined chunks table, not on the FTS table itself.
        sql = f"""
            SELECT c.*
            FROM chunks_fts f
            JOIN chunks c ON c.id = f.id
            WHERE f.chunks_fts MATCH ?
              AND c.session_id = ?
              AND c.state IN ({state_placeholders})
        """
        params: list[Any] = [query, self.session_id, *state_vals]

        if types:
            type_placeholders = ",".join("?" * len(types))
            sql += f" AND c.type IN ({type_placeholders})"
            params.extend(t.value for t in types)

        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)

        rows = self._conn.execute(sql, params).fetchall()
        return [Chunk.from_row(dict(r)) for r in rows]

    def set_importance(
        self,
        chunk_ids: list[str],
        importance: float,
        *,
        reason: str = "",
        actor: str = "",
    ) -> int:
        """Update importance on a set of chunks. Returns count updated.

        importance must be in [0.0, 1.0].
        Use 1.0 to pin (never drop from render budget).
        Use 0.0 to mark as expendable.
        """
        if not (0.0 <= importance <= 1.0):
            raise ValueError(f"importance must be in [0.0, 1.0], got {importance}")
        if not chunk_ids:
            return 0
        placeholders = ",".join("?" * len(chunk_ids))
        with self._tx():
            self._conn.execute(
                f"UPDATE chunks SET importance = ? WHERE session_id = ? AND id IN ({placeholders})",
                (importance, self.session_id, *chunk_ids),
            )
            self._audit("set_importance", actor=actor, reason=reason, affected=chunk_ids)
        return len(chunk_ids)

    def pin(self, chunk_ids: list[str], *, reason: str = "", actor: str = "") -> int:
        """Set importance = 1.0 on the given chunks (never shed from budget)."""
        return self.set_importance(chunk_ids, 1.0, reason=reason, actor=actor)

    def metrics(self) -> dict[str, Any]:
        """Runtime metrics for this session.

        Returns a plain dict suitable for logging or the context_metrics agent tool:

            {
                "session_id": str,
                "total_chunks": int,
                "live_chunks": int,
                "total_tokens_live": int,
                "tokens_by_layer": {layer: int},
                "by_state": {state: int},
                "by_type": {type: int},
                "importance_p50": float,
                "importance_p90": float,
                "pinned_chunks": int,      # importance == 1.0
                "folded_groups": int,      # distinct fold markers
                "current_turn": int,
            }
        """
        from .render import LAYER_NAMES, _LAYER_BY_TYPE  # noqa: I001

        chunks = self.all_chunks()
        if not chunks:
            empty_layers = {name: 0 for name in LAYER_NAMES}
            return {
                "session_id": self.session_id,
                "total_chunks": 0,
                "live_chunks": 0,
                "total_tokens_live": 0,
                "tokens_by_layer": empty_layers,
                "by_state": {},
                "by_type": {},
                "importance_p50": 0.0,
                "importance_p90": 0.0,
                "pinned_chunks": 0,
                "folded_groups": 0,
                "current_turn": 0,
            }

        live = [c for c in chunks if c.state is ChunkState.LIVE]
        by_state: dict[str, int] = {}
        for c in chunks:
            by_state[c.state.value] = by_state.get(c.state.value, 0) + 1

        by_type: dict[str, int] = {}
        for c in live:
            by_type[c.type.value] = by_type.get(c.type.value, 0) + 1

        tokens_by_layer: dict[str, int] = {name: 0 for name in LAYER_NAMES}
        for c in live:
            layer = _LAYER_BY_TYPE.get(c.type, "history")
            tokens_by_layer[layer] = tokens_by_layer.get(layer, 0) + c.tokens

        importances = sorted(c.importance for c in live)
        n = len(importances)
        p50 = importances[n // 2] if n else 0.0
        p90 = importances[int(n * 0.9)] if n else 0.0

        folded_groups = sum(
            1 for c in chunks if c.type is ChunkType.FOLD_MARKER and c.state is ChunkState.LIVE
        )

        return {
            "session_id": self.session_id,
            "total_chunks": len(chunks),
            "live_chunks": len(live),
            "total_tokens_live": sum(c.tokens for c in live),
            "tokens_by_layer": tokens_by_layer,
            "by_state": by_state,
            "by_type": by_type,
            "importance_p50": round(p50, 3),
            "importance_p90": round(p90, 3),
            "pinned_chunks": sum(1 for c in live if c.importance >= 1.0),
            "folded_groups": folded_groups,
            "current_turn": max(c.turn for c in chunks),
        }

    def render_anthropic(
        self,
        *,
        max_tokens: int | None = None,
        active_tail_turns: int = 6,
    ) -> dict[str, Any]:
        """Convenience: produce an Anthropic Messages payload."""
        from .adapters.anthropic import to_anthropic_messages

        req = to_anthropic_messages(
            self, max_tokens=max_tokens, active_tail_turns=active_tail_turns
        )
        return req.as_dict()

    def render_openai(
        self,
        *,
        max_tokens: int | None = None,
        active_tail_turns: int = 6,
    ) -> dict[str, Any]:
        from .adapters.openai import to_openai_messages

        req = to_openai_messages(self, max_tokens=max_tokens, active_tail_turns=active_tail_turns)
        return req.as_dict()

    def audit_log(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent audit-log entries for this session."""
        rows = self._conn.execute(
            "SELECT * FROM audit_log WHERE session_id = ? ORDER BY seq DESC LIMIT ?",
            (self.session_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            entry = dict(r)
            entry["affected"] = json.loads(entry["affected"])
            out.append(entry)
        return out

    # -- internal: SQL plumbing ------------------------------------------

    def _insert(self, c: Chunk) -> None:
        self._conn.execute(
            """INSERT INTO chunks (
                id, session_id, turn, type, role, parent_id, thread_id,
                payload_json, tokens, created_at, importance, state,
                archived_by, superseded_by, render_cache_key, source,
                metadata_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                c.id,
                c.session_id,
                c.turn,
                c.type.value,
                c.role.value,
                c.parent_id,
                c.thread_id,
                json.dumps(c.payload, ensure_ascii=False),
                c.tokens,
                c.created_at,
                c.importance,
                c.state.value,
                c.archived_by,
                c.superseded_by,
                c.render_cache_key,
                c.source,
                json.dumps(c.metadata, ensure_ascii=False) if c.metadata else None,
            ),
        )
        # Mirror into FTS index.
        self._conn.execute(
            "INSERT INTO chunks_fts (id, text_content) VALUES (?,?)",
            (c.id, _fts_text(c.payload)),
        )

    def _update_state(
        self,
        ids: list[str],
        state: ChunkState,
        *,
        archived_by: str | None = None,
        superseded_by: str | None = None,
        clear_refs: bool = False,
    ) -> None:
        if not ids:
            return
        placeholders = ",".join("?" * len(ids))
        if clear_refs:
            self._conn.execute(
                f"""UPDATE chunks SET state = ?, archived_by = NULL,
                    superseded_by = NULL
                    WHERE session_id = ? AND id IN ({placeholders})""",
                (state.value, self.session_id, *ids),
            )
        else:
            self._conn.execute(
                f"""UPDATE chunks SET state = ?,
                    archived_by = COALESCE(?, archived_by),
                    superseded_by = COALESCE(?, superseded_by)
                    WHERE session_id = ? AND id IN ({placeholders})""",
                (state.value, archived_by, superseded_by, self.session_id, *ids),
            )

    def _get_chunk(self, chunk_id: str) -> Chunk | None:
        row = self._conn.execute("SELECT * FROM chunks WHERE id = ?", (chunk_id,)).fetchone()
        return Chunk.from_row(dict(row)) if row else None

    def _many(self, ids: Iterable[str]) -> list[Chunk]:
        ids = list(ids)
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        rows = self._conn.execute(
            f"SELECT * FROM chunks WHERE id IN ({placeholders})", ids
        ).fetchall()
        return [Chunk.from_row(dict(r)) for r in rows]

    def _expand_pairs(self, chunk_ids: list[str]) -> list[str]:
        """If a TOOL_CALL is in the set, include its TOOL_RESULTs and vice versa."""
        if not chunk_ids:
            return []
        seen = set(chunk_ids)
        rows = self._many(chunk_ids)
        for c in rows:
            if c.type is ChunkType.TOOL_CALL:
                children = self._conn.execute(
                    "SELECT id FROM chunks WHERE parent_id = ?", (c.id,)
                ).fetchall()
                for r in children:
                    seen.add(r["id"])
            elif c.type is ChunkType.TOOL_RESULT and c.parent_id:
                seen.add(c.parent_id)
        return list(seen)

    def _next_turn(self) -> int:
        cur = self._conn.execute(
            "SELECT next_turn FROM turn_counter WHERE session_id = ?",
            (self.session_id,),
        ).fetchone()
        if cur is None:
            self._conn.execute(
                "INSERT INTO turn_counter (session_id, next_turn) VALUES (?, 1)",
                (self.session_id,),
            )
            return 0
        n = cur["next_turn"]
        self._conn.execute(
            "UPDATE turn_counter SET next_turn = ? WHERE session_id = ?",
            (n + 1, self.session_id),
        )
        return n

    def _audit(
        self,
        action: str,
        *,
        actor: str,
        reason: str,
        affected: list[str],
    ) -> None:
        self._conn.execute(
            """INSERT INTO audit_log (timestamp, session_id, action, actor,
                reason, affected) VALUES (?,?,?,?,?,?)""",
            (
                _now_ms(),
                self.session_id,
                action,
                actor,
                reason,
                json.dumps(affected),
            ),
        )

    def _append_event(self, event: dict[str, Any]) -> None:
        """Mirror the mutation to a JSONL file for crash recovery."""
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.events_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()

    @contextmanager
    def _tx(self):
        """All mutating operations run inside a transaction."""
        try:
            yield
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # -- lifecycle --------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> ContextStore:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _fts_text(payload: Any) -> str:
    """Extract searchable text from a chunk payload for FTS5 indexing.

    Recursively collects all string values from the payload dict so that
    any field name convention works (``text``, ``content``, ``summary``, etc.).
    """
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        parts = []
        for v in payload.values():
            t = _fts_text(v)
            if t:
                parts.append(t)
        return " ".join(parts)
    if isinstance(payload, list):
        return " ".join(_fts_text(v) for v in payload if isinstance(v, (str, dict, list)))
    return ""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _chunk_dict_to_row(d: dict[str, Any]) -> dict[str, Any]:
    """Translate a Chunk.to_dict() output back into a sqlite row dict.

    Used during JSONL replay. The two shapes differ in how `payload` /
    `metadata` are stored: dict in to_dict(), JSON-encoded text in row.
    """
    return {
        "id": d["id"],
        "session_id": d["session_id"],
        "turn": d["turn"],
        "type": d["type"],
        "role": d["role"],
        "parent_id": d.get("parent_id"),
        "thread_id": d.get("thread_id"),
        "payload_json": json.dumps(d.get("payload", {}), ensure_ascii=False),
        "tokens": d["tokens"],
        "created_at": d["created_at"],
        "importance": d.get("importance", 0.5),
        "state": d.get("state", "live"),
        "archived_by": d.get("archived_by"),
        "superseded_by": d.get("superseded_by"),
        "render_cache_key": d.get("render_cache_key"),
        "source": d.get("source") or "",
        "metadata_json": json.dumps(d.get("metadata", {}), ensure_ascii=False)
        if d.get("metadata")
        else None,
    }


__all__ = ["ContextStore"]
