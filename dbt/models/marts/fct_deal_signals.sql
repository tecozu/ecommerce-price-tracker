-- Classifies every product-day against its own recent history:
--   REAL_DEAL      price well below the trailing median AND at a trailing low
--   FAKE_DISCOUNT  store claims a big discount but the price is not below normal
--   PRICE_HIKE     price jumped above normal (often the set-up for a fake sale)
--   NORMAL
with d as (
    select *
    from {{ ref('fct_daily_prices') }}
    where trailing_days >= {{ min_history_days() }}   -- not enough history to judge yet (default 7)
)

select
    d.*,
    close_price / trailing_median_price - 1 as vs_median,
    case
        when close_price <= trailing_median_price * {{ var('real_deal_threshold') }}
             and close_price <= trailing_min_price
            then 'REAL_DEAL'
        when claimed_discount >= {{ var('fake_claim_threshold') }}
             and close_price >= trailing_median_price * 0.97
            then 'FAKE_DISCOUNT'
        when close_price >= trailing_median_price * 1.15
            then 'PRICE_HIKE'
        else 'NORMAL'
    end as signal
from d
