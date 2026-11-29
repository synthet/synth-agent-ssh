"""Run the vendored cross-pc-ssh helper for one tool call.

The helper always runs as an argument list, never through a shell (AC-2). Its stdout and stderr are each
capped at `limit` bytes and the result says when either was cut (AC-5). A call that outlives its timeout
has its whole process tree stopped, ssh included (AC-6). Every call that starts appends one JSON line to
the audit log: time, tool, peer, checkout, exit code and output sizes, never arguments, file contents or
prompts (AC-7).

Peers and checkouts are checked by `synth_agent_ssh.config` before this module is called.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

HELPER = Path(__file__).resolve().parent / "vendor" / "cross_pc_ssh.py"
AUDIT_PATH = Path.home() / ".local" / "state" / "synth-agent-ssh" / "audit.jsonl"
DEFAULT_LIMIT = 200_000
DEFAULT_TIMEOUT = 120.0
AGENT_TIMEOUT = 1800.0
VERBS = frozenset({"whoami", "locate", "status", "ls", "cat", "git", "agent"})
# Helper options a tool call must never pass (AC-4). argparse accepts any unambiguous prefix of an option,
# so a prefix such as --allow is refused too.
FORBIDDEN = ("--allow-edits", "--path", "--peer", "--repo")
_CHUNK = 65536


class RunnerError(Exception):
    """The call was refused or couldn't start; the helper didn't run."""


@dataclass(frozen=True)
class Result:
    exit_code: int | None  # None when the call timed out
    stdout: str
    stderr: str
    truncated: bool
    timed_out: bool
    stdout_bytes: int  # sizes before truncation
    stderr_bytes: int


def check_args(verb: str, args: list[str]) -> None:
    """Refuse an unknown verb, and any argument before a bare -- that names a forbidden option.

    The helper parses everything after a bare -- as data (a git argument, a file name), never as its own
    option, so the server puts caller-supplied values there and `git log --all` is allowed.
    """
    if verb not in VERBS:
        raise RunnerError(f"unknown helper verb {verb!r}")
    if not all(isinstance(arg, str) for arg in args):
        raise RunnerError("helper arguments must be strings")
    for arg in args:
        if arg == "--":
            break
        name = arg.split("=", 1)[0]
        if len(name) > 2 and any(option.startswith(name) for option in FORBIDDEN):
            raise RunnerError(f"argument {arg!r} is a helper option tool calls can't use")


def run(
    verb: str,
    args: list[str],
    *,
    tool: str,
    peer: str | None,
    checkout: Path,
    timeout: float | None = None,
    limit: int = DEFAULT_LIMIT,
    audit_path: Path = AUDIT_PATH,
    helper: Path = HELPER,
) -> Result:
    """Run the helper once and audit it. Raises RunnerError, before starting anything, on a bad call."""
    check_args(verb, args)
    if timeout is None:
        timeout = AGENT_TIMEOUT if verb == "agent" else DEFAULT_TIMEOUT
    argv = [sys.executable, str(helper), *(["--peer", peer] if peer else []), "--repo", str(checkout),
            verb, *args]
    try:
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit = audit_path.open("a", encoding="utf-8")  # opened first: no audit log, no call
    except OSError as exc:
        raise RunnerError(f"can't open the audit log {audit_path}: {exc}") from None

    with audit:
        started = time.monotonic()
        env = {k: v for k, v in os.environ.items() if k != "CROSS_PC_SSH_PEER"}
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            proc = subprocess.Popen(
                argv, cwd=checkout, env=env, shell=False,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **_new_group(),
            )
        except OSError as exc:
            raise RunnerError(f"can't start the helper: {exc}") from None
        out, err = _Capped(proc.stdout, limit), _Capped(proc.stderr, limit)
        timed_out = False
        try:
            exit_code: int | None = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out, exit_code = True, None
            _kill_tree(proc)
        out.join()
        err.join()
        result = Result(
            exit_code=exit_code,
            stdout=out.text(),
            stderr=err.text() + (f"\n[stopped after {timeout:g}s]" if timed_out else ""),
            truncated=out.truncated or err.truncated,
            timed_out=timed_out,
            stdout_bytes=out.total,
            stderr_bytes=err.total,
        )
        audit.write(_audit_line(
            tool=tool, peer=peer, checkout=str(checkout), exit_code=exit_code, timed_out=timed_out,
            stdout_bytes=out.total, stderr_bytes=err.total, truncated=result.truncated,
            ms=round((time.monotonic() - started) * 1000), refusal=None,
        ))
    return result


def audit_refusal(*, tool: str, peer: str | None, checkout: str, refusal: str,
                  audit_path: Path = AUDIT_PATH) -> None:
    """Record a call that was refused before the helper ran; same fields, no exit code."""
    try:
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        with audit_path.open("a", encoding="utf-8") as audit:
            audit.write(_audit_line(
                tool=tool, peer=peer, checkout=checkout, exit_code=None, timed_out=False,
                stdout_bytes=0, stderr_bytes=0, truncated=False, ms=0, refusal=refusal,
            ))
    except OSError:
        pass  # the call is refused either way


def _audit_line(**fields: object) -> str:
    return json.dumps({"time": datetime.now(UTC).isoformat(timespec="seconds"), **fields}) + "\n"


class _Capped:
    """Drains a pipe on a thread, keeping the first `limit` bytes and counting the rest."""

    def __init__(self, stream: IO[bytes] | None, limit: int) -> None:
        self.kept = bytearray()
        self.total = 0
        self.limit = limit
        self._stream = stream
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    @property
    def truncated(self) -> bool:
        return self.total > self.limit

    def _drain(self) -> None:
        if self._stream is None:
            return
        with self._stream:
            while chunk := self._stream.read(_CHUNK):
                self.total += len(chunk)
                room = self.limit - len(self.kept)
                if room > 0:
                    self.kept += chunk[:room]

    def join(self) -> None:
        self._thread.join(timeout=10)

    def text(self) -> str:
        text = bytes(self.kept).decode("utf-8", errors="replace")
        if self.truncated:
            text += f"\n[truncated: kept {self.limit} of {self.total} bytes]"
        return text


def _new_group() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop the helper and everything it started, such as ssh."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
