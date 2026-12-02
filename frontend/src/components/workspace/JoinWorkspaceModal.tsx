import { useContext, useEffect, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { KeyRound, LoaderCircle, X } from "lucide-react";

import { DashboardLightContext } from "../../context/DashboardThemeContext";
import { useToast } from "../../context/ToastContext";
import { useWorkspace, type JoinWorkspaceResult } from "../../context/WorkspaceContext";
import {
  classifyInviteCodeError,
  normalizeInviteCode,
  validateInviteCodeInput,
} from "../../lib/workspaceInviteCode";
import { Button } from "../ui/button";
import { Notice } from "../ui/notice";

interface JoinWorkspaceModalProps {
  isOpen: boolean;
  onClose: () => void;
  onJoined?: (result: JoinWorkspaceResult) => void;
}

export default function JoinWorkspaceModal({
  isOpen,
  onClose,
  onJoined,
}: JoinWorkspaceModalProps) {
  const light = useContext(DashboardLightContext);
  const toast = useToast();
  const { joinWorkspaceByCode } = useWorkspace();

  const [code, setCode] = useState("");
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<{
    tone: "error" | "warning";
    text: string;
  } | null>(null);

  useEffect(() => {
    if (!isOpen) {
      setCode("");
      setNotice(null);
      setLoading(false);
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !loading) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, loading, onClose]);

  if (!isOpen) {
    return null;
  }

  const handleClose = () => {
    if (loading) return;
    onClose();
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setNotice(null);

    const normalized = normalizeInviteCode(code);
    const validationError = validateInviteCodeInput(normalized);
    if (validationError) {
      setNotice({ tone: "error", text: validationError });
      return;
    }

    setLoading(true);
    try {
      const result = await joinWorkspaceByCode(normalized);
      toast.success(`Joined "${result.workspaceName}" as a Team Member.`);
      setCode("");
      onClose();
      onJoined?.(result);
    } catch (err) {
      const classified = classifyInviteCodeError(err);
      if (classified.kind === "already_member") {
        setNotice({ tone: "warning", text: classified.message });
        toast.warning(classified.message);
      } else {
        setNotice({ tone: "error", text: classified.message });
        toast.error(classified.message);
      }
    } finally {
      setLoading(false);
    }
  };

  return createPortal(
    <div
      data-dashboard-theme={light ? "light" : "dark"}
      className="dashboard-scrim fixed inset-0 z-[100] flex items-center justify-center bg-black/80 px-4 backdrop-blur-sm"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !loading) {
          handleClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="join-workspace-title"
        className="dashboard-surface w-full max-w-md rounded-xl border border-white/15 bg-[#0e0e13] p-6 text-white shadow-2xl animate-in fade-in zoom-in-95 duration-150"
      >
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-lg border border-indigo-500/30 bg-indigo-500/15 text-indigo-300">
              <KeyRound className="size-4" />
            </span>
            <div>
              <p className="eyebrow">Invitation code</p>
              <h2
                id="join-workspace-title"
                className="mt-1 text-lg font-medium tracking-tight text-white"
              >
                Join workspace
              </h2>
              <p className="mt-1 text-sm text-neutral-400">
                Ask your workspace admin for the workspace code, then enter it below.
              </p>
            </div>
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={handleClose}
            disabled={loading}
            aria-label="Close dialog"
          >
            <X />
          </Button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="workspace-invite-code" className="field-label">
              Workspace invitation code
            </label>
            <input
              id="workspace-invite-code"
              type="text"
              value={code}
              onChange={(event) => {
                setCode(event.target.value.toUpperCase());
                if (notice) setNotice(null);
              }}
              placeholder="ACTION-7K9P2X"
              autoComplete="off"
              spellCheck={false}
              disabled={loading}
              maxLength={32}
              className="field font-mono uppercase tracking-wider"
              autoFocus
            />
            <p className="mt-1.5 text-xs text-neutral-500">
              You will join as a Team Member and can access the workspace immediately.
            </p>
          </div>

          {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}

          <div className="flex justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="ghost"
              onClick={handleClose}
              disabled={loading}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={loading || !code.trim()}
              className="gap-2"
            >
              {loading && <LoaderCircle className="size-4 animate-spin" />}
              {loading ? "Joining…" : "Join Workspace"}
            </Button>
          </div>
        </form>
      </div>
    </div>,
    document.body
  );
}
