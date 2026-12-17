-- Tokyo 503 free cloud runner queue (2026-12-17). Inert until clock_config key act_runner = '1'.
-- Every clock_fire() already logs into clock_log; with act_runner = '1' a trigger copies each fire into act_queue,
-- agents running on the cloud runner (ACT_QUEUE=1) add their chained dispatches, and the runners
-- (ops/act-runner/runner.py: Oracle = primary, Hugging Face Space = backup) claim rows one at a time.
create table if not exists public.act_queue (
  id          bigserial primary key,
  at          timestamptz not null default now(),
  source      text not null,
  event       text not null check (event in ('workflow_dispatch', 'repository_dispatch', 'schedule')),
  workflow    text,
  payload     jsonb not null default '{}'::jsonb,
  dedupe      text unique,
  claimed_by  text,
  claimed_at  timestamptz,
  finished_at timestamptz,
  rc          int,
  note        text
);
alter table public.act_queue enable row level security;   -- no policies: service key only
revoke all on table public.act_queue from anon, authenticated;
create index if not exists act_queue_open on public.act_queue (id) where claimed_at is null;

-- One row per call, oldest first. The backup passes p_min_age_sec = 180 so it only takes what the primary left.
-- Rows older than 6 hours are never started (a stale render or publish is worse than none).
create or replace function public.act_claim(p_host text, p_min_age_sec int default 0)
returns setof public.act_queue language sql set search_path = public as $$
  update public.act_queue q set claimed_by = p_host, claimed_at = now()
   where q.id = (select id from public.act_queue
                  where claimed_at is null
                    and at <= now() - make_interval(secs => p_min_age_sec)
                    and at > now() - interval '6 hours'
                  order by id for update skip locked limit 1)
  returning q.*;
$$;

create or replace function public.act_finish(p_id bigint, p_rc int, p_note text)
returns void language sql set search_path = public as $$
  update public.act_queue set finished_at = now(), rc = p_rc, note = left(p_note, 4000) where id = p_id;
  delete from public.act_queue where at < now() - interval '30 days';
$$;

create or replace function public.act_from_clock() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.retry_of is null and coalesce((select value from public.clock_config where key = 'act_runner'), '0') = '1' then
    insert into public.act_queue (source, event, workflow, payload, dedupe)
    values ('clock:' || new.job, 'workflow_dispatch', new.workflow,
            jsonb_build_object('inputs', coalesce(new.inputs, '{}'::jsonb)), 'clock:' || new.id)
    on conflict (dedupe) do nothing;
  end if;
  return new;
exception when others then
  return new;   -- the clock must never fail because of the fallback queue
end $$;

drop trigger if exists act_from_clock on public.clock_log;
create trigger act_from_clock after insert on public.clock_log
  for each row execute function public.act_from_clock();

revoke all on function public.act_claim(text, int)          from public, anon, authenticated;
revoke all on function public.act_finish(bigint, int, text) from public, anon, authenticated;
revoke all on function public.act_from_clock()              from public, anon, authenticated;
grant execute on function public.act_claim(text, int), public.act_finish(bigint, int, text) to service_role;

-- Switch on (GitHub Actions locked):  stop the GitHub dispatches, start the queue.
--   update public.clock_config set value = '0' where key = 'live';
--   insert into public.clock_config (key, value) values ('act_runner', '1')
--     on conflict (key) do update set value = excluded.value;
-- Roll back (GitHub Actions works again):
--   update public.clock_config set value = '0' where key = 'act_runner';
--   update public.clock_config set value = '1' where key = 'live';
