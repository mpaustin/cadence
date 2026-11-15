-- Exercise the production trigger against temporary rows only.
begin;
create temporary table metric_fixture (
  garmin_activity_id text,strava_activity_id text,avg_power_w integer,
  avg_cadence_rpm double precision,avg_speed_mps double precision,
  avg_heart_rate_bpm integer,max_heart_rate_bpm integer,calories integer
) on commit drop;
create trigger preserve_fixture before update on metric_fixture
  for each row execute function public.preserve_linked_workout_metrics();
insert into metric_fixture values('garmin','strava',202,80,8,140,160,500);
update metric_fixture set avg_power_w=null,avg_heart_rate_bpm=null,calories=null;
do $$ begin
  assert (select avg_power_w=202 and avg_heart_rate_bpm=140 and calories=500 from metric_fixture);
end $$;
update metric_fixture set avg_power_w=205,avg_heart_rate_bpm=142;
do $$ begin
  assert (select avg_power_w=205 and avg_heart_rate_bpm=142 from metric_fixture);
end $$;
rollback;
select 'linked metric preservation checks passed' as result;
