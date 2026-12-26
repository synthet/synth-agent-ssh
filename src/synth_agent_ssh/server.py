"""MCP server: the cross-pc-ssh helper's read-only verbs as seven typed tools (AC-1).

Each call loads the config, checks the peer and the local checkout (AC-3), then runs the vendored helper
through `runner` on a worker thread. Refused calls return `{"ok": false, "error": ...}` and are audited
like the others. No tool takes `--allow-edits`, `--path` or a free-form command (AC-4).
"""
# No "from __future__ import annotations": the SDK reads tool signatures at runtime, and ssh_cat's
# max_bytes bound comes from create_server's own limit.
import os
import sys
import tempfile
import threading
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from anyio import to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config, runner

INSTRUCTIONS = (
    "Read-only access to this repository's checkout on a paired Windows PC over SSH. Every tool takes the "
    "local checkout's absolute path; the peer's checkout is found by repository identity. Peers and local "
    "checkouts must be listed in the owner's config, or the call is refused. No tool can change files on the "
    "peer. Output is capped and marked truncated. ssh_agent runs a model on the peer and uses its quota."
)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                            open_world_hint=True)
AGENT = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=False,
                        open_world_hint=True)

Checkout = Annotated[str, Field(description="Absolute path of the local checkout of the repository.")]
Peer = Annotated[str | None, Field(
    description="SSH alias of the paired PC, as listed in the config. Omit to use default_peer.")]
Rel = Annotated[str, Field(description="Path inside the peer checkout, relative to its root.")]

Runner = Callable[..., runner.Result]

# Claude Code gives up on a call over HTTP after 5 minutes without an answer or progress, and ssh_agent
# may take 30.
PROGRESS_EVERY = 20.0


