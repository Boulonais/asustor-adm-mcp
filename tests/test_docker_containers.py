import json
import struct

import httpx
import pytest

from adm_mcp import config
from adm_mcp.docker import client, containers


def _frame(stream: int, payload: bytes) -> bytes:
    return bytes([stream, 0, 0, 0]) + struct.pack(">I", len(payload)) + payload


def _mock_docker(handler):
    client._transport = httpx.MockTransport(handler)
    config.cfg.docker_host = "http://proxy:2375"


def teardown_function():
    client._transport = None


def _stats_payload(
    cpu_delta: int = 200_000_000,
    sys_delta: int = 4_000_000_000,
    online_cpus: int = 4,
    mem_usage: int = 512 * 1024 * 1024,
    mem_cache: int = 128 * 1024 * 1024,
    mem_limit: int = 2 * 1024**3,
    cgroup_v2: bool = True,
):
    mem_stats = {"inactive_file": mem_cache} if cgroup_v2 else {"cache": mem_cache}
    return {
        "read": "2026-12-10T15:00:00Z",
        "cpu_stats": {
            "cpu_usage": {"total_usage": 1_000_000_000 + cpu_delta},
            "system_cpu_usage": 10_000_000_000 + sys_delta,
            "online_cpus": online_cpus,
        },
        "precpu_stats": {
            "cpu_usage": {"total_usage": 1_000_000_000},
            "system_cpu_usage": 10_000_000_000,
        },
        "memory_stats": {
            "usage": mem_usage,
            "limit": mem_limit,
            "stats": mem_stats,
        },
        "networks": {
            "eth0": {"rx_bytes": 1024 * 1024, "tx_bytes": 2 * 1024 * 1024},
            "eth1": {"rx_bytes": 512 * 1024, "tx_bytes": 0},
        },
        "blkio_stats": {
            "io_service_bytes_recursive": [
                {"op": "read", "value": 4 * 1024 * 1024},
                {"op": "Write", "value": 8 * 1024 * 1024},
                {"op": "sync", "value": 999},
            ]
        },
        "pids_stats": {"current": 42, "limit": 256},
    }


def test_docker_ps_and_projects():
    items = [
        {"Names": ["/sonarr"], "Image": "lscr.io/linuxserver/sonarr", "State": "running",
         "Status": "Up 2 days", "Ports": [{"PrivatePort": 8989, "PublicPort": 8989, "Type": "tcp"}],
         "Labels": {"com.docker.compose.project": "servarr"}},
        {"Names": ["/radarr"], "Image": "x", "State": "exited", "Status": "Exited", "Ports": [],
         "Labels": {"com.docker.compose.project": "servarr"}},
    ]
    _mock_docker(lambda req: httpx.Response(200, json=items))
    ps = containers.list_containers()
    assert [c["name"] for c in ps] == ["radarr", "sonarr"]
    assert containers.list_compose_projects() == [{"project": "servarr", "running": 1, "total": 2}]


def test_docker_inspect_hides_env_values():
    body = {"Name": "/n8n", "Config": {"Image": "n8n", "Env": ["DB_PASSWORD=supersecret", "TZ=UTC"]},
            "State": {"Status": "running"}, "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
            "NetworkSettings": {"Networks": {"proxy": {}}}, "Mounts": []}
    _mock_docker(lambda req: httpx.Response(200, json=body))
    r = containers.inspect_container("n8n")
    assert r["env_names"] == ["DB_PASSWORD", "TZ"]
    assert "supersecret" not in json.dumps(r)


def test_inspect_container_includes_resources_and_ips():
    body = {
        "Name": "/db",
        "Config": {"Image": "postgres:16", "Env": ["POSTGRES_PASSWORD=topsecret"]},
        "State": {"Status": "running"},
        "HostConfig": {
            "RestartPolicy": {"Name": "unless-stopped"},
            "Memory": 1024**3,
            "MemoryReservation": 512 * 1024**2,
            "NanoCpus": 1_500_000_000,
            "PidsLimit": 200,
            "LogConfig": {"Type": "json-file"},
        },
        "NetworkSettings": {
            "Networks": {"backend": {"IPAddress": "172.18.0.5"}, "empty": {}}
        },
        "Mounts": [],
    }
    _mock_docker(lambda req: httpx.Response(200, json=body))
    r = containers.inspect_container("db")
    assert r["resources"] == {
        "memory_limit": "1.0 GiB",
        "memory_reservation": "512.0 MiB",
        "cpus": 1.5,
        "pids_limit": 200,
    }
    assert r["ip_addresses"] == {"backend": "172.18.0.5"}
    assert r["log_driver"] == "json-file"
    assert r["env_names"] == ["POSTGRES_PASSWORD"]
    assert "topsecret" not in json.dumps(r)


