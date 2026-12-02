export type InviteCodeErrorKind =
  | "already_member"
  | "invalid_code"
  | "unauthorized"
  | "validation"
  | "network";

export class WorkspaceInviteCodeError extends Error {
  readonly kind: InviteCodeErrorKind;

  constructor(message: string, kind: InviteCodeErrorKind) {
    super(message);
    this.name = "WorkspaceInviteCodeError";
    this.kind = kind;
  }
}

export function normalizeInviteCode(raw: string): string {
  return raw.trim().toUpperCase();
}

export function validateInviteCodeInput(raw: string): string | null {
  const normalized = normalizeInviteCode(raw);
  if (!normalized) {
    return "Please enter a workspace invitation code.";
  }
  if (normalized.length < 6 || normalized.length > 32) {
    return "Invitation code must be between 6 and 32 characters.";
  }
  if (/\s/.test(normalized)) {
    return "Invitation code cannot contain spaces.";
  }
  return null;
}

interface RawSupabaseError {
  code?: string;
  message?: string;
  details?: string;
  hint?: string;
}

export function classifyInviteCodeError(err: unknown): WorkspaceInviteCodeError {
  if (err instanceof WorkspaceInviteCodeError) {
    return err;
  }

  const raw = (err ?? {}) as RawSupabaseError;
  const code = typeof raw.code === "string" ? raw.code : "";
  const message =
    err instanceof Error
      ? err.message
      : typeof raw.message === "string"
        ? raw.message
        : "An unexpected error occurred.";
  const lower = message.toLowerCase();

  if (
    code === "23505" ||
    lower.includes("already a member") ||
    lower.includes("duplicate")
  ) {
    return new WorkspaceInviteCodeError(
      "You are already a member of this workspace.",
      "already_member"
    );
  }

  if (
    code === "P0002" ||
    lower.includes("invalid or expired") ||
    lower.includes("not found")
  ) {
    return new WorkspaceInviteCodeError(
      "Invalid or expired workspace invitation code. Please double-check the code with your workspace admin.",
      "invalid_code"
    );
  }

  if (
    code === "42501" ||
    code === "28000" ||
    lower.includes("only workspace administrators") ||
    lower.includes("unauthorized") ||
    lower.includes("authentication required")
  ) {
    return new WorkspaceInviteCodeError(
      lower.includes("authentication")
        ? "Please sign in to continue."
        : "Only workspace owners and administrators can manage invitation codes.",
      "unauthorized"
    );
  }

  if (
    code === "22023" ||
    lower.includes("please enter")
  ) {
    return new WorkspaceInviteCodeError(
      message || "Please enter a valid invitation code.",
      "validation"
    );
  }

  if (
    lower.includes("failed to fetch") ||
    lower.includes("network") ||
    lower.includes("timeout")
  ) {
    return new WorkspaceInviteCodeError(
      "Network error while contacting the server. Please check your connection and try again.",
      "network"
    );
  }

  return new WorkspaceInviteCodeError(
    message || "Unable to process invitation code. Please try again.",
    "network"
  );
}
