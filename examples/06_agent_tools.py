"""06 — Agent self-management via tool calls.

Demonstrates the v0.2 agentic surface. An agent gets the same Chronicle
operations the human-side library has, exposed as Anthropic / OpenAI tool
schemas. Here we *simulate* the model: it inspects its own context,
notices duplicate memory recalls, and calls dedup.

Real integration looks like:

    from chronicle.tools import anthropic_tools, run_tool

    response = anthropic.messages.create(
        ...,
        tools=anthropic_tools(),     # offer Chronicle tools to the model
        messages=store.render_anthropic()["messages"],
    )

    for block in response.content:
        if block.type == "tool_use" and block.name.startswith("context_"):
            tool_result = run_tool(store, block.name, block.input)
            # ...feed tool_result back into the next turn

This example just shows the deterministic round-trip — no API key needed.
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkType, ContextStore, anthropic_tools, run_tool


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="agent_tools")

    # Seed: triplicated memory recalls + some conversation.
    for _ in range(3):
        store.append(
            type=ChunkType.MEMORY_RECALL,
            payload={"text": "User prefers Python."},
        )
    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "What language?"})

    print("=== 1. The tools the agent can call ===")
    for t in anthropic_tools():
        print(f"  - {t['name']}: {t['description'][:70]}…")

    print("\n=== 2. Agent calls context_inspect (simulated) ===")
    snap = run_tool(store, "context_inspect", {})
    print(json.dumps({"duplicates": snap["duplicates"]}, indent=2))

    print("\n=== 3. Agent calls context_dedup (simulated) ===")
    out = run_tool(store, "context_dedup", {"chunk_type": "memory_recall"})
    print(json.dumps(out, indent=2))

    print("\n=== 4. Inspect again — duplicates gone ===")
    snap2 = run_tool(store, "context_inspect", {})
    print(json.dumps({"duplicates": snap2["duplicates"], "by_state": snap2["by_state"]}, indent=2))


if __name__ == "__main__":
    main()
