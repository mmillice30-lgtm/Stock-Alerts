-- Run this once in your Supabase project: SQL Editor > New query > paste > Run.
-- It creates one private row per user for their stocks and trades.

create table if not exists public.user_data (
  user_id    uuid primary key references auth.users(id) on delete cascade,
  stocks     jsonb not null default '[]'::jsonb,
  trades     jsonb not null default '[]'::jsonb,
  updated_at timestamptz not null default now()
);

-- The phones and computers where each person turned on notifications.
alter table public.user_data add column if not exists push_subs jsonb not null default '[]'::jsonb;
-- Phone number asked for at sign-up (private: only the user can read it).
alter table public.user_data add column if not exists phone text;
alter table public.user_data add column if not exists experience text;
-- Whether the person agreed at sign-up to get alert calls at that number, and when.
alter table public.user_data add column if not exists call_ok boolean not null default false;
alter table public.user_data add column if not exists call_ok_at timestamptz;
-- Each person's call choices: name the call greets them with, voice, openings, analyst news, "Any questions?".
alter table public.user_data add column if not exists call_prefs jsonb not null default '{}'::jsonb;
-- Trading style asked at first login: 'day' (day trader) or 'long' (long-term investor).
alter table public.user_data add column if not exists style text;
-- Last day this user's end-of-day overview went out, so it goes once a day.
alter table public.user_data add column if not exists digest_sent_on date;

alter table public.user_data enable row level security;

-- New Supabase projects don't expose new tables to the API until they're granted.
grant select, insert, update, delete on public.user_data to authenticated;
grant select, insert, update, delete on public.user_data to service_role;

drop policy if exists "read own data" on public.user_data;
drop policy if exists "insert own data" on public.user_data;
drop policy if exists "update own data" on public.user_data;
drop policy if exists "delete own data" on public.user_data;

create policy "read own data"   on public.user_data for select using (auth.uid() = user_id);
create policy "insert own data" on public.user_data for insert with check (auth.uid() = user_id);
create policy "update own data" on public.user_data for update using (auth.uid() = user_id) with check (auth.uid() = user_id);
create policy "delete own data" on public.user_data for delete using (auth.uid() = user_id);

-- One key pair for the app's own notifications. The scanner creates it; there is nothing to fill in.
-- The private half has no policy and no grant for app users, so only the project's secret key can read it.
create table if not exists public.push_private (
  id          int primary key check (id = 1),
  private_key text not null
);
create table if not exists public.push_public (
  id         int primary key check (id = 1),
  public_key text not null
);
alter table public.push_private enable row level security;
alter table public.push_public enable row level security;
revoke all on public.push_private from anon, authenticated;
revoke all on public.push_public from anon, authenticated;
grant select on public.push_public to authenticated;
grant select, insert, update, delete on public.push_private to service_role;
grant select, insert, update, delete on public.push_public to service_role;
drop policy if exists "read public key" on public.push_public;
create policy "read public key" on public.push_public for select to authenticated using (true);
