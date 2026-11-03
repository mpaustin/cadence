-- Exercise the actual trigger without touching production workout rows.
begin;
create temporary table stream_guard_test (
  workout_id uuid, user_id uuid, samples jsonb
);
create trigger guard before update of samples on stream_guard_test
for each row execute function public.preserve_stream_heart_rate();
insert into stream_guard_test values (
 '00000000-0000-0000-0000-000000000001',
 '00000000-0000-0000-0000-000000000002',
 '[{"t":0,"power":300,"hr":140},{"t":1,"power":301,"hr":150},{"t":2,"power":302,"hr":160}]'
);
-- Simulate the legacy worker upserting a Peloton-only stream.
update stream_guard_test set samples =
 '[{"t":0.0,"power":310},{"t":1,"power":311,"hr":null},{"t":2,"power":312,"hr":0}]';
do $$ begin
 if (select samples from stream_guard_test) <>
 '[{"t":0,"power":310,"hr":140},{"t":1,"power":311,"hr":150},{"t":2,"power":312,"hr":160}]'::jsonb
 then raise exception 'legacy replacement lost HR or incoming power'; end if;
end $$;
-- New valid HR wins, no HR is fabricated at a timestamp without prior HR.
update stream_guard_test set samples =
 '[{"t":0,"hr":145},{"t":1,"hr":"bad"},{"t":3,"power":320}]';
do $$ begin
 if (select samples from stream_guard_test) <>
 '[{"t":0,"hr":145},{"t":1,"hr":150},{"t":3,"power":320}]'::jsonb
 then raise exception 'valid HR replacement or timestamp isolation failed'; end if;
end $$;
update stream_guard_test set samples = '[]';
do $$ begin
 if (select jsonb_array_length(samples) from stream_guard_test) <> 3
 then raise exception 'empty fetch erased recording'; end if;
end $$;
-- A stream without HR remains untouched.
delete from stream_guard_test;
insert into stream_guard_test values (
 '00000000-0000-0000-0000-000000000001',
 '00000000-0000-0000-0000-000000000002', '[{"t":0,"power":100}]'
);
update stream_guard_test set samples = '[{"t":0,"power":200}]';
do $$ begin
 if (select samples from stream_guard_test) <> '[{"t":0,"power":200}]'::jsonb
 then raise exception 'ordinary stream replacement changed'; end if;
end $$;
-- A 75-minute ride must fit the authenticated statement timeout.
set local statement_timeout = '3s';
update stream_guard_test set samples = (
 select jsonb_agg(jsonb_build_object('t', t, 'power', 200, 'hr', 140))
 from generate_series(0, 4499) as t
);
update stream_guard_test set samples = (
 select jsonb_agg(value - 'hr') from stream_guard_test as source,
 lateral jsonb_array_elements(source.samples)
);
do $$ begin
 if (select count(*) from stream_guard_test,
     lateral jsonb_array_elements(samples) as sample where sample->>'hr' = '140') <> 4500
 then raise exception 'long ride lost HR'; end if;
end $$;
rollback;
