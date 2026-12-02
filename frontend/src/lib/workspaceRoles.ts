export function canAdministerWorkspace(role: string | null | undefined) {
  return role === 'owner' || role === 'admin';
}

export function canOrganise(role: string | null | undefined) {
  return canAdministerWorkspace(role) || role === 'organiser';
}

export function canMoveTask(
  role: string | null | undefined,
  userId: string | null | undefined,
  assignees: readonly { user_id: string }[] | null | undefined,
) {
  return canOrganise(role) || (
    role === 'member' && Boolean(assignees?.some(({ user_id }) => user_id === userId))
  );
}
