import asyncio

import pytest
from starlette.responses import PlainTextResponse

from adm_mcp import config, security


def test_check_name():
    assert security.check_name("sonarr-anime") == "sonarr-anime"
    for bad in ("--rm", "-x", "a b", "a/b", ""):
        with pytest.raises(ValueError):
            security.check_name(bad)


def test_check_image_name():
    assert security.check_image_name("lscr.io/linuxserver/sonarr:latest")
    for bad in ("", "../etc", "foo/../bar", "a b", "img?x=1"):
        with pytest.raises(ValueError):
            security.check_image_name(bad)


def test_check_ps_args():
    assert security.check_ps_args("aux") == "aux"
    for bad in ("", "aux; rm -rf /", "aux | cat"):
        with pytest.raises(ValueError):
            security.check_ps_args(bad)


def test_redact():
    out = security.redact("api_key=abc123 password: hunter2 Authorization: Bearer xyz normal")
    assert "abc123" not in out and "hunter2" not in out and "xyz" not in out
    assert "normal" in out


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".ENV",
        ".env.local",
        ".env.production",
        ".env.example",
        ".env_secret",
        ".env-prod",
        ".envrc",
        "prod.env",
        "docker.env",
    ],
)
def test_sensitive_file_names_detected(name):
    assert security.is_sensitive_name(name) is True
    assert security.is_sensitive_path(f"/volume1/app/{name}") is True
    assert security.is_sensitive_path(f"C:\\data\\{name}") is True
    with pytest.raises(PermissionError, match=".env"):
        security.check_not_sensitive(f"/volume1/app/{name}")


@pytest.mark.parametrize(
    "name",
    [
        "environment.txt",
        "envelope.pdf",
        "env_notes.md",
        ".gitignore",
        "compose.yaml",
    ],
)
def test_non_sensitive_names_allowed(name):
    assert security.is_sensitive_name(name) is False
    assert security.is_sensitive_path(f"/volume1/app/{name}") is False
    assert security.check_not_sensitive(f"/volume1/app/{name}") == f"/volume1/app/{name}"


def test_validate_write_config():
    off = config.Config.from_env()
    off.write_enabled = False
    config.validate_write_config(off)  # nothing to validate when disabled

    def mk(**kw):
        c = config.Config.from_env()
        c.write_enabled = True
        c.docker_host = "http://proxy:2375"
        c.docker_write_host = "http://proxy-write:2375"
        c.write_allowlist = frozenset({"sonarr"})
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    config.validate_write_config(mk())
    with pytest.raises(ValueError, match="empty"):
        config.validate_write_config(mk(write_allowlist=frozenset()))
    with pytest.raises(ValueError, match="Invalid"):
        config.validate_write_config(mk(write_allowlist=frozenset({"../x"})))
    with pytest.raises(ValueError, match="DOCKER_WRITE_HOST is empty"):
        config.validate_write_config(mk(docker_write_host=""))
    with pytest.raises(ValueError, match="different"):
        config.validate_write_config(mk(docker_write_host="http://proxy:2375"))


def test_bearer_auth_middleware():
    async def ok_app(scope, receive, send):
        resp = PlainTextResponse("ok")
        await resp(scope, receive, send)

    app = security.BearerAuth(ok_app, "super-secret-token-value-1234")

    async def call(path: str, auth: str | None = None):
        headers = [(b"authorization", auth.encode())] if auth is not None else []
        scope = {"type": "http", "path": path, "headers": headers}
        captured = {}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
            elif message["type"] == "http.response.body":
                captured["body"] = message.get("body", b"")

        await app(scope, receive, send)
        return captured

    assert asyncio.run(call("/health"))["status"] == 200
    assert asyncio.run(call("/mcp"))["status"] == 401
    assert asyncio.run(call("/mcp", "Bearer wrong"))["status"] == 401
    assert asyncio.run(call("/mcp", "Bearer super-secret-token-value-1234"))["status"] == 200
