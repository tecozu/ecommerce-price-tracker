-- Type-2 slowly changing dimension built from the observation history itself:
-- a new version starts whenever the title or seller of a product changes.
-- (Derived from history instead of `dbt snapshot`, so backfills are reproducible.)
with ordered as (
    select
        product_key, source, product_id, title, seller, url, observed_at,
        lag(title || '|' || coalesce(seller, '')) over w as prev_attrs
    from {{ ref('stg_price_observations') }}
    window w as (partition by product_key order by observed_at)
),

changes as (
    select *
    from ordered
    where prev_attrs is null or prev_attrs <> title || '|' || coalesce(seller, '')
)

select
    md5(product_key || '|' || cast(observed_at as varchar))           as product_version_id,
    product_key, source, product_id, title, seller, url,
    observed_at                                                        as valid_from,
    lead(observed_at) over (partition by product_key order by observed_at) as valid_to,
    lead(observed_at) over (partition by product_key order by observed_at) is null as is_current
from changes
