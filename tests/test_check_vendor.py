import importlib.util
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_vendor", ROOT / "scripts" / "check_vendor.py")
assert _spec is not None and _spec.loader is not None
check_vendor = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_vendor)


@pytest.fixture
def vendor_copy(tmp_path: Path) -> Path:
    target = tmp_path / "vendor"
    shutil.copytree(check_vendor.VENDOR_DIR, target)
    return target


def test_pinned_copy_passes() -> None:
    assert check_vendor.check() == []
    assert check_vendor.main([]) == 0


def test_one_byte_edit_fails(vendor_copy: Path) -> None:
    helper = vendor_copy / "cross_pc_ssh.py"
    data = bytearray(helper.read_bytes())
    data[-2] = ord("#") if data[-2] != ord("#") else ord("!")
    helper.write_bytes(bytes(data))
    assert len(check_vendor.check(vendor_copy)) == 1
    assert check_vendor.main(["--vendor-dir", str(vendor_copy)]) == 1


def test_crlf_checkout_passes(vendor_copy: Path) -> None:
    helper = vendor_copy / "cross_pc_ssh.py"
    lf = helper.read_bytes().replace(b"\r\n", b"\n")
    helper.write_bytes(lf.replace(b"\n", b"\r\n"))
    assert check_vendor.check(vendor_copy) == []


def test_upstream_mismatch_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_vendor, "upstream_bytes", lambda record, framework: b"changed\n")
    problems = check_vendor.check(upstream=True)
    assert len(problems) == 1 and "VENDORED_FROM says" in problems[0]


def test_upstream_match_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    pinned = (check_vendor.VENDOR_DIR / "cross_pc_ssh.py").read_bytes()
    monkeypatch.setattr(check_vendor, "upstream_bytes", lambda record, framework: pinned)
    assert check_vendor.check(upstream=True) == []


@pytest.mark.parametrize(
    ("key", "value"),
    [("commit", "7a01bbe"), ("repository", "a/b/c"), ("file", "../cross_pc_ssh.py"), ("sha256", None)],
)
def test_bad_record_exits_2(vendor_copy: Path, key: str, value: object) -> None:
    record_path = vendor_copy / "VENDORED_FROM"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record[key] = value
    record_path.write_text(json.dumps(record), encoding="utf-8")
    assert check_vendor.main(["--vendor-dir", str(vendor_copy)]) == 2
