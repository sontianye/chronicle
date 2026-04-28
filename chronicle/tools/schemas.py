"""JSON-schema definitions for the agent-callable Chronicle tools.

These are model-agnostic ToolDefinitions. Provider-specific exporters
(`anthropic_tools` / `openai_tools`) wrap them in the right envelope.

Naming convention: `context_*` matches the names DESIGN.md uses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolDefinition:
    """One agent-callable tool, model-agnostic."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema for `properties`
    required: tuple[str, ...] = ()

    def as_anthropic(self) -> dict[str, Any]:
        """Anthropic tool-use envelope."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": self.parameters,
                "required": list(self.required),
            },
        }

    def as_openai(self) -> dict[str, Any]:
        """OpenAI Chat Completions function-tool envelope."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.parameters,
                    "required": list(self.required),
                },
            },
        }


# ---------------------------------------------------------------------------
# Tool catalogue
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="context_inspect",
        description=(
            "Return a snapshot of your own working memory: total tokens, "
            "chunk count by type/state, duplicate groups, stale chunks, "
            "and the heaviest chunks. Call this when you want to know "
            "what's in your context before deciding to dedup or fold."
        ),
        parameters={
            "stale_after_turns": {
                "type": "integer",
                "description": (
                    "Tool results / memory recalls older than (current_turn "
                    "- this) are marked stale. Default 40."
                ),
                "default": 40,
            }
        },
    ),
    ToolDefinition(
        name="context_view",
        description=(
            "Look up a single chunk by id. Returns the full chunk including "
            "payload. Use after inspect() flagged something interesting."
        ),
        parameters={
            "chunk_id": {
                "type": "string",
                "description": "ULID of the chunk to view.",
            }
        },
        required=("chunk_id",),
    ),
    ToolDefinition(
        name="context_audit",
        description=(
            "Get full provenance for a chunk: parent / children, audit-log "
            "entries, supersede chain. Use this when asked 'why did you do "
            "X' — audit your own decision."
        ),
        parameters={
            "chunk_id": {
                "type": "string",
                "description": "ULID of the chunk to audit.",
            }
        },
        required=("chunk_id",),
    ),
    ToolDefinition(
        name="context_dedup",
        description=(
            "Find duplicate live chunks of idempotent types (memory recalls, "
            "findings, constraints, skill defs, tool schemas, subagent reports) "
            "and supersede the older copies. Conversational chunks are NOT "
            "deduped — two 'thanks' messages are not the same thing. Returns "
            "the groups it merged and tokens reclaimed."
        ),
        parameters={
            "chunk_type": {
                "type": "string",
                "description": (
                    "Optional: restrict to a single type "
                    "(e.g. 'memory_recall'). Default: all idempotent types."
                ),
            },
            "dedup_key": {
                "type": "string",
                "description": (
                    "Optional: match payload['dedup_key'] exactly instead "
                    "of hashing the full payload."
                ),
            },
        },
    ),
    ToolDefinition(
        name="context_fold",
        description=(
            "Fold a contiguous range of chunks into a single FOLD_MARKER "
            "summary chunk. Used when a branch turned out to be a dead end "
            "and shouldn't keep paying token cost. Cache-prefix safe: the "
            "active tail (last few turns) cannot be folded. Folded chunks "
            "are recoverable via context_restore."
        ),
        parameters={
            "chunk_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ULIDs of the chunks to fold.",
            },
            "summary": {
                "type": "string",
                "description": (
                    "One-paragraph summary of what the folded range was about, "
                    "shown in place of the original chunks."
                ),
            },
            "reason": {
                "type": "string",
                "description": "Why these chunks are being folded (audit log).",
            },
        },
        required=("chunk_ids", "summary", "reason"),
    ),
    ToolDefinition(
        name="context_restore",
        description=(
            "Reverse archive / fold / supersede on the given chunks, returning them to live state."
        ),
        parameters={
            "chunk_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ULIDs to restore to live state.",
            },
            "reason": {
                "type": "string",
                "description": "Optional reason for the audit log.",
                "default": "",
            },
        },
        required=("chunk_ids",),
    ),
    ToolDefinition(
        name="context_explain",
        description=(
            "Heuristic explanation of why a particular chunk was produced: "
            "what was visible in working memory at that turn. v0 returns "
            "type-grouped examples; counterfactual importance lands in v0.5."
        ),
        parameters={
            "chunk_id": {
                "type": "string",
                "description": "ULID of the chunk to explain.",
            }
        },
        required=("chunk_id",),
    ),
    ToolDefinition(
        name="context_query",
        description=(
            "Structured query over your own context store. Filter by type, "
            "state, turn range, etc. Returns matching chunk metadata; use "
            "context_view for full payloads."
        ),
        parameters={
            "types": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ChunkType values, e.g. ['user_message'].",
            },
            "states": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Lifecycle states: 'live' / 'archived' / 'folded' / "
                    "'superseded'. Default: ['live']."
                ),
            },
            "min_turn": {"type": "integer"},
            "max_turn": {"type": "integer"},
            "limit": {
                "type": "integer",
                "description": "Cap on results. Default 50.",
                "default": 50,
            },
        },
    ),
    ToolDefinition(
        name="context_search",
        description=(
            "Full-text search over your working memory. Returns chunks whose "
            "payload text matches the query expression. Uses FTS5 BM25 ranking. "
            "Use this when you need to recall something you remember storing "
            "but don't have the chunk_id (e.g. 'find all notes about caching')."
        ),
        parameters={
            "query": {
                "type": "string",
                "description": (
                    "FTS5 match expression. Plain words for AND-match, "
                    "e.g. 'machine learning'. Use OR / NOT / phrase-quotes "
                    "for advanced queries."
                ),
            },
            "types": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional: restrict to these ChunkType values.",
            },
            "states": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional: filter by state. Default: ['live'].",
            },
            "limit": {
                "type": "integer",
                "description": "Max results to return. Default 20.",
                "default": 20,
            },
        },
        required=("query",),
    ),
    ToolDefinition(
        name="context_set_importance",
        description=(
            "Adjust the importance score of one or more chunks. "
            "importance=1.0 pins a chunk so it is never shed from the render budget. "
            "importance=0.0 marks it expendable (first to fold under pressure). "
            "Use this when you decide something is critical to keep — or safe to drop."
        ),
        parameters={
            "chunk_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ULIDs of the chunks to update.",
            },
            "importance": {
                "type": "number",
                "description": "New importance value in [0.0, 1.0].",
            },
            "reason": {
                "type": "string",
                "description": "Optional reason for the audit log.",
                "default": "",
            },
        },
        required=("chunk_ids", "importance"),
    ),
    ToolDefinition(
        name="context_metrics",
        description=(
            "Return runtime metrics for this context session: total tokens, "
            "tokens by render layer, chunk counts by type/state, importance "
            "percentiles, number of pinned chunks, and folded groups. "
            "Use this to understand how much context budget you have left "
            "and what is taking up the most space."
        ),
        parameters={},
    ),
)


def anthropic_tools() -> list[dict[str, Any]]:
    """Return all tools wrapped as Anthropic tool-use definitions."""
    return [t.as_anthropic() for t in TOOL_DEFINITIONS]


def openai_tools() -> list[dict[str, Any]]:
    """Return all tools wrapped as OpenAI function-tool definitions."""
    return [t.as_openai() for t in TOOL_DEFINITIONS]


__all__ = [
    "TOOL_DEFINITIONS",
    "ToolDefinition",
    "anthropic_tools",
    "openai_tools",
]
