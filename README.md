# E-commerce Price Tracker

[![CI](https://github.com/tecozu/ecommerce-price-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/tecozu/ecommerce-price-tracker/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![dbt](https://img.shields.io/badge/dbt-duckdb-orange)

**Is this "50% off" real?** This pipeline collects product prices from Brazilian
marketplaces, keeps the full history, and judges every price against the product's
own recent past. It separates **real deals** from **fake discounts**, where the store
inflates the "was" price while the actual price never moved.

```text
$ tracker collect synthetic && tracker transform && tracker deals
                        title  source    observed_date   price  usual_price  pct_below_usual  store_claimed_was
Lumen Coffee maker S (2026 model)  synthetic  2026-10-31  723.16      1107.15             34.7            1105.12
         Kappa Headphones Pro  synthetic  2026-10-31  343.71       522.17             34.2             508.33
      Nimbus Monitor 27in Max  synthetic  2026-10-31 1070.61      1570.74             31.8            1576.76
...
```

## Architecture

```mermaid
flowchart LR
    ML[Mercado Livre<br/>listing pages · Playwright] --> P[Source parsers<br/>→ Observation]
    SH[Shopee Affiliate API<br/>GraphQL · SHA256-signed] --> P
    SY[Synthetic generator<br/>with ground truth] --> P
    P --> RAW[(raw.price_observations<br/>append-only, PK source+product+time)]
    RAW --> STG[stg_price_observations]
    STG --> DIM[dim_product_history<br/>SCD type 2]
    STG --> DAY[fct_daily_prices<br/>trailing 30-day baseline]
    DAY --> SIG[fct_deal_signals<br/>REAL_DEAL · FAKE_DISCOUNT · PRICE_HIKE]
    SIG --> RPT[rpt_current_deals] --> AL[tracker deals<br/>stdout / webhook]
```

| Layer | Highlights |
|---|---|
| **Sources** | Each source returns the same `Observation` record. The Mercado Livre parser is a pure function over HTML, tested against a saved fixture (tracking redirects, lazy-loaded images, sponsored cards without price). The Shopee client signs requests as the official API requires, and the signature is unit-tested. |
| **Landing** | Append-only DuckDB table with primary key `(source, product_id, observed_at)` and `INSERT OR IGNORE`, so re-running a collection never duplicates rows. |
| **`dim_product_history`** | Type-2 SCD of title/seller, **derived from history with window functions** instead of `dbt snapshot`, so a backfill rebuilds the same dimension every time |
| **`fct_daily_prices`** | Daily min/max/close plus a **trailing 30-day median and minimum that exclude the current day**, so a sale can't hide inside its own baseline |
| **`fct_deal_signals`** | `REAL_DEAL`: price ≤ 85% of the usual price **and** at a 30-day low. `FAKE_DISCOUNT`: the store claims ≥ 30% off but the price is not below normal. `PRICE_HIKE`: often the set-up for a fake sale. Thresholds are dbt `vars`. |

## The classifier is evaluated, not just executed

The synthetic source simulates four behaviours (stable, honest sale, fake discount, and
bait-and-switch, where the price is raised before a "sale") and stores the true
behaviour in the raw payload. A dbt test (`assert_signals_match_synthetic_ground_truth`)
fails the build if any fake discount is ever flagged as a real deal, or if any honest
sale is missed.

| True behaviour | REAL_DEAL | FAKE_DISCOUNT | PRICE_HIKE | NORMAL |
|---|---:|---:|---:|---:|
| honest sale | **25** | 0 | 0 | 1137 |
| fake discount | **0** | 152 | 0 | 678 |
| bait-and-switch | **0** | 0 | 50 | 365 |
| stable | **0** | 0 | 0 | 2573 |

*(product-days, 60 products × 90 days)*

There are zero false positives: a bait-and-switch "sale" brings the price back to its
usual level, so it is correctly not a deal.

## Run it

```bash
pip install -e ".[dev]"
tracker collect synthetic          # 60 products x 90 days, deterministic
tracker transform                  # dbt build: models + tests
tracker deals                      # or: tracker deals --webhook https://hooks.slack.com/...

# real sources
pip install -e ".[scrape]" && playwright install chromium
tracker collect mercadolivre --url "https://lista.mercadolivre.com.br/air-fryer?" --pages 2
SHOPEE_APP_ID=... SHOPEE_SECRET=... tracker collect shopee --pages 2
```

`tracker transform` finds the dbt project through `PRICE_TRACKER_DBT_DIR` (if set), then the
copy bundled in the package (`price_tracker/dbt`), then `dbt/` in a source checkout. dbt's
`target/` and `logs/` go to `PRICE_TRACKER_WORK_DIR`, by default a `dbt-work/` folder next to the
DuckDB file (`TRACKER_DUCKDB_PATH`), never into the install. So a pinned `pip`/`uv` install from a
tag can run `tracker transform` without a checkout. Outside a checkout the default database is
`./data/prices.duckdb`.

A product is judged (REAL_DEAL, FAKE_DISCOUNT, ...) only after it has `min_history_days` earlier days
of prices, 7 by default. Set `PRICE_TRACKER_MIN_HISTORY_DAYS` to change it, for example `3` while a
history is still young. The smallest accepted value is 2: with one earlier day the "usual price" is a
single point, and with none there is nothing to compare against, so nothing would be flagged. A blank
value means the default. A shorter history gives a noisier baseline: lower it knowingly.

Scheduling is just `tracker collect ... && tracker transform && tracker deals` in cron
or any orchestrator. Scrape responsibly and within each site's terms of use.

## Deal candidates contract

`marts.rpt_deal_candidates` is the stable table for downstream consumers (alerts, queues,
dashboards). One row per `(source, product_id)`: the **closing observation (the day's last one) of the
product's latest `REAL_DEAL` day**. Unlike `rpt_current_deals` it is not limited to the latest
day, so consumers
filter on `observed_at` to decide how fresh a deal must be.

The mart does **not** say whether a deal is still live: a product whose latest day is no longer a
`REAL_DEAL` still appears through its older `REAL_DEAL` day. Treat `observed_at` as the freshness
signal and re-validate the price at your own pace.

| Column | Meaning |
| --- | --- |
| `source`, `product_id` | Product identity (unique together) |
| `title`, `seller`, `url`, `image_url` | Attributes as seen in that observation |
| `observed_at` | When that observation was taken, **naive UTC**, full timestamp precision |
| `price` | Price at that observation |
| `usual_price` | Trailing median price (previous 30 days, current day excluded), 2 decimals |
| `pct_below_usual` | How far `price` is below `usual_price`, positive number, 1 decimal |
| `store_claimed_was` | The "was" price the store showed, when it was above `price`; else null |

Columns come in this order. dbt tests enforce non-null keys, uniqueness of the pair, and that
every row is the latest `REAL_DEAL` of its product.

## Time and timezones

Raw timestamps (`raw.price_observations.observed_at`) are **naive UTC**: DuckDB `timestamp`
has no zone, and every fetcher stamps `datetime.now(UTC).replace(tzinfo=None)`, never local
time. Consumers should treat `observed_at` as UTC. (Synthetic data uses fixed example times.)

**Cutover (v0.2.0):** rows collected before this change stay as collected, in local time; only
new fetches are UTC. Day buckets around the cutover shift once by the collector's UTC offset.
For a collector behind UTC (e.g. Brazil, UTC-3) old rows read as UTC look older than they are,
never newer: the safe direction for freshness checks.

## Tests

- **pytest**: end-to-end `rpt_deal_candidates` contract on synthetic data (temp DuckDB),
  UTC stamping of both fetchers, BRL price parsing, the HTML parser on a fixture, Shopee signing and parsing,
  deterministic generation, idempotent loads
- **dbt**: grain uniqueness, SCD2 validity (one current version per product,
  `valid_to > valid_from`), price consistency, accepted signals, ground-truth evaluation
- **CI** runs both on every push, plus the full collect → transform → deals flow

## License

MIT
