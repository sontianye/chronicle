# Chronicle — Design

> **Context as a database.** A typed, queryable, append-only substrate for agent working memory.

## Motivation

The dominant context primitive in agent frameworks today is:

```python
messages: list[dict]  # [{"role": ..., "content": "..."}]
```

This primitive is too weak for what agents actually need. The flat array has no:

- **Type system** — runtime can't distinguish a tool result from a user message except by string convention
- **Identity** — each entry has no stable ID; you can't reference "that thing from turn 30" in code
- **Provenance** — once a string is in `content`, you've lost where it came from
- **Relationships** — tool calls and tool results are paired only by position, not by data
- **State** — there's only "in" or "out" of the array; no way to mark "archived but recoverable"
- **Query** — you can't ask "show me all constraints from this user" without grep
- **Audit** — mutations are silent overwrites
- **Concurrency** — two agents can't share part of the array safely

Every "agent context engineering" technique today (memory, compression, fold, progressive loading, sub-agent delegation) is a workaround for one of those gaps. Chronicle promotes context to a first-class data system that has all of them by construction.

## Design goals

1. **Framework-agnostic.** Chronicle is a library, not a runtime. Any agent framework can adopt it incrementally.
2. **Append-only by default.** Mutations are state transitions, never destructive overwrites. Everything is auditable and recoverable.
3. **Cache-prefix friendly.** Render layer is structured so prefix-cache (Anthropic, OpenAI) hits remain stable across mutations.
4. **Agent-operable.** The same query/mutation API the runtime uses is also exposed as agent-callable tools. The agent can inspect, dedupe, fold, audit its own context.
5. **Crash-safe.** SQLite + append-only JSONL log. State is recoverable even mid-write.
6. **Minimal dependencies.** Core ships with stdlib only (`sqlite3`, `json`, `dataclasses`). Adapters are optional extras.

## Architecture

```
┌─────────────────────────────────────────────────┐
│  Agent-callable Tools                           │
│  inspect / dedup / fold / audit / explain       │
├─────────────────────────────────────────────────┤
│  Render Layer                                   │
│  layered, type-aware, cache-prefix safe         │
│  → produces messages for any model API          │
├─────────────────────────────────────────────────┤
│  Query Layer                                    │
│  fluent DSL: types / state / turn / threads     │
├─────────────────────────────────────────────────┤
│  Mutation API                                   │
│  append / archive / fold / supersede / restore  │
│  → all writes go through audit log              │
├─────────────────────────────────────────────────┤
│  Store Layer                                    │
│  SQLite for state + JSONL append log            │
└─────────────────────────────────────────────────┘
```

## Core concepts

### Chunk

The atomic unit of context. Strongly typed. Append-only. Identified by ULID.

```python
@dataclass
class Chunk:
    id: str                 # ULID
    session_id: str
    turn: int
    type: ChunkType
    role: Role
    parent_id: str | None   # e.g. tool_result → tool_call
    thread_id: str | None
    payload: dict           # type-specific schema
    tokens: int
    created_at: int
    importance: float
    state: ChunkState       # live | archived | folded | superseded
    source: str             # provenance
    metadata: dict
```

### ChunkType (v0)

```
SYSTEM_DIRECTIVE     # Static system messages
TOOL_SCHEMA          # Tool definitions
USER_MESSAGE
ASSISTANT_MESSAGE
TOOL_CALL
TOOL_RESULT          # Must have parent_id pointing to a TOOL_CALL
MEMORY_RECALL        # From long-term memory layer
SKILL_DEFINITION
CONSTRAINT           # Hard rules ("never use JWT")
TODO_STATE
SUBAGENT_REPORT
COMPACTION_SUMMARY   # Synthesized summary replacing archived chunks
FOLD_MARKER          # Replaces folded ranges in render
```

Adding new types is non-breaking: payload is JSON, renderer is pluggable.

### ChunkState

```
live          # Default; rendered, queryable
archived      # Not rendered, still queryable; from compaction
folded        # Rendered as a marker, original recoverable
superseded    # Replaced by another chunk (e.g. updated todo)
```

State changes are reversible. Nothing is ever deleted.

### Layered rendering (the cache-prefix story)

Render produces a list of provider-format messages from chunks in a deliberate order:

```
1. SYSTEM_DIRECTIVE       # near-zero churn
2. TOOL_SCHEMA            # session-stable
3. CONSTRAINT             # append-mostly
4. SKILL_DEFINITION       # task-dependent
5. MEMORY_RECALL          # task-dependent
6. mid-session live history
7. FOLD_MARKER            # in-place replacement for folded ranges
8. active tail (last N turns)
```

The order is **stable-to-volatile**. A mutation in layer 7 doesn't invalidate cache for layers 1–6. This is why type-aware rendering beats time-line rendering for prompt-cache hit rate.

Each layer exposes a `cache_key` (hash of chunk IDs and render-cache-keys). Hosting runtimes can use this to verify a prefix is byte-stable across renders.

### Mutation rules

| Action | Effect | Notes |
|--------|--------|-------|
| `append(chunk_input)` | New chunk in `live` state | Most common |
| `archive(ids, by)` | `state → archived` | Used by compaction |
| `fold(ids, summary, reason)` | Range → `folded`, single FOLD_MARKER appended in place | Cache-prefix safe; range must not touch prefix or active tail |
| `supersede(old_id, new_input)` | Old → `superseded`, new chunk appended | For TODO_STATE updates etc. |
| `restore(ids)` | Reverse archive/fold/supersede | Always available |

Every mutation writes to the audit log with `actor`, `reason`, `timestamp`, `affected_ids`.

