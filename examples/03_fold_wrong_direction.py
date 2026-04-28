"""03 — Folding a wrong direction.

Simulates a long session where an early branch turned out to be a wrong
direction the user explicitly disowned. Folding turns the bad range into
a single FOLD_MARKER so the renderer no longer pays the token cost — but
the original chunks remain queryable in state=folded for audit.

The fold guard rail (DESIGN.md) refuses to fold the active tail (the
last few turns), because folding what the model just saw would invalidate
its most recent context window. So we leave plenty of fresh tail.
"""

import json
import tempfile
from pathlib import Path

from chronicle import ChunkState, ChunkType, ContextStore


def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    store = ContextStore.open(tmp / "session.db", session_id="fold_demo")

    # 1) Real opening turn.
    store.append(type=ChunkType.USER_MESSAGE, payload={"text": "Build me auth."})
    store.append(type=ChunkType.ASSISTANT_MESSAGE, payload={"text": "Let's use JWT."})

    # 2) The wrong direction we'll fold later.
    wrong_ids = []
    for i in range(5):
        wrong_ids.append(
            store.append(
                type=ChunkType.ASSISTANT_MESSAGE,
                payload={"text": f"deep JWT discussion turn {i}"},
            ).id
        )

    # 3) User reverses course.
    store.append(
        type=ChunkType.USER_MESSAGE,
        payload={"text": "no actually use sessions, ditch JWT."},
    )

    # 4) Plenty of fresh "tail" turns AFTER the wrong branch so that the
    #    fold range is no longer inside the active tail.
    for i in range(8):
        store.append(type=ChunkType.USER_MESSAGE, payload={"text": f"follow-up question {i}"})
        store.append(
            type=ChunkType.ASSISTANT_MESSAGE,
            payload={"text": f"answer to follow-up {i}"},
        )

    print(f"Tokens before fold: {store.inspect()['total_tokens']}")

    marker = store.fold(
        wrong_ids,
        summary="Earlier branch explored JWT; user reversed course.",
        reason="user explicitly redirected away from JWT",
    )
    print(f"Created fold marker: {marker.id}")
    print(f"Tokens after fold:  {store.inspect()['total_tokens']}")

    # The wrong chunks are still queryable in state=folded.
    folded = store.query.state(ChunkState.FOLDED).fetch()
    print(f"Folded chunks recoverable: {len(folded)}")

    print("\n=== Render with FOLD_MARKER inline ===")
    print(json.dumps(store.render_anthropic(), indent=2))


if __name__ == "__main__":
    main()
