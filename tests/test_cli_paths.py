"""Path resolution for `tracker transform`: where dbt, the database and dbt's scratch live."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from price_tracker import cli


def make_project(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "dbt_project.yml").write_text("name: x\n")
    return path


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("PRICE_TRACKER_DBT_DIR", "PRICE_TRACKER_WORK_DIR", "TRACKER_DUCKDB_PATH"):
        monkeypatch.delenv(var, raising=False)


def test_env_override_beats_package_and_checkout(tmp_path, monkeypatch):
    pkg, root = tmp_path / "pkg", tmp_path / "root"
    make_project(pkg / "dbt")
    make_project(root / "dbt")
    override = make_project(tmp_path / "override")
    monkeypatch.setattr(cli, "PACKAGE_DIR", pkg)
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.setenv("PRICE_TRACKER_DBT_DIR", str(override))
    assert cli.dbt_dir() == override.resolve()


def test_packaged_dbt_beats_checkout(tmp_path, monkeypatch):
    pkg, root = tmp_path / "pkg", tmp_path / "root"
    packaged = make_project(pkg / "dbt")
    make_project(root / "dbt")
    monkeypatch.setattr(cli, "PACKAGE_DIR", pkg)
    monkeypatch.setattr(cli, "ROOT", root)
    assert cli.dbt_dir() == packaged.resolve()


def test_falls_back_to_checkout(tmp_path, monkeypatch):
    pkg, root = tmp_path / "pkg", tmp_path / "root"
    pkg.mkdir()
    checkout = make_project(root / "dbt")
    monkeypatch.setattr(cli, "PACKAGE_DIR", pkg)
    monkeypatch.setattr(cli, "ROOT", root)
    assert cli.dbt_dir() == checkout.resolve()


def test_invalid_env_override_fails_loudly(tmp_path, monkeypatch):
    root = tmp_path / "root"
    make_project(root / "dbt")
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(cli, "PACKAGE_DIR", tmp_path / "pkg")
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.setenv("PRICE_TRACKER_DBT_DIR", str(empty))
    with pytest.raises(SystemExit, match="PRICE_TRACKER_DBT_DIR"):
        cli.dbt_dir()


def test_no_project_anywhere_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "PACKAGE_DIR", tmp_path / "pkg")
    monkeypatch.setattr(cli, "ROOT", tmp_path / "root")
    with pytest.raises(SystemExit, match="dbt_project.yml"):
        cli.dbt_dir()


def test_default_db_path_installed_uses_cwd(tmp_path, monkeypatch):
    root = tmp_path / "site-packages-parent"
    root.mkdir()
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.chdir(cwd)
    assert cli.default_db_path() == cwd / "data" / "prices.duckdb"


def test_default_db_path_checkout_uses_root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    make_project(root / "dbt")
    (root / "pyproject.toml").write_text("[project]\n")
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.chdir(tmp_path)
    assert cli.default_db_path() == root / "data" / "prices.duckdb"


def test_db_env_wins(tmp_path, monkeypatch):
    target = tmp_path / "custom.duckdb"
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(target))
    assert cli.db_path() == target.resolve()


def test_work_dir_default_and_override(tmp_path, monkeypatch):
    db = tmp_path / "d" / "x.duckdb"
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(db))
    assert cli.work_dir() == (tmp_path / "d" / "dbt-work").resolve()
    other = tmp_path / "elsewhere"
    monkeypatch.setenv("PRICE_TRACKER_WORK_DIR", str(other))
    assert cli.work_dir() == other.resolve()


def test_transform_passes_project_target_and_log_paths(tmp_path, monkeypatch):
    project = make_project(tmp_path / "proj")
    (project / "profiles.yml").write_text("x: {}\n")
    monkeypatch.setenv("PRICE_TRACKER_DBT_DIR", str(project))
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(tmp_path / "with space" / "p.duckdb"))
    calls: list[list[str]] = []

    class FakeRunner:
        def invoke(self, args):
            calls.append(list(args))
            return SimpleNamespace(success=True)

    monkeypatch.setattr("dbt.cli.main.dbtRunner", FakeRunner)
    cli.transform()

    (args,) = calls
    assert args[0] == "build"
    opt = {args[i]: args[i + 1] for i in range(1, len(args), 2)}
    assert opt["--project-dir"] == str(cli.dbt_dir())
    assert opt["--profiles-dir"] == str(cli.work_dir() / "profiles")
    assert (cli.work_dir() / "profiles" / "profiles.yml").is_file()
    assert opt["--target-path"] == str(cli.work_dir() / "target")
    assert opt["--log-path"] == str(cli.work_dir() / "logs")
    assert "with space" in opt["--target-path"]


def test_tilde_in_env_paths_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PRICE_TRACKER_WORK_DIR", "~/wk")
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", "~/db/p.duckdb")
    assert cli.work_dir() == (tmp_path / "wk").resolve()
    assert cli.db_path() == (tmp_path / "db" / "p.duckdb").resolve()