### Pairing constraints

- `TOOL_RESULT.parent_id` must reference an existing `TOOL_CALL`.
- Archiving a `TOOL_CALL` archives its `TOOL_RESULT` automatically.
- Folding a range that splits a tool pair extends to include the partner.

These constraints are enforced at the store layer, not the application layer. They are the structural fix for the family of "compaction loses tool calls" bugs.

### Session isolation

`session_id` is indexed and required for every chunk. All queries and renders are session-scoped by default. Cross-session leakage is structurally impossible without explicit cross-session API calls.

### Multi-agent and shared context

Subagents are encouraged to write their work products as chunks in shared namespaces:

```
sessions/main_session/chunks/...
sessions/main_session/research/db/chunks/...   # subagent namespace
```

The main agent can render its own context with a layer that pulls findings from a subagent namespace, by chunk ID. Subagents return chunk IDs, not summaries. This eliminates the "compress 6 hours of work into 200 chars" lossy bottleneck.

## The agentic surface

Chronicle exposes its API as agent-callable tools. This is the part that makes context **agentic**, not just stored.

```
context_inspect()           → snapshot of token use, duplicates, stale chunks
context_query(filter)       → structured query by type/turn/thread
context_view(chunk_id)      → full chunk
context_audit(chunk_id)     → provenance + influence scores
context_dedup(dedup_key)    → mark older duplicates as superseded
context_fold(range, reason) → fold a wrong-direction range
context_explain(my_id)      → "why did I respond this way" — meta-cognition
```

Without these, Chronicle is a fancy storage layer. With them, the agent has self-awareness, self-management, and meta-cognitive capability over its own working memory.

## Storage layer

### SQLite schema

```sql
CREATE TABLE chunks (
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
    importance      REAL DEFAULT 0.5,
    state           TEXT NOT NULL DEFAULT 'live',
    archived_by     TEXT,
    superseded_by   TEXT,
    render_cache_key TEXT,
    source          TEXT,
    metadata_json   TEXT
);

CREATE INDEX idx_session_turn       ON chunks(session_id, turn);
CREATE INDEX idx_session_state_type ON chunks(session_id, state, type);
CREATE INDEX idx_parent             ON chunks(parent_id);

CREATE TABLE audit_log (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   INTEGER NOT NULL,
    action      TEXT NOT NULL,
    actor       TEXT,
    reason      TEXT,
    affected    TEXT NOT NULL  -- JSON array of chunk IDs
);
```

### Append log

In addition to SQLite, every mutation appends a JSONL line to `<session>/events.jsonl`. SQLite is the materialized state; JSONL is the source of truth. Crash recovery replays from JSONL.

### Atomicity

All mutations run in a SQLite transaction; the JSONL append uses `O_APPEND` + fsync. A crash in the middle leaves SQLite consistent and JSONL with at most one truncated trailing line.

## Adapters

### Provider adapters

Render output → provider message format.

- `chronicle.adapters.anthropic` → Anthropic Messages format
- `chronicle.adapters.openai` → OpenAI chat completions format
- `chronicle.adapters.openai_responses` → OpenAI Responses API
- `chronicle.adapters.gemini` → Gemini contents format

### Framework adapters

Drop-in for popular agent frameworks.

- `chronicle.adapters.hermes` (reference integration)
- `chronicle.adapters.langgraph`
- `chronicle.adapters.openai_swarm`
- `chronicle.adapters.letta`

Each framework adapter wraps Chronicle so you can adopt it without rewriting your agent loop. v0 ships with hermes; the rest are roadmap items.

## Performance characteristics

- **Single session, < 10k chunks**: every operation is sub-millisecond. Render dominated by string concat.
- **Single session, 10k–100k chunks**: query operations remain fast (indexed); render needs cache.
- **Multi-session corpus, 1M+ chunks**: still within SQLite comfort zone. Long-tail queries may need additional indexes per use case.

The render path is the hot path. We cache rendered layers by `cache_key` and reuse across turns when no chunks in that layer changed.

## What Chronicle is not

- **Not a vector database.** Chronicle stores working context, not long-term semantic memory. Pair it with your existing memory provider.
- **Not an agent framework.** Chronicle has no agent loop, no model client, no tool dispatcher. It's the data layer.
- **Not a prompt template engine.** Render is mechanical; templating happens above this layer if needed.
- **Not a replacement for tracing/observability tools.** Audit log is for chunk-level provenance, not for full agent telemetry.

## Open design questions

1. **Importance scores** — counterfactual ablation is the rigorous method but expensive. v0 will start with heuristics; v1 may add sampled ablation.
2. **Cross-session shared chunks** — useful for "constraints across all my sessions" but raises lifecycle questions. Currently scoped per-session.
3. **Schema evolution** — new ChunkType values are non-breaking, but payload schema changes within a type need a migration story.
4. **Encryption at rest** — out of scope for v0; SQLite supports SQLCipher if needed.

## Comparison to adjacent ideas

| Project / Pattern | Relationship |
|--|--|
| LangChain memory | Chronicle is a layer below; LangChain memory could be a chunk type |
| Letta core memory blocks | Conceptual cousin; Letta is full-stack, Chronicle is library-only |
| LangGraph state | LangGraph state is per-graph node; Chronicle is session-wide working memory |
| OpenAI Assistants threads | Threads are opaque; Chronicle is open and queryable |
| Anthropic Memory | Server-side memory provider; Chronicle is client-side substrate, complementary |

## Versioning

Pre-1.0: API may break between minor versions. Will be documented in CHANGELOG.

Post-1.0: SemVer. Schema migrations will be automatic with explicit versioning.
