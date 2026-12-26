import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from synth_agent_ssh import server, shared

TOKEN = "test-bearer-0123456789"
MANIFEST = json.loads((Path(__file__).resolve().parents[1] / "mcp-gateway.json").read_text(encoding="utf-8"))


def environment(home: Path, **extra: str) -> dict[str, str]:
    src = str(Path(server.__file__).resolve().parents[1])
    env = {k: v for k, v in os.environ.items() if not k.startswith((shared.PREFIX, "CROSS_PC_SSH"))}
    path = os.pathsep.join(filter(None, [src, env.get("PYTHONPATH")]))
    return {**env, "PYTHONPATH": path, "HOME": str(home), "USERPROFILE": str(home), **extra}


def http_mode(port: int, **extra: str) -> dict[str, str]:
    return {f"{shared.PREFIX}_TRANSPORT": "http", f"{shared.PREFIX}_PORT": str(port),
            f"{shared.PREFIX}_TOKEN": TOKEN, **extra}


def free_port() -> int:
    with socket.socket() as s:
        s.bind((shared.LOOPBACK, 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def running(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """The real server in HTTP mode, with two git checkouts below one local root."""
    home = tmp_path_factory.mktemp("home")
    root = home / "projects"
    checkouts = []
    for name in ("repo-a", "repo-b"):
        checkout = root / name
        checkout.mkdir(parents=True)
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                                      "--allow-empty", "-m", name]):
            subprocess.run(["git", *args], cwd=checkout, check=True)
        checkouts.append(checkout.resolve())
    (home / ".config").mkdir()
    (home / ".config" / "cross-pc-ssh.json").write_text(
        json.dumps({"peers": {"peer-a": {}}, "local_roots": [str(root)]}), encoding="utf-8")
    port = free_port()
    log = (home / "server.log").open("w+", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "synth_agent_ssh"], stdout=log, stderr=log,
                            env=environment(home, **http_mode(port)))
    base = f"http://{shared.LOOPBACK}:{port}"
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(f"{base}/healthCheck", timeout=2).close()
                break
            except OSError:
                assert proc.poll() is None, (home / "server.log").read_text(encoding="utf-8")
                time.sleep(0.1)
        yield {"base": base, "checkouts": checkouts, "home": home}
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()


def status(base: str, path: str = "/mcp", method: str = "POST", **headers: str) -> int:
    request = urllib.request.Request(base + path, b"{}" if method == "POST" else None, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status
    except urllib.error.HTTPError as error:
        return error.code


def call(base: str, tool: str, **arguments: Any) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    request = urllib.request.Request(f"{base}/mcp", json.dumps(body).encode(), {
        "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        text = answer.read().decode("utf-8")
    line = next((x[5:] for x in text.splitlines() if x.startswith("data:") and x[5:].strip()), text)
    return json.loads(json.loads(line)["result"]["content"][0]["text"])


def test_two_clients_at_once_get_the_answer_for_their_own_checkout(running) -> None:
    asked = running["checkouts"] * 4
    with ThreadPoolExecutor(len(asked)) as pool:
        answers = list(pool.map(lambda c: call(running["base"], "ssh_whoami", checkout=str(c)), asked))
    for checkout, answer in zip(asked, answers, strict=True):
        other = next(c for c in running["checkouts"] if c != checkout)
        assert answer["ok"] is True, answer
        assert checkout.name in answer["stdout"] and other.name not in answer["stdout"]


def test_a_checkout_outside_the_roots_is_refused_here_too(running) -> None:
    answer = call(running["base"], "ssh_whoami", checkout=str(running["home"]))
    assert answer["ok"] is False and answer["error"]["code"] == "refused"


def test_only_the_bearer_on_the_right_host_gets_in(running) -> None:
    base, bearer = running["base"], {"Authorization": f"Bearer {TOKEN}"}
    assert status(base, "/healthCheck", "GET") == 200
    assert status(base) == 401
    assert status(base, Authorization="Bearer wrong") == 401
    assert status(base, **bearer, Host="example.com") == 421
    assert status(base, **bearer, Origin=base) == 403
    assert status(base, method="GET", **bearer) == 405


def test_the_bearer_is_neither_logged_nor_passed_on(running, monkeypatch) -> None:
    assert TOKEN not in (running["home"] / "server.log").read_text(encoding="utf-8")
    for name, value in http_mode(1234).items():
        monkeypatch.setenv(name, value)
    seen: list[bool] = []
    monkeypatch.setattr(shared.uvicorn, "run", lambda *a, **k: seen.append(TOKEN in os.environ.values()))
    shared.serve(server.create_server())
    assert seen == [False]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({f"{shared.PREFIX}_TOKEN": " "}, "needs a bearer"),
        ({f"{shared.PREFIX}_PORT": "x"}, "needs a port"),
        ({f"{shared.PREFIX}_HOST": "0.0.0.0"}, "must be 127.0.0.1"),
        ({f"{shared.PREFIX}_TRANSPORT": "sse"}, "must be stdio or http"),
    ],
)
def test_it_does_not_start_with_a_wrong_setting(tmp_path, extra, message) -> None:
    env = environment(tmp_path, **http_mode(free_port(), **extra))
    done = subprocess.run([sys.executable, "-m", "synth_agent_ssh"], env=env, capture_output=True, text=True,
                          timeout=30, check=False)
    assert done.returncode != 0 and message in done.stderr and TOKEN not in done.stderr


def test_the_manifest_fits_the_program(tmp_path) -> None:
    assert MANIFEST["envPrefix"] == shared.PREFIX and MANIFEST["path"] == "/mcp"
    assert "PROGRAMDATA" in MANIFEST["envPass"]  # without it the ssh of Windows fails without a message
    done = subprocess.run([sys.executable, *MANIFEST["versionArgs"]], env=environment(tmp_path),
                          capture_output=True, text=True, timeout=30, check=True)
    assert done.stdout.split()[-1] == server._version()
