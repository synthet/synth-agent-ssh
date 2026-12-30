# Changelog — Synth Agent SSH

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Vendored cross-pc-ssh helper updated to synth-agent-framework 73045d0. Each process now saves the location cache
  through its own temp file, so tool calls no longer wait for each other, and a peer that is off no longer holds
  up other sessions. When ssh can't connect, the error names the address the alias resolves to.

### Added

- HTTP mode for a local MCP gateway: one process for all clients of one user, on 127.0.0.1 with a bearer.
  `mcp-gateway.json` describes it. stdio stays the default. `--version` prints the version, now 0.2.0.
- Project seeded from synthet-code-framework.
