-- ============================================================================
-- Bhachakra: the journal - life events and prashnas
-- Run once in Supabase: SQL Editor > New query > paste all of this > Run.
-- Needs supabase_accounts.sql to have been run first (it uses saved_charts).
-- Safe to run again - every step checks before it changes anything.
-- ============================================================================
--
-- One table holds both kinds of entry:
--   event    something that happened - a marriage, a job change, rain, ...
--            Date required; time and place optional (often not known).
--   prashna  a question asked - its chart is the moment of asking, so time
--            and place are always recorded. Later: the judgement given, and
--            what actually happened.
-- Either can belong to a person (a saved chart) or to nobody.

create table if not exists public.journal_entries (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null default auth.uid() references auth.users (id) on delete cascade,
  -- the person it belongs to; deleting the person deletes their entries
  person_id      uuid references public.saved_charts (id) on delete cascade,
  kind           text not null check (kind in ('event', 'prashna')),
  title          text not null check (length(trim(title)) > 0),   -- what happened / the question
  notes          text,
  category       text,                     -- optional for now; a fixed list may come later

  -- WHEN. Always a date. If the time isn't known, has_time is false and the
  -- moment is stored at noon that day (the app then hides time-sensitive
  -- details such as the Lagna). date_approx marks "roughly this date".
  moment         timestamptz not null,
  has_time       boolean not null default false,
  date_approx    boolean not null default false,

  -- WHERE - optional for events (the person's birth place is used instead)
  lat            double precision check (lat between -90 and 90),
  lon            double precision check (lon between -180 and 180),
  location_name  text,

  -- prashna only
  kp_number      int check (kp_number >= 1), -- KP horary number: any whole number (divided by 249)
  judgement      text,                     -- what was read from the chart
  outcome        text,                     -- what actually happened
  outcome_date   date,
  status         text check (status in ('open', 'resolved')),

  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),

  -- a prashna IS its moment and place
  constraint prashna_needs_time_and_place
    check (kind <> 'prashna' or (has_time and lat is not null and lon is not null))
);

-- changes made after the table was first made: databases set up earlier
-- get them here (safe to run again)
--   KP horary number: any whole number now, not only 1-249
alter table public.journal_entries drop constraint if exists journal_entries_kp_number_check;
alter table public.journal_entries add constraint journal_entries_kp_number_check check (kp_number >= 1);

create index if not exists journal_entries_user_person_idx
  on public.journal_entries (user_id, person_id, moment);

-- keep updated_at current
create or replace function public.touch_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists journal_entries_touch on public.journal_entries;
create trigger journal_entries_touch
  before update on public.journal_entries
  for each row execute function public.touch_updated_at();

-- ---------------------------------------------------------------------------
-- PRIVACY: each user sees and changes only their own entries, and can only
-- file an entry under a person (saved chart) that is also their own.
-- ---------------------------------------------------------------------------
alter table public.journal_entries enable row level security;

drop policy if exists "journal: read own"   on public.journal_entries;
drop policy if exists "journal: insert own" on public.journal_entries;
drop policy if exists "journal: update own" on public.journal_entries;
drop policy if exists "journal: delete own" on public.journal_entries;

create policy "journal: read own" on public.journal_entries
  for select using (auth.uid() = user_id);

create policy "journal: insert own" on public.journal_entries
  for insert with check (
    auth.uid() = user_id
    and (person_id is null
         or exists (select 1 from public.saved_charts c where c.id = person_id and c.user_id = auth.uid()))
  );

create policy "journal: update own" on public.journal_entries
  for update using (auth.uid() = user_id)
  with check (
    auth.uid() = user_id
    and (person_id is null
         or exists (select 1 from public.saved_charts c where c.id = person_id and c.user_id = auth.uid()))
  );

create policy "journal: delete own" on public.journal_entries
  for delete using (auth.uid() = user_id);


-- quick check - should show journal_entries with rls_enabled = true
select tablename, rowsecurity as rls_enabled
from pg_tables
where schemaname = 'public' and tablename = 'journal_entries';
