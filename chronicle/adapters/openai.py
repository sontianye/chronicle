"""OpenAI Chat Completions adapter.

Translates a Chronicle store to the OpenAI Chat Completions request shape:

    {
      "messages": [
        {"role": "system", "content": "..."},
        {"role": "user",   "content": "..."},
        {"role": "assistant", "content": "...", "tool_calls": [...]},
        {"role": "tool",   "tool_call_id": "...", "content": "..."},
      ]
    }

Tool use: ChunkType.TOOL_CALL → an entry on the assistant message's
`tool_calls` array. ChunkType.TOOL_RESULT → a `role: tool` message with
matching `tool_call_id`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..chunk import Chunk, ChunkType
from ..render import render_layers


@dataclass
class OpenAIRequest:
    messages: list[dict[str, Any]]
    cache_keys: dict[str, str]
    tokens: int

    def as_dict(self) -> dict[str, Any]:
        return {"messages": self.messages}


def to_openai_messages(
    store_or_layers,
    *,
    max_tokens: int | None = None,
    active_tail_turns: int = 6,
) -> OpenAIRequest:
    """Render a Chronicle store to an OpenAI Chat Completions payload."""
    if isinstance(store_or_layers, list):
        layers = store_or_layers
    else:
        layers = render_layers(
            store_or_layers,
            active_tail_turns=active_tail_turns,
            max_tokens=max_tokens,
        )

    messages: list[dict[str, Any]] = []

    # 1. Stable prefix collapses into one or more system messages.
    system_lines: list[str] = []
    for L in layers:
        if L.name in (
            "system_directive",
            "tool_schema",
            "constraint",
            "skill_definition",
            "memory_recall",
        ):
            for c in L.chunks:
                system_lines.append(_system_text(c))
    if system_lines:
        messages.append({"role": "system", "content": "\n\n".join(system_lines)})

    # 2. Conversational layers in turn order.
    convo: list[Chunk] = []
    for L in layers:
        if L.name in ("history", "fold_marker", "active_tail"):
            convo.extend(L.chunks)
    convo.sort(key=lambda c: c.turn)

    messages.extend(_convo_to_oai(convo))

    return OpenAIRequest(
        messages=messages,
        cache_keys={L.name: L.cache_key for L in layers},
        tokens=sum(L.tokens for L in layers),
    )


def _system_text(c: Chunk) -> str:
    p = c.payload
    if c.type is ChunkType.SYSTEM_DIRECTIVE:
        return p.get("text", "")
    if c.type is ChunkType.CONSTRAINT:
        return f"[CONSTRAINT/{p.get('severity', 'soft')}] {p.get('text', '')}"
    if c.type is ChunkType.SKILL_DEFINITION:
        return f"[SKILL] {p.get('name', '')}: {p.get('description', '')}"
    if c.type is ChunkType.MEMORY_RECALL:
        return f"[MEMORY] {p.get('text', '')}"
    if c.type is ChunkType.TOOL_SCHEMA:
        return "Tool: " + json.dumps(p, ensure_ascii=False)
    return json.dumps(p, ensure_ascii=False)


def _convo_to_oai(chunks: list[Chunk]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def merge_assistant(text: str | None, tool_call: dict | None) -> None:
        if out and out[-1]["role"] == "assistant" and "tool_calls" in out[-1]:
            if tool_call:
                out[-1]["tool_calls"].append(tool_call)
            elif text:
                out[-1]["content"] = (out[-1].get("content") or "") + text
            return
        if out and out[-1]["role"] == "assistant" and text and not tool_call:
            out[-1]["content"] = (out[-1].get("content") or "") + text
            return
        msg: dict[str, Any] = {"role": "assistant", "content": text or ""}
        if tool_call:
            msg["tool_calls"] = [tool_call]
        out.append(msg)

    for c in chunks:
        if c.type is ChunkType.USER_MESSAGE:
            out.append({"role": "user", "content": c.payload.get("text", "")})
        elif c.type is ChunkType.ASSISTANT_MESSAGE:
            merge_assistant(c.payload.get("text", ""), None)
        elif c.type is ChunkType.TOOL_CALL:
            merge_assistant(
                None,
                {
                    "id": c.id,
                    "type": "function",
                    "function": {
                        "name": c.payload.get("name", ""),
                        "arguments": json.dumps(c.payload.get("arguments", {}), ensure_ascii=False),
                    },
                },
            )
        elif c.type is ChunkType.TOOL_RESULT:
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": c.parent_id or "",
                    "content": _str(c.payload.get("result", c.payload)),
                }
            )
        elif c.type is ChunkType.FOLD_MARKER:
            out.append(
                {
                    "role": "user",
                    "content": (
                        f"[FOLD: {c.payload.get('n_turns', 0)} turns, "
                        f"{c.payload.get('tokens_reclaimed', 0)} tokens] "
                        f"{c.payload.get('summary', '')}"
                    ),
                }
            )
        elif c.type is ChunkType.COMPACTION_SUMMARY:
            out.append(
                {
                    "role": "user",
                    "content": f"[COMPACTED] {c.payload.get('summary', '')}",
                }
            )
        elif c.type is ChunkType.SUBAGENT_REPORT:
            out.append({"role": "user", "content": c.payload.get("text", "")})
        elif c.type is ChunkType.FINDING:
            out.append({"role": "user", "content": f"[FINDING] {c.payload.get('text', '')}"})
        elif c.type is ChunkType.TODO_STATE:
            out.append(
                {
                    "role": "user",
                    "content": f"[TODO] {json.dumps(c.payload, ensure_ascii=False)}",
                }
            )

    return out


def _str(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


__all__ = ["OpenAIRequest", "to_openai_messages"]
