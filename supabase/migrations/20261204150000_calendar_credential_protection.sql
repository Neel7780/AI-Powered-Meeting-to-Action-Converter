begin;

-- Calendar access goes through the FastAPI endpoints, which return connection metadata.
revoke select, delete on public.calendar_connections from public, anon, authenticated;
drop policy if exists calendar_connections_select on public.calendar_connections;
drop policy if exists calendar_connections_delete on public.calendar_connections;

-- Invalidate old access-token caches. The existing backend can refresh them until
-- the new deploy arrives. The new backend upgrades the stored refresh token
-- after a successful refresh, without unlinking existing calendar accounts.
update public.calendar_connections
set access_token = null, token_expires_at = null
where access_token is not null and not starts_with(access_token, 'v1:');

commit;
