"""Docker images, networks, and volumes (read-only)."""

from __future__ import annotations

from urllib.parse import quote

from ..formatting import human
from ..security import SECRET_RE, check_image_name, check_name, redact
from . import client


def list_images() -> list[dict]:
    """List local Docker images with tags and sizes."""
    items = client.get("/images/json").json()
    return [
        {"tags": i.get("RepoTags") or ["<none>"], "size": human(i.get("Size", 0))}
        for i in items
    ]


def inspect_image(name: str) -> dict:
    """Detailed metadata for one Docker image (tag or ID). Only environment
    variable names are returned, never their values."""
    ref = check_image_name(name)
    d = client.get(f"/images/{quote(ref, safe='')}/json").json()
    cfg_ = d.get("Config") or {}
    size = d.get("Size") or 0
    cmd = cfg_.get("Cmd")
    if isinstance(cmd, list):
        cmd = [redact(str(part)) for part in cmd]
    return {
        "id": (d.get("Id") or "").removeprefix("sha256:")[:12],
        "tags": d.get("RepoTags") or [],
        "created": d.get("Created"),
        "size": human(size),
        "size_bytes": size,
        "os": d.get("Os"),
        "arch": d.get("Architecture"),
        "user": cfg_.get("User") or None,
        "workdir": cfg_.get("WorkingDir") or None,
        "entrypoint": cfg_.get("Entrypoint"),
        "cmd": cmd,
        "exposed_ports": sorted((cfg_.get("ExposedPorts") or {}).keys()),
        "volumes": sorted((cfg_.get("Volumes") or {}).keys()),
        "layers_count": len((d.get("RootFS") or {}).get("Layers") or []),
        "env_names": sorted(e.split("=", 1)[0] for e in (cfg_.get("Env") or [])),
    }


def list_networks() -> list[dict]:
    """List Docker networks, their drivers, and IPAM subnets."""
    items = client.get("/networks").json()
    return [
        {
            "name": n.get("Name"),
            "driver": n.get("Driver"),
            "subnets": [c.get("Subnet") for c in (n.get("IPAM") or {}).get("Config") or []],
        }
        for n in sorted(items, key=lambda x: x.get("Name", ""))
    ]


def inspect_network(name: str) -> dict:
    """Detailed information for one Docker network, including connected
    containers and their IP addresses."""
    d = client.get(f"/networks/{check_name(name)}").json()
    ipam_cfg = (d.get("IPAM") or {}).get("Config") or []
    subnets = [
        {"subnet": c.get("Subnet"), "gateway": c.get("Gateway")}
        for c in ipam_cfg
        if isinstance(c, dict)
    ]
    containers = [
        {
            "name": info.get("Name"),
            "id": cid[:12],
            "ipv4": info.get("IPv4Address") or None,
            "ipv6": info.get("IPv6Address") or None,
            "mac": info.get("MacAddress") or None,
        }
        for cid, info in (d.get("Containers") or {}).items()
        if isinstance(info, dict)
    ]
    containers.sort(key=lambda c: (c["name"] or "", c["id"]))
    return {
        "name": d.get("Name"),
        "id": (d.get("Id") or "")[:12],
        "driver": d.get("Driver"),
        "scope": d.get("Scope"),
        "internal": bool(d.get("Internal")),
        "attachable": bool(d.get("Attachable")),
        "enable_ipv6": bool(d.get("EnableIPv6")),
        "subnets": subnets,
        "containers": containers,
    }


def list_volumes() -> list[dict]:
    """Docker volumes (requires VOLUMES=1 on docker-socket-proxy)."""
    data = client.get("/volumes").json()
    out = []
    for v in sorted(data.get("Volumes") or [], key=lambda x: x.get("Name", "")):
        labels = v.get("Labels") or {}
        item: dict = {
            "name": v.get("Name"),
            "driver": v.get("Driver"),
            "mountpoint": v.get("Mountpoint"),
            "created_at": v.get("CreatedAt"),
            "project": labels.get("com.docker.compose.project"),
        }
        usage = v.get("UsageData")
        if isinstance(usage, dict) and (usage.get("Size") is not None):
            size = max(usage.get("Size") or 0, 0)
            item["size"] = human(size)
            item["ref_count"] = usage.get("RefCount")
        out.append(item)
    return out


def inspect_volume(name: str) -> dict:
    """Detailed metadata for one Docker volume (requires VOLUMES=1)."""
    v = client.get(f"/volumes/{check_name(name)}").json()
    opts = v.get("Options") or {}
    safe_opts = {
        k: "***" if SECRET_RE.match(f"{k}=x") else redact(str(val))
        for k, val in opts.items()
    }
    out: dict = {
        "name": v.get("Name"),
        "driver": v.get("Driver"),
        "scope": v.get("Scope"),
        "mountpoint": v.get("Mountpoint"),
        "created_at": v.get("CreatedAt"),
        "labels": v.get("Labels") or {},
        "options": safe_opts,
    }
    usage = v.get("UsageData")
    if isinstance(usage, dict):
        size = usage.get("Size")
        out["usage"] = {
            "size": human(size) if size is not None and size >= 0 else None,
            "ref_count": usage.get("RefCount"),
        }
    return out
