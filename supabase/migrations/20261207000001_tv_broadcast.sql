-- TV broadcast monitoring (apps/worker/broadcast, Railway service WORKER=broadcast).
--
-- The worker records each active channel's live HLS stream (audio only) in
-- its active hours, cuts it into short segments, sends them to Soniox
-- speech-to-text and matches the transcript against every customer's active
-- keywords, like a news site. A segment that matches becomes one
-- monitored_items row whose link opens /monitor/efir/<segment id> on the site, so
-- customers get the text and the time, never the recording.
--
-- broadcast_settings.enabled is the master switch (off by default); the
-- monthly budget stops recording when the month's estimated STT cost reaches it.
-- Idempotent.

create table if not exists public.broadcast_settings (
  id integer primary key default 1 check (id = 1),
  enabled boolean not null default false,
  monthly_budget_usd numeric(10, 2) not null default 20 check (monthly_budget_usd >= 0),
  -- Soniox async: about $0.10 per audio hour (soniox.com pricing, Dec 2026).
  usd_per_hour numeric(10, 4) not null default 0.10 check (usd_per_hour >= 0),
  segment_seconds integer not null default 180 check (segment_seconds between 60 and 600),
  updated_at timestamptz not null default now()
);

insert into public.broadcast_settings (id) values (1) on conflict (id) do nothing;

create table if not exists public.broadcast_channels (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(name) between 1 and 80),
  stream_url text not null check (stream_url ~ '^https?://' and length(stream_url) <= 500),
  -- Some streams answer only with the player page as Referer.
  referer text check (referer is null or (referer ~ '^https?://' and length(referer) <= 300)),
  -- Baku time windows, "09:00-10:00, 19:00-22:00"; empty = around the clock.
  active_hours text not null default '' check (
    active_hours ~ '^\s*(([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-4]):[0-5]\d\s*(,\s*|$))*$'
  ),
  active boolean not null default true,
  last_segment_at timestamptz,
  last_error text,
  last_error_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (stream_url)
);

create table if not exists public.broadcast_segments (
  id uuid primary key default gen_random_uuid(),
  channel_id uuid not null references public.broadcast_channels (id) on delete cascade,
  started_at timestamptz not null,
  duration_seconds integer not null,
  transcript text not null default '',
  -- The monitored_items row when a keyword matched.
  item_id uuid references public.monitored_items (id) on delete set null,
  created_at timestamptz not null default now()
);

create index if not exists broadcast_segments_channel_started_idx
  on public.broadcast_segments (channel_id, started_at desc);
create index if not exists broadcast_segments_item_idx
  on public.broadcast_segments (item_id) where item_id is not null;
create index if not exists broadcast_segments_started_idx
  on public.broadcast_segments (started_at);

create or replace function public.broadcast_stamp_update()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists broadcast_settings_stamp_update_trigger on public.broadcast_settings;
create trigger broadcast_settings_stamp_update_trigger
  before update on public.broadcast_settings
  for each row execute function public.broadcast_stamp_update();

drop trigger if exists broadcast_channels_stamp_update_trigger on public.broadcast_channels;
create trigger broadcast_channels_stamp_update_trigger
  before update on public.broadcast_channels
  for each row execute function public.broadcast_stamp_update();

-- Admins manage everything; customers read a segment only through
-- my_broadcast_segment (below). The worker uses the service role.
alter table public.broadcast_settings enable row level security;
alter table public.broadcast_channels enable row level security;
alter table public.broadcast_segments enable row level security;
revoke all on public.broadcast_settings, public.broadcast_channels, public.broadcast_segments from anon;
grant select, update on public.broadcast_settings to authenticated;
grant select, insert, update, delete on public.broadcast_channels to authenticated;
grant select on public.broadcast_segments to authenticated;

drop policy if exists broadcast_settings_admin on public.broadcast_settings;
create policy broadcast_settings_admin
  on public.broadcast_settings for all to authenticated
  using (public.is_admin_user())
  with check (public.is_admin_user());

drop policy if exists broadcast_channels_admin on public.broadcast_channels;
create policy broadcast_channels_admin
  on public.broadcast_channels for all to authenticated
  using (public.is_admin_user())
  with check (public.is_admin_user());

drop policy if exists broadcast_segments_admin_read on public.broadcast_segments;
create policy broadcast_segments_admin_read
  on public.broadcast_segments for select to authenticated
  using (public.is_admin_user());

-- TV items link to the site's own /monitor/efir/<segment id> page; the results page
-- and dashboard read the network from the link's host, so the site's hosts
-- mean "tv". No other monitored item links to the site itself.
create or replace function public.url_social_network(p_host text)
returns text
language sql
immutable
parallel safe
as $$
  select case
    when p_host in ('facebook.com', 'fb.com', 'fb.watch')
      or p_host like '%.facebook.com' or p_host like '%.fb.com' or p_host like '%.fb.watch'
      then 'facebook'
    when p_host = 'instagram.com' or p_host like '%.instagram.com' then 'instagram'
    when p_host in ('youtube.com', 'youtu.be')
      or p_host like '%.youtube.com' or p_host like '%.youtu.be'
      then 'youtube'
    when p_host in ('x.com', 'twitter.com') or p_host like '%.x.com' or p_host like '%.twitter.com'
      then 'x'
    when p_host = 'linkedin.com' or p_host like '%.linkedin.com' then 'linkedin'
    when p_host in ('t.me', 'telegram.me') then 'telegram'
    when p_host in ('vizual.az', 'vizual-web.vercel.app') then 'tv'
  end
