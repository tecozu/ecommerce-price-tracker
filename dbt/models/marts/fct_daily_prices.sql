-- One row per product per day, with the trailing "normal" price the day is judged against.
-- The trailing window EXCLUDES the current day, so a sale can't hide inside its own baseline.
with daily as (
    select
        product_key,
        observed_date,
        min(price)              as min_price,
        max(price)              as max_price,
        -- ties on observed_at resolve to the higher price, same rule as rpt_deal_candidates
        arg_max(price, struct_pack(t := observed_at, p := price)) as close_price,
        max(list_price)         as list_price,
        max(claimed_discount)   as claimed_discount,
        count(*)                as observations
    from {{ ref('stg_price_observations') }}
    group by product_key, observed_date
)

select
    *,
    median(close_price) over w_baseline   as trailing_median_price,
    min(min_price)      over w_baseline   as trailing_min_price,
    count(*)            over w_baseline   as trailing_days,
    close_price / nullif(lag(close_price) over (partition by product_key order by observed_date), 0) - 1
                                        as change_vs_prev_day
from daily
window w_baseline as (
    partition by product_key
    order by observed_date
    range between interval {{ var('lookback_days') }} days preceding and interval 1 day preceding
)
