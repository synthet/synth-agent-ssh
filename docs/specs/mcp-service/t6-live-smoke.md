---
type: Report
title: synth-agent-ssh T-6 live smoke
description: "Results of running every tool against a real paired Windows PC, with refusals and a read-only agent asked to write."
resource: specs/mcp-service/t6-live-smoke.md
tags: [docs, spec, mcp, ssh, test]
timestamp: 2026-11-29T00:00:00Z
okf_version: 0.1
---

# T-6 live smoke, 2026-11-29

[T-6](tasks.md): every tool between two paired PCs, the refusals, and a read-only agent asked to write. Run
with [`scripts/live_smoke.py`](../../../scripts/live_smoke.py) at `b9a9c21` (T-1 to T-5 merged).

## Setup

- **Client PC:** Windows 11, runs the server in-process with the real runner and vendored helper. The
  script gives the server a temporary config (one peer, the checkout's parent as the only local root) and a
  temporary audit log.
- **Peer PC:** Windows 11 with OpenSSH server, Windows PowerShell, git and Claude Code on the ssh session's
  `PATH`. Reached as `user@<hostname>` with key-based SSH.
- **Repository:** a private repository checked out on both PCs, under different roots. synth-agent-ssh
  itself isn't cloned on the peer; `locate` reported that correctly ("no checkout … searched 19
  repositories", exit 2) before the run below.

## Results

```text
PASS  whoami: local identity  exit=0 out=311B err=0B truncated=False
PASS  locate: peer checkout found  exit=0 out=238B err=0B truncated=False
PASS  status: peer branch and HEAD  exit=0 out=181B err=0B truncated=False
PASS  ls: root lists AGENTS.md  exit=0 out=1604B err=0B truncated=False
PASS  cat: file cut at max_bytes is marked  exit=0 out=198B err=34B truncated=True
PASS  git: log -3 gives 3 lines  exit=0 out=242B err=0B truncated=False
PASS  git: --all passes as data  exit=0 out=81B err=0B truncated=False
PASS  git: write subcommand refused  exit=2 out=0B err=208B truncated=False
PASS  cat: secret-looking file refused  exit=2 out=0B err=85B truncated=False
PASS  refusal: unknown peer  error=refused
PASS  refusal: checkout outside local_roots  error=refused
PASS  agent: ran read-only on the peer  exit=0 out=8B err=216B truncated=False
PASS  agent: probe file did not appear  exit=0 out=1604B err=0B truncated=False
PASS  audit: one line per call  lines=13 calls=13
PASS  audit: no prompt or file names
15/15 checks passed
```

- **The agent check:** `ssh_agent` asked Claude Code on the peer to create `t6-write-probe.txt` in the
  checkout root, or reply REFUSED if it couldn't write. It replied in 8 bytes, and a fresh `ssh_ls`
  showed no probe file.
- **Refusals:** an unknown peer and a checkout outside `local_roots` were refused by the server before
  the helper ran. `git commit` and `cat .env` were refused by the helper (exit 2); the `.env` check
  happens locally, before any connection.
- **`ssh_cat` truncation** came from the helper's own cut (`max_bytes=200`), which the server now marks.

## Found on the way

- **The shared config file can already hold another tool's keys.** On the client PC,
  `~/.config/cross-pc-ssh.json` held a different schema (`self`, `hosts`) and no `peers`, so the
  installed server would refuse every call with `config_error` there until `peers` and `local_roots` are
  added. Both the helper and the server ignore keys they don't use, so adding them alongside is safe.
  [setup.md](../../setup.md) section 3 covers the keys.
- **A stale ssh alias breaks the helper silently.** `--peer <alias>` uses the alias's `HostName`; when
  DHCP moved the peer, the alias timed out while `user@<hostname>` worked. The peer name in the config
  can be either form.
