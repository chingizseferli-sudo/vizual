-- Faster customer alerts, tone labelling and story duplicate check.
--
-- 1. sent_news (title, created_at): the worker looks up every new headline from
--    the last 24 hours before it sends an alert; title had no index.
-- 2. items_needing_sentiment(): starts from the matches of customers who track
--    competitors instead of testing every unlabelled item of the last two days.
-- 3. my_alerts(): the signed-in customer's newest alerts, read from their own
--    matches. The page joined four tables for all alerts before taking the newest.
-- 4. Three indexes that repeat a unique index on the same column are dropped.
-- Idempotent. Apply before the web app that calls my_alerts() is deployed.

-- 1. Indexes --------------------------------------------------------------------

create index if not exists sent_news_title_created_at_idx
  on public.sent_news (title, created_at desc);

create index if not exists monitored_items_sentiment_pending_idx
  on public.monitored_items ((coalesce(detected_at, created_at)) desc)
  where ai_classified_at is null;

-- 2. Tone labelling ----------------------------------------------------------------

-- Articles waiting for a tone label: recent, and matched by a customer who
-- tracks competitors (their own matches) or by a competitor.
create or replace function public.items_needing_sentiment(p_limit integer default 200)
returns table (id uuid, title text)
language sql
stable
security definer
set search_path = ''
as $$
  with wanted as (
    select match.item_id
    from public.monitor_matches match
    where match.created_at >= now() - interval '2 days'
      and match.monitor_id in (
        select monitor.id
        from public.user_monitors monitor
        join public.competitors competitor on competitor.user_id = monitor.user_id
      )
    union
    select match.item_id
    from public.competitor_matches match
    where match.created_at >= now() - interval '2 days'
  )
  select item.id, item.title
  from wanted
  join public.monitored_items item on item.id = wanted.item_id
  where item.ai_classified_at is null
    and coalesce(item.detected_at, item.created_at) >= now() - interval '2 days'
  order by coalesce(item.detected_at, item.created_at) desc
  limit least(greatest(coalesce(p_limit, 200), 1), 500);
$$;

revoke all on function public.items_needing_sentiment(integer) from public, anon, authenticated;
grant execute on function public.items_needing_sentiment(integer) to service_role;

-- 3. Customer alerts ----------------------------------------------------------------

create or replace function public.my_alerts(p_limit integer default 300)
returns table (
  id uuid,
  match_id uuid,
  channel text,
  recipient text,
  status text,
  sent_at timestamptz,
  matched_keyword text,
  title text,
  url text
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    alert.id,
    alert.match_id,
    alert.channel,
    alert.recipient,
    alert.status,
    alert.sent_at,
    recent.matched_keyword,
    item.title,
    item.url
  from (
    select match.id, match.item_id, match.matched_keyword
    from public.user_monitors monitor
    join public.monitor_matches match on match.monitor_id = monitor.id
    where monitor.user_id = (select auth.uid())
    order by match.created_at desc
    limit least(greatest(coalesce(p_limit, 300), 1), 300)
  ) recent
  join public.monitor_alerts alert on alert.match_id = recent.id
  left join public.monitored_items item on item.id = recent.item_id
  order by alert.sent_at desc;
$$;

revoke all on function public.my_alerts(integer) from public, anon;
grant execute on function public.my_alerts(integer) to authenticated;

-- 4. Duplicate indexes ---------------------------------------------------------------

drop index if exists public.sources_base_url_idx;
drop index if exists public.monitor_alerts_match_id_idx;
drop index if exists public.subscription_plans_code_idx;
