<img src="assets/icon-256.png" width="96" height="96" alt="Synth Agent SSH icon">

# Synth Agent SSH

MCP server for repo-scoped work on a paired PC over SSH, built on the cross-pc-ssh helper.

Agents get seven read-only tools for this repository's checkout on a paired Windows PC. Peers and local
checkouts must be listed in the owner's config, every call is audited, and nothing can change files on the
peer. The peer's checkout is found by repository identity, so drive letters and folder names can differ
between PCs.

## Requirements

- Python 3.11 or newer, and the OpenSSH client (`ssh`) on `PATH`.
- Key-based SSH to each peer: `ssh <peer> "echo ok"` works without a prompt.
- The peer is a Windows PC with Windows PowerShell and git, and has a checkout of the same repository.

## Quick start

1. Install the command:

   ```powershell
   uv tool install git+https://github.com/synthet/synth-agent-ssh
   ```

2. Write `~/.config/cross-pc-ssh.json` (on Windows, `%USERPROFILE%\.config\cross-pc-ssh.json`):

   ```json
   {
     "default_peer": "<peer>",
     "peers": { "<peer>": { "roots": ["<peer projects folder>"] } },
     "local_roots": ["<local projects folder>"]
   }
   ```

3. Register it in your harness, for example Claude Code:

   ```powershell
   claude mcp add --scope user synth-agent-ssh -- <path to synth-agent-ssh>
   ```

[docs/setup.md](docs/setup.md) covers every config key, the other harnesses, permissions and limits;
[docs/specs/mcp-service](docs/specs/mcp-service/spec.md) is the spec.

## One process for all sessions

A local MCP gateway can run one copy for all clients of one user. [`mcp-gateway.json`](mcp-gateway.json) describes the
start, and [docs/setup.md](docs/setup.md#shared-mode) the variables. Without them the server speaks stdio as before.

## Tools

| Tool | What it does |
|---|---|
| `ssh_whoami` | This checkout's identity: path, origin, root commits, branch and HEAD. Doesn't contact a peer. |
| `ssh_locate` | Finds the peer's checkout of this repository and says how it matched. |
| `ssh_status` | Branch, HEAD and git status on the peer, next to this checkout's branch and HEAD. |
| `ssh_ls` | Lists a folder inside the peer checkout. |
| `ssh_cat` | Prints a text file inside the peer checkout. Files that look like secrets are refused. |
| `ssh_git` | Runs a read-only git subcommand in the peer checkout. |
| `ssh_agent` | Asks a headless, read-only agent in the peer checkout. It uses the peer's model quota. |

Output is capped and marked when truncated. A call that names a peer or checkout outside the config is
refused with `config_error`.

## Development

```bash
pip install -e . ruff pytest
ruff check src tests scripts/check_vendor.py scripts/live_smoke.py
python scripts/check_vendor.py --upstream
python -m pytest
```

CI runs the same checks on Python 3.11.

## Vendored helper



`src/synth_agent_ssh/vendor/cross_pc_ssh.py` is the cross-pc-ssh helper from

[synth-agent-framework](https://github.com/synthet/synth-agent-framework), copied without changes.

`VENDORED_FROM` next to it records the commit, the path and the SHA-256. Don't edit the copy: to update it,

copy the file from a newer framework commit, update `VENDORED_FROM`, then run

`python scripts/check_vendor.py --upstream`. CI runs the same check.

## Agent scaffolding

The repository was seeded from [synth-agent-framework](https://github.com/synthet/synth-agent-framework).
Agent instructions live in [`CLAUDE.md`](CLAUDE.md) and [`AGENTS.md`](AGENTS.md), with harness files in
`.claude/`, `.cursor/`, `.agents/`, `.codex/`, `.agent/` and `.agent-memory/`.

## License

MIT. See [LICENSE](LICENSE).
