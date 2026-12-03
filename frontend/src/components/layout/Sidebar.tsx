import { useState } from "react";
import { Link, NavLink } from "react-router-dom";
import {
  BarChart3,
  Bell,
  CalendarDays,
  CalendarPlus,
  ChevronsUpDown,
  KeyRound,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Settings,
  Sparkles,
  SquareKanban,
  TrendingUp,
  UserCog,
  Users,
  X,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { useWorkspace } from "../../context/WorkspaceContext";
import { Button } from "../ui/button";
import CreateWorkspaceModal from "../workspace/CreateWorkspaceModal";
import JoinWorkspaceModal from "../workspace/JoinWorkspaceModal";
import Brand from "./Brand";
import { workspaceGradient } from "../../lib/workspaceGradient";

const SIDEBAR_COLLAPSED_STORAGE_KEY = "actionpulse:sidebar-collapsed";

export function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    try {
      return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // Ignore storage errors
      }
      return next;
    });
  };

  return { collapsed, toggleCollapsed };
}

interface SidebarProps {
  onClose?: () => void;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

const navGroups = [
  {
    label: "Workspace",
    items: [
      { label: "Dashboard", path: "/dashboard", icon: LayoutDashboard },
      { label: "Activity", path: "/activity", icon: Bell },
      { label: "Workspace Chat", path: "/workspace-chat", icon: MessageSquare },
      { label: "Meetings", path: "/meetings", icon: CalendarPlus },
      { label: "Calendar", path: "/calendar", icon: CalendarDays },
      { label: "Tasks", path: "/tasks", icon: SquareKanban },
    ],
  },
  {
    label: "Insights",
    items: [
      { label: "Analytics", path: "/analytics", icon: BarChart3 },
      { label: "Meeting progress", path: "/velocity", icon: TrendingUp },
      { label: "AI Assistant", path: "/chat", icon: Sparkles },
    ],
  },
  {
    label: "People & Settings",
    items: [
      { label: "Team", path: "/team", icon: Users },
      { label: "Account Settings", path: "/settings/account", icon: UserCog },
      { label: "Workspace Settings", path: "/settings/workspace", icon: Settings },
    ],
  },
];


export default function Sidebar({ onClose, collapsed = false, onToggleCollapse }: SidebarProps) {
  const isCollapsed = collapsed && !onClose;
  const { user, signOut } = useAuth();
  const { workspaces, currentWorkspace, currentRole, switchWorkspace } = useWorkspace();
  const [showCreate, setShowCreate] = useState(false);
  const [showJoin, setShowJoin] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const displayName = user?.user_metadata?.display_name || user?.user_metadata?.full_name || "User";
  const wsName = currentWorkspace?.name ?? "No workspace";

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await signOut();
    } catch (error) {
      console.error("Logout failed:", error);
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div className="app-sidebar flex h-full flex-col">
      <div
        className={`flex h-[60px] shrink-0 items-center ${
          isCollapsed ? "justify-center px-2" : "justify-between px-4"
        }`}
      >
        {!isCollapsed && <Brand to="/dashboard" />}
        {onClose ? (
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close menu">
            <X />
          </Button>
        ) : (
          onToggleCollapse && (
            <Button
              variant="ghost"
              size="icon"
              onClick={onToggleCollapse}
              aria-label={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="size-8 text-neutral-400 hover:text-white"
            >
              {isCollapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
            </Button>
          )
        )}
      </div>

      {/* Workspace switcher: the tile is the visible control, the native select does the work */}
      <div className={isCollapsed ? "px-2" : "px-3"}>
        <div
          className={`dashboard-workspace-picker group relative flex items-center rounded-xl border ${
            isCollapsed ? "justify-center p-1.5" : "gap-2.5 p-2.5"
          }`}
          title={isCollapsed ? `${wsName} (${currentRole ?? "member"}) — Switch workspace` : undefined}
        >
          <span
            className={`grid size-8 shrink-0 place-items-center rounded-lg dashboard-on-accent bg-gradient-to-br text-sm font-semibold text-white ${workspaceGradient(wsName)}`}
          >
            {wsName.charAt(0).toUpperCase()}
          </span>
          {!isCollapsed && (
            <>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold text-white">{wsName}</span>
                <span className="block text-[11px] capitalize text-neutral-500">
                  {currentWorkspace ? (currentRole ?? "member") : "Not selected"}
                </span>
              </span>
              <ChevronsUpDown className="size-4 shrink-0 text-neutral-500 transition-colors group-hover:text-neutral-300" />
            </>
          )}
          <select
            aria-label="Switch workspace"
            value={currentWorkspace?.id ?? ""}
            onChange={(e) => {
              const val = e.target.value;
              if (val === "__join__") {
                setShowJoin(true);
                return;
              }
              if (val === "__create__") {
                setShowCreate(true);
                return;
              }
              if (val) switchWorkspace(val);
            }}
            className="absolute inset-0 cursor-pointer opacity-0"
          >
            {workspaces.length === 0 ? (
              <option value="">No workspace</option>
            ) : (
              workspaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))
            )}
            <option disabled value="">
              ──────────
            </option>
            <option value="__join__">+ Join workspace with code…</option>
            <option value="__create__">+ Create new workspace…</option>
          </select>
        </div>
        {!isCollapsed && (
          <div className="mt-1.5 flex items-center gap-1">
            <button
              type="button"
              onClick={() => setShowCreate(true)}
              className="dashboard-nav-link flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-2 text-xs"
              title="Create a new workspace"
            >
              <Plus className="size-3.5" /> New
            </button>
            <button
              type="button"
              onClick={() => setShowJoin(true)}
              className="dashboard-nav-link flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-2 text-xs"
              title="Join workspace with invitation code"
            >
              <KeyRound className="size-3.5" /> Join
            </button>
            <Link
              to="/workspaces"
              onClick={onClose}
              className="dashboard-nav-link rounded-lg px-2.5 py-2 text-xs text-neutral-400 hover:text-white"
              title="View all workspaces"
            >
              All
            </Link>
          </div>
        )}
      </div>

      <nav
        aria-label="App navigation"
        className={`mt-4 flex-1 overflow-y-auto pb-4 ${
          isCollapsed ? "space-y-2 px-2" : "space-y-5 px-3"
        }`}
      >
        {navGroups.map((group, groupIdx) => (
          <div key={group.label}>
            {isCollapsed ? (
              groupIdx > 0 && <div className="mx-auto my-2 h-px w-6 bg-white/10" aria-hidden="true" />
            ) : (
              <p className="dashboard-nav-group">{group.label}</p>
            )}
            <div className="space-y-0.5">
              {group.items.map(({ label, path, icon: Icon }) => (
                <NavLink
                  key={path}
                  to={path}
                  onClick={onClose}
                  title={isCollapsed ? label : undefined}
                  aria-label={label}
                  className={`dashboard-nav-link ${isCollapsed ? "mx-auto size-10 justify-center !px-0" : ""}`}
                >
                  <Icon size={17} aria-hidden="true" />
                  {!isCollapsed && <span>{label}</span>}
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>

      {/* User card */}
      <div className={`dashboard-sidebar-account border-t ${isCollapsed ? "p-2" : "p-3"}`}>
        {isCollapsed ? (
          <div className="flex flex-col items-center gap-2 py-1">
            <Link
              to="/settings/account"
              onClick={onClose}
              className="relative grid size-9 place-items-center rounded-full dashboard-on-accent bg-gradient-to-br from-neutral-600 to-neutral-800 text-xs font-semibold text-white ring-1 ring-white/10 transition-opacity hover:opacity-85"
              title={`${displayName} — Account settings`}
              aria-label="Account settings"
            >
              {displayName.charAt(0).toUpperCase()}
              <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full dashboard-avatar-dot border-2 border-[#0b0b0e] bg-emerald-400" />
            </Link>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 text-neutral-400 hover:text-white"
              onClick={handleLogout}
              disabled={loggingOut}
              aria-label="Log out"
              title="Log out"
            >
              <LogOut className="size-4" />
            </Button>
          </div>
        ) : (
          <div className="flex items-center gap-3 rounded-lg px-2 py-1.5">
            <Link
              to="/settings/account"
              onClick={onClose}
              className="flex min-w-0 flex-1 items-center gap-3 rounded-lg hover:opacity-85 transition-opacity"
              title="Account settings"
            >
              <span className="relative grid size-8 shrink-0 place-items-center rounded-full dashboard-on-accent bg-gradient-to-br from-neutral-600 to-neutral-800 text-xs font-semibold text-white ring-1 ring-white/10">
                {displayName.charAt(0).toUpperCase()}
                <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full dashboard-avatar-dot border-2 border-[#0b0b0e] bg-emerald-400" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-white">{displayName}</span>
                <span className="block truncate text-[11px] text-neutral-500">{user?.email}</span>
              </span>
            </Link>
            <Button
              variant="ghost"
              size="icon"
              className="size-8"
              onClick={handleLogout}
              disabled={loggingOut}
              aria-label="Log out"
              title="Log out"
            >
              <LogOut />
            </Button>
          </div>
        )}
      </div>

      <CreateWorkspaceModal isOpen={showCreate} onClose={() => setShowCreate(false)} />
      <JoinWorkspaceModal isOpen={showJoin} onClose={() => setShowJoin(false)} />
    </div>
  );
}
