create table public.strava_accounts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references auth.users(id) on delete cascade,
  athlete_id bigint not null unique,
  athlete_name text,
  access_token text not null,
  refresh_token text not null,
  expires_at timestamptz not null,
  connected_at timestamptz not null default now(),
  last_synced_at timestamptz
);

alter table public.workouts
  alter column garmin_account_id drop not null,
  alter column garmin_activity_id drop not null,
  add column strava_account_id uuid references public.strava_accounts(id),
  add column strava_activity_id text,
  add column source text not null default 'garmin';

alter table public.workouts
  add constraint workouts_source_check check (source in ('garmin', 'strava')),
  add constraint workouts_source_identity_check check (
    (garmin_account_id is not null and garmin_activity_id is not null)
    or (strava_account_id is not null and strava_activity_id is not null)
  );

alter table public.workouts
  add constraint workouts_strava_activity_unique
  unique (strava_account_id, strava_activity_id);

alter table public.strava_accounts enable row level security;

create policy "Users read their Strava account" on public.strava_accounts
  for select to authenticated using (user_id = (select auth.uid()));
create policy "Users connect their Strava account" on public.strava_accounts
  for insert to authenticated with check (user_id = (select auth.uid()));
create policy "Users update their Strava account" on public.strava_accounts
  for update to authenticated using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));
create policy "Users disconnect their Strava account" on public.strava_accounts
  for delete to authenticated using (user_id = (select auth.uid()));

create policy "Users add their workouts" on public.workouts
  for insert to authenticated with check (user_id = (select auth.uid()));
create policy "Users update their workouts" on public.workouts
  for update to authenticated using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

create policy "Users add their workout streams" on public.workout_streams
  for insert to authenticated with check (user_id = (select auth.uid()));
create policy "Users update their workout streams" on public.workout_streams
  for update to authenticated using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

create policy "Users add their workout heart-rate zones"
  on public.workout_heart_rate_zones for insert to authenticated
  with check (user_id = (select auth.uid()));

revoke all on public.strava_accounts from anon, authenticated;
grant select, insert, update, delete on public.strava_accounts to authenticated;
grant insert, update on public.workouts, public.workout_streams to authenticated;
grant insert on public.workout_heart_rate_zones to authenticated;
