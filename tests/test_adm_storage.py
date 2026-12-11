import os

import pytest

from adm_mcp import config
from adm_mcp.adm import storage

# Real /proc/mdstat output from an AS5402T with a single NVMe (degraded RAID1).
MDSTAT_DEGRADED = """Personalities : [linear] [raid0] [raid1] [raid10] [raid6] [raid5] [raid4]
md1 : active raid1 nvme0n1p4[0]
      972173312 blocks super 1.2 [2/1] [U_]

md126 : active raid1 nvme0n1p3[0]
      2094080 blocks super 1.2 [4/1] [U___]

md0 : active raid1 nvme0n1p2[0]
      2094080 blocks super 1.2 [4/1] [U___]

unused devices: <none>
"""

MDSTAT_REBUILD = """md1 : active raid1 nvme1n1p4[2] nvme0n1p4[0]
      972173312 blocks super 1.2 [2/1] [U_]
      [>....................]  recovery =  2.0% (19500000/972173312) finish=88.2min speed=180000K/sec
"""

MOUNTS = """/dev/md0 / ext4 rw 0 0
/dev/sda1 /archive1 ext4 ro,relatime 0 0
/dev/sdb1 /archive2 ext4 ro,relatime 0 0
/dev/md1 /mnt/volume1 btrfs ro,relatime 0 0
tmpfs /tmp tmpfs rw 0 0
/dev/sdc1 /with\\040space ext4 ro 0 0
"""


def test_mdstat_alerts_only_on_watched_array():
    r = storage.parse_mdstat(MDSTAT_DEGRADED, {"md1"})
    by = {a["name"]: a for a in r["arrays"]}
    assert r["alert"] is True
    assert by["md1"]["alert"] and by["md1"]["status"] == "U_" and by["md1"]["members"] == ["nvme0n1p4"]
    assert by["md0"]["degraded"] and not by["md0"]["alert"]
    assert by["md126"]["degraded"] and not by["md126"]["alert"]


def test_mdstat_healthy_no_alert():
    ok = MDSTAT_DEGRADED.replace("[2/1] [U_]", "[2/2] [UU]")
    assert storage.parse_mdstat(ok, {"md1"})["alert"] is False


def test_mdstat_rebuild_progress():
    r = storage.parse_mdstat(MDSTAT_REBUILD, {"md1"})
    assert r["arrays"][0]["progress"] == "recovery 2.0%"
    assert r["arrays"][0]["members"] == ["nvme1n1p4", "nvme0n1p4"]


def test_md_labels():
    r = storage.parse_mdstat(MDSTAT_DEGRADED, {"md1"}, {"md1": "volume1", "md0": "system"})
    by = {a["name"]: a for a in r["arrays"]}
    assert by["md1"]["label"] == "volume1" and by["md0"]["label"] == "system"
    assert "label" not in by["md126"]


def _fake_sysfs(tmp_path):
    root = tmp_path / "sys_block"
    nvme = root / "nvme0n1"
    (nvme / "queue").mkdir(parents=True)
    (nvme / "device" / "hwmon1").mkdir(parents=True)
    (nvme / "size").write_text("1953525168\n")
    (nvme / "queue" / "rotational").write_text("0\n")
    (nvme / "device" / "model").write_text("CT1000P310SSD8\n")
    (nvme / "device" / "serial").write_text("NVME-SERIAL-1 \n")
    (nvme / "device" / "hwmon1" / "temp1_input").write_text("39850\n")
    (nvme / "device" / "hwmon1" / "temp1_max").write_text("84850\n")
    (nvme / "device" / "hwmon1" / "temp1_crit").write_text("89900\n")

    sda = root / "sda"
    (sda / "queue").mkdir(parents=True)
    (sda / "device").mkdir(parents=True)
    (sda / "size").write_text("11721045168\n")
    (sda / "queue" / "rotational").write_text("1\n")
    (sda / "device" / "model").write_text("ST6000VN006-2ZM1\n")
    # VPD page 0x80: 4-byte header (the last byte is the length) + ASCII serial.
    (sda / "device" / "vpd_pg80").write_bytes(b"\x00\x80\x00\x08" + b"ZXA12345" + b"\x00" * 8)

    (root / "md1").mkdir()          # not a physical disk: must be ignored
    (root / "loop0").mkdir()
    return root


