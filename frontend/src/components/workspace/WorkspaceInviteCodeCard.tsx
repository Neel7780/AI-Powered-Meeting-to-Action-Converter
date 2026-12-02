import { useCallback, useEffect, useState } from "react";
import { Check, Copy, KeyRound, Lock, RefreshCw } from "lucide-react";

import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { isSupabaseConfigured, supabase } from "../../lib/supabase";
import { classifyInviteCodeError } from "../../lib/workspaceInviteCode";
import { Button } from "../ui/button";
import { Notice } from "../ui/notice";

interface WorkspaceInviteCodeCardProps {
  workspaceId: string;
  workspaceName: string;
  isAdmin: boolean;
}

export default function WorkspaceInviteCodeCard({
  workspaceId,
  workspaceName,
  isAdmin,
}: WorkspaceInviteCodeCardProps) {
  const { user } = useAuth();
  const toast = useToast();

  const [inviteCode, setInviteCode] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isLiveSession =
    isSupabaseConfigured &&
    Boolean(user?.id) &&
    user?.id !== "00000000-0000-0000-0000-000000000001";

  const loadInviteCode = useCallback(async () => {
    if (!workspaceId || !isAdmin || !isLiveSession) {
      setInviteCode(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const { data, error: rpcErr } = await supabase.rpc(
        "get_workspace_invite_code",
        { p_workspace_id: workspaceId }
      );

      if (rpcErr) {
        throw rpcErr;
      }

      setInviteCode(typeof data === "string" ? data : null);
    } catch (err) {
      const classified = classifyInviteCodeError(err);
      setError(classified.message);
      setInviteCode(null);
    } finally {
      setLoading(false);
    }
  }, [workspaceId, isAdmin, isLiveSession]);

  useEffect(() => {
    void loadInviteCode();
  }, [loadInviteCode]);

  const handleCopy = async () => {
    if (!inviteCode) return;
    try {
      await navigator.clipboard.writeText(inviteCode);
      setCopied(true);
      toast.success("Workspace invitation code copied to clipboard.");
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Unable to copy to clipboard. Please copy the code manually.");
    }
  };

  const handleRegenerate = async () => {
    if (!workspaceId || !isAdmin || !isLiveSession) {
      toast.error("Only workspace owners and administrators can regenerate invitation codes.");
      return;
    }

    const confirmed = window.confirm(
      `Regenerate the invitation code for "${workspaceName}"?\n\nThe current code will stop working immediately.`
    );
    if (!confirmed) return;

    setRegenerating(true);
    setError(null);

    try {
      const { data, error: rpcErr } = await supabase.rpc(
        "regenerate_workspace_invite_code",
        { p_workspace_id: workspaceId }
      );

      if (rpcErr) {
        throw rpcErr;
      }

      if (typeof data === "string" && data.trim()) {
        setInviteCode(data.trim());
        setCopied(false);
        toast.success("Invitation code regenerated. The old code is now invalid.");
      } else {
        throw new Error("Server did not return a new invitation code.");
      }
    } catch (err) {
      const classified = classifyInviteCodeError(err);
      setError(classified.message);
      toast.error(classified.message);
    } finally {
      setRegenerating(false);
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel p-5" aria-labelledby="workspace-code-heading">
        <div className="flex items-start gap-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-lg border border-white/10 bg-white/5 text-neutral-400">
            <Lock className="size-4" />
          </span>
          <div>
            <h2 id="workspace-code-heading" className="text-sm font-medium text-white">
              Workspace Invitation Code
            </h2>
            <p className="mt-1 text-xs text-neutral-400">
              Only workspace owners and administrators can view, copy, or regenerate the invitation code for{" "}
              <span className="font-medium text-neutral-200">{workspaceName}</span>.
            </p>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="panel p-5" aria-labelledby="workspace-code-heading">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-lg border border-indigo-500/30 bg-indigo-500/10 text-indigo-300">
            <KeyRound className="size-4" />
          </span>
          <div>
            <div className="flex items-center gap-2">
              <h2 id="workspace-code-heading" className="text-sm font-medium text-white">
                Workspace Invitation Code
              </h2>
              <span className="rounded border border-indigo-500/25 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-indigo-300">
                Admin Only
              </span>
            </div>
            <p className="mt-1 text-xs text-neutral-400">
              Share this code so teammates can join <span className="font-medium text-neutral-200">{workspaceName}</span> as Team Members. Regenerating invalidates the old code immediately.
            </p>
          </div>
        </div>

        {isLiveSession ? (
          <div className="flex flex-wrap items-center gap-2.5 sm:shrink-0">
            <div className="flex h-9 min-w-[164px] items-center justify-center rounded-lg border border-white/15 bg-black/40 px-3.5 font-mono text-sm font-semibold tracking-widest text-white select-all">
              {loading ? (
                <span className="text-xs font-normal tracking-normal text-neutral-400">
                  Loading…
                </span>
              ) : inviteCode ? (
                inviteCode
              ) : (
                <span className="text-xs font-normal tracking-normal text-neutral-500">
                  Unavailable
                </span>
              )}
            </div>

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleCopy}
              disabled={loading || regenerating || !inviteCode}
              className="gap-1.5"
            >
              {copied ? (
                <>
                  <Check className="size-3.5 text-emerald-400" />
                  <span>Copied</span>
                </>
              ) : (
                <>
                  <Copy className="size-3.5" />
                  <span>Copy Code</span>
                </>
              )}
            </Button>

            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleRegenerate}
              disabled={loading || regenerating}
              className="gap-1.5"
            >
              <RefreshCw className={`size-3.5 ${regenerating ? "animate-spin" : ""}`} />
              <span>{regenerating ? "Regenerating…" : "Regenerate"}</span>
            </Button>
          </div>
        ) : (
          <p className="text-xs text-neutral-400">
            Connect a live Supabase session to manage invitation codes.
          </p>
        )}
      </div>

      {error && (
        <div className="mt-3">
          <Notice tone="error">{error}</Notice>
        </div>
      )}
    </section>
  );
}
