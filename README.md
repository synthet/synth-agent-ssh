# Synth Agent SSH

MCP server for repo-scoped work on a paired PC over SSH, built on the cross-pc-ssh helper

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
