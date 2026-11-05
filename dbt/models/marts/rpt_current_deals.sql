-- What an alert job would send today: genuine deals on the latest observed day.
with latest as (
    select max(observed_date) as day from {{ ref('fct_deal_signals') }}
)

select
    p.title,
    p.seller,
    p.source,
    s.observed_date,
    s.close_price                                   as price,
    round(s.trailing_median_price, 2)               as usual_price,
    round(-100 * s.vs_median, 1)                    as pct_below_usual,
    s.list_price                                    as store_claimed_was,
    p.url
from {{ ref('fct_deal_signals') }} s
join latest on s.observed_date = latest.day
join {{ ref('dim_product_history') }} p on p.product_key = s.product_key and p.is_current
where s.signal = 'REAL_DEAL'
order by pct_below_usual desc
