import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from synth_agent_ssh import runner, server

SNAPSHOT = Path(__file__).resolve().parent / "snapshots" / "tools.json"
TOOLS = ["ssh_agent", "ssh_cat", "ssh_git", "ssh_locate", "ssh_ls", "ssh_status", "ssh_whoami"]
pytestmark = pytest.mark.anyio


class FakeRun:
    """Records helper calls instead of running the helper."""

    def __init__(self, result: runner.Result | None = None, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result or runner.Result(0, "out", "", False, False, 3, 0)
        self.error = error

    def __call__(self, verb: str, args: list[str], **kwargs: Any) -> runner.Result:
        prompt = None
        if verb == "agent":
            prompt_file = Path(args[args.index("--prompt-file") + 1])
            prompt = prompt_file.read_text(encoding="utf-8")
        self.calls.append({"verb": verb, "args": args, "prompt": prompt, **kwargs})
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def env(tmp_path: Path) -> dict[str, Any]:
    root = tmp_path / "projects"
    checkout = root / "repo-a"
    checkout.mkdir(parents=True)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"peers": {"peer-a": {}}, "default_peer": "peer-a",
                               "local_roots": [str(root)]}), encoding="utf-8")
    return {"cfg": cfg, "checkout": checkout, "outside": outside, "audit": tmp_path / "audit.jsonl"}


def make(env: dict[str, Any], run: FakeRun) -> Any:
    return server.create_server(config_path=env["cfg"], audit_path=env["audit"], limit=1000, run=run)


def payload(raw: Any) -> dict[str, Any]:
    value = getattr(raw, "structured_content", None)
    if isinstance(value, dict) and set(value) == {"result"}:
        value = value["result"]
    if isinstance(value, dict):
        return value
    for item in getattr(raw, "content", None) or []:
        if getattr(item, "text", None):
            return json.loads(item.text)
    raise AssertionError(f"unexpected tool payload: {raw!r}")


def projection(tools: list[Any]) -> dict[str, Any]:
    """Names, parameter types, enums and required fields: stable across SDK and pydantic versions."""

    def kind(spec: dict[str, Any]) -> Any:
        if "anyOf" in spec:
            return sorted(kind(s) for s in spec["anyOf"])
        if spec.get("type") == "array":
            return "array<" + kind(spec.get("items", {})) + ">"
        if "enum" in spec:
            return "enum" + json.dumps(sorted(spec["enum"]))
        if "const" in spec:
            return "enum" + json.dumps([spec["const"]])
        return spec.get("type", "any")

    out = {}
    for tool in sorted(tools, key=lambda t: t.name):
        schema = tool.input_schema if hasattr(tool, "input_schema") else tool.inputSchema
        props = schema.get("properties", {})
        out[tool.name] = {
            "params": {name: kind(spec) for name, spec in sorted(props.items())},
            "required": sorted(schema.get("required", [])),
        }
    return out


async def list_tools(srv: Any) -> list[Any]:
    async with Client(srv) as client:
        return (await client.list_tools()).tools


async def test_exactly_seven_tools_match_the_snapshot(env) -> None:
    tools = await list_tools(make(env, FakeRun()))
    assert sorted(t.name for t in tools) == TOOLS
    if os.environ.get("UPDATE_SNAPSHOTS"):
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(projection(tools), indent=2) + "\n", encoding="utf-8")
    assert projection(tools) == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


async def test_no_tool_exposes_edits_peer_path_or_a_command(env) -> None:
    # AC-4: nothing maps to --allow-edits or --path, and there is no free-form command.
    for tool in await list_tools(make(env, FakeRun())):
        schema = tool.input_schema if hasattr(tool, "input_schema") else tool.inputSchema
        names = set(schema.get("properties", {}))
        assert not names & {"allow_edits", "edits", "path", "peer_path", "command", "cmd", "script",
                            "repo"}, tool.name
        assert tool.annotations.read_only_hint is True, tool.name


@pytest.mark.parametrize(
    ("tool", "arguments", "verb", "args"),
    [
        ("ssh_whoami", {}, "whoami", []),
        ("ssh_locate", {"rescan": True}, "locate", ["--json", "--rescan"]),
        ("ssh_status", {}, "status", []),
        ("ssh_ls", {"rel": "-h"}, "ls", ["--", "-h"]),
        ("ssh_ls", {}, "ls", []),
        ("ssh_cat", {"rel": "docs/a.md", "max_bytes": 10}, "cat", ["--max-bytes", "10", "--", "docs/a.md"]),
        ("ssh_git", {"args": ["log", "--all", "-1"]}, "git", ["--", "log", "--all", "-1"]),
    ],
)
async def test_tools_build_helper_calls(env, tool, arguments, verb, args) -> None:
    run = FakeRun()
    async with Client(make(env, run)) as client:
        result = payload(await client.call_tool(tool, {"checkout": str(env["checkout"]), **arguments}))
    assert result == {"ok": True, "exit_code": 0, "stdout": "out", "stderr": "", "truncated": False,
                      "timed_out": False}
    (call,) = run.calls
    assert call["verb"] == verb and call["args"] == args and call["tool"] == tool
    assert call["checkout"] == env["checkout"].resolve()
    assert call["peer"] == (None if tool == "ssh_whoami" else "peer-a")
    assert call["limit"] == 1000


