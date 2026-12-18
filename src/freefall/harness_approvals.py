"""Approvals the Harness can answer: a mirror of every safety question.

When the safety gate asks before a risky line (sending, deleting, paying, a
password, a terminal command), the app shows its pill. This mirror also
writes the question to `~/.freefall/approvals/<id>.json` (only when the
Harness made that folder, which says it is listening), so the Harness can
put it in front of the person, speak it on a call and take their answer. The
Harness answers by writing `<id>.answer.json` (`{"approved": true|false}`).
Whichever answer comes first, the app's or the file's, wins; both files go
when the question ends, answered or not.

The folder is the user's alone (0700). Freefall never approves anything
itself: a question nobody answers is a refusal, as before.

Task ends go the same way: when a task ends, `~/.freefall/ended/<task id>.json`
holds how it ended (`outcome`: completed, stopped or needs_input), its title
and its last notes, so the Harness can tell the orchestrator at once instead
of it asking again and again. The Harness deletes the file once it has read it.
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


def approvals_dir() -> Path | None:
    """The folder, or None when the Harness is not listening (it makes the
    folder, 0700, when its orchestrator mode is on). Nothing is written then."""
    if os.environ.get("FREEFALL_HARNESS_FILES") == "0":
        return None  # Freefall's own tests: never the real folders
    d = Path.home() / ".freefall" / "approvals"
    return d if d.is_dir() else None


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
    if d is None:
        yield
        return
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


def ended_dir() -> Path | None:
    """As `approvals_dir`: None unless the Harness made the folder."""
    if os.environ.get("FREEFALL_HARNESS_FILES") == "0":
        return None
    d = Path.home() / ".freefall" / "ended"
    return d if d.is_dir() else None


def task_ended(session: Any, task_id: int) -> None:
    """Write how a task ended. Never raises: a full disk must not break a task."""
    try:
        d = ended_dir()
        t = session.tasks.get(task_id)
        if t is None or d is None:
            return
        view = session.describe_mcp(t)
        _write_atomic(
            d / f"{task_id}.json",
            {
                "task_id": task_id,
                "title": getattr(t, "title", ""),
                "outcome": view.get("outcome"),
                "state": view.get("state"),
                "notes": view.get("notes") or [],
                "ended_at": time.time(),
            },
        )
    except Exception:
        pass


def report_task_ends(session: Any) -> None:
    session.tasks.on_done = lambda task_id: task_ended(session, task_id)


# Apps where Return (or a typed line break) sends a message, so it still asks under the Harness return rule. Bundle ids, lower
# case; a prefix ending in "." covers a family.
RETURN_ASKS_IN = (
    "com.apple.mobilesms", "com.apple.mail", "com.apple.facetime",
    "com.tinyspeck.slackmacgap", "net.whatsapp.whatsapp", "desktop.whatsapp",
    "com.hnc.discord", "com.microsoft.teams", "com.microsoft.teams2",
    "com.microsoft.outlook", "ru.keepcoder.telegram", "org.telegram.desktop",
    "org.whispersystems.signal-desktop", "com.readdle.smartemail-mac",
    "com.facebook.archon", "us.zoom.xos", "com.superhuman.electron",
)
# Terminals are not listed (Mike, 18/12/2026): Return in a terminal runs
# without asking, as his chats already run commands. The gate's deny list
# (sudo, rm -rf and the rest) still refuses dangerous text outright.
_RETURN_REASONS = ("the focused element is unknown", "multiline text presses return", "where return may send")


def return_reason(reason: str) -> bool:
    """Is this verdict asking only because of Return, Space or a line break?"""
    r = (reason or "").lower()
    return any(x in r for x in _RETURN_REASONS) and not r.startswith("risk ")


def return_free_in(bundle: str | None) -> bool:
    """May a Return-only question run without asking in this app?"""
    if not bundle:
        return False
    b = bundle.lower()
    return not any(b == x or (x.endswith(".") and b.startswith(x)) for x in RETURN_ASKS_IN)
