# Synth Agent SSH

MCP server for repo-scoped work on a paired PC over SSH, built on the cross-pc-ssh helper

Agents get seven read-only tools (`ssh_whoami`, `ssh_locate`, `ssh_status`, `ssh_ls`, `ssh_cat`,
`ssh_git`, `ssh_agent`) for this repository's checkout on a paired Windows PC. Peers and local checkouts
must be listed in the owner's config, every call is audited, and nothing can change files on the peer.

```powershell
uv tool install git+https://github.com/synthet/synth-agent-ssh
claude mcp add --scope user synth-agent-ssh -- <path to synth-agent-ssh>
```

Then write `~/.config/cross-pc-ssh.json` with `peers` and `local_roots`. [docs/setup.md](docs/setup.md)
covers the config, every harness, permissions and limits; [docs/specs/mcp-service](docs/specs/mcp-service/spec.md)
is the spec.

Seeded from **synthet-code-framework**. Agent scaffolding lives in `.claude/`, `.cursor/`,
`.agents/`, `.codex/`, `.agent/`, and `.agent-memory/`. Start with [`CLAUDE.md`](CLAUDE.md)
and [`AGENTS.md`](AGENTS.md); Codex setup is documented in [`.codex/README.md`](.codex/README.md).

Fill in build/test/lint commands in `CLAUDE.md` + `AGENTS.md`, choose a backlog provider,
and fill optional provider IDs (for example, GitHub Projects IDs) only when that provider needs them
(search for `TODO(` markers).

## Vendored helper

`src/synth_agent_ssh/vendor/cross_pc_ssh.py` is the cross-pc-ssh helper from
[synth-agent-framework](https://github.com/synthet/synth-agent-framework), copied without changes.
`VENDORED_FROM` next to it records the commit, the path and the SHA-256. Don't edit the copy: to update it,
copy the file from a newer framework commit, update `VENDORED_FROM`, then run
`python scripts/check_vendor.py --upstream`. CI runs the same check.
