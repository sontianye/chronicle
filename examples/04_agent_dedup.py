"""04 — Agent self-dedup.

Shows the agentic-surface use case: an agent calls store.inspect() to
notice it has duplicate memory recalls, then store.dedup() to compact
its own working memory.
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkType, ContextStore


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="dedup_demo")

    # Three identical memory recalls (e.g. injected by different sub-agents).
    for _ in range(3):
        store.append(
            type=ChunkType.MEMORY_RECALL,
            payload={"text": "User prefers Python over Ruby."},
        )

    # Plus a normal conversation.
    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "What language?"})

    print("=== Inspect: duplicates spotted ===")
    print(json.dumps(store.inspect()["duplicates"], indent=2))

    print("\n=== Dedup result ===")
    print(json.dumps(store.dedup(chunk_type=ChunkType.MEMORY_RECALL), indent=2))

    print("\n=== Inspect after dedup ===")
    print(json.dumps(store.inspect()["by_state"], indent=2))


if __name__ == "__main__":
    main()
