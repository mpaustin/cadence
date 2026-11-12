-- Keep user-edited titles when Garmin/Strava reimport their source names.
alter table public.workouts add column custom_name text
  check (custom_name is null or
    (char_length(custom_name) between 1 and 200 and custom_name = btrim(custom_name)));

create function public.preserve_custom_workout_name()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.custom_name is not null then
    new.name := new.custom_name;
  end if;
  return new;
end;
$$;

create trigger preserve_custom_workout_name
  before insert or update of name, custom_name on public.workouts
  for each row execute function public.preserve_custom_workout_name();

-- Existing RLS restricts writes to the signed-in user's own workouts.
grant update (custom_name) on public.workouts to authenticated;
revoke all on function public.preserve_custom_workout_name() from public, anon, authenticated;
notify pgrst, 'reload schema';
