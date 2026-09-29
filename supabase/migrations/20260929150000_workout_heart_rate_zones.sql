create table public.workout_heart_rate_zones (
  workout_id uuid primary key,
  user_id uuid not null,
  training_method text not null,
  sport text not null,
  max_heart_rate_bpm integer,
  resting_heart_rate_bpm integer,
  lactate_threshold_heart_rate_bpm integer,
  zones jsonb not null,
  captured_at timestamptz not null default now(),
  foreign key (workout_id, user_id) references public.workouts (id, user_id) on delete cascade,
  check (jsonb_typeof(zones) = 'array'),
  check (max_heart_rate_bpm is null or max_heart_rate_bpm > 0),
  check (resting_heart_rate_bpm is null or resting_heart_rate_bpm > 0),
  check (lactate_threshold_heart_rate_bpm is null or lactate_threshold_heart_rate_bpm > 0)
);

alter table public.workout_heart_rate_zones enable row level security;

create policy "Users read their workout heart rate zones"
  on public.workout_heart_rate_zones
  for select to authenticated
  using (user_id = (select auth.uid()));

revoke all on public.workout_heart_rate_zones from anon, authenticated;
grant select on public.workout_heart_rate_zones to authenticated;
