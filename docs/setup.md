---
type: Guide
title: synth-agent-ssh setup
description: Install the synth-agent-ssh MCP server, write its config, register it in each agent harness, set permissions, and know what it can and can't do.
resource: setup.md
tags: [docs, mcp, ssh, setup]
timestamp: 2026-11-29T00:00:00Z
okf_version: 0.1
---

# Setting up synth-agent-ssh

synth-agent-ssh is an MCP server. It speaks stdio, or HTTP behind a local gateway. It lets an agent read this repository's checkout on a paired Windows
PC over SSH: its status, folders, files and git history, or ask a read-only agent there. It wraps the
cross-pc-ssh helper, which finds the peer's checkout by repository identity, so drive letters and folder
names can differ between PCs.

Placeholders below: `<peer>` is an SSH alias from `~/.ssh/config`, `<projects>` is a local folder that
holds your checkouts, `<peer projects>` is the matching folder on the peer.

## 1. Before you start

- Python 3.11 or newer, and the OpenSSH client (`ssh`) on `PATH`.
- Key-based SSH to each peer: `ssh <peer> "echo ok"` must work without a prompt.
- The peer is a Windows PC with Windows PowerShell and git, and has a checkout of the same repository.

## 2. Install

Install the command from GitHub with uv, or from a local checkout with pip:

```powershell
uv tool install git+https://github.com/synthet/synth-agent-ssh
# or
pip install <checkout of synth-agent-ssh>
```

Either puts `synth-agent-ssh` on `PATH`. `python -m synth_agent_ssh` runs the same server. Harnesses
start it themselves; run by hand, it waits silently for MCP messages on stdin.

## 3. Write the config

The server reads the helper's own file, `~/.config/cross-pc-ssh.json` (on Windows,
`%USERPROFILE%\.config\cross-pc-ssh.json`), so the two can't disagree about peers. There is no override
variable, because the helper always reads that path.

```json
{
  "default_peer": "<peer>",
  "peers": {
    "<peer>": {"roots": ["<peer projects>"]}
  },
  "local_roots": ["<projects>"]
}
```

| Key | Used by | Meaning |
|---|---|---|
| `peers` | server and helper | The keys are the only peers a tool call may name. `roots` tells the helper where to search on that peer; without it, the helper searches every fixed drive's `Projects` folder and the remote user's `Projects` folder. |
| `default_peer` | server and helper | The peer used when a call names none. Optional, but it must be one of `peers`. |
| `local_roots` | server | Folders a call's local `checkout` must be inside. Paths are resolved first, so `..`, symlinks and junctions can't escape them. |

The server reads the file on every call, so edits apply without a restart. If the file is missing, or has
no `peers` or no `local_roots`, every call is refused with `config_error`; nothing falls back to a default.

## 4. Register it in your harness

Register it at user level, under the same name everywhere, so tool names stay the same across harnesses.
The examples use `synth-agent-ssh`. Prefer the absolute path of the installed command, since some harnesses
start servers without your shell's `PATH`.

Claude Code:

```powershell
claude mcp add --scope user synth-agent-ssh -- <path to synth-agent-ssh>
```

Cursor (`~/.cursor/mcp.json`), Antigravity app (`~/.gemini/antigravity/mcp_config.json`) and Gemini CLI
(`~/.gemini/settings.json`), under `mcpServers`:

```json
"synth-agent-ssh": {
  "command": "<path to synth-agent-ssh>",
  "args": []
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.synth-agent-ssh]
command = "<path to synth-agent-ssh>"
args = []
enabled = true
```

Antigravity CLI:

```powershell
agy mcp add synth-agent-ssh <path to synth-agent-ssh>
```

The server doesn't depend on its working directory: every tool takes the local checkout's absolute path,
so `agy`'s missing `cwd` option doesn't matter. Check the registration with the harness's own
`mcp list`, then call `ssh_whoami` with a checkout path. It doesn't contact a peer, so it shows whether
the config and `local_roots` are right before SSH is involved.

### Shared mode

