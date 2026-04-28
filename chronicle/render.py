"""Layered, type-aware rendering of a ContextStore.

The render layer is *the* reason Chronicle's prompt-cache hit rate beats
naive concatenation. We bin chunks into eight layers ordered from
stable-to-volatile so a mutation in a later layer doesn't invalidate
prefix cache for earlier ones:

    1. SYSTEM_DIRECTIVE       (near-zero churn)
    2. TOOL_SCHEMA            (session-stable)
    3. CONSTRAINT             (append-mostly)
    4. SKILL_DEFINITION       (task-dependent)
    5. MEMORY_RECALL          (task-dependent)
    6. mid-session live history
    7. FOLD_MARKER            (in-place replacement for folded ranges)
    8. active tail            (last N turns)

Each `RenderedLayer` carries a `cache_key` (hash of its chunk IDs +
render_cache_keys) so a host runtime can verify a layer is byte-stable
across renders.

This module is *provider-agnostic*: it produces an ordered list of
`Chunk`s grouped by layer. Provider adapters (Anthropic, OpenAI) take
this IR and emit their wire format.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .chunk import Chunk, ChunkState, ChunkType

if TYPE_CHECKING:
    from .store import ContextStore


# Layer ordering ------------------------------------------------------------

LAYER_NAMES = (
    "system_directive",
    "tool_schema",
    "constraint",
    "skill_definition",
    "memory_recall",
    "history",
    "fold_marker",
    "active_tail",
)

# Which ChunkType lives in which layer. History/fold/active_tail are computed.
_LAYER_BY_TYPE = {
    ChunkType.SYSTEM_DIRECTIVE: "system_directive",
    ChunkType.TOOL_SCHEMA: "tool_schema",
    ChunkType.CONSTRAINT: "constraint",
    ChunkType.SKILL_DEFINITION: "skill_definition",
    ChunkType.MEMORY_RECALL: "memory_recall",
    # Conversational types fall into history / active_tail.
    ChunkType.USER_MESSAGE: "history",
    ChunkType.ASSISTANT_MESSAGE: "history",
    ChunkType.TOOL_CALL: "history",
    ChunkType.TOOL_RESULT: "history",
    ChunkType.SUBAGENT_REPORT: "history",
    ChunkType.COMPACTION_SUMMARY: "history",
    ChunkType.FINDING: "history",
    ChunkType.TODO_STATE: "history",
    ChunkType.FOLD_MARKER: "fold_marker",
}


@dataclass
class RenderedLayer:
    """One layer's worth of chunks, ready for provider serialisation."""

    name: str
    chunks: list[Chunk] = field(default_factory=list)
    cache_key: str = ""
    tokens: int = 0

    def is_empty(self) -> bool:
        return not self.chunks


def _hash_layer(chunks: list[Chunk]) -> str:
    h = hashlib.sha256()
    for c in chunks:
        h.update(c.id.encode())
        h.update(b"|")
        if c.render_cache_key:
            h.update(c.render_cache_key.encode())
        else:
            # Fallback: hash payload deterministically.
            h.update(str(c.tokens).encode())
            h.update(b"|")
            h.update(c.state.value.encode())
        h.update(b"\n")
    return h.hexdigest()[:16]


def render_layers(
    store: ContextStore,
    *,
    active_tail_turns: int = 6,
    include_archived: bool = False,
    max_tokens: int | None = None,
) -> list[RenderedLayer]:
    """Bin a store's chunks into ordered layers.

    Args:
        store: ContextStore to render from.
        active_tail_turns: how many trailing turns belong to the volatile tail.
        include_archived: if True, archived chunks are included (rare; debug).
        max_tokens: optional budget. When set, low-importance chunks in the
            mid-history layer are dropped first to fit. Active tail and
            stable-prefix layers are always preserved.

    Returns:
        list[RenderedLayer] in canonical order. Empty layers are still
        returned (with `is_empty() == True`) so downstream code can rely on
        positions.
    """
    states = [ChunkState.LIVE, ChunkState.FOLDED]
    if include_archived:
        states.append(ChunkState.ARCHIVED)

    chunks = store.query.state(*states).order_by("turn").fetch()

    # Find tail boundary: last N distinct turns of conversational chunks.
    convo_types = {
        ChunkType.USER_MESSAGE,
        ChunkType.ASSISTANT_MESSAGE,
        ChunkType.TOOL_CALL,
        ChunkType.TOOL_RESULT,
    }
    convo_turns = sorted({c.turn for c in chunks if c.type in convo_types})
    tail_cutoff = (
        convo_turns[-active_tail_turns]
        if len(convo_turns) >= active_tail_turns
        else (convo_turns[0] if convo_turns else 0)
    )

    # Bin chunks into layer dicts.
    binned: dict[str, list[Chunk]] = {name: [] for name in LAYER_NAMES}
    for c in chunks:
        layer = _LAYER_BY_TYPE.get(c.type, "history")
        if layer == "history" and c.turn >= tail_cutoff:
            layer = "active_tail"
        # Folded chunks are not rendered; the FOLD_MARKER stands in for them.
        if c.state is ChunkState.FOLDED:
            continue
        binned[layer].append(c)

    # Apply token budget if needed (drop low-importance from history first).
    if max_tokens is not None:
        binned = _enforce_budget(binned, max_tokens)

    layers = []
    for name in LAYER_NAMES:
        cs = binned[name]
        layers.append(
            RenderedLayer(
                name=name,
                chunks=cs,
                cache_key=_hash_layer(cs),
                tokens=sum(c.tokens for c in cs),
            )
        )
    return layers


def _enforce_budget(binned: dict[str, list[Chunk]], max_tokens: int) -> dict[str, list[Chunk]]:
    """Trim mid-history low-importance chunks to fit the budget.

    Stable-prefix layers (system, tool_schema, constraint, skill, memory)
    and the active tail are preserved. Only mid-history is shed.
    """
    total = sum(c.tokens for cs in binned.values() for c in cs)
    if total <= max_tokens:
        return binned

    history = binned["history"]
    # Sort low-importance + earliest first; those are the first to drop.
    droppable = sorted(
        list(enumerate(history)),
        key=lambda iv: (iv[1].importance, iv[1].turn),
    )

    drop_idx: set[int] = set()
    cur = total
    for i, c in droppable:
        if cur <= max_tokens:
            break
        drop_idx.add(i)
        cur -= c.tokens

    binned["history"] = [c for i, c in enumerate(history) if i not in drop_idx]
    return binned


def total_tokens(layers: list[RenderedLayer]) -> int:
    return sum(L.tokens for L in layers)


def cache_keys(layers: list[RenderedLayer]) -> dict[str, str]:
    """Map layer name → cache_key. Hosts can use to verify prefix stability."""
    return {L.name: L.cache_key for L in layers}


__all__ = [
    "RenderedLayer",
    "LAYER_NAMES",
    "render_layers",
    "total_tokens",
    "cache_keys",
]
