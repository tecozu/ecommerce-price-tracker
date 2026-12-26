"""Hand-built histories pinning the `rpt_deal_candidates` contract (temp DuckDB, no network)."""

from datetime import datetime, timedelta
from decimal import Decimal

import duckdb

from price_tracker import cli
from price_tracker.models import Observation

START = datetime(2026, 1, 1, 9)


def _obs(pid, when, price, title="Thing"):
    return Observation(
        source="test", product_id=pid, title=title, price=Decimal(price), observed_at=when
    )


def _history(pid, deal_prices, tail_prices=()):
    """10 flat days at 100.00, then the given (hour, price) rows on day 11 and day 12."""
    rows = [_obs(pid, START + timedelta(days=d), "100.00") for d in range(10)]
    day11 = START + timedelta(days=10)
    rows += [_obs(pid, day11.replace(hour=h), p) for h, p in deal_prices]
    day12 = START + timedelta(days=11)
    rows += [_obs(pid, day12.replace(hour=h), p) for h, p in tail_prices]
    return rows


def _run(tmp_path, monkeypatch, observations, *, duplicates=()):
    """Land `observations`; `duplicates` are inserted after dropping the landing table's key."""
    from price_tracker.store import load

    db = tmp_path / "p.duckdb"
    monkeypatch.setenv("TRACKER_DUCKDB_PATH", str(db))
    load(db, observations)
    if duplicates:
        # The landing table's primary key forbids two rows with the same (source, product, time).
        # Rebuild it without the key to prove the mart is deterministic even if that relaxes.
        with duckdb.connect(str(db)) as con:
            con.execute("create table raw.t as select * from raw.price_observations")
            con.execute("drop table raw.price_observations")
            con.execute("alter table raw.t rename to price_observations")
            for o in duplicates:
                con.execute(
                    "insert into raw.price_observations (source, product_id, observed_at, title,"
                    " price) values (?, ?, ?, ?, ?)",
                    [o.source, o.product_id, o.observed_at, o.title, o.price],
                )
    return db


def _mart(db):
    with duckdb.connect(str(db)) as con:
        return con.execute(
            "select product_id, observed_at, price from marts.rpt_deal_candidates order by 1"
        ).fetchall()


def test_old_real_deal_survives_a_normal_latest_day_and_closing_row_wins(tmp_path, monkeypatch):
    rows = _history("A", [(9, "75.00"), (21, "70.00")], tail_prices=[(9, "100.00")])
    db = _run(tmp_path, monkeypatch, rows)
    cli.transform()
    # latest day (day 12) is NORMAL, but day 11 was a REAL_DEAL: it still appears, with the
    # day's CLOSING observation (21:00 at 70.00), not the first one (09:00 at 75.00)
    assert _mart(db) == [("A", datetime(2026, 1, 11, 21), Decimal("70.00"))]


def test_same_timestamp_tie_is_deterministic_and_matches_close_price(tmp_path, monkeypatch):
    rows = _history("B", [(9, "60.00")])
    tie = [_obs("B", datetime(2026, 1, 11, 9), "70.00")]
    db = _run(tmp_path, monkeypatch, rows, duplicates=tie)
    cli.transform()
    with duckdb.connect(str(db)) as con:
        close = con.execute(
            "select close_price from marts.fct_deal_signals where product_key = 'test:B' "
            "and signal = 'REAL_DEAL'"
        ).fetchall()
    assert _mart(db) == [("B", datetime(2026, 1, 11, 9), Decimal("70.00"))]
    assert close == [(Decimal("70.00"),)]  # greater price wins the tie, in both models