A local MCP gateway can start one copy for all sessions of one user, from `mcp-gateway.json`. Run `uv sync` in the
checkout first: the manifest starts the `python.exe` of its `.venv`.

| Variable | Meaning |
|---|---|
| `SYNTH_AGENT_SSH_MCP_TRANSPORT` | `http` turns the mode on; `stdio` is the default |
| `SYNTH_AGENT_SSH_MCP_HOST` | `127.0.0.1`, the only address allowed |
| `SYNTH_AGENT_SSH_MCP_PORT` | The port |
| `SYNTH_AGENT_SSH_MCP_TOKEN` | The bearer. The server doesn't start without it and doesn't pass it on |

- **`PROGRAMDATA` has to reach the server.** Without it the ssh of Windows ends with exit code 255 and no message.
- **Long calls stay alive.** The server reports progress every 20 seconds. Claude Code gives up on a call over HTTP after
  5 minutes without an answer or progress, and `ssh_agent` may take 30.
- **Calls wait for each other.** All tools but `ssh_agent` run one at a time, because the helper writes its location
  cache through one fixed temp file. In shared mode that counts for all sessions together: a peer that is off holds up
  the others for about 10 seconds per call, and a call that hangs for up to 2 minutes.

## 5. Permissions

All seven tools are read-only, and by default they're allowed like any other read-only tool (owner
decision, 2026-11-27). In Claude Code, put this in `~/.claude/settings.json`:

```json
{
  "permissions": {
    "allow": ["mcp__synth-agent-ssh"]
  }
}
```

`ssh_agent` starts a model on the peer, which uses the peer's subscription or API quota and can run for up
to half an hour. To be asked before each one, add an `ask` rule for that tool:

```json
{
  "permissions": {
    "allow": ["mcp__synth-agent-ssh"],
    "ask": ["mcp__synth-agent-ssh__ssh_agent"]
  }
}
```

Other harnesses approve MCP tools in their own settings or prompts; use the same split there.

## Tools

| Tool | Does | Notes |
|---|---|---|
| `ssh_whoami` | This checkout's identity: path, origin, root commits, branch, HEAD | Local only, no peer |
| `ssh_locate` | Finds the peer's checkout of this repository | `rescan` ignores the helper's cache |
| `ssh_status` | Branch, HEAD and `git status` on the peer, next to this checkout's | |
| `ssh_ls` | Lists a folder in the peer checkout | `rel` is relative to the checkout root |
| `ssh_cat` | Prints a text file in the peer checkout | Files that look like secrets are refused; `max_bytes` up to 200 kB |
| `ssh_git` | A read-only git subcommand in the peer checkout | The helper refuses subcommands that write |
| `ssh_agent` | Asks a headless Claude or Codex agent in the peer checkout | Always read-only; 30-minute limit |

Every tool takes `checkout` (this machine's checkout, absolute path); all but `ssh_whoami` also take an
optional `peer`. A result is `{ok, exit_code, stdout, stderr, truncated, timed_out}`; a refused call is
`{ok: false, error: {code, message}}` with code `refused`, `config_error` or `runner_error`.

## What it can and can't do

- **No writes on the peer.** No tool exposes the helper's `--allow-edits`, its `--path` override, or a
  free-form command, and arguments that spell or shorten those options are refused. `ssh_agent` runs the
  peer's agent in read-only mode.
- **A guard rail, not a security boundary.** The SSH key itself grants a full shell on the peer. The server
  keeps agents scoped to one repository; it doesn't protect the peer from someone holding the key.
- **Limits.** stdout and stderr are each capped at 200 kB and marked `truncated`. Calls stop after 120 s
  (`ssh_agent`: 30 minutes), and the whole process tree, ssh included, is stopped with them.
- **One at a time.** Calls that can search the peer run one after another, because the helper's location
  cache is written through a single temp file. `ssh_agent` runs beside them.
- **Audit log.** Every call, refused or not, appends one JSON line to
  `~/.local/state/synth-agent-ssh/audit.jsonl`: time, tool, peer, checkout, exit code, output sizes,
  `truncated`, `timed_out`, duration and refusal code. Arguments, file contents and prompts are never
  written there.
