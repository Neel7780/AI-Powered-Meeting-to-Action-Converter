import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Building2,
  Check,
  Copy,
  Loader2,
  ShieldAlert,
  Trash2,
  UserCheck,
} from "lucide-react";

import { Button } from "../components/ui/button";
import { Notice } from "../components/ui/notice";
import DeleteWorkspaceModal from "../components/workspace/DeleteWorkspaceModal";
import WorkspaceInviteCodeCard from "../components/workspace/WorkspaceInviteCodeCard";
import WorkspaceSettingsTabs from "../components/workspace/WorkspaceSettingsTabs";
import { useAuth } from "../context/AuthContext";
import {
  useWorkspace,
  type AppRole,
  type EmployeePerformanceVisibility,
  type RetentionDays,
} from "../context/WorkspaceContext";
import { requestApi } from "../lib/api";
import { isSupabaseConfigured, supabase } from "../lib/supabase";
import { canAdministerWorkspace } from "../lib/workspaceRoles";

interface WorkspaceDetailPayload {
  id: string;
  name: string;
  retention_days: number;
  employee_performance_visibility: EmployeePerformanceVisibility;
  created_at?: string | null;
  updated_at?: string | null;
  role: AppRole;
}

interface TransferCandidate {
  userId: string;
  displayName: string;
  email: string;
  role: AppRole;
}

const RETENTION_OPTIONS: { value: RetentionDays; label: string }[] = [
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days (Default)" },
  { value: 180, label: "180 days" },
  { value: 365, label: "365 days" },
];

const PERFORMANCE_VISIBILITY_OPTIONS: { value: EmployeePerformanceVisibility; label: string }[] = [
  { value: "admins", label: "Owners and admins" },
  { value: "organisers", label: "Owners, admins, and organisers" },
  { value: "members", label: "All workspace members" },
];

const selectClass =
  "field h-10 w-full rounded-md border border-neutral-700 bg-neutral-950 px-3 text-sm text-white focus:border-white focus:outline-none transition-colors";

export default function WorkspaceSettings() {
  const { currentWorkspace } = useWorkspace();
  return <WorkspaceSettingsContent key={currentWorkspace?.id} />;
}