def test_inspect_container_cpu_quota_fallback():
    body = {
        "Name": "/app",
        "Config": {"Image": "app", "Env": []},
        "State": {"Status": "running"},
        "HostConfig": {"CpuQuota": 50000, "CpuPeriod": 100000},
        "NetworkSettings": {"Networks": {}},
        "Mounts": [],
    }
    _mock_docker(lambda req: httpx.Response(200, json=body))
    assert containers.inspect_container("app")["resources"]["cpus"] == 0.5


def test_demux_and_raw_logs():
    framed = _frame(1, b"hello\n") + _frame(2, b"error\n")
    assert containers.demux_docker_logs(framed) == "hello\nerror\n"
    assert containers.demux_docker_logs(b"plain tty text\n") == "plain tty text\n"


def test_docker_logs_redacts_and_truncates():
    payload = _frame(1, b"token=abc123 startup\n" + b"x" * 100)
    _mock_docker(lambda req: httpx.Response(200, content=payload))
    config.cfg.max_log_chars = 50
    r = containers.get_container_logs("n8n", lines=10)
    assert r["truncated"] and len(r["logs"]) == 50
    config.cfg.max_log_chars = 16000
    r = containers.get_container_logs("n8n", lines=10)
    assert "abc123" not in r["logs"]


def test_parse_container_stats_v2_and_v1():
    s = containers.parse_container_stats("jellyfin", _stats_payload(cgroup_v2=True))
    assert s["container"] == "jellyfin"
    assert s["cpu_pct"] == 20.0
    assert s["online_cpus"] == 4
    assert s["mem_used"] == "384.0 MiB"
    assert s["mem_limit"] == "2.0 GiB"
    assert s["mem_pct"] == 18.8
    assert s["net_rx"] == "1.5 MiB"
    assert s["net_tx"] == "2.0 MiB"
    assert s["blk_read"] == "4.0 MiB"
    assert s["blk_write"] == "8.0 MiB"
    assert s["pids"] == 42 and s["pids_limit"] == 256

    p_v1 = _stats_payload(cgroup_v2=False)
    p_v1["pids_stats"] = {"current": 7, "limit": 2**63 - 1}
    s_v1 = containers.parse_container_stats("old", p_v1)
    assert s_v1["mem_used"] == "384.0 MiB"
    assert s_v1["pids"] == 7 and s_v1["pids_limit"] is None


def test_get_container_stats_and_stopped_container():
    def handler(req):
        if req.url.path == "/containers/jellyfin/stats":
            assert req.url.params.get("stream") == "0"
            return httpx.Response(200, json=_stats_payload())
        if req.url.path == "/containers/stopped/stats":
            return httpx.Response(200, json={"read": "0001-01-01T00:00:00Z"})
        return httpx.Response(404)

    _mock_docker(handler)
    r = containers.get_container_stats("jellyfin")
    assert r["cpu_pct"] == 20.0
    with pytest.raises(RuntimeError, match="not running"):
        containers.get_container_stats("stopped")


def test_list_container_stats_parallel_sorting_and_error_isolation():
    items = [
        {"Names": ["/alpha"], "Image": "a", "State": "running", "Status": "Up", "Ports": [],
         "Labels": {"com.docker.compose.project": "media"}},
        {"Names": ["/beta"], "Image": "b", "State": "running", "Status": "Up", "Ports": [],
         "Labels": {}},
        {"Names": ["/broken"], "Image": "c", "State": "running", "Status": "Up", "Ports": [],
         "Labels": {}},
    ]

    def handler(req):
        if req.url.path == "/containers/json":
            assert req.url.params.get("all") == "0"
            return httpx.Response(200, json=items)
        if req.url.path == "/containers/alpha/stats":
            return httpx.Response(200, json=_stats_payload(cpu_delta=100_000_000, mem_usage=1024**3, mem_cache=0))
        if req.url.path == "/containers/beta/stats":
            return httpx.Response(200, json=_stats_payload(cpu_delta=500_000_000, mem_usage=256 * 1024**2, mem_cache=0))
        if req.url.path == "/containers/broken/stats":
            return httpx.Response(404)
        return httpx.Response(404)

    _mock_docker(handler)
    by_cpu = containers.list_container_stats("cpu")
    assert [c["container"] for c in by_cpu] == ["beta", "alpha", "broken"]
    assert by_cpu[1]["project"] == "media"
    assert "error" in by_cpu[2]

    by_mem = containers.list_container_stats("memory")
    assert [c["container"] for c in by_mem] == ["alpha", "beta", "broken"]

    by_name = containers.list_container_stats("name")
    assert [c["container"] for c in by_name] == ["alpha", "beta", "broken"]

    with pytest.raises(ValueError, match="sort_by"):
        containers.list_container_stats("disk")


