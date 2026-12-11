"""MCP server (streamable HTTP) with bearer token authentication."""

from __future__ import annotations

import logging
import os

import uvicorn
from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.responses import PlainTextResponse

from . import config
from .adm import ADM_TOOLS
from .docker import DOCKER_READ_TOOLS, DOCKER_WRITE_TOOLS
from .security import BearerAuth

log = logging.getLogger("asustor-adm-mcp")

# All four MCP hints, explicit booleans (required by e.g. the OpenAI directory).
# Every default tool only reads from the local NAS (/proc, /sys, allowed roots,
# and GET requests to the docker-socket-proxy), so one shared constant fits all.
READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

# The only write action. Disruptive but not destructive: the container comes
# back up. Same four explicit booleans as above.
WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)

TOOLS = [*ADM_TOOLS, *DOCKER_READ_TOOLS]

# Registered only when ALLOW_WRITE=1 (see build_mcp).
WRITE_TOOLS = [*DOCKER_WRITE_TOOLS]

BASE_INSTRUCTIONS = (
    "Read-only queries for an Asustor NAS (ADM) and Docker: system, disks, RAID, "
    "space, files (names only, never contents or .env files) and Docker state/metrics. "
    "Modifies nothing."
)

WRITE_INSTRUCTIONS = (
    "Write mode is ON: the only action available is restart_container, limited "
    "to the owner's allowlist. Everything else is read-only. Ask the person "
    "before restarting anything, and never retry a failed restart in a loop."
)


def build_instructions(notes: str = "", write: bool = False) -> str:
    """Server instructions + owner notes (NAS_NOTES) so the client knows the
    real architecture and does not have to guess it."""
    base = f"{BASE_INSTRUCTIONS}\n\n{WRITE_INSTRUCTIONS}" if write else BASE_INSTRUCTIONS
    notes = notes.replace("\\n", "\n").strip()
    if not notes:
        return base
    return f"{base}\n\nOwner notes about this NAS:\n{notes}"


def build_mcp(notes: str = "", write: bool | None = None) -> FastMCP:
    """Assemble the FastMCP instance with ADM and Docker tools."""
    write = config.cfg.write_enabled if write is None else write
    mcp = FastMCP("asustor-adm-mcp", instructions=build_instructions(notes, write))
    for fn in TOOLS:
        mcp.tool(annotations=READ_ONLY)(fn)
    if write:
        for fn in WRITE_TOOLS:
            mcp.tool(annotations=WRITE)(fn)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request):
        return PlainTextResponse("ok")

    return mcp


def build_app(token: str, notes: str = ""):
    """Build the authenticated ASGI application."""
    if len(token) < 24:
        raise SystemExit("MCP_TOKEN must be at least 24 characters long (openssl rand -hex 32)")
    config.validate_write_config()
    mcp = build_mcp(notes)
    return BearerAuth(mcp.http_app(transport="streamable-http"), token)


def main() -> None:
    """CLI / container entry point."""
    logging.basicConfig(level=logging.INFO)
    app = build_app(os.getenv("MCP_TOKEN", ""), os.getenv("NAS_NOTES", ""))
    host = os.getenv("MCP_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_PORT", "8088"))
    log.info("Listening on http://%s:%s/mcp", host, port)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
