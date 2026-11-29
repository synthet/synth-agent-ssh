"""The server's config: which peers and which local checkouts a tool call may use.

It is the cross-pc-ssh helper's own file, `~/.config/cross-pc-ssh.json`, so the helper and the server can't
disagree about peers. The server reads two keys from it:

    {
      "default_peer": "<ssh alias>",              # optional; must be one of "peers"
      "peers": {"<ssh alias>": {"roots": [...]}}, # the keys are the allowlist; "roots" is the helper's
      "local_roots": ["<folder>", ...]            # checkouts the server may use must sit under one of these
    }

Every check here runs before the helper does, and none of them starts a process (AC-3). A missing file, or a
file without `peers` or `local_roots`, refuses every call rather than falling back to a default.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "cross-pc-ssh.json"

# The same rule the helper applies to --peer: an ssh alias or user@host.
_PEER = re.compile(r"[A-Za-z0-9][\w.@-]*")


class ConfigError(Exception):
    """The config file is missing, unreadable or malformed."""


class Refusal(Exception):
    """A tool call names a peer or a local checkout the config doesn't allow."""


@dataclass(frozen=True)
class Config:
    peers: frozenset[str]
    local_roots: tuple[Path, ...]
    default_peer: str | None
    path: Path

    def check_peer(self, peer: str | None) -> str:
        """Return the peer to use, or refuse: an unknown peer, or none given and no default."""
        name = peer or self.default_peer
        if not name:
            raise Refusal(f"no peer given, and {self.path} has no default_peer")
        if name not in self.peers:
            raise Refusal(f"peer {name!r} isn't one of the peers in {self.path}")
        return name

    def check_checkout(self, checkout: str | os.PathLike[str]) -> Path:
        """Return the checkout as a resolved folder, or refuse one outside every local root."""
        raw = Path(checkout)
        if not raw.is_absolute():
            raise Refusal(f"local checkout must be an absolute path, got {str(checkout)!r}")
        try:
            resolved = raw.resolve(strict=True)
        except OSError:
            raise Refusal(f"local checkout {str(checkout)!r} doesn't exist") from None
        if not resolved.is_dir():
            raise Refusal(f"local checkout {str(checkout)!r} isn't a folder")
        if not any(_inside(resolved, root) for root in self.local_roots):
            raise Refusal(f"local checkout {str(checkout)!r} isn't under any local_roots in {self.path}")
        return resolved


def _inside(child: Path, root: Path) -> bool:
    """True when child is root or below it. Both are resolved; case is folded where the OS ignores it."""
    c, r = os.path.normcase(str(child)), os.path.normcase(str(root))
    return c == r or c.startswith(r.rstrip("\\/") + os.sep)


def load(path: Path = CONFIG_PATH) -> Config:
    """Read and validate the config. Raises ConfigError; never starts a process."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}: add \"peers\" and \"local_roots\" to it") from None
    except (OSError, ValueError) as exc:
        raise ConfigError(f"can't read {path}: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must hold a JSON object")

    peers = data.get("peers")
    if not isinstance(peers, dict) or not peers:
        raise ConfigError(f"{path} has no \"peers\": list each ssh alias the server may use")
    bad = [name for name in peers if not _PEER.fullmatch(name)]
    if bad:
        raise ConfigError(f"{path}: peer names must be ssh aliases or user@host, got {bad!r}")

    roots = data.get("local_roots")
    if not isinstance(roots, list) or not roots or not all(isinstance(r, str) and r for r in roots):
        raise ConfigError(f"{path} has no \"local_roots\": list the folders that hold your checkouts")
    resolved_roots = []
    for root in roots:
        if not Path(root).is_absolute():
            raise ConfigError(f"{path}: local_roots entries must be absolute paths, got {root!r}")
        resolved_roots.append(Path(root).resolve())

    default = data.get("default_peer")
    if default is not None and default not in peers:
        raise ConfigError(f"{path}: default_peer {default!r} isn't one of its peers")

    return Config(
        peers=frozenset(peers),
        local_roots=tuple(resolved_roots),
        default_peer=default,
        path=path,
    )
