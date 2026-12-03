import { useEffect, useLayoutEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Building2, KeyRound, LoaderCircle } from "lucide-react";

import Navbar from "../components/layout/Navbar";
import Sidebar, { useSidebarCollapsed } from "../components/layout/Sidebar";
import AddMemberModal from "../components/workspace/AddMemberModal";
import CreateWorkspaceModal from "../components/workspace/CreateWorkspaceModal";
import JoinWorkspaceModal from "../components/workspace/JoinWorkspaceModal";
import FloatingChatWidget from "../components/chat/FloatingChatWidget";
import Overview from "../components/dashboard/Overview";
import { Button } from "../components/ui/button";
import { DashboardLightContext } from "../context/DashboardThemeContext";
import "@fontsource-variable/dm-sans";
import "@fontsource-variable/manrope";
import "../dashboard-theme.css";
import "../dashboard-layout.css";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";
import { supabase } from "../lib/supabase";
import { canAdministerWorkspace, canOrganise } from "../lib/workspaceRoles";
import ChatPage from "../pages/ChatPage";
import TeamPage from "../pages/TeamPage";
import AnalyticsPage from "../pages/AnalyticsPage";
import SprintVelocityPage from "../pages/SprintVelocityPage";
import GitHubSettings from "./GitHubSettings";
import SlackSettings from "./SlackSettings";
import AccountSettings from "./AccountSettings";
import WorkspaceSettings from "./WorkspaceSettings";
import MeetingsPage from "../pages/MeetingsPage";
import MeetingDetailsPage from "./MeetingDetailsPage";
import CalendarPage from "./CalendarPage";
import { postApi } from "../services/reviewApi";
import KanbanBoard from "./KanbanBoard";
import ActivityPage from "./ActivityPage";
import { FollowUpModal } from "../components/meetings/FollowUpModal";

const DASHBOARD_THEME_KEY = "actionpulse.dashboard-theme";

function readDashboardLight() {
  try {
    return localStorage.getItem(DASHBOARD_THEME_KEY) === "light";
  } catch {
    return false;
  }
}

