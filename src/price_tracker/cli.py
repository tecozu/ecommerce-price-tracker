"""tracker: collect prices, transform with dbt, report deals.

tracker collect synthetic [--products 60 --days 90]
tracker collect mercadolivre --url "https://lista.mercadolivre.com.br/air-fryer?..."
tracker collect shopee [--pages 2]            (needs SHOPEE_APP_ID / SHOPEE_SECRET)
tracker transform                             dbt build (models + tests); env: PRICE_TRACKER_DBT_DIR
                                              (project), PRICE_TRACKER_WORK_DIR (scratch)
tracker deals [--webhook URL]                 print today's real deals, optionally POST them
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

import duckdb

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[2]


def _is_dbt_project(path: Path) -> bool:
    return (path / "dbt_project.yml").is_file()


def dbt_dir() -> Path:
    """Find the dbt project: env override, then the installed package, then a source checkout."""
    override = os.getenv("PRICE_TRACKER_DBT_DIR")
    if override:
        path = Path(override).expanduser().resolve()
        if not _is_dbt_project(path):
            sys.exit(f"PRICE_TRACKER_DBT_DIR={override} has no dbt_project.yml")
        return path
    candidates = [PACKAGE_DIR / "dbt", ROOT / "dbt"]
    for candidate in candidates:
        if _is_dbt_project(candidate):
            return candidate.resolve()
    tried = ", ".join(str(c / "dbt_project.yml") for c in candidates)
    sys.exit(f"dbt project not found (looked for dbt_project.yml in: {tried})")


def default_db_path() -> Path:
    """Checkout: <repo>/data. Installed package: ./data relative to where the user runs it."""
    if (ROOT / "pyproject.toml").is_file() and _is_dbt_project(ROOT / "dbt"):
        return ROOT / "data" / "prices.duckdb"
    return Path.cwd() / "data" / "prices.duckdb"


def db_path() -> Path:
    return Path(os.getenv("TRACKER_DUCKDB_PATH") or default_db_path()).expanduser().resolve()


def work_dir() -> Path:
    """Writable scratch for dbt's target/ and logs/ (never inside the install)."""
    override = os.getenv("PRICE_TRACKER_WORK_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (db_path().parent / "dbt-work").resolve()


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


MIN_HISTORY_ENV = "PRICE_TRACKER_MIN_HISTORY_DAYS"


def min_history_days() -> int | None:
    """Earlier days a product needs before it gets a signal; None means the project default (7).

    Blank counts as unset (a compose file passes `${VAR:-}`). Below 2 is refused: one earlier day
    is not a baseline, and 0 leaves the median NULL so nothing would be flagged at all.
    """
    raw = os.getenv(MIN_HISTORY_ENV, "").strip()
    if not raw:
        return None
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if days < 2:
        sys.exit(f"{MIN_HISTORY_ENV} must be an integer >= 2 (got {raw[:20]!r})")
    return days


def transform() -> None:
    from dbt.cli.main import dbtRunner

    days = min_history_days()  # validated before anything is written or dbt is started

    os.environ["TRACKER_DUCKDB_PATH"] = str(db_path())
    project = dbt_dir()
    work = work_dir()
    # dbt writes .user.yml next to profiles.yml; keep that out of the install.
    profiles = work / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(project / "profiles.yml", profiles / "profiles.yml")
    args = [
        "build",
        "--project-dir",
        str(project),
        "--profiles-dir",
        str(profiles),
        "--target-path",
        str(work / "target"),
        "--log-path",
        str(work / "logs"),
    ]
    if days is not None:
        args += ["--vars", json.dumps({"min_history_days": days})]
    res = dbtRunner().invoke(args)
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
