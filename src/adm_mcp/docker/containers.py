"""Docker container inspection, live stats, processes, logs, and allowlisted restart."""

from __future__ import annotations

import struct
from concurrent.futures import ThreadPoolExecutor

from .. import config
from ..formatting import human
from ..security import check_name, check_ps_args, redact
from . import client


def _ports(ports: list[dict]) -> list[str]:
    out = []
    for p in ports or []:
        base = f"{p.get('PrivatePort')}/{p.get('Type')}"
        out.append(f"{p['PublicPort']}->{base}" if p.get("PublicPort") else base)
    return sorted(set(out))


def list_containers(all: bool = True) -> list[dict]:
    """List Docker containers (running and optionally stopped)."""
    items = client.get("/containers/json", all=1 if all else 0).json()
    return [
        {
            "name": (i["Names"][0] if i.get("Names") else i["Id"][:12]).lstrip("/"),
            "image": i.get("Image"),
            "state": i.get("State"),
            "status": i.get("Status"),
            "ports": _ports(i.get("Ports", [])),
            "project": (i.get("Labels") or {}).get("com.docker.compose.project"),
        }
        for i in sorted(items, key=lambda x: (x.get("Names") or [""])[0])
    ]


def list_compose_projects() -> list[dict]:
    """Summarize Docker Compose projects with running vs. total container counts."""
    projects: dict[str, dict] = {}
    for c in list_containers(all=True):
        name = c["project"] or "(no compose project)"
        p = projects.setdefault(name, {"project": name, "running": 0, "total": 0})
        p["total"] += 1
        p["running"] += 1 if c["state"] == "running" else 0
    return sorted(projects.values(), key=lambda p: p["project"])


def _container_resource_limits(hc: dict) -> dict:
    mem_limit = hc.get("Memory") or 0
    mem_res = hc.get("MemoryReservation") or 0
    nano_cpus = hc.get("NanoCpus") or 0
    cpu_quota = hc.get("CpuQuota") or 0
    cpu_period = hc.get("CpuPeriod") or 0
    if nano_cpus > 0:
        cpus = round(nano_cpus / 1e9, 2)
    elif cpu_quota > 0 and cpu_period > 0:
        cpus = round(cpu_quota / cpu_period, 2)
    else:
        cpus = None
    pids_limit = hc.get("PidsLimit")
    return {
        "memory_limit": human(mem_limit) if mem_limit > 0 else None,
        "memory_reservation": human(mem_res) if mem_res > 0 else None,
        "cpus": cpus,
        "pids_limit": pids_limit if pids_limit and pids_limit > 0 else None,
    }


def inspect_container(name: str) -> dict:
    """Inspect a container's state, mounts, networks, resource limits, and env names."""
    d = client.get(f"/containers/{check_name(name)}/json").json()
    st, cfg_, hc = d.get("State", {}), d.get("Config", {}), d.get("HostConfig", {})
    nets = d.get("NetworkSettings", {}).get("Networks") or {}
    ip_addresses = {
        net: info.get("IPAddress")
        for net, info in sorted(nets.items())
        if isinstance(info, dict) and info.get("IPAddress")
    }
    return {
        "name": d.get("Name", "").lstrip("/"),
        "image": cfg_.get("Image"),
        "state": st.get("Status"),
        "started_at": st.get("StartedAt"),
        "exit_code": st.get("ExitCode"),
        "oom_killed": st.get("OOMKilled"),
        "health": (st.get("Health") or {}).get("Status"),
        "restart_policy": hc.get("RestartPolicy", {}).get("Name"),
        "restart_count": d.get("RestartCount"),
        "network_mode": hc.get("NetworkMode"),
        "networks": sorted(nets.keys()),
        "ip_addresses": ip_addresses,
        "resources": _container_resource_limits(hc),
        "log_driver": (hc.get("LogConfig") or {}).get("Type"),
        "mounts": [
            {"src": m.get("Source"), "dst": m.get("Destination"), "rw": m.get("RW")}
            for m in d.get("Mounts", [])
        ],
        # Only the variable NAMES: the values may be secrets.
        "env_names": sorted(e.split("=", 1)[0] for e in (cfg_.get("Env") or [])),
    }


