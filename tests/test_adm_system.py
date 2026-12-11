import os

import pytest

from adm_mcp import config
from adm_mcp.adm import system


@pytest.mark.skipif(not hasattr(os, "uname"), reason="POSIX os.uname required")
def test_system_overview_parses_nas_conf(tmp_path):
    conf = tmp_path / "nas.conf"
    conf.write_text("[General]\nModel = AS5402T\nVersion = 5.1.4.RM62\nLastversion = 5.1.3\nModelName = AS5402T\n")
    prev = config.cfg.nas_conf
    config.cfg.nas_conf = str(conf)
    try:
        r = system.get_system_info()
    finally:
        config.cfg.nas_conf = prev
    assert r["model"] == "AS5402T" and r["adm_version"] == "5.1.4.RM62"
