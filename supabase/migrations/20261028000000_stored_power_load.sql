-- Exact double-precision port of frontend/src/roadPowerEstimate.ts.
-- Version marks calculated NULL results as complete. All input mutations refresh
-- in the same transaction, including writes from older Garmin/Strava workers.
alter table public.workouts
  add column power_load double precision,
  add column power_load_estimated boolean,
  add column avg_estimated_power_w integer,
  add column power_calculation_version integer;

create function public.calculate_stored_power(
  samples jsonb, ftp double precision, rider double precision, bike double precision,
  summary_power double precision default null
) returns jsonb language plpgsql immutable set search_path = '' as $$
declare
  n integer := jsonb_array_length(samples);
  ts double precision[] := '{}'; powers double precision[] := '{}';
  speeds double precision[] := '{}'; raw double precision[] := '{}';
  estimates double precision[] := '{}'; intervals double precision[] := '{}';
  input_speeds double precision[] := '{}'; grades double precision[] := '{}';
  input_power_present boolean[] := '{}';
  s jsonb; v double precision; total double precision; cnt integer;
  i integer; j integer; b integer; a integer; start_i integer := 1;
  measured boolean := false; estimated boolean := false;
  mass double precision := rider + bike;
  speed double precision; grade double precision; elapsed double precision;
  acceleration double precision; slope double precision; watts double precision;
  typical double precision; seconds double precision;
  window_total double precision := 0; window_count integer := 0;
  score double precision := 0; scored_seconds double precision := 0;
  load double precision; average_w integer;
begin
  -- Expand JSON once. Repeated indexing detoasts/scans the entire stream and
  -- makes long workouts quadratic; subsequent loops use native float arrays.
  i := 0;
  for s in select value from jsonb_array_elements(samples) loop
    i := i+1;
    ts[i] := (s->>'t')::double precision;
    input_power_present[i] := s ? 'power' and s->'power' <> 'null'::jsonb;
    powers[i] := case when jsonb_typeof(s->'power')='number' then (s->>'power')::double precision end;
    if powers[i] is not null then measured := true; end if;
    estimates[i] := case when jsonb_typeof(s->'estimated_power_w')='number' then (s->>'estimated_power_w')::double precision end;
    input_speeds[i] := case when jsonb_typeof(s->'speed_mps')='number' then (s->>'speed_mps')::double precision end;
    grades[i] := case when jsonb_typeof(s->'grade_pct')='number' then (s->>'grade_pct')::double precision end;
  end loop;
  if not measured and mass is not null and rider > 0 and bike > 0 then
    for i in 1..n loop
      total := 0; cnt := 0;
      for j in greatest(1,i-2)..least(n,i+2) loop
        v := input_speeds[j];
        if abs(ts[j]-ts[i]) <= 3 and v >= 0 then
          total := total + v; cnt := cnt + 1;
        end if;
      end loop;
      speeds[i] := case when cnt > 0 then total/cnt else null end;
    end loop;
    for i in 1..n loop
      speed := speeds[i];
      grade := grades[i];
      raw[i] := estimates[i];
      if speed < 0.5 then raw[i] := 0;
      elsif speed is not null and grade is not null and abs(grade) <= 30 then
        b := i; a := i;
        while b > 1 and ts[i]-ts[b] < 5 loop b := b-1; end loop;
        while a < n and ts[a]-ts[i] < 5 loop a := a+1; end loop;
        elapsed := ts[a]-ts[b];
        acceleration := 0;
        if elapsed >= 4 and elapsed <= 30 and speeds[b] is not null and speeds[a] is not null then
          acceleration := greatest(-0.75::double precision,least(0.75::double precision,(speeds[a]-speeds[b])/elapsed));
        end if;
        slope := atan(grade/100);
        watts := greatest(0::double precision, speed *
          (mass*9.80665*sin(slope) + mass*9.80665*0.005*cos(slope)
           + 0.5::double precision*1.2*0.32*speed*speed + mass*acceleration) / 0.975);
        -- JS Math.round rounds ties toward positive infinity.
        raw[i] := floor(watts+0.5);
      end if;
    end loop;
    for i in 1..n loop
      estimates[i] := raw[i];
      if raw[i] is null or coalesce(speeds[i],0) < 0.5 then continue; end if;
      total := 0; cnt := 0;
      for j in greatest(1,i-5)..least(n,i+5) loop
        if raw[j] is not null and abs(ts[j]-ts[i]) <= 6 then
          total := total+raw[j]; cnt := cnt+1;
        end if;
      end loop;
      estimates[i] := floor(total/cnt+0.5);
    end loop;
  end if;
  total := 0; cnt := 0;
  for i in 1..n loop
    if estimates[i] is not null then
      total := total+estimates[i]; cnt := cnt+1;
      if not measured then estimated := true; end if;
    end if;
    if not input_power_present[i] then powers[i] := estimates[i]; end if;
    if powers[i] < 0 then powers[i] := null; end if;
    if i > 1 then
      seconds := ts[i]-ts[i-1];
      if seconds > 0 and seconds <= 30 then intervals := array_append(intervals,seconds); end if;
    end if;
  end loop;
  if summary_power is null and rider is not null and bike is not null and cnt > 0 then
    average_w := floor(total/cnt+0.5)::integer;
  end if;
  if ftp > 0 and n >= 2 and cardinality(intervals) > 0 then
    select array_agg(x order by x) into intervals from unnest(intervals) as x;
    typical := intervals[cardinality(intervals)/2+1];
    for i in 1..n loop
      if powers[i] is not null then
        window_total := window_total+powers[i]; window_count := window_count+1;
      end if;
      while start_i < i and ts[i]-ts[start_i] > 30 loop
        if powers[start_i] is not null then
          window_total := window_total-powers[start_i]; window_count := window_count-1;
        end if;
        start_i := start_i+1;
      end loop;
      seconds := case when i < n then ts[i+1]-ts[i] else typical end;
      if window_count = 0 or seconds is null or seconds <= 0 or seconds > 30 then continue; end if;
      v := (window_total/window_count)/ftp;
      score := score+v*v*(seconds/3600)*100;
      scored_seconds := scored_seconds+seconds;
    end loop;
    if scored_seconds > 0 then load := floor(score*10+0.5)/10; end if;
  end if;
  return jsonb_build_object('power_load',load,'power_load_estimated',estimated,
    'avg_estimated_power_w',average_w,'power_calculation_version',1);
