import json
import subprocess
from pathlib import Path

import pytest

from synth_agent_ssh import config


@pytest.fixture(autouse=True)
def no_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-3: no check may start a process, so any attempt fails the test."""

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("a config check started a process")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)


@pytest.fixture
def layout(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "projects"
    (root / "repo-a").mkdir(parents=True)
    outside = tmp_path / "elsewhere" / "repo-b"
    outside.mkdir(parents=True)
    return {"root": root, "inside": root / "repo-a", "outside": outside, "cfg": tmp_path / "cfg.json"}


def write_config(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def good(layout: dict[str, Path], **extra: object) -> config.Config:
    data = {"peers": {"peer-a": {"roots": []}, "user@peer-b": {}}, "local_roots": [str(layout["root"])]}
    data.update(extra)
    return config.load(write_config(layout["cfg"], data))


def test_known_peer_and_checkout_pass(layout: dict[str, Path]) -> None:
    cfg = good(layout)
    assert cfg.check_peer("peer-a") == "peer-a"
    assert cfg.check_peer("user@peer-b") == "user@peer-b"
    assert cfg.check_checkout(layout["inside"]) == layout["inside"].resolve()
    assert cfg.check_checkout(layout["root"]) == layout["root"].resolve()


def test_unknown_peer_is_refused(layout: dict[str, Path]) -> None:
    with pytest.raises(config.Refusal, match="isn't one of the peers"):
        good(layout).check_peer("peer-z")


def test_default_peer_is_used_and_must_be_listed(layout: dict[str, Path]) -> None:
    assert good(layout, default_peer="peer-a").check_peer(None) == "peer-a"
    with pytest.raises(config.Refusal, match="no default_peer"):
        good(layout).check_peer(None)
    with pytest.raises(config.ConfigError, match="default_peer"):
        good(layout, default_peer="peer-z")


def test_checkout_outside_roots_is_refused(layout: dict[str, Path]) -> None:
    with pytest.raises(config.Refusal, match="isn't under any local_roots"):
        good(layout).check_checkout(layout["outside"])


def test_dot_dot_escape_is_refused(layout: dict[str, Path]) -> None:
    sneaky = layout["root"] / ".." / "elsewhere" / "repo-b"
    with pytest.raises(config.Refusal, match="isn't under any local_roots"):
        good(layout).check_checkout(sneaky)


def test_sibling_with_shared_prefix_is_refused(layout: dict[str, Path]) -> None:
    sibling = layout["root"].parent / (layout["root"].name + "-other")
    sibling.mkdir()
    with pytest.raises(config.Refusal, match="isn't under any local_roots"):
        good(layout).check_checkout(sibling)


def test_symlink_out_of_roots_is_refused(layout: dict[str, Path]) -> None:
    link = layout["root"] / "link-out"
    try:
        link.symlink_to(layout["outside"], target_is_directory=True)
    except OSError:
        pytest.skip("this OS account can't create symlinks")
    with pytest.raises(config.Refusal, match="isn't under any local_roots"):
        good(layout).check_checkout(link)


def test_junction_out_of_roots_is_refused(layout: dict[str, Path]) -> None:
    _winapi = pytest.importorskip("_winapi")  # Windows only; junctions need no special rights
    link = layout["root"] / "junction-out"
    _winapi.CreateJunction(str(layout["outside"]), str(link))
    try:
        with pytest.raises(config.Refusal, match="isn't under any local_roots"):
            good(layout).check_checkout(link)
    finally:
        link.rmdir()


@pytest.mark.parametrize("make", ["relative", "missing", "file"])
def test_bad_checkout_is_refused(layout: dict[str, Path], make: str) -> None:
    if make == "relative":
        target: Path = Path("repo-a")
    elif make == "missing":
        target = layout["root"] / "nope"
    else:
        target = layout["root"] / "notes.txt"
        target.write_text("x", encoding="utf-8")
    with pytest.raises(config.Refusal):
        good(layout).check_checkout(target)


def test_missing_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(config.ConfigError, match="no config at"):
        config.load(tmp_path / "absent.json")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ("not json", "can't read"),
        ([], "JSON object"),
        ({"local_roots": ["/x"]}, "no \"peers\""),
        ({"peers": {}, "local_roots": ["/x"]}, "no \"peers\""),
        ({"peers": {"-bad": {}}, "local_roots": ["/x"]}, "ssh aliases"),
        ({"peers": {"peer-a": {}}}, "no \"local_roots\""),
        ({"peers": {"peer-a": {}}, "local_roots": []}, "no \"local_roots\""),
        ({"peers": {"peer-a": {}}, "local_roots": ["relative/dir"]}, "absolute"),
    ],
)
def test_malformed_config_is_an_error(tmp_path: Path, data: object, message: str) -> None:
    path = tmp_path / "cfg.json"
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        write_config(path, data)
    with pytest.raises(config.ConfigError, match=message):
        config.load(path)
