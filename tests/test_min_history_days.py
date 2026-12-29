"""`PRICE_TRACKER_MIN_HISTORY_DAYS`: how many earlier days a product needs before it gets a signal.

Each case runs collect -> dbt build on the synthetic source into a temporary DuckDB.
"""

import duckdb
import pytest

from price_tracker import cli

ENV = "PRICE_TRACKER_MIN_HISTORY_DAYS"


def _build(tmp_path, monkeypatch, value=None):
    db = tmp_path / "prices.duckdb"
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(db))
    monkeypatch.setenv("PRICE_TRACKER_WORK_DIR", str(tmp_path / "work"))
    if value is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, value)
    cli.main(["collect", "synthetic"])
    cli.transform()
    return db


def _history(db):
    with duckdb.connect(str(db)) as con:  # same-process dbt holds a read-write handle
        return con.execute(
            "select min(trailing_days), count(*) from marts.fct_deal_signals"
        ).fetchone()


def test_default_is_seven_days(tmp_path, monkeypatch):
    lowest, _ = _history(_build(tmp_path, monkeypatch))
    assert lowest == 7


def test_empty_value_means_the_default(tmp_path, monkeypatch):
    """A compose file passes `${VAR:-}`: present but empty must not break the build."""
    lowest, _ = _history(_build(tmp_path, monkeypatch, value=""))
    assert lowest == 7


@pytest.mark.parametrize("days", ["2", "3", "5"])
def test_a_lower_value_lets_younger_products_be_judged(tmp_path, monkeypatch, days):
    default_dir, custom_dir = tmp_path / "default", tmp_path / "custom"
    default_dir.mkdir()
    custom_dir.mkdir()
    _, default_rows = _history(_build(default_dir, monkeypatch))
    lowest, rows = _history(_build(custom_dir, monkeypatch, value=days))
    assert lowest == int(days)
    assert rows > default_rows


@pytest.mark.parametrize("bad", ["1", "0", "-3", "abc", "2.5"])
def test_values_below_two_or_not_integers_are_refused_before_dbt_runs(tmp_path, monkeypatch, bad):
    """One earlier day is not a baseline; 0 would leave the median NULL and flag nothing."""
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(tmp_path / "prices.duckdb"))
    monkeypatch.setenv("PRICE_TRACKER_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv(ENV, bad)
    with pytest.raises(SystemExit) as info:
        cli.transform()
    assert ENV in str(info.value)
    assert not (tmp_path / "work" / "target").exists()  # dbt never started
