-- News older than 30 days is kept for one year in a private archive.
--
-- cleanup_old_monitor_data() used to delete old items for good. It now copies
-- each batch to archived_items / archived_matches in the same transaction and
-- only then deletes it, so an item is never lost between the two steps. Rows
-- detected more than 365 days ago leave the archive in the same job.
-- Customers still see 30 days: the archive has RLS on, no policies and no grants
-- for anon or authenticated. A deleted account takes its archived matches along.
-- Same signature and return value, so the worker needs no change. Idempotent.

create table if not exists public.archived_items (
  id uuid primary key,
  -- No foreign key: the archive outlives a removed source.
  source_id uuid,
  source_name text,
  title text not null,
  url text not null,
  published_at timestamptz,
  detected_at timestamptz,
  author text,
  like_count bigint,
  comment_count bigint,
  share_count bigint,
  view_count bigint,
  ai_sentiment text,
  ai_topic text,
  item_at timestamptz not null,
  archived_at timestamptz not null default now()
);

create index if not exists archived_items_item_at_idx
  on public.archived_items (item_at);

create table if not exists public.archived_matches (
  item_id uuid not null references public.archived_items (id) on delete cascade,
  user_id uuid not null references auth.users (id) on delete cascade,
  matched_keyword text not null,
  matched_at timestamptz,
  primary key (item_id, user_id, matched_keyword)
);

create index if not exists archived_matches_user_idx
  on public.archived_matches (user_id, matched_at desc);

alter table public.archived_items enable row level security;
alter table public.archived_matches enable row level security;
revoke all on public.archived_items, public.archived_matches from public, anon, authenticated;
grant select, insert, delete on public.archived_items, public.archived_matches to service_role;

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
  old_ids uuid[];
  removed integer;
begin
  select array_agg(old.id) into old_ids
  from (
    select id
    from public.monitored_items
    where coalesce(detected_at, published_at) < cutoff_time
    order by coalesce(detected_at, published_at)
    limit batch
    for update
  ) old;

  insert into public.archived_items (
    id, source_id, source_name, title, url, published_at, detected_at, author,
    like_count, comment_count, share_count, view_count, ai_sentiment, ai_topic, item_at
  )
  select
    item.id, item.source_id, source.name, item.title, item.url, item.published_at,
    item.detected_at, item.author, item.like_count, item.comment_count,
    item.share_count, item.view_count, item.ai_sentiment, item.ai_topic,
    coalesce(item.detected_at, item.published_at)
  from public.monitored_items item
  left join public.sources source on source.id = item.source_id
  where item.id = any (old_ids)
  on conflict (id) do nothing;

  insert into public.archived_matches (item_id, user_id, matched_keyword, matched_at)
  select match.item_id, monitor.user_id, coalesce(match.matched_keyword, ''), min(match.created_at)
  from public.monitor_matches match
  join public.user_monitors monitor on monitor.id = match.monitor_id
  where match.item_id = any (old_ids)
    and monitor.user_id is not null
  group by match.item_id, monitor.user_id, coalesce(match.matched_keyword, '')
  on conflict do nothing;

  delete from public.monitored_items where id = any (old_ids);
  get diagnostics removed = row_count;

  if removed < batch then
    delete from public.competitor_insights
    where insight_date < (cutoff_time at time zone 'Asia/Baku')::date;

    delete from public.archived_items
    where id in (
      select id from public.archived_items
      where item_at < now() - interval '365 days'
      order by item_at
      limit 20000
    );
  end if;

  return removed;
end;
$$;

revoke all on function public.cleanup_old_monitor_data(integer, integer) from public, anon, authenticated;
grant execute on function public.cleanup_old_monitor_data(integer, integer) to service_role;
