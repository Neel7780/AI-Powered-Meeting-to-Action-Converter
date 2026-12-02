import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import { isSupabaseConfigured, supabase } from "../lib/supabase";
import { requestApi } from "../lib/api";
import {
  classifyInviteCodeError,
  classifyInviteCodeResult,
  normalizeInviteCode,
  validateInviteCodeInput,
  WorkspaceInviteCodeError,
  type JoinCodeRpcPayload,
} from "../lib/workspaceInviteCode";
import { useAuth } from "./AuthContext";

export type AppRole = "owner" | "admin" | "organiser" | "member";
export type RetentionDays = 30 | 90 | 180 | 365;
export type EmployeePerformanceVisibility = "admins" | "organisers" | "members";

interface WorkspaceUpdates {
  name?: string;
  retention_days?: RetentionDays;
  employee_performance_visibility?: EmployeePerformanceVisibility;
}

export interface Workspace {
  id: string;
  name: string;
  retention_days?: number;
  employee_performance_visibility?: EmployeePerformanceVisibility;
  role?: AppRole;
}

export interface JoinWorkspaceResult {
  workspaceId: string;
  workspaceName: string;
  role: AppRole;
}

interface WorkspaceMembership {
  role: AppRole;
  workspace: Workspace | Workspace[] | null;
}

interface WorkspaceContextType {
  workspaces: Workspace[];
  currentWorkspace: Workspace | null;
  currentRole: AppRole | null;
  loading: boolean;
  switchWorkspace: (workspaceId: string) => void;
  clearWorkspace: () => void;
  refreshWorkspaces: () => Promise<void>;
  createWorkspace: (name: string) => Promise<void>;
  joinWorkspaceByCode: (inviteCode: string) => Promise<JoinWorkspaceResult>;
  updateWorkspace: (
    workspaceId: string,
    updates: WorkspaceUpdates
  ) => Promise<Workspace>;
  transferOwnership: (workspaceId: string, newOwnerId: string) => Promise<void>;
  deleteWorkspace: (workspaceId: string, confirmName: string) => Promise<void>;
}

const WorkspaceContext = createContext<
  WorkspaceContextType | undefined
>(undefined);

interface WorkspaceProviderProps {
  children: ReactNode;
}

const DEFAULT_DEMO_WORKSPACE: Workspace = {
  id: "00000000-0000-0000-0000-000000000002",
  name: "ActionPulse Engineering Workspace",
  retention_days: 90,
  role: "owner",
};

function persistActiveWorkspace(workspace: Workspace | null, role: AppRole | null) {
  if (workspace) {
    localStorage.setItem("currentWorkspaceId", workspace.id);
    localStorage.setItem("currentWorkspaceName", workspace.name || "");
    if (role) {
      localStorage.setItem("currentWorkspaceRole", role);
    } else {
      localStorage.removeItem("currentWorkspaceRole");
    }
    window.dispatchEvent(
      new CustomEvent("actionpulse:workspace-changed", {
        detail: {
          workspaceId: workspace.id,
          workspaceName: workspace.name || "",
          role: role || "",
        },
      })
    );
    return;
  }

  localStorage.removeItem("currentWorkspaceId");
  localStorage.removeItem("currentWorkspaceName");
  localStorage.removeItem("currentWorkspaceRole");
  window.dispatchEvent(
    new CustomEvent("actionpulse:workspace-changed", {
      detail: { workspaceId: "", workspaceName: "", role: "" },
    })
  );
}

