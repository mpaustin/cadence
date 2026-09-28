create table public.power_estimation_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  rider_weight_kg numeric(6,2) not null check (rider_weight_kg between 20 and 300),
  bike_weight_kg numeric(5,2) not null check (bike_weight_kg between 3 and 80),
  updated_at timestamptz not null default now()
);

alter table public.power_estimation_profiles enable row level security;

create policy "Users read their power profile" on public.power_estimation_profiles
  for select to authenticated using (user_id = (select auth.uid()));

create policy "Users add their power profile" on public.power_estimation_profiles
  for insert to authenticated with check (user_id = (select auth.uid()));

create policy "Users update their power profile" on public.power_estimation_profiles
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

revoke all on public.power_estimation_profiles from anon, authenticated;
grant select, insert, update on public.power_estimation_profiles to authenticated;
