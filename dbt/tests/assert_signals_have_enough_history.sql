-- Every judged day must have at least `min_history_days` earlier days behind it.
-- Fails if a change to the filter in fct_deal_signals lets younger products through.
select product_key, observed_date, trailing_days
from {{ ref('fct_deal_signals') }}
where trailing_days < {{ min_history_days() }}
