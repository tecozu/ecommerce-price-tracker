"""tracker: collect prices, transform with dbt, report deals.

tracker collect synthetic [--products 60 --days 90]
tracker collect mercadolivre --url "https://lista.mercadolivre.com.br/air-fryer?..."
tracker collect shopee [--pages 2]            (needs SHOPEE_APP_ID / SHOPEE_SECRET)
tracker transform                             dbt build (models + tests)
tracker deals [--webhook URL]                 print today's real deals, optionally POST them
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
DBT_DIR = ROOT / "dbt"


def db_path() -> Path:
    return Path(os.getenv("TRACKER_DUCKDB_PATH", ROOT / "data" / "prices.duckdb")).resolve()


def collect(args: argparse.Namespace) -> None:
    from price_tracker.store import load

    if args.source == "synthetic":
        from price_tracker.sources.synthetic import generate

        obs = generate(n_products=args.products, days=args.days)
    elif args.source == "mercadolivre":
        from price_tracker.sources.mercadolivre import fetch

        obs = fetch(args.url, max_pages=args.pages)
    else:
        from price_tracker.sources.shopee import fetch

        obs = fetch(pages=args.pages)
    new = load(db_path(), obs)
    print(f"{args.source}: {len(obs)} observations collected, {new} new")


def transform() -> None:
    from dbt.cli.main import dbtRunner

    os.environ["TRACKER_DUCKDB_PATH"] = str(db_path())
    res = dbtRunner().invoke(
        ["build", "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    )
    if not res.success:
        sys.exit("dbt build failed")


def deals(webhook: str | None) -> None:
    with duckdb.connect(str(db_path()), read_only=True) as con:
        df = con.execute("select * from marts.rpt_current_deals").df()
    if df.empty:
        print("no real deals today")
        return
    print(df.to_string(index=False, max_colwidth=40))
    if webhook:
        import requests

        payload = json.loads(df.to_json(orient="records", date_format="iso"))
        requests.post(webhook, json={"deals": payload}, timeout=15).raise_for_status()
        print(f"sent {len(df)} deals to webhook")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="tracker", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("source", choices=["synthetic", "mercadolivre", "shopee"])
    c.add_argument("--products", type=int, default=60)
    c.add_argument("--days", type=int, default=90)
    c.add_argument("--url")
    c.add_argument("--pages", type=int, default=2)
    sub.add_parser("transform")
    d = sub.add_parser("deals")
    d.add_argument("--webhook", default=os.getenv("DEALS_WEBHOOK_URL"))
    args = p.parse_args(argv)

    if args.cmd == "collect":
        if args.source == "mercadolivre" and not args.url:
            p.error("--url is required for mercadolivre")
        collect(args)
    elif args.cmd == "transform":
        transform()
    else:
        deals(args.webhook)


if __name__ == "__main__":
    main()
