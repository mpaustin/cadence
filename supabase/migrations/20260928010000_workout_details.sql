alter table public.workouts
  add column calories integer check (calories is null or calories >= 0),
  add column max_heart_rate_bpm integer,
  add column avg_cadence_rpm double precision,
  add column avg_speed_mps double precision check (avg_speed_mps is null or avg_speed_mps >= 0);

alter table public.workouts
  add constraint workouts_id_user_unique unique (id, user_id);

create table public.workout_streams (
  workout_id uuid primary key,
  user_id uuid not null,
  samples jsonb not null default '[]'::jsonb,
  imported_at timestamptz not null default now(),
  foreign key (workout_id, user_id) references public.workouts (id, user_id) on delete cascade,
  check (jsonb_typeof(samples) = 'array')
);

alter table public.workout_streams enable row level security;

create policy "Users read their workout streams" on public.workout_streams
  for select to authenticated using (user_id = (select auth.uid()));

revoke all on public.workout_streams from anon, authenticated;
grant select on public.workout_streams to authenticated;
