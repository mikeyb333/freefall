"""Approvals the Harness can answer: a mirror of every safety question.

When the safety gate asks before a risky line (sending, deleting, paying, a
password, a terminal command), the app shows its pill. This mirror also
writes the question to `~/.freefall/approvals/<id>.json`, so the Harness can
put it in front of the person, speak it on a call and take their answer. The
Harness answers by writing `<id>.answer.json` (`{"approved": true|false}`).
Whichever answer comes first, the app's or the file's, wins; both files go
when the question ends, answered or not.

The folder is the user's alone (0700). Freefall never approves anything
itself: a question nobody answers is a refusal, as before.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any

POLL_S = 0.25


def approvals_dir() -> Path:
    d = Path.home() / ".freefall" / "approvals"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _write_atomic(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def read_answer(path: Path) -> bool | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    approved = data.get("approved") if isinstance(data, dict) else None
    return approved if isinstance(approved, bool) else None


@contextlib.asynccontextmanager
async def mirror(session: Any, key: str, summary: str, timeout_s: float, task: str = ""):
    """Write the question while the block runs and resolve `key` on the
    session when the Harness answers."""
    d = approvals_dir()
    ask = d / f"{key}.json"
    answer = d / f"{key}.answer.json"
    now = time.time()
    try:
        _write_atomic(ask, {"id": key, "summary": summary, "task": task, "asked_at": now, "expires_at": now + timeout_s})
    except OSError:
        yield
        return

    async def watch() -> None:
        while True:
            await asyncio.sleep(POLL_S)
            got = read_answer(answer)
            if got is not None:
                session.resolve(key, got)
                return

    watcher = asyncio.ensure_future(watch())
    try:
        yield
    finally:
        watcher.cancel()
        for p in (ask, answer):
            with contextlib.suppress(OSError):
                p.unlink()
