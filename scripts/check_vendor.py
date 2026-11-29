#!/usr/bin/env python3
"""Check the vendored cross-pc-ssh helper against the framework commit it was copied from.

    python scripts/check_vendor.py                                # the copy matches VENDORED_FROM
    python scripts/check_vendor.py --upstream                     # ...and so does the file at that commit
    python scripts/check_vendor.py --upstream --framework <path>  # read the commit from a local checkout

VENDORED_FROM records the repository, the full commit SHA, the file's path there and its SHA-256.
Without --framework, --upstream downloads the file from raw.githubusercontent.com. Hashes are taken after
turning CRLF into LF, so a Windows checkout with core.autocrlf passes.

Exit codes: 0 everything matches, 1 a hash differs, 2 the record or a file can't be read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = ROOT / "src" / "synth_agent_ssh" / "vendor"
RAW_URL = "https://raw.githubusercontent.com/{repository}/{commit}/{path}"
FIELDS = ("repository", "commit", "path", "file", "sha256")


class RecordError(Exception):
    """VENDORED_FROM is missing, malformed, or names a file that can't be read."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def load_record(vendor_dir: Path) -> dict[str, str]:
    try:
        record = json.loads((vendor_dir / "VENDORED_FROM").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecordError(f"can't read VENDORED_FROM: {exc}") from exc
    missing = [key for key in FIELDS if not isinstance(record.get(key), str)]
    if missing:
        raise RecordError(f"VENDORED_FROM lacks {', '.join(missing)}")
    if not re.fullmatch(r"[0-9a-f]{40}", record["commit"]):
        raise RecordError("VENDORED_FROM commit must be a full 40-character SHA")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", record["repository"]):
        raise RecordError("VENDORED_FROM repository must be <owner>/<name>")
    if Path(record["file"]).name != record["file"]:
        raise RecordError("VENDORED_FROM file must be a bare file name")
    return record


def upstream_bytes(record: dict[str, str], framework: Path | None) -> bytes:
    """The file as it is at the recorded commit, from a local checkout or from GitHub."""
    try:
        if framework is not None:
            spec = f"{record['commit']}:{record['path']}"
            return subprocess.run(
                ["git", "-C", str(framework), "show", spec],
                capture_output=True, check=True, timeout=60,
            ).stdout
        with urllib.request.urlopen(RAW_URL.format(**record), timeout=60) as response:
            return response.read()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RecordError(f"can't read the upstream file: {exc}") from exc


def check(vendor_dir: Path = VENDOR_DIR, *, upstream: bool = False,
          framework: Path | None = None) -> list[str]:
    """Return the mismatches found; an empty list means the copy is the pinned file."""
    record = load_record(vendor_dir)
    try:
        local = digest((vendor_dir / record["file"]).read_bytes())
    except OSError as exc:
        raise RecordError(f"can't read the vendored file: {exc}") from exc
    problems = []
    if local != record["sha256"]:
        problems.append(f"{record['file']} hashes to {local}, VENDORED_FROM says {record['sha256']}")
    if upstream:
        remote = digest(upstream_bytes(record, framework))
        if remote != record["sha256"]:
            problems.append(
                f"{record['repository']}@{record['commit'][:12]}:{record['path']} hashes to {remote},"
                f" VENDORED_FROM says {record['sha256']}"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the vendored cross-pc-ssh helper against its pinned framework commit."
    )
    parser.add_argument("--upstream", action="store_true",
                        help="also compare with the file at the recorded commit")
    parser.add_argument("--framework", type=Path,
                        help="local synth-agent-framework checkout to read the commit from")
    parser.add_argument("--vendor-dir", type=Path, default=VENDOR_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        problems = check(args.vendor_dir, upstream=args.upstream or args.framework is not None,
                         framework=args.framework)
    except RecordError as exc:
        print(f"check_vendor: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"check_vendor: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("check_vendor: vendored helper matches the pinned commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
