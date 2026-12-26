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
         then round(1 - price / list_price, 4) end    as claimed_discount
from {{ source('raw', 'price_observations') }}
where price > 0
