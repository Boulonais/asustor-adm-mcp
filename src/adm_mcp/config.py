"""Environment configuration and write-mode safety validation."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .security import NAME_RE


def _csv(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def _pairs(name: str, default: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for item in _csv(name, default):
        if "=" in item:
            key, value = item.split("=", 1)
            out[key.strip()] = value.strip()
    return out


@dataclass
class Config:
    """Runtime settings loaded from environment variables."""

    file_roots: list[str]
    storage_paths: dict[str, str]
    md_watch: set[str]
    md_labels: dict[str, str]
    nas_conf: str
    docker_host: str
    hidden_names: set[str]
    max_log_chars: int
    write_enabled: bool = False
    write_allowlist: frozenset[str] = frozenset()
    docker_write_host: str = ""

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            file_roots=_csv("FILE_ROOTS"),
            storage_paths=_pairs("STORAGE_PATHS"),
            md_watch=set(_csv("MD_WATCH", "md1")),
            md_labels=_pairs("MD_LABELS"),
            nas_conf=os.getenv("NAS_CONF", "/host/nas.conf"),
            docker_host=os.getenv("DOCKER_HOST", "http://docker-socket-proxy:2375"),
            hidden_names=set(_csv("HIDDEN_NAMES", "#Recycle,@eaDir,@tmp")),
            max_log_chars=int(os.getenv("MAX_LOG_CHARS", "16000")),
            write_enabled=os.getenv("ALLOW_WRITE", "0").strip().lower() in ("1", "true", "yes"),
            write_allowlist=frozenset(_csv("WRITE_ALLOWLIST")),
            docker_write_host=os.getenv("DOCKER_WRITE_HOST", "").strip(),
        )


cfg = Config.from_env()


def validate_write_config(c: Config | None = None) -> None:
    """Fail fast on an unsafe or incomplete write configuration."""
    c = c or cfg
    if not c.write_enabled:
        return
    if not c.write_allowlist:
        raise ValueError("ALLOW_WRITE is set but WRITE_ALLOWLIST is empty")
    bad = [n for n in c.write_allowlist if not NAME_RE.match(n)]
    if bad:
        raise ValueError(f"Invalid names in WRITE_ALLOWLIST: {sorted(bad)}")
    if not c.docker_write_host:
        raise ValueError("ALLOW_WRITE is set but DOCKER_WRITE_HOST is empty")
    if c.docker_write_host == c.docker_host:
        raise ValueError(
            "DOCKER_WRITE_HOST must be a different docker-socket-proxy than "
            "DOCKER_HOST so the read-only proxy keeps POST=0"
        )
