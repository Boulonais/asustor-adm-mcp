"""Input validation, secret redaction, sensitive file blocking, and HTTP bearer auth."""

from __future__ import annotations

import hmac
import re

from starlette.responses import JSONResponse

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,255}$")
PS_ARGS_RE = re.compile(r"^[A-Za-z0-9 ,._=-]{1,64}$")
SECRET_RE = re.compile(
    r"(?i)\b([\w.-]*(?:token|passw(?:or)?d|secret|api[_-]?key|authorization)"
    r"[\w.-]*\s*[=:]\s*)(?:Bearer\s+)?\S+"
)
# Matches `.env`, `.env.local`, `.env.production`, `.envrc`, `prod.env`, etc.,
# without matching regular words such as `environment.txt` or `envelope.pdf`.
SENSITIVE_FILE_RE = re.compile(r"(?i)(?:^\.env|\.env$)")


def check_name(name: str) -> str:
    """Validate a Docker container, network, or volume name."""
    if not NAME_RE.match(name or ""):
        raise ValueError("Invalid name (only letters, digits, _ . -)")
    return name


def check_image_name(name: str) -> str:
    """Validate a Docker image reference or ID."""
    if not name or ".." in name or not IMAGE_RE.match(name):
        raise ValueError("Invalid image name or ID")
    return name


def check_ps_args(ps_args: str) -> str:
    """Validate `ps` arguments passed to `/containers/{name}/top`."""
    if not PS_ARGS_RE.match(ps_args or ""):
        raise ValueError("Invalid ps_args")
    return ps_args


def redact(text: str) -> str:
    """Mask typical secret values (tokens, passwords, API keys) in text."""
    return SECRET_RE.sub(r"\1***", text)


def is_sensitive_name(name: str) -> bool:
    """Return True if a single filename/segment matches `.env*` or `*.env`."""
    return bool(SENSITIVE_FILE_RE.search(name or ""))


def is_sensitive_path(path: str) -> bool:
    """Return True if any segment of `path` matches `.env*` or `*.env`."""
    parts = re.split(r"[/\\]", path or "")
    return any(is_sensitive_name(part) for part in parts if part)


def check_not_sensitive(path: str) -> str:
    """Raise PermissionError if `path` refers to a `.env*` or `*.env` entry."""
    if is_sensitive_path(path):
        raise PermissionError("Access to .env files is forbidden")
    return path


class BearerAuth:
    """ASGI middleware: requires `Authorization: Bearer <token>` (except /health)."""

    def __init__(self, app, token: str):
        self.app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                resp = JSONResponse(
                    {"error": "unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)
