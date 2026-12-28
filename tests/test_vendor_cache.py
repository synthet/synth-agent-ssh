"""The vendored helper's location cache survives saves from several processes at once."""
import importlib.util
import json
import multiprocessing
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "src" / "synth_agent_ssh" / "vendor" / "cross_pc_ssh.py"
WRITERS = 4
ROUNDS = 50


def _load():
    spec = importlib.util.spec_from_file_location("cross_pc_ssh", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _writer(path: str, n: int, errors) -> None:
    helper = _load()
    for i in range(ROUNDS):
        try:
            helper.save_cache(Path(path), {f"writer-{n}": i, "pad": "x" * 2000})
        except OSError as exc:  # the helper must never raise from a cache save
            errors.put(repr(exc))
            return


def test_parallel_saves_never_fail_and_leave_valid_json(tmp_path: Path) -> None:
    cache = tmp_path / "cache" / "locations.json"
    errors = multiprocessing.Queue()
    procs = [multiprocessing.Process(target=_writer, args=(str(cache), n, errors)) for n in range(WRITERS)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs)
    assert errors.empty(), errors.get()
    assert len(json.loads(cache.read_text(encoding="utf-8"))) == 2
    assert not list(cache.parent.glob("*.tmp"))