def test_list_container_stats_empty():
    _mock_docker(lambda req: httpx.Response(200, json=[]))
    assert containers.list_container_stats() == []


def test_get_container_top_redacts_cmd_and_validates_ps_args():
    def handler(req):
        if req.url.path == "/containers/app/top":
            return httpx.Response(
                200,
                json={
                    "Titles": ["PID", "USER", "CMD"],
                    "Processes": [["1", "root", "app --token=secret123 --port=8080"]],
                },
            )
        return httpx.Response(409, json={"message": "Container is not running"})

    _mock_docker(handler)
    top = containers.get_container_top("app", ps_args="aux")
    assert top["count"] == 1
    assert "secret123" not in top["processes"][0][2]
    assert "--port=8080" in top["processes"][0][2]

    with pytest.raises(RuntimeError, match="409"):
        containers.get_container_top("stopped")

    with pytest.raises(ValueError, match="ps_args"):
        containers.get_container_top("app", ps_args="aux; rm -rf /")


# --- write mode: restart_container ------------------------------------------
def _enable_write(allow=("lazylibrarian", "sonarr")):
    config.cfg.write_enabled = True
    config.cfg.write_allowlist = frozenset(allow)
    config.cfg.docker_write_host = "http://proxy-write:2375"
    config.cfg.docker_host = "http://proxy:2375"


def _reset_write():
    config.cfg.write_enabled = False
    config.cfg.write_allowlist = frozenset()
    config.cfg.docker_write_host = ""


def test_restart_disabled_by_default():
    with pytest.raises(PermissionError, match="disabled"):
        containers.restart_container("lazylibrarian")


def test_restart_refuses_container_outside_allowlist():
    _enable_write()
    try:
        calls = []
        client._transport = httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(204))
        for name in ("adguardhome", "vaultwarden", "lazylibrarian2", "lazy"):
            with pytest.raises(PermissionError, match="WRITE_ALLOWLIST"):
                containers.restart_container(name)
        assert calls == []
    finally:
        _reset_write()


@pytest.mark.parametrize("bad", ["", "../etc", "a/b", "x;y", "-rf", "a b"])
def test_restart_rejects_invalid_names(bad):
    _enable_write(allow=("ok",))
    try:
        with pytest.raises(ValueError):
            containers.restart_container(bad)
    finally:
        _reset_write()


def test_restart_posts_only_restart_to_write_proxy():
    _enable_write()
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204)

    try:
        client._transport = httpx.MockTransport(handler)
        out = containers.restart_container("lazylibrarian")
    finally:
        _reset_write()
    assert out == {"container": "lazylibrarian", "action": "restart", "status": "restarted"}
    assert len(seen) == 1
    req = seen[0]
    assert req.method == "POST"
    assert req.url.host == "proxy-write"
    assert req.url.path == "/containers/lazylibrarian/restart"
    assert dict(req.url.params) == {"t": "10"}


def test_restart_maps_docker_errors():
    _enable_write()
    try:
        client._transport = httpx.MockTransport(lambda r: httpx.Response(404))
        with pytest.raises(RuntimeError, match="not found"):
            containers.restart_container("sonarr")
        client._transport = httpx.MockTransport(lambda r: httpx.Response(403))
        with pytest.raises(RuntimeError, match="403"):
            containers.restart_container("sonarr")
        client._transport = httpx.MockTransport(lambda r: httpx.Response(500))
        with pytest.raises(httpx.HTTPStatusError):
            containers.restart_container("sonarr")
    finally:
        _reset_write()
