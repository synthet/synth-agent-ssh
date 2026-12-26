# Changelog — Synth Agent SSH

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- HTTP mode for a local MCP gateway: one process for all clients of one user, on 127.0.0.1 with a bearer.
  `mcp-gateway.json` describes it. stdio stays the default. `--version` prints the version, now 0.2.0.
- Project seeded from synthet-code-framework.