export function WorkspaceProvider({
  children,
}: WorkspaceProviderProps) {
  const { user, loading: authLoading } = useAuth();

  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [currentWorkspace, setCurrentWorkspace] =
    useState<Workspace | null>(null);

  const [currentRole, setCurrentRole] =
    useState<AppRole | null>(null);

  const [loading, setLoading] = useState(true);
  const [loadedUserId, setLoadedUserId] = useState<string | null>(null);

  const refreshWorkspaces = useCallback(async () => {
    if (!user) {
      setWorkspaces([]);
      setCurrentWorkspace(null);
      setCurrentRole(null);
      setLoadedUserId(null);
      setLoading(false);
      return;
    }

    // Dev test user gets demo workspace list (with local dev persistence, no auto-select fallback)
    if (user.id === "00000000-0000-0000-0000-000000000001") {
      const storedDev = localStorage.getItem("actionpulse_dev_workspaces");
      let devWorkspaces: Workspace[] = [DEFAULT_DEMO_WORKSPACE];
      if (storedDev) {
        try {
          devWorkspaces = (JSON.parse(storedDev) as Workspace[]).map((w) => ({
            ...w,
            role: w.role ?? "owner",
          }));
        } catch {
          // ignore corrupted data
        }
      }
      setWorkspaces(devWorkspaces);

      if (devWorkspaces.length === 0) {
        setCurrentWorkspace(null);
        setCurrentRole(null);
        persistActiveWorkspace(null, null);
        setLoadedUserId(user.id);
        setLoading(false);
        return;
      }

      const savedWorkspaceId = localStorage.getItem("currentWorkspaceId");
      const selected =
        devWorkspaces.find((w) => w.id === savedWorkspaceId) ?? null;

      const nextRole = selected ? (selected.role ?? "owner") : null;
      setCurrentWorkspace(selected);
      setCurrentRole(nextRole);
      persistActiveWorkspace(selected, nextRole);
      setLoadedUserId(user.id);
      setLoading(false);
      return;
    }

    setLoading(true);

    try {
      const { data, error } = await supabase
        .from("workspace_members")
        .select(
          `
          role,
          workspace:workspaces (
            id,
            name,
            retention_days
          )
        `
        )
        .eq("user_id", user.id);

      if (error) {
        throw error;
      }

      const memberships =
        (data as WorkspaceMembership[]) || [];

      const loadedWorkspaces: Workspace[] = [];

      memberships.forEach((membership) => {
        if (!membership.workspace) {
          return;
        }

        if (Array.isArray(membership.workspace)) {
          membership.workspace.forEach((ws) => {
            loadedWorkspaces.push({ ...ws, role: membership.role });
          });
        } else {
          loadedWorkspaces.push({ ...membership.workspace, role: membership.role });
        }
      });

      setWorkspaces(loadedWorkspaces);

      const savedWorkspaceId = localStorage.getItem("currentWorkspaceId");
      const selectedWorkspace =
        loadedWorkspaces.find(
          (workspace) => workspace.id === savedWorkspaceId
        ) ?? null;

      if (!selectedWorkspace) {
        setCurrentWorkspace(null);
        setCurrentRole(null);
        persistActiveWorkspace(null, null);
        return;
      }

      const nextRole = selectedWorkspace.role ?? null;
      setCurrentWorkspace(selectedWorkspace);
      setCurrentRole(nextRole);
      persistActiveWorkspace(selectedWorkspace, nextRole);
    } catch (error) {
      console.error("Failed to load workspaces from Supabase:", error);
      setWorkspaces([]);
      setCurrentWorkspace(null);
      setCurrentRole(null);
    } finally {
      setLoadedUserId(user.id);
      setLoading(false);
    }
  }, [user]);

  const createWorkspace = async (name: string) => {
    const trimmedName = name.trim();

    if (!trimmedName) {
      throw new Error("Workspace name is required.");
    }

    if (!user) {
      throw new Error("You must be logged in to create a workspace.");
    }

    // Dev test user: local workspace creation simulation
    if (user.id === "00000000-0000-0000-0000-000000000001") {
      const newWs: Workspace = {
        id: `dev-ws-${Date.now()}`,
        name: trimmedName,
        role: "owner",
      };
      const storedDev = localStorage.getItem("actionpulse_dev_workspaces");
      let devList: Workspace[] = [DEFAULT_DEMO_WORKSPACE];
      if (storedDev) {
        try {
          devList = JSON.parse(storedDev);
        } catch {
          // ignore parsing error
        }
      }
      devList.push(newWs);
      localStorage.setItem("actionpulse_dev_workspaces", JSON.stringify(devList));
      setWorkspaces(devList);
      setCurrentWorkspace(newWs);
      setCurrentRole("owner");
      persistActiveWorkspace(newWs, "owner");
      return;
    }

    const { data: workspaceId, error } = await supabase.rpc(
      "create_workspace",
      {
        p_name: trimmedName,
      }
    );

    if (error) {
      console.error("Error creating workspace:", error);
      throw error;
    }

    if (!workspaceId) {
      throw new Error("Workspace was not created.");
    }

    // Explicitly select the new workspace so refreshWorkspaces activates it
    localStorage.setItem("currentWorkspaceId", workspaceId);
    localStorage.setItem("currentWorkspaceName", trimmedName);
    localStorage.setItem("currentWorkspaceRole", "owner");

    await refreshWorkspaces();
  };

  const joinWorkspaceByCode = async (inviteCode: string): Promise<JoinWorkspaceResult> => {
    const validationError = validateInviteCodeInput(inviteCode);
    if (validationError) {
      throw new WorkspaceInviteCodeError(validationError, "validation");
    }

    if (!user) {
      throw new WorkspaceInviteCodeError("You must be logged in to join a workspace.", "unauthorized");
    }

    if (!isSupabaseConfigured || user.id === "00000000-0000-0000-0000-000000000001") {
      throw new WorkspaceInviteCodeError(
        "Joining a workspace by code requires an active Supabase connection.",
        "network"
      );
    }

    const normalizedCode = normalizeInviteCode(inviteCode);
    const { data, error } = await supabase.rpc("join_workspace_by_code", {
      p_invite_code: normalizedCode,
    });

    if (error) {
      throw classifyInviteCodeError(error);
    }

    const payload = (data ?? {}) as JoinCodeRpcPayload;

    if (!payload.ok) {
      throw classifyInviteCodeResult(payload);
    }

    if (!payload.workspace_id) {
      throw new WorkspaceInviteCodeError("Workspace could not be joined.", "network");
    }

    const result: JoinWorkspaceResult = {
      workspaceId: payload.workspace_id,
      workspaceName: payload.workspace_name || "Workspace",
      role: (payload.role as AppRole | undefined) ?? "member",
    };

    localStorage.setItem("currentWorkspaceId", result.workspaceId);
    localStorage.setItem("currentWorkspaceName", result.workspaceName);
    localStorage.setItem("currentWorkspaceRole", result.role);

    await refreshWorkspaces();
    return result;
  };

  useEffect(() => {
    if (!authLoading) {
      refreshWorkspaces();
    }
  }, [authLoading, refreshWorkspaces]);

  const clearWorkspace = useCallback(() => {
    setCurrentWorkspace(null);
    setCurrentRole(null);
    persistActiveWorkspace(null, null);
  }, []);

  const switchWorkspace = (workspaceId: string) => {
    const workspace = workspaces.find(
      (item) => item.id === workspaceId
    );

    if (!workspace) {
      return;
    }

    const initialRole = workspace.role ?? (user?.id === "00000000-0000-0000-0000-000000000001" ? "owner" : null);
    setCurrentWorkspace(workspace);
    setCurrentRole(initialRole);
    persistActiveWorkspace(workspace, initialRole);

    if (user?.id === "00000000-0000-0000-0000-000000000001") {
      return;
    }

    const loadRole = async () => {
      if (!user) {
        return;
      }

      const { data, error } = await supabase
        .from("workspace_members")
        .select("role")
        .eq("workspace_id", workspace.id)
        .eq("user_id", user.id)
        .single();

      if (error) {
        console.error(
          "Error loading workspace role:",
          error
        );
        return;
      }

      const freshRole = data.role as AppRole;
      setCurrentRole(freshRole);
      persistActiveWorkspace(workspace, freshRole);
    };

    loadRole();
  };

  const updateWorkspace = async (
    workspaceId: string,
    updates: WorkspaceUpdates
  ): Promise<Workspace> => {
    if (!user) {
      throw new Error("You must be logged in to update a workspace.");
    }

    const payload: WorkspaceUpdates = { ...updates };
    if (updates.name !== undefined) {
      const trimmed = updates.name.trim();
      if (!trimmed || trimmed.length > 120) {
        throw new Error("Workspace name must be between 1 and 120 characters.");
      }
      payload.name = trimmed;
    }

    if (user.id === "00000000-0000-0000-0000-000000000001") {
      const storedDev = localStorage.getItem("actionpulse_dev_workspaces");
      let devList: Workspace[] = [DEFAULT_DEMO_WORKSPACE];
      if (storedDev) {
        try {
          devList = JSON.parse(storedDev);
        } catch {
          // ignore corrupted data
        }
      }
      const nextList = devList.map((w) =>
        w.id === workspaceId ? { ...w, ...payload } : w
      );
      const updatedWs = nextList.find((w) => w.id === workspaceId);
      if (!updatedWs) {
        throw new Error("Workspace not found.");
      }
      localStorage.setItem("actionpulse_dev_workspaces", JSON.stringify(nextList));
      setWorkspaces(nextList);
      if (currentWorkspace?.id === workspaceId) {
        const nextRole = updatedWs.role ?? currentRole ?? "owner";
        setCurrentWorkspace(updatedWs);
        persistActiveWorkspace(updatedWs, nextRole);
      }
      return updatedWs;
    }

    const updated = await requestApi<Workspace & { role?: AppRole }>(
      `/api/workspaces/${workspaceId}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    );

    const normalized: Workspace = {
      id: updated.id,
      name: updated.name,
      retention_days: updated.retention_days,
      employee_performance_visibility: updated.employee_performance_visibility,
      role: updated.role,
    };

    setWorkspaces((prev) =>
      prev.map((w) => (w.id === workspaceId ? { ...w, ...normalized } : w))
    );

    if (localStorage.getItem("currentWorkspaceId") === workspaceId) {
      setCurrentWorkspace(normalized);
      persistActiveWorkspace(normalized, normalized.role ?? currentRole);
    }

    return normalized;
  };

  const transferOwnership = async (workspaceId: string, newOwnerId: string) => {
    if (!user) {
      throw new Error("You must be logged in to transfer workspace ownership.");
    }

    if (user.id === "00000000-0000-0000-0000-000000000001") {
      if (currentWorkspace?.id === workspaceId) {
        setCurrentRole("admin");
        persistActiveWorkspace({ ...currentWorkspace, role: "admin" }, "admin");
      }
      return;
    }

    await requestApi(`/api/workspaces/${workspaceId}/transfer-ownership`, {
      method: "POST",
      body: JSON.stringify({ new_owner_id: newOwnerId }),
    });

    if (currentWorkspace?.id === workspaceId) {
      localStorage.setItem("currentWorkspaceRole", "admin");
    }
    await refreshWorkspaces();
  };

  const deleteWorkspace = async (workspaceId: string, confirmName: string) => {
    if (!user) {
      throw new Error("You must be logged in to delete a workspace.");
    }

    if (user.id === "00000000-0000-0000-0000-000000000001") {
      const storedDev = localStorage.getItem("actionpulse_dev_workspaces");
      let devList: Workspace[] = [DEFAULT_DEMO_WORKSPACE];
      if (storedDev) {
        try {
          devList = JSON.parse(storedDev);
        } catch {
          // ignore corrupted data
        }
      }
      const nextList = devList.filter((w) => w.id !== workspaceId);
      localStorage.setItem("actionpulse_dev_workspaces", JSON.stringify(nextList));
      if (
        currentWorkspace?.id === workspaceId ||
        localStorage.getItem("currentWorkspaceId") === workspaceId
      ) {
        setCurrentWorkspace(null);
        setCurrentRole(null);
        persistActiveWorkspace(null, null);
      }
      await refreshWorkspaces();
      return;
    }

    await requestApi(`/api/workspaces/${workspaceId}`, {
      method: "DELETE",
      body: JSON.stringify({ confirm_name: confirmName }),
    });

    if (
      currentWorkspace?.id === workspaceId ||
      localStorage.getItem("currentWorkspaceId") === workspaceId
    ) {
      setCurrentWorkspace(null);
      setCurrentRole(null);
      persistActiveWorkspace(null, null);
    }

    await refreshWorkspaces();
  };

  const effectiveLoading =
    loading || (!authLoading && Boolean(user) && loadedUserId !== user?.id);

  return (
    <WorkspaceContext.Provider
      value={{
        workspaces,
        currentWorkspace,
        currentRole,
        loading: effectiveLoading,
        switchWorkspace,
        clearWorkspace,
        refreshWorkspaces,
        createWorkspace,
        joinWorkspaceByCode,
        updateWorkspace,
        transferOwnership,
        deleteWorkspace,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  const context = useContext(WorkspaceContext);

  if (!context) {
    throw new Error(
      "useWorkspace must be used inside a WorkspaceProvider"
    );
  }

  return context;
}