def parse_container_stats(name: str, snapshot: dict) -> dict:
    """Compute a human-readable CPU/RAM/network/block/PIDs summary from a
    Docker `/containers/{name}/stats?stream=0` snapshot (cgroup v1 and v2)."""
    cpu = snapshot.get("cpu_stats") or {}
    precpu = snapshot.get("precpu_stats") or {}
    cpu_total = (cpu.get("cpu_usage") or {}).get("total_usage") or 0
    precpu_total = (precpu.get("cpu_usage") or {}).get("total_usage") or 0
    cpu_delta = cpu_total - precpu_total
    system_delta = (cpu.get("system_cpu_usage") or 0) - (precpu.get("system_cpu_usage") or 0)
    online_cpus = (
        cpu.get("online_cpus")
        or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or [])
        or 1
    )
    cpu_pct = (
        round((cpu_delta / system_delta) * online_cpus * 100.0, 2)
        if system_delta > 0 and cpu_delta > 0
        else 0.0
    )

    mem = snapshot.get("memory_stats") or {}
    usage = mem.get("usage") or 0
    # Match `docker stats`: subtract reclaimable page cache (cgroup v2 inactive_file, v1 cache).
    mem_detail = mem.get("stats") or {}
    cache = mem_detail.get("inactive_file")
    if cache is None:
        cache = mem_detail.get("total_inactive_file")
    if cache is None:
        cache = mem_detail.get("cache") or 0
    mem_used = max(usage - cache, 0)
    mem_limit = mem.get("limit") or 0
    mem_pct = round(100.0 * mem_used / mem_limit, 1) if mem_limit > 0 else None

    nets = snapshot.get("networks") or {}
    net_rx = sum((n.get("rx_bytes") or 0) for n in nets.values() if isinstance(n, dict))
    net_tx = sum((n.get("tx_bytes") or 0) for n in nets.values() if isinstance(n, dict))

    blk = (snapshot.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    blk_read = sum((e.get("value") or 0) for e in blk if str(e.get("op", "")).lower() == "read")
    blk_write = sum((e.get("value") or 0) for e in blk if str(e.get("op", "")).lower() == "write")

    pids_stats = snapshot.get("pids_stats") or {}
    pids = pids_stats.get("current")
    pids_limit = pids_stats.get("limit")
    if not pids_limit or pids_limit >= 2**60:
        pids_limit = None

    return {
        "container": name,
        "cpu_pct": cpu_pct,
        "online_cpus": online_cpus,
        "mem_used": human(mem_used),
        "mem_used_bytes": mem_used,
        "mem_limit": human(mem_limit) if mem_limit else None,
        "mem_limit_bytes": mem_limit or None,
        "mem_pct": mem_pct,
        "net_rx": human(net_rx),
        "net_tx": human(net_tx),
        "blk_read": human(blk_read),
        "blk_write": human(blk_write),
        "pids": pids,
        "pids_limit": pids_limit,
    }


def get_container_stats(name: str) -> dict:
    """Point-in-time CPU, memory, network I/O, block I/O and PIDs snapshot for
    one running container (like `docker stats --no-stream`)."""
    name = check_name(name)
    snapshot = client.get(f"/containers/{name}/stats", timeout=15, stream=0).json()
    if str(snapshot.get("read", "")).startswith("0001-01-01"):
        raise RuntimeError(f"Container '{name}' is not running")
    return parse_container_stats(name, snapshot)


def list_container_stats(sort_by: str = "cpu") -> list[dict]:
    """Resource usage (CPU, RAM, network/block I/O, PIDs) for all running
    containers, fetched in parallel. `sort_by`: 'cpu', 'memory' or 'name'."""
    if sort_by not in ("cpu", "memory", "name"):
        raise ValueError("sort_by must be 'cpu', 'memory' or 'name'")
    running = list_containers(all=False)
    if not running:
        return []

    def _fetch(c: dict) -> dict:
        cname = c["name"]
        try:
            stats = get_container_stats(cname)
        except Exception as exc:
            stats = {"container": cname, "error": str(exc)}
        if c.get("project"):
            stats["project"] = c["project"]
        return stats

    with ThreadPoolExecutor(max_workers=min(8, len(running))) as pool:
        results = list(pool.map(_fetch, running))

    if sort_by == "cpu":
        results.sort(key=lambda x: (-x.get("cpu_pct", -1.0), x["container"]))
    elif sort_by == "memory":
        results.sort(key=lambda x: (-x.get("mem_used_bytes", -1), x["container"]))
    else:
        results.sort(key=lambda x: x["container"])
    return results


def get_container_top(name: str, ps_args: str = "") -> dict:
    """Processes running inside a container (`docker top`). Command lines are
    redacted for typical secret patterns."""
    name = check_name(name)
    params = {}
    if ps_args:
        params["ps_args"] = check_ps_args(ps_args)
    data = client.get(f"/containers/{name}/top", **params).json()
    titles = data.get("Titles") or []
    processes = [
        [redact(str(cell)) for cell in row]
        for row in (data.get("Processes") or [])
    ]
    return {
        "container": name,
        "titles": titles,
        "count": len(processes),
        "processes": processes,
    }


def demux_docker_logs(data: bytes) -> str:
    """Logs from containers without a TTY come in frames with an 8-byte header."""
    if len(data) >= 8 and data[0] in (0, 1, 2) and data[1:4] == b"\x00\x00\x00":
        chunks, i = [], 0
        while i + 8 <= len(data):
            size = struct.unpack(">I", data[i + 4 : i + 8])[0]
            chunks.append(data[i + 8 : i + 8 + size])
            i += 8 + size
        data = b"".join(chunks)
    return data.decode("utf-8", errors="replace")


def get_container_logs(name: str, lines: int = 100) -> dict:
    """Fetch bounded, secret-redacted stdout/stderr logs for a container."""
    lines = max(1, min(lines, 1000))
    r = client.get(
        f"/containers/{check_name(name)}/logs",
        stdout=1, stderr=1, tail=lines, timestamps=1,
    )
    text = redact(demux_docker_logs(r.content))
    max_chars = config.cfg.max_log_chars
    truncated = len(text) > max_chars
    return {
        "container": name,
        "truncated": truncated,
        "logs": text[-max_chars:] if truncated else text,
    }


def restart_container(name: str) -> dict:
    """Restart ONE container from the owner's allowlist (WRITE_ALLOWLIST).

    Only available when the server runs with ALLOW_WRITE=1. Any other
    container is refused, regardless of what the Docker proxy would allow.
    """
    name = check_name(name)
    if not config.cfg.write_enabled:
        raise PermissionError("Write mode is disabled (ALLOW_WRITE is not set)")
    if name not in config.cfg.write_allowlist:
        raise PermissionError(f"'{name}' is not in WRITE_ALLOWLIST")
    client.post_write(
        f"/containers/{name}/restart",
        timeout=40,
        not_found_msg=f"Container '{name}' not found",
        t=10,
    )
    return {"container": name, "action": "restart", "status": "restarted"}
