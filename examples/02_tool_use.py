"""02 — Tool-use round trip.

Demonstrates pairing of TOOL_CALL ↔ TOOL_RESULT, and how Chronicle's
adapters emit the right wire format for both Anthropic (tool_use blocks)
and OpenAI (tool_calls + role=tool).
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkType, ContextStore


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="tools")

    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "Tokyo weather?"})

    call = store.append(
        type=ChunkType.TOOL_CALL,
        payload={"name": "weather", "arguments": {"city": "Tokyo"}},
    )

    store.append(
        type=ChunkType.TOOL_RESULT,
        parent_id=call.id,
        payload={"result": "23C, sunny"},
    )

    store.append(
        type=ChunkType.ASSISTANT_MESSAGE,
        payload={"text": "It's 23C and sunny in Tokyo."},
    )

    print("=== Anthropic ===")
    print(json.dumps(store.render_anthropic(), indent=2))

    print("\n=== OpenAI ===")
    print(json.dumps(store.render_openai(), indent=2))


if __name__ == "__main__":
    main()
