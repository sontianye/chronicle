"""Anthropic Messages API adapter.

Translates a Chronicle store (or pre-rendered layers) to the request shape
the Anthropic Messages API expects:

    {
      "system": "...",                # plain text or list of blocks
      "messages": [
        {"role": "user", "content": [...]},
        {"role": "assistant", "content": [...]},
        ...
      ]
    }

Tool use: ChunkType.TOOL_CALL renders as a `tool_use` content block on
an assistant message. ChunkType.TOOL_RESULT renders as a `tool_result`
block on the *user* message that follows (per Anthropic's convention).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..chunk import Chunk, ChunkType, Role
from ..render import render_layers


@dataclass
class AnthropicRequest:
    """Plain-data payload for the Anthropic Messages API."""

    system: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    cache_keys: dict[str, str]
    tokens: int

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"messages": self.messages}
        if self.system:
            out["system"] = self.system
        return out


# -- public ---------------------------------------------------------------


def to_anthropic_messages(
    store_or_layers,
    *,
    max_tokens: int | None = None,
    active_tail_turns: int = 6,
    cache_breakpoints: bool = True,
) -> AnthropicRequest:
    """Render a Chronicle store to an Anthropic Messages payload.

    Args:
        store_or_layers: a ContextStore or a list of RenderedLayer.
        max_tokens: optional budget passed through to the renderer.
        active_tail_turns: how many trailing turns belong to the volatile
            tail.
        cache_breakpoints: if True, attach Anthropic prompt-cache control
            (`{"type": "ephemeral"}`) at stable-prefix boundaries.
    """
    if isinstance(store_or_layers, list):
        layers = store_or_layers
    else:
        layers = render_layers(
            store_or_layers,
            active_tail_turns=active_tail_turns,
            max_tokens=max_tokens,
        )

    system_blocks: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []

    # System layers — system_directive + tool_schema + constraint +
    # skill_definition + memory_recall — go into the `system` field as
    # text blocks. The last block in the stable prefix gets a cache
    # breakpoint marker.
    system_layer_names = (
        "system_directive",
        "tool_schema",
        "constraint",
        "skill_definition",
        "memory_recall",
    )

    last_stable_block: dict[str, Any] | None = None
    for L in layers:
        if L.name not in system_layer_names or L.is_empty():
            continue
        for c in L.chunks:
            block = _to_system_block(c)
            system_blocks.append(block)
            last_stable_block = block

    if cache_breakpoints and last_stable_block is not None:
        last_stable_block["cache_control"] = {"type": "ephemeral"}

    # History + fold_marker + active_tail get folded together into the
    # `messages` array, in turn order. Tool-use pairing is honoured.
    convo_chunks: list[Chunk] = []
    for L in layers:
        if L.name in ("history", "fold_marker", "active_tail") and L.chunks:
            convo_chunks.extend(L.chunks)
    convo_chunks.sort(key=lambda c: c.turn)

    messages = _convo_to_messages(convo_chunks)

    return AnthropicRequest(
        system=system_blocks,
        messages=messages,
        cache_keys={L.name: L.cache_key for L in layers},
        tokens=sum(L.tokens for L in layers),
    )


# -- internals ------------------------------------------------------------


def _to_system_block(chunk: Chunk) -> dict[str, Any]:
    """Render a single stable-prefix chunk as a system text block."""
    p = chunk.payload
    if chunk.type is ChunkType.SYSTEM_DIRECTIVE:
        text = p.get("text", "")
    elif chunk.type is ChunkType.TOOL_SCHEMA:
        # We don't emit Anthropic `tools` here (that's a separate field on
        # the API request). We surface tool schemas as descriptive text so
        # they're at least visible. Hosts that want native tools should
        # filter these chunks out and pass them via the API's `tools=`.
        text = "Tool: " + json.dumps(p, ensure_ascii=False)
    elif chunk.type is ChunkType.CONSTRAINT:
        sev = p.get("severity", "soft")
        text = f"[CONSTRAINT/{sev}] {p.get('text', '')}"
    elif chunk.type is ChunkType.SKILL_DEFINITION:
        text = f"[SKILL] {p.get('name', '')}: {p.get('description', '')}"
    elif chunk.type is ChunkType.MEMORY_RECALL:
        text = f"[MEMORY] {p.get('text', '')}"
    else:
        text = json.dumps(p, ensure_ascii=False)

    return {"type": "text", "text": text}


def _convo_to_messages(chunks: list[Chunk]) -> list[dict[str, Any]]:
    """Group conversational chunks into Anthropic message turns.

    Rules:
    - USER_MESSAGE → user message with text block.
    - ASSISTANT_MESSAGE / TOOL_CALL → assistant message; consecutive
      assistant chunks merge into one message with multiple blocks.
    - TOOL_RESULT → user message with a tool_result block.
    - FOLD_MARKER, COMPACTION_SUMMARY → user message with a synthetic
      text block ([FOLD] ...).
    """
    out: list[dict[str, Any]] = []

    def push(role: str, block: dict[str, Any]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].append(block)
        else:
            out.append({"role": role, "content": [block]})

    for c in chunks:
        if c.type is ChunkType.USER_MESSAGE:
            push("user", {"type": "text", "text": c.payload.get("text", "")})
        elif c.type is ChunkType.ASSISTANT_MESSAGE:
            push("assistant", {"type": "text", "text": c.payload.get("text", "")})
        elif c.type is ChunkType.TOOL_CALL:
            push(
                "assistant",
                {
                    "type": "tool_use",
                    "id": c.id,
                    "name": c.payload.get("name", ""),
                    "input": c.payload.get("arguments", {}),
                },
            )
        elif c.type is ChunkType.TOOL_RESULT:
            push(
                "user",
                {
                    "type": "tool_result",
                    "tool_use_id": c.parent_id or "",
                    "content": _stringify(c.payload.get("result", c.payload)),
                    **({"is_error": True} if c.payload.get("is_error") else {}),
                },
            )
        elif c.type is ChunkType.FOLD_MARKER:
            push(
                "user",
                {
                    "type": "text",
                    "text": (
                        f"[FOLD: {c.payload.get('n_turns', 0)} turns, "
                        f"{c.payload.get('tokens_reclaimed', 0)} tokens] "
                        f"{c.payload.get('summary', '')}"
                    ),
                },
            )
        elif c.type is ChunkType.COMPACTION_SUMMARY:
            push(
                "user",
                {
                    "type": "text",
                    "text": f"[COMPACTED] {c.payload.get('summary', '')}",
                },
            )
        elif c.type is ChunkType.SUBAGENT_REPORT:
            role = "user" if c.role is Role.USER else "assistant"
            push(role, {"type": "text", "text": c.payload.get("text", "")})
        elif c.type is ChunkType.FINDING:
            push(
                "user",
                {
                    "type": "text",
                    "text": f"[FINDING] {c.payload.get('text', '')}",
                },
            )
        elif c.type is ChunkType.TODO_STATE:
            push(
                "user",
                {
                    "type": "text",
                    "text": f"[TODO] {json.dumps(c.payload, ensure_ascii=False)}",
                },
            )
        # SYSTEM_DIRECTIVE, etc. shouldn't appear here — they're filtered
        # to the system layer.

    return out


def _stringify(v: Any) -> str:
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False)


__all__ = ["AnthropicRequest", "to_anthropic_messages"]
