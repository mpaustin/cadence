create table public.ftp_records (
  user_id uuid not null references auth.users(id) on delete cascade,
  effective_date date not null,
  ftp_watts integer not null check (ftp_watts between 1 and 2000),
  recorded_at timestamptz not null default now(),
  primary key (user_id, effective_date)
);

alter table public.ftp_records enable row level security;

create policy "Users read their FTP records" on public.ftp_records
  for select to authenticated using (user_id = (select auth.uid()));

create policy "Users add their FTP records" on public.ftp_records
  for insert to authenticated with check (user_id = (select auth.uid()));

create policy "Users update their FTP records" on public.ftp_records
  for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

revoke all on public.ftp_records from anon, authenticated;
grant select, insert, update on public.ftp_records to authenticated;