function WorkspaceSettingsContent() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const {
    currentWorkspace,
    currentRole,
    loading: workspaceLoading,
    updateWorkspace,
    transferOwnership,
    deleteWorkspace,
  } = useWorkspace();

  const workspaceId = currentWorkspace?.id;
  const isOwner = currentRole === "owner";
  const isAdmin = canAdministerWorkspace(currentRole);
  const isDemo = user?.id === "00000000-0000-0000-0000-000000000001";
  const initialPerformanceVisibility = isDemo
    ? currentWorkspace?.employee_performance_visibility ?? "organisers"
    : undefined;

  const initialRetention = ([30, 90, 180, 365].includes(
    Number(currentWorkspace?.retention_days)
  )
    ? Number(currentWorkspace?.retention_days)
    : 90) as RetentionDays;

  const [name, setName] = useState(currentWorkspace?.name ?? "");
  const [savedName, setSavedName] = useState(currentWorkspace?.name ?? "");
  const [retentionDays, setRetentionDays] = useState<RetentionDays>(initialRetention);
  const [savedRetentionDays, setSavedRetentionDays] = useState<RetentionDays>(initialRetention);
  const [performanceVisibility, setPerformanceVisibility] = useState(initialPerformanceVisibility);
  const [savedPerformanceVisibility, setSavedPerformanceVisibility] = useState(initialPerformanceVisibility);

  const [detailsLoading, setDetailsLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [generalNotice, setGeneralNotice] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);

  const [copiedId, setCopiedId] = useState(false);

  // Ownership transfer state
  const [candidates, setCandidates] = useState<TransferCandidate[]>([]);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [selectedNewOwnerId, setSelectedNewOwnerId] = useState("");
  const [transferring, setTransferring] = useState(false);
  const [dangerNotice, setDangerNotice] = useState<{
    tone: "success" | "error";
    text: string;
  } | null>(null);

  // Delete modal state
  const [showDeleteModal, setShowDeleteModal] = useState(false);

  useEffect(() => {
    if (!workspaceId) {
      return;
    }

    if (isDemo || !isSupabaseConfigured) {
      return;
    }

    let active = true;
    Promise.resolve()
      .then(() => {
        if (active) setDetailsLoading(true);
        return requestApi<WorkspaceDetailPayload>(`/api/workspaces/${workspaceId}`);
      })
      .then((detail) => {
        if (!active || !detail) return;
        const normalizedRetention = ([30, 90, 180, 365].includes(detail.retention_days)
          ? detail.retention_days
          : 90) as RetentionDays;
        setName(detail.name);
        setSavedName(detail.name);
        setRetentionDays(normalizedRetention);
        setSavedRetentionDays(normalizedRetention);
        setPerformanceVisibility(detail.employee_performance_visibility);
        setSavedPerformanceVisibility(detail.employee_performance_visibility);
      })
      .catch(() => {
        // Fallback to WorkspaceContext values already applied on mount
      })
      .finally(() => {
        if (active) setDetailsLoading(false);
      });

    return () => {
      active = false;
    };
  }, [workspaceId, isDemo, user?.id]);

  // Load eligible members for ownership transfer when user is owner
  useEffect(() => {
    if (!workspaceId || !isOwner) {
      return;
    }

    if (user?.id === "00000000-0000-0000-0000-000000000001" || !isSupabaseConfigured) {
      let active = true;
      Promise.resolve().then(() => {
        if (!active) return;
        const demoCandidates: TransferCandidate[] = [
          {
            userId: "demo-user-2",
            displayName: "Manali Malani",
            email: "manali.malani@actionpulse.io",
            role: "organiser",
          },
          {
            userId: "demo-user-3",
            displayName: "Krishna Parmar",
            email: "krishna.parmar@actionpulse.io",
            role: "member",
          },
        ];
        setCandidates(demoCandidates);
        setSelectedNewOwnerId((prev) => prev || demoCandidates[0].userId);
      });
      return () => {
        active = false;
      };
    }

    let active = true;

    (async () => {
      setCandidatesLoading(true);
      try {
        const { data: memberRows, error: memberErr } = await supabase
          .from("workspace_members")
          .select("user_id, role")
          .eq("workspace_id", workspaceId)
          .neq("user_id", user?.id || "");

        if (memberErr) throw memberErr;
        const rows = memberRows || [];
        const userIds = rows.map((r) => r.user_id);

        const profileMap = new Map<
          string,
          { display_name: string | null; email: string | null }
        >();
        if (userIds.length > 0) {
          const { data: profiles } = await supabase
            .from("profiles")
            .select("id, display_name, email")
            .in("id", userIds);
          (profiles || []).forEach((p) =>
            profileMap.set(p.id, { display_name: p.display_name, email: p.email })
          );
        }

        if (!active) return;

        const mapped: TransferCandidate[] = rows
          .filter((r) => r.role !== "owner")
          .map((r) => {
            const prof = profileMap.get(r.user_id);
            const email = prof?.email?.trim() || "";
            const displayName =
              prof?.display_name?.trim() ||
              (email ? email.split("@")[0] : "Workspace Member");
            return {
              userId: r.user_id,
              displayName,
              email,
              role: r.role as AppRole,
            };
          });

        setCandidates(mapped);
        setSelectedNewOwnerId((prev) =>
          mapped.some((c) => c.userId === prev) ? prev : mapped[0]?.userId ?? ""
        );
      } catch (err) {
        console.warn("Could not load workspace transfer candidates:", err);
        if (active) setCandidates([]);
      } finally {
        if (active) setCandidatesLoading(false);
      }
    })();

    return () => {
      active = false;
    };
  }, [workspaceId, isOwner, user?.id]);

  const trimmedName = name.trim();
  const performanceVisibilityChanged = performanceVisibility !== savedPerformanceVisibility;
  const hasChanges =
    trimmedName !== savedName.trim() || retentionDays !== savedRetentionDays || performanceVisibilityChanged;

  const handleSaveGeneral = async (event: FormEvent) => {
    event.preventDefault();
    if (!workspaceId || !isAdmin || !hasChanges || detailsLoading || saving) return;

    if (!trimmedName || trimmedName.length > 120) {
      setGeneralNotice({
        tone: "error",
        text: "Workspace name must be between 1 and 120 characters.",
      });
      return;
    }

    setSaving(true);
    setGeneralNotice(null);

    try {
      const updated = await updateWorkspace(workspaceId, {
        ...(trimmedName !== savedName.trim() ? { name: trimmedName } : {}),
        ...(retentionDays !== savedRetentionDays ? { retention_days: retentionDays } : {}),
        ...(performanceVisibilityChanged ? { employee_performance_visibility: performanceVisibility } : {}),
      });
      setName(updated.name);
      setSavedName(updated.name);
      const nextRetention = ([30, 90, 180, 365].includes(
        Number(updated.retention_days)
      )
        ? Number(updated.retention_days)
        : retentionDays) as RetentionDays;
      setRetentionDays(nextRetention);
      setSavedRetentionDays(nextRetention);
      const nextPerformanceVisibility = updated.employee_performance_visibility ?? performanceVisibility;
      setPerformanceVisibility(nextPerformanceVisibility);
      setSavedPerformanceVisibility(nextPerformanceVisibility);
      setGeneralNotice({
        tone: "success",
        text: "Workspace settings saved.",
      });
    } catch (err) {
      setGeneralNotice({
        tone: "error",
        text:
          err instanceof Error ? err.message : "Failed to save workspace settings.",
      });
    } finally {
      setSaving(false);
    }
  };

  const handleCopyWorkspaceId = () => {
    if (!workspaceId) return;
    navigator.clipboard.writeText(workspaceId);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 2000);
  };

  const handleTransferOwnership = async () => {
    if (!workspaceId || !isOwner || !selectedNewOwnerId) return;
    const candidate = candidates.find((c) => c.userId === selectedNewOwnerId);
    if (!candidate) return;

    const confirmed = window.confirm(
      `Transfer ownership of "${currentWorkspace?.name}" to ${candidate.displayName}? You will become an Admin and will no longer be able to delete this workspace.`
    );
    if (!confirmed) return;

    setTransferring(true);
    setDangerNotice(null);

    try {
      await transferOwnership(workspaceId, selectedNewOwnerId);
      setDangerNotice({
        tone: "success",
        text: `Ownership transferred to ${candidate.displayName}. Your role is now Admin.`,
      });
    } catch (err) {
      setDangerNotice({
        tone: "error",
        text:
          err instanceof Error ? err.message : "Failed to transfer ownership.",
      });
    } finally {
      setTransferring(false);
    }
  };

  const handleDeleteWorkspace = async (confirmName: string) => {
    if (!workspaceId || !isOwner) return;
    await deleteWorkspace(workspaceId, confirmName);
    navigate("/workspaces", { replace: true });
  };

  if (workspaceLoading) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center gap-2 text-sm text-neutral-400">
        <Loader2 className="size-4 animate-spin" />
        Loading workspace settings…
      </div>
    );
  }

  if (!currentWorkspace || !workspaceId) {
    return (
      <div className="mx-auto max-w-4xl p-4 sm:p-6 lg:p-8">
        <div className="panel p-8 text-center">
          <Building2 className="mx-auto size-8 text-neutral-500" />
          <h2 className="mt-4 text-lg font-medium text-white">No workspace selected</h2>
          <p className="mt-1 text-sm text-neutral-400">
            Select or create a workspace from the sidebar to manage its settings.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-4 text-white sm:p-6 lg:p-8">
      <header className="space-y-4">
        <div>
          <h1 className="text-2xl font-medium tracking-tight text-white">
            Workspace Settings
          </h1>
          <p className="mt-1 text-sm text-neutral-400">
            Manage general settings, data retention, ownership, and deletion for{" "}
            <span className="font-medium text-neutral-200">{currentWorkspace.name}</span>.
          </p>
        </div>
        <WorkspaceSettingsTabs />
      </header>

      {/* General Settings Card */}
      <section className="panel p-6">
        <div className="flex items-center justify-between gap-3 border-b border-white/10 pb-4">
          <div className="flex items-center gap-3">
            <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
              <Building2 className="size-4" />
            </div>
            <div>
              <h2 className="text-base font-medium text-white">General Settings</h2>
              <p className="text-xs text-neutral-400">
                Manage your workspace name, retention preference, and employee performance visibility.
              </p>
            </div>
          </div>
          {detailsLoading && (
            <Loader2 className="size-4 animate-spin text-neutral-400" />
          )}
        </div>

        <form onSubmit={handleSaveGeneral} className="mt-6 space-y-5">
          {generalNotice && (
            <Notice tone={generalNotice.tone}>{generalNotice.text}</Notice>
          )}

          {!isAdmin && (
            <div className="flex items-center gap-2.5 rounded-lg border border-white/10 bg-white/[0.02] p-3.5 text-xs text-neutral-300">
              <ShieldAlert className="size-4 shrink-0 text-neutral-400" />
              <span>
                Only workspace owners and admins can modify workspace settings.
              </span>
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="ws-settings-name" className="field-label">
                Workspace Name
              </label>
              <input
                id="ws-settings-name"
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={120}
                disabled={!isAdmin || saving || detailsLoading}
                placeholder="e.g. ActionPulse Engineering"
                className="field mt-1.5"
              />
            </div>

            <div>
              <label htmlFor="ws-settings-retention" className="field-label">
                Retention Preference (Enforcement Pending)
              </label>
              <select
                id="ws-settings-retention"
                value={retentionDays}
                onChange={(e) =>
                  setRetentionDays(Number(e.target.value) as RetentionDays)
                }
                disabled={!isAdmin || saving || detailsLoading}
                className={`${selectClass} mt-1.5`}
              >
                {RETENTION_OPTIONS.map((opt) => (
                  <option
                    key={opt.value}
                    value={opt.value}
                    className="dashboard-surface bg-[#121217] text-white"
                  >
                    {opt.label}
                  </option>
                ))}
              </select>
              <p className="mt-1.5 text-xs text-neutral-400">
                Saved workspace preference only. Automated retention cleanup is not yet active.
              </p>
            </div>

            <div>
              <label htmlFor="ws-settings-performance-visibility" className="field-label">
                Employee Performance Visibility
              </label>
              <select
                id="ws-settings-performance-visibility"
                aria-describedby="ws-settings-performance-help"
                value={performanceVisibility ?? ""}
                onChange={(e) => setPerformanceVisibility(e.target.value as EmployeePerformanceVisibility)}
                disabled={!isAdmin || saving || detailsLoading || performanceVisibility === undefined}
                className={`${selectClass} mt-1.5`}
              >
                {performanceVisibility === undefined && (
                  <option value="">{detailsLoading ? "Loading…" : "Setting unavailable"}</option>
                )}
                {PERFORMANCE_VISIBILITY_OPTIONS.map(({ value, label }) => (
                  <option key={value} value={value} className="dashboard-surface bg-[#121217] text-white">
                    {label}
                  </option>
                ))}
              </select>
              <p id="ws-settings-performance-help" className="mt-1.5 text-xs text-neutral-400">
                Controls who can see individual scorecards under Team workload in Analytics.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 border-t border-white/10 pt-4">
            <div className="flex flex-wrap items-center gap-6">
              <div>
                <p className="text-xs text-neutral-400">Workspace ID</p>
                <div className="mt-1 flex items-center gap-2">
                  <span className="font-mono text-xs text-neutral-200">
                    {workspaceId}
                  </span>
                  <button
                    type="button"
                    onClick={handleCopyWorkspaceId}
                    className="inline-flex items-center gap-1 rounded border border-white/10 px-2 py-0.5 text-xs text-neutral-300 hover:border-white/25 hover:text-white transition-colors"
                    aria-label="Copy Workspace ID"
                  >
                    {copiedId ? (
                      <>
                        <Check className="size-3 text-emerald-400" />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="size-3" />
                        Copy
                      </>
                    )}
                  </button>
                </div>
              </div>

              <div>
                <p className="text-xs text-neutral-400">Your Role</p>
                <span className="mt-1 inline-block rounded bg-white/10 px-2.5 py-0.5 text-xs font-medium capitalize text-neutral-200">
                  {currentRole || "member"}
                </span>
              </div>
            </div>

            {isAdmin && (
              <Button
                type="submit"
                disabled={saving || detailsLoading || !hasChanges || !trimmedName}
                className="gap-2"
              >
                {saving && <Loader2 className="size-4 animate-spin" />}
                {saving ? "Saving…" : "Save Changes"}
              </Button>
            )}
          </div>
        </form>
      </section>

      {/* Workspace Invitation Code Card */}
      <WorkspaceInviteCodeCard
        workspaceId={workspaceId}
        workspaceName={currentWorkspace.name}
        isAdmin={isAdmin}
      />

      {/* Danger Zone Card */}
      <section className="panel border-rose-500/30 p-6">
        <div className="flex items-center gap-3 border-b border-rose-500/20 pb-4">
          <div className="grid size-9 place-items-center rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-300">
            <AlertTriangle className="size-4" />
          </div>
          <div>
            <h2 className="text-base font-medium text-rose-300">Danger Zone</h2>
            <p className="text-xs text-neutral-400">
              High-impact workspace actions restricted to the workspace owner.
            </p>
          </div>
        </div>

        <div className="mt-5 space-y-5">
          {dangerNotice && (
            <Notice tone={dangerNotice.tone}>{dangerNotice.text}</Notice>
          )}

          {!isOwner ? (
            <div className="flex items-center gap-2.5 rounded-lg border border-white/10 bg-white/[0.02] p-4 text-sm text-neutral-300">
              <ShieldAlert className="size-4 shrink-0 text-neutral-400" />
              <span>
                Only the workspace owner can transfer ownership or permanently delete this workspace.
              </span>
            </div>
          ) : (
            <>
              {/* Transfer Ownership Row */}
              <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="max-w-md">
                  <h3 className="text-sm font-medium text-white">
                    Transfer Workspace Ownership
                  </h3>
                  <p className="mt-1 text-xs text-neutral-400">
                    Transfer full owner privileges to another member. You will become an Admin.
                  </p>
                </div>

                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                  <select
                    aria-label="Select new workspace owner"
                    value={selectedNewOwnerId}
                    onChange={(e) => setSelectedNewOwnerId(e.target.value)}
                    disabled={candidatesLoading || transferring || candidates.length === 0}
                    className={`${selectClass} sm:w-52`}
                  >
                    {candidates.length === 0 ? (
                      <option value="">
                        {candidatesLoading ? "Loading members…" : "No eligible members"}
                      </option>
                    ) : (
                      candidates.map((c) => (
                        <option
                          key={c.userId}
                          value={c.userId}
                          className="dashboard-surface bg-[#121217] text-white"
                        >
                          {c.displayName} ({c.role})
                        </option>
                      ))
                    )}
                  </select>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={handleTransferOwnership}
                    disabled={
                      transferring || candidatesLoading || !selectedNewOwnerId
                    }
                    className="gap-2 whitespace-nowrap"
                  >
                    {transferring ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <UserCheck className="size-4" />
                    )}
                    Transfer Ownership
                  </Button>
                </div>
              </div>

              <div className="border-t border-white/10" />

              {/* Delete Workspace Row */}
              <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="max-w-md">
                  <h3 className="text-sm font-medium text-white">
                    Delete Workspace
                  </h3>
                  <p className="mt-1 text-xs text-neutral-400">
                    Permanently delete this workspace, including all meetings,
                    transcripts, tasks, and chat channels. This cannot be undone.
                  </p>
                </div>

                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setShowDeleteModal(true)}
                  className="gap-2 self-start whitespace-nowrap border border-rose-500/40 bg-rose-500/15 text-rose-200 hover:bg-rose-500/25 sm:self-center"
                >
                  <Trash2 className="size-4" />
                  Delete Workspace
                </Button>
              </div>
            </>
          )}
        </div>
      </section>

      <DeleteWorkspaceModal
        isOpen={showDeleteModal}
        workspaceName={currentWorkspace.name}
        onClose={() => setShowDeleteModal(false)}
        onConfirmDelete={handleDeleteWorkspace}
      />
    </div>
  );
}
