import { useContext, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, Loader2 } from "lucide-react";

import { DashboardLightContext } from "../../context/DashboardThemeContext";
import { Button } from "../ui/button";
import { Notice } from "../ui/notice";

interface DeleteWorkspaceModalProps {
  isOpen: boolean;
  workspaceName: string;
  onClose: () => void;
  onConfirmDelete: (confirmName: string) => Promise<void>;
}

/** Confirmation dialog requiring exact workspace name entry before permanent deletion. */
export default function DeleteWorkspaceModal({
  isOpen,
  workspaceName,
  onClose,
  onConfirmDelete,
}: DeleteWorkspaceModalProps) {
  if (!isOpen) {
    return null;
  }

  return (
    <DeleteWorkspaceDialog
      key={workspaceName}
      workspaceName={workspaceName}
      onClose={onClose}
      onConfirmDelete={onConfirmDelete}
    />
  );
}

function DeleteWorkspaceDialog({
  workspaceName,
  onClose,
  onConfirmDelete,
}: Omit<DeleteWorkspaceModalProps, "isOpen">) {
  const light = useContext(DashboardLightContext);
  const [confirmInput, setConfirmInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const trimmedExpected = workspaceName.trim();
  const isMatch = confirmInput.trim() === trimmedExpected && trimmedExpected.length > 0;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!isMatch) {
      setError("Please type the exact workspace name to confirm deletion.");
      return;
    }

    setLoading(true);
    setError("");

    try {
      await onConfirmDelete(confirmInput.trim());
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to delete workspace."
      );
    } finally {
      setLoading(false);
    }
  };

  return createPortal(
    <div
      data-dashboard-theme={light ? "light" : "dark"}
      className="dashboard-scrim fixed inset-0 z-[100] flex items-center justify-center bg-black/80 px-4 backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !loading) {
          onClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-workspace-title"
        className="dashboard-surface w-full max-w-md rounded-xl border border-rose-500/30 bg-[#0e0e13] p-6 text-white shadow-2xl animate-in fade-in zoom-in-95 duration-150"
      >
        <div className="flex items-start gap-3">
          <div className="grid size-10 shrink-0 place-items-center rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-300">
            <AlertTriangle className="size-5" />
          </div>
          <div>
            <p className="eyebrow text-rose-300">Permanent action</p>
            <h2
              id="delete-workspace-title"
              className="mt-1 text-lg font-medium tracking-tight text-white"
            >
              Delete workspace
            </h2>
            <p className="mt-1.5 text-sm text-neutral-300">
              This will permanently delete{" "}
              <span className="font-semibold text-white">{workspaceName}</span>,
              including all meetings, transcripts, audio files, tasks, chat
              channels, and connected integrations.
            </p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          <div>
            <label htmlFor="delete-workspace-confirm" className="field-label">
              Type <span className="font-semibold text-white">{trimmedExpected}</span> to confirm
            </label>
            <input
              id="delete-workspace-confirm"
              type="text"
              value={confirmInput}
              onChange={(event) => setConfirmInput(event.target.value)}
              placeholder={trimmedExpected}
              disabled={loading}
              className="field mt-1.5"
              autoFocus
            />
          </div>

          {error && <Notice tone="error">{error}</Notice>}

          <div className="flex justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="ghost"
              onClick={onClose}
              disabled={loading}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="secondary"
              disabled={loading || !isMatch}
              className="gap-2 border border-rose-500/40 bg-rose-500/20 text-rose-200 hover:bg-rose-500/30"
            >
              {loading && <Loader2 className="size-4 animate-spin" />}
              {loading ? "Deleting…" : "Delete Workspace"}
            </Button>
          </div>
        </form>
      </div>
    </div>,
    document.body
  );
}
