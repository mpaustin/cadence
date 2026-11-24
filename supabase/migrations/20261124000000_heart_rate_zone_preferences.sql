-- Personal zone boundaries apply to new snapshots from both Garmin and Strava.
create table public.heart_rate_zone_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  zone_2_min_bpm integer not null check (zone_2_min_bpm between 2 and 250)
);
alter table public.heart_rate_zone_preferences enable row level security;
create policy "Users read their heart rate zone preferences"
  on public.heart_rate_zone_preferences for select to authenticated
  using (user_id = (select auth.uid()));
grant select on public.heart_rate_zone_preferences to authenticated;

insert into public.heart_rate_zone_preferences (user_id, zone_2_min_bpm)
values ('c6ee972b-4504-4c71-b73a-00b565d63403', 116);

create function public.apply_heart_rate_zone_preferences()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  floor_bpm integer;
  samples jsonb;
begin
  select zone_2_min_bpm into floor_bpm
  from public.heart_rate_zone_preferences where user_id = new.user_id;
  if floor_bpm is null then return new; end if;
  -- Do not modify configurations whose neighboring bounds cannot contain this floor.
  if not exists (select 1 from jsonb_array_elements(new.zones) z
                 where (z->>'zone')::integer = 1 and (z->>'min_bpm')::integer < floor_bpm)
     or not exists (select 1 from jsonb_array_elements(new.zones) z
                    where (z->>'zone')::integer = 2 and (z->>'max_bpm')::integer >= floor_bpm)
  then return new; end if;
  select s.samples into samples from public.workout_streams s
  where s.workout_id = new.workout_id and s.user_id = new.user_id;
  select jsonb_agg(
    case (z->>'zone')::integer
      when 1 then jsonb_set(z, '{max_bpm}', to_jsonb(floor_bpm - 1))
      when 2 then jsonb_set(z, '{min_bpm}', to_jsonb(floor_bpm))
      else z end order by ord)
  into new.zones from jsonb_array_elements(new.zones) with ordinality a(z, ord);
  -- Source totals used the old bounds: recompute them, or leave them unknown
  -- until HR samples arrive and the normal recovery path can calculate them.
  with points as (
    select (p->>'hr')::numeric hr, (p->>'t')::numeric t,
           lead((p->>'t')::numeric) over (order by (p->>'t')::numeric) next_t
    from jsonb_array_elements(coalesce(samples, '[]'::jsonb)) p
  ), totals as (
    select z, ord, (select sum(greatest(0, least(30, next_t - t)))
      from points where hr >= (z->>'min_bpm')::numeric
      and ((z->>'max_bpm') is null or hr <= (z->>'max_bpm')::numeric)
      and next_t is not null) total
    from jsonb_array_elements(new.zones) with ordinality a(z, ord)
  ) select jsonb_agg(jsonb_set(z, '{time_s}',
      case when exists (select 1 from points where hr is not null)
      then to_jsonb(coalesce(total, 0)) else 'null'::jsonb end) order by ord)
    into new.zones from totals;
  return new;
end;
$$;
revoke all on function public.apply_heart_rate_zone_preferences() from public;
create trigger apply_heart_rate_zone_preferences
before insert on public.workout_heart_rate_zones
for each row execute function public.apply_heart_rate_zone_preferences();