$$;

-- One segment for its customer: only when one of the caller's keywords
-- matched it (or the caller is an admin).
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
        and monitor.user_id = (select auth.uid())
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
          and monitor.user_id = (select auth.uid())
      )
    );
$$;

revoke all on function public.my_broadcast_segment(uuid) from public, anon;
grant execute on function public.my_broadcast_segment(uuid) to authenticated;

-- Results page: "tv" is its own source category, apart from social networks.
create or replace function public.my_results_page(
  p_days integer default 31,
  p_category text default null,
  p_sites text[] default null,
  p_network text default null,
  p_keyword text default null,
  p_language text default null,
  p_search text default null,
  p_date date default null,
  p_limit integer default 12,
  p_offset integer default 0,
  p_sort text default 'new'
)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  with filtered as (
    select *
    from public.my_result_matches(p_days) m
    where (p_keyword is null or m.matched_keyword = p_keyword)
      and (
        p_category is null
        or (p_category = 'social' and m.network is not null and m.network <> 'tv'
            and (p_network is null or m.network = p_network))
        or (p_category = 'tv' and m.network = 'tv')
        or (p_category = 'web' and m.network is null
            and (coalesce(cardinality(p_sites), 0) = 0 or m.host = any (p_sites)))
      )
      and (p_date is null
        or (coalesce(m.detected_at, m.match_created_at) at time zone 'Asia/Baku')::date = p_date)
      and (coalesce(p_search, '') = ''
        or strpos(public.az_lower(m.title), public.az_lower(p_search)) > 0
        or strpos(public.az_lower(m.url), public.az_lower(p_search)) > 0
        or strpos(public.az_lower(m.matched_keyword), public.az_lower(p_search)) > 0)
      and (p_language is null or public.news_language(m.title, m.url) = p_language)
  ),
  items as (
    select
      (array_agg(m.match_id order by m.match_created_at desc))[1] as id,
      m.item_id,
      string_agg(distinct m.matched_keyword, ', ') as matched_keyword,
      max(m.match_created_at) as created_at,
      max(m.title) as title,
      max(m.url) as url,
      max(m.published_at) as published_at,
      max(m.detected_at) as detected_at,
      max(m.network) as network,
      max(m.author) as author,
      max(m.like_count) as like_count,
      max(m.comment_count) as comment_count,
      max(m.share_count) as share_count,
      max(m.view_count) as view_count,
      max(m.engagement) as engagement
    from filtered m
    group by m.item_id
  ),
  page as (
    select *
    from items
    order by
      case when p_sort = 'engagement' then coalesce(engagement, 0) end desc nulls last,
      created_at desc,
      item_id
    limit least(greatest(coalesce(p_limit, 12), 1), 5000)
    offset greatest(coalesce(p_offset, 0), 0)
  )
  select jsonb_build_object(
    'total', (select count(*) from items),
    'media', (select count(distinct host) from filtered where host <> '-'),
    'keywords', (select count(distinct matched_keyword) from filtered),
    'rows', coalesce(
      (select jsonb_agg(to_jsonb(page) order by
        case when p_sort = 'engagement' then coalesce(page.engagement, 0) end desc nulls last,
        page.created_at desc, page.item_id) from page),
      '[]'::jsonb
    )
  );
$$;

-- TV items hang off one sources row, like the social networks. The rss
-- worker skips it (status 'social' = not crawled).
insert into public.sources (name, base_url, source_type, status, monitor_method, notes)
values ('TV efiri', 'tv://broadcast', 'tv', 'social', 'social', 'TV broadcast transcripts (apps/worker/broadcast). Not crawled by the rss worker.')
on conflict (base_url) do update
  set source_type = excluded.source_type,
      status = excluded.status,
      monitor_method = excluded.monitor_method;

-- Channels whose streams are public and not geo-blocked outside Azerbaijan
-- (Railway runs in the EU/US). Off until the admin turns broadcast on.
-- Default hours: morning, midday and evening news.
insert into public.broadcast_channels (name, stream_url, referer, active_hours)
values
  ('AzTV', 'https://az.tvstream.az/hls/stream9/index.m3u8', 'https://tvstream.az/', '09:00-10:00, 14:00-15:00, 19:00-22:00'),
  ('ARB 24', 'https://az.tvstream.az/hls/stream5/stream.m3u8', 'https://tvstream.az/', '09:00-10:00, 14:00-15:00, 19:00-22:00'),
  ('Xəzər TV', 'https://xezer.tvstream.az/hls/stream/index.m3u8', null, '09:00-10:00, 14:00-15:00, 19:00-22:00'),
  ('Space TV', 'https://az.tvstream.az/hls/stream8/stream.m3u8', 'https://tvstream.az/', '09:00-10:00, 14:00-15:00, 19:00-22:00')
on conflict (stream_url) do nothing;
