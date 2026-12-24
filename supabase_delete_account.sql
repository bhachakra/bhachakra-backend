-- Delete account (Settings › Account › Delete account)
--
-- Run this once in Supabase: SQL Editor › New query › paste › Run.
--
-- The app can't remove a login by itself (the public key it ships with is
-- not allowed to touch auth.users). This function can, but ONLY the login
-- of whoever calls it: auth.uid() is the person who is logged in, so nobody
-- can delete anyone else's account.
--
-- Everything that belongs to the account goes with it, because every table
-- was made with "on delete cascade" (supabase_accounts.sql,
-- supabase_journal.sql): profiles, saved_charts, journal_entries.

create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = public, auth
as $$
begin
  if auth.uid() is null then
    raise exception 'not logged in';
  end if;
  delete from auth.users where id = auth.uid();
end;
$$;

-- only a logged-in person may call it (not an anonymous visitor)
revoke all on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;
