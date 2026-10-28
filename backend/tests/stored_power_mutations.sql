-- All fixtures are isolated under a fresh auth user and ALWAYS rolled back.
begin;
do $$
declare
  u uuid := gen_random_uuid(); account uuid := gen_random_uuid();
  w uuid := gen_random_uuid(); other uuid := gen_random_uuid(); strava_w uuid := gen_random_uuid();
  initial double precision; changed double precision;
begin
  insert into auth.users(id) values(u);
  perform set_config('request.jwt.claim.sub',u::text,true);
  insert into public.garmin_accounts(id,user_id,garmin_login) values(account,u,u::text);
  insert into public.ftp_records(user_id,effective_date,ftp_watts) values(u,'2026-01-01',200);
  insert into public.workouts(id,user_id,garmin_account_id,garmin_activity_id,started_at,name,activity_type)
    values(w,u,account,'test','2026-10-01 12:00Z','cache test','cycling');
  assert (select power_calculation_version=1 and power_load is null from public.workouts where id=w);
  insert into public.power_estimation_profiles(user_id,rider_weight_kg,bike_weight_kg) values(u,80,10);
  insert into public.workout_streams(workout_id,user_id,samples)
    select w,u,jsonb_agg(jsonb_build_object('t',t,'speed_mps',8,'grade_pct',1)) from generate_series(0,119) t;
  select power_load into initial from public.workouts where id=w;
  assert initial > 0;
  assert (select power_load_estimated and avg_estimated_power_w>0 from public.workouts where id=w);
  update public.workouts set avg_power_w=150 where id=w;
  assert (select avg_estimated_power_w is null and power_load=initial from public.workouts where id=w);
  update public.workouts set avg_power_w=null where id=w;
  assert (select avg_estimated_power_w>0 from public.workouts where id=w);
  insert into public.workouts(id,user_id,garmin_account_id,garmin_activity_id,started_at,name,activity_type)
    values(other,u,account,'other','2026-10-01 12:00Z','other','cycling');
  perform public.save_workout_power_settings(w,100,15,true);
  select power_load into changed from public.workouts where id=w;
  assert changed > initial;
  assert (select rider_weight_kg=80 and bike_weight_kg=10 from public.workout_power_settings where workout_id=other);
  assert (select rider_weight_kg=100 and bike_weight_kg=15 from public.power_estimation_profiles where user_id=u);
  -- A later import snapshots the updated defaults without changing prior rides.
  insert into public.workouts(id,user_id,garmin_account_id,garmin_activity_id,started_at,name,activity_type)
    values(strava_w,u,account,'future','2026-10-03 12:00Z','future','cycling');
  assert (select rider_weight_kg=100 and bike_weight_kg=15 from public.workout_power_settings where workout_id=strava_w);
  delete from public.workouts where id=strava_w;
  perform public.save_workout_power_settings(w,80,10,false);
  assert (select power_load=initial from public.workouts where id=w);
  assert (select rider_weight_kg=100 from public.power_estimation_profiles where user_id=u);
  insert into public.ftp_records(user_id,effective_date,ftp_watts) values(u,'2026-10-02',100);
  assert (select power_load=initial from public.workouts where id=w);
  update public.workouts set started_at='2026-10-02 02:00Z' where id=w;
  assert (select power_load=initial from public.workouts where id=w);
  update public.workouts set started_at='2026-10-02 05:00Z' where id=w;
  assert (select power_load>initial from public.workouts where id=w);
  update public.workouts set started_at='2026-10-03 12:00Z' where id=w;
  assert (select power_load>initial from public.workouts where id=w);
  update public.ftp_records set ftp_watts=200 where user_id=u and effective_date='2026-10-02';
  assert (select power_load=initial from public.workouts where id=w);
  delete from public.ftp_records where user_id=u;
  assert (select power_load is null and power_calculation_version=1 from public.workouts where id=w);
  insert into public.ftp_records(user_id,effective_date,ftp_watts) values(u,'2026-01-01',200);
  update public.workout_streams set samples='[{"t":0,"power":200},{"t":1,"power":200}]' where workout_id=w;
  assert (select not power_load_estimated and avg_estimated_power_w is null and power_load=0.1 from public.workouts where id=w);
  delete from public.workout_streams where workout_id=w;
  assert (select power_load is null and power_calculation_version=1 from public.workouts where id=w);
  delete from public.workout_power_settings where workout_id=w;
  assert (select avg_estimated_power_w is null from public.workouts where id=w);
  -- User-token writes used by hosted Strava still work; cache writes and
  -- cross-user refresh RPCs stay unavailable to authenticated users.
  assert not has_function_privilege('authenticated','public.refresh_workout_power(uuid)','execute');
  assert not has_column_privilege('authenticated','public.workouts','power_load','update');
  assert not has_column_privilege('authenticated','public.workouts','power_calculation_version','insert');
  perform set_config('role','authenticated',true);
  insert into public.workouts(id,user_id,garmin_account_id,garmin_activity_id,started_at,name,activity_type)
    values(strava_w,u,account,'authenticated-write','2026-10-03 12:00Z','auth test','cycling');
  insert into public.workout_streams(workout_id,user_id,samples)
    values(strava_w,u,'[{"t":0,"power":200},{"t":1,"power":200}]');
  assert (select power_load=0.1 and power_calculation_version=1 from public.workouts where id=strava_w);
  update public.workout_streams set samples='[]' where workout_id=strava_w;
  assert (select power_load is null and power_calculation_version=1 from public.workouts where id=strava_w);
  perform public.save_workout_power_settings(strava_w,90,12,true);
  update public.workouts set avg_power_w=200 where id=strava_w;
  perform set_config('role','postgres',true);
end;
$$;
rollback;
select 'recomputation checks passed' as result;
