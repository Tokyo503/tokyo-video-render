-- Keep the Hugging Face runner Space awake (a free Space sleeps after 48 h without visits) when there is no Oracle
-- primary to ping it. Inert until clock_config key act_space_url is set to the Space's public URL
-- (https://<user>-<space>.hf.space). Every 6 hours.
create or replace function public.act_ping_space() returns void
language plpgsql security definer set search_path = public, extensions as $$
declare v_url text;
begin
  select value into v_url from public.clock_config where key = 'act_space_url';
  if v_url like 'https://%.hf.space%' then
    perform net.http_get(url := v_url, timeout_milliseconds := 30000);
  end if;
end $$;
revoke all on function public.act_ping_space() from public, anon, authenticated;
select cron.schedule('act_ping_space', '17 */6 * * *', 'select public.act_ping_space()');
