import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { useWorkspace } from "../../context/WorkspaceContext";

interface ProtectedRouteProps {
  children: ReactNode;
  requireWorkspace?: boolean;
}

export default function ProtectedRoute({
  children,
  requireWorkspace = true,
}: ProtectedRouteProps) {
  const { user, loading: authLoading } = useAuth();
  const { currentWorkspace, loading: workspaceLoading } = useWorkspace();
  const location = useLocation();
  const returnTo = `${location.pathname}${location.search}`;

  if (authLoading || (user && requireWorkspace && workspaceLoading)) {
    return (
      <div className="flex h-screen items-center justify-center bg-black">
        <Loader2 className="h-8 w-8 animate-spin text-white/70" />
      </div>
    );
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: returnTo }} />;
  }
  if (requireWorkspace && !currentWorkspace) {
    return <Navigate to="/workspaces" replace state={{ from: returnTo }} />;
  }

  return <>{children}</>;
}