# Chronicle

> **SQLite for agent context.**
>
> Stop concatenating strings. Make your agent's context a queryable, auditable, agent-operable database.

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)
[![CI](https://github.com/sontianye/chronicle/actions/workflows/ci.yml/badge.svg)](https://github.com/sontianye/chronicle/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](https://pypi.org/project/chronicle-context/)

---

## See it in 30 seconds

```text
$ uv run python examples/01_quickstart.py

=== Anthropic Messages payload ===
{
  "messages": [
    {"role": "user",      "content": [{"type": "text", "text": "Help me build auth."}]},
    {"role": "assistant", "content": [{"type": "text", "text": "Sure — let's start with sessions."}]}
  ],
  "system": [
    {"type": "text", "text": "You are a helpful assistant."},
    {"type": "text", "text": "[CONSTRAINT/hard] Never use JWT.",
     "cache_control": {"type": "ephemeral"}}     ← prompt-cache breakpoint, free
  ]
}

=== Inspect snapshot ===
{
  "total_chunks": 4,
  "total_tokens": 39,
  "by_type": {
    "system_directive":  {"count": 1, "tokens": 10},
    "constraint":        {"count": 1, "tokens": 11},
    "user_message":      {"count": 1, "tokens":  8},
    "assistant_message": {"count": 1, "tokens": 10}
  },
  "duplicates": [],
  "stale": [],
  "current_turn": 3
}
```

The agent — not just you — can call `inspect()`, `dedup()`, `fold()`, `audit()`
on its **own** context store. That's the whole point.

---

## The 30-second pitch

Today's agent frameworks store context as a flat array of `{role, content}` messages. This is the root cause of:

- Compaction bugs that lose user tasks
- Long sessions where the agent forgets what's going on
- Multi-agent coordination through lossy prompt summaries
- Agent failures that nobody can debug
- Endless `/context` feature requests across every framework

Chronicle replaces that flat array with a **typed, queryable, append-only chunk store**. The agent itself can inspect its own working memory, deduplicate, fold wrong directions, and explain its decisions.

```python
from chronicle import ContextStore, ChunkType

store = ContextStore("./session.db")

store.append(type=ChunkType.USER_MESSAGE, payload={"text": "Help me build auth"})
store.append(type=ChunkType.CONSTRAINT, payload={"text": "Never use JWT", "severity": "hard"})

# Render to your model
messages = store.render_anthropic(max_tokens=200_000)

# Inspect (the same call your agent gets as a tool)
store.inspect()
# → {total_tokens: 4823, by_type: {...}, duplicates: [...], stale: [...]}

# Fold a wrong direction (cache-prefix safe)
store.fold(turn_range=(15, 23), reason="user said this branch was wrong")

# Audit any decision
store.audit("chk_assistant_47")
# → full provenance: what the agent saw, where each chunk came from, importance scores
```

## Why this matters

The agent industry has been building progressively cleverer ways to **organize a string**. Chronicle changes the underlying primitive.

| Today (flat messages) | With Chronicle |
|----------------------|----------------|
| Agent passively consumes whatever runtime feeds it | Agent **inspects, queries, and operates on** its own context |
| Compaction = string rewriting → fragile | Compaction = state mutation → atomic, reversible |
| Multi-agent = pass summary text → lossy | Multi-agent = share chunks → high-fidelity |
| Debugging = guess from transcript | Debugging = audit every chunk's provenance |

This is the difference between **context as a passive transcript** and **context as an agentic substrate**.

## Quick start

```bash
# With uv (recommended)
uv add chronicle-context

# Or with pip
pip install chronicle-context
```

### Develop locally

```bash
git clone https://github.com/sontianye/chronicle.git
cd chronicle
uv sync                          # creates .venv, installs dev deps
uv run pytest                    # 29 tests
uv run python examples/01_quickstart.py
```

```python
from chronicle import ContextStore, ChunkType

store = ContextStore.create("./my_session.db")

# Write context as you would messages
store.append(
    type=ChunkType.USER_MESSAGE,
    payload={"text": "What's the weather in Tokyo?"}
)

store.append(
    type=ChunkType.TOOL_CALL,
    payload={"name": "weather", "arguments": {"city": "Tokyo"}}
)

store.append(
    type=ChunkType.TOOL_RESULT,
    parent_id=...,  # links to the tool_call automatically
    payload={"result": "23°C, sunny"}
)

# Render for your model provider
from chronicle.adapters import to_anthropic_messages
messages = to_anthropic_messages(store, max_tokens=100_000)

# Or query directly
recent = store.query.types(ChunkType.USER_MESSAGE).limit(5).fetch()
constraints = store.query.types(ChunkType.CONSTRAINT).fetch()
```

## The four problems Chronicle solves

### 1. Long sessions degrade silently

After 80 turns, your agent starts ignoring new instructions because attention is dominated by stale tool results. Today, **nobody (not even the agent) knows what's in context**.

Chronicle gives the agent an `inspect()` tool. It can see duplicates, stale chunks, token-hog tool results — and **dedupe its own working memory**.

### 2. Compaction P1 bugs that won't go away

Browse any agent framework's bug tracker: compaction-related P1 bugs are evergreen. They share one root cause — string rewriting on a flat array has no schema, no atomicity, no audit.

Chronicle makes compaction a **database mutation**: chunks get marked `archived`, a summary chunk is appended, original data stays recoverable. Failure leaves state untouched. Cross-session leakage is structurally impossible.

### 3. Multi-agent coordination loses 95% of the work

A subagent runs for 6 hours, generates rich understanding, then compresses it into 200 chars of summary text. The main agent reads the summary, has to guess at everything underneath.

Chronicle lets agents **share chunks directly**. Subagents return chunk IDs, not summaries. The main agent can drill in on any finding to see full evidence.

### 4. Failures that can't be debugged

When an agent does something weird, you currently get a 60k-token transcript and a vibe-based investigation.

Chronicle gives every chunk a `source` field, audit log, and (optionally) counterfactual importance scores. **You see exactly which chunk influenced which decision.**

## Documentation

- [Design](docs/DESIGN.md) — full architecture and rationale
- [Roadmap](docs/ROADMAP.md) — what's shipped, what's next
- [Adapters](docs/ADAPTERS.md) — integrating with Anthropic, OpenAI, LangGraph, hermes-agent
- [Examples](examples/) — runnable demos

## Status

**Alpha.** API is still moving. Core store + query + render + Anthropic adapter are usable. We're tracking real-world integration with hermes-agent as the first reference adopter.

## License

Apache 2.0.
