-- Protect complementary HR against replacement upserts, including older workers.
-- Sample timestamps are relative to the canonical workout. Keep the incoming
-- grid and every supplied metric; recover only missing/invalid HR at the same t.
create function public.preserve_stream_heart_rate()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  prior_hr jsonb;
  sample jsonb;
  recovered jsonb;
  merged jsonb := '[]'::jsonb;
  time_key text;
begin
  if new.workout_id <> old.workout_id or new.user_id <> old.user_id then
    return new;
  end if;

  select jsonb_object_agg(trim_scale((value->>'t')::numeric)::text, value->'hr')
  into prior_hr
  from jsonb_array_elements(old.samples)
  where jsonb_typeof(value->'t') = 'number'
    and jsonb_typeof(value->'hr') = 'number'
    and (value->>'hr')::numeric > 0;

  if prior_hr is null then
    return new;
  end if;
  -- A failed stream fetch must not erase the recording.
  if jsonb_array_length(new.samples) = 0 then
    new.samples := old.samples;
    return new;
  end if;

  for sample in select value from jsonb_array_elements(new.samples) loop
    if jsonb_typeof(sample->'t') = 'number' then
      time_key := trim_scale((sample->>'t')::numeric)::text;
      -- Normalize integral timestamps (0 and 0.0 identify the same instant).
      recovered := prior_hr->time_key;
      if recovered is not null and (
        case when jsonb_typeof(sample->'hr') = 'number'
          then (sample->>'hr')::numeric <= 0
          else true
        end
      ) then
        sample := jsonb_set(sample, '{hr}', recovered);
      end if;
    end if;
    merged := merged || jsonb_build_array(sample);
  end loop;
  new.samples := merged;
  return new;
end;
$$;

create trigger preserve_stream_heart_rate
before update of samples on public.workout_streams
for each row execute function public.preserve_stream_heart_rate();

revoke all on function public.preserve_stream_heart_rate() from public, anon, authenticated;
