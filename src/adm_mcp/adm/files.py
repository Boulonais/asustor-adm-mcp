"""Read-only file metadata confined to FILE_ROOTS with strict .env blocking."""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time

from .. import config
from ..formatting import human
from ..security import check_not_sensitive, is_sensitive_name, is_sensitive_path


def _roots() -> list[str]:
    return [os.path.realpath(r) for r in config.cfg.file_roots if os.path.isdir(r)]


def safe_path(path: str) -> str:
    """Resolve `path` inside FILE_ROOTS and block `.env*` / `*.env` paths and symlinks."""
    if not path or not os.path.isabs(path):
        raise ValueError("Path must be absolute")
    check_not_sensitive(path)
    real = os.path.realpath(path)
    for root in _roots():
        if real == root or real.startswith(root + os.sep):
            check_not_sensitive(real)
            return real
    raise ValueError("Path outside the allowed roots")


def _hidden(name: str) -> bool:
    return (
        name in config.cfg.hidden_names
        or name[:1] in (".", "@", "#")
        or is_sensitive_name(name)
    )


def _has_hidden_component(path: str, bases: list[str]) -> bool:
    if is_sensitive_path(path):
        return True
    for base in bases:
        if path == base:
            return False
        prefix = base.rstrip(os.sep) + os.sep
        if path.startswith(prefix):
            rel = path[len(prefix) :]
            return any(_hidden(part) for part in rel.split(os.sep) if part)
    return False


def list_directory(path: str = "", limit: int = 200) -> dict:
    """List directory entries (names and metadata only) inside FILE_ROOTS."""
    limit = max(1, min(limit, 1000))
    if not path:
        return {"roots": _roots()}
    real = safe_path(path)
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if _hidden(e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            is_dir = e.is_dir(follow_symlinks=False)
            entries.append(
                {
                    "name": e.name,
                    "type": "dir" if is_dir else "file",
                    "size": None if is_dir else human(st.st_size),
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                }
            )
    entries.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
    return {
        "path": real,
        "total": len(entries),
        "truncated": len(entries) > limit,
        "entries": entries[:limit],
    }


def search_files(query: str, path: str = "", limit: int = 50, timeout: int = 20) -> dict:
    """Name search (substring, case-insensitive). Limited in results and time
    so the disks are not hammered. Never returns hidden or `.env` paths."""
    if not query or len(query) > 100 or "\x00" in query:
        raise ValueError("Invalid query (1-100 characters)")
    limit = max(1, min(limit, 200))
    timeout = max(1, min(timeout, 60))
    bases = [safe_path(path)] if path else _roots()
    if not bases:
        raise ValueError("No roots configured (FILE_ROOTS)")

    pattern = "*" + re.sub(r"([\\*?\[\]])", r"\\\1", query) + "*"
    prune: list[str] = []
    for n in sorted(config.cfg.hidden_names):
        prune += ["-name", n, "-o"]
    for prefix_glob in (".*", "@*", "#*"):
        prune += ["-name", prefix_glob, "-o"]
    prune += ["-iname", "*.env", "-o"]
    cmd = ["find", *bases, "(", *prune[:-1], ")", "-prune", "-o", "-iname", pattern, "-print"]

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    results: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            candidate = line.rstrip("\n")
            if _has_hidden_component(candidate, bases):
                continue
            results.append(candidate)
            if len(results) >= limit:
                proc.kill()
                break
    finally:
        timer.cancel()
        proc.wait()
    return {
        "query": query,
        "count": len(results),
        "truncated": len(results) >= limit,
        "timed_out": timed_out.is_set(),
        "results": results,
    }
