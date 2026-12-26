"""One version everywhere: pyproject, the package, and the dbt project that ships in the wheel."""

import re
import tomllib
from pathlib import Path

import pytest

import price_tracker

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"


@pytest.mark.skipif(not PYPROJECT.is_file(), reason="not a source checkout (no pyproject.toml)")
def test_versions_match_pyproject() -> None:
    expected = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    assert price_tracker.__version__ == expected
    dbt_yml = (REPO_ROOT / "dbt" / "dbt_project.yml").read_text()
    match = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', dbt_yml, re.M)
    assert match, "no top-level version: in dbt_project.yml"
    assert match.group(1) == expected
