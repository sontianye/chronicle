# Contributing to Chronicle

Thanks for taking a look. Chronicle is alpha and the API is moving — expect
sharp edges and welcome questions.

## Setup

Chronicle uses [`uv`](https://github.com/astral-sh/uv) for dependency and venv
management.

```bash
git clone https://github.com/sontianye/chronicle.git
cd chronicle
uv sync                     # creates .venv and installs dev deps
uv run pytest               # 29 tests should pass
uv run python examples/01_quickstart.py
```

## Project layout

```
chronicle/                  Library source
├── chunk.py                Data model: Chunk, ChunkType, ChunkState, Role
├── store.py                ContextStore — SQLite + JSONL append log
├── query.py                ContextQuery — fluent read DSL
├── render.py               Layered renderer + cache_key
├── inspect.py              Agentic surface (inspect/audit/dedup/explain)
├── ulid.py                 Tiny ULID generator (stdlib only)
└── adapters/
    ├── anthropic.py        Anthropic Messages format
    └── openai.py           OpenAI Chat Completions format

docs/                       Design / Roadmap / Pitch
examples/                   Five runnable demos
tests/                      pytest suite
```

## Running checks

```bash
uv run pytest               # tests
uv run ruff check .         # lint
uv run ruff format .        # format
uv run mypy                 # types
```

## Sending a PR

1. Open an issue first for non-trivial changes — Chronicle has strong design
   opinions (DESIGN.md) and we'd rather align early.
2. Keep PRs small and focused.
3. New features need tests + an example or doc snippet.
4. Touching a public API? Update CHANGELOG.md.
5. Run `uv run pytest && uv run ruff check .` before pushing.

## Design principles (cheat sheet)

- **Append-only by default.** Mutations are state transitions, not
  destructive overwrites.
- **Cache-prefix friendly.** Render layers are ordered stable → volatile.
- **Agent-operable.** Anything the runtime can do, the agent should be
  able to do as a tool.
- **Stdlib only in core.** Adapters are optional extras.
- **Session-isolated by default.** Cross-session leakage must be explicit.

## License

Apache 2.0. By contributing you agree your contribution will be licensed
the same way.
