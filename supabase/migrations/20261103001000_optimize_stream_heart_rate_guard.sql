-- Protect complementary HR against replacement upserts, including older workers.
-- Sample timestamps are relative to the canonical workout. Keep the incoming
-- grid and every supplied metric; recover only missing/invalid HR at the same t.
create or replace function public.preserve_stream_heart_rate()
returns trigger
language plpgsql
set search_path = ''
as $$
declare
  prior_hr jsonb;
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

  -- Aggregate once rather than repeatedly copying a growing JSON array.
  -- Long rides must stay within the authenticated database statement timeout.
  select jsonb_agg(
    case when recovered is not null and (
      case when jsonb_typeof(sample->'hr') = 'number'
        then (sample->>'hr')::numeric <= 0 else true end
    ) then jsonb_set(sample, '{hr}', recovered) else sample end
    order by ordinal
  ) into new.samples
  from jsonb_array_elements(new.samples) with ordinality as incoming(sample, ordinal)
  cross join lateral (
    select case when jsonb_typeof(sample->'t') = 'number'
      then prior_hr->trim_scale((sample->>'t')::numeric)::text
      else null end as recovered
  ) as previous;
  return new;
end;
$$;

