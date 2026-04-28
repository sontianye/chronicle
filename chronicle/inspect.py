"""Agentic surface: the tools the agent itself can call against its store.

This is the layer that turns Chronicle from "fancy storage" into an
agent-operable substrate. Each function returns plain Python data that's
trivially JSON-serialisable so it can be wrapped as a tool result in any
agent framework.

Mirroring DESIGN.md:

    context_inspect()   → snapshot of token use, duplicates, stale chunks
    context_view(id)    → full chunk
    context_audit(id)   → provenance + influence
    context_dedup(key)  → mark older duplicates as superseded
    context_explain(id) → "why did I say this" (heuristic in v0)
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from .chunk import Chunk, ChunkState, ChunkType

if TYPE_CHECKING:
    from .store import ContextStore


# -- inspect --------------------------------------------------------------


def inspect(store: ContextStore, *, stale_after_turns: int = 40) -> dict[str, Any]:
    """Return a snapshot of the store's working memory.

    Output:
        {
            total_chunks: int,
            total_tokens: int,
            by_type: {type: {count, tokens}},
            by_state: {state: count},
            duplicates: [{key, chunk_ids: [...], tokens: int}, ...],
            stale: [{id, type, turn, tokens}, ...],
            top_token_chunks: [{id, type, tokens}, ...],
            current_turn: int,
        }
    """
    chunks = store.all_chunks()
    if not chunks:
        return {
            "total_chunks": 0,
            "total_tokens": 0,
            "by_type": {},
            "by_state": {},
            "duplicates": [],
            "stale": [],
            "top_token_chunks": [],
            "current_turn": 0,
        }

    current_turn = max(c.turn for c in chunks)

    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "tokens": 0})
    by_state: dict[str, int] = defaultdict(int)
    for c in chunks:
        if c.state is ChunkState.LIVE:
            by_type[c.type.value]["count"] += 1
            by_type[c.type.value]["tokens"] += c.tokens
        by_state[c.state.value] += 1

    total_tokens = sum(c.tokens for c in chunks if c.state is ChunkState.LIVE)

    # Duplicate detection: hash payload for live chunks; group identical hashes.
    groups: dict[str, list[Chunk]] = defaultdict(list)
    for c in chunks:
        if c.state is not ChunkState.LIVE:
            continue
        key = c.payload.get("dedup_key") if isinstance(c.payload, dict) else None
        if key is None:
            key = _payload_hash(c)
        groups[f"{c.type.value}:{key}"].append(c)

    duplicates = []
    for key, group in groups.items():
        if len(group) <= 1:
            continue
        duplicates.append(
            {
                "key": key,
                "chunk_ids": [c.id for c in group],
                "tokens": sum(c.tokens for c in group[1:]),  # reclaimable
            }
        )

    # Stale: live chunks older than current_turn - stale_after_turns.
    stale = [
        {"id": c.id, "type": c.type.value, "turn": c.turn, "tokens": c.tokens}
        for c in chunks
        if c.state is ChunkState.LIVE
        and current_turn - c.turn >= stale_after_turns
        and c.type in {ChunkType.TOOL_RESULT, ChunkType.MEMORY_RECALL, ChunkType.SUBAGENT_REPORT}
    ]

    top_tokens = sorted(
        (c for c in chunks if c.state is ChunkState.LIVE),
        key=lambda c: c.tokens,
        reverse=True,
    )[:10]

    return {
        "total_chunks": len(chunks),
        "total_tokens": total_tokens,
        "by_type": dict(by_type),
        "by_state": dict(by_state),
        "duplicates": duplicates,
        "stale": stale,
        "top_token_chunks": [
            {"id": c.id, "type": c.type.value, "tokens": c.tokens} for c in top_tokens
        ],
        "current_turn": current_turn,
    }


# -- view / audit ---------------------------------------------------------


def view(store: ContextStore, chunk_id: str) -> dict[str, Any] | None:
    """Return a full chunk as a dict, or None if missing."""
    c = store.get(chunk_id)
    return c.to_dict() if c else None


def audit(store: ContextStore, chunk_id: str) -> dict[str, Any]:
    """Return full provenance for a chunk.

    Includes:
    - the chunk itself
    - parent (if any)
    - children (e.g. TOOL_RESULT for a TOOL_CALL)
    - related audit-log entries (where this id was affected)
    - lineage: superseded_by chain, archived_by reference
    """
    c = store.get(chunk_id)
    if c is None:
        return {"error": f"chunk {chunk_id!r} not found"}

    parent = store.get(c.parent_id) if c.parent_id else None
    children = store.query.parent(chunk_id).any_state().fetch()

    successor = store.get(c.superseded_by) if c.superseded_by else None

    # Walk audit_log for entries mentioning this id.
    rows = store._conn.execute(
        "SELECT * FROM audit_log WHERE session_id = ? ORDER BY seq ASC",
        (store.session_id,),
    ).fetchall()
    related = []
    for r in rows:
        affected = json.loads(r["affected"])
        if chunk_id in affected:
            related.append(
                {
                    "seq": r["seq"],
                    "timestamp": r["timestamp"],
                    "action": r["action"],
                    "actor": r["actor"],
                    "reason": r["reason"],
                    "affected": affected,
                }
            )

    return {
        "chunk": c.to_dict(),
        "parent": parent.to_dict() if parent else None,
        "children": [k.to_dict() for k in children],
        "superseded_by": successor.to_dict() if successor else None,
        "audit_entries": related,
    }


# -- dedup ---------------------------------------------------------------


# Types that are safe to dedup by default. Conversational types (USER_MESSAGE,
# ASSISTANT_MESSAGE, TOOL_CALL, TOOL_RESULT) are excluded because identical text
# from different turns is semantically distinct ("thanks" twice ≠ duplicate).
_DEFAULT_DEDUP_TYPES: frozenset[ChunkType] = frozenset(
    {
        ChunkType.MEMORY_RECALL,
        ChunkType.SUBAGENT_REPORT,
        ChunkType.FINDING,
        ChunkType.CONSTRAINT,
        ChunkType.SKILL_DEFINITION,
        ChunkType.TOOL_SCHEMA,
    }
)


def dedup(
    store: ContextStore,
    *,
    dedup_key: str | None = None,
    chunk_type: ChunkType | None = None,
    types: list[ChunkType] | None = None,
    actor: str = "context_dedup",
) -> dict[str, Any]:
    """Find duplicate live chunks and supersede the older copies.

    Strategy: chunks with identical (type, payload_hash) — or with a
    matching `dedup_key` field in payload — are grouped. Within each
    group the highest-turn chunk wins; the others are marked SUPERSEDED
    with `superseded_by = winner.id`.

    Default scope is the *idempotent* chunk types only (memory recalls,
    subagent reports, findings, constraints, skills, tool schemas).
    Conversational chunks are NOT deduped automatically because two
    user messages saying "thanks" are not actually duplicates.

    Args:
        dedup_key: if given, only consider live chunks whose
            payload["dedup_key"] equals this value.
        chunk_type: if given, restrict to a single type (overrides default).
        types: if given, restrict to this set of types (overrides default).

    Returns: {"groups": [...], "superseded": [...], "tokens_reclaimed": int}
    """
    if chunk_type is not None:
        scope = {chunk_type}
    elif types is not None:
        scope = set(types)
    else:
        scope = set(_DEFAULT_DEDUP_TYPES)

    chunks = [c for c in store.query.fetch() if c.type in scope]

    groups: dict[str, list[Chunk]] = defaultdict(list)
    for c in chunks:
        if dedup_key is not None:
            if not isinstance(c.payload, dict):
                continue
            if c.payload.get("dedup_key") != dedup_key:
                continue
            key = f"{c.type.value}:{dedup_key}"
        else:
            key_part = (
                c.payload.get("dedup_key")
                if isinstance(c.payload, dict) and c.payload.get("dedup_key")
                else _payload_hash(c)
            )
            key = f"{c.type.value}:{key_part}"
        groups[key].append(c)

    superseded: list[str] = []
    tokens_reclaimed = 0
    out_groups = []
    for key, group in groups.items():
        if len(group) <= 1:
            continue
        group.sort(key=lambda c: c.turn)
        winner = group[-1]
        losers = group[:-1]
        loser_ids = [c.id for c in losers]
        # Mark losers as SUPERSEDED pointing at winner.
        with store._tx():
            store._update_state(loser_ids, ChunkState.SUPERSEDED, superseded_by=winner.id)
            store._audit(
                "dedup",
                actor=actor,
                reason=f"duplicates of {winner.id}",
                affected=loser_ids + [winner.id],
            )
            store._append_event(
                {
                    "action": "dedup",
                    "winner": winner.id,
                    "losers": loser_ids,
                    "ts": _now_ms(),
                }
            )
        superseded.extend(loser_ids)
        tokens_reclaimed += sum(c.tokens for c in losers)
        out_groups.append({"key": key, "winner": winner.id, "superseded": loser_ids})

    return {
        "groups": out_groups,
        "superseded": superseded,
        "tokens_reclaimed": tokens_reclaimed,
    }


# -- explain --------------------------------------------------------------


def explain(store: ContextStore, chunk_id: str) -> dict[str, Any]:
    """Heuristic 'why did I produce this?' answer for a chunk.

    v0: returns the live chunks present at the time `chunk_id` was
    produced (turn <= chunk.turn, state=live), grouped by type, with
    importance-weighted summary. v1 will add counterfactual ablation.
    """
    target = store.get(chunk_id)
    if target is None:
        return {"error": f"chunk {chunk_id!r} not found"}

    visible = store.query.turn_range(max_turn=target.turn).any_state().fetch()
    visible = [c for c in visible if c.id != target.id]

    by_type_examples: dict[str, list[str]] = defaultdict(list)
    for c in visible:
        if c.state is ChunkState.LIVE and len(by_type_examples[c.type.value]) < 3:
            by_type_examples[c.type.value].append(c.id)

    return {
        "chunk_id": chunk_id,
        "turn": target.turn,
        "context_size_tokens": sum(c.tokens for c in visible if c.state is ChunkState.LIVE),
        "by_type_examples": dict(by_type_examples),
        "note": ("Heuristic-only in v0; counterfactual importance scoring lands in v0.5."),
    }


# -- helpers --------------------------------------------------------------


def _payload_hash(c: Chunk) -> str:
    serial = json.dumps(c.payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(serial.encode()).hexdigest()[:12]


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)


__all__ = ["inspect", "view", "audit", "dedup", "explain"]
