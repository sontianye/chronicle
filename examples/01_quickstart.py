"""01 — Quick start.

The smallest possible Chronicle program: open a store, append a few
chunks, render to Anthropic, dump the inspect snapshot.

    python examples/01_quickstart.py
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkType, ContextStore


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="quickstart")

    store.append(
        type=ChunkType.SYSTEM_DIRECTIVE,
        payload={"text": "You are a helpful assistant."},
    )
    store.append(
        type=ChunkType.CONSTRAINT,
        payload={"text": "Never use JWT.", "severity": "hard"},
    )
    store.append(
        type=ChunkType.USER_MESSAGE,
        payload={"text": "Help me build auth."},
    )
    store.append(
        type=ChunkType.ASSISTANT_MESSAGE,
        payload={"text": "Sure — let's start with sessions."},
    )

    print("=== Anthropic Messages payload ===")
    print(json.dumps(store.render_anthropic(), indent=2))

    print("\n=== Inspect snapshot ===")
    print(json.dumps(store.inspect(), indent=2))


if __name__ == "__main__":
    main()
