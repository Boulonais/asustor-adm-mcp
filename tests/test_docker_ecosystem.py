import json

import httpx
import pytest

from adm_mcp import config
from adm_mcp.docker import client, resources, system


def _mock_docker(handler):
    client._transport = httpx.MockTransport(handler)
    config.cfg.docker_host = "http://proxy:2375"


def teardown_function():
    client._transport = None


def test_list_images_and_403_message():
    _mock_docker(lambda req: httpx.Response(200, json=[{"RepoTags": ["alpine:3"], "Size": 5 * 1024**2}]))
    assert resources.list_images() == [{"tags": ["alpine:3"], "size": "5.0 MiB"}]

    _mock_docker(lambda req: httpx.Response(403))
    with pytest.raises(RuntimeError, match="rejects"):
        resources.list_images()


def test_inspect_image_url_encodes_and_hides_env_values():
    seen = []

    def handler(req):
        seen.append(req.url.raw_path.decode())
        return httpx.Response(
            200,
            json={
                "Id": "sha256:abcdef1234567890",
                "RepoTags": ["lscr.io/linuxserver/sonarr:latest"],
                "Created": "2026-01-01T00:00:00Z",
                "Size": 250 * 1024**2,
                "Os": "linux",
                "Architecture": "amd64",
                "Config": {
                    "User": "1000",
                    "WorkingDir": "/app",
                    "Entrypoint": ["/init"],
                    "Cmd": ["run", "--api_key=leakme"],
                    "ExposedPorts": {"8989/tcp": {}},
                    "Volumes": {"/config": {}},
                    "Env": ["API_KEY=supersecret", "PATH=/usr/bin"],
                },
                "RootFS": {"Layers": ["sha256:1", "sha256:2"]},
            },
        )

    _mock_docker(handler)
    r = resources.inspect_image("lscr.io/linuxserver/sonarr:latest")
    assert seen == ["/images/lscr.io%2Flinuxserver%2Fsonarr%3Alatest/json"]
    assert r["id"] == "abcdef123456"
    assert r["size"] == "250.0 MiB"
    assert r["layers_count"] == 2
    assert r["env_names"] == ["API_KEY", "PATH"]
    assert "supersecret" not in json.dumps(r)
    assert "leakme" not in json.dumps(r)


def test_list_and_inspect_network():
    _mock_docker(
        lambda req: httpx.Response(
            200,
            json=[
                {"Name": "proxy", "Driver": "bridge", "IPAM": {"Config": [{"Subnet": "172.20.0.0/16"}]}}
            ],
        )
    )
    assert resources.list_networks() == [{"name": "proxy", "driver": "bridge", "subnets": ["172.20.0.0/16"]}]

    body = {
        "Name": "proxy",
        "Id": "1234567890abcdef",
        "Driver": "bridge",
        "Scope": "local",
        "Internal": False,
        "Attachable": True,
        "EnableIPv6": False,
        "IPAM": {"Config": [{"Subnet": "172.20.0.0/16", "Gateway": "172.20.0.1"}]},
        "Containers": {
            "bbbbbbbbbbbb1111": {"Name": "sonarr", "IPv4Address": "172.20.0.3/16", "MacAddress": "02:42:ac:14:00:03"},
            "aaaaaaaaaaaa2222": {"Name": "caddy", "IPv4Address": "172.20.0.2/16", "MacAddress": "02:42:ac:14:00:02"},
        },
    }
    _mock_docker(lambda req: httpx.Response(200, json=body))
    r = resources.inspect_network("proxy")
    assert r["name"] == "proxy" and r["id"] == "1234567890ab"
    assert r["subnets"] == [{"subnet": "172.20.0.0/16", "gateway": "172.20.0.1"}]
    assert [c["name"] for c in r["containers"]] == ["caddy", "sonarr"]


