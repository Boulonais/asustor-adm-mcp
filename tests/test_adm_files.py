import os

import pytest

from adm_mcp import config
from adm_mcp.adm import files


@pytest.fixture(autouse=True)
def _fs_cfg(tmp_path):
    data = tmp_path / "data"
    (data / "docs").mkdir(parents=True)
    (data / "docs" / "Invoice Acme.pdf").write_text("x")
    (data / "docs" / "environment.txt").write_text("ok")
    (data / "docs" / ".env").write_text("SECRET=1")
    (data / "docs" / ".env.local").write_text("SECRET=2")
    (data / "docs" / "prod.env").write_text("SECRET=3")
    (data / ".env").write_text("ROOT_SECRET=1")
    (data / "#Recycle").mkdir()
    (data / "#Recycle" / "deleted invoice.pdf").write_text("x")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("x")
    prev_roots = config.cfg.file_roots
    config.cfg.file_roots = [str(data)]
    yield
    config.cfg.file_roots = prev_roots


def test_safe_path_blocks_traversal_and_allows_docs(tmp_path):
    root = str(tmp_path / "data")
    assert files.safe_path(os.path.join(root, "docs")).endswith("docs")
    assert files.safe_path(os.path.join(root, "docs", "environment.txt")).endswith("environment.txt")
    for bad in ("", "docs", "/etc/passwd", os.path.join(root, "..", "outside")):
        with pytest.raises(ValueError):
            files.safe_path(bad)


def test_safe_path_blocks_env_files(tmp_path):
    root = str(tmp_path / "data")
    for sensitive in (
        os.path.join(root, ".env"),
        os.path.join(root, "docs", ".env"),
        os.path.join(root, "docs", ".env.local"),
        os.path.join(root, "docs", "prod.env"),
        os.path.join(root, "docs", ".env", "sub"),
    ):
        with pytest.raises(PermissionError, match=".env"):
            files.safe_path(sensitive)


def test_safe_path_blocks_symlink_escape_and_symlink_to_env(tmp_path):
    data = tmp_path / "data"
    try:
        os.symlink(tmp_path / "outside", data / "escape")
        os.symlink(data / "docs" / ".env", data / "docs" / "alias.txt")
    except OSError:
        pytest.skip("os.symlink requires elevated privileges on this OS")

    with pytest.raises(ValueError, match="outside"):
        files.safe_path(str(data / "escape" / "secret.txt"))
    with pytest.raises(PermissionError, match=".env"):
        files.safe_path(str(data / "docs" / "alias.txt"))


def test_list_directory_hides_recycle_and_env_files(tmp_path):
    root_listing = files.list_directory(str(tmp_path / "data"))
    root_names = {e["name"] for e in root_listing["entries"]}
    assert "docs" in root_names
    assert "#Recycle" not in root_names
    assert ".env" not in root_names

    docs_listing = files.list_directory(str(tmp_path / "data" / "docs"))
    docs_names = {e["name"] for e in docs_listing["entries"]}
    assert "Invoice Acme.pdf" in docs_names
    assert "environment.txt" in docs_names
    assert ".env" not in docs_names
    assert ".env.local" not in docs_names
    assert "prod.env" not in docs_names


@pytest.mark.skipif(os.name == "nt", reason="GNU/BusyBox find required")
def test_search_files_name_only_skips_recycle_and_env():
    r = files.search_files("invoice")
    assert r["count"] == 1 and r["results"][0].endswith("Invoice Acme.pdf")

    env_hits = files.search_files("env")
    assert all(not p.endswith(".env") and ".env." not in p for p in env_hits["results"])
    assert any(p.endswith("environment.txt") for p in env_hits["results"])


@pytest.mark.skipif(os.name == "nt", reason="GNU/BusyBox find required")
def test_search_files_escapes_glob_chars():
    assert files.search_files("*")["count"] == 0
    assert files.search_files("[a-z]")["count"] == 0


def test_search_rejects_bad_query():
    for q in ("", "x" * 101):
        with pytest.raises(ValueError):
            files.search_files(q)