def create_server(
    *,
    config_path: Path = config.CONFIG_PATH,
    audit_path: Path = runner.AUDIT_PATH,
    limit: int = runner.DEFAULT_LIMIT,
    run: Runner = runner.run,
) -> MCPServer:
    mcp = MCPServer("synth-agent-ssh", version=_version(), instructions=INSTRUCTIONS)
    # The helper writes its location cache through one fixed temp file, so calls that can search the
    # peer run one at a time, in HTTP mode those of all clients. ssh_agent runs beside them: holding the
    # lock for half an hour would stall every other tool.
    serial = threading.Lock()

    async def call(ctx: Context, tool: str, verb: str, args: list[str], *, checkout: str,
                   peer: str | None, needs_peer: bool = True, timeout: float | None = None,
                   cut_marker: str | None = None) -> dict[str, Any]:
        try:
            cfg = config.load(config_path)
            peer_name = cfg.check_peer(peer) if needs_peer else None
            local = cfg.check_checkout(checkout)
        except (config.ConfigError, config.Refusal) as exc:
            code = "config_error" if isinstance(exc, config.ConfigError) else "refused"
            runner.audit_refusal(tool=tool, peer=peer, checkout=checkout, refusal=code,
                                 audit_path=audit_path)
            return {"ok": False, "error": {"code": code, "message": str(exc)}}

        def blocking() -> runner.Result:
            kwargs: dict[str, Any] = {"tool": tool, "peer": peer_name, "checkout": local,
                                      "timeout": timeout, "limit": limit, "audit_path": audit_path}
            if verb == "agent":
                return run(verb, args, **kwargs)
            with serial:
                return run(verb, args, **kwargs)

        async def report() -> None:
            started = anyio.current_time()
            while True:
                await anyio.sleep(PROGRESS_EVERY)
                await ctx.report_progress(round(anyio.current_time() - started, 1),
                                          message=f"{tool} is running")

        failure: runner.RunnerError | None = None
        async with anyio.create_task_group() as group:
            group.start_soon(report)
            try:
                result = await to_thread.run_sync(blocking)
            except runner.RunnerError as exc:  # caught in here, or the group would wrap it
                failure = exc
            group.cancel_scope.cancel()
        if failure:
            runner.audit_refusal(tool=tool, peer=peer_name, checkout=str(local),
                                 refusal="runner_error", audit_path=audit_path)
            return {"ok": False, "error": {"code": "runner_error", "message": str(failure)}}
        truncated = result.truncated or bool(cut_marker and cut_marker in result.stderr)
        return {
            "ok": result.exit_code == 0,
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "truncated": truncated,
            "timed_out": result.timed_out,
        }

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_whoami(ctx: Context, checkout: Checkout) -> dict[str, Any]:
        """This checkout's identity: path, origin, root commits, branch and HEAD. Doesn't contact a peer."""
        return await call(ctx, "ssh_whoami", "whoami", [], checkout=checkout, peer=None, needs_peer=False)

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_locate(ctx: Context, checkout: Checkout, peer: Peer = None,
                         rescan: bool = False) -> dict[str, Any]:
        """Find the peer's checkout of this repository; JSON with its path and how it matched."""
        args = ["--json", *(["--rescan"] if rescan else [])]
        return await call(ctx, "ssh_locate", "locate", args, checkout=checkout, peer=peer)

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_status(ctx: Context, checkout: Checkout, peer: Peer = None) -> dict[str, Any]:
        """Branch, HEAD and git status on the peer, next to this checkout's branch and HEAD."""
        return await call(ctx, "ssh_status", "status", [], checkout=checkout, peer=peer)

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_ls(ctx: Context, checkout: Checkout, peer: Peer = None,
                     rel: Annotated[str, Field(description="Folder inside the peer checkout; "
                                               "empty for its root.")] = "") -> dict[str, Any]:
        """List a folder inside the peer checkout."""
        return await call(ctx, "ssh_ls", "ls", ["--", rel] if rel else [], checkout=checkout, peer=peer)

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_cat(ctx: Context, checkout: Checkout, rel: Rel, peer: Peer = None,
                      max_bytes: Annotated[int, Field(ge=1, le=limit,
                                                      description="Bytes of the file to return.")] = limit,
                      ) -> dict[str, Any]:
        """Print a text file inside the peer checkout. Files that look like secrets are refused."""
        return await call(ctx, "ssh_cat", "cat", ["--max-bytes", str(max_bytes), "--", rel],
                          checkout=checkout, peer=peer, cut_marker="[truncated at ")

    @mcp.tool(annotations=READ_ONLY)
    async def ssh_git(ctx: Context, checkout: Checkout,
                      args: Annotated[list[str], Field(min_length=1, description=(
                          "A read-only git subcommand and its arguments, e.g. [\"log\", \"--oneline\", "
                          "\"-5\"]. The helper refuses subcommands that write."))],
                      peer: Peer = None) -> dict[str, Any]:
        """Run a read-only git subcommand in the peer checkout."""
        return await call(ctx, "ssh_git", "git", ["--", *args], checkout=checkout, peer=peer)

    @mcp.tool(annotations=AGENT)
    async def ssh_agent(ctx: Context, checkout: Checkout,
                        prompt: Annotated[str, Field(min_length=1, description="The task for the agent.")],
                        peer: Peer = None,
                        harness: Literal["claude", "codex"] = "claude") -> dict[str, Any]:
        """Ask a headless agent in the peer checkout, read-only. Runs a model on the peer (its quota)."""
        fd, name = tempfile.mkstemp(prefix="synth-agent-ssh-", suffix=".md")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(prompt)
            # The helper's own timeout fires first, so it can report and clean up on the peer.
            helper_timeout = str(int(runner.AGENT_TIMEOUT) - 60)
            return await call(ctx, "ssh_agent", "agent",
                              ["--prompt-file", name, "--harness", harness, "--timeout", helper_timeout],
                              checkout=checkout, peer=peer)
        finally:
            Path(name).unlink(missing_ok=True)

    return mcp


def _version() -> str:
    try:
        return version("synth-agent-ssh")
    except PackageNotFoundError:  # running from a source tree without an install
        return "0+unknown"


def main() -> None:
    if "--version" in sys.argv[1:]:
        print(_version())
        return
    transport = os.environ.get("SYNTH_AGENT_SSH_MCP_TRANSPORT", "stdio")
    if transport == "stdio":
        create_server().run(transport="stdio")
    elif transport == "http":
        # The web server is loaded only here, so stdio starts as fast as before.
        from . import shared

        shared.serve(create_server())
    else:
        sys.exit("SYNTH_AGENT_SSH_MCP_TRANSPORT must be stdio or http.")
