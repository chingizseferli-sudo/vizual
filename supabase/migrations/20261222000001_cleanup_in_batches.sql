-- The daily retention job timed out every time (statement timeout): deleting a
-- monitored_items row cascades to monitor_alerts.item_id, which had no index, so
-- every deleted item scanned the whole alerts table. The failed job was retried
-- each worker cycle and kept the database busy, which also made the customers'
-- results page time out now and then.

create index if not exists monitor_alerts_item_id_idx
  on public.monitor_alerts (item_id);

-- The age of an item as the retention job reads it (an item with neither date is kept).
create index if not exists monitored_items_age_idx
  on public.monitored_items ((coalesce(detected_at, published_at)));

-- Deletes at most p_batch old items per call (matches, alerts and competitor
-- matches go with them by cascade) and returns how many it removed; the worker
-- calls it again while it returns a full batch.
drop function if exists public.cleanup_old_monitor_data(integer);

create or replace function public.cleanup_old_monitor_data(
  days_to_keep integer default 30,
  p_batch integer default 1000
)
returns integer
language plpgsql
security definer
set search_path = public
set statement_timeout = '120s'
as $$
declare
  safe_days integer := greatest(coalesce(days_to_keep, 30), 30);
  batch integer := least(greatest(coalesce(p_batch, 1000), 1), 5000);
  cutoff_time timestamptz := now() - make_interval(days => safe_days);
  removed integer;
begin
  with old_items as (
    select id
    from public.monitored_items
    where coalesce(detected_at, published_at) < cutoff_time
    order by coalesce(detected_at, published_at)
    limit batch
  ),
  gone as (
    delete from public.monitored_items
    where id in (select id from old_items)
    returning 1
  )
  select count(*) into removed from gone;

  if removed < batch then
    delete from public.competitor_insights
    where insight_date < (cutoff_time at time zone 'Asia/Baku')::date;
  end if;

  return removed;
end;
$$;

revoke all on function public.cleanup_old_monitor_data(integer, integer) from public, anon, authenticated;
grant execute on function public.cleanup_old_monitor_data(integer, integer) to service_role;
