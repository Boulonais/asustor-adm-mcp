"""Shared formatting and safe file-reading helpers."""

from __future__ import annotations


def read_text(path: str) -> str:
    """Read a small system text file, returning an empty string on OS errors."""
    try:
        with open(path, "r", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def human(n: int | float) -> str:
    """Format a byte count using binary IEC units (B, KiB, MiB, GiB, TiB)."""
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TiB"
