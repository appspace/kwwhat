{{
  config(
    materialized='view'
  )
}}

with chargers as (
    select
        charger_id,
        commissioned_ts,
        decommissioned_ts
    from {{ ref('int_chargers') }}
    where commissioned_ts is not null
),

-- A charger still in commission counts up to the end of processed data: int_status_changes' watermark, which the
-- downtime models share as dense_watermark_relation. Ending at the latest raw log instead would count minutes that
-- downtime hasn't been computed for yet as up, and would make this view read the raw source at query time.
charger_commissioned_span as (
    select
        charger_id,
        commissioned_ts,
        coalesce(decommissioned_ts, (select max(_incremental_ts) from {{ ref('int_status_changes') }})) as decommissioned_ts
    from chargers
),

calendar as (
    select date_id
    from {{ ref('dim_dates') }}
),

commissioned_days as (
    select
        c.charger_id,
        d.date_id,
        c.commissioned_ts,
        c.decommissioned_ts
    from charger_commissioned_span as c
    cross join calendar as d
    where d.date_id >= cast(c.commissioned_ts as date)
      and d.date_id <= cast(c.decommissioned_ts as date)
),

span_bounds as (
    select
        charger_id,
        date_id,
        -- date_id is DATE; cast so it compares with the timestamps on every warehouse
        greatest(commissioned_ts, cast(date_id as {{ dbt.type_timestamp() }})) as span_start,
        least(decommissioned_ts, {{ timestamp_add('day', 1, 'date_id') }}) as span_end
    from commissioned_days
),

per_day_minutes as (
    select
        charger_id,
        date_id,
        greatest(0, {{ dbt.datediff('span_start', 'span_end', 'minute') }}) as commissioned_minutes
    from span_bounds
)

select
    charger_id,
    date_id,
    commissioned_minutes
from per_day_minutes
where commissioned_minutes > 0
