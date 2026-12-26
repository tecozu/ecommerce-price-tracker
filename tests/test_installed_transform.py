"""Acceptance test: `tracker transform` works from an installed wheel, no checkout around.

We install the built wheel into a throwaway directory (pip --target) and run the CLI with the
current interpreter and PYTHONPATH pointing at it. No venv: a venv created inside a venv would
not see the parent's dependencies (dbt, duckdb).
"""

import os
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import duckdb
import pytest

Run = Callable[..., subprocess.CompletedProcess[str]]


def _tree(root: Path) -> list[Path]:
    return sorted(root.rglob("*"))


def _set_writable(root: Path, writable: bool) -> None:
    """Add or remove write permission on every file and directory under root (and root)."""
    for p in [root, *root.rglob("*")]:
        if p.is_symlink():
            continue
        mode = p.stat().st_mode
        if writable:
            p.chmod(mode | stat.S_IWUSR)
        else:
            p.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


@pytest.fixture
def installed_site(built_wheel: Path, tmp_path: Path) -> Iterator[Path]:
    # A path containing a space must work end to end.
    base = tmp_path / "with space"
    site = base / "site"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(site),
            str(built_wheel),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"pip install failed:\n{proc.stdout}\n{proc.stderr}"
    try:
        yield site
    finally:
        _set_writable(site, True)  # so pytest can clean tmp_path


@pytest.mark.slow
def test_transform_from_installed_wheel(installed_site: Path) -> None:
    site = installed_site
    base = site.parent
    db = base / "data" / "prices.duckdb"

    env = os.environ.copy()
    env.pop("PRICE_TRACKER_DBT_DIR", None)  # no override may make this pass
    env.pop("PRICE_TRACKER_WORK_DIR", None)
    env["PYTHONPATH"] = str(site)
    env["TRACKER_DUCKDB_PATH"] = str(db)

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "price_tracker.cli", *args],
            cwd=base,
            env=env,
            capture_output=True,
            text=True,
        )

    # 1. Guard: the installed copy, not the editable checkout, is under test.
    guard = subprocess.run(
        [sys.executable, "-c", "import price_tracker; print(price_tracker.__file__)"],
        cwd=base,
        env=env,
        capture_output=True,
        text=True,
    )
    assert guard.returncode == 0, guard.stderr
    assert Path(guard.stdout.strip()).is_relative_to(site), guard.stdout

    # 2. Collect synthetic data (default sizes: the ground-truth dbt test needs them).
    collected = run("collect", "synthetic")
    assert collected.returncode == 0, collected.stdout + collected.stderr

    # 2b. Writable install: dbt must not drop anything (e.g. .user.yml) into it. The read-only
    # runs below cannot catch this, because a failed write there is silent.
    before = _tree(site)
    writable = run("transform")
    assert writable.returncode == 0, writable.stdout + writable.stderr
    assert _tree(site) == before, set(_tree(site)) ^ set(before)

    # 3. Freeze the install, make it read-only, transform.
    can_lock = os.geteuid() != 0  # root ignores permissions, so locking proves nothing
    if can_lock:
        _set_writable(site, False)
    try:
        first = run("transform")
        out = first.stdout + first.stderr
        assert first.returncode == 0, out
        assert "Traceback" not in out, out

        # 4. Nothing was written into the install (including dbt's .user.yml).
        assert _tree(site) == before
    finally:
        _set_writable(site, True)

    # 5. The mart exists and is readable.
    with duckdb.connect(str(db), read_only=True) as con:
        con.execute("select count(*) from marts.rpt_deal_candidates").fetchone()

    # 6. Idempotent: a second run on the same work dir and database succeeds.
    if can_lock:
        _set_writable(site, False)
    try:
        second = run("transform")
        assert second.returncode == 0, second.stdout + second.stderr
        assert _tree(site) == before
    finally:
        _set_writable(site, True)

    # 7. dbt output landed in the work dir, not the install.
    assert (base / "data" / "dbt-work" / "target").is_dir()
