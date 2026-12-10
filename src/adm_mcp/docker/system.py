"""Docker Engine daemon overview, disk usage (`system df`), and recent events."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from ..formatting import human
from ..security import redact
from . import client

EVENT_TYPES = frozenset({"container", "image", "network", "volume", "daemon"})

_DF_CATEGORIES = {
    "images": ("ImageUsage", "Images"),
    "containers": ("ContainerUsage", "Containers"),
    "volumes": ("VolumeUsage", "Volumes"),
    "build_cache": ("BuildCacheUsage", "BuildCache"),
}
_DF_ACTIVE_STATES = frozenset({"running", "paused", "restarting"})


def get_docker_info() -> dict:
    """Docker Engine overview: version, drivers, container/image counts,
    resources seen by the daemon (requires INFO=1 on docker-socket-proxy)."""
    d = client.get("/info").json()
    mem_total = d.get("MemTotal") or 0
    return {
        "server_version": d.get("ServerVersion"),
        "os": d.get("OperatingSystem"),
        "kernel": d.get("KernelVersion"),
        "arch": d.get("Architecture"),
        "storage_driver": d.get("Driver"),
        "logging_driver": d.get("LoggingDriver"),
        "cgroup_driver": d.get("CgroupDriver"),
        "cgroup_version": d.get("CgroupVersion"),
        "root_dir": d.get("DockerRootDir"),
        "cpus": d.get("NCPU"),
        "mem_total": human(mem_total) if mem_total else None,
        "containers": {
            "total": d.get("Containers", 0),
            "running": d.get("ContainersRunning", 0),
            "paused": d.get("ContainersPaused", 0),
            "stopped": d.get("ContainersStopped", 0),
        },
        "images": d.get("Images", 0),
        "warnings": d.get("Warnings") or [],
    }


def _legacy_df_totals(category: str, items: list[dict], layers_size: int) -> dict:
    active = total_size = reclaimable = used = 0
    if category == "images":
        total_size = layers_size
        for img in items:
            cnt = img.get("Containers") or 0
            if cnt < 0:
                continue
            if cnt > 0:
                active += 1
            elif img.get("Size", 0) != -1 and img.get("SharedSize", 0) != -1:
                reclaimable += (img.get("Size") or 0) - (img.get("SharedSize") or 0)
        return {
            "active": active,
            "total": len(items),
            "total_size_bytes": total_size,
            "reclaimable_bytes": max(reclaimable, 0),
        }
    for item in items:
        if category == "containers":
            size = item.get("SizeRw") or 0
            total_size += size
            if item.get("State") in _DF_ACTIVE_STATES:
                active += 1
                used += size
        elif category == "volumes":
            usage = item.get("UsageData")
            if not isinstance(usage, dict):
                continue
            size = usage.get("Size") or 0
            if (usage.get("RefCount") or 0) > 0:
                active += 1
                used += size
            if size > 0:
                total_size += size
        else:  # build_cache
            size = 0 if item.get("Shared") else (item.get("Size") or 0)
            total_size += size
            if item.get("InUse"):
                active += 1
                used += size
    return {
        "active": active,
        "total": len(items),
        "total_size_bytes": total_size,
        "reclaimable_bytes": max(total_size - used, 0),
    }


def _df_verbose_items(category: str, items: list[dict]) -> list[dict]:
    if category == "images":
        out = [
            {
                "tags": i.get("RepoTags") or ["<none>"],
                "size": human(i.get("Size") or 0),
                "size_bytes": i.get("Size") or 0,
                "containers": i.get("Containers", 0),
            }
            for i in items
        ]
        return sorted(out, key=lambda x: -x["size_bytes"])
    if category == "containers":
        out = [
            {
                "name": (c["Names"][0] if c.get("Names") else (c.get("Id") or "")[:12]).lstrip("/"),
                "image": c.get("Image"),
                "state": c.get("State"),
                "size_rw": human(c.get("SizeRw") or 0),
                "size_rw_bytes": c.get("SizeRw") or 0,
                "size_rootfs": human(c.get("SizeRootFs") or 0),
            }
            for c in items
        ]
        return sorted(out, key=lambda x: -x["size_rw_bytes"])
    if category == "volumes":
        out = [
            {
                "name": v.get("Name"),
                "driver": v.get("Driver"),
                "size": human((v.get("UsageData") or {}).get("Size") or 0),
                "size_bytes": (v.get("UsageData") or {}).get("Size") or 0,
                "ref_count": (v.get("UsageData") or {}).get("RefCount", 0),
            }
            for v in items
        ]
        return sorted(out, key=lambda x: -x["size_bytes"])
    out = [
        {
            "id": (b.get("ID") or "")[:12],
            "type": b.get("Type"),
            "in_use": bool(b.get("InUse")),
            "shared": bool(b.get("Shared")),
            "size": human(b.get("Size") or 0),
            "size_bytes": b.get("Size") or 0,
        }
        for b in items
    ]
    return sorted(out, key=lambda x: -x["size_bytes"])


def parse_docker_df(raw: dict, verbose: bool = False) -> dict:
    """Summarize `/system/df` across both pre-v1.52 and v1.52+ Docker APIs."""
    result: dict = {}
    grand_total = grand_reclaimable = 0
    for cat, (usage_key, legacy_key) in _DF_CATEGORIES.items():
        usage = raw.get(usage_key)
        if isinstance(usage, dict):
            totals = {
                "active": usage.get("ActiveCount") or 0,
                "total": usage.get("TotalCount") or 0,
                "total_size_bytes": usage.get("TotalSize") or 0,
                "reclaimable_bytes": usage.get("Reclaimable") or 0,
            }
            items = usage.get("Items") or []
        else:
            items = raw.get(legacy_key) or []
            totals = _legacy_df_totals(cat, items, raw.get("LayersSize") or 0)
        grand_total += totals["total_size_bytes"]
        grand_reclaimable += totals["reclaimable_bytes"]
        entry = {
            "active": totals["active"],
            "total": totals["total"],
            "total_size": human(totals["total_size_bytes"]),
            "total_size_bytes": totals["total_size_bytes"],
            "reclaimable": human(totals["reclaimable_bytes"]),
            "reclaimable_bytes": totals["reclaimable_bytes"],
        }
        if verbose:
            entry["items"] = _df_verbose_items(cat, items)
        result[cat] = entry
    result["summary"] = {
        "total_size": human(grand_total),
        "total_size_bytes": grand_total,
        "reclaimable": human(grand_reclaimable),
        "reclaimable_bytes": grand_reclaimable,
    }
    return result


def get_docker_disk_usage(verbose: bool = False) -> dict:
    """Docker disk usage per category (`docker system df`): images, containers,
    volumes and build cache, with reclaimable space (requires SYSTEM=1)."""
    raw = client.get("/system/df", timeout=30).json()
    return parse_docker_df(raw, verbose=verbose)


def get_docker_events(
    since_minutes: int = 60,
    limit: int = 100,
    event_type: str = "",
) -> dict:
    """Recent Docker daemon events (OOM, die, restart, start, stop, health...)
    bounded in time and count (requires EVENTS=1 on docker-socket-proxy)."""
    since_minutes = max(1, min(since_minutes, 1440))
    limit = max(1, min(limit, 500))
    if event_type and event_type not in EVENT_TYPES:
        raise ValueError(f"event_type must be empty or one of {sorted(EVENT_TYPES)}")

    until = int(time.time())
    since = until - since_minutes * 60
    params: dict = {"since": since, "until": until}
    if event_type:
        params["filters"] = json.dumps({"type": [event_type]})

    r = client.get("/events", timeout=15, **params)
    parsed: list[dict] = []
    for line in r.text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        actor = ev.get("Actor") or {}
        attrs = actor.get("Attributes") or {}
        ts = ev.get("time")
        iso_time = (
            datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if isinstance(ts, (int, float))
            else None
        )
        entry: dict = {
            "time": iso_time,
            "type": ev.get("Type"),
            "action": redact(str(ev.get("Action") or "")),
            "name": attrs.get("name"),
            "id": (ev.get("id") or actor.get("ID") or "")[:12] or None,
        }
        if attrs.get("image"):
            entry["image"] = attrs["image"]
        if attrs.get("exitCode") is not None:
            entry["exit_code"] = attrs["exitCode"]
        if attrs.get("signal") is not None:
            entry["signal"] = attrs["signal"]
        parsed.append(entry)

    truncated = len(parsed) > limit
    return {
        "since_minutes": since_minutes,
        "count": min(len(parsed), limit),
        "truncated": truncated,
        "events": parsed[-limit:] if truncated else parsed,
    }
