import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Building2, KeyRound, LoaderCircle, LogOut, Plus } from "lucide-react";

import Brand from "../components/layout/Brand";
import { Button } from "../components/ui/button";
import { DotMatrixBackground } from "../components/ui/dot-matrix-background";
import CreateWorkspaceModal from "../components/workspace/CreateWorkspaceModal";
import JoinWorkspaceModal from "../components/workspace/JoinWorkspaceModal";
import { useAuth } from "../context/AuthContext";
import { useWorkspace, type Workspace } from "../context/WorkspaceContext";
import { workspaceGradient } from "../lib/workspaceGradient";

interface LocationState {
  from?: string;
}

/**
 * Slack-style post-login workspace selector.
 * Shown after authentication whenever no active workspace is selected in this browser.
 */
export default function SelectWorkspace() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, signOut } = useAuth();
  const { workspaces, currentWorkspace, loading, switchWorkspace } = useWorkspace();

  const [showCreate, setShowCreate] = useState(false);
  const [showJoin, setShowJoin] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const state = location.state as LocationState | null;
  const rawFrom = state?.from;
  const fromPath = rawFrom ? rawFrom.split(/[?#]/)[0] : "";
  const destination =
    rawFrom &&
    rawFrom.startsWith("/") &&
    !rawFrom.startsWith("//") &&
    fromPath !== "/workspaces" &&
    fromPath !== "/login"
      ? rawFrom
      : "/dashboard";

  const handleSelectWorkspace = (workspace: Workspace) => {
    switchWorkspace(workspace.id);
    navigate(destination, { replace: true });
  };

  const handleSignOut = async () => {
    setSigningOut(true);
    try {
      await signOut();
      navigate("/login", { replace: true });
    } finally {
      setSigningOut(false);
    }
  };

  return (
    <div className="relative isolate flex min-h-screen flex-col overflow-hidden bg-black px-4 text-white sm:px-6 lg:px-8">
      {/* WebGL Dot canvas background matching Login & Signup */}
      <DotMatrixBackground />

      <header className="relative z-10 mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-4">
        <Brand to="/" />

        <div className="flex items-center gap-3">
          {user?.email && (
            <span className="hidden rounded-md border border-[#2a2a2e] bg-[#121212]/90 px-2.5 py-1 text-xs text-neutral-300 backdrop-blur-sm sm:inline-block">
              {user.email}
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={handleSignOut}
            disabled={signingOut}
            className="gap-1.5 text-neutral-400 hover:bg-white/10 hover:text-white"
          >
            <LogOut className="size-3.5" />
            {signingOut ? "Signing out…" : "Sign out"}
          </Button>
        </div>
      </header>

      <main className="relative z-10 flex flex-1 items-center justify-center py-12">
        <div className={`w-full ${!loading && workspaces.length === 0 ? "max-w-2xl" : "max-w-md"}`}>
          <div className="mb-8 text-center">
            <p className="eyebrow text-neutral-400">Workspaces</p>
            <h1 className="mt-3 text-3xl font-semibold tracking-tight text-white">
              {!loading && workspaces.length === 0 ? "Get started with a workspace" : "Choose a workspace"}
            </h1>
            <p className="mt-2 text-sm text-neutral-400">
              {user?.email ? (
                <>
                  Signed in as <span className="text-neutral-200">{user.email}</span>.{" "}
                  {!loading && workspaces.length === 0
                    ? "Create a new workspace or join your team using an invitation code."
                    : "Pick a workspace to launch ActionPulse."}
                </>
              ) : !loading && workspaces.length === 0 ? (
                "Create a new workspace or join your team using an invitation code."
              ) : (
                "Pick a workspace to launch ActionPulse."
              )}
            </p>
          </div>

          {loading ? (
            <div className="overflow-hidden rounded-xl border border-[#222] bg-[#121212]/95 shadow-[0_10px_40px_rgba(0,0,0,0.8)] backdrop-blur-md">
              <div className="flex items-center justify-center gap-3 px-6 py-12 text-sm text-neutral-400">
                <LoaderCircle className="size-4 animate-spin" />
                Loading your workspaces…
              </div>
            </div>
          ) : workspaces.length === 0 ? (
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col justify-between rounded-xl border border-[#222] bg-[#121212]/95 p-6 shadow-[0_10px_40px_rgba(0,0,0,0.8)] backdrop-blur-md transition-colors hover:border-[#333]">
                <div>
                  <span className="grid size-11 place-items-center rounded-lg border border-[#333] bg-[#0a0a0c] text-white">
                    <Building2 className="size-5" />
                  </span>
                  <h2 className="mt-4 text-lg font-medium tracking-tight text-white">
                    Create a new workspace
                  </h2>
                  <p className="mt-1.5 text-sm text-neutral-400">
                    Set up a dedicated workspace for your team, manage meetings, and invite collaborators.
                  </p>
                </div>
                <Button className="mt-6 w-full gap-2" onClick={() => setShowCreate(true)}>
                  <Plus className="size-4" />
                  Create workspace
                </Button>
              </div>

              <div className="flex flex-col justify-between rounded-xl border border-[#222] bg-[#121212]/95 p-6 shadow-[0_10px_40px_rgba(0,0,0,0.8)] backdrop-blur-md transition-colors hover:border-[#333]">
                <div>
                  <span className="grid size-11 place-items-center rounded-lg border border-indigo-500/30 bg-indigo-500/10 text-indigo-300">
                    <KeyRound className="size-5" />
                  </span>
                  <h2 className="mt-4 text-lg font-medium tracking-tight text-white">
                    Join an existing workspace
                  </h2>
                  <p className="mt-1.5 text-sm text-neutral-400">
                    Have a workspace invitation code? Enter it to join your team right away.
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  className="mt-6 w-full gap-2 border-[#333] bg-[#0a0a0c] text-neutral-100 hover:border-white/30 hover:bg-white/[0.08] hover:text-white"
                  onClick={() => setShowJoin(true)}
                >
                  <KeyRound className="size-4" />
                  Join Workspace
                </Button>
              </div>
            </div>
          ) : (
            <div className="overflow-hidden rounded-xl border border-[#222] bg-[#121212]/95 shadow-[0_10px_40px_rgba(0,0,0,0.8)] backdrop-blur-md">
              <ul className="divide-y divide-[#222]" aria-label="Your workspaces">
                {workspaces.map((ws) => {
                  const isCurrent = currentWorkspace?.id === ws.id;
                  return (
                    <li key={ws.id}>
                      <button
                        type="button"
                        onClick={() => handleSelectWorkspace(ws)}
                        className="group flex w-full items-center gap-3.5 px-5 py-4 text-left transition-colors hover:bg-white/[0.04] focus-visible:bg-white/[0.05] focus-visible:outline-none"
                      >
                        <span
                          className={`grid size-10 shrink-0 place-items-center rounded-lg bg-gradient-to-br text-sm font-semibold text-white shadow-sm ${workspaceGradient(ws.name)}`}
                        >
                          {ws.name.charAt(0).toUpperCase()}
                        </span>

                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-2">
                            <span className="truncate text-sm font-semibold text-white">
                              {ws.name}
                            </span>
                            {isCurrent && (
                              <span className="rounded border border-[#333] bg-[#1a1a1f] px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider text-neutral-300">
                                Current
                              </span>
                            )}
                          </span>
                          <span className="mt-0.5 block text-xs capitalize text-neutral-400">
                            {ws.role ?? "member"}
                          </span>
                        </span>

                        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-[#333] bg-[#0a0a0c] px-3 py-1.5 text-xs font-medium text-neutral-200 transition-colors group-hover:border-white/30 group-hover:bg-white group-hover:text-black">
                          Launch
                          <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" />
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>

              <div className="grid gap-2 border-t border-[#222] bg-black/40 p-3 sm:grid-cols-2">
                <Button
                  type="button"
                  variant="outline"
                  className="w-full justify-center gap-2 border-[#333] bg-[#0a0a0c] text-neutral-200 hover:border-white/30 hover:bg-white/[0.08] hover:text-white"
                  onClick={() => setShowCreate(true)}
                >
                  <Plus className="size-4" />
                  Create workspace
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  className="w-full justify-center gap-2 border-[#333] bg-[#0a0a0c] text-neutral-200 hover:border-white/30 hover:bg-white/[0.08] hover:text-white"
                  onClick={() => setShowJoin(true)}
                >
                  <KeyRound className="size-4" />
                  Join Workspace
                </Button>
              </div>
            </div>
          )}

          <p className="mt-6 text-center text-sm text-neutral-400">
            Need to switch accounts?{" "}
            <button
              type="button"
              onClick={handleSignOut}
              disabled={signingOut}
              className="text-neutral-200 underline-offset-4 transition-colors hover:text-white hover:underline disabled:opacity-50"
            >
              Sign out
            </button>
          </p>
        </div>
      </main>

      <CreateWorkspaceModal
        isOpen={showCreate}
        onClose={() => setShowCreate(false)}
        onCreated={() => navigate(destination, { replace: true })}
      />

      <JoinWorkspaceModal
        isOpen={showJoin}
        onClose={() => setShowJoin(false)}
        onJoined={() => navigate(destination, { replace: true })}
      />
    </div>
  );
}
