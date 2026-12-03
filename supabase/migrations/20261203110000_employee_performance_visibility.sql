-- Keep the existing scorecard audience for current and new workspaces.
-- Authenticated clients' existing column grants leave this setting writable by service_role.
alter table public.workspaces
  add column employee_performance_visibility text not null default 'organisers',
  add constraint workspaces_employee_performance_visibility_check
    check (employee_performance_visibility in ('admins', 'organisers', 'members'));

notify pgrst, 'reload schema';