async def test_agent_passes_the_prompt_in_a_file_that_is_removed(env) -> None:
    run = FakeRun()
    async with Client(make(env, run)) as client:
        payload(await client.call_tool("ssh_agent", {"checkout": str(env["checkout"]),
                                                     "prompt": "summarise the README",
                                                     "harness": "codex"}))
    (call,) = run.calls
    args = call["args"]
    assert call["prompt"] == "summarise the README"
    assert args[args.index("--harness") + 1] == "codex"
    assert int(args[args.index("--timeout") + 1]) < runner.AGENT_TIMEOUT
    assert "--allow-edits" not in args
    assert not Path(args[args.index("--prompt-file") + 1]).exists()


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"peer": "peer-z"}, "refused"),
        ({"checkout_key": "outside"}, "refused"),
        ({"checkout": "relative/repo"}, "refused"),
    ],
)
async def test_refused_calls_never_run_the_helper_and_are_audited(env, arguments, code) -> None:
    run = FakeRun(error=AssertionError("the helper ran"))
    checkout = str(env[arguments.pop("checkout_key")]) if "checkout_key" in arguments \
        else arguments.pop("checkout", str(env["checkout"]))
    async with Client(make(env, run)) as client:
        result = payload(await client.call_tool("ssh_status", {"checkout": checkout, **arguments}))
    assert result["ok"] is False and result["error"]["code"] == code
    assert run.calls == []
    (line,) = [json.loads(x) for x in env["audit"].read_text(encoding="utf-8").splitlines()]
    assert line["tool"] == "ssh_status" and line["refusal"] == code and line["exit_code"] is None


async def test_missing_config_refuses_every_call(env) -> None:
    env["cfg"].unlink()
    run = FakeRun(error=AssertionError("the helper ran"))
    async with Client(make(env, run)) as client:
        result = payload(await client.call_tool("ssh_whoami", {"checkout": str(env["checkout"])}))
    assert result["error"]["code"] == "config_error" and run.calls == []


async def test_runner_refusal_is_returned(env) -> None:
    run = FakeRun(error=runner.RunnerError("argument '--allow' is a helper option tool calls can't use"))
    async with Client(make(env, run)) as client:
        result = payload(await client.call_tool("ssh_status", {"checkout": str(env["checkout"])}))
    assert result["ok"] is False and result["error"]["code"] == "runner_error"


async def test_a_long_call_reports_progress(env, monkeypatch) -> None:
    monkeypatch.setattr(server, "PROGRESS_EVERY", 0.05)

    class SlowRun(FakeRun):
        def __call__(self, verb: str, args: list[str], **kwargs: Any) -> runner.Result:
            time.sleep(0.5)
            return super().__call__(verb, args, **kwargs)

    seen: list[float] = []

    async def note(progress: float, total: float | None, message: str | None) -> None:
        seen.append(progress)

    async with Client(make(env, SlowRun())) as client:
        arguments = {"checkout": str(env["checkout"]), "prompt": "x"}
        result = payload(await client.call_tool("ssh_agent", arguments, progress_callback=note))
    assert result["ok"] is True
    assert len(seen) >= 2 and seen == sorted(seen)


async def test_failed_and_cut_results_are_reported(env) -> None:
    cut = runner.Result(0, "abc", "[truncated at 10 of 99 bytes]", False, False, 3, 30)
    async with Client(make(env, FakeRun(result=cut))) as client:
        result = payload(await client.call_tool("ssh_cat", {"checkout": str(env["checkout"]), "rel": "a"}))
    assert result["ok"] is True and result["truncated"] is True
    failed = runner.Result(3, "", "stopped", False, False, 0, 7)
    async with Client(make(env, FakeRun(result=failed))) as client:
        result = payload(await client.call_tool("ssh_status", {"checkout": str(env["checkout"])}))
    assert result["ok"] is False and result["exit_code"] == 3


async def test_max_bytes_is_capped_at_the_limit(env) -> None:
    run = FakeRun()
    async with Client(make(env, run)) as client:
        raw = await client.call_tool("ssh_cat", {"checkout": str(env["checkout"]), "rel": "a",
                                                 "max_bytes": 5000})
    assert getattr(raw, "is_error", getattr(raw, "isError", False)) and run.calls == []


async def test_stdio_entry_point_lists_the_tools() -> None:
    # AC-1 over real stdio: launch python -m synth_agent_ssh and list its tools.
    src = str(Path(server.__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [src, os.environ.get("PYTHONPATH")]))}
    params = StdioServerParameters(command=sys.executable, args=["-m", "synth_agent_ssh"], env=env)
    async with Client(params) as client:
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == TOOLS


async def test_calls_run_side_by_side(env) -> None:
    # Two status calls must overlap: a peer that hangs no longer holds up the others.
    both_in = threading.Barrier(2, timeout=5)

    class MeetingRun(FakeRun):
        def __call__(self, verb: str, args: list[str], **kwargs: Any) -> runner.Result:
            both_in.wait()  # raises BrokenBarrierError if the calls ran one at a time
            return super().__call__(verb, args, **kwargs)

    results: list[dict[str, Any]] = []
    async with Client(make(env, MeetingRun())) as client:

        async def one() -> None:
            results.append(payload(await client.call_tool("ssh_status", {"checkout": str(env["checkout"])})))

        async with anyio.create_task_group() as group:
            group.start_soon(one)
            group.start_soon(one)
    assert [r["ok"] for r in results] == [True, True]
