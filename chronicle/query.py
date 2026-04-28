"""ContextQuery: fluent DSL for reading chunks back out of a store.

All queries are session-scoped (the bound store's session_id). Filters
compose left-to-right and are translated to a single SQL statement.

Example:

    store.query                                  \
         .types(ChunkType.USER_MESSAGE)          \
         .state(ChunkState.LIVE)                 \
         .turn_range(10, 30)                     \
         .order_by("turn", desc=True)            \
         .limit(20)                              \
         .fetch()

Default state filter is `live` only; pass `.state(...)` or `.any_state()`
to include archived/folded/superseded.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from .chunk import Chunk, ChunkState, ChunkType, Role

if TYPE_CHECKING:
    from .store import ContextStore


class ContextQuery:
    """A composable, immutable-ish query builder.

    Each filter method returns a fresh ContextQuery so chains are safe to
    fork. `fetch()` materialises the result.
    """

    def __init__(self, store: ContextStore) -> None:
        self._store = store
        self._types: list[ChunkType] | None = None
        self._states: list[ChunkState] | None = [ChunkState.LIVE]
        self._roles: list[Role] | None = None
        self._turn_min: int | None = None
        self._turn_max: int | None = None
        self._parent_id: str | None = None
        self._thread_ids: list[str] | None = None
        self._source: str | None = None
        self._order_by: str = "turn"
        self._order_desc: bool = False
        self._limit: int | None = None
        self._offset: int = 0

    # -- internal: shallow clone ----------------------------------------

    def _clone(self) -> ContextQuery:
        q = ContextQuery(self._store)
        q._types = list(self._types) if self._types else None
        q._states = list(self._states) if self._states else None
        q._roles = list(self._roles) if self._roles else None
        q._turn_min = self._turn_min
        q._turn_max = self._turn_max
        q._parent_id = self._parent_id
        q._thread_ids = list(self._thread_ids) if self._thread_ids else None
        q._source = self._source
        q._order_by = self._order_by
        q._order_desc = self._order_desc
        q._limit = self._limit
        q._offset = self._offset
        return q

    # -- filter methods --------------------------------------------------

    def types(self, *types: ChunkType) -> ContextQuery:
        """Restrict to chunks of these types."""
        q = self._clone()
        q._types = list(types) if types else None
        return q

    def state(self, *states: ChunkState) -> ContextQuery:
        """Restrict to these states. Default is `live`. Pass nothing to clear."""
        q = self._clone()
        q._states = list(states) if states else None
        return q

    def any_state(self) -> ContextQuery:
        """Include chunks of any state (live + archived + folded + superseded)."""
        q = self._clone()
        q._states = None
        return q

    def roles(self, *roles: Role) -> ContextQuery:
        q = self._clone()
        q._roles = list(roles) if roles else None
        return q

    def turn_range(self, min_turn: int | None = None, max_turn: int | None = None) -> ContextQuery:
        q = self._clone()
        q._turn_min = min_turn
        q._turn_max = max_turn
        return q

    def parent(self, parent_id: str) -> ContextQuery:
        """Children of a given chunk (e.g. tool_results of a tool_call)."""
        q = self._clone()
        q._parent_id = parent_id
        return q

    def threads(self, *thread_ids: str) -> ContextQuery:
        q = self._clone()
        q._thread_ids = list(thread_ids) if thread_ids else None
        return q

    def source(self, source: str) -> ContextQuery:
        q = self._clone()
        q._source = source
        return q

    def order_by(self, field: str, *, desc: bool = False) -> ContextQuery:
        if field not in {"turn", "created_at", "tokens", "importance"}:
            raise ValueError(f"unsupported order_by field: {field}")
        q = self._clone()
        q._order_by = field
        q._order_desc = desc
        return q

    def limit(self, n: int) -> ContextQuery:
        q = self._clone()
        q._limit = n
        return q

    def offset(self, n: int) -> ContextQuery:
        q = self._clone()
        q._offset = n
        return q

    # -- terminal methods -----------------------------------------------

    def _build_sql(self) -> tuple[str, list[Any]]:
        clauses = ["session_id = ?"]
        params: list[Any] = [self._store.session_id]

        if self._types:
            placeholders = ",".join("?" * len(self._types))
            clauses.append(f"type IN ({placeholders})")
            params.extend(t.value for t in self._types)

        if self._states:
            placeholders = ",".join("?" * len(self._states))
            clauses.append(f"state IN ({placeholders})")
            params.extend(s.value for s in self._states)

        if self._roles:
            placeholders = ",".join("?" * len(self._roles))
            clauses.append(f"role IN ({placeholders})")
            params.extend(r.value for r in self._roles)

        if self._turn_min is not None:
            clauses.append("turn >= ?")
            params.append(self._turn_min)
        if self._turn_max is not None:
            clauses.append("turn <= ?")
            params.append(self._turn_max)

        if self._parent_id is not None:
            clauses.append("parent_id = ?")
            params.append(self._parent_id)

        if self._thread_ids:
            placeholders = ",".join("?" * len(self._thread_ids))
            clauses.append(f"thread_id IN ({placeholders})")
            params.extend(self._thread_ids)

        if self._source is not None:
            clauses.append("source = ?")
            params.append(self._source)

        sql = "SELECT * FROM chunks WHERE " + " AND ".join(clauses)
        sql += f" ORDER BY {self._order_by} {'DESC' if self._order_desc else 'ASC'}"
        if self._limit is not None:
            sql += " LIMIT ?"
            params.append(self._limit)
            if self._offset:
                sql += " OFFSET ?"
                params.append(self._offset)

        return sql, params

    def fetch(self) -> list[Chunk]:
        """Run the query and return matching chunks."""
        sql, params = self._build_sql()
        rows = self._store._conn.execute(sql, params).fetchall()
        return [Chunk.from_row(dict(r)) for r in rows]

    def first(self) -> Chunk | None:
        """Return the first matching chunk or None."""
        result = self.limit(1).fetch()
        return result[0] if result else None

    def count(self) -> int:
        """Return the count of matching chunks (ignores limit/offset)."""
        sql, params = self._build_sql()
        # Strip ORDER BY / LIMIT for counting
        from_idx = sql.index(" WHERE ")
        where = sql[from_idx:]
        order_idx = where.find(" ORDER BY ")
        if order_idx != -1:
            where = where[:order_idx]
        count_sql = "SELECT COUNT(*) AS n FROM chunks" + where
        # Strip LIMIT/OFFSET params if present
        cleaned_params = list(params)
        if self._limit is not None:
            cleaned_params.pop()  # limit
            if self._offset:
                cleaned_params.pop()  # offset
        row = self._store._conn.execute(count_sql, cleaned_params).fetchone()
        return int(row["n"])

    def ids(self) -> list[str]:
        """Convenience: just the IDs."""
        return [c.id for c in self.fetch()]

    def __iter__(self) -> Iterable[Chunk]:
        return iter(self.fetch())


__all__ = ["ContextQuery"]
