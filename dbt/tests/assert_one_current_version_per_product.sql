select product_key, count(*) as current_versions
from {{ ref('dim_product_history') }}
where is_current
group by product_key
having count(*) <> 1
