# E-commerce Price Tracker

Price-history pipeline that separates real deals from fake discounts. Python 3.11+, DuckDB, dbt. Public portfolio repo.

## Commands
- `pip install -e ".[dev]"`
- `tracker collect synthetic && tracker transform && tracker deals`
- `pytest` and `ruff check .`

## Layout
`src/price_tracker/` (sources and CLI), `dbt/` (models, tests), `tests/`. Architecture is in `README.md`.

## Rules
- Raw landing is append-only; collection stays idempotent.
- The trailing baseline excludes the current day.
- A model change comes with a dbt test.
- Never commit Shopee credentials.
- `PRICE_TRACKER_DBT_DIR` / `PRICE_TRACKER_WORK_DIR` control the dbt project and its output; wheel ships `dbt/` via force-include.
