import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useNavigate, useParams, useSearchParams } from "react-router-dom";

import ActionPulseLanding from "./components/landing/ActionPulseLanding";
import ProtectedRoute from "./components/auth/ProtectedRoute";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import ConfirmSignup from "./pages/ConfirmSignup";
import { requestsWorkspacePicker, signupConfirmationPath } from "./lib/authRedirects";
import Dashboard from "./pages/Dashboard";
import AcceptInvite from "./pages/AcceptInvite";
import CalendarCallback from "./pages/CalendarCallback";
import GitHubCallback from "./pages/GitHubCallback";
import SelectWorkspace from "./pages/SelectWorkspace";
import WorkspaceChatPage from "./pages/WorkspaceChatPage";

/**
 * Listens for auth recovery parameters (#access_token=...&type=recovery or ?flow=reset)
 * across any incoming route and seamlessly directs users to /reset-password.
 */
function AuthRecoveryListener() {
  const navigate = useNavigate();
  useEffect(() => {
    const hash = window.location.hash || "";
    const search = window.location.search || "";
    const pathname = window.location.pathname || "";
    if (
      pathname !== "/reset-password" &&
      (hash.includes("type=recovery") || search.includes("type=recovery") || search.includes("flow=reset"))
    ) {
      navigate(`/reset-password${search}${hash}`, { replace: true });
    }
  }, [navigate]);
  return null;
}

function MeetingTabRedirect({ tab }: { tab: "review" | "speakers" }) {
  const { id } = useParams();
  return <Navigate to={`/meetings/${id}?tab=${tab}`} replace />;
}

function DashboardRoute() {
  const [searchParams] = useSearchParams();
  const chooseWorkspace = requestsWorkspacePicker(searchParams);

  return (
    <ProtectedRoute requireWorkspace={!chooseWorkspace}>
      {chooseWorkspace ? <SelectWorkspace /> : <Dashboard />}
    </ProtectedRoute>
  );
}

function App() {
  return (
    <BrowserRouter>
      <AuthRecoveryListener />
      <Routes>
        <Route path="/" element={<ActionPulseLanding />} />

        <Route path="/login" element={<Login />} />
        <Route path="/reset-password" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path={signupConfirmationPath} element={<ConfirmSignup />} />
        <Route path="/create-meeting" element={<Navigate to="/meetings?create=1" replace />} />
        <Route path="/meeting-review" element={<Navigate to="/meetings" replace />} />
        <Route path="/workspaces" element={<ProtectedRoute requireWorkspace={false}><SelectWorkspace /></ProtectedRoute>} />
        <Route path="/invite/:token" element={<ProtectedRoute requireWorkspace={false}><AcceptInvite /></ProtectedRoute>} />
        <Route path="/calendar/callback" element={<ProtectedRoute requireWorkspace={false}><CalendarCallback /></ProtectedRoute>} />
        <Route path="/github/callback" element={<ProtectedRoute requireWorkspace={false}><GitHubCallback /></ProtectedRoute>} />
        <Route path="/settings" element={<ProtectedRoute requireWorkspace={false}><Dashboard /></ProtectedRoute>} />
        <Route path="/settings/account" element={<ProtectedRoute requireWorkspace={false}><Dashboard /></ProtectedRoute>} />
        <Route path="/settings/workspace" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
        <Route path="/settings/github" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
        <Route path="/settings/slack" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
        <Route path="/meetings/:id/review" element={<MeetingTabRedirect tab="review" />} />
        <Route path="/meetings/:id/speakers" element={<MeetingTabRedirect tab="speakers" />} />
        <Route path="/meetings/:id" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
        <Route path="/meeting-details" element={<Navigate to="/meetings" replace />} />

        <Route path="/dashboard" element={<DashboardRoute />} />

        {/* /activity — Slack-like Activity Feed & Updates */}
        <Route
          path="/activity"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />
        <Route path="/activity-inbox" element={<Navigate to="/activity" replace />} />

        {/* /meetings — Create Meeting form embedded in Dashboard layout */}
        <Route
          path="/meetings"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        <Route path="/meetings-list" element={<Navigate to="/meetings" replace />} />

        <Route
          path="/calendar"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        {/* /tasks and /kanban mount KanbanBoard inside Dashboard shell, wrapped by ProtectedRoute */}
        <Route
          path="/tasks"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        <Route
          path="/kanban"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        <Route
          path="/team"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        <Route
          path="/analytics"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        <Route
          path="/velocity"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        {/* /chat — AI Meeting Copilot embedded in Dashboard layout */}
        <Route
          path="/chat"
          element={
            <ProtectedRoute>
              <Dashboard />
            </ProtectedRoute>
          }
        />

        {/* /workspace-chat — Slack-like Workspace Team Chat */}
        <Route
          path="/workspace-chat"
          element={
            <ProtectedRoute>
              <WorkspaceChatPage />
            </ProtectedRoute>
          }
        />

        <Route
          path="/workspace-chat/:conversationId"
          element={
            <ProtectedRoute>
              <WorkspaceChatPage />
            </ProtectedRoute>
          }
        />

        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
