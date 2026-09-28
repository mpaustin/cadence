create table public.garmin_accounts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references auth.users(id) on delete cascade,
  garmin_login text not null unique,
  connected_at timestamptz not null default now(),
  last_synced_at timestamptz
);

create table public.workouts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  garmin_account_id uuid not null references public.garmin_accounts(id) on delete cascade,
  garmin_activity_id text not null,
  started_at timestamptz not null,
  name text not null,
  activity_type text not null,
  distance_m double precision,
  moving_time_s integer,
  elapsed_time_s integer,
  elevation_gain_m double precision,
  avg_heart_rate_bpm integer,
  avg_power_w integer,
  imported_at timestamptz not null default now(),
  unique (garmin_account_id, garmin_activity_id),
  check (distance_m is null or distance_m >= 0),
  check (moving_time_s is null or moving_time_s >= 0),
  check (elapsed_time_s is null or elapsed_time_s >= 0),
  check (elevation_gain_m is null or elevation_gain_m >= 0)
);

create index workouts_user_started_idx on public.workouts (user_id, started_at desc);

alter table public.garmin_accounts enable row level security;
alter table public.workouts enable row level security;

create policy "Users read their Garmin account" on public.garmin_accounts
  for select to authenticated using (user_id = (select auth.uid()));

create policy "Users read their workouts" on public.workouts
  for select to authenticated using (user_id = (select auth.uid()));

revoke all on public.garmin_accounts, public.workouts from anon, authenticated;
grant select on public.garmin_accounts, public.workouts to authenticated;
