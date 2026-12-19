-- Bhachakra: the native's gender on saved charts (birth charts).
-- Run once in Supabase → SQL Editor. Until it is run, the app simply
-- doesn't send the field, so nothing fails.
alter table public.saved_charts
  add column if not exists gender text
  check (gender in ('male', 'female', 'transgender'));
