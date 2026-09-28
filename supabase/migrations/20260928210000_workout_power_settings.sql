create table public.workout_power_settings (
  workout_id uuid primary key,
  user_id uuid not null,
  rider_weight_kg numeric(6,2) not null check (rider_weight_kg between 20 and 300),
  bike_weight_kg numeric(5,2) not null check (bike_weight_kg between 3 and 80),
  updated_at timestamptz not null default now(),
  foreign key (workout_id, user_id) references public.workouts (id, user_id) on delete cascade
);

alter table public.workout_power_settings enable row level security;

create policy "Users read their workout power settings"
  on public.workout_power_settings for select to authenticated
  using (user_id = (select auth.uid()));

create policy "Users add their workout power settings"
  on public.workout_power_settings for insert to authenticated
  with check (user_id = (select auth.uid()));

create policy "Users update their workout power settings"
  on public.workout_power_settings for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

revoke all on public.workout_power_settings from anon, authenticated;
grant select, insert, update on public.workout_power_settings to authenticated;

create function public.snapshot_power_settings_on_workout()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.workout_power_settings
    (workout_id, user_id, rider_weight_kg, bike_weight_kg)
  select new.id, new.user_id, profile.rider_weight_kg, profile.bike_weight_kg
  from public.power_estimation_profiles as profile
  where profile.user_id = new.user_id
  on conflict (workout_id) do nothing;
  return new;
end;
$$;

create trigger snapshot_power_settings_for_new_workout
  after insert on public.workouts
  for each row execute function public.snapshot_power_settings_on_workout();

create function public.snapshot_power_settings_on_first_profile()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.workout_power_settings
    (workout_id, user_id, rider_weight_kg, bike_weight_kg)
  select workout.id, new.user_id, new.rider_weight_kg, new.bike_weight_kg
  from public.workouts as workout
  where workout.user_id = new.user_id
  on conflict (workout_id) do nothing;
  return new;
end;
$$;

create trigger snapshot_power_settings_for_first_profile
  after insert on public.power_estimation_profiles
  for each row execute function public.snapshot_power_settings_on_first_profile();

insert into public.workout_power_settings
  (workout_id, user_id, rider_weight_kg, bike_weight_kg)
select workout.id, workout.user_id, profile.rider_weight_kg, profile.bike_weight_kg
from public.workouts as workout
join public.power_estimation_profiles as profile on profile.user_id = workout.user_id
on conflict (workout_id) do nothing;

create function public.save_workout_power_settings(
  p_workout_id uuid,
  p_rider_weight_kg numeric,
  p_bike_weight_kg numeric,
  p_use_for_future boolean default false
)
returns public.workout_power_settings
language plpgsql security invoker set search_path = '' as $$
declare
  saved public.workout_power_settings%rowtype;
begin
  insert into public.workout_power_settings
    (workout_id, user_id, rider_weight_kg, bike_weight_kg)
  select workout.id, workout.user_id, p_rider_weight_kg, p_bike_weight_kg
  from public.workouts as workout
  where workout.id = p_workout_id and workout.user_id = auth.uid()
  on conflict (workout_id) do update set
    rider_weight_kg = excluded.rider_weight_kg,
    bike_weight_kg = excluded.bike_weight_kg,
    updated_at = now()
  returning * into saved;

  if saved.workout_id is null then
    raise exception 'Workout not found';
  end if;

  if p_use_for_future then
    insert into public.power_estimation_profiles
      (user_id, rider_weight_kg, bike_weight_kg)
    values (auth.uid(), p_rider_weight_kg, p_bike_weight_kg)
    on conflict (user_id) do update set
      rider_weight_kg = excluded.rider_weight_kg,
      bike_weight_kg = excluded.bike_weight_kg,
      updated_at = now();
  end if;

  return saved;
end;
$$;

revoke all on function public.save_workout_power_settings(uuid, numeric, numeric, boolean)
  from public, anon, authenticated;
grant execute on function public.save_workout_power_settings(uuid, numeric, numeric, boolean)
  to authenticated;
