-- Synthetic products carry their true behaviour in the raw payload, so the classifier
-- can be evaluated, not just executed: a product built as a fake discount must never
-- be flagged as a REAL_DEAL, and every honest sale must be detected at least once.
with truth as (
    select distinct
        source || ':' || product_id as product_key,
        json_extract_string(raw, '$.behaviour') as behaviour
    from {{ source('raw', 'price_observations') }}
    where source = 'synthetic'
),

flags as (
    select product_key,
           bool_or(signal = 'REAL_DEAL') as ever_real_deal
    from {{ ref('fct_deal_signals') }}
    group by product_key
)

select t.product_key, t.behaviour, f.ever_real_deal
from truth t
join flags f using (product_key)
where (t.behaviour = 'fake_discount' and f.ever_real_deal)
   or (t.behaviour = 'honest_sale' and not f.ever_real_deal)
