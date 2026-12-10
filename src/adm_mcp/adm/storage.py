"""Physical disks, mount points, storage usage, and Linux md RAID arrays."""

from __future__ import annotations

import glob
import os
import re

from .. import config
from ..formatting import human, read_text

DISK_RE = re.compile(r"^(sd[a-z]+|nvme\d+n\d+)$")
# Block device (disk, partition or md array) -> its base device: sda1 -> sda, nvme0n1p4 -> nvme0n1.
BASE_DEV_RE = re.compile(r"^(sd[a-z]+|nvme\d+n\d+|md\d+)(?:p?\d+)?$")

PROC_MOUNTS = "/proc/mounts"
SYS_BLOCK = "/sys/block"


def base_device(name: str) -> str | None:
    """sda1 -> sda, nvme0n1p4 -> nvme0n1, md1 -> md1 (None if not a known device)."""
    m = BASE_DEV_RE.match(name or "")
    return m.group(1) if m else None


def _unescape_mount(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def parse_mounts(text: str) -> list[dict]:
    """Parse /proc/mounts. `device` is the name under /dev (sda1, md1...) or None."""
    out = []
    for line in text.splitlines():
        f = line.split()
        if len(f) < 3:
            continue
        source = _unescape_mount(f[0])
        out.append(
            {
                "device": source[len("/dev/"):] if source.startswith("/dev/") else None,
                "mountpoint": _unescape_mount(f[1]),
                "fstype": f[2],
            }
        )
    return out


def find_mount(path: str, mounts: list[dict]) -> dict | None:
    """The mount that contains `path` (longest matching mountpoint)."""
    real = os.path.realpath(path)
    best = None
    for m in mounts:
        mp = m["mountpoint"]
        if real == mp or real.startswith(mp.rstrip("/") + "/"):
            if best is None or len(mp) > len(best["mountpoint"]):
                best = m
    return best


def _disk_serial(base: str) -> str | None:
    """Disk serial number. NVMe exposes it in device/serial; SATA drives, in
    VPD page 0x80 (4-byte header + ASCII serial)."""
    serial = read_text(f"{base}/device/serial").strip()
    if serial:
        return serial
    try:
        with open(f"{base}/device/vpd_pg80", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    if len(raw) > 4:
        length = raw[3] or len(raw) - 4
        serial = raw[4 : 4 + length].decode("ascii", errors="ignore").strip("\x00 \r\n")
        return serial or None
    return None


def _disk_temps(base: str) -> dict:
    """Temperature from hwmon (NVMe and SATA with drivetemp), unprivileged."""
    for hw in sorted(glob.glob(f"{base}/device/hwmon*")):
        try:
            cur = int(read_text(f"{hw}/temp1_input").strip()) / 1000
        except ValueError:
            continue
        out = {"temp_c": round(cur, 1)}
        for key, name in (("temp1_max", "temp_max_c"), ("temp1_crit", "temp_crit_c")):
            try:
                out[name] = round(int(read_text(f"{hw}/{key}").strip()) / 1000, 1)
            except ValueError:
                pass
        return out
    return {}


def _raid_membership() -> dict[str, list[str]]:
    """Base disk -> names of the md arrays that use one of its partitions."""
    out: dict[str, list[str]] = {}
    for a in parse_mdstat(read_text("/proc/mdstat"), set())["arrays"]:
        for member in a["members"]:
            disk = base_device(member)
            if disk and a["name"] not in out.setdefault(disk, []):
                out[disk].append(a["name"])
    return out


def list_disks() -> list[dict]:
    """Physical disks from /sys/block. Includes the serial (device names change
    when disks are removed or added, the serial does not), the mount points of
    its partitions and the md arrays it belongs to, both read from the kernel."""
    mounts = parse_mounts(read_text(PROC_MOUNTS))
    raid = _raid_membership()
    disks = []
    try:
        names = sorted(os.listdir(SYS_BLOCK))
    except OSError:
        return disks
    for name in names:
        if not DISK_RE.match(name):
            continue
        base = f"{SYS_BLOCK}/{name}"
        try:
            size = int(read_text(f"{base}/size").strip() or 0) * 512
        except ValueError:
            size = 0
        rotational = read_text(f"{base}/queue/rotational").strip() == "1"
        kind = "NVMe" if name.startswith("nvme") else ("HDD" if rotational else "SSD")
        disks.append(
            {
                "device": name,
                "type": kind,
                "model": read_text(f"{base}/device/model").strip() or None,
                "serial": _disk_serial(base),
                "size": human(size),
                "size_bytes": size,
                "mounts": sorted(
                    m["mountpoint"] for m in mounts if m["device"] and base_device(m["device"]) == name
                ),
                "raid_arrays": sorted(raid.get(name, [])),
                **_disk_temps(base),
            }
        )
    return disks


def get_storage_usage() -> list[dict]:
    """Space per configured path, with the device and file system backing it."""
    out = []
    mounts = parse_mounts(read_text(PROC_MOUNTS))
    for label, path in config.cfg.storage_paths.items():
        try:
            st = os.statvfs(path)
        except OSError as exc:
            out.append({"name": label, "path": path, "error": str(exc)})
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = total - st.f_bfree * st.f_frsize
        mount = find_mount(path, mounts) or {}
        out.append(
            {
                "name": label,
                "device": mount.get("device"),
                "fstype": mount.get("fstype"),
                "total": human(total),
                "used": human(used),
                "free": human(free),
                "used_pct": round(100 * used / total, 1) if total else None,
            }
        )
    return out


def parse_mdstat(text: str, watch: set[str], labels: dict[str, str] | None = None) -> dict:
    """Parse `/proc/mdstat` and flag degraded arrays that are in `watch`."""
    arrays: list[dict] = []
    cur: dict | None = None
    for line in text.splitlines():
        m = re.match(r"^(md\d+)\s*:\s*(.*)$", line)
        if m:
            rest = m.group(2)
            level = re.search(r"\b(raid\d+|linear)\b", rest)
            cur = {
                "name": m.group(1),
                "state": rest.split()[0] if rest.split() else None,
                "level": level.group(1) if level else None,
                "members": re.findall(r"([\w-]+)\[\d+\]", rest),
                "watched": m.group(1) in watch,
            }
            if labels and m.group(1) in labels:
                cur["label"] = labels[m.group(1)]
            arrays.append(cur)
            continue
        if cur is None:
            continue
        s = re.search(r"\[(\d+)/(\d+)\]\s+\[([U_]+)\]", line)
        if s:
            cur["expected"], cur["active"] = int(s.group(1)), int(s.group(2))
            cur["status"] = s.group(3)
            cur["degraded"] = "_" in s.group(3)
        p = re.search(r"\b(resync|recovery|reshape|check)\s*=\s*([\d.]+)%", line)
        if p:
            cur["progress"] = f"{p.group(1)} {p.group(2)}%"
    for a in arrays:
        a["alert"] = bool(a["watched"] and a.get("degraded"))
    return {"alert": any(a["alert"] for a in arrays), "arrays": arrays}


def get_raid_status() -> dict:
    """Return RAID array health from `/proc/mdstat`."""
    return parse_mdstat(read_text("/proc/mdstat"), config.cfg.md_watch, config.cfg.md_labels)
