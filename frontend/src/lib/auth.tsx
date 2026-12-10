/* featureos:sign-in-code@1.0.0 */
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, setUnauthorizedHandler } from "./api";
import { leaveNotice } from "./notice";
import type { CompanyView, Role, User } from "./types";

interface AuthState {
  user: User | null;
  loading: boolean;
  /** `beforeEnter` runs after the server accepts the credentials and before the app swaps to the signed-in view
   *  (the sign-in page uses it to finish its success animation). */
  login: (email: string, password: string, beforeEnter?: () => Promise<void>) => Promise<void>;
  /** Sign in with a 6-digit email code ("Try another way"). Same hand-over as `login`. */
  loginWithCode: (email: string, code: string, beforeEnter?: () => Promise<void>) => Promise<void>;
  logout: () => Promise<void>;
  /**
   * `can("employee" | "recruiter" | "developer")`: a member of a company with at least that role (employee <
   * recruiter < developer). The super admin is in no company, so it never passes these. `can("super_admin")`: the
   * super admin only.
   */
  can: (role: Role) => boolean;
  isSuperAdmin: boolean;
  /** Runs a company's accounts and inboxes: its developers, or the super admin (for a company it picks). */
  isManager: boolean;
  /**
   * The super admin's read-only company view, while it lasts. The signed-in account then *is* that company's
   * employee (the read-only role) for everything in the app: `role`, `can`, the navigation, the pages.
   */
  viewing: CompanyView | null;
  /** Open a company read-only (the super admin): the app then reloads on that company's dashboard. */
  startView: (companyId: number) => Promise<void>;
  /** Back to the platform: the app reloads on the page of the company that was viewed. */
  exitView: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);
const ORDER: Role[] = ["employee", "recruiter", "developer"];

export const ROLE_LABEL: Record<Role, string> = { super_admin: "Super admin", developer: "Developer", recruiter: "Recruiter", employee: "Employee" };

/** The rule behind `can`, usable without the React context (routes, tests). */
export function roleAllows(userRole: Role | null | undefined, role: Role): boolean {
  if (!userRole) return false;
  if (role === "super_admin" || userRole === "super_admin") return userRole === role;
  return ORDER.includes(userRole) && ORDER.indexOf(userRole) >= ORDER.indexOf(role);
}
export const roleLabel = (role: string | null | undefined) => (role && role in ROLE_LABEL ? ROLE_LABEL[role as Role] : role ?? "");
/** Who the account is, for people to read: the super admin stays the super admin while it views a company. */
export const accountRoleLabel = (user: User | null | undefined) => roleLabel(user?.viewing ? user.real_role ?? "super_admin" : user?.role);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const qc = useQueryClient();

  useEffect(() => {
    api
      .get<User>("/auth/me")
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
    setUnauthorizedHandler(() => {
      setUser(null);
      qc.clear();
    });
  }, [qc]);

  const login = useCallback(async (email: string, password: string, beforeEnter?: () => Promise<void>) => {
    const u = await api.post<User>("/auth/login", { email, password });
    if (beforeEnter) await beforeEnter().catch(() => undefined);
    setUser(u);
  }, []);

  const loginWithCode = useCallback(async (email: string, code: string, beforeEnter?: () => Promise<void>) => {
    const u = await api.post<User>("/auth/login/code/verify", { email, code });
    if (beforeEnter) await beforeEnter().catch(() => undefined);
    setUser(u); // the signed-in user is in place before the page changes, so no route guard sends them back
  }, []);

  const logout = useCallback(async () => {
    await api.post("/auth/logout").catch(() => undefined);
    setUser(null);
    qc.clear();
  }, [qc]);

  // Starting or leaving a view swaps the whole account, so the app starts again from a full page load: nothing
  // from the other account (cached data, open pages, their route checks) can linger or race the change.
  const startView = useCallback(async (companyId: number) => {
    const u = await api.post<User>(`/companies/${companyId}/view`);
    const name = u.viewing?.company.name ?? "the company";
    leaveNotice({ title: `Viewing ${name}`, description: "Read-only: nothing can be changed. Exit from the strip at the top" });
    window.location.assign("/dashboard");
  }, []);

  const exitView = useCallback(async () => {
    const was = user?.viewing?.company ?? null;
    await api.post<User>("/auth/view/exit");
    leaveNotice({ title: "Back on the platform", description: was ? `You left the read-only view of ${was.name}` : undefined });
    window.location.assign(was ? `/companies/${was.id}` : "/companies");
  }, [user]);

  const can = useCallback((role: Role) => roleAllows(user?.role, role), [user]);
  const isSuperAdmin = user?.role === "super_admin";
  const isManager = isSuperAdmin || user?.role === "developer";
  const viewing = user?.viewing ?? null;

  return (
    <AuthContext.Provider value={{ user, loading, login, loginWithCode, logout, can, isSuperAdmin, isManager, viewing, startView, exitView }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
