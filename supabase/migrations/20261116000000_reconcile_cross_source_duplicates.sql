-- Archive explicitly reconciled copies; this migration performs no cleanup
-- and installs no automatic deletion or reconciliation trigger.
create table public.workout_deduplications (
  removed_id uuid primary key,
  canonical_id uuid not null,
  user_id uuid not null references auth.users(id) on delete cascade,
  removed_workout jsonb not null,
  removed_settings jsonb,
  removed_zones jsonb,
  removed_stream jsonb,
  reconciled_at timestamptz not null default now()
);
alter table public.workout_deduplications enable row level security;
create policy "Users read their deduplication history" on public.workout_deduplications
  for select to authenticated using (user_id = (select auth.uid()));
revoke all on public.workout_deduplications from anon, authenticated;
grant select on public.workout_deduplications to authenticated;

-- A stream-less Garmin refresh must not erase measured Strava summaries on
-- a linked canonical workout (the existing stream remains authoritative).
create function public.preserve_linked_workout_metrics()
returns trigger language plpgsql set search_path = '' as $$
begin
  if old.garmin_activity_id is not null and old.strava_activity_id is not null then
    new.avg_power_w:=coalesce(new.avg_power_w,old.avg_power_w);
    new.avg_cadence_rpm:=coalesce(new.avg_cadence_rpm,old.avg_cadence_rpm);
    new.avg_speed_mps:=coalesce(new.avg_speed_mps,old.avg_speed_mps);
    new.avg_heart_rate_bpm:=coalesce(new.avg_heart_rate_bpm,old.avg_heart_rate_bpm);
    new.max_heart_rate_bpm:=coalesce(new.max_heart_rate_bpm,old.max_heart_rate_bpm);
    new.calories:=coalesce(new.calories,old.calories);
  end if;
  return new;
end;
$$;
create trigger preserve_linked_workout_metrics before update on public.workouts
  for each row execute function public.preserve_linked_workout_metrics();
revoke all on function public.preserve_linked_workout_metrics() from public,anon,authenticated;
notify pgrst,'reload schema';
