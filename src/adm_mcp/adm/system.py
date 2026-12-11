"""Asustor NAS system overview read from /etc/nas.conf and /proc."""

from __future__ import annotations

import os
import re

from .. import config
from ..formatting import human, read_text


def get_system_info() -> dict:
    """Return ADM model/version, kernel, CPU, load, uptime, RAM and swap."""
    conf: dict[str, str] = {}
    for line in read_text(config.cfg.nas_conf).splitlines():
        m = re.match(r"^\s*(Model|Version)\s*=\s*(.+?)\s*$", line)
        if m and m.group(1) not in conf:
            conf[m.group(1)] = m.group(2)

    cpuinfo = read_text("/proc/cpuinfo")
    cpu = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.M)
    cores = len(re.findall(r"^processor\s*:", cpuinfo, re.M))

    mem: dict[str, int] = {}
    for line in read_text("/proc/meminfo").splitlines():
        m = re.match(r"^(\w+):\s+(\d+) kB", line)
        if m:
            mem[m.group(1)] = int(m.group(2)) * 1024

    up = read_text("/proc/uptime").split()
    load = read_text("/proc/loadavg").split()[:3]
    total, avail = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
    swap_t, swap_f = mem.get("SwapTotal", 0), mem.get("SwapFree", 0)

    return {
        "model": conf.get("Model"),
        "adm_version": conf.get("Version"),
        "kernel": os.uname().release,
        "arch": os.uname().machine,
        "cpu": cpu.group(1) if cpu else None,
        "cores": cores,
        "load_avg": load,
        "uptime_hours": round(float(up[0]) / 3600, 1) if up else None,
        "ram": {
            "total": human(total),
            "available": human(avail),
            "used_pct": round(100 * (total - avail) / total, 1) if total else None,
        },
        "swap": {
            "total": human(swap_t),
            "used": human(swap_t - swap_f),
            "used_pct": round(100 * (swap_t - swap_f) / swap_t, 1) if swap_t else None,
        },
    }