def test_list_and_inspect_volumes():
    def handler(req):
        if req.url.path == "/volumes":
            return httpx.Response(
                200,
                json={
                    "Volumes": [
                        {
                            "Name": "pg_data",
                            "Driver": "local",
                            "Mountpoint": "/var/lib/docker/volumes/pg_data/_data",
                            "CreatedAt": "2026-01-01T00:00:00Z",
                            "Labels": {"com.docker.compose.project": "db"},
                            "UsageData": {"Size": 100 * 1024**2, "RefCount": 1},
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "Name": "pg_data",
                "Driver": "local",
                "Scope": "local",
                "Mountpoint": "/var/lib/docker/volumes/pg_data/_data",
                "CreatedAt": "2026-01-01T00:00:00Z",
                "Labels": {"com.docker.compose.project": "db"},
                "Options": {"password": "secret", "device": "/mnt/data"},
                "UsageData": {"Size": 100 * 1024**2, "RefCount": 1},
            },
        )

    _mock_docker(handler)
    vols = resources.list_volumes()
    assert len(vols) == 1 and vols[0]["size"] == "100.0 MiB" and vols[0]["project"] == "db"
    v = resources.inspect_volume("pg_data")
    assert v["options"]["device"] == "/mnt/data"
    assert "secret" not in json.dumps(v)


def test_get_docker_info():
    body = {
        "ServerVersion": "27.5.1",
        "OperatingSystem": "ADM 5.1",
        "KernelVersion": "6.6.0",
        "Architecture": "x86_64",
        "Driver": "overlay2",
        "LoggingDriver": "json-file",
        "CgroupDriver": "systemd",
        "CgroupVersion": "2",
        "DockerRootDir": "/volume1/.@plugins/AppCentral/docker-ce/docker_lib",
        "NCPU": 4,
        "MemTotal": 8 * 1024**3,
        "Containers": 10,
        "ContainersRunning": 8,
        "ContainersPaused": 0,
        "ContainersStopped": 2,
        "Images": 15,
        "Warnings": [],
    }
    _mock_docker(lambda req: httpx.Response(200, json=body))
    r = system.get_docker_info()
    assert r["server_version"] == "27.5.1"
    assert r["mem_total"] == "8.0 GiB"
    assert r["containers"] == {"total": 10, "running": 8, "paused": 0, "stopped": 2}


def test_get_docker_disk_usage_legacy_and_v152():
    legacy_raw = {
        "LayersSize": 500 * 1024**2,
        "Images": [
            {"RepoTags": ["used:1"], "Size": 300 * 1024**2, "SharedSize": 100 * 1024**2, "Containers": 1},
            {"RepoTags": ["unused:1"], "Size": 200 * 1024**2, "SharedSize": 0, "Containers": 0},
        ],
        "Containers": [
            {"Names": ["/web"], "Image": "used:1", "State": "running", "SizeRw": 10 * 1024**2, "SizeRootFs": 310 * 1024**2},
            {"Names": ["/old"], "Image": "used:1", "State": "exited", "SizeRw": 20 * 1024**2, "SizeRootFs": 320 * 1024**2},
        ],
        "Volumes": [
            {"Name": "v1", "Driver": "local", "UsageData": {"Size": 50 * 1024**2, "RefCount": 1}},
            {"Name": "v2", "Driver": "local", "UsageData": {"Size": 40 * 1024**2, "RefCount": 0}},
        ],
        "BuildCache": [
            {"ID": "bc1", "Type": "regular", "InUse": False, "Shared": False, "Size": 30 * 1024**2},
        ],
    }
    _mock_docker(lambda req: httpx.Response(200, json=legacy_raw))
    df = system.get_docker_disk_usage(verbose=True)
    assert df["images"]["active"] == 1 and df["images"]["total"] == 2
    assert df["images"]["reclaimable"] == "200.0 MiB"
    assert df["containers"]["active"] == 1 and df["containers"]["reclaimable"] == "20.0 MiB"
    assert df["volumes"]["active"] == 1 and df["volumes"]["reclaimable"] == "40.0 MiB"
    assert df["build_cache"]["reclaimable"] == "30.0 MiB"
    assert df["summary"]["reclaimable"] == "290.0 MiB"
    assert len(df["images"]["items"]) == 2

    v152_raw = {
        "ImageUsage": {"ActiveCount": 2, "TotalCount": 3, "TotalSize": 1024**3, "Reclaimable": 256 * 1024**2, "Items": []},
        "ContainerUsage": {"ActiveCount": 2, "TotalCount": 2, "TotalSize": 0, "Reclaimable": 0, "Items": []},
        "VolumeUsage": {"ActiveCount": 1, "TotalCount": 1, "TotalSize": 512 * 1024**2, "Reclaimable": 0, "Items": []},
        "BuildCacheUsage": {"ActiveCount": 0, "TotalCount": 0, "TotalSize": 0, "Reclaimable": 0, "Items": []},
    }
    df_new = system.parse_docker_df(v152_raw, verbose=False)
    assert df_new["images"]["total_size"] == "1.0 GiB"
    assert df_new["summary"]["total_size"] == "1.5 GiB"
    assert "items" not in df_new["images"]


def test_get_docker_events_ndjson_redaction_and_filters():
    ndjson = "\n".join(
        [
            json.dumps({
                "Type": "container",
                "Action": "oom",
                "id": "abcdef1234567890",
                "time": 1700000000,
                "Actor": {"ID": "abcdef1234567890", "Attributes": {"name": "jellyfin", "image": "jellyfin/jellyfin"}},
            }),
            json.dumps({
                "Type": "container",
                "Action": "die",
                "id": "abcdef1234567890",
                "time": 1700000005,
                "Actor": {"ID": "abcdef1234567890", "Attributes": {"name": "jellyfin", "exitCode": "137"}},
            }),
            json.dumps({
                "Type": "container",
                "Action": "exec_create: sh -c token=topsecret",
                "id": "abcdef1234567890",
                "time": 1700000010,
                "Actor": {"ID": "abcdef1234567890", "Attributes": {"name": "jellyfin"}},
            }),
        ]
    )
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return httpx.Response(200, text=ndjson)

    _mock_docker(handler)
    r = system.get_docker_events(since_minutes=30, limit=2, event_type="container")
    assert r["count"] == 2 and r["truncated"] is True
    assert r["events"][0]["action"] == "die" and r["events"][0]["exit_code"] == "137"
    assert "topsecret" not in r["events"][1]["action"]
    assert json.loads(seen[0]["filters"]) == {"type": ["container"]}
    assert int(seen[0]["until"]) - int(seen[0]["since"]) == 1800

    with pytest.raises(ValueError, match="event_type"):
        system.get_docker_events(event_type="invalid")


def test_proxy_403_propagates_on_new_endpoints():
    _mock_docker(lambda req: httpx.Response(403))
    for fn in (resources.list_volumes, system.get_docker_info, system.get_docker_disk_usage, system.get_docker_events):
        with pytest.raises(RuntimeError, match="rejects"):
            fn()
