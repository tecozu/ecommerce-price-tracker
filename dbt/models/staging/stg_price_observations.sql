select
    source || ':' || product_id                       as product_key,
    source,
    product_id,
    trim(title)                                       as title,
    seller,
    url,
    image_url,
    observed_at,
    cast(observed_at as date)                         as observed_date,
    price,
    -- a "was" price that is not above the price is noise, not a discount claim
    case when list_price > price then list_price end  as list_price,
    case when list_price > price
         then round(1 - price / list_price, 4) end    as claimed_discount,
    -- `raw` is free-form JSON written by the collectors. Read it defensively: rows from older
    -- versions have no keys (or no raw at all) and must come out as "not sponsored, no figure".
    coalesce(json_extract_string(raw, '$.sponsored') = 'true', false)
                                                      as is_sponsored,
    -- the store's own percentage as shown on the page; a value outside 1..99 is not trusted
    case when try_cast(json_extract_string(raw, '$.discount_pct') as integer) between 1 and 99
         then try_cast(json_extract_string(raw, '$.discount_pct') as integer) end
                                                      as site_discount_pct
from {{ source('raw', 'price_observations') }}
where price > 0
