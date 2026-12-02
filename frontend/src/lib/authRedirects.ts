export const signupConfirmationPath = "/auth/confirm";

const workspacePickerParam = "selectWorkspace";
export const dashboardWorkspacePickerPath = `/dashboard?${workspacePickerParam}=1`;

export function requestsWorkspacePicker(searchParams: URLSearchParams): boolean {
  return searchParams.get(workspacePickerParam) === "1";
}

export function signupConfirmationUrl() {
  return new URL(signupConfirmationPath, window.location.origin).href;
}

/**
 * Returns true for authenticated paths that do not require an active workspace.
 */
export function isWorkspaceIndependentPath(target?: string | null): boolean {
  if (!target) return false;

  let pathname: string;
  try {
    const url = new URL(target, "https://app.local");
    pathname = url.pathname;
    if (pathname === "/dashboard" && requestsWorkspacePicker(url.searchParams)) return true;
  } catch {
    pathname = target.split(/[?#]/)[0] || "";
  }

  return (
    pathname === "/workspaces" ||
    pathname === "/settings" ||
    pathname === "/settings/account" ||
    pathname.startsWith("/invite/") ||
    pathname === "/calendar/callback" ||
    pathname === "/github/callback"
  );
}

/**
 * Single post-authentication redirect resolver used once auth session and
 * workspace preference have finished loading.
 */
export function resolvePostAuthDestination(
  from: string | undefined,
  hasWorkspace: boolean
): { to: string; state?: { from: string } } {
  const safeFrom =
    from && from.startsWith("/") && !from.startsWith("//") ? from : undefined;

  if (safeFrom && isWorkspaceIndependentPath(safeFrom)) {
    return { to: safeFrom };
  }

  if (hasWorkspace) {
    return { to: safeFrom || "/dashboard" };
  }

  let fromPathname = "";
  if (safeFrom) {
    try {
      fromPathname = new URL(safeFrom, "https://app.local").pathname;
    } catch {
      fromPathname = safeFrom.split(/[?#]/)[0] || "";
    }
  }

  const preserveFrom =
    safeFrom && fromPathname !== "/workspaces" && fromPathname !== "/login"
      ? safeFrom
      : undefined;

  return {
    to: "/workspaces",
    ...(preserveFrom ? { state: { from: preserveFrom } } : {}),
  };
}
