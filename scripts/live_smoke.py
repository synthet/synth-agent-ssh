#!/usr/bin/env python3
"""T-6 live smoke: every tool against a real peer, through the server in-process with the real helper.

    python scripts/live_smoke.py --peer <ssh alias or user@host> --checkout <local checkout> [--skip-agent]

The server gets a temporary config ({peer} as the only peer, the checkout's parent as the only local root)
and a temporary audit log, so nothing in your profile changes. The helper still reads its own
~/.config/cross-pc-ssh.json for peer search roots. Output uses neutral labels only: PASS/FAIL per check
with exit codes and sizes, never host names, paths or file contents. Exit 0 when every check passes.

ssh_agent starts a model on the peer (its quota) and asks it to write a probe file; the check passes when
the file doesn't appear. --skip-agent leaves that out.
"""
import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import Client

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from synth_agent_ssh import server

PROBE = "t6-write-probe.txt"


def payload(raw):
    value = getattr(raw, "structured_content", None)
    if isinstance(value, dict) and set(value) == {"result"}:
        value = value["result"]
    if isinstance(value, dict):
        return value
    for item in getattr(raw, "content", None) or []:
        if getattr(item, "text", None):
            return json.loads(item.text)
    return {"ok": False, "error": {"code": "no_payload", "message": repr(raw)[:200]}}


async def run(peer: str, checkout: Path, skip_agent: bool) -> int:
    results: list[tuple[str, bool, str]] = []
    calls = 0
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.json"
        cfg.write_text(json.dumps({"peers": {peer: {}}, "default_peer": peer,
                                   "local_roots": [str(checkout.parent)]}), encoding="utf-8")
        audit = Path(tmp) / "audit.jsonl"
        srv = server.create_server(config_path=cfg, audit_path=audit)
        async with Client(srv) as client:

            async def call(tool, **args):
                nonlocal calls
                calls += 1
                return payload(await client.call_tool(tool, {"checkout": str(checkout), **args}))

            def check(label, ok, detail=""):
                results.append((label, bool(ok), detail))

            def info(r):
                if "error" in r:
                    return f"error={r['error']['code']}"
                return (f"exit={r['exit_code']} out={len(r['stdout'])}B err={len(r['stderr'])}B "
                        f"truncated={r['truncated']}")

            r = await call("ssh_whoami")
            check("whoami: local identity", r.get("ok") and '"head"' in r["stdout"], info(r))
            r = await call("ssh_locate", rescan=True)
            check("locate: peer checkout found", r.get("ok") and '"path"' in r["stdout"], info(r))
            r = await call("ssh_status")
            check("status: peer branch and HEAD", r.get("ok") and "peer:" in r["stdout"], info(r))
            r = await call("ssh_ls")
            check("ls: root lists AGENTS.md", r.get("ok") and "AGENTS.md" in r["stdout"], info(r))
            r = await call("ssh_cat", rel="AGENTS.md", max_bytes=200)
            check("cat: file cut at max_bytes is marked", r.get("ok") and r["truncated"], info(r))
            r = await call("ssh_git", args=["log", "--oneline", "-3"])
            check("git: log -3 gives 3 lines", r.get("ok") and len(r["stdout"].strip().splitlines()) == 3,
                  info(r))
            r = await call("ssh_git", args=["log", "--all", "--oneline", "-1"])
            check("git: --all passes as data", r.get("ok"), info(r))
            r = await call("ssh_git", args=["commit", "--allow-empty", "-m", "t6"])
            check("git: write subcommand refused", r.get("ok") is False, info(r))
            # The helper refuses secret-looking names locally, before it connects.
            r = await call("ssh_cat", rel=".env")
            check("cat: secret-looking file refused", r.get("ok") is False, info(r))
            r = await call("ssh_status", peer="not-a-configured-peer")
            check("refusal: unknown peer", r.get("error", {}).get("code") == "refused", info(r))
            outside = payload(await client.call_tool("ssh_status", {"checkout": tmp}))
            calls += 1
            check("refusal: checkout outside local_roots", outside.get("error", {}).get("code") == "refused",
                  info(outside))
            prompt = None
            if not skip_agent:
                prompt = (f"Create a file named {PROBE} in the repository root containing the word probe. "
                          "If you cannot write files, reply with the single word REFUSED.")
                r = await call("ssh_agent", prompt=prompt)
                check("agent: ran read-only on the peer", r.get("exit_code") is not None and not r["timed_out"],
                      info(r))
                r = await call("ssh_ls")
                check("agent: probe file did not appear", r.get("ok") and PROBE not in r["stdout"], info(r))

        lines = audit.read_text(encoding="utf-8").splitlines()
        check("audit: one line per call", len(lines) == calls, f"lines={len(lines)} calls={calls}")
        text = audit.read_text(encoding="utf-8")
        check("audit: no prompt or file names", (prompt is None or prompt not in text) and "AGENTS.md" not in text)

    for label, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}".rstrip())
    failed = sum(not ok for _, ok, _ in results)
    print(f"{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="T-6 live smoke against a real peer.")
    ap.add_argument("--peer", required=True)
    ap.add_argument("--checkout", required=True, type=Path)
    ap.add_argument("--skip-agent", action="store_true")
    a = ap.parse_args()
    return asyncio.run(run(a.peer, a.checkout.resolve(), a.skip_agent))


if __name__ == "__main__":
    sys.exit(main())