end;
$$;

create function public.refresh_workout_power(p_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
declare w public.workouts%rowtype; p public.workout_power_settings%rowtype;
  samples jsonb; ftp double precision; result jsonb;
begin
  select * into w from public.workouts where id=p_id for update;
  if not found then return; end if;
  select * into p from public.workout_power_settings where workout_id=p_id;
  select s.samples into samples from public.workout_streams s where s.workout_id=p_id;
  select f.ftp_watts into ftp from public.ftp_records f where f.user_id=w.user_id
    and f.effective_date <= (w.started_at at time zone 'America/Chicago')::date
    order by f.effective_date desc limit 1;
  result := public.calculate_stored_power(coalesce(samples,'[]'),ftp,p.rider_weight_kg,p.bike_weight_kg,w.avg_power_w);
  update public.workouts set power_load=(result->>'power_load')::double precision,
    power_load_estimated=(result->>'power_load_estimated')::boolean,
    avg_estimated_power_w=(result->>'avg_estimated_power_w')::integer,
    power_calculation_version=1 where id=p_id;
end;
$$;

create function public.refresh_workout_power_trigger()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if tg_table_name = 'workouts' then
    perform public.refresh_workout_power(new.id);
  else
    if tg_op = 'DELETE' then
      perform public.refresh_workout_power(old.workout_id);
    else
      if tg_op = 'UPDATE' and old.workout_id <> new.workout_id then
        perform public.refresh_workout_power(old.workout_id);
      end if;
      perform public.refresh_workout_power(new.workout_id);
    end if;
  end if;
  return null;
end;
$$;

create function public.refresh_ftp_power_trigger()
returns trigger language plpgsql security definer set search_path = '' as $$
declare w record;
begin
  for w in select id from public.workouts
    where (tg_op <> 'INSERT' and user_id=old.user_id)
       or (tg_op <> 'DELETE' and user_id=new.user_id)
    order by id
  loop perform public.refresh_workout_power(w.id); end loop;
  return null;
end;
$$;

create trigger zz_refresh_new_workout_power after insert on public.workouts
  for each row execute function public.refresh_workout_power_trigger();
create trigger refresh_changed_workout_power after update of started_at, user_id, avg_power_w on public.workouts
  for each row execute function public.refresh_workout_power_trigger();
create trigger refresh_stream_power after insert or update or delete on public.workout_streams
  for each row execute function public.refresh_workout_power_trigger();
create trigger refresh_settings_power after insert or update or delete on public.workout_power_settings
  for each row execute function public.refresh_workout_power_trigger();
create trigger refresh_ftp_power after insert or update or delete on public.ftp_records
  for each row execute function public.refresh_ftp_power_trigger();

-- Internal functions must never expose other users' data through RPC.
revoke all on function public.calculate_stored_power(jsonb,double precision,double precision,double precision,double precision) from public, anon, authenticated;
revoke all on function public.refresh_workout_power(uuid) from public, anon, authenticated;
revoke all on function public.refresh_workout_power_trigger() from public, anon, authenticated;
revoke all on function public.refresh_ftp_power_trigger() from public, anon, authenticated;
grant execute on function public.refresh_workout_power(uuid) to service_role;

-- Strava needs user-scoped writes to original columns, not to derived values.
revoke insert, update on public.workouts from authenticated;
do $$
declare columns text;
begin
  select string_agg(quote_ident(column_name),',' order by ordinal_position)
    into columns from information_schema.columns
    where table_schema='public' and table_name='workouts'
      and column_name not in ('power_load','power_load_estimated','avg_estimated_power_w','power_calculation_version');
  execute format('grant insert (%s), update (%s) on public.workouts to authenticated',columns,columns);
end;
$$;

notify pgrst, 'reload schema';
