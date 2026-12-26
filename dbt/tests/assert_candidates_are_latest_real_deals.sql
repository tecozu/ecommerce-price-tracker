-- Every candidate must be a REAL_DEAL day-close, and no later REAL_DEAL day may exist
-- for the same product (otherwise the mart would be serving a stale deal).
select c.source, c.product_id
from {{ ref('rpt_deal_candidates') }} c
where not exists (
    select 1 from {{ ref('fct_deal_signals') }} s
    where s.product_key = c.source || ':' || c.product_id
      and s.signal = 'REAL_DEAL'
      and s.observed_date = cast(c.observed_at as date)
      and s.close_price = c.price
)
or exists (
    select 1 from {{ ref('fct_deal_signals') }} s
    where s.product_key = c.source || ':' || c.product_id
      and s.signal = 'REAL_DEAL'
      and s.observed_date > cast(c.observed_at as date)
)
