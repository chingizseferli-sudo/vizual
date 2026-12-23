-- Account status in customer functions, form limits, Telegram links and grants.
--
-- 1. active_customer_id(): the signed-in customer while their account is active
--    (admins always). The customer functions and match policies use it.
-- 2. Demo and feedback forms count messages per visitor.
-- 3. Plain /start relinks a chat that left with /stop.
-- 4. Table grants and the public-site-assets read policy match what the app uses.
-- Idempotent.

-- 1. Account status ----------------------------------------------------------------

-- current_user_account_state() also catches a demo that ran out before the daily
-- expire_demo_accounts() run.
create or replace function public.active_customer_id()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select (select auth.uid())
  where exists (
    select 1 from public.current_user_account_state() state where state.status = 'active'
  ) or public.is_admin_user();
$$;

revoke all on function public.active_customer_id() from public, anon;
grant execute on function public.active_customer_id() to authenticated;

drop policy if exists monitor_matches_active_account on public.monitor_matches;
create policy monitor_matches_active_account on public.monitor_matches
  as restrictive for select to authenticated
  using ((select public.active_customer_id()) is not null);

drop policy if exists competitor_matches_active_account on public.competitor_matches;
create policy competitor_matches_active_account on public.competitor_matches
  as restrictive for select to authenticated
  using ((select public.active_customer_id()) is not null);

drop policy if exists competitor_insights_active_account on public.competitor_insights;
create policy competitor_insights_active_account on public.competitor_insights
  as restrictive for select to authenticated
  using ((select public.active_customer_id()) is not null);