export default function Dashboard() {
  const location = useLocation();
  const navigate = useNavigate();
  const [light, setLight] = useState(readDashboardLight);

  // The document starts dark for public pages. Let Tailwind's existing dark
  // variants switch off inside the light dashboard and restore them on exit.
  useLayoutEffect(() => {
    if (!light) return;
    const root = document.documentElement;
    const wasDark = root.classList.contains("dark");
    root.classList.remove("dark");
    return () => { root.classList.toggle("dark", wasDark); };
  }, [light]);

  const toggleTheme = () => {
    const next = !light;
    setLight(next);
    try {
      localStorage.setItem(DASHBOARD_THEME_KEY, next ? "light" : "dark");
    } catch {
      // The toggle still works for the current session when storage is unavailable.
    }
  };

  const {
    workspaces,
    currentWorkspace,
    currentRole,
    loading,
  } = useWorkspace();

  const isChatPage = location.pathname === "/chat";
  const isActivityPage = location.pathname === "/activity" || location.pathname === "/activity-inbox";
  const isTasksPage = location.pathname === "/tasks" || location.pathname === "/kanban";
  const isMeetingsPage = location.pathname === "/meetings";
  const isMeetingDetails = location.pathname.startsWith("/meetings/");
  const isCalendarPage = location.pathname === "/calendar";
  const isTeamPage = location.pathname === "/team";
  const isAnalyticsPage = location.pathname === "/analytics";
  const isVelocityPage = location.pathname === "/velocity";
  const isGitHubPage = location.pathname === "/settings/github";
  const isSlackPage = location.pathname === "/settings/slack";
  const isWorkspaceSettingsPage = location.pathname === "/settings/workspace";
  const isAccountSettingsPage = location.pathname === "/settings" || location.pathname === "/settings/account";

  const [showAddMember, setShowAddMember] = useState(false);
  const [showFollowUp, setShowFollowUp] = useState(false);
  const [showCreateWorkspace, setShowCreateWorkspace] = useState(false);
  const [showJoinWorkspace, setShowJoinWorkspace] = useState(false);
  const [showMobileSidebar, setShowMobileSidebar] = useState(false);
  const { collapsed: sidebarCollapsed, toggleCollapsed: toggleSidebar } = useSidebarCollapsed();
  const [latestMeeting, setLatestMeeting] = useState<{ id: string; title: string } | null>(null);

  const isAdmin = canAdministerWorkspace(currentRole);
  const workspaceId = currentWorkspace?.id;
  const { user } = useAuth();
  const displayName = user?.user_metadata?.display_name || user?.user_metadata?.full_name || "there";

  // Query latest AI-enabled meeting in workspace for 1-click follow-up
  useEffect(() => {
    if (!workspaceId) {
      setLatestMeeting(null);
      return;
    }
    supabase
      .from("meetings")
      .select("id, title")
      .eq("workspace_id", workspaceId)
      .eq("lifecycle", "active")
      .eq("ai_processing", true)
      .order("starts_at", { ascending: false })
      .limit(1)
      .then(({ data }) => {
        if (data && data.length > 0) {
          setLatestMeeting({ id: data[0].id, title: data[0].title });
        } else {
          setLatestMeeting(null);
        }
      });
  }, [workspaceId]);

  const handleAddMember = async (
    email: string,
    role: "organiser" | "member"
  ) => {
    if (!currentWorkspace) throw new Error("Select a workspace first.");
    // Backend creates the invite and emails the /invite/{token} link.
    await postApi(`/api/workspaces/${currentWorkspace.id}/invites`, { email, role });
  };


  const content = (
    <div className="app-canvas flex min-h-screen text-white" data-dashboard-theme={light ? "light" : "dark"}>
      {/* Desktop Sidebar */}
      <aside
        className={`sticky top-0 hidden h-dvh shrink-0 border-r border-white/[0.06] transition-[width] duration-200 lg:block ${
          sidebarCollapsed ? "w-[68px]" : "w-[236px]"
        }`}
      >
        <Sidebar collapsed={sidebarCollapsed} onToggleCollapse={toggleSidebar} />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top bar */}
        <Navbar onMenuClick={() => setShowMobileSidebar(true)} dashboardTheme={{ light, toggle: toggleTheme }} />

        {/* Mobile Sidebar */}
        {showMobileSidebar && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <button
              type="button"
              aria-label="Close navigation"
              className="dashboard-scrim absolute inset-0 bg-black/70 backdrop-blur-sm"
              onClick={() => setShowMobileSidebar(false)}
            />

            <aside className="rise-in relative h-full w-72 border-r border-white/10 shadow-2xl">
              <Sidebar onClose={() => setShowMobileSidebar(false)} />
            </aside>
          </div>
        )}

        {/* Main Content */}
        <main className="min-w-0 flex-1">
          {isActivityPage ? (
            <ActivityPage />
          ) : isAccountSettingsPage ? (
            <AccountSettings />
          ) : isWorkspaceSettingsPage ? (
            <WorkspaceSettings key={currentWorkspace?.id} />
          ) : isGitHubPage ? (
            <GitHubSettings key={currentWorkspace?.id} />
          ) : isSlackPage ? (
            <SlackSettings key={currentWorkspace?.id} />
          ) : isChatPage ? (
            <ChatPage />
          ) : isTasksPage ? (
            <KanbanBoard workspaceId={currentWorkspace?.id} />
          ) : isMeetingsPage ? (
            <MeetingsPage key={currentWorkspace?.id} />
          ) : isMeetingDetails ? (
            <MeetingDetailsPage />
          ) : isCalendarPage ? (
            <CalendarPage />
          ) : isTeamPage ? (
            <TeamPage />
          ) : isAnalyticsPage ? (
            <AnalyticsPage key={workspaceId} />
          ) : isVelocityPage ? (
            <SprintVelocityPage />
          ) : loading ? (
            <div className="flex min-h-[60vh] items-center justify-center gap-3 text-sm text-neutral-500">
              <LoaderCircle className="size-4 animate-spin" />
              Loading workspace…
            </div>
          ) : !currentWorkspace ? (
            <div className="flex min-h-[60vh] items-center justify-center p-6">
              <div className="card rise-in w-full max-w-md p-8 text-center">
                <span className="mx-auto grid size-11 place-items-center rounded-md border border-white/15 bg-white/5 text-white">
                  <Building2 className="size-5" />
                </span>

                <h2 className="mt-5 text-xl font-medium tracking-tight text-white">No workspace yet</h2>

                <p className="mt-2 text-sm text-neutral-400">
                  Create a new workspace or join an existing one with an invitation code.
                </p>

                <div className="mt-6 flex flex-col gap-2.5 sm:flex-row sm:justify-center">
                  <Button onClick={() => setShowCreateWorkspace(true)}>
                    Create workspace <ArrowRight />
                  </Button>
                  <Button variant="outline" onClick={() => setShowJoinWorkspace(true)} className="gap-2">
                    <KeyRound className="size-4" />
                    Join Workspace
                  </Button>
                </div>
              </div>
            </div>
          ) : (
            <Overview
              workspace={currentWorkspace}
              workspaces={workspaces}
              displayName={displayName}
              isAdmin={isAdmin}
              canCreate={canOrganise(currentRole)}
              latestMeetingTitle={latestMeeting?.title}
              onAddMember={() => setShowAddMember(true)}
              onFollowUp={() => (latestMeeting ? setShowFollowUp(true) : navigate("/meetings"))}
            />

          )}

          {/* Create Workspace Modal */}
          <CreateWorkspaceModal
            isOpen={showCreateWorkspace}
            onClose={() => setShowCreateWorkspace(false)}
          />

          {/* Join Workspace Modal */}
          <JoinWorkspaceModal
            isOpen={showJoinWorkspace}
            onClose={() => setShowJoinWorkspace(false)}
          />

          {/* Add Member Modal */}
          <AddMemberModal
            isOpen={showAddMember}
            onClose={() => setShowAddMember(false)}
            onAddMember={handleAddMember}
          />

          {/* 1-Click Meeting Follow-Up Modal (dynamically loaded with real meeting UUID) */}
          {canOrganise(currentRole) && latestMeeting && (
            <FollowUpModal
              isOpen={showFollowUp}
              onClose={() => setShowFollowUp(false)}
              meetingId={latestMeeting.id}
              meetingTitle={latestMeeting.title}
            />
          )}

          {/* Global Floating Chat Widget (available across all workspace views except /chat and /activity) */}
          {!isChatPage && !isActivityPage && currentWorkspace && (
            <FloatingChatWidget workspaceId={currentWorkspace.id} />
          )}
        </main>
      </div>
    </div>
  );

  return <DashboardLightContext.Provider value={light}>{content}</DashboardLightContext.Provider>;
}
