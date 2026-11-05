"""Append-only, idempotent landing of observations in DuckDB."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from price_tracker.models import Observation

DDL = """
create schema if not exists raw;
create table if not exists raw.price_observations (
    source       varchar   not null,
    product_id   varchar   not null,
    observed_at  timestamp not null,
    title        varchar,
    price        decimal(12, 2) not null,
    list_price   decimal(12, 2),
    url          varchar,
    image_url    varchar,
    seller       varchar,
    raw          json,
    loaded_at    timestamp default current_timestamp,
    primary key (source, product_id, observed_at)
);
"""
COLUMNS = [
    "source",
    "product_id",
    "observed_at",
    "title",
    "price",
    "list_price",
    "url",
    "image_url",
    "seller",
    "raw",
]


def load(db_path: Path, observations: list[Observation]) -> int:
    """Insert observations; ones already stored (same source/product/time) are skipped."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(db_path)) as con:
        con.execute(DDL)
        if not observations:
            return 0
        df = pd.DataFrame(
            [
                [
                    o.source,
                    o.product_id,
                    o.observed_at,
                    o.title,
                    o.price,
                    o.list_price,
                    o.url,
                    o.image_url,
                    o.seller,
                    json.dumps(o.raw, default=str),
                ]
                for o in observations
            ],
            columns=COLUMNS,
        )
        before = con.execute("select count(*) from raw.price_observations").fetchall()[0][0]
        con.register("incoming", df)
        con.execute(
            f"insert or ignore into raw.price_observations ({', '.join(COLUMNS)}) "
            f"select {', '.join(COLUMNS)} from incoming"
        )
        after = con.execute("select count(*) from raw.price_observations").fetchall()[0][0]
        return after - before