create or replace function public.my_result_matches(p_days integer)
returns table (
  match_id uuid,
  item_id uuid,
  matched_keyword text,
  match_created_at timestamptz,
  title text,
  url text,
  published_at timestamptz,
  detected_at timestamptz,
  host text,
  network text,
  author text,
  like_count bigint,
  comment_count bigint,
  share_count bigint,
  view_count bigint,
  engagement bigint
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    match.id,
    match.item_id,
    match.matched_keyword,
    match.created_at,
    item.title,
    item.url,
    item.published_at,
    item.detected_at,
    coalesce(item.link_host, '-'),
    item.link_network,
    item.author,
    item.like_count,
    item.comment_count,
    item.share_count,
    item.view_count,
    item.engagement
  from public.user_monitors monitor
  join public.monitor_matches match on match.monitor_id = monitor.id
  left join public.monitored_items item on item.id = match.item_id
  where monitor.user_id = (select public.active_customer_id())
    and match.created_at >= now() - interval '31 days'
    and coalesce(item.detected_at, match.created_at, item.published_at)
      >= now() - make_interval(days => least(greatest(coalesce(p_days, 31), 1), 31));
$$;

create or replace function public.my_story_matches()
returns table (
  id uuid,
  item_id uuid,
  matched_keyword text,
  created_at timestamptz,
  title text,
  url text,
  published_at timestamptz,
  detected_at timestamptz
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    match.id,
    match.item_id,
    match.matched_keyword,
    match.created_at,
    item.title,
    item.url,
    item.published_at,
    item.detected_at
  from public.user_monitors monitor
  join public.monitor_matches match on match.monitor_id = monitor.id
  join public.monitored_items item on item.id = match.item_id
  where monitor.user_id = (select public.active_customer_id())
    and match.created_at >= now() - interval '31 days'
  order by match.created_at desc
  limit 3000;
$$;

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
    where monitor.user_id = (select public.active_customer_id())
    order by match.created_at desc
    limit least(greatest(coalesce(p_limit, 300), 1), 300)
  ) recent
  join public.monitor_alerts alert on alert.match_id = recent.id
  left join public.monitored_items item on item.id = recent.item_id
  order by alert.sent_at desc;
$$;

create or replace function public.my_competitor_stats(p_days integer default 7)
returns table (
  kind text,
  competitor_id uuid,
  name text,
  mentions integer,
  positive integer,
  neutral integer,
  negative integer
)
language sql
stable
security definer
set search_path = ''
as $$
  select * from public.competitor_stats((select public.active_customer_id()), p_days);
$$;

create or replace function public.my_broadcast_segment(p_id uuid)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select jsonb_build_object(
    'id', segment.id,
    'channel', channel.name,
    'started_at', segment.started_at,
    'duration_seconds', segment.duration_seconds,
    'transcript', segment.transcript,
    'keywords', coalesce((
      select jsonb_agg(distinct match.matched_keyword)
      from public.monitor_matches match
      join public.user_monitors monitor on monitor.id = match.monitor_id
      where match.item_id = segment.item_id
        and monitor.user_id = (select public.active_customer_id())
    ), '[]'::jsonb)
  )
  from public.broadcast_segments segment
  join public.broadcast_channels channel on channel.id = segment.channel_id
  where segment.id = p_id
    and (
      public.is_admin_user()
      or exists (
        select 1
        from public.monitor_matches match
        join public.user_monitors monitor on monitor.id = match.monitor_id
        where match.item_id = segment.item_id
          and monitor.user_id = (select public.active_customer_id())
      )
    );
$$;

create or replace function public.update_competitor(p_competitor_id uuid, p_name text, p_keywords text[])
returns public.competitors
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := (select auth.uid());
  v_input record;
  v_row public.competitors;
begin
  if v_user_id is null then
    raise exception 'AUTH_REQUIRED' using errcode = '28000';
  end if;
  if (select public.active_customer_id()) is null then
    raise exception 'ACCOUNT_NOT_ACTIVE' using errcode = '42501';
  end if;

  select * into v_input from public.clean_competitor_input(p_name, p_keywords);

  if exists (
    select 1 from public.competitors competitor
    where competitor.user_id = v_user_id
      and competitor.id <> p_competitor_id
      and lower(competitor.name) = lower(v_input.name)
  ) then
    raise exception 'COMPETITOR_EXISTS' using errcode = '23505';
  end if;

  update public.competitors competitor
  set name = v_input.name, keywords = v_input.keywords, updated_at = now()
  where competitor.id = p_competitor_id and competitor.user_id = v_user_id
  returning * into v_row;

  if v_row.id is null then
    raise exception 'COMPETITOR_NOT_FOUND' using errcode = 'P0002';
  end if;

  return v_row;
end;
$$;

create or replace function public.set_keyword_aliases(p_keyword_id uuid, p_aliases text[])
returns public.monitor_keywords
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := (select auth.uid());
  v_keyword text;
  v_aliases text[];
  v_row public.monitor_keywords;
begin
  if v_user_id is null then
    raise exception 'AUTH_REQUIRED' using errcode = '28000';
  end if;
  if (select public.active_customer_id()) is null then
    raise exception 'ACCOUNT_NOT_ACTIVE' using errcode = '42501';
  end if;

  select keyword.keyword into v_keyword
  from public.monitor_keywords keyword
  join public.user_monitors monitor on monitor.id = keyword.monitor_id
  where keyword.id = p_keyword_id
    and monitor.user_id = v_user_id
    and monitor.status <> 'archived';

  if v_keyword is null then
    raise exception 'KEYWORD_NOT_FOUND' using errcode = 'P0002';
  end if;

  -- Trimmed, inner spaces collapsed, non-empty, unique (case-insensitive), not the keyword itself.
  select coalesce(array_agg(alias order by first_position), '{}')
  into v_aliases
  from (
    select min(position) as first_position, min(alias) as alias
    from (
      select pg_catalog.regexp_replace(pg_catalog.btrim(item), '\s+', ' ', 'g') as alias, position
      from unnest(coalesce(p_aliases, '{}'::text[])) with ordinality as input(item, position)
    ) trimmed
    where alias <> ''
      and pg_catalog.lower(alias) <> pg_catalog.lower(pg_catalog.btrim(v_keyword))
    group by pg_catalog.lower(alias)
  ) unique_aliases;

  if cardinality(v_aliases) > 5 then
    raise exception 'KEYWORD_ALIASES_TOO_MANY' using errcode = 'P0001';
  end if;
  if exists (select 1 from unnest(v_aliases) alias where pg_catalog.char_length(alias) not between 2 and 100) then
    raise exception 'KEYWORD_ALIAS_LENGTH_INVALID' using errcode = 'P0001';
  end if;

  update public.monitor_keywords keyword
  set aliases = v_aliases
  where keyword.id = p_keyword_id
  returning keyword.* into v_row;

  return v_row;
end;
$$;

create or replace function public.set_keyword_critical(p_keyword_id uuid, p_critical boolean)
returns public.monitor_keywords
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := (select auth.uid());
  v_row public.monitor_keywords;
begin
  if v_user_id is null then
    raise exception 'AUTH_REQUIRED' using errcode = '28000';
  end if;
  if (select public.active_customer_id()) is null then
    raise exception 'ACCOUNT_NOT_ACTIVE' using errcode = '42501';
  end if;

  update public.monitor_keywords keyword
  set is_critical = coalesce(p_critical, false)
  from public.user_monitors monitor
  where keyword.id = p_keyword_id
    and monitor.id = keyword.monitor_id
    and monitor.user_id = v_user_id
    and monitor.status <> 'archived'
  returning keyword.* into v_row;

  if v_row.id is null then
    raise exception 'KEYWORD_NOT_FOUND' using errcode = 'P0002';
  end if;

  return v_row;
end;
$$;

create or replace function public.set_keyword_filters(
  p_keyword_id uuid,
  p_az_only boolean,
  p_exclude_words text[]
)
returns public.monitor_keywords
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := (select auth.uid());
  v_words text[];
  v_row public.monitor_keywords;
begin
  if v_user_id is null then
    raise exception 'AUTH_REQUIRED' using errcode = '28000';
  end if;
  if (select public.active_customer_id()) is null then
    raise exception 'ACCOUNT_NOT_ACTIVE' using errcode = '42501';
  end if;

  -- Trimmed, non-empty, unique (case-insensitive), first 20, at most 60 characters each.
  select coalesce(array_agg(word order by first_position), '{}')
  into v_words
  from (
    select min(position) as first_position, min(word) as word
    from (
      select pg_catalog.btrim(item) as word, position
      from unnest(coalesce(p_exclude_words, '{}'::text[])) with ordinality as input(item, position)
    ) trimmed
    where word <> ''
    group by pg_catalog.lower(word)
  ) unique_words;

  if cardinality(v_words) > 20 then
    raise exception 'EXCLUDE_WORDS_TOO_MANY' using errcode = 'P0001';
  end if;
  if exists (select 1 from unnest(v_words) word where pg_catalog.char_length(word) > 60) then
    raise exception 'EXCLUDE_WORD_TOO_LONG' using errcode = 'P0001';
  end if;

  update public.monitor_keywords keyword
  set az_only = coalesce(p_az_only, true),
      exclude_words = v_words
  from public.user_monitors monitor
  where keyword.id = p_keyword_id
    and monitor.id = keyword.monitor_id
    and monitor.user_id = v_user_id
    and monitor.status <> 'archived'
  returning keyword.* into v_row;

  if v_row.id is null then
    raise exception 'KEYWORD_NOT_FOUND' using errcode = 'P0002';
  end if;

  return v_row;
end;
$$;

create or replace function public.create_telegram_link_token()
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  current_user_id uuid := (select auth.uid());
  new_token text;
begin
  if current_user_id is null then
    raise exception 'AUTH_REQUIRED' using errcode = '42501';
  end if;
  if (select public.active_customer_id()) is null then
    raise exception 'ACCOUNT_NOT_ACTIVE' using errcode = '42501';
  end if;

  -- One live token per user; also drops expired leftovers.
  delete from public.telegram_link_tokens link_token
  where link_token.user_id = current_user_id
    and link_token.used_at is null;

  new_token := encode(extensions.gen_random_bytes(16), 'hex');

  insert into public.telegram_link_tokens (token, user_id)
  values (new_token, current_user_id);

  return new_token;
end;
$$;

-- 2. Forms ---------------------------------------------------------------------------

alter table public.feedback_messages add column if not exists client_key text;
alter table public.demo_requests add column if not exists client_key text;

-- Hash of the visitor's address as reported by the API gateway; null when it is
-- missing, and then the forms keep their shared hourly limit.
create or replace function public.request_client_key()
returns text
language sql
stable
set search_path = ''
as $$
  select md5(nullif(nullif(current_setting('request.headers', true), '')::json ->> 'cf-connecting-ip', ''));
$$;

revoke all on function public.request_client_key() from public, anon, authenticated;

create or replace function public.submit_feedback(
  p_message text,
  p_kind text default 'suggestion',
  p_name text default null,
  p_email text default null,
  p_page text default null,
  p_lang text default 'az',
  p_website text default null
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_client text := public.request_client_key();
  v_client_limit integer := case when v_client is null then 30 else 5 end;
  v_email text := nullif(lower(btrim(coalesce(p_email, ''))), '');
begin
  -- Honeypot: people never see this field, bots fill it. Pretend it worked.
  if nullif(btrim(coalesce(p_website, '')), '') is not null then
    return;
  end if;

  if (v_email is not null and (select count(*) from public.feedback_messages
        where email = v_email and created_at > now() - interval '1 day') >= 5)
     or (select count(*) from public.feedback_messages
         where client_key is not distinct from v_client
           and created_at > now() - interval '1 hour') >= v_client_limit
     or (select count(*) from public.feedback_messages
         where created_at > now() - interval '1 hour') >= 300 then
    raise exception 'too_many_requests' using errcode = 'P0001';
  end if;

  insert into public.feedback_messages (kind, name, email, message, page, lang, client_key)
  values (
    case when p_kind = 'complaint' then 'complaint' else 'suggestion' end,
    nullif(btrim(coalesce(p_name, '')), ''),
    v_email,
    btrim(coalesce(p_message, '')),
    left(nullif(btrim(coalesce(p_page, '')), ''), 200),
    case when p_lang in ('ru', 'en') then p_lang else 'az' end,
    v_client
  );
end;
$$;

create or replace function public.submit_demo_request(
  p_name text,
  p_company text,
  p_email text,
  p_phone text default null,
  p_message text default null,
  p_lang text default 'az',
  p_website text default null
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_client text := public.request_client_key();
  v_client_limit integer := case when v_client is null then 30 else 5 end;
  v_email text := lower(btrim(coalesce(p_email, '')));
begin
  -- Honeypot: people never see this field, bots fill it. Pretend it worked.
  if nullif(btrim(coalesce(p_website, '')), '') is not null then
    return;
  end if;

  if (select count(*) from public.demo_requests
      where email = v_email and created_at > now() - interval '1 day') >= 3
     or (select count(*) from public.demo_requests
         where client_key is not distinct from v_client
           and created_at > now() - interval '1 hour') >= v_client_limit
     or (select count(*) from public.demo_requests
         where created_at > now() - interval '1 hour') >= 300 then
    raise exception 'too_many_requests' using errcode = 'P0001';
  end if;

  insert into public.demo_requests (name, company, email, phone, message, lang, client_key)
  values (
    btrim(coalesce(p_name, '')),
    btrim(coalesce(p_company, '')),
    v_email,
    nullif(btrim(coalesce(p_phone, '')), ''),
    nullif(btrim(coalesce(p_message, '')), ''),
    case when p_lang in ('ru', 'en') then p_lang else 'az' end,
    v_client
  );
end;
$$;

-- 3. Telegram ------------------------------------------------------------------------

-- The bot (service_role) handles /stop; the website unlinks as authenticated.
create or replace function public.remember_last_telegram_chat()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  if tg_op = 'UPDATE' and old.telegram_chat_id is not null and new.telegram_chat_id is null then
    new.last_telegram_chat_id := case when current_user = 'service_role' then old.telegram_chat_id end;
  elsif current_user in ('anon', 'authenticated') then
    new.last_telegram_chat_id := case when tg_op = 'UPDATE' then old.last_telegram_chat_id end;
  end if;
  return new;
end;
$$;

-- Earlier rows do not say how the chat was unlinked; those customers link again
-- from their profile page.
update public.user_profiles
set last_telegram_chat_id = null
where telegram_chat_id is null and last_telegram_chat_id is not null;

-- 4. Grants and storage --------------------------------------------------------------

do $$
declare
  v_table record;
begin
  for v_table in select tablename from pg_catalog.pg_tables where schemaname = 'public' loop
    execute format('revoke truncate, trigger, references on public.%I from anon, authenticated', v_table.tablename);
  end loop;
end;
$$;

alter default privileges in schema public
  revoke truncate, trigger, references on tables from anon, authenticated;

revoke insert, update, delete on public.public_site_sections, public.public_site_settings from anon;

-- Files stay readable by their public URL; the policy only covers listing.
drop policy if exists "Public can read public site assets" on storage.objects;
drop policy if exists "Admins can read public site assets" on storage.objects;
create policy "Admins can read public site assets" on storage.objects
  for select to authenticated
  using (bucket_id = 'public-site-assets' and (select public.is_admin_user()));
