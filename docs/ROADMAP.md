# Roadmap

## v0.1 — Foundation (this sprint)

The smallest thing that proves the concept and is usable today.

- [x] Project scaffolding, license, README, design doc
- [ ] `Chunk` data model with all v0 types
- [ ] SQLite-backed `ContextStore` (append, archive, fold, supersede, restore)
- [ ] JSONL append log + crash recovery
- [ ] `ContextQuery` fluent DSL
- [ ] Layered renderer with cache-key tracking
- [ ] Anthropic adapter (priority: this is the most-used target today)
- [ ] OpenAI Chat Completions adapter
- [ ] Audit log API
- [ ] Five working examples
- [ ] Unit tests for store, query, render, fold, audit
- [ ] Published to PyPI as `chronicle-context`

**Definition of done:** A user can `pip install chronicle-context`, write a 30-line script that builds a context store, fold a range, query results, render to Anthropic, and audit any chunk.

## v0.2 — The agentic surface

Make Chronicle's value visible by exposing it to the agent itself.

- [ ] Agent-callable tool wrappers (`context_inspect`, `context_dedup`, `context_fold`, `context_view`, `context_audit`, `context_explain`)
- [ ] OpenAI tool-call schema export (`chronicle.tools.openai_schemas`)
- [ ] Anthropic tool-use schema export (`chronicle.tools.anthropic_schemas`)
- [ ] Demo: long-session deduplication driven by the agent itself
- [ ] Demo: agent folds a wrong direction after user feedback
- [ ] Demo: agent audits its own previous turn

**Definition of done:** A short demo video where an agent uses these tools to manage its own context. This is the "aha" moment for adopters.

## v0.3 — Reference integration: hermes-agent

Prove Chronicle works in a real, complex agent runtime.

- [ ] `chronicle.adapters.hermes` package
- [ ] Two-track integration first: Chronicle mirrors hermes's existing message array, no behavior change
- [ ] Implement `/context` slash command via Chronicle (closes the long-standing UX gap)
- [ ] Migrate hermes compaction to Chronicle mutations
- [ ] Migrate hermes fold (when it lands) to Chronicle
- [ ] Performance benchmarks on hermes long sessions

**Definition of done:** Hermes-agent runs on Chronicle as the reference adopter. Our PR lands or sets the baseline for one.

## v0.4 — Multi-agent / shared context

The "subagent returns chunks, not summaries" story.

- [ ] Namespaced chunks within a session
- [ ] Subagent context isolation + selective sharing
- [ ] Cross-agent reference resolution (chunk IDs as the protocol)
- [ ] Demo: two agents collaborating on the same chunk store

**Definition of done:** A demo of two agents researching different aspects of a problem, writing into shared Chronicle, and a third agent synthesizing without prompt round-tripping.

## v0.5 — Importance and counterfactual

Add the data-driven layer.

- [ ] Importance heuristics by chunk type and recency
- [ ] Optional counterfactual ablation sampler (off by default, runs async)
- [ ] Importance-aware rendering (drop low-importance under budget pressure)
- [ ] `context_explain` returns importance scores per chunk

**Definition of done:** An adopter can run with importance scoring on, observe meaningful differences in render decisions, and audit them.

## v1.0 — Stable API

- [ ] Frozen public API
- [ ] Schema migration tool
- [ ] Performance test matrix
- [ ] Production-grade documentation
- [ ] At least three external adopters

## Beyond v1.0

- LangGraph adapter
- OpenAI Swarm adapter
- Letta adapter
- Encrypted-at-rest backend (SQLCipher)
- Distributed multi-process store (for gateway / multi-tenant deployments)
- Web UI for inspecting a Chronicle store (the killer "show me my agent's brain" tool)
- Plugin system for custom ChunkTypes and Renderers

## Non-goals (will not do)

- Chronicle will not become an agent framework
- Chronicle will not embed a model client
- Chronicle will not own long-term memory (vector DB territory)
- Chronicle will not enforce a specific prompt style; rendering is mechanical
