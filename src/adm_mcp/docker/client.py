"""HTTP client talking to Docker Engine API via docker-socket-proxy."""

from __future__ import annotations

import httpx

from .. import config

# Injectable in tests (httpx.MockTransport).
_transport: httpx.BaseTransport | None = None


def get(endpoint: str, timeout: float = 15, **params) -> httpx.Response:
    """Issue a read-only GET request to the Docker socket proxy."""
    try:
        with httpx.Client(base_url=config.cfg.docker_host, timeout=timeout, transport=_transport) as c:
            r = c.get(endpoint, params=params or None)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Could not reach Docker ({config.cfg.docker_host}): {exc}") from exc
    if r.status_code == 403:
        raise RuntimeError("The docker-socket-proxy rejects this endpoint (403)")
    if r.status_code == 404:
        raise RuntimeError("Not found")
    if r.status_code == 409:
        try:
            msg = r.json().get("message") or r.text
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Conflict (409): {msg.strip()}")
    r.raise_for_status()
    return r


def post_write(
    endpoint: str,
    *,
    timeout: float = 40,
    not_found_msg: str = "Not found",
    **params,
) -> httpx.Response:
    """Issue an opt-in POST request to the isolated write Docker socket proxy."""
    if not config.cfg.docker_write_host:
        raise RuntimeError("DOCKER_WRITE_HOST is not configured")
    try:
        with httpx.Client(
            base_url=config.cfg.docker_write_host,
            timeout=timeout,
            transport=_transport,
        ) as c:
            r = c.post(endpoint, params=params or None)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Could not reach Docker ({config.cfg.docker_write_host}): {exc}") from exc
    if r.status_code == 404:
        raise RuntimeError(not_found_msg)
    if r.status_code == 403:
        raise RuntimeError("The write docker-socket-proxy rejects this endpoint (403)")
    r.raise_for_status()
    return r
