"""The wheel must carry the dbt project so `tracker transform` works without a checkout."""

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

REPO_ROOT = Path(__file__).resolve().parent.parent


def _names(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as zf:
        return zf.namelist()


def test_wheel_contains_dbt_project(built_wheel: Path) -> None:
    names = _names(built_wheel)
    for expected in (
        "price_tracker/dbt/dbt_project.yml",
        "price_tracker/dbt/profiles.yml",
        "price_tracker/dbt/models/marts/rpt_deal_candidates.sql",
    ):
        assert expected in names


def test_wheel_excludes_dbt_artifacts(built_wheel: Path) -> None:
    names = _names(built_wheel)
    assert any(n.startswith("price_tracker/dbt/") for n in names)  # guard: dbt is shipped
    bad = [
        n
        for n in names
        if "/target/" in n or "/logs/" in n or "/dbt_packages/" in n or n.endswith(".user.yml")
    ]
    assert bad == []


def test_wheel_dbt_matches_git_tracked_files(built_wheel: Path) -> None:
    """The wheel's dbt/ must be exactly the tracked dbt/ files: nothing missing, nothing stray."""
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("needs git and a .git directory to list tracked dbt files")
    listed = subprocess.run(
        ["git", "ls-files", "dbt"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    tracked = {name.removeprefix("dbt/") for name in listed}
    prefix = "price_tracker/dbt/"
    shipped = {
        n.removeprefix(prefix) for n in _names(built_wheel) if n.startswith(prefix) and n[-1] != "/"
    }
    assert tracked, "git ls-files dbt returned nothing"
    assert shipped == tracked, (
        f"missing from wheel: {sorted(tracked - shipped)}; "
        f"extra in wheel: {sorted(shipped - tracked)}"
    )
