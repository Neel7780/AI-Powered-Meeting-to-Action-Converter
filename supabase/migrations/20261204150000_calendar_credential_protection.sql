begin;

-- Calendar access goes through the FastAPI endpoints, which return connection metadata.
revoke select, delete on public.calendar_connections from public, anon, authenticated;
drop policy if exists calendar_connections_select on public.calendar_connections;
drop policy if exists calendar_connections_delete on public.calendar_connections;

-- Preserve metadata and require reconnection where the legacy credential format was used.
update public.calendar_connections
set encrypted_refresh_token = '', access_token = null, token_expires_at = null,
    sync_enabled = false, updated_at = now()
where not starts_with(encrypted_refresh_token, 'v1:');

update public.calendar_connections
set access_token = null, token_expires_at = null, updated_at = now()
where access_token is not null and not starts_with(access_token, 'v1:');

alter table public.calendar_connections
  add constraint calendar_refresh_token_encrypted check (
    starts_with(encrypted_refresh_token, 'v1:') or (not sync_enabled and encrypted_refresh_token = '')
  ),
  add constraint calendar_access_token_encrypted check (
    access_token is null or starts_with(access_token, 'v1:')
  );

commit;
