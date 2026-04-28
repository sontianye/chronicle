"""Dispatch a model-issued tool call to the matching ContextStore method.

Use:

    from chronicle.tools import run_tool
    result = run_tool(store, name="context_inspect", arguments={})

`result` is JSON-serialisable. Callers wrap it as a tool_result block.

If the tool name is unknown or arguments fail validation, the dispatcher
returns `{"error": "..."}` rather than raising — that's friendlier for
agent loops, where a thrown exception usually kills the turn.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..chunk import ChunkState, ChunkType

if TYPE_CHECKING:
    from ..store import ContextStore


def run_tool(
    store: ContextStore,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a Chronicle agent tool by name. Returns JSON-serialisable data.

    Tool names match `chronicle.tools.schemas.TOOL_DEFINITIONS`.
    """
    args = arguments or {}
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool {name!r}"}
    try:
        return handler(store, args)
    except Exception as e:  # surface validation errors as data
        return {"error": f"{type(e).__name__}: {e}", "tool": name}


# -- handlers -------------------------------------------------------------


def _h_inspect(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    return store.inspect(stale_after_turns=int(args.get("stale_after_turns", 40)))


def _h_view(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    chunk_id = _required_str(args, "chunk_id")
    out = store.view(chunk_id)
    return out if out is not None else {"error": f"chunk {chunk_id!r} not found"}


def _h_audit(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    return store.audit(_required_str(args, "chunk_id"))


def _h_dedup(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    chunk_type_arg = args.get("chunk_type")
    chunk_type = ChunkType(chunk_type_arg) if chunk_type_arg else None
    return store.dedup(
        chunk_type=chunk_type,
        dedup_key=args.get("dedup_key"),
        actor="agent_tool:context_dedup",
    )


def _h_fold(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    chunk_ids = args.get("chunk_ids")
    if not isinstance(chunk_ids, list) or not chunk_ids:
        return {"error": "chunk_ids must be a non-empty array"}
    summary = _required_str(args, "summary")
    reason = _required_str(args, "reason")
    marker = store.fold(
        chunk_ids,
        summary=summary,
        reason=reason,
        actor="agent_tool:context_fold",
    )
    return {
        "marker_id": marker.id,
        "tokens_reclaimed": marker.payload.get("tokens_reclaimed", 0),
        "n_turns": marker.payload.get("n_turns", 0),
    }


def _h_restore(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    chunk_ids = args.get("chunk_ids")
    if not isinstance(chunk_ids, list) or not chunk_ids:
        return {"error": "chunk_ids must be a non-empty array"}
    store.restore(chunk_ids, reason=str(args.get("reason", "")), actor="agent_tool")
    return {"restored": chunk_ids}


def _h_explain(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    return store.explain(_required_str(args, "chunk_id"))


def _h_query(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    q = store.query
    types_arg = args.get("types")
    if types_arg:
        q = q.types(*[ChunkType(t) for t in types_arg])
    states_arg = args.get("states")
    if states_arg:
        q = q.state(*[ChunkState(s) for s in states_arg])
    if "min_turn" in args or "max_turn" in args:
        q = q.turn_range(
            min_turn=args.get("min_turn"),
            max_turn=args.get("max_turn"),
        )
    q = q.limit(int(args.get("limit", 50)))
    chunks = q.fetch()
    return {
        "matches": [
            {
                "id": c.id,
                "type": c.type.value,
                "state": c.state.value,
                "turn": c.turn,
                "tokens": c.tokens,
                "importance": c.importance,
                "preview": _preview(c.payload),
            }
            for c in chunks
        ],
        "count": len(chunks),
    }


def _h_search(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    query = _required_str(args, "query")
    types_arg = args.get("types")
    types = [ChunkType(t) for t in types_arg] if types_arg else None
    states_arg = args.get("states")
    states = [ChunkState(s) for s in states_arg] if states_arg else None
    limit = int(args.get("limit", 20))
    chunks = store.search(query, types=types, states=states, limit=limit)
    return {
        "matches": [
            {
                "id": c.id,
                "type": c.type.value,
                "state": c.state.value,
                "turn": c.turn,
                "tokens": c.tokens,
                "importance": c.importance,
                "preview": _preview(c.payload),
            }
            for c in chunks
        ],
        "count": len(chunks),
        "query": query,
    }


def _h_set_importance(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    chunk_ids = args.get("chunk_ids")
    if not isinstance(chunk_ids, list) or not chunk_ids:
        return {"error": "chunk_ids must be a non-empty array"}
    importance_val = args.get("importance")
    if importance_val is None:
        return {"error": "importance is required"}
    try:
        importance = float(importance_val)
    except (TypeError, ValueError):
        return {"error": f"importance must be a float, got {importance_val!r}"}
    reason = str(args.get("reason", ""))
    updated = store.set_importance(
        chunk_ids, importance, reason=reason, actor="agent_tool:context_set_importance"
    )
    return {"updated": updated, "chunk_ids": chunk_ids, "importance": importance}


def _h_metrics(store: ContextStore, args: dict[str, Any]) -> dict[str, Any]:
    return store.metrics()


# -- helpers --------------------------------------------------------------


def _required_str(args: dict[str, Any], key: str) -> str:
    v = args.get(key)
    if not isinstance(v, str) or not v:
        raise ValueError(f"missing or empty required argument: {key}")
    return v


def _preview(payload: Any, n: int = 80) -> str:
    if isinstance(payload, dict) and "text" in payload:
        s = str(payload["text"])
    else:
        import json

        s = json.dumps(payload, ensure_ascii=False)
    return s[:n] + ("…" if len(s) > n else "")


_HANDLERS = {
    "context_inspect": _h_inspect,
    "context_view": _h_view,
    "context_audit": _h_audit,
    "context_dedup": _h_dedup,
    "context_fold": _h_fold,
    "context_restore": _h_restore,
    "context_explain": _h_explain,
    "context_query": _h_query,
    "context_search": _h_search,
    "context_set_importance": _h_set_importance,
    "context_metrics": _h_metrics,
}


__all__ = ["run_tool"]
