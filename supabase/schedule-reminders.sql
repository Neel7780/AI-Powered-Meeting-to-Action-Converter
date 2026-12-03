-- Run as the project database admin after configuring the Vault entries
-- documented in backend/README.md.
create extension if not exists pg_cron;
create extension if not exists pg_net with schema extensions;

do $setup$
declare
    backend_url text;
    tick_secret text;
    tick_job_id bigint;
begin
    select decrypted_secret into strict backend_url
    from vault.decrypted_secrets where name = 'actionpulse_backend_url';

    select decrypted_secret into strict tick_secret
    from vault.decrypted_secrets where name = 'tick_secret';

    if backend_url is null or backend_url !~ '^https://[^/?#[:space:]]+/?$'
       or tick_secret is null or btrim(tick_secret) = '' then
        raise exception 'Configure the HTTPS backend origin and tick_secret in Supabase Vault';
    end if;

    -- Reuse the documented tick job so reminders and other maintenance run once.
    tick_job_id := cron.schedule('actionpulse-tick', '* * * * *', $job$
        select net.http_post(
            url := rtrim(backend.decrypted_secret, '/') || '/internal/tick',
            headers := jsonb_build_object(
                'Content-Type', 'application/json',
                'X-Tick-Secret', secret.decrypted_secret
            ),
            timeout_milliseconds := 120000
        )
        from vault.decrypted_secrets as backend
        cross join vault.decrypted_secrets as secret
        where backend.name = 'actionpulse_backend_url'
          and secret.name = 'tick_secret'
          and backend.decrypted_secret ~ '^https://[^/?#[:space:]]+/?$'
          and btrim(secret.decrypted_secret) <> '';
    $job$);

    perform cron.alter_job(tick_job_id, active := true);
end;
$setup$;
