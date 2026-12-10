/* featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10 */
import { StrictMode, Suspense, lazy, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, Navigate, Route, RouterProvider, Routes } from "react-router-dom";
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
import CompaniesPage from "@/pages/CompaniesPage";
import CompanyPage from "@/pages/CompanyPage";
import { homeFor } from "@/lib/routes";
import SearchPage from "@/pages/SearchPage";
import NotificationsPage from "@/pages/NotificationsPage";
import ExportDownloadPage from "@/pages/ExportDownloadPage";

// The landing page is its own chunk: signed-in people never load it
const LandingPage = lazy(() => import("@/pages/LandingPage"));
const landingBlank = <div className="h-full bg-[#070b12]" />;
const landing = (
  <Suspense fallback={landingBlank}>
    <LandingPage />
  </Suspense>
);

// Page performance: the super admin's console, its own chunk (company members never load it)
const PerformancePage = lazy(() => import("@/pages/performance/PerformancePage"));
const performance = (
  <Suspense fallback={<div className="grid h-40 place-items-center"><Spinner /></div>}>
    <PerformancePage />
  </Suspense>
);

// Email settings: every signed-in person's own page, its own chunk
const EmailSettingsPage = lazy(() => import("@/pages/EmailSettingsPage"));
const emailSettings = (
  <Suspense fallback={<div className="grid h-40 place-items-center"><Spinner /></div>}>
    <EmailSettingsPage />
  </Suspense>
);

// Scheduled reports: the super admin's and the developers' page, its own chunk (featureos:scheduled-reports-module)
const ReportsPage = lazy(() => import("@/pages/reports/ReportsPage"));
const reports = (
  <Suspense fallback={<div className="grid h-40 place-items-center"><Spinner /></div>}>
    <ReportsPage />
  </Suspense>
);

// Privacy policy, terms and cookie policy: public pages, loaded only when someone opens one
const LegalPage = lazy(() => import("@/pages/LegalPage"));
const legal = (doc: "privacy" | "terms" | "cookies") => (
  <Suspense fallback={landingBlank}>
    <LegalPage doc={doc} />
  </Suspense>
);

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
function RequireRole({ role, children }: { role: "recruiter"; children: ReactNode }) {
  const { can, user } = useAuth();
  return can(role) ? <>{children}</> : <Navigate to={homeFor(user?.role)} replace />;
}

/** Pages the super admin's read-only company view leaves out (its own settings, notifications, exports). */
function NotInView({ children }: { children: ReactNode }) {
  const { viewing } = useAuth();
  return viewing ? <Navigate to="/dashboard" replace /> : <>{children}</>;
}

/** A company's own pages. The super admin sees no company's records (outside a read-only company view, where it is
 *  that company's employee), so it goes to the companies instead. */
function CompanyOnly({ children }: { children: ReactNode }) {
  const { isSuperAdmin } = useAuth();
  return isSuperAdmin ? <Navigate to="/companies" replace /> : <>{children}</>;
}

/** The super admin's pages. */
function PlatformOnly({ children }: { children: ReactNode }) {
  const { isSuperAdmin } = useAuth();
  return isSuperAdmin ? <>{children}</> : <Navigate to="/dashboard" replace />;
}

/** Scheduled reports: the super admin and a company's developers only; everyone else goes home. */
function ReportsOnly({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  return user?.role === "super_admin" || user?.role === "developer" ? <>{children}</> : <Navigate to={homeFor(user?.role)} replace />;
}

/** "/" is the landing page for visitors and the way into the app for people who are signed in. */
function Home() {
  const { user, loading } = useAuth();
  if (loading) return landingBlank;
  return user ? <Navigate to={homeFor(user.role)} replace /> : landing;
}

function Fallback() {
  const { user } = useAuth();
  return <Navigate to={homeFor(user?.role)} replace />;
}

function App() {
  const { user } = useAuth();
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      {/* The landing page at an address that never redirects, so signed-in people can read it too */}
      <Route path="/welcome" element={landing} />
      {/* Open to everyone, signed in or not */}
      <Route path="/privacy" element={legal("privacy")} />
      <Route path="/terms" element={legal("terms")} />
      <Route path="/cookies" element={legal("cookies")} />
      {/* Signed-out pages share one frame that stays mounted between them */}
      <Route element={user ? <Navigate to={homeFor(user.role)} replace /> : <SignInLayout />}>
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
        <Route path="companies" element={<PlatformOnly><CompaniesPage /></PlatformOnly>} />
        <Route path="companies/:id" element={<PlatformOnly><CompanyPage /></PlatformOnly>} />
        <Route path="performance" element={<PlatformOnly>{performance}</PlatformOnly>} />
        <Route path="dashboard" element={<CompanyOnly><DashboardPage /></CompanyOnly>} />
        <Route path="upload" element={<CompanyOnly><RequireRole role="recruiter"><UploadPage /></RequireRole></CompanyOnly>} />
        <Route path="pipeline" element={<CompanyOnly><PipelinePage /></CompanyOnly>} />
        <Route path="candidates" element={<CompanyOnly><CandidatesPage /></CompanyOnly>} />
        <Route path="candidates/:id" element={<CompanyOnly><CandidateProfilePage /></CompanyOnly>} />
        <Route path="jobs" element={<CompanyOnly><JobsPage /></CompanyOnly>} />
        <Route path="jobs/:id" element={<CompanyOnly><JobDetailPage /></CompanyOnly>} />
        <Route path="jobs/:id/match" element={<CompanyOnly><MatchingPage /></CompanyOnly>} />
        <Route path="compare" element={<CompanyOnly><ComparePage /></CompanyOnly>} />
        <Route path="processing" element={<CompanyOnly><ProcessingPage /></CompanyOnly>} />
        <Route path="settings" element={<NotInView><SettingsPage /></NotInView>} />
        <Route path="search" element={<SearchPage />} />
        <Route path="notifications" element={<NotInView><NotificationsPage /></NotInView>} />
        <Route path="exports/:id" element={<NotInView><ExportDownloadPage /></NotInView>} />
        <Route path="email-settings/*" element={<NotInView>{emailSettings}</NotInView>} />
        <Route path="reports/*" element={<NotInView><ReportsOnly>{reports}</ReportsOnly></NotInView>} />
        <Route path="*" element={<Fallback />} />
      </Route>
    </Routes>
  );
}

// A data router (one catch-all route around the app's own <Routes>), so a page can ask before it is left with
// unsaved changes (useBlocker, Email settings).
const router = createBrowserRouter([
  {
    path: "*",
    element: (
      <AuthProvider>
        <App />
        <Toaster position="bottom-right" closeButton />
      </AuthProvider>
    ),
  },
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <DisplayProvider>
        <RouterProvider router={router} />
      </DisplayProvider>
    </QueryClientProvider>
  </StrictMode>,
);
