import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  Building2,
  Check,
  Copy,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Mail,
  ShieldCheck,
  User,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import { supabase } from "../lib/supabase";
import { Button } from "../components/ui/button";
import { Notice } from "../components/ui/notice";
import PersonalSlackLinkCard from "../components/slack/PersonalSlackLinkCard";
import { requestApi } from "../lib/api";

const inputClass =
  "h-10 w-full rounded-md border border-neutral-700 bg-neutral-950 px-3 text-sm text-white placeholder-neutral-500 focus:border-white focus:outline-none transition-colors";

export default function AccountSettings() {
  const { user, refreshUser } = useAuth();
  const { currentWorkspace, currentRole } = useWorkspace();

  // Profile section state
  const initialName =
    user?.user_metadata?.display_name || user?.user_metadata?.full_name || "";
  const [displayName, setDisplayName] = useState(initialName);
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [profileLoading, setProfileLoading] = useState(false);
  const [profileNotice, setProfileNotice] = useState<{
    tone: "success" | "error" | "warning";
    text: string;
  } | null>(null);

  // Email section state
  const [newEmail, setNewEmail] = useState("");
  const [emailLoading, setEmailLoading] = useState(false);
  const [emailNotice, setEmailNotice] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);

  // Password section state
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [passwordLoading, setPasswordLoading] = useState(false);
  const [passwordNotice, setPasswordNotice] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);

  // Copy state for User ID
  const [copiedId, setCopiedId] = useState(false);

  // Fetch current profile details on mount
  useEffect(() => {
    let active = true;
    if (!user?.id) return;

    // Fetch from backend profile endpoint as the single authoritative source, falling back to profiles table
    requestApi<{
      id: string;
      email: string;
      display_name?: string | null;
      timezone?: string;
    }>("/api/auth/profile")
      .then((p) => {
        if (!active || !p) return;
        if (p.display_name) setDisplayName(p.display_name);
        if (p.timezone) setTimezone(p.timezone);
      })
      .catch((err) => {
        console.warn("Could not load profile from API, falling back to database:", err);
        supabase
          .from("profiles")
          .select("display_name, timezone")
          .eq("id", user.id)
          .limit(1)
          .then(({ data, error }) => {
            if (!active || error || !data || data.length === 0) return;
            const p = data[0];
            if (p.display_name) setDisplayName(p.display_name);
            if (p.timezone) setTimezone(p.timezone);
          });
      });

    return () => {
      active = false;
    };
  }, [user?.id]);

  // Keep displayName in sync if auth user updates
  useEffect(() => {
    const metaName =
      user?.user_metadata?.display_name || user?.user_metadata?.full_name;
    if (metaName && !displayName) {
      setDisplayName(metaName);
    }
  }, [user]);

  // 1. Handle Display Name & Timezone Save
  const handleProfileSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!user?.id) return;

    const trimmed = displayName.trim();
    if (!trimmed) {
      setProfileNotice({
        tone: "error",
        text: "Display name cannot be empty.",
      });
      return;
    }
    if (trimmed.length > 120) {
      setProfileNotice({
        tone: "error",
        text: "Display name must be 120 characters or fewer.",
      });
      return;
    }

    const trimmedTz = timezone.trim() || "Asia/Kolkata";

    setProfileLoading(true);
    setProfileNotice(null);

    try {
      // Single authenticated save path: PATCH /api/auth/profile
      const savedProfile = await requestApi<{
        id: string;
        email: string;
        display_name?: string | null;
        timezone?: string;
        avatar_url?: string | null;
        auth_metadata_synced?: boolean;
      }>("/api/auth/profile", {
        method: "PATCH",
        body: JSON.stringify({
          display_name: trimmed,
          timezone: trimmedTz,
        }),
      });

      // Use the saved profile returned by the server to update the form
      if (savedProfile.display_name !== undefined && savedProfile.display_name !== null) {
        setDisplayName(savedProfile.display_name);
      }
      if (savedProfile.timezone) {
        setTimezone(savedProfile.timezone);
      }

      // Refresh the user session in AuthContext so sidebar/header reflects the updated metadata
      await refreshUser();

      // Check whether auth metadata sync succeeded or was partial
      if (savedProfile.auth_metadata_synced === false) {
        setProfileNotice({
          tone: "warning",
          text: "Profile saved to database, but identity metadata sync failed. Display name may not reflect in all views until your next sign in.",
        });
      } else {
        setProfileNotice({
          tone: "success",
          text: "Your profile details have been saved successfully.",
        });
      }
    } catch (err: unknown) {
      // Keep the entered values and show a retryable error if the request fails
      const msg =
        err instanceof Error ? err.message : "Failed to update profile details. Please try again.";
      setProfileNotice({ tone: "error", text: msg });
    } finally {
      setProfileLoading(false);
    }
  };

  // 2. Handle Email Update
  const handleEmailSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newEmail.trim().toLowerCase();

    if (!trimmed) {
      setEmailNotice({ tone: "error", text: "Please enter a valid email address." });
      return;
    }

    const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    if (!emailRegex.test(trimmed)) {
      setEmailNotice({ tone: "error", text: "Please provide a valid email format." });
      return;
    }

    if (trimmed === user?.email?.toLowerCase()) {
      setEmailNotice({
        tone: "error",
        text: "The new email address cannot be the same as your current email.",
      });
      return;
    }

    setEmailLoading(true);
    setEmailNotice(null);

    try {
      const { error } = await supabase.auth.updateUser({
        email: trimmed,
      });

      if (error) throw error;

      await refreshUser();
      setNewEmail("");
      setEmailNotice({
        tone: "success",
        text: `Confirmation link sent to ${trimmed}. Please check your inbox to confirm the change.`,
      });
    } catch (err: unknown) {
      const msg =
        err instanceof Error ? err.message : "Failed to update email address.";
      setEmailNotice({ tone: "error", text: msg });
    } finally {
      setEmailLoading(false);
    }
  };

  // 3. Handle Password Change
  const handlePasswordSubmit = async (e: FormEvent) => {
    e.preventDefault();

    if (!newPassword) {
      setPasswordNotice({
        tone: "error",
        text: "Please enter a new password.",
      });
      return;
    }

    if (newPassword.length < 6) {
      setPasswordNotice({
        tone: "error",
        text: "Password must be at least 6 characters long.",
      });
      return;
    }

    if (newPassword !== confirmPassword) {
      setPasswordNotice({
        tone: "error",
        text: "New passwords do not match. Please verify and re-enter.",
      });
      return;
    }

    setPasswordLoading(true);
    setPasswordNotice(null);

    try {
      const { error } = await supabase.auth.updateUser({
        password: newPassword,
      });

      if (error) throw error;

      setNewPassword("");
      setConfirmPassword("");
      setPasswordNotice({
        tone: "success",
        text: "Your password has been changed successfully.",
      });
    } catch (err: unknown) {
      const msg =
        err instanceof Error ? err.message : "Failed to change password.";
      setPasswordNotice({ tone: "error", text: msg });
    } finally {
      setPasswordLoading(false);
    }
  };

  const copyUserId = () => {
    if (!user?.id) return;
    navigator.clipboard.writeText(user.id);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 2000);
  };

  const initialLetter = (displayName || user?.email || "U")
    .charAt(0)
    .toUpperCase();

  return (
    <div className="mx-auto max-w-4xl space-y-8 p-6 text-white">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">
          Account Settings
        </h1>
        <p className="mt-1 text-sm text-neutral-400">
          Manage your personal profile, update your email address, and change your password.
        </p>
      </div>

      {/* Section 1: Profile Information */}
      <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 backdrop-blur">
        <div className="flex items-center gap-3 border-b border-white/10 pb-4">
          <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
            <User className="size-5" />
          </div>
          <div>
            <h2 className="text-base font-medium text-white">Profile Details</h2>
            <p className="text-xs text-neutral-400">
              Update how your name appears across workspaces and meeting summaries.
            </p>
          </div>
        </div>

        <form onSubmit={handleProfileSubmit} className="mt-6 space-y-5">
          {profileNotice && (
            <Notice tone={profileNotice.tone}>{profileNotice.text}</Notice>
          )}

          <div className="flex items-center gap-4">
            <span className="relative grid size-14 shrink-0 place-items-center rounded-full bg-gradient-to-br from-neutral-700 to-neutral-900 text-lg font-semibold text-white ring-2 ring-white/10">
              {initialLetter}
              <span className="absolute bottom-0 right-0 size-3 rounded-full border-2 border-neutral-900 bg-emerald-400" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-white">
                {displayName || "Unnamed User"}
              </p>
              <p className="truncate text-xs text-neutral-400">{user?.email}</p>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="display-name"
                className="block text-xs font-medium text-neutral-300"
              >
                Display Name
              </label>
              <input
                id="display-name"
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="e.g. Yuvraj Katara"
                maxLength={120}
                disabled={profileLoading}
                className={`mt-1.5 ${inputClass}`}
              />
            </div>

            <div>
              <label
                htmlFor="timezone"
                className="block text-xs font-medium text-neutral-300"
              >
                Timezone
              </label>
              <select
                id="timezone"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                disabled={profileLoading}
                className={`mt-1.5 ${inputClass}`}
              >
                <option value="Asia/Kolkata">Asia/Kolkata (IST)</option>
                <option value="UTC">UTC</option>
                <option value="America/New_York">America/New_York (EST)</option>
                <option value="America/Los_Angeles">America/Los_Angeles (PST)</option>
                <option value="Europe/London">Europe/London (GMT)</option>
                <option value="Europe/Berlin">Europe/Berlin (CET)</option>
                <option value="Asia/Singapore">Asia/Singapore (SGT)</option>
                <option value="Asia/Tokyo">Asia/Tokyo (JST)</option>
              </select>
            </div>
          </div>

          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              disabled={profileLoading}
              className="gap-2"
            >
              {profileLoading && <Loader2 className="size-4 animate-spin" />}
              Save Profile
            </Button>
          </div>
        </form>
      </section>

      {/* Section 2: Email Address */}
      <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 backdrop-blur">
        <div className="flex items-center gap-3 border-b border-white/10 pb-4">
          <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
            <Mail className="size-5" />
          </div>
          <div>
            <h2 className="text-base font-medium text-white">Email Address</h2>
            <p className="text-xs text-neutral-400">
              Manage the email associated with your ActionPulse account.
            </p>
          </div>
        </div>

        <form onSubmit={handleEmailSubmit} className="mt-6 space-y-5">
          {emailNotice && (
            <Notice tone={emailNotice.tone}>{emailNotice.text}</Notice>
          )}

          <div>
            <label className="block text-xs font-medium text-neutral-400">
              Current Email
            </label>
            <div className="mt-1.5 flex items-center justify-between rounded-md border border-white/10 bg-neutral-950/70 px-3 py-2 text-sm text-neutral-200">
              <span>{user?.email || "No email available"}</span>
              <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 px-2 py-0.5 text-xs font-medium text-emerald-400">
                <ShieldCheck className="size-3.5" /> Primary
              </span>
            </div>
          </div>

          <div>
            <label
              htmlFor="new-email"
              className="block text-xs font-medium text-neutral-300"
            >
              New Email Address
            </label>
            <input
              id="new-email"
              type="email"
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              placeholder="Enter new email address"
              disabled={emailLoading}
              className={`mt-1.5 ${inputClass}`}
            />
            <p className="mt-1.5 text-xs text-neutral-400">
              A verification confirmation link will be sent to the new email address to complete the change.
            </p>
          </div>

          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              variant="secondary"
              disabled={emailLoading || !newEmail.trim()}
              className="gap-2"
            >
              {emailLoading && <Loader2 className="size-4 animate-spin" />}
              Update Email
            </Button>
          </div>
        </form>
      </section>

      {/* Section 3: Change Password */}
      <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 backdrop-blur">
        <div className="flex items-center gap-3 border-b border-white/10 pb-4">
          <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
            <KeyRound className="size-5" />
          </div>
          <div>
            <h2 className="text-base font-medium text-white">Change Password</h2>
            <p className="text-xs text-neutral-400">
              Ensure your account is using a strong password of at least 6 characters.
            </p>
          </div>
        </div>

        <form onSubmit={handlePasswordSubmit} className="mt-6 space-y-5">
          {passwordNotice && (
            <Notice tone={passwordNotice.tone}>{passwordNotice.text}</Notice>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="new-password"
                className="block text-xs font-medium text-neutral-300"
              >
                New Password
              </label>
              <div className="relative mt-1.5">
                <input
                  id="new-password"
                  type={showPassword ? "text" : "password"}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="At least 6 characters"
                  disabled={passwordLoading}
                  className={`${inputClass} pr-10`}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-neutral-400 hover:text-white"
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? (
                    <EyeOff className="size-4" />
                  ) : (
                    <Eye className="size-4" />
                  )}
                </button>
              </div>
            </div>

            <div>
              <label
                htmlFor="confirm-password"
                className="block text-xs font-medium text-neutral-300"
              >
                Confirm New Password
              </label>
              <div className="relative mt-1.5">
                <input
                  id="confirm-password"
                  type={showConfirmPassword ? "text" : "password"}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Repeat new password"
                  disabled={passwordLoading}
                  className={`${inputClass} pr-10`}
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword(!showConfirmPassword)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-neutral-400 hover:text-white"
                  aria-label={
                    showConfirmPassword ? "Hide password" : "Show password"
                  }
                >
                  {showConfirmPassword ? (
                    <EyeOff className="size-4" />
                  ) : (
                    <Eye className="size-4" />
                  )}
                </button>
              </div>
            </div>
          </div>

          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              variant="secondary"
              disabled={passwordLoading || !newPassword || !confirmPassword}
              className="gap-2"
            >
              {passwordLoading && <Loader2 className="size-4 animate-spin" />}
              Update Password
            </Button>
          </div>
        </form>
      </section>

      {/* Section 4: Account Details & Workspace Info */}
      <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 backdrop-blur">
        <h2 className="text-base font-medium text-white">Account Information</h2>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 text-sm">
          <div className="rounded-lg border border-white/5 bg-neutral-950/60 p-3.5">
            <p className="text-xs text-neutral-400">User ID</p>
            <div className="mt-1 flex items-center justify-between gap-2">
              <span className="truncate font-mono text-xs text-neutral-200">
                {user?.id || "N/A"}
              </span>
              <button
                type="button"
                onClick={copyUserId}
                className="text-neutral-400 hover:text-white"
                title="Copy User ID"
                aria-label="Copy User ID"
              >
                {copiedId ? (
                  <Check className="size-3.5 text-emerald-400" />
                ) : (
                  <Copy className="size-3.5" />
                )}
              </button>
            </div>
          </div>

          <div className="rounded-lg border border-white/5 bg-neutral-950/60 p-3.5">
            <p className="text-xs text-neutral-400">Active Workspace</p>
            <div className="mt-1 flex items-center justify-between">
              <span className="truncate font-medium text-white">
                {currentWorkspace?.name || "No workspace"}
              </span>
              <span className="rounded bg-white/10 px-2 py-0.5 text-xs capitalize text-neutral-300">
                {currentRole || "Member"}
              </span>
            </div>
          </div>
        </div>

        <div className="mt-4 flex items-center justify-between rounded-lg border border-white/5 bg-neutral-950/40 p-3.5">
          <div className="flex items-center gap-2 text-xs text-neutral-400">
            <Building2 className="size-4 text-neutral-400" />
            <span>Looking for Workspace Name, Retention, Deletion &amp; GitHub Settings?</span>
          </div>
          <Link
            to="/settings/workspace"
            className="text-xs font-medium text-white hover:underline"
          >
            Go to Workspace Settings &rarr;
          </Link>
        </div>
      </section>

      {/* Section 5: Personal Linked Accounts */}
      <PersonalSlackLinkCard
        workspaceId={currentWorkspace?.id}
        workspaceName={currentWorkspace?.name}
      />
    </div>
  );
}
