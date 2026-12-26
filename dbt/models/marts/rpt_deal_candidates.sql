-- Stable contract for downstream consumers: the latest genuine deal per product.
-- Unlike rpt_current_deals it is NOT limited to the latest calendar day, so a consumer
-- that polls less often than daily still sees recent deals; it filters on `observed_at`.
-- Grain: one row per (source, product_id). `observed_at` is naive UTC (see README).
with latest_real_deal as (
    select *
    from {{ ref('fct_deal_signals') }}
    where signal = 'REAL_DEAL'
    qualify row_number() over (partition by product_key order by observed_date desc) = 1
),

-- the raw observation that closed that day (fct_deal_signals judges the day's close price);
-- same tiebreak as fct_daily_prices.close_price: latest observed_at, then the higher price
closing_observation as (
    select *
    from {{ ref('stg_price_observations') }}
    qualify row_number() over (
        partition by product_key, observed_date
        order by observed_at desc, price desc, title
    ) = 1
)

select
    o.source,
    o.product_id,
    o.title,
    o.seller,
    o.observed_at,
    o.price,
    round(s.trailing_median_price, 2)               as usual_price,
    round(-100 * s.vs_median, 1)                    as pct_below_usual,
    o.list_price                                    as store_claimed_was,
    o.url,
    o.image_url
from latest_real_deal s
join closing_observation o
    on o.product_key = s.product_key and o.observed_date = s.observed_date
order by o.source, o.product_id