def test_get_disks_serial_and_temperature(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "SYS_BLOCK", str(_fake_sysfs(tmp_path)))
    disks = {d["device"]: d for d in storage.list_disks()}
    assert set(disks) == {"nvme0n1", "sda"}
    assert disks["nvme0n1"]["serial"] == "NVME-SERIAL-1"
    assert disks["nvme0n1"]["temp_c"] == 39.9 and disks["nvme0n1"]["temp_crit_c"] == 89.9
    assert disks["nvme0n1"]["type"] == "NVMe"
    assert disks["sda"]["serial"] == "ZXA12345" and disks["sda"]["type"] == "HDD"
    assert "temp_c" not in disks["sda"]


def test_disk_serial_missing_is_none(tmp_path):
    (tmp_path / "device").mkdir()
    assert storage._disk_serial(str(tmp_path)) is None


def test_base_device():
    assert storage.base_device("sda1") == "sda"
    assert storage.base_device("nvme0n1p4") == "nvme0n1"
    assert storage.base_device("md126") == "md126"
    assert storage.base_device("loop0") is None


def test_parse_mounts_and_find_mount():
    mounts = storage.parse_mounts(MOUNTS)
    by = {m["mountpoint"]: m for m in mounts}
    assert by["/archive1"]["device"] == "sda1" and by["/archive1"]["fstype"] == "ext4"
    assert by["/tmp"]["device"] is None
    assert "/with space" in by
    if os.name != "nt":
        assert storage.find_mount("/archive2/Media/x", mounts)["device"] == "sdb1"
        assert storage.find_mount("/mnt/volume1", mounts)["device"] == "md1"
        assert storage.find_mount("/nowhere", mounts)["mountpoint"] == "/"


def test_list_disks_mounts_and_raid_membership(tmp_path, monkeypatch):
    root = _fake_sysfs(tmp_path)
    mounts = tmp_path / "mounts"
    mounts.write_text("/dev/sda1 /archive1 ext4 ro 0 0\n/dev/md1 /mnt/volume1 btrfs ro 0 0\n")
    monkeypatch.setattr(storage, "SYS_BLOCK", str(root))
    monkeypatch.setattr(storage, "PROC_MOUNTS", str(mounts))
    monkeypatch.setattr(
        storage, "read_text",
        lambda path, _orig=storage.read_text: MDSTAT_DEGRADED if path == "/proc/mdstat" else _orig(path),
    )
    disks = {d["device"]: d for d in storage.list_disks()}
    assert disks["sda"]["mounts"] == ["/archive1"]
    assert disks["sda"]["raid_arrays"] == []
    assert disks["nvme0n1"]["mounts"] == []
    assert disks["nvme0n1"]["raid_arrays"] == ["md0", "md1", "md126"]


@pytest.mark.skipif(not hasattr(os, "statvfs"), reason="POSIX os.statvfs required")
def test_storage_usage_reports_device_and_fstype(tmp_path, monkeypatch):
    mounts = tmp_path / "mounts"
    mounts.write_text(f"/dev/sda1 {tmp_path} ext4 ro 0 0\n")
    monkeypatch.setattr(storage, "PROC_MOUNTS", str(mounts))
    prev = config.cfg.storage_paths
    config.cfg.storage_paths = {"archive1": str(tmp_path)}
    try:
        r = storage.get_storage_usage()[0]
    finally:
        config.cfg.storage_paths = prev
    assert r["device"] == "sda1" and r["fstype"] == "ext4"
