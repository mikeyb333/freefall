"""Claude plan provider: plans through the user's own Claude Code CLI.

`claude-plan:<model>` runs the `claude` program the user already installed and
signed in with, so a Claude Pro or Max subscription plans Freefall's steps with
no API key. It is the Claude twin of `chatgpt:` (providers/chatgpt.py).

What it does and does not do:

- It finds `claude` in the usual install folders (or takes an absolute
  FREEFALL_CLAUDE_BIN), owned by root or the user and not writable by others.
  It never installs or downloads it and never reads the user's credentials:
  the CLI signs in by itself. ANTHROPIC_API_KEY and other keys are removed
  from its environment, so the plan pays, never a key.
- Each turn is one fresh, unsaved CLI run (`--no-session-persistence`) with no
  tools at all (`--tools ""`), no MCP servers, no settings files (so no hooks),
  no slash commands, an empty working folder and no CLAUDE.md. The model can
  only write text; that text goes through the same LineParser, safety gate
  and mode as every other provider.
- Start-up costs about a second, so one spare process is kept started and
  waiting on its input. A turn takes the spare and at once starts the next.

Freefall's system text travels at the head of the user message, because the
spare is started before the brain says what the system text is.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

ROLE = (
    "You are the planner inside Freefall, a program that operates the user's Mac. "
    "The user message starts with Freefall's instructions and ends with the current request; "
    "screen images come with it. Answer only in Freefall's command grammar, one command a line, "
    "exactly as the instructions say. Write no other text."
)
INSTALL_HINT = "Claude Code is not installed: get it from claude.com/code, then run `claude` once to sign in."
SIGN_IN_HINT = "Run `claude` in Terminal and sign in with your Claude account."
KEEP_ENV = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL", "CLAUDE_CODE_OAUTH_TOKEN")


def _safe_owner(path: Path) -> bool:
    try:
        st = path.stat()
    except OSError:
        return False
    return st.st_uid in (0, os.getuid()) and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def trusted_executable(path: str | Path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        return None
    try:
        real = p.resolve(strict=True)
    except OSError:
        return None
    if not real.is_file() or not os.access(real, os.X_OK):
        return None
    if not (_safe_owner(real) and _safe_owner(real.parent)):
        return None
    return str(p)


def find_claude(home: Path | None = None) -> str | None:
    home = home or Path.home()
    named = os.environ.get("FREEFALL_CLAUDE_BIN", "").strip()
    if named:
        return trusted_executable(named)
    for d in (home / ".local" / "bin", home / ".claude" / "local", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        hit = trusted_executable(d / "claude")
        if hit:
            return hit
    return None


def child_env(home: Path | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in KEEP_ENV if os.environ.get(k)}
    env.setdefault("HOME", str(home or Path.home()))
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    # No thinking: a step must come back in seconds.
    env["MAX_THINKING_TOKENS"] = "0"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def launch_argv(claude: str, model: str) -> list[str]:
    return [
        claude, "-p", "--no-session-persistence",
        "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--include-partial-messages",
        "--model", model,
        "--tools", "",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--setting-sources", "",
        "--disable-slash-commands",
        "--exclude-dynamic-system-prompt-sections",
        "--system-prompt", ROLE,
    ]


def build_message(messages: Sequence[Message], images: Sequence[Frame]) -> dict:
    """One stream-json user message: Freefall's system text, the conversation,
    then the frames. Images go inline as base64, never to disk."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    text = text or "Look at the screen and choose the next commands."
    blocks: list[dict] = [{"type": "text", "text": f"<freefall-instructions>\n{system}\n</freefall-instructions>"}]
    for f in images:
        if f.label:
            blocks.append({"type": "text", "text": f.label})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}})
    blocks.append({"type": "text", "text": text})
    return {"type": "user", "message": {"role": "user", "content": blocks}}


