"""End-to-end check of the `marts.rpt_deal_candidates` contract on the synthetic source.

Runs collect -> dbt build into a temporary DuckDB (never the repo's data/ directory).
"""

import duckdb
import pytest

from price_tracker import cli

EXPECTED_COLUMNS = [
    "source",
    "product_id",
    "title",
    "seller",
    "observed_at",
    "price",
    "usual_price",
    "pct_below_usual",
    "store_claimed_was",
    "url",
    "image_url",
]


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("candidates") / "prices.duckdb"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TRACKER_DUCKDB_PATH", str(path))
        cli.main(["collect", "synthetic"])
        cli.transform()
    return path


def _query(db, sql):
    with duckdb.connect(str(db)) as con:  # same-process dbt holds a read-write handle
        cur = con.execute(sql)
        return [d[0] for d in cur.description], cur.fetchall()


def test_columns_and_order(db):
    cols, _ = _query(db, "select * from marts.rpt_deal_candidates")
    assert cols == EXPECTED_COLUMNS


def test_one_row_per_product_and_not_empty(db):
    _, rows = _query(
        db,
        "select count(*), count(distinct (source, product_id)) from marts.rpt_deal_candidates",
    )
    total, distinct = rows[0]
    assert total > 0
    assert total == distinct


def test_every_row_is_a_real_deal_and_the_latest_one(db):
    _, rows = _query(
        db,
        """
        select count(*) from marts.rpt_deal_candidates c
        where not exists (
            select 1 from marts.fct_deal_signals s
            where s.product_key = c.source || ':' || c.product_id
              and s.signal = 'REAL_DEAL'
              and s.observed_date = cast(c.observed_at as date)
              and s.close_price = c.price
        )
        or exists (
            select 1 from marts.fct_deal_signals s
            where s.product_key = c.source || ':' || c.product_id
              and s.signal = 'REAL_DEAL'
              and s.observed_date > cast(c.observed_at as date)
        )
        """,
    )
    assert rows[0][0] == 0


def test_observed_at_keeps_time_of_day(db):
    _, rows = _query(
        db, "select count(*) from marts.rpt_deal_candidates where hour(observed_at) = 0"
    )
    assert rows[0][0] == 0  # synthetic observations are at 09:00/21:00, never midnight
