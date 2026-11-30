/* featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import "./index.css";
import "./header.css";
import "./export.css";
import { AuthProvider, useAuth } from "@/lib/auth";
import { DisplayProvider } from "@/lib/displayContext";
import { ApiError } from "@/lib/api";
import { Layout } from "@/components/Layout";
import { Spinner } from "@/components/ui";
import LoginPage from "@/pages/LoginPage";
import AnotherWayPage from "@/pages/AnotherWayPage";
import { SignInLayout } from "@/components/SignInShell";
import DashboardPage from "@/pages/DashboardPage";
import UploadPage from "@/pages/UploadPage";
import PipelinePage from "@/pages/PipelinePage";
import CandidatesPage from "@/pages/CandidatesPage";
import CandidateProfilePage from "@/pages/CandidateProfilePage";
import JobsPage from "@/pages/JobsPage";
import JobDetailPage from "@/pages/JobDetailPage";
import MatchingPage from "@/pages/MatchingPage";
import ComparePage from "@/pages/ComparePage";
import ProcessingPage from "@/pages/ProcessingPage";
import SettingsPage from "@/pages/SettingsPage";
import SearchPage from "@/pages/SearchPage";
import NotificationsPage from "@/pages/NotificationsPage";
import ExportDownloadPage from "@/pages/ExportDownloadPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      // A 429 (rate limited) says when to try again; retrying at once would only be refused again.
      retry: (count, err) => !(err instanceof ApiError && [400, 401, 403, 404, 429].includes(err.status)) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
});

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading)
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner className="h-6 w-6" />
      </div>
    );
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

/** Pages that change data: read-only users are sent back to the dashboard. */
function RequireRole({ role, children }: { role: "recruiter" | "super_admin"; children: ReactNode }) {
  const { can } = useAuth();
  return can(role) ? <>{children}</> : <Navigate to="/dashboard" replace />;
}

function App() {
  const { user } = useAuth();
  return (
    <Routes>
      {/* Signed-out pages share one frame that stays mounted between them */}
      <Route element={user ? <Navigate to="/dashboard" replace /> : <SignInLayout />}>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/login/another-way" element={<AnotherWayPage />} />
      </Route>
      <Route
        element={
          <Protected>
            <Layout />
          </Protected>
        }
      >
        {/* The dashboard has its own address; "/" sends there, so the address bar always says where you are */}
        <Route index element={<Navigate to="/dashboard" replace />} />
        <Route path="dashboard" element={<DashboardPage />} />
        <Route path="upload" element={<RequireRole role="recruiter"><UploadPage /></RequireRole>} />
        <Route path="pipeline" element={<PipelinePage />} />
        <Route path="candidates" element={<CandidatesPage />} />
        <Route path="candidates/:id" element={<CandidateProfilePage />} />
        <Route path="jobs" element={<JobsPage />} />
        <Route path="jobs/:id" element={<JobDetailPage />} />
        <Route path="jobs/:id/match" element={<MatchingPage />} />
        <Route path="compare" element={<ComparePage />} />
        <Route path="processing" element={<ProcessingPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="notifications" element={<NotificationsPage />} />
        <Route path="exports/:id" element={<ExportDownloadPage />} />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <DisplayProvider>
        <BrowserRouter>
          <AuthProvider>
            <App />
            <Toaster position="bottom-right" closeButton />
          </AuthProvider>
        </BrowserRouter>
      </DisplayProvider>
    </QueryClientProvider>
  </StrictMode>,
);