class _Spares:
    """One waiting CLI process per argv, started ahead of the turn that needs it."""

    def __init__(self) -> None:
        self.waiting: dict[tuple[str, ...], asyncio.subprocess.Process] = {}
        self.workdir = tempfile.mkdtemp(prefix="freefall-claude-")
        atexit.register(self.kill_all)

    async def spawn(self, argv: list[str]) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.workdir,
            env=child_env(),
            limit=16 << 20,
        )

    async def take(self, argv: list[str]) -> asyncio.subprocess.Process:
        key = tuple(argv)
        proc = self.waiting.pop(key, None)
        if proc is None or proc.returncode is not None:
            proc = await self.spawn(argv)
        return proc

    async def refill(self, argv: list[str]) -> None:
        key = tuple(argv)
        old = self.waiting.get(key)
        if old is not None and old.returncode is None:
            return
        try:
            self.waiting[key] = await self.spawn(argv)
        except OSError:
            pass

    def kill_all(self) -> None:
        for proc in self.waiting.values():
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        self.waiting.clear()
        shutil.rmtree(self.workdir, ignore_errors=True)


_spares: _Spares | None = None


def spares() -> _Spares:
    global _spares
    if _spares is None:
        _spares = _Spares()
    return _spares


class ClaudePlanProvider:
    """Plans with the user's Claude subscription through their own Claude Code CLI."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, model: str, *, claude_bin: str | None = None, turn_timeout_s: float = 90.0):
        self.model = model
        self.name = f"claude-plan:{model}"
        self.claude_bin = claude_bin
        self.turn_timeout_s = turn_timeout_s
        self.timing = StreamTiming()

    def _argv(self) -> list[str]:
        claude = self.claude_bin or find_claude()
        if not claude:
            raise ProviderError(INSTALL_HINT)
        self.claude_bin = claude
        return launch_argv(claude, self.model)

    async def warm(self) -> None:
        """Start a spare now, so the first step does not wait for the CLI."""
        await spares().refill(self._argv())

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        argv = self._argv()
        pool = spares()
        proc = await pool.take(argv)
        # Start the next step's spare now; it is ready by the time this step ends.
        self._refill = asyncio.ensure_future(pool.refill(argv))
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write((json.dumps(build_message(messages, images)) + "\n").encode())
            await proc.stdin.drain()
            proc.stdin.close()
            self.timing.mark_headers()
            async with asyncio.timeout(self.turn_timeout_s):
                async for chunk in self._read(proc):
                    yield chunk
        except TimeoutError as exc:
            raise ProviderError(f"Claude took longer than {self.turn_timeout_s:.0f} s to plan a step") from exc
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

    async def _read(self, proc: asyncio.subprocess.Process) -> AsyncIterator[str]:
        assert proc.stdout is not None
        got_text = False
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            try:
                ev: dict[str, Any] = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "stream_event":
                inner = ev.get("event") or {}
                if inner.get("type") == "content_block_delta":
                    delta = inner.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        got_text = True
                        self.timing.mark_token()
                        yield delta["text"]
                elif inner.get("type") == "message_delta":
                    if (inner.get("delta") or {}).get("stop_reason") == "max_tokens":
                        self.timing.truncated = True
            elif kind == "assistant" and not got_text:
                # No partial messages came (older CLI): take the whole text once.
                for block in (ev.get("message") or {}).get("content") or []:
                    if block.get("type") == "text" and block.get("text"):
                        got_text = True
                        self.timing.mark_token()
                        yield block["text"]
            elif kind == "result":
                usage = ev.get("usage") or {}
                self.timing.input_tokens = (usage.get("input_tokens") or 0) + (
                    usage.get("cache_read_input_tokens") or 0
                ) + (usage.get("cache_creation_input_tokens") or 0)
                self.timing.output_tokens = usage.get("output_tokens")
                if ev.get("is_error"):
                    msg = str(ev.get("result") or ev.get("subtype") or "error")
                    if "login" in msg.lower() or "auth" in msg.lower():
                        raise ProviderError(f"Claude Code is not signed in. {SIGN_IN_HINT}")
                    raise ProviderError(f"Claude Code error: {msg[:300]}")
                self.timing.mark_done()
                return
        err = b""
        if proc.stderr is not None:
            try:
                err = await asyncio.wait_for(proc.stderr.read(2000), 1)
            except (TimeoutError, asyncio.TimeoutError):
                pass
        raise ProviderError(f"Claude Code ended before answering: {err.decode(errors='replace')[:300]}")


def create(model: str, config: Any) -> ClaudePlanProvider:
    return ClaudePlanProvider(model or "claude-sonnet-5-5")
