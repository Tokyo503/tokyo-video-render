-- Keep the Hugging Face runner Space awake (a free Space sleeps after 48 h without visits) when there is no Oracle
-- primary to ping it. Inert until clock_config key act_space_url is set to the Space's URL
-- (https://<user>-<space>.hf.space). Every 6 hours.
-- A private Space answers only with a token: the owner stores a fine-grained READ token (this Space only) in
-- Supabase Vault as hf_space_token (Dashboard -> Project Settings -> Vault). It is read here, server side, and
-- sent only to the *.hf.space URL; without it the ping goes out bare (enough for a public Space).
create or replace function public.act_ping_space() returns void
language plpgsql security definer set search_path = public, extensions as $$
declare v_url text; v_tok text;
begin
  select value into v_url from public.clock_config where key = 'act_space_url';
  if v_url is null or v_url !~ '^https://[a-z0-9-]+\.hf\.space(/.*)?$' then
    return;
  end if;
  select decrypted_secret into v_tok from vault.decrypted_secrets where name = 'hf_space_token' limit 1;
  if coalesce(v_tok, '') <> '' then
    perform net.http_get(url := v_url, headers := jsonb_build_object('Authorization', 'Bearer ' || v_tok),
                         timeout_milliseconds := 30000);
  else
    perform net.http_get(url := v_url, timeout_milliseconds := 30000);
  end if;
end $$;
revoke all on function public.act_ping_space() from public, anon, authenticated;
select cron.schedule('act_ping_space', '17 */6 * * *', 'select public.act_ping_space()');
