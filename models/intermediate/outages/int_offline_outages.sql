{{
  config(
    materialized='incremental',
    unique_key=["charger_id", "from_ts"],
    incremental_strategy="merge",
    cluster_by="from_ts"
  )
}}

-- Incremental strategy: open-record reconciliation; merge one charger outage per charger_id + from_ts.
-- Watermark: the latest two distinct int_status_changes._incremental_ts values define this sparse model's window;
-- the upper boundary remains capped by incremental_window and the newest source event.
-- Source messages are read through the inclusive upper boundary so an outage cut off by the prior run can continue.
-- Reprocessing: an ongoing outage ends at the window end, then the next window's boundary outage joins it and
-- extends it via least/greatest. The saved outage may already run past the window start (the same window is read
-- again when int_status_changes has not advanced), so the join takes any outage that covers or touches that start.
-- A window with no messages writes nothing.
-- Late arrivals before the boundary require a backfill or full refresh.


{% set charge_point_initiated_actions = [
    'Authorize', 'BootNotification', 'DataTransfer',
    'DiagnosticStatusNotification', 'FirmwareStatusNotification',
    'Heartbeat', 'MeterValues', 'StartTransaction',
    'StatusNotification', 'StopTransaction'
] %}

with incremental_date_range as (
    {{ incremental_date_range(dense_watermark_relation=ref('int_status_changes')) }}
),

-- Charge point initiated messages (CALL messages) in this run's window
window_messages as (
    select
        charger_id,
        ingested_timestamp
    from {{ ref("stg_ocpp_logs") }}
    where ingested_timestamp >= (select from_timestamp from incremental_date_range)
        and ingested_timestamp <= (select to_timestamp from incremental_date_range)
        and message_type_id = '{{ var("message_type_ids").CALL }}'
        and action in ({{ "'" + "', '".join(charge_point_initiated_actions) + "'" }})
),

-- End of monitoring: the window end, which incremental_date_range never lets pass the newest source row. An ongoing
-- outage runs to it, so the next window, which starts there, continues the outage. Null
-- when the window has no messages at all, so a gap in ingestion is not read as every charger going offline. It is
-- also the to_ts of ongoing outages, which fact_downtime_daily reads changed outages by.
window_end as (
    select
        case
            when max(ingested_timestamp) is not null
                then (select to_timestamp from incremental_date_range)
        end as monitoring_end_ts
    from window_messages
),

-- charger context: time window per charger that should have events within boundaries of this incremental run
charger_context as (
    select
        charger_id,
        greatest(
            commissioned_ts,
            (select from_timestamp from incremental_date_range)
        ) as monitoring_start_ts,
        least(
            coalesce(decommissioned_ts, (select monitoring_end_ts from window_end)),
            (select monitoring_end_ts from window_end)
        ) as monitoring_end_ts
    from {{ ref("int_chargers") }}
    where commissioned_ts is not null
        and commissioned_ts < (select monitoring_end_ts from window_end)
        and (decommissioned_ts is null or decommissioned_ts > (select from_timestamp from incremental_date_range))
),

-- Charger messages: window messages joined with charger context
charger_messages as (
    select
        cc.charger_id,
        cc.monitoring_start_ts,
        cc.monitoring_end_ts,
        wm.ingested_timestamp
    from charger_context as cc
    inner join window_messages as wm
        on cc.charger_id = wm.charger_id
        and wm.ingested_timestamp >= cc.monitoring_start_ts
        and wm.ingested_timestamp <= cc.monitoring_end_ts
),

message_gaps as (
    select
        charger_id,
        monitoring_start_ts,
        monitoring_end_ts,
        ingested_timestamp as current_ts,
        lag(ingested_timestamp) over (partition by charger_id order by ingested_timestamp) as prev_ts,
        lead(ingested_timestamp) over (partition by charger_id order by ingested_timestamp) as next_ts
    from charger_messages
),

outages_from_gaps as (
    -- Gap before first message (from monitoring_start to first message)
    select
        charger_id,
        monitoring_start_ts as from_ts,
        current_ts as to_ts
    from message_gaps
    where prev_ts is null and current_ts > monitoring_start_ts

    union all

    -- Gaps between consecutive messages
    select
        charger_id,
        prev_ts as from_ts,
        current_ts as to_ts
    from message_gaps
    where prev_ts is not null and prev_ts < current_ts

    union all

    -- Gap after last message (from last message to monitoring_end)
    select
        charger_id,
        current_ts as from_ts,
        monitoring_end_ts as to_ts
    from message_gaps
    where next_ts is null and current_ts < monitoring_end_ts
),

chargers_with_no_messages as (
    select
        cc.charger_id,
        cc.monitoring_start_ts as from_ts,
        cc.monitoring_end_ts as to_ts
    from charger_context as cc
    where not exists (
        select 1
        from charger_messages as cm
        where cm.charger_id = cc.charger_id
    )
),

new_outages as (
    select charger_id, from_ts, to_ts from outages_from_gaps
    union all
    select charger_id, from_ts, to_ts from chargers_with_no_messages
),

{% if is_incremental() %}
-- Read saved outages that started before this window and reach it
open_outages as (
    select
        charger_id,
        from_ts,
        to_ts,
        (select from_timestamp from incremental_date_range) as window_start_ts
    from {{ this }}
    where from_ts < (select from_timestamp from incremental_date_range)
        and to_ts >= (select from_timestamp from incremental_date_range)
),

merged_outages as (
    select
        n.charger_id,
        least(coalesce(o.from_ts, n.from_ts), n.from_ts) as from_ts,
        greatest(coalesce(o.to_ts, n.to_ts), n.to_ts) as to_ts
    from new_outages as n
    left join open_outages as o
        on n.charger_id = o.charger_id
        and o.window_start_ts = n.from_ts
),

all_outages as (
    select
        charger_id,
        from_ts,
        to_ts,
        {{ dbt.datediff('from_ts', 'to_ts', 'second') }} as duration_seconds
    from merged_outages
)

{% else %}

all_outages as (
    select
        charger_id,
        from_ts,
        to_ts,
        {{ dbt.datediff('from_ts', 'to_ts', 'second') }} as duration_seconds
    from new_outages
)

{% endif %}

select
    charger_id,
    from_ts,
    to_ts,
    duration_seconds / 60 as duration_minutes,
    (select to_timestamp from incremental_date_range) as _incremental_ts
from all_outages
where duration_seconds > {{ var("heartbeat_interval_seconds") }}
