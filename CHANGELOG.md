# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/) post-1.0.

## [Unreleased]

## [0.2.0] — 2026-04-28

The agentic surface lands. The agent itself can now call inspect / dedup /
fold / audit / restore / view / explain / query as model-native tools.

### Added
- `chronicle.tools` package with model-agnostic `ToolDefinition`s.
- `anthropic_tools()` / `openai_tools()` exporters — drop straight into the
  `tools=` field of either provider.
- `run_tool(store, name, arguments)` dispatcher: returns plain
  JSON-serialisable data, errors come back as `{"error": "..."}` rather
  than exceptions so an agent loop won't die mid-turn.
- 8 agent tools: `context_inspect`, `context_view`, `context_audit`,
  `context_dedup`, `context_fold`, `context_restore`, `context_explain`,
  `context_query`.
- `examples/06_agent_tools.py` — simulated agent self-management round trip.
- Tests covering schemas + dispatch + error paths.
- JSONL crash-recovery `ContextStore.replay()` (was a v0.1 TODO; landed early).
- GitHub Actions CI: pytest matrix (Py 3.9/3.11/3.13 × ubuntu/macos),
  ruff check + format, mypy.

## [0.1.0] — 2026-04-28

Initial alpha release. The smallest thing that proves the concept.

### Added
- `Chunk` data model with 14 chunk types and 4 lifecycle states.
- `ContextStore` (SQLite + JSONL append log) with `append`, `archive`, `fold`,
  `supersede`, `restore` and tool-pair cascading.
- `ContextQuery` fluent DSL: `types / state / roles / turn_range / parent /
  threads / order_by / limit / offset / count / first / fetch / ids`.
- 8-layer renderer (`render_layers`) with stable-to-volatile ordering and
  per-layer `cache_key` for prompt-cache verification.
- Anthropic Messages adapter — `tool_use` / `tool_result` blocks, optional
  cache breakpoint on the stable prefix.
- OpenAI Chat Completions adapter — `tool_calls` / `role: tool` pairing.
- Agentic surface: `inspect / view / audit / dedup / explain` exposed as
  `ContextStore` methods.
- 5 runnable examples and 29 unit tests (store / query / render / inspect).
- `pyproject.toml` for `uv` (zero runtime deps; `dev` group for tooling).

### Notes
- API may break between minor versions until 1.0.
- JSONL `events.jsonl` is written but full crash-recovery replay is not yet
  implemented.
