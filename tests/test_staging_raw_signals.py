"""`stg_price_observations` exposes the site's own signals that live inside `raw` (JSON).

`raw` is free-form, so extraction must be defensive: rows from older versions, rows without the
keys and rows with junk values must still build, and never be read as sponsored or discounted.
"""

from datetime import datetime
from decimal import Decimal

import duckdb
import pytest

from price_tracker import cli
from price_tracker.models import Observation
from price_tracker.store import load

T = datetime(2026, 12, 28, 12, 0)


def _obs(product_id: str, raw: dict) -> Observation:
    return Observation(
        source="mercadolivre",
        product_id=product_id,
        title=f"Item {product_id}",
        price=Decimal("100.00"),
        list_price=Decimal("150.00"),
        observed_at=T,
        raw=raw,
    )


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    path = tmp_path_factory.mktemp("staging") / "prices.duckdb"
    load(
        path,
        [
            _obs("MLB1", {"sponsored": True, "discount_pct": 33, "rating": "4.9"}),
            _obs("MLB2", {"discount_pct": 40}),
            _obs("MLB3", {}),
            _obs("MLB4", {"sponsored": "yes", "discount_pct": "abc"}),  # junk, not guessed
            _obs("MLB5", {"sponsored": False, "discount_pct": 120}),  # out of range
            _obs("MLB6", {"discount_pct": 0}),
            _obs("MLB7", {}),
        ],
    )
    with duckdb.connect(str(path)) as con:  # a row from before `raw` was ever filled in
        con.execute("update raw.price_observations set raw = null where product_id = 'MLB7'")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TRACKER_DUCKDB_PATH", str(path))
        cli.transform()
    with duckdb.connect(str(path)) as con:
        rows = con.execute(
            "select product_id, is_sponsored, site_discount_pct "
            "from staging.stg_price_observations order by product_id"
        ).fetchall()
    return {pid: (sponsored, pct) for pid, sponsored, pct in rows}


def test_sponsored_flag_and_site_discount_are_extracted(staged):
    assert staged["MLB1"] == (True, 33)
    assert staged["MLB2"] == (False, 40)


def test_rows_without_the_keys_or_without_raw_default_safely(staged):
    assert staged["MLB3"] == (False, None)
    assert staged["MLB7"] == (False, None)


def test_junk_values_are_not_guessed(staged):
    assert staged["MLB4"] == (False, None)


def test_out_of_range_discounts_become_null(staged):
    assert staged["MLB5"] == (False, None)
    assert staged["MLB6"] == (False, None)
