create table public.sync_requests (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  status text not null default 'pending',
  requested_at timestamptz not null default now(),
  started_at timestamptz,
  completed_at timestamptz,
  workouts_processed integer,
  error text,
  check (status in ('pending', 'running', 'completed', 'failed')),
  check (workouts_processed is null or workouts_processed >= 0)
);

create unique index sync_requests_one_active_per_user
  on public.sync_requests (user_id)
  where status in ('pending', 'running');

create index sync_requests_user_requested_idx
  on public.sync_requests (user_id, requested_at desc);

alter table public.sync_requests enable row level security;

create policy "Users read their sync requests"
  on public.sync_requests
  for select to authenticated
  using (user_id = (select auth.uid()));

create policy "Users request their own sync"
  on public.sync_requests
  for insert to authenticated
  with check (user_id = (select auth.uid()) and status = 'pending');

revoke all on public.sync_requests from anon, authenticated;
grant select, insert on public.sync_requests to authenticated;
