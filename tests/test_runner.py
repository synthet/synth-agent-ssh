import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from synth_agent_ssh import runner

FAKE = Path(__file__).resolve().parent / "fake_helper.py"


@pytest.fixture
def call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    audit = tmp_path / "state" / "audit.jsonl"
    checkout = tmp_path / "repo"
    checkout.mkdir()

    def _call(mode: str = "echo", verb: str = "status", args: list[str] | None = None, **kw):
        monkeypatch.setenv("FAKE_HELPER_MODE", mode)
        kw.setdefault("timeout", 30)
        return runner.run(verb, args or [], tool="ssh_" + verb, peer="peer-a", checkout=checkout,
                          audit_path=audit, helper=FAKE, **kw)

    _call.audit = audit
    _call.checkout = checkout
    return _call


def audit_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_runs_helper_as_argument_list_without_shell(call, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple] = []
    real = subprocess.Popen

    def spy(argv, **kwargs):
        seen.append((argv, kwargs))
        return real(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    monkeypatch.setenv("CROSS_PC_SSH_PEER", "peer-from-env")
    result = call(verb="git", args=["log", "--oneline", "-1; whoami"])
    argv, kwargs = seen[0]
    assert isinstance(argv, list) and kwargs["shell"] is False
    assert argv[0] == sys.executable
    assert argv[2:] == ["--peer", "peer-a", "--repo", str(call.checkout), "git", "log", "--oneline", "-1; whoami"]
    echoed = json.loads(result.stdout)
    assert echoed["argv"][-1] == "-1; whoami"  # passed through as one argument, not run
    assert echoed["peer_env"] is None  # the peer comes from --peer only
    assert Path(echoed["cwd"]).resolve() == call.checkout.resolve()
    assert result.exit_code == 0 and "to stderr" in result.stderr
    assert not result.truncated and not result.timed_out


def test_exit_code_is_returned(call, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_HELPER_EXIT", "3")
    assert call().exit_code == 3


def test_output_over_limit_is_truncated_and_marked(call) -> None:
    result = call("flood", limit=1000)
    assert result.truncated and result.stdout_bytes == 1_000_000
    assert result.stdout.startswith("x" * 1000) and "[truncated: kept 1000 of 1000000 bytes]" in result.stdout
    assert len(result.stdout) < 1100


def test_utf8_output_is_decoded(call) -> None:
    assert call("unicode").stdout.strip() == "caf\u00e9 \u2713"


def test_timeout_stops_the_whole_tree(call, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    beat = tmp_path / "beat"
    monkeypatch.setenv("FAKE_HELPER_BEAT", str(beat))
    started = time.monotonic()
    result = call("hang", timeout=3)
    assert time.monotonic() - started < 30
    assert result.timed_out and result.exit_code is None and "[stopped after 3s]" in result.stderr
    assert beat.exists(), "the grandchild never started"
    time.sleep(0.5)
    last = beat.read_text()
    time.sleep(1.0)
    assert beat.read_text() == last, "the grandchild is still running"


def test_agent_gets_the_long_default_timeout(call, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float | None] = []
    real_wait = subprocess.Popen.wait

    def wait(self, timeout=None):
        waits.append(timeout)
        return real_wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", wait)
    call(verb="agent", args=["--prompt-file", "p.md"], timeout=None)
    call(verb="status", timeout=None)
    assert waits[0] == runner.AGENT_TIMEOUT and runner.DEFAULT_TIMEOUT in waits[1:]


def test_audit_line_per_call_without_arguments(call) -> None:
    call(verb="cat", args=["secret-notes.md"])
    call("flood", limit=10)
    lines = audit_lines(call.audit)
    assert len(lines) == 2
    first = lines[0]
    assert set(first) == {"time", "tool", "peer", "checkout", "exit_code", "timed_out",
                          "stdout_bytes", "stderr_bytes", "truncated", "ms", "refusal"}
    assert first["refusal"] is None
    assert first["tool"] == "ssh_cat" and first["peer"] == "peer-a" and first["exit_code"] == 0
    assert "secret-notes" not in call.audit.read_text(encoding="utf-8")
    assert lines[1]["truncated"] is True and lines[1]["stdout_bytes"] == 1_000_000


@pytest.mark.parametrize(
    "args",
    [["--allow-edits"], ["--allow"], ["--allow-edits=1"], ["--path", "x"], ["--pa"], ["--peer", "y"], ["--repo=z"]],
)
def test_forbidden_helper_options_are_refused_before_running(call, monkeypatch: pytest.MonkeyPatch, args) -> None:
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("the helper ran"))
    with pytest.raises(runner.RunnerError, match="can't use"):
        call(verb="agent", args=["--prompt-file", "p.md", *args])
    assert not call.audit.exists() or call.audit.read_text() == ""


def test_ordinary_options_pass(call) -> None:
    assert call(verb="git", args=["log", "--pretty=oneline", "-p", "--"]).exit_code == 0


def test_values_after_double_dash_are_data(call) -> None:
    # The server puts caller values after --, so git's own --all is fine there.
    assert call(verb="git", args=["--", "log", "--all", "--allow-edits"]).exit_code == 0
    with pytest.raises(runner.RunnerError):
        call(verb="git", args=["--all", "--", "log"])


def test_no_peer_omits_the_option(call, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_HELPER_MODE", "echo")
    result = runner.run("whoami", [], tool="ssh_whoami", peer=None, checkout=call.checkout,
                        audit_path=call.audit, helper=FAKE, timeout=30)
    assert "--peer" not in json.loads(result.stdout)["argv"]
    assert audit_lines(call.audit)[0]["peer"] is None


def test_refusal_is_audited(call) -> None:
    runner.audit_refusal(tool="ssh_cat", peer="peer-z", checkout="/x", refusal="refused",
                         audit_path=call.audit)
    (line,) = audit_lines(call.audit)
    assert line["refusal"] == "refused" and line["exit_code"] is None and line["peer"] == "peer-z"


def test_unknown_verb_is_refused(call, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("the helper ran"))
    with pytest.raises(runner.RunnerError, match="unknown helper verb"):
        call(verb="exec")


def test_unwritable_audit_log_refuses_the_call(call, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("the helper ran"))
    with pytest.raises(runner.RunnerError, match="audit log"):
        runner.run("status", [], tool="ssh_status", peer="peer-a", checkout=call.checkout,
                   audit_path=blocker / "audit.jsonl", helper=FAKE)
